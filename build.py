#!/usr/bin/env python3
"""Rebuild dist/index.html from the DNR shooting-hours PDFs.

Usage:  python build.py
Needs:  pip install pypdf zipcodes
Every year with all four PDFs in data/ is used as-is; the EXTRA_YEARS years after the newest chart are
computed from sunrise/sunset (marked "estimated" on the page) so the site keeps working until new charts come out.
"""
import calendar, collections, datetime as dt, html, json, math, re, shutil, sys
from pathlib import Path

import site_pages
import strip_comments
from site_pages import esc, ld

ROOT = Path(__file__).parent
STATIC = ["sw.js", "manifest.webmanifest", "404.html", ".well-known/assetlinks.json", "icons/icon-180.png", "icons/icon-192.png", "icons/icon-512.png",
          "icons/og.png", "robots.txt", "sitemap.xml"]
SITE = "https://wishootinghours.com/"


def home_src() -> str:
    """src/template.html with the parts it shares with the plain pages: head script, style, header and the notice at the bottom (src/site/), which seasons are open (src/seasons.js) and
    whether waterfowl is open at a spot (src/ducks.js)."""
    t = (ROOT / "src" / "template.html").read_text(encoding="utf-8")
    for k, v in (("__SITE_HEAD__", site_pages.src("head.html").replace("__ROOT__", "")), ("__SITE_CSS__", site_pages.src("site.css")),
                 ("__SITE_HEADER__", site_pages.header(home=True)), ("__SITE_NOTICE__", site_pages.notice()),
                 ("__DUCKS_JS__", site_pages.src_part("ducks.js")), ("__SEASONS_JS__", site_pages.seasons_js())):
        if t.count(k) != 1:
            sys.exit(f"src/template.html: {k} must be there once")
        t = t.replace(k, v)
    return t


def fill_seo(t: str, s: dict) -> str:
    """Title, meta description, share tags, JSON-LD and the questions, from src/seo.json (the one place to edit that copy; s = site_pages.seo_copy).
    The FAQ entries shown here: site_pages.faq_on."""
    faq = site_pages.faq_on(s, "home")
    app = {"@context": "https://schema.org", "@type": "WebApplication", "name": "WI Shooting Hours", "url": SITE,
           "description": s["description"], "applicationCategory": "UtilitiesApplication", "operatingSystem": s["operating_system"],
           "browserRequirements": "Requires JavaScript", "isAccessibleForFree": True, "inLanguage": "en-US",
           "image": SITE + "icons/icon-512.png", "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}}
    for k, v in (("__SEO_TITLE__", s["title"]), ("__SEO_DESC__", s["description"]), ("__SEO_SHARE_TITLE__", s["share_title"]),
                 ("__SEO_SHARE_DESC__", s["share_description"]), ("__SEO_IMAGE_ALT__", s["image_alt"]),
                 ("__SEO_H1__", s["h1"]), ("__SEO_INTRO__", s["intro"])):
        t = t.replace(k, esc(v))
    t = t.replace("__SEO_JSONLD__", ld(app) + "\n" + ld(site_pages.faq_ld(faq)))
    return t.replace("__QUESTIONS__", site_pages.home_questions(s))


MDAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]  # Feb is set per year in main()

# Chart kinds: key in the page data -> PDF file name part. Both use the same zones/offsets.
KINDS = {
    "big": "shooting-hours",            # deer, bear, small game, fall turkey: to 20 min after sunset
    "bird": "waterfowl-shooting-hours", # waterfowl, spring turkey: to sunset
}


