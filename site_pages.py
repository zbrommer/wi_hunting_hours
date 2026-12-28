"""The site's plain pages (docs/home-page.md, Plain pages): one frame (src/site/) and the pages in it. build.py calls build().

To add a page: write a function that takes the context (ctx) and returns a Page, and name it in PAGES. The frame gives it the
header, the row of page links under it, the dark panel, the footer with its links, the style, the lettering, canonical and share tags, breadcrumb data and
its sitemap line.
The other plain pages' footers and the hours page (under Next days) link to it from that build on, and to nothing that isn't built.
"""
import datetime as dt, html, json, re, sys
from dataclasses import dataclass, field
from pathlib import Path

import strip_comments

ROOT = Path(__file__).parent
SITE = "https://wishootinghours.com/"
FAQ_GROUPS = ("Rules", "Zones and charts", "Land map")   # the headings on /questions/; an entry in src/seo.json names one ("group")

esc = lambda x: html.escape(x, quote=True)
src = lambda f: (ROOT / "src" / "site" / f).read_text(encoding="utf-8")
ld = lambda o: '<script type="application/ld+json">' + json.dumps(o, ensure_ascii=False).replace("</", "<\\/") + "</script>"


@dataclass
class Page:
    path: str      # its folder under the site, with the slash: "questions/" is https://wishootinghours.com/questions/; or a file ("privacy.html")
    title: str     # plain text, 60 characters at most
    desc: str      # plain text, 155 characters at most
    link: str      # what a link to it says, and its name in the breadcrumb data (plain text)
    changed: str   # the date its words or numbers last changed (ISO), for the sitemap: change it with them
    panel: str     # HTML in the dark panel at the top of <main>: the one <h1>, then the answer; what goes beside it on a computer is in one <div class="rt">, last
    main: str      # HTML under the panel: <section>s; with two=True exactly <div class="col"> and <div class="aside">. Links up to the site root start with root(path)
    ld: list = field(default_factory=list)   # more structured data (dicts), only for what the page shows
    days: bool = True  # linked under the hours page's Next days
    css: str = ""  # the page's own rules, after the shared style
    files: dict = field(default_factory=dict)   # more files in its folder, name -> text ("towns.json"); each needs a rule in tools/site_deploy.py
    tab: str = ""  # its word in the row under the header, and then its place among the hours pages in the footer ("" = not in the row, under More there)
    foot: str = ""   # its name in the footer, when that isn't `link`
    light: bool = False  # the bar of light left today under the panel; the page's script draws it (src/site/light.js)
    two: bool = False   # two columns on a computer
    script: str = ""  # the page's own script, after the frame's: no outside request, nothing stored or counted without its rule and docs


def root(path: str) -> str:
    """From a page back to the site's root: "questions/" -> "../"."""
    return "../" * path.count("/")


def seo_copy(year: int) -> dict:
    """src/seo.json with its years filled in."""
    yrs = lambda x: x.replace("{year}", str(year)).replace("{next2}", str(year + 2)).replace("{next}", str(year + 1))
    fill = lambda v: yrs(v) if isinstance(v, str) else [fill(x) for x in v] if isinstance(v, list) else {yrs(k): fill(x) for k, x in v.items()} if isinstance(v, dict) else v
    return fill(json.loads((ROOT / "src" / "seo.json").read_text(encoding="utf-8")))


def faq_on(copy: dict, page: str) -> list:
    """The FAQ entries shown on "home" or "questions" (each entry's "show"; "home_drops_both" takes the "both" ones off the home page)."""
    if bad := [f["q"] for f in copy["faq"] if f["show"] not in ("home", "questions", "both") or f["show"] != "home" and f.get("group") not in FAQ_GROUPS]:
        sys.exit(f"src/seo.json: show must be home, questions or both, and the last two need a group: {bad}")
    return [f for f in copy["faq"] if f["show"] == page or f["show"] == "both" and not (page == "home" and copy["home_drops_both"])]


def faq_ld(faq: list) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faq]}


def answer(text: str, links: dict, path: str = "") -> str:
    """An answer as HTML for the page at `path`, its first mention of each place in src/seo.json's "faq_links" a link (not to the page
    itself). The words stay the same, so the question data still matches what is shown."""
    done = {"/" + path}

    def link(m):
        to = links[html.unescape(m.group(0))]
        if to in done:
            return m.group(0)
        done.add(to)
        return (f'<a href="{root(path) + to[1:] or "./"}">' if to[0] == "/" else f'<a href="{esc(to)}" target="_blank" rel="noopener">') + m.group(0) + "</a>"
    return re.sub("|".join(re.escape(esc(k)) for k in sorted(links, key=len, reverse=True)), link, esc(text))


def faq_rows(faq: list, links: dict, path: str) -> str:
    """One closed row per question, in the shared style."""
    down = src("arrow-down.svg").strip()
    return "\n".join(f'<details class="q"><summary><h3>{esc(f["q"])}</h3>{down}</summary><p>{answer(f["a"], links, path)}</p></details>' for f in faq)


def home_questions(copy: dict) -> str:
    """The hours page's questions: its own five as closed rows, then the "both" ones in a closed "More questions" row, which is a plain
    link to /questions/ once "home_drops_both" is true."""
    faq, links = faq_on(copy, "home"), copy["faq_links"]
    mine, rest = [f for f in faq if f["show"] == "home"], [f for f in faq if f["show"] == "both"]
    more = row("questions/", "More questions") if not rest else (
        f'<details class="qs"><summary><h3>More questions</h3>{src("arrow-down.svg").strip()}</summary>\n{faq_rows(rest, links, "")}\n{row("questions/", "All questions on one page")}\n</details>')
    return f'<section aria-labelledby="faqh"><h2 id="faqh">Questions</h2>\n{faq_rows(mine, links, "")}\n{more}\n</section>\n'


def home_links(live: list) -> str:
    """The links under the hours page's Next days: the pages of this build that ask for one."""
    return "\n".join(row(p.path, p.link) for p in live if p.days)


def notice() -> str:
    """The notice at the bottom of every page."""
    return re.search(r'<p class="lgl">.*?</p>', src("footer.html"), re.S).group(0)


def row(href: str, text: str) -> str:
    """A link as a plain row."""
    return f'<a class="r" href="{href}"><span>{esc(text)}</span>{src("arrow-right.svg").strip()}</a>'


def spot_link(text: str) -> str:
    """The saved spot in the panel: a link to the hours page, which sets it (these pages only read it). The page's script writes the spot's name in."""
    pin = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
           '<path d="M12 21s7-6.4 7-11.5a7 7 0 0 0-14 0C5 14.6 12 21 12 21zM12 7.5a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4"/></svg>')
    return f'<a class="wh" id="spot" href="../">{pin}<span>{text}</span><i class="vh" id="change" hidden>. Change your spot on the hours page</i>{src("arrow-right.svg").strip()}</a>'


