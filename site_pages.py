"""The site's plain pages (docs/home-page.md, Plain pages): one frame (src/site/) and the pages in it. build.py calls build().

To add a page: write a function that takes the context (ctx) and returns a Page, and name it in PAGES. The frame gives it the
header, the footer with its links, the style, the lettering, canonical and share tags, breadcrumb data and its sitemap line.
The other plain pages' footers and the hours page (under Next days) link to it from that build on, and to nothing that isn't built.
"""
import datetime as dt, html, json, re, sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).parent
SITE = "https://wishootinghours.com/"
FAQ_GROUPS = ("Rules", "Zones and charts", "Land map")   # the headings on /questions/; an entry in src/seo.json names one ("group")

esc = lambda x: html.escape(x, quote=True)
src = lambda f: (ROOT / "src" / "site" / f).read_text(encoding="utf-8")
ld = lambda o: '<script type="application/ld+json">' + json.dumps(o, ensure_ascii=False).replace("</", "<\\/") + "</script>"


@dataclass
class Page:
    path: str      # its folder under the site, with the slash: "questions/" is https://wishootinghours.com/questions/
    title: str     # plain text, 60 characters at most
    desc: str      # plain text, 155 characters at most
    link: str      # what a link to it says, and its name in the breadcrumb data (plain text)
    changed: str   # the date its words or numbers last changed (ISO), for the sitemap: change it with them
    main: str      # HTML inside <main>: one <h1>, then <section>s. Links up to the site root start with root(path)
    ld: list = field(default_factory=list)   # more structured data (dicts), only for what the page shows
    days: bool = True  # linked under the hours page's Next days
    css: str = ""  # the page's own rules, after the shared style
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


def header(up: str = "", home: bool = False) -> str:
    """The site header for a page `up` ("../") from the root."""
    return (src("header.html").replace("__HOME__", up or "./").replace("__ROOT__", up)
            .replace("__HERE__", ' aria-current="page"' if home else ""))


def frame(p: Page, live: list, image_alt: str) -> str:
    """A page in the frame. live = every page in this build, for the footer's links."""
    up, url = root(p.path), SITE + p.path
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Wisconsin shooting hours", "item": SITE},
        {"@type": "ListItem", "position": 2, "name": p.link, "item": url}]}
    links = ([row(up, "Today’s shooting hours")] + [row(up + o.path, o.link) for o in live if o.path != p.path]
             + [row(up + "map/", "Hunting land map"), row(up + "privacy.html", "Privacy")])
    parts = {"__TITLE__": esc(p.title), "__DESC__": esc(p.desc), "__URL__": url, "__IMAGE_ALT__": esc(image_alt),
             "__JSONLD__": "\n".join(map(ld, [crumbs] + p.ld)), "__SITE_HEAD__": src("head.html"), "__SITE_CSS__": src("site.css"),
             "__PAGE_CSS__": p.css, "__SITE_HEADER__": header(up), "__MAIN__": p.main,
             "__SITE_FOOTER__": src("footer.html").replace("__LINKS__", "\n".join(links))}
    out = re.sub("|".join(parts), lambda m: parts[m.group(0)], src("page.html")).replace("__ROOT__", up)
    return out.replace("</body></html>", (f"<script>\n{p.script}\n</script>\n" if p.script else "") + "</body></html>")


def questions(ctx: dict) -> Page:
    """/questions/: the FAQ entries of src/seo.json that say "questions" or "both", in closed rows under three headings."""
    c = ctx["copy"]
    q, faq = c["questions"], faq_on(c, "questions")
    main = (f'<div><h1>{esc(q["h1"])}</h1><p class="lead">{esc(q["lead"])} Today’s times for your zone are on the <a href="../">hours page</a>.</p></div>\n'
            + "\n".join(f"<section><h2>{g}</h2>\n{faq_rows([f for f in faq if f['group'] == g], c['faq_links'], 'questions/')}\n</section>" for g in FAQ_GROUPS))
    return Page("questions/", q["title"], q["description"], "Questions about shooting hours", "2026-12-23", main, [faq_ld(faq)], days=False)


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