def parse_chart(pdf: Path):
    """Return [month][day] -> [open_min, close_min] (minutes after midnight, Zone A)."""
    from pypdf import PdfReader
    text = "\n".join(p.extract_text() for p in PdfReader(pdf).pages)
    rows = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\d{1,2})\s+(.*)\s+(\d{1,2})\s*$", line)
        if m:
            rows[int(m.group(1))] = m.group(2).split()
    out = []
    for mi, n in enumerate(MDAYS):
        col = []
        for d in range(1, n + 1):
            present = [i for i in range(12) if d <= MDAYS[i]]
            # Some charts have a junk Feb 29 cell ("#### 12:20") in non-leap years; others leave it blank.
            if d == 29 and 1 not in present and len(rows[d]) == 2 * len(present) + 2:
                present = list(range(12))
            if len(rows[d]) != 2 * len(present):
                sys.exit(f"{pdf.name}: day {d} has {len(rows[d])} cells, expected {2 * len(present)}")
            i = present.index(mi)
            a, p = rows[d][2 * i], rows[d][2 * i + 1]
            h, mm = map(int, a.split(":")); h2, m2 = map(int, p.split(":"))
            col.append([h * 60 + mm, (h2 + 12) * 60 + m2])
        out.append(col)
    # Sanity check: only the two DST changes should jump more than 3 minutes.
    prev = None
    for mi, col in enumerate(out):
        for d, r in enumerate(col):
            if prev and (abs(r[0] - prev[0]) > 3 or abs(r[1] - prev[1]) > 3):
                print(f"{pdf.name}: jump at {mi+1}/{d+1} (expected only at DST changes)", file=sys.stderr)
            prev = r
    return out


# Years without a DNR chart: NOAA sunrise/sunset at one reference point per area (Zone A), fitted to the
# 2026 charts. Rounding differs per area because that's what matched. Every 2026 time came out within 1 minute.
SUN_FIT = {"N": (45.67, -87.40, math.ceil), "S": (43.72, -87.72, round)}
EXTRA_YEARS = 2


def sun_utc(d: dt.date, lat, lon, rising):
    """Sunrise or sunset on date d, minutes after UTC midnight (NOAA / Meeus solar calculator; lon negative west)."""
    jd = d.toordinal() + 1721424.5
    def at(utmin):
        T = (jd + utmin / 1440 - 2451545) / 36525
        L0 = (280.46646 + T * (36000.76983 + 0.0003032 * T)) % 360
        M = math.radians(357.52911 + T * (35999.05029 - 0.0001537 * T))
        e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
        C = math.sin(M) * (1.914602 - T * (0.004817 + 0.000014 * T)) + math.sin(2 * M) * (0.019993 - 0.000101 * T) + math.sin(3 * M) * 0.000289
        om = math.radians(125.04 - 1934.136 * T)
        lam = math.radians(L0 + C - 0.00569 - 0.00478 * math.sin(om))
        eps = math.radians(23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60 + 0.00256 * math.cos(om))
        dec = math.asin(math.sin(eps) * math.sin(lam))
        y, L0r = math.tan(eps / 2) ** 2, math.radians(L0)
        eqt = 4 * math.degrees(y * math.sin(2 * L0r) - 2 * e * math.sin(M) + 4 * e * y * math.sin(M) * math.cos(2 * L0r)
                               - 0.5 * y * y * math.sin(4 * L0r) - 1.25 * e * e * math.sin(2 * M))
        la = math.radians(lat)
        ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(dec)) - math.tan(la) * math.tan(dec)))
        return 720 - 4 * (lon + ha if rising else lon - ha) - eqt
    t = at(720)
    t = at(t)
    return at(t)


def us_dst(d: dt.date):
    """US daylight saving (date level): second Sunday of March to first Sunday of November."""
    def sunday(month, n):
        first = dt.date(d.year, month, 1)
        return first + dt.timedelta((6 - first.weekday()) % 7 + 7 * (n - 1))
    return sunday(3, 2) <= d < sunday(11, 1)


def computed_chart(year, area, kind):
    """Same shape as parse_chart, from sunrise/sunset: open 30 min before sunrise, close at sunset (+20 for big)."""
    lat, lon, rnd = SUN_FIT[area]
    out = []
    for m in range(1, 13):
        col = []
        for day in range(1, calendar.monthrange(year, m)[1] + 1):
            d = dt.date(year, m, day)
            off = (-5 if us_dst(d) else -6) * 60
            col.append([rnd(sun_utc(d, lat, lon, True) + off) - 30,
                        rnd(sun_utc(d, lat, lon, False) + off) + (20 if kind == "big" else 0)])
        out.append(col)
    return out


# Mini map town tiers (m40): 1 = regional cities (labelled from 2x zoom), 2 = the 72 county seats (from 4x), 3 = the rest (8x).
TOWN_TIER1 = {("Milwaukee", "Milwaukee"), ("Madison", "Dane"), ("Green Bay", "Brown"), ("Appleton", "Outagamie"),
              ("Oshkosh", "Winnebago"), ("Eau Claire", "Eau Claire"), ("La Crosse", "La Crosse"), ("Wausau", "Marathon"),
              ("Stevens Point", "Portage"), ("Superior", "Douglas"), ("Rhinelander", "Oneida"), ("Rice Lake", "Barron"),
              ("Marinette", "Marinette"), ("Sheboygan", "Sheboygan"), ("Janesville", "Rock"), ("Platteville", "Grant")}