def plain_colors(page: str) -> str:
    """A built page with colors for phones that don't know light-dark() (iPhones before iOS 17.5, Chrome before 123), where a color made with it is
    none at all and the cards are see-through. The source holds each color once, as --name:light-dark(#day,#dark) in a :root rule; after that rule
    the same colors follow plain, the dark ones for the phone's dark setting and for night mode (where light-dark() is dark too), and only a browser
    without light-dark() reads them. The own colors of night mode and of paper win there as they do elsewhere. A light-dark() anywhere else would have no plain color: the build stops."""
    one = re.compile(r"(--[\w-]+):light-dark\((#[0-9a-f]{3,6}),(#[0-9a-f]{3,6})\)")
    rule = re.compile(r"^:root\{[^{}]*\}", re.M)

    def add(m):
        c = one.findall(m[0])
        day, dark = (";".join(f"{x[0]}:{x[i]}" for x in c) for i in (1, 2))
        return m[0] + (f"\n@supports not (color:light-dark(#000,#fff)){{:root{{{day}}}@media(prefers-color-scheme:dark){{:root{{{dark}}}}}.night{{{dark}}}}}" if c else "")

    if "light-dark(" in (rest := rule.sub(lambda m: one.sub("", m[0]), page)):
        at = rest.index("light-dark(")
        sys.exit(f"light-dark() only as --name:light-dark(#day,#dark) in a :root rule (plain_colors): {rest[max(0, at - 60):at + 40]!r}")
    return rule.sub(add, page)


TABS = ("Seasons", "Deer", "Chart", "Zones")   # the row under the header, after Today, in this order; a Page's `tab` is one of them


def header(up: str = "", home: bool = False, within: bool = False) -> str:
    """The site header for a page `up` ("../") from the root. "Hours" is marked on the hours page itself (home) and on the pages about hours (within)."""
    return (src("header.html").replace("__HOME__", up or "./").replace("__ROOT__", up)
            .replace("__HERE__", ' aria-current="page"' if home else ' aria-current="true"' if within else ""))


MOVED_SAY = "if(window.wiMoved){const e=document.createElement('p');e.id='mvline';e.className='lead';e.textContent=wiMoved[1];document.querySelector('h1').after(e)}\n"


def frame(p: Page, live: list, image_alt: str, moves: str = "") -> str:
    """A page in the frame. live = every page in this build, for the footer's links; moves = town_moves(), for a page that reads the saved zone: it
    says under its heading what it changed (TC2)."""
    moves = moves if "wiZone" in p.script else ""
    up, url = root(p.path), SITE + p.path
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Wisconsin shooting hours", "item": SITE},
        {"@type": "ListItem", "position": 2, "name": p.link, "item": url}]}
    if p.panel.count("<h1>") != 1 or p.two != ('<div class="col">' in p.main and '<div class="aside">' in p.main):
        sys.exit(f"/{p.path}: its panel needs the one h1, and two=True goes with a .col and an .aside in main")
    here = lambda o: ' aria-current="page"' if o is p else ""
    link = lambda href, text, now="": f'<a href="{href}"{now}>{esc(text)}</a>'
    tabs, rest = sorted((o for o in live if o.tab), key=lambda o: TABS.index(o.tab)), [o for o in live if not o.tab]
    top = "".join([link(up or "./", "Today")] + [link(up + o.path, o.tab, here(o)) for o in tabs])
    foot = ("<div><p>Shooting hours</p>" + "".join([link(up or "./", "Today")] + [link(up + o.path, o.foot or o.link, here(o)) for o in tabs])
            + "</div><div><p>More</p>" + link(up + "map/", "Hunting land map") + "".join(link(up + o.path, o.foot or o.link, here(o)) for o in rest) + "</div>")
    light = '<div class="lt live" id="lt" role="img" hidden><i></i></div>\n' if p.light else ""
    parts = {"__TITLE__": esc(p.title), "__DESC__": esc(p.desc), "__URL__": url, "__IMAGE_ALT__": esc(image_alt),
             "__JSONLD__": "\n".join(map(ld, [crumbs] + p.ld)), "__SITE_HEAD__": src("head.html").replace("__TOWN_MOVES__", moves), "__SITE_CSS__": src("site.css"),
             "__FRAME_CSS__": src("frame.css"), "__PAGE_CSS__": p.css, "__SITE_HEADER__": header(up, within=p.path != "privacy.html"), "__ROW__": f'<nav class="sn" aria-label="Hours pages">{top}</nav>\n',
             "__PANEL__": f'<div class="hero"><div class="hi">\n{p.panel}\n</div>\n{light}</div>\n', "__MAIN__": f'<div class="mn{" two" * p.two}">\n{p.main}\n</div>',
             "__SITE_FOOTER__": src("footer.html").replace("__LINKS__", foot)}
    out = re.sub("|".join(parts), lambda m: parts[m.group(0)], src("page.html")).replace("__ROOT__", up)
    return strip_comments.page(out.replace("</body></html>", (f"<script>\n{MOVED_SAY if moves else ''}{p.script}\n</script>\n" if p.script else "") + "</body></html>"))   # comments stay in the source