def chart(ctx: dict) -> Page:
    """/chart/: every time of the newest DNR chart in the built HTML (Zone A, both areas, a table a month); src/site/chart.js adds the
    zone's minutes and switches area and year. The years are the CHART_YEARS newest charts', never an estimated one."""
    c, D, years = ctx["copy"]["chart"], ctx["data"], [str(y) for y in sorted(ctx["charts"])[-CHART_YEARS:]]
    y, zs, b36 = years[-1], zones(), lambda n: "0123456789abcdefghijklmnopqrstuvwxyz"[n // 36] + "0123456789abcdefghijklmnopqrstuvwxyz"[n % 36]
    pack = {}
    for yr in years:
        for a, _ in AREAS:
            big, bird = ([d for mo in D[yr][k][a] for d in mo] for k in ("big", "bird"))
            if [[o, x - 20] for o, x in big] != [list(d) for d in bird]:
                sys.exit(f"/chart/: {yr} {a}: waterfowl doesn't open with deer and close 20 minutes earlier every day; chart.js counts on it")
            pack.setdefault(yr, {})[a] = "".join(b36(o) + b36(x) for o, x in big)
    span = lambda cls, x: f'<span class="{cls}">{x}</span>'
    Y, Z = span("yr", y), span("z", "A")

    def month(a, name, m):
        big, bird = D[y]["big"][a][m], D[y]["bird"][a][m]
        rows = "\n".join(f"<tr><th scope=row>{dt.date(int(y), m + 1, d + 1):%a} {d + 1}<td>{clock(o)}<td>{clock(x)}<td>{clock(bird[d][1])}" for d, (o, x) in enumerate(big))
        before = D[y]["big"][a][m - 1][-1:] + big if m else big   # the clocks can change on a month's first day (Nov 1, 2026)
        jump = [d + (not m) for d in range(1, len(before)) if abs(before[d][0] - before[d - 1][0]) > 30]
        teal = '<p class="nt">In the early teal season (usually September 1–9) teal opens at sunrise, 30 minutes after the time here.</p>' if m == 8 else ""   # above its rows
        note = (f"Clocks {'go ahead' if m < 6 else 'go back'} an hour on Sunday, {MONTHS[m]} {span('dst', jump[0])}. The times here already have it." if jump else "")
        short = MONTHS[m][:4 if m == 8 else 3]
        return (f'<div class="mo"><table><caption><h3 id="{a.lower()}{m + 1}" tabindex="-1">{MONTHS[m]} {Y}</h3>{name} area, Zone {Z}{teal}</caption>'
                f'<thead><tr><th scope="col">{short}<span class="vh"> date</span></th><th scope="col">Opens</th><th scope="col">Deer closes</th><th scope="col">Water&shy;fowl closes</th></tr></thead>\n'
                f'<tbody>{rows}\n</tbody></table>' + (f'<p class="nt">{note}</p>' if note else "") + "</div>")

    def area(a, name):
        paper = (f'<p class="po"><b>Wisconsin shooting hours {Y}, {name} area, Zone {Z}</b><br>{span("ad", "The same as")} the Wisconsin DNR’s {Y} charts, which are for Zone A. '
                 "Deer closes: also bear, small game and fall turkey. Waterfowl closes: also spring turkey. In the early teal season (usually September 1–9) teal opens at sunrise, 30 minutes after the time here. "
                 "Not a DNR page. wishootinghours.com/chart/</p>")
        half = lambda ms: f'<div class="half">{paper}\n' + "\n".join(month(a, name, m) for m in ms) + "\n</div>"
        jump = "".join(f'<a href="#{a.lower()}{m + 1}">{n[:4 if m == 8 else 3]}</a>' for m, n in enumerate(MONTHS))
        return (f'<section class="ar" id="area{a}"><h2>{name} area, {Y}</h2>\n<nav class="ms" aria-label="Months, {name} area">{jump}</nav>\n{half(range(6))}\n{half(range(6, 12))}\n</section>')

    button = lambda k, v, text, on: f'<button type="button" data-{k}="{v}" aria-pressed="{str(on).lower()}">{text}</button>'
    group = lambda label, bs: f'<div class="g" role="group" aria-label="{label}">{"".join(bs)}</div>'
    ext = lambda n, text: f'<a href="https://dnr.wisconsin.gov/node/{n}" target="_blank" rel="noopener">{text}</a>'
    main = "\n".join([
        f'<div class="top"><h1>Wisconsin shooting hours chart, {Y}</h1><p class="lead">Every {Y} shooting time from the DNR’s Northern and Southern charts, which are for Zone A. Each zone to the west adds 4 minutes to every time.</p>'
        f'<noscript><p>The times below are for Zone A. For another zone, add its minutes to every time: {", ".join(f"{z} {n}" for z, n, _ in zs[1:])}.</p></noscript></div>',
        '<div id="pick" hidden>' + group("Area", [button("area", a, f"{n} area", a == "N") for a, n in AREAS])
        + group("Zone", [button("zone", z, f"{z} <small>+{n} min</small>", z == "A") for z, n, _ in zs])
        + (group("Year", [button("year", v, v, v == y) for v in reversed(years)] + ['<p class="nt" id="yt" hidden></p>']) if len(years) > 1 else "")
        + '<p id="now" role="status"></p><button type="button" id="pr">Print</button></div>',
        f'<details class="zn"><summary><h2>Which area and zone am I in?</h2>{src("arrow-down.svg").strip()}</summary>'
        "<p>Your county decides the area. Northern is Pierce, Dunn, Eau Claire, Clark, Marathon, Shawano, Oconto and Door counties and every county north of them. Southern is the rest.</p>"
        '<table class="zt"><thead><tr><th scope="col">Zone</th><th scope="col">Where</th><th scope="col">Add to every time</th></tr></thead><tbody>'
        + "".join(f'<tr><th scope="row">{z}</th><td>{w}</td><td>{n} minutes</td></tr>' for z, n, w in zs) + "</tbody></table>"
        '<p><a href="../">Find your zone by town</a> on the hours page.</p></details>',
        '<section class="top"><h2>How to read it</h2><ul class="key"><li><b>Opens:</b> 30 minutes before sunrise for deer, ducks and the rest, except teal, which opens at sunrise in the early teal season.</li>'
        "<li><b>Deer closes:</b> 20 minutes after sunset. Also bear, small game and fall turkey.</li><li><b>Waterfowl closes:</b> at sunset. Ducks, geese and spring turkey.</li></ul></section>",
        *(area(a, n) for a, n in AREAS),
        f'<p class="src">Source: the Wisconsin DNR’s {" and ".join(years)} charts for {ext(119961, "deer, bear, small game and fall turkey")} and for {ext(119966, "waterfowl and spring turkey")}. This isn’t a DNR page.</p>'])
    js = src("chart.js").replace("__CHART_DATA__", json.dumps(pack, separators=(",", ":"))).replace("__CHART_ADD__", json.dumps({z: n for z, n, _ in zs}, separators=(",", ":")))
    return Page("chart/", c["title"], c["description"], c["link"], "2026-12-23", main, css=src("chart.css"), script=js.strip())


MOVED = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title>
<link rel="canonical" href="__URL__"><meta http-equiv="refresh" content="0;url=__TO__">
</head><body><p><a href="__TO__">__TITLE__</a></p></body></html>
"""

PAGES = [chart, questions]   # in the order of the footer's links


def pages(ctx: dict) -> list:
    return [f(ctx) for f in PAGES]


def build(ctx: dict, live: list) -> None:
    """Write every page to dist/<path>/index.html and add its line to dist/sitemap.xml (copied from src/ before this). ctx: "copy"
    (seo_copy), "data" (the hours: D[year][kind][area][month][day] = [open, close], Zone A minutes), "charts" (the years with a DNR
    chart), "estimated" (the years without one); live = pages(ctx)."""
    for p in live:
        out = ROOT / "dist" / p.path / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(frame(p, live, ctx["copy"]["image_alt"]), encoding="utf-8")
        # Its address without the last slash: CloudFront answers /questions with questions.html (only /map has a redirect there).
        (ROOT / "dist" / (p.path.rstrip("/") + ".html")).write_text(MOVED.replace("__TITLE__", esc(p.title)).replace("__URL__", SITE + p.path)
                                                                    .replace("__TO__", p.path.rstrip("/").rsplit("/", 1)[-1] + "/"), encoding="utf-8")
    m = ROOT / "dist" / "sitemap.xml"
    lines = "".join(f"  <url><loc>{SITE}{p.path}</loc><lastmod>{p.changed}</lastmod></url>\n" for p in live)
    m.write_text(m.read_text(encoding="utf-8").replace("</urlset>", lines + "</urlset>"), encoding="utf-8")