COUNTY_SEATS = {
    "Adams": "Friendship", "Ashland": "Ashland", "Barron": "Barron", "Bayfield": "Washburn", "Brown": "Green Bay",
    "Buffalo": "Alma", "Burnett": "Siren", "Calumet": "Chilton", "Chippewa": "Chippewa Falls", "Clark": "Neillsville",
    "Columbia": "Portage", "Crawford": "Prairie du Chien", "Dane": "Madison", "Dodge": "Juneau", "Door": "Sturgeon Bay",
    "Douglas": "Superior", "Dunn": "Menomonie", "Eau Claire": "Eau Claire", "Florence": "Florence",
    "Fond du Lac": "Fond du Lac", "Forest": "Crandon", "Grant": "Lancaster", "Green": "Monroe", "Green Lake": "Green Lake",
    "Iowa": "Dodgeville", "Iron": "Hurley", "Jackson": "Black River Falls", "Jefferson": "Jefferson", "Juneau": "Mauston",
    "Kenosha": "Kenosha", "Kewaunee": "Kewaunee", "La Crosse": "La Crosse", "Lafayette": "Darlington",
    "Langlade": "Antigo", "Lincoln": "Merrill", "Manitowoc": "Manitowoc", "Marathon": "Wausau", "Marinette": "Marinette",
    "Marquette": "Montello", "Menominee": "Keshena", "Milwaukee": "Milwaukee", "Monroe": "Sparta", "Oconto": "Oconto",
    "Oneida": "Rhinelander", "Outagamie": "Appleton", "Ozaukee": "Port Washington", "Pepin": "Durand",
    "Pierce": "Ellsworth", "Polk": "Balsam Lake", "Portage": "Stevens Point", "Price": "Phillips", "Racine": "Racine",
    "Richland": "Richland Center", "Rock": "Janesville", "Rusk": "Ladysmith", "St. Croix": "Hudson", "Sauk": "Baraboo",
    "Sawyer": "Hayward", "Shawano": "Shawano", "Sheboygan": "Sheboygan", "Taylor": "Medford", "Trempealeau": "Whitehall",
    "Vernon": "Viroqua", "Vilas": "Eagle River", "Walworth": "Elkhorn", "Washburn": "Shell Lake",
    "Washington": "West Bend", "Waukesha": "Waukesha", "Waupaca": "Waupaca", "Waushara": "Wautoma",
    "Winnebago": "Oshkosh", "Wood": "Wisconsin Rapids"}


# USPS short forms in the ZIP data's city names (QA Q2), expanded word by word when a town has no full-name row.
USPS_WORDS = {"Wisc": "Wisconsin", "Ltl": "Little", "Lk": "Lake", "Ctr": "Center", "Mt": "Mount", "Jct": "Junction",
              "Fls": "Falls", "Hbr": "Harbor", "Crk": "Creek", "Sta": "Station", "Is": "Island", "Blk": "Black",
              "Pr": "Prairie", "Prt": "Port", "Bte": "Butte", "Lcks": "Locks", "Wtr": "Waters", "St": "Saint",
              "N": "North", "S": "South", "W": "West", "E": "East"}


def _short_of(a: str, b: str) -> bool:
    """True if name a is a USPS short form of name b: same number of words, each word of a equal to b's or b's word
    with letters dropped (same first letter): "Blk River Fls" / "Black River Falls", "Prt Washingtn" / "Port Washington"."""
    def sub(x, y):
        it = iter(y.lower())
        return x[0].lower() == y[0].lower() and all(ch in it for ch in x.lower())
    wa, wb = a.split(), b.split()
    return a != b and len(a) < len(b) and len(wa) == len(wb) and all(sub(x, y) for x, y in zip(wa, wb))


# The switch for the hours of a town: True = from where the town really is (data/town-centres.json); False = from the middle of its ZIP
# area, as until Dec 23, 2026, when the owner turned it on. It moved the hours of the 22 towns in tools/check.py's HOURS_MOVE and no others.
HOURS_AT_CENTRES = True