def questions(ctx: dict) -> Page:
    """/questions/: the two rules in the panel, then the FAQ entries of src/seo.json that say "questions" or "both", in closed rows under three headings, the first one open."""
    c = ctx["copy"]
    q, faq = c["questions"], faq_on(c, "questions")
    panel = (f'<h1>{esc(q["h1"])}</h1><p class="lead">{esc(q["lead"])}</p><p class="lead">Today’s times for your zone are on the <a href="../">hours page</a>.</p>'
             + '<dl class="rt ru">' + "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in q["rules"]) + "</dl>")
    part = [f"<section><h2>{g}</h2>\n{faq_rows([f for f in faq if f['group'] == g], c['faq_links'], 'questions/')}\n</section>" for g in FAQ_GROUPS]
    part[0] = part[0].replace('<details class="q">', '<details class="q" open>', 1)
    main = f'<div class="full qs">\n<div>\n{part[0]}\n</div>\n<div>\n' + "\n".join(part[1:]) + "\n</div>\n</div>"
    return Page("questions/", q["title"], q["description"], "Questions about shooting hours", "2026-12-23", panel, main, [faq_ld(faq)], days=False, foot="Questions", css=src("questions.css"))


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
CHART_YEARS = 2   # /chart/ has the newest DNR chart and the one before it; 1 drops the older (the search plan: from March 2027)
AREAS = (("N", "Northern"), ("S", "Southern"))


def zones() -> list:
    """[(zone, minutes to add, where)] from src/shared.js, the one list of the zones."""
    z = re.findall(r"\{z:'([A-F])',add:(\d+),lon:'([^']*)'", (ROOT / "src" / "shared.js").read_text(encoding="utf-8"))
    if [a for a, _, _ in z] != list("ABCDEF"):
        sys.exit("src/shared.js: ZONES not found")
    return [(a, int(b), c + " W") for a, b, c in z]


def clock(m: int) -> str:
    return f"{(m // 60 + 11) % 12 + 1}:{m % 60:02} {'AM' if m < 720 else 'PM'}"


def bare_clock(m: int) -> str:
    """A time in a column whose heading says AM or PM."""
    return clock(m)[:-3]


def packed(months: list) -> str:
    """A year of [open, close] as text for a page's script: two base-36 digits each."""
    b36 = lambda n: "0123456789abcdefghijklmnopqrstuvwxyz"[n // 36] + "0123456789abcdefghijklmnopqrstuvwxyz"[n % 36]
    return "".join(b36(o) + b36(c) for mo in months for o, c in mo)


def zone_table() -> str:
    return ('<table class="t zt"><thead><tr><th scope="col">Zone</th><th scope="col">Where</th><th scope="col">Add<span class="vh"> minutes to every time</span></th></tr></thead><tbody>'
            + "".join(f'<tr><th scope="row">{z}</th><td>{w}</td><td>+{n}</td></tr>' for z, n, w in zones()) + "</tbody></table>")


NORTHERN = "Pierce, Dunn, Eau Claire, Clark, Marathon, Shawano, Oconto and Door counties and every county north of them"


def chart(ctx: dict) -> Page:
    """/chart/: every time of the newest DNR chart in the built HTML (Zone A, both areas, a table a month); src/site/chart.js adds the
    zone's minutes, switches area and year and shows one month (three on a computer). The years are the CHART_YEARS newest charts', never an estimated one."""
    c, D, years = ctx["copy"]["chart"], ctx["data"], [str(y) for y in sorted(ctx["charts"])[-CHART_YEARS:]]
    y, zs = years[-1], zones()
    pack = {}
    for yr in years:
        for a, _ in AREAS:
            big, bird = ([d for mo in D[yr][k][a] for d in mo] for k in ("big", "bird"))
            if [[o, x - 20] for o, x in big] != [list(d) for d in bird]:
                sys.exit(f"/chart/: {yr} {a}: waterfowl doesn't open with deer and close 20 minutes earlier every day; chart.js counts on it")
            if any(o + zs[-1][1] >= 720 or x - 20 < 720 for o, x in big):
                sys.exit(f"/chart/: {yr} {a}: an opening after noon or a closing before it; the headings say AM and PM for every time")
            pack.setdefault(yr, {})[a] = packed(D[yr]["big"][a])
    span = lambda cls, x: f'<span class="{cls}">{x}</span>'
    Y, Z = span("yr", y), span("z", "A")

    def month(a, name, m):
        big, bird = D[y]["big"][a][m], D[y]["bird"][a][m]
        we = lambda d: dt.date(int(y), m + 1, d + 1)
        rows = "\n".join(f"<tr{' class=we' * (we(d).weekday() > 4)}><th scope=row><small>{we(d):%a}</small> {d + 1}<td>{bare_clock(o)}<td>{bare_clock(x)}<td>{bare_clock(bird[d][1])}" for d, (o, x) in enumerate(big))
        before = D[y]["big"][a][m - 1][-1:] + big if m else big   # the clocks can change on a month's first day (Nov 1, 2026)
        jump = [d + (not m) for d in range(1, len(before)) if abs(before[d][0] - before[d - 1][0]) > 30]
        teal = '<p class="nt">In the early teal season (usually September 1–9) teal opens at sunrise, 30 minutes after the time here.</p>' if m == 8 else ""   # above its rows
        note = (f"Clocks {'go ahead' if m < 6 else 'go back'} an hour on Sunday, {MONTHS[m]} {span('dst', jump[0])}. The times here already have it." if jump else "")
        short = MONTHS[m][:4 if m == 8 else 3]
        return (f'<div class="mo"><table class="t ch"><caption><h3 id="{a.lower()}{m + 1}" tabindex="-1">{MONTHS[m]} {Y}</h3>{name} area, Zone {Z}{teal}</caption>'
                f'<thead><tr><th scope="col">{short}<span class="vh"> date</span></th><th scope="col"><b>Opens</b> <br>AM <small>30 min before sunrise</small></th><th scope="col"><b>Deer <br>closes</b> PM <small>20 min after sunset</small></th><th scope="col"><b>Water&shy;fowl <br>closes</b> PM <small>at sunset</small></th></tr></thead>\n'
                f'<tbody>{rows}</tbody></table>' + (f'<p class="nt">{note}</p>' if note else "") + "</div>")

    def area(a, name):
        paper = (f'<p class="po"><b>Wisconsin shooting hours {Y}, {name} area, Zone {Z}</b><br>{span("ad", "The same as")} the Wisconsin DNR’s {Y} charts, which are for Zone A. '
                 "Opens: 30 minutes before sunrise, except teal, which opens at sunrise in the early teal season (usually September 1–9), 30 minutes after the time here. Deer closes: 20 minutes after sunset, also bear, small game and fall turkey. Waterfowl closes: at sunset, also spring turkey. "
                 "Not a DNR page. wishootinghours.com/chart/</p>")
        half = lambda ms: f'<div class="half">{paper}\n' + "\n".join(month(a, name, m) for m in ms) + "\n</div>"
        jump = "".join(f'<a href="#{a.lower()}{m + 1}">{n[:4 if m == 8 else 3]}</a>' for m, n in enumerate(MONTHS))
        return (f'<section class="ar full" id="area{a}"><h2>{name} area, {Y}</h2>\n<nav class="ms" aria-label="Months, {name} area">{jump}</nav>\n<div class="m3">{half(range(6))}\n{half(range(6, 12))}</div>\n</section>')

    button = lambda k, v, text, on: f'<button type="button" data-{k}="{v}" aria-pressed="{str(on).lower()}">{text}</button>'
    group = lambda label, bs: f'<div class="sg" role="group" aria-label="{label}">{"".join(bs)}</div>'
    ext = lambda n, text: f'<a href="https://dnr.wisconsin.gov/node/{n}" target="_blank" rel="noopener">{text}</a>'
    panel = "\n".join([
        f'<h1>Wisconsin shooting hours chart, {Y}</h1><p class="lead">Every time from the DNR’s Northern and Southern charts. <span class="live" id="now" role="status">These are Zone A’s times. Pick your area and zone.</span>'
        f'<span class="still">The times below are for Zone A. For another zone, add its minutes to every time: {", ".join(f"{z} {n}" for z, n, _ in zs[1:])}.</span></p>',
        '<div class="rt live"><div class="pr">' + group("Area", [button("area", a, n, a == "N") for a, n in AREAS])
        + (group("Year", [button("year", v, v, v == y) for v in reversed(years)]) if len(years) > 1 else "") + "</div>"
        + group("Zone", [button("zone", z, f'{z}<small><span class="vh"> </span>+{n}<span class="vh"> minutes</span></small>', z == "A") for z, n, _ in zs])
        + '<button type="button" id="td">Go to today</button></div>'])
    main = "\n".join([
        *(area(a, n) for a, n in AREAS),
        '<div class="hw"><p class="vh" id="say" role="status"></p><p class="nt"><b>Opens</b> is 30 minutes before sunrise for deer, ducks and the rest, except teal, which opens at sunrise in the early teal season. '
        "<b>Deer closes</b> is 20 minutes after sunset, also for bear, small game and fall turkey. <b>Waterfowl closes</b> is at sunset, for ducks, geese and spring turkey.</p>"
        '<div class="tl live"><button type="button" class="qt" id="pr">Print</button></div></div>',
        f'<details class="zn"><summary><h2>Which area and zone am I in?</h2>{src("arrow-down.svg").strip()}</summary>'
        f"<p>Your county decides the area. Northern is {NORTHERN}. Southern is the rest. Each zone to the west adds 4 minutes to every time.</p>" + zone_table()
        + '<p><a href="../zones/">Find your zone by town</a> on the zone map page.</p></details>',
        f'<p class="src">Source: the Wisconsin DNR’s {" and ".join(years)} charts for {ext(119961, "deer, bear, small game and fall turkey")} and for {ext(119966, "waterfowl and spring turkey")}. This isn’t a DNR page.</p>'])
    js = src("chart.js").replace("__CHART_DATA__", json.dumps(pack, separators=(",", ":"))).replace("__MONTHS__", json.dumps(MONTHS, separators=(",", ":"))).replace("__CHART_ADD__", json.dumps({z: n for z, n, _ in zs}, separators=(",", ":")))
    return Page("chart/", c["title"], c["description"], c["link"], "2026-12-23", panel, main, css=src("chart.css"), script=js.strip(), tab="Chart", foot=f"{y} chart")


# /zones/: the map is drawn here, from the same outline, county and area lines as the hours page's small map (its units, times 4).
# Its cities, and where each name goes from the dot: right of it, or left where the shore on the right would be hidden.
MAP_TOWNS = {"Superior": (13, 11), "Hudson": (13, 11), "Eau Claire": (13, 11), "Wausau": (13, 11), "Green Bay": (-13, 14), "La Crosse": (13, 11), "Madison": (13, 11), "Milwaukee": (13, 11)}
geo = lambda f: json.loads((ROOT / "data" / f).read_text(encoding="utf-8"))
MX, MY = (lambda lon: (lon + 92.95) * 113.6), (lambda lat: (47.15 - lat) * 160)   # lon negative west


def line(points: list, close: bool = False) -> str:
    """[lon, lat] points as an SVG path in whole units: the first absolute, the rest steps; points that round to the last one drop out."""
    p = []
    for lon, lat in points:
        q = (round(MX(lon)), round(MY(lat)))
        if not p or q != p[-1]:
            p.append(q)
    if len(p) < 2:
        return ""
    return f"M{p[0][0]} {p[0][1]}l" + " ".join(f"{b[0] - a[0]} {b[1] - a[1]}" for a, b in zip(p, p[1:])).replace(" -", "-") + ("z" if close else "")


def zone_map(places: list) -> str:
    """The map as inline SVG: the Northern area shaded, county lines, the area line, the zone lines with their letters and minutes, a few cities."""
    land = "".join(line(r, True) for r in geo("wi-outline.json")["rings"])
    area, co = geo("area-line.json")["line"], geo("wi-counties.json")
    north = line(area + [[-86, area[-1][1]], [-86, 48], [-93.5, 48], [-93.5, area[0][1]]], True)
    used = [0] * len(co["arcs"])
    for _, rings, _ in co["counties"]:
        for i in (i for r in rings for i in r):
            used[~i if i < 0 else i] += 1
    inner = ""
    for a, n in zip(co["arcs"], used):   # the lines two counties share; an arc is a start, then steps, in 1/1000 degree
        pts = [[a[0], a[1]]]
        for i in range(2, len(a), 2):
            pts.append([pts[-1][0] + a[i], pts[-1][1] + a[i + 1]])
        inner += line([[x / 1e3, y / 1e3] for x, y in pts]) if n > 1 else ""
    ends = [-92.95, -92, -91, -90, -89, -88, -86.75]   # the middle of A and F is the land's, not the drawing's
    # A zone's letter and minutes, in a group with its column, which zones.js shows for the zone of the town picked or the saved spot.
    letters = "".join(f'<g id="z{z}"><path class="hi" d="M{max(-12, MX(a)):.0f} -88H{min(748, MX(b)):.0f}V842H{max(-12, MX(a)):.0f}z"/>'
                      f'<text class="z" x="{(MX(a) + MX(b)) / 2:.0f}" y="-40">{z}</text><text class="m" x="{(MX(a) + MX(b)) / 2:.0f}" y="-6">+{n}</text></g>'
                      for (z, n, _), a, b in zip(reversed(zones()), ends, ends[1:]))
    lines = "".join(f'<path class="zl" d="M{MX(x):.0f} -84V842"/><text class="m" x="{MX(x):.0f}" y="872">{-x}° W</text>' for x in ends[1:-1])
    at = {p[0]: (MX(-p[3]), MY(p[2])) for p in places if p[0] in MAP_TOWNS and p[4] < 3}
    towns = "".join(f'<circle cx="{at[t][0]:.0f}" cy="{at[t][1]:.0f}" r="7"/><text class="in{" e" if dx < 0 else ""}" x="{at[t][0] + dx:.0f}" y="{at[t][1] + dy:.0f}">{t}</text>' for t, (dx, dy) in MAP_TOWNS.items())
    return ('<svg class="zmap" viewBox="-14 -90 764 970" role="img" aria-labelledby="mapt" aria-describedby="mapd"><title id="mapt">Map of Wisconsin’s shooting hours areas and zones</title>'
            f'<defs><clipPath id="wi"><path d="{land}"/></clipPath></defs><path class="land" d="{land}"/><g clip-path="url(#wi)"><path class="north" d="{north}"/><path class="cl" d="{inner}"/>'
            f'<path class="al" d="{line(area)}"/></g><path class="ol" d="{land}"/>{letters}{lines}<text class="in a" x="300" y="205">Northern area</text><text class="in a" x="300" y="604">Southern area</text>{towns}</svg>')


def zone_of(lon: float) -> str:   # zoneFor() in src/shared.js
    return "ABCDEF"[max(0, min(5, int(lon) - 87))]


def points(p: list) -> list:
    """A town's two points, (county, lat, lon): [where its hours are from, the other one] (otherAt() in src/shared.js)."""
    _, county, lat, lon, _, *more = p
    return [(county, lat, lon), ((more[3:4] or [""])[0] or county, round(lat + more[1] / 1000, 3), round(lon + more[2] / 1000, 3)) if len(more) > 2 else (county, lat, lon)]


def north_counties() -> set:
    return set(re.findall(r"'([^']+)'", re.search(r"const NORTH=new Set\(\[(.*?)\]\)", (ROOT / "src" / "template.html").read_text(encoding="utf-8")).group(1)))


def two_sides(p: list) -> list:
    """The area and zone of a town's two points."""
    north = north_counties()
    return [("N" if c in north else "S") + zone_of(x) for c, _, x in points(p)]


def across(places: list) -> dict:
    """The towns with a zone or area line between them and the middle of their ZIP area, for /deer/ (townOff() in src/seasons.js, TC1): {name + area + zone
    as saved: [the zone line's degree or 0, 1 = across the area line]}, for the hours it has now and those a phone may still have. Of two towns with
    one name, area and zone the first counts, as on the hours page."""
    out, old = {}, {}
    for p in places:
        a, b = two_sides(p)
        said = [87 + max("ABCDEF".index(a[1]), "ABCDEF".index(b[1])) if a[1] != b[1] else 0, int(a[0] != b[0])]
        out.setdefault(p[0] + a, said)
        old.setdefault(p[0] + b, said)
    return {k: v for k, v in (old | out).items() if any(v)}


def town_moves(places: list) -> str:
    """src/site/moved.js for the head script of the pages that read the saved zone: the towns whose hours moved with build.py's HOURS_AT_CENTRES (their rows end in 1 and lead back
    to the ZIP area). "" while it is off. Stops on a name that wouldn't tell which town a phone has saved."""
    out, sides = [], [(p[0], *two_sides(p)) for p in places if p[9:] == [1]]
    for name, now, was in sides:
        if now != was:
            if any(s[:2] == (name, was) for s in sides) or any(m[:2] == [name, was] for m in out):
                sys.exit(f"{name}: two towns by that name had the same area and zone")
            out.append([name, was, now])
    return src("moved.js").replace("__MOVES__", json.dumps(out, ensure_ascii=False, separators=(",", ":"))) if out else ""


def towns(places: list) -> list:
    """The town list for /zones/' search, answered here by the hours page's rules for a town (choose() in src/template.html): [name, county,
    area, zone, the zone line it is close to or 0, 1 = within 5 km of the area line, other spellings]. Close = the town or the middle of its ZIP
    area is, or the line runs between them."""
    north = north_counties()
    area, k = geo("area-line.json")["line"], 0.71

    def km(lat, lon):   # lineKm() in src/shared.js
        best, px = 1e9, -lon * k
        for (x0, y0), (x1, y1) in zip(area, area[1:]):
            ax, dx, dy = x0 * k, (x1 - x0) * k, y1 - y0
            d = dx * dx + dy * dy
            t = max(0, min(1, ((px - ax) * dx + (lat - y0) * dy) / d)) if d else 0
            best = min(best, ((px - ax - t * dx) ** 2 + (lat - y0 - t * dy) ** 2) ** .5)
        return best * 111
    out = []
    for p in places:
        (county, lat, lon), (there, lat2, lon2) = points(p)
        zone, near = zone_of(lon), [int(x + .5) for x in (lon, lon2) if abs(x - int(x + .5)) < 0.06 and 87.5 < x < 92.5]
        line = int(max(lon, lon2)) if zone_of(lon2) != zone else (near + [0])[0]
        out.append([p[0], county, "N" if county in north else "S", zone, line, int(min(km(lat, lon), km(lat2, lon2)) < 5 or (there in north) != (county in north)), *[a for a in p[5:6] if a]])
    return out


def by_size(places: list) -> list:
    """towns() with the larger towns first (the tiers of build.py), so "Wau" finds Wausau first."""
    return [t for _, t in sorted(zip(places, towns(places)), key=lambda x: x[0][4])]


def near_lines(places: list) -> dict:
    """The towns near a zone or area line, or really across one, for the saved spot on /zones/: {name + area + zone as saved: [the zone line's
    degree or 0, 1 = near the area line]}, the two warnings of towns(), and those of across() for a phone that still has a moved town's old area and zone. Of two towns with one name, area and zone the first counts, as on the hours page."""
    out = {}
    for name, _, area, zone, zone_line, area_line, *_ in towns(places):
        out.setdefault(name + area + zone, [zone_line, area_line])
    return {k: v for k, v in (across(places) | out).items() if any(v)}


def zones_page(ctx: dict) -> Page:
    """/zones/: the search in the panel, with the answer for the town picked or the saved spot; the map; the table. The town list is a file of its own, asked for only when the search is used."""
    c = ctx["copy"]["zones"]
    js = src("zones.js").replace("__ADD__", json.dumps({z: n for z, n, _ in zones()}, separators=(",", ":"))).replace("__EDGE__", json.dumps(near_lines(ctx["places"]), ensure_ascii=False, separators=(",", ":")))
    find = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13M15.5 15.5 21 21"/></svg>')
    panel = "\n".join([
        '<h1>Wisconsin shooting hours zone map</h1><p class="lead">Your county decides the Northern or Southern chart. How far west you are decides the minutes to add.</p>',
        '<div class="live" id="ans" tabindex="-1"><p class="wn" id="wz" hidden></p><p class="wn" id="wa" hidden></p><p class="dy"><b id="who"></b><small id="own"></small></p>'
        '<div class="tm"><div><small>Zone</small><b id="zn"></b></div><div><small>Area</small><b class="m" id="ar"></b><small>Add to every time</small><b class="m" id="mi"></b></div></div></div>',
        f'<div class="rt live" id="find"><label for="q">Find your zone by town</label><div class="fd">{find}<input id="q" type="search" placeholder="Your town, like Wausau" autocomplete="off" autocapitalize="words" spellcheck="false" enterkeyhint="search"></div>'
        '<div id="list"></div><p class="vh" id="say" role="status"></p></div>'])
    main = "\n".join([
        '<div class="col">',
        f'<figure>{zone_map(ctx["places"])}<figcaption><ul class="key"><li><i class="kn"></i>Northern area</li><li><i></i>Southern area</li><li><i class="ka"></i>Area line</li><li><i class="kd"></i>Zone lines</li><li id="kz" hidden><i class="kz"></i><span></span></li></ul>'
        f'<details><summary><span>Which counties are Northern?</span>{src("arrow-down.svg").strip()}</summary><p id="mapd">The shaded part is the Northern area: {NORTHERN}. The rest is the Southern area. The thick line between them follows county lines. '
        "The dashed lines run north to south, one degree apart, and split the state into Zone F in the west to Zone A in the east. The number under each letter is the minutes to add.</p></details></figcaption></figure>",
        "</div>", '<div class="aside">',
        f'<section><h2>Minutes to add</h2><div class="sc">{zone_table()}</div><p class="nt">The DNR’s charts are for Zone A. The minutes go on opening and closing times alike.</p>'
        '<a class="qt" id="tochart" href="../chart/"><span>See the chart for your zone</span></a></section>',
        f'<p class="nt">A town’s zone comes from the center of {"the town" if ctx["at_centres"] else "its ZIP code"}, so check the map if you hunt far from town. This isn’t a DNR page. The <a href="https://dnr.wisconsin.gov/node/119956" target="_blank" rel="noopener">DNR’s regulations</a> have the official zone map.</p>', "</div>"])
    return Page("zones/", c["title"], c["description"], c["link"], "2026-12-23", panel, main, two=True, css=src("zones.css"), tab="Zones", foot="Zone map", script=js.strip(),
                files={"towns.json": json.dumps(by_size(ctx["places"]), ensure_ascii=False, separators=(",", ":"))})


def deer(ctx: dict) -> Page:
    """/deer/: the rule, today's and tomorrow's times (src/site/deer.js, from the saved spot), and opening day of the gun season in the
    newest DNR chart's year in every zone. The date and whether it is only expected come from data/season-dates.json."""
    c, D, y = ctx["copy"]["deer"], ctx["data"], str(max(ctx["charts"]))
    deer_rows = [s for s in geo("season-dates.json") if s["kind"] == "big" and re.search(r"\bdeer\b", s["season"])]
    gun = [s for s in deer_rows if s["season"] == "Gun deer" and s["area"] == "statewide" and s["open"][:4] == y]
    if len(gun) != 1:
        sys.exit(f"/deer/: data/season-dates.json needs one statewide Gun deer row for {y}, it has {len(gun)}")
    day, est = dt.date.fromisoformat(gun[0]["open"]), gun[0]["status"] != "published"
    metro = next((s for s in deer_rows if s["season"] == "Gun deer (metro)" and s["open"][:4] == y and s["close"] > gun[0]["close"]), None)
    md = metro and dt.date.fromisoformat(metro["close"])
    later = f'<span id="metro"> {metro["label"].removesuffix(" only")} run to {MONTHS[md.month - 1]} {md.day}{" (expected)" if metro["status"] != "published" else ""}.</span>' if metro else ""
    # Every zone's hours that day in one table: AM and PM are in the headings, because every opening is before noon and every closing after it.
    at = lambda a, n: [m + n for m in D[y]["big"][a][day.month - 1][day.day - 1]]
    if any(not at(a, n)[0] < 720 <= at(a, n)[1] for a, _ in AREAS for _, n, _ in zones()):
        sys.exit("/deer/: a time on opening day isn't AM for opening and PM for closing, as the table's headings say")
    hour = lambda m: clock(m).split(" ")[0]
    table = ('<table class="t"><thead><tr class="gr"><td></td>' + "".join(f'<th scope="colgroup" colspan="2">{n} area</th>' for _, n in AREAS) + '</tr><tr><th scope="col">Zone</th>'
             + '<th scope="col"><b>Opens</b> AM</th><th scope="col"><b>Closes</b> PM</th>' * 2 + "</tr></thead><tbody>"
             + "".join(f'<tr><th scope="row" data-z="{z}">{z}</th>' + "".join(f'<td data-z="{a}{z}">{hour(m)}</td>' for a, _ in AREAS for m in at(a, n)) + "</tr>" for z, n, _ in zones()) + "</tbody></table>")
    rule = "Deer hours run from 30 minutes before sunrise to 20 minutes after sunset, for bow, crossbow, gun and muzzleloader. It’s 20 minutes after sunset, not&nbsp;30."
    panel = "\n".join([
        f'<h1>Wisconsin deer hunting hours</h1><p class="lead still">{rule}</p>',
        '<div class="live" id="today"><p class="exlbl" id="eg">Example: Northern area, Zone E (Eau Claire area).</p>'
        '<p class="wn" id="est" hidden></p><p class="wn" id="edge" hidden></p><p class="wn" id="ended" hidden>Hours are over for today.</p>'
        '<p class="dy"><b id="day"></b><small id="date"></small></p>'
        '<div class="tm"><div><small>Opens</small><b id="o"></b><small>30 min before sunrise</small></div><div><small>Closes</small><b id="c"></b><small>20 min after sunset, not&nbsp;30</small></div></div></div>',
        f'<div class="rt sp live">{spot_link("Set your spot<small>On the hours page, to see your own times</small>")}</div>'])
    tag = '<span class="tg">Expected</span>' if est else ""
    # The saved spot's row, as wide as deer.js will fill it (its own name, times like these), so it wraps the same way; not shown before that (deer.css).
    yo = ('<div class="yo" id="yo" hidden><span>Your zone<small>Northern area, Zone E</small></span><b>' + " to ".join(clock(m).replace(" ", "&nbsp;") for m in at("N", dict((z, n) for z, n, _ in zones())["E"])) + "</b></div>"
          "<script>try{const p=localStorage.getItem('wiPlace');if(p)document.getElementById('yo').firstChild.firstChild.data=p}catch(e){}</script>")
    out = lambda href, text: f'<a href="{href}" target="_blank" rel="noopener">{text}</a>'
    main = "\n".join([
        '<div class="col">',
        f'<section id="gun"><h2>Gun deer opening day, {y}</h2><p class="dt">{day:%A}, {day:%b} {day.day}{tag}</p>'
        f'<p class="nt">{"The DNR hasn’t published this date yet, so check it before you go." if est else "This is the DNR’s published date."}</p><p id="past" hidden>The statewide season is over.{later}</p>'
        f'{yo}<div class="sc">{table}</div>{row("../zones/", "Which zone am I in?")}</section>', "</div>", '<div class="aside">',
        f'<section class="live"><div id="open"></div><p class="nt">Not every season is listed. {out(DNR_DATES, "See the DNR’s dates")}</p></section>',
        f"<section><h2>Every deer season, the same hours</h2><p>{rule}</p><p>The DNR has one shooting hours chart for deer. It covers the archery, crossbow, gun and muzzleloader seasons, the youth hunt, the December antlerless-only hunt and the holiday hunt.</p>"
        f'{row("../chart/", f"Every day of {y}")}<p class="nt">Source: the Wisconsin DNR’s {y} {out("https://dnr.wisconsin.gov/node/119961", "charts for deer, bear, small game and fall turkey")}. This isn’t a DNR page.</p></section>', "</div>"])
    js = src("deer.js").replace("__LIGHT_JS__", src("light.js").rstrip()).replace("__OPENS__", str(day))
    for k, v in (("__DATA__", {yr: {a: packed(D[yr]["big"][a]) for a, _ in AREAS} for yr in D}), ("__EST__", [str(x) for x in ctx["estimated"]]), ("__ADD__", {z: n for z, n, _ in zones()}),
                 ("__EDGE__", across(ctx["places"])), ("__SEASONS__", [[s["season"], s["label"], s["open"], s["close"], int(s["status"] == "published")] for s in deer_rows])):
        js = js.replace(k, json.dumps(v, ensure_ascii=False, separators=(",", ":")))
    return Page("deer/", c["title"], c["description"], c["link"], "2026-12-23", panel, main, tab="Deer", foot="Deer hours", light=True, two=True, css=src("deer.css"), script=js.replace("__CLOSED__", gun[0]["close"]).replace("__METRO__", metro["close"] if metro else "").strip())


# The groups of /seasons/, in its order; every season of data/season-dates.json is in exactly one.
SEASON_GROUPS = (("Deer", r"\bdeer\b"), ("Bear and elk", r"\b(bear|elk)\b"),
                 ("Turkey and birds", r"\b(turkey|duck|teal|goose|pheasant|grouse|partridge|quail|crow|woodcock|dove|snipe|rail)\b"),
                 ("Small game", r"squirrel|rabbit|bobcat"), ("Predators and other animals", r"coyote|raccoon|\bfox\b(?! squirrel)|opossum"))
DNR_DATES = "https://dnr.wisconsin.gov/topic/hunt/dates.html"


def src_part(f: str) -> str:
    """A file of src/ that several pages paste in."""
    return (ROOT / "src" / f).read_text(encoding="utf-8").rstrip()


def season_table() -> list:
    """The rows of data/season-dates.json for the hours page and /seasons/. A season with no closed time gets dates far away on both sides."""
    return [r | {"open": "2000-01-01", "close": "9999-12-31"} if r.get("all_year") else r for r in geo("season-dates.json")]


def season_name(r: dict) -> str:
    """A row's season as the pages say it: every goose row is for all wild geese (NR 10.01(1)), so Goose."""
    return r["season"].replace("Canada goose", "Goose")


def seasons_js() -> str:
    """src/seasons.js with the zones of the hunter's spot in it (src/season-zones.js, which the land map has too)."""
    return src_part("seasons.js").replace("__ZONES_JS__", src_part("season-zones.js"))


def group_names() -> list:
    """The headings of /seasons/: "Bear and elk" names only the ones that have a row."""
    has = [w for w in ("bear", "elk") if any(re.search(rf"\b{w}\b", r["season"], re.I) for r in geo("season-dates.json"))]
    return [" and ".join(has).capitalize() or g if g == "Bear and elk" else g for g, _ in SEASON_GROUPS]


def season_list() -> list:
    """season_table() for /seasons/: "g" = its group."""
    keep, out = ("label", "zone", "region", "kind", "open", "close", "status", "opens_9am", "closed_counties", "hours", "permit", "bow_hours"), []
    for r in season_table():
        g = [i for i, (_, x) in enumerate(SEASON_GROUPS) if re.search(x, r["season"], re.I)]
        if len(g) != 1:
            sys.exit(f"/seasons/: {r['season']!r} is in {len(g)} groups of SEASON_GROUPS, it must be in one")
        out.append({"season": season_name(r), "g": g[0]} | {k: r[k] for k in keep if k in r})
    return sorted(out, key=lambda r: (r["close"] > "9", r["open"], r["season"]))


def bow_gap(rows: list, year: int) -> str:
    """The first day of a chart year, from the bear opener (the first Wednesday after Labor Day, NR 10.01(3)(g)) to Dec 31, that no bear or statewide row with
    bow_hours covers, or "". A row for some units never counts, also while it has no `zone` yet. On such a day /seasons/ would say "No set hours" without the deer hours a bow or crossbow has."""
    labor = next(d for d in (dt.date(year, 9, n) for n in range(1, 8)) if d.weekday() == 0)
    on = [(r["open"], r["close"]) for r in rows if r.get("bow_hours") and (r["season"] == "Bear" or r["area"] == "statewide")]
    days = (str(labor + dt.timedelta(n)) for n in range(2, (dt.date(year, 12, 31) - labor).days + 1))
    return next((d for d in days if not any(a <= d <= b for a, b in on)), "")


def seasons_page(ctx: dict) -> Page:
    """/seasons/: every season open today, with its last day and today's hours at the saved spot. Which are open is worked out on the phone (src/seasons.js,
    the hours page's code); the HTML has every season's dates, which the script folds away."""
    c, D, rows = ctx["copy"]["seasons"], ctx["data"], season_list()
    if [d for y in D for a, _ in AREAS for big, bird in zip(D[y]["big"][a], D[y]["bird"][a]) for d in zip(big, bird) if [d[0][0], d[0][1] - 20] != list(d[1])]:
        sys.exit("/seasons/: waterfowl hours no longer end 20 minutes before deer hours on every day, and src/site/seasons.js counts on it")
    if gap := bow_gap(geo("season-dates.json"), max(ctx["charts"])):
        sys.exit(f"/seasons/: no bear or statewide archery deer row with bow_hours in data/season-dates.json covers {gap}; add that year's rows (expected, by the state's rule, until the DNR publishes them)")
    night = {r["hours_url"] for r in geo("season-dates.json") if r.get("hours") == "none"}
    if len(night) != 1:
        sys.exit(f"/seasons/: the seasons with no set hours need one DNR source, they have {len(night)}")
    day = lambda iso, year=True: f"{(d := dt.date.fromisoformat(iso)):%b}&nbsp;{d.day}" + f", {d.year}" * year
    dates = lambda r: "All year" if r["close"] > "9" else f'{day(r["open"], r["open"][:4] != r["close"][:4])} to {day(r["close"])}'
    line = lambda r: (f'<li class="r" data-to="{r["close"]}"><span>{esc(r["season"])}'
                      + "".join(f"<small>{esc(x)}</small>" for x in (r["label"], "Permit needed" if r.get("permit") and "permit" not in r["label"] else "", "Expected, not yet published" if r["status"] != "published" else "") if x)
                      + f"</span><i>{dates(r)}</i></li>")
    every = "\n".join(f'<div><h3>{esc(g)}</h3>\n<ul class="rows">' + "\n".join(map(line, G)) + "</ul></div>" for i, g in enumerate(group_names()) if (G := [r for r in rows if r["g"] == i]))
    out = lambda href, text: f'<a href="{href}" target="_blank" rel="noopener">{text}</a>'
    panel = "\n".join([
        f'<h1><span id="head">{esc(c["h1"])}</span></h1><p class="lead still">{esc(c["lead"])}</p>',
        '<div class="live"><div id="warn"></div><p class="lead" id="day">&nbsp;</p><p class="lead" id="own" hidden></p></div>',
        f'<div class="rt sp live">{spot_link("Set your spot<small>For today’s hours and your own zones</small>")}</div>'])
    main = "\n".join([
        '<div class="col">', '<div id="today" hidden><div id="list"></div></div>',
        f'<details id="dates" open><summary><h2>All season dates</h2>{src("arrow-down.svg").strip()}</summary>\n{every}\n</details>', "</div>", '<div class="aside">',
        '<section id="next" class="live" hidden><h2>Opens next</h2><ul class="rows"></ul></section>',
        '<section><h2>Check before you go</h2><div id="notes"></div>'
        f'<p class="nt">Some state parks, wildlife areas and federal land have their own hours. {out("https://dnr.wisconsin.gov/topic/hunt/regulations.html", "DNR regulations")}</p>'
        f'<p class="nt">“No set hours”: see the {out(night.pop(), "DNR’s night hunting rules")}.</p>'
        f'<p class="nt">Not every season is listed: trapping, falconry, elk and snowshoe hare aren’t. {out(DNR_DATES, "See the DNR’s dates")}</p></section>', "</div>"])
    js, co, home = src("seasons.js"), geo("wi-counties.json"), sorted({p[1] for p in ctx["places"]})   # home: the towns' counties, each named once
    fills = {"__SHARED__": src_part("shared.js").split("// Visit counts (AN2)")[0].rstrip(), "__SEASONS_JS__": seasons_js().replace("__ZONES__", packed_json(geo("season-zones.json")["sets"])),
             "__NORTH__": re.search(r"(?m)^const NORTH=new Set\(\[.*?\]\);", src_part("template.html")).group(0), "__SEASONS__": packed_json(rows), "__EST__": packed_json([str(y) for y in ctx["estimated"]]),
             "__PLACES__": packed_json([[p[0], home.index(p[1]), *p[2:5], *([0, *p[6:]] if len(p) > 6 else [])] for p in ctx["places"]]), "__TOWN_COUNTIES__": packed_json(home), "__COUNTIES__": packed_json({"a": co["arcs"], "c": co["counties"]}),
             "__DATA__": packed_json({y: {a: packed(D[y]["big"][a]) for a, _ in AREAS} for y in D}), "__GROUPS__": packed_json(group_names())}
    js = strip_comments.js(re.sub("|".join(fills), lambda m: fills[m.group(0)], js))
    return Page("seasons/", c["title"], c["description"], c["link"], "2026-12-23", panel, main, days=False, tab="Seasons", foot="Open seasons", two=True, css=src("seasons.css"), script=js.strip())


def packed_json(v) -> str:
    """JSON for a page's script."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def privacy(ctx: dict) -> Page:
    """/privacy.html: the words are src/privacy.html, its long parts in rows that are open in the HTML (privacy.js folds them). The app stores
    and old links have this address, so it stays a file at the root. Its sitemap date is the page's own "Updated" line."""
    main = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8").strip()
    upd = re.search(r"<br>Updated (\w+ \d+, \d{4})</p>", main)
    if not upd:
        sys.exit("src/privacy.html: no “Updated <month day, year>” line under the title")
    head, body = main.removeprefix("<div>").split("</div>\n", 1)
    return Page("privacy.html", "Privacy · WI Shooting Hours", "Privacy policy for WI Shooting Hours: no accounts, no ads, no cookies, and nothing you type is sent to us.",
                "Privacy", dt.datetime.strptime(upd.group(1), "%B %d, %Y").date().isoformat(), head, body.replace("</summary>", src("arrow-down.svg").strip() + "</summary>"),
                days=False, css=src("privacy.css"), script=src("privacy.js").strip())


MOVED = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title>
<link rel="canonical" href="__URL__"><meta http-equiv="refresh" content="0;url=__TO__">
</head><body><p><a href="__TO__">__TITLE__</a></p></body></html>
"""

PAGES = [seasons_page, chart, zones_page, deer, questions, privacy]   # in the order of the links under the hours page's Next days and of the footer's More; TABS has the row's


def pages(ctx: dict) -> list:
    return [f(ctx) for f in PAGES]


def build(ctx: dict, live: list) -> None:
    """Write every page to dist/<path>/index.html (a file to dist/<path>) and add its line to dist/sitemap.xml (copied from src/ before this). ctx: "copy"
    (seo_copy), "data" (the hours: D[year][kind][area][month][day] = [open, close], Zone A minutes), "places" (build_places()), "charts" (the years with a
    DNR chart), "estimated" (the years without one); live = pages(ctx)."""
    for p in live:
        out = ROOT / "dist" / (p.path + "index.html" * p.path.endswith("/"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(plain_colors(frame(p, live, ctx["copy"]["image_alt"], town_moves(ctx["places"]))), encoding="utf-8")
        for f, text in p.files.items():
            (out.parent / f).write_text(text, encoding="utf-8", newline="\n")
        if not p.path.endswith("/"):
            continue
        # Its address without the last slash: CloudFront answers /questions with questions.html (only /map has a redirect there).
        (ROOT / "dist" / (p.path.rstrip("/") + ".html")).write_text(MOVED.replace("__TITLE__", esc(p.title)).replace("__URL__", SITE + p.path)
                                                                    .replace("__TO__", p.path.rstrip("/").rsplit("/", 1)[-1] + "/"), encoding="utf-8")
    m = ROOT / "dist" / "sitemap.xml"
    lines = "".join(f"  <url><loc>{SITE}{p.path}</loc><lastmod>{p.changed}</lastmod></url>\n" for p in live)
    m.write_text(m.read_text(encoding="utf-8").replace("</urlset>", lines + "</urlset>"), encoding="utf-8")