def build_places(centres=HOURS_AT_CENTRES):
    """Wisconsin towns from ZIP data: [name, county, lat, lon_west, tier, aliases, d_lat, d_lon, other_county, 1] (tier: see TOWN_TIER1 /
    COUNTY_SEATS; aliases = the USPS short names folded into this row, "|"-joined; town search matches them too).
    The first four give a town's hours. The next three lead to where it really is (tools/make_town_centres.py), for places on a map and
    "Near <town>" only (townAt() in src/shared.js): how far from lat, lon_west in thousandths of a degree, and its county when it isn't county.
    centres=True: hours from the real place too. It is in the first four then, the three lead back to the ZIP area, which older saved
    "Near <town>" names go by, and a last 1 says so. Empty ends of a row are left off. None: without the real places."""
    import zipcodes
    g = collections.defaultdict(list)
    for z in zipcodes.filter_by(state="WI"):
        if not z["lat"] or not z["active"]:
            continue
        for c in [z["city"]] + z["acceptable_cities"]:
            g[c.title().replace("'S", "'s")].append(z)
    out = []
    for name, zs in g.items():
        std = [z for z in zs if z["zip_code_type"] == "STANDARD"] or zs
        lat = sum(float(z["lat"]) for z in std) / len(std)
        lon = sum(float(z["long"]) for z in std) / len(std)
        county = collections.Counter(z["county"].replace(" County", "") for z in std).most_common(1)[0][0]
        name = re.sub(r"^Mc ?([a-z])", lambda m: "Mc" + m.group(1).upper(), name.replace("Mc ", "Mc"))
        name = name.replace(" Du ", " du ").replace(" De ", " de ")
        out.append([name, county, round(lat, 3), round(-lon, 3)])
    # USPS short names (QA Q2): fold "Wisc Dells" into "Wisconsin Dells" when both are rows for the same ZIPs (same
    # county and spot); otherwise expand the short words. Rows that end up with the same name in a county merge (the
    # first is kept). The short spellings stay as search aliases.
    alias = collections.defaultdict(list)
    for p in out:
        full = next((q for q in out if q[1] == p[1] and q[2:4] == p[2:4] and _short_of(p[0], q[0])), None)
        if not full and any(w in USPS_WORDS for w in p[0].split()):
            full = [" ".join(USPS_WORDS.get(w, w) for w in p[0].split())] + p[1:]
        if full:
            alias[(full[0], p[1])].append(p[0])
            p[0] = full[0]
    seen, merged = set(), []
    for p in sorted(out):
        if (p[0], p[1]) not in seen:
            seen.add((p[0], p[1]))
            merged.append(p)
    out = merged
    seats = {(t, c) for c, t in COUNTY_SEATS.items()}
    have = {(p[0], p[1]) for p in out}
    if len(COUNTY_SEATS) != 72 or not seats | TOWN_TIER1 <= have:
        sys.exit(f"mini map towns missing from the town list: {sorted(seats | TOWN_TIER1 - have)}")
    for p in out:
        p.append(1 if (p[0], p[1]) in TOWN_TIER1 else 2 if (p[0], p[1]) in seats else 3)
        if (p[0], p[1]) in alias:
            p.append("|".join(sorted(set(alias[(p[0], p[1])]))))
    real = {} if centres is None else {(n, c): r for n, c, *r in json.loads((ROOT / "data" / "town-centres.json").read_text(encoding="utf-8"))["towns"]}
    for p in out:
        lat, lon, *county = real.get((p[0], p[1]), (None, None))
        if lat is None:
            continue
        here, there = (p[1:4], [*(county or [p[1]]), lat, lon])[::-1 if centres else 1]
        p[1:4] = here
        p += [""] * (6 - len(p)) + [round((there[1] - here[1]) * 1000), round((there[2] - here[2]) * 1000)]
        p += [there[0] if county else "", 1] if centres else county
    return sorted(out)


# The land map page's source: the files of src/map/, joined in this order with nothing between them (docs/land-map.md, Source
# files). The .js files are one script and share one scope, so their order matters like the order of lines in one file.
MAP_PARTS = ("head.html", "page.css", "body.html", "load.js", "style.js", "ducks.js", "hours.js", "wind.js", "names.js", "land.js", "controls.js",
             "topo.js", "photos.js", "water.js", "lost.js", "pieces.js", "sheets.js", "search.js", "spots.js", "live.js", "compass.js", "send.js", "measure.js", "backup.js", "start.js", "end.html")


def map_source(src: Path = ROOT / "src") -> str:
    """The land map page's whole source, before build_map() fills it in. tools/check.py reads the page through this too.
    Stops on anything that would leave code out or run two files together: a file missing from src/map/, one MAP_PARTS
    doesn't list, a src/map.html (the one-file source until DX41, e.g. from an older branch), a file that doesn't end
    with a newline (an empty one too), or a byte order mark."""
    here = {p.name for p in (src / "map").iterdir()} - {"vendor"}
    bad = [f"src/map/{n} is missing" for n in MAP_PARTS if n not in here]
    bad += [f"src/map/{n} is not in MAP_PARTS (build.py), so it would be left out of the page" for n in sorted(here - set(MAP_PARTS))]
    if (src / "map.html").exists():
        bad.append("src/map.html is back: the page is built from src/map/ now, so move its changes there")
    parts = {n: (src / "map" / n).read_text(encoding="utf-8") for n in MAP_PARTS if n in here}
    bad += [f"src/map/{n} doesn't end with a newline" for n, t in parts.items() if not t.endswith("\n")]
    bad += [f"src/map/{n} starts with a byte order mark" for n, t in parts.items() if t.startswith("\ufeff")]
    if bad:
        sys.exit("land map source: " + "; ".join(bad))
    return "".join(parts[n] for n in MAP_PARTS)


def map_page(home: str) -> str:
    """The land map page (/map/): map_source() gets the same hours data, towns, outline, area line and shared code as the
    home page (copied from the finished home page, so both always agree), plus the vendored MapLibre / pmtiles / glyphs.
    Its comments are still in it."""
    grab = lambda pat: re.search(pat, home).group(1)
    m = map_source()
    m = m.replace("__SHARED__", (ROOT / "src" / "shared.js").read_text(encoding="utf-8").rstrip())
    for k, pat in (("__DATA__", r"const D=(\{.*?\}),EST="), ("__EST__", r"EST=new Set\((\[.*?\])\)"),
                   ("__PLACES__", r"const PLACES=(\[.*?\]);"), ("__AREALINE__", r"const AREALINE=(\[.*?\]);"),
                   ("__OUTLINE__", r"const WIMAP=(\[.*?\]);"), ("__COUNTIES__", r"const COUNTIES=(\{.*?\});")):
        m = m.replace(k, grab(pat))
    # Reservations and trust land for the tribal land card (card TL1; tools/make_tribal.py, Census TIGER/Line 2024 AIANNH).
    m = m.replace("__TRIBAL__", json.dumps(json.loads((ROOT / "data" / "wi-tribal.json").read_text(encoding="utf-8"))["areas"],
                                           separators=(",", ":")))
    # ISL1: the boxes around islets no outline has, [county, west, south, east, north] (map_data.islet_rings cuts to the same ones).
    cl = json.loads((ROOT / "data" / "map-counties.json").read_text(encoding="utf-8"))
    m = m.replace("__ISLETS__", json.dumps([[next(c["name"] for c in cl["counties"] if c["fips"] == i["fips"]), *i["box"]] for i in cl["islets"]],
                                           separators=(",", ":")))
    # Land trusts whose own hunting page the grant land card links to (LA3a; the short ids stay out of the page).
    m = m.replace("__GRANT_OWNERS__", json.dumps([[o["names"], o["url"], o["until"]] for o in json.loads(
        (ROOT / "data" / "grant-owners.json").read_text(encoding="utf-8"))["owners"]], separators=(",", ":")))
    # HP9b: the hours page's own rule for a day without a waterfowl season (src/ducks.js, src/season-zones.js) with the only data it reads: the waterfowl and spring turkey rows, and the lines
    # of the goose zones, which the duck zones follow too.
    keep = ("season", "zone", "region", "kind", "mode", "open", "close", "status", "closed_counties")
    birds = [{k: r[k] for k in keep if k in r} for r in json.loads(grab(r"const SEASONS=(\[.*?\]);\n").replace("<\\/", "</")) if r["kind"] == "bird"]
    sets = {"goose"} | {r["zone"].split(":")[0] for r in birds if "zone" in r} - {"duck"}
    zones = {k: v for k, v in json.loads(grab(r"const ZL=(\{.*?\}),ZWORD=")).items() if k in sets}
    for k, v in (("__DUCKS_JS__", site_pages.src_part("ducks.js")), ("__ZONES_JS__", site_pages.src_part("season-zones.js")), ("__BIRDS__", json.dumps(birds, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")),
                 ("__ZONES__", json.dumps(zones, separators=(",", ":"))), ("__WATERFOWL__", grab(r"const WF=(\{.*?\}),fowl="))):
        m = m.replace(k, v)
    return m


def build_map(home: str):
    """dist/map/index.html without its comments (a quarter of the page: strip_comments.py), and the vendored files. dist/map/data/ is
    left alone (built in CI by map-data.yml, never committed)."""
    m = map_page(home)
    whole, m = len(m.encode()) // 1024, site_pages.plain_colors(strip_comments.page(m))
    out = ROOT / "dist" / "map"
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(m, encoding="utf-8")
    shutil.rmtree(out / "vendor", ignore_errors=True)
    shutil.copytree(ROOT / "src" / "map" / "vendor", out / "vendor")
    print(f"wrote dist/map/index.html ({len(m.encode()) // 1024} KB, {whole} with its comments) + dist/map/vendor")


def year_words(charts: list, estimated: list) -> tuple:
    """("2026 and 2027", "2028–2029")"""
    return ", ".join(map(str, charts[:-1])) + " and " * (len(charts) > 1) + str(charts[-1]), f"{estimated[0]}–{estimated[-1]}"


def home_page(ctx: dict, live: list) -> str:
    """The hours page, filled in; its comments are still in it. ctx, live: site_pages.pages()."""
    years, est = year_words(ctx["charts"], ctx["estimated"])
    t = home_src()
    # Zones, Chicago time and the Step A spot logic (inNorth, zoneFor, hoursAt), shared with the land map page.
    t = t.replace("__SHARED__", (ROOT / "src" / "shared.js").read_text(encoding="utf-8").rstrip())
    t = fill_seo(t, ctx["copy"]).replace("__PAGE_LINKS__", site_pages.home_links(live))
    t = t.replace("__YEAR__", years)
    t = t.replace("__EST_NOTE__", f" Dates in {est}, before the DNR publishes those charts, are estimated from sunrise and sunset"
                                  f" (they matched the {ctx['charts'][-1]} charts to within a minute) and are marked “Estimated”.")
    t = t.replace("__EST__", json.dumps([str(y) for y in ctx["estimated"]]))
    t = t.replace("__DATA__", json.dumps(ctx["data"], separators=(",", ":")))
    # Season openers (data/season-dates.json; tools/check.py validates it). The page only needs these fields. Its lists leave out the rows with "only" (`mine`): they are for the number of seasons open on /seasons/ (OPEN1).
    seasons = site_pages.season_table()
    keep = ("id", "season", "area", "label", "zone", "region", "kind", "mode", "open", "close", "status", "opens_9am", "closed_counties", "hours", "only")
    t = t.replace("__SEASONS__", json.dumps([{k: r[k] for k in keep if k in r} | {"season": site_pages.season_name(r)} for r in sorted(seasons, key=lambda r: (r["open"], r["season"]))],
                                            ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    # The stretch of days for which that table was checked against the DNR's whole list of waterfowl seasons: only then may the page say "Not open" (HP9).
    wf = json.loads((ROOT / "data" / "waterfowl-list.json").read_text(encoding="utf-8"))
    t = t.replace("__WATERFOWL__", json.dumps({k: wf[k] for k in ("from", "to", "also")}, ensure_ascii=False, separators=(",", ":")))
    t = t.replace("__PLACES__", json.dumps(ctx["places"], separators=(",", ":")))
    t = t.replace("__TOWN_MOVES__", site_pages.town_moves(ctx["places"]))   # nothing while HOURS_AT_CENTRES is off
    # Northern/Southern Area line from Census county boundaries (tools/make_area_line.py writes it).
    t = t.replace("__OUTLINE__", json.dumps(json.loads((ROOT / "data" / "wi-outline.json").read_text(encoding="utf-8"))["rings"], separators=(",", ":")))
    # ISL4: Wisconsin's part of the Great Lakes, one shape for both maps (src/map/hours.js, LAKES).
    lk = re.search(r"^const LAKES=(\[.*?\]);$", (ROOT / "src" / "map" / "hours.js").read_text(encoding="utf-8"), re.S | re.M)
    if not lk:
        sys.exit("src/map/hours.js: const LAKES=[...]; is missing (the hours page's mini map uses it too)")
    t = t.replace("__LAKES__", json.dumps(json.loads(lk[1]), separators=(",", ":")))
    # County outlines for the mini map (tools/make_counties.py): shared arcs, delta-encoded, ~22 KB.
    co = json.loads((ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))
    t = t.replace("__COUNTIES__", json.dumps({"a": co["arcs"], "c": co["counties"]}, separators=(",", ":")))
    # IN5: the lines between the DNR's zones, to show only the seasons of the hunter's own (tools/make_season_zones.py).
    t = t.replace("__ZONES__", json.dumps(json.loads((ROOT / "data" / "season-zones.json").read_text(encoding="utf-8"))["sets"], separators=(",", ":")))
    t = t.replace("__AREALINE__", json.dumps(json.loads((ROOT / "data" / "area-line.json").read_text(encoding="utf-8"))["line"], separators=(",", ":")))
    return t


def main():
    pdfs = ROOT / "data"
    chart_years = sorted({int(p.name[:4]) for p in pdfs.glob("*-*-shooting-hours.pdf")})
    if not chart_years:
        sys.exit("no DNR charts in data/")
    data = {}
    for y in chart_years:
        MDAYS[1] = 29 if calendar.isleap(y) else 28
        data[str(y)] = {}
        for kind, part in KINDS.items():
            files = {r: pdfs / f"{y}-{name}-{part}.pdf" for r, name in (("N", "northern"), ("S", "southern"))}
            if missing := [f.name for f in files.values() if not f.exists()]:
                sys.exit(f"{y}: missing {', '.join(missing)}")
            data[str(y)][kind] = {r: parse_chart(f) for r, f in files.items()}
    last = chart_years[-1]
    est_years = list(range(last + 1, last + 1 + EXTRA_YEARS))
    for y in est_years:
        data[str(y)] = {k: {r: computed_chart(y, r, k) for r in "NS"} for k in KINDS}
    # Check the formula against the newest real chart.
    diffs = [abs(a - b) for k in KINDS for r in "NS"
             for mc, mr in zip(computed_chart(last, r, k), data[str(last)][k][r]) for dc, dr in zip(mc, mr) for a, b in zip(dc, dr)]
    off = sum(1 for x in diffs if x)
    print(f"computed vs {last} charts: {off} of {len(diffs)} times differ, worst by {max(diffs)} min")
    if max(diffs) > 2:
        print("WARNING: the sunrise/sunset fit no longer matches the DNR charts; refit SUN_FIT", file=sys.stderr)
    years, est = year_words(chart_years, est_years)
    ctx = {"copy": site_pages.seo_copy(last), "data": data, "charts": chart_years, "estimated": est_years, "places": build_places(), "at_centres": HOURS_AT_CENTRES}
    live = site_pages.pages(ctx)
    t = home_page(ctx, live)
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist" / "index.html").write_text(site_pages.plain_colors(strip_comments.page(t)), encoding="utf-8")
    build_map(t)
    for f in STATIC:  # service worker, web app manifest, icons: copied as-is
        (ROOT / "dist" / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "src" / f, ROOT / "dist" / f)
    e404 = ROOT / "dist" / "404.html"
    e404.write_text(site_pages.plain_colors(e404.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    site_pages.build(ctx, live)
    print(f"wrote dist/index.html (charts {years}, estimated {est}) +", ", ".join([p.path for p in live] + STATIC))
    # iOS Lock Screen widget (app/widget): same Zone A times per year, flattened to one [open, close] per day of the year.
    widget = {y: {k: {r: [d for mo in months for d in mo] for r, months in v.items()} for k, v in kinds.items()} for y, kinds in data.items()}
    (ROOT / "app" / "widget" / "hours.json").write_text(json.dumps(widget, separators=(",", ":")), encoding="utf-8")
    print("wrote app/widget/hours.json")


if __name__ == "__main__":
    main()
