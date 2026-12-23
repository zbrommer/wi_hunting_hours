"""The site's plain pages (docs/home-page.md, Plain pages): one frame (src/site/) and the pages in it. build.py calls build().

To add a page: write a function that takes the context (ctx) and returns a Page, and name it in PAGES. The frame gives it the
header, the footer with its links, the style, the lettering, canonical and share tags, breadcrumb data and its sitemap line.
The footer (and, from HP3, the hours page) links to it from that build on, and to nothing that isn't built.
"""
import html, json, re, sys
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
    css: str = ""  # the page's own rules, after the shared style
    script: str = ""  # the page's own script, after the frame's: no outside request, nothing stored or counted without its rule and docs


def root(path: str) -> str:
    """From a page back to the site's root: "questions/" -> "../"."""
    return "../" * path.count("/")


def seo_copy(year: int) -> dict:
    """src/seo.json with its years filled in."""
    yrs = lambda x: x.replace("{year}", str(year)).replace("{next2}", str(year + 2)).replace("{next}", str(year + 1))
    fill = lambda v: yrs(v) if isinstance(v, str) else [fill(x) for x in v] if isinstance(v, list) else {k: fill(x) for k, x in v.items()} if isinstance(v, dict) else v
    return fill(json.loads((ROOT / "src" / "seo.json").read_text(encoding="utf-8")))


def faq_on(copy: dict, page: str) -> list:
    """The FAQ entries shown on "home" or "questions" (each entry's "show"; "home_drops_both" takes the "both" ones off the home page)."""
    if bad := [f["q"] for f in copy["faq"] if f["show"] not in ("home", "questions", "both") or f["show"] != "home" and f.get("group") not in FAQ_GROUPS]:
        sys.exit(f"src/seo.json: show must be home, questions or both, and the last two need a group: {bad}")
    return [f for f in copy["faq"] if f["show"] == page or f["show"] == "both" and not (page == "home" and copy["home_drops_both"])]


def faq_ld(faq: list) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faq]}


def faq_rows(faq: list) -> str:
    """One closed row per question, in the shared style."""
    down = src("arrow-down.svg").strip()
    return "\n".join(f'<details class="q"><summary><h3>{esc(f["q"])}</h3>{down}</summary><p>{esc(f["a"])}</p></details>' for f in faq)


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
            + "\n".join(f"<section><h2>{g}</h2>\n{faq_rows([f for f in faq if f['group'] == g])}\n</section>" for g in FAQ_GROUPS))
    return Page("questions/", q["title"], q["description"], "Questions about shooting hours", "2026-12-23", main, [faq_ld(faq)])


MOVED = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title>
<link rel="canonical" href="__URL__"><meta http-equiv="refresh" content="0;url=__TO__">
</head><body><p><a href="__TO__">__TITLE__</a></p></body></html>
"""

PAGES = [questions]   # in the order of the footer's links


def build(ctx: dict) -> list:
    """Write every page to dist/<path>/index.html and add its line to dist/sitemap.xml (copied from src/ before this). ctx: "copy"
    (seo_copy), "data" (the hours: D[year][kind][area][month][day] = [open, close], Zone A minutes), "charts" (the years with a DNR
    chart), "estimated" (the years without one). Returns the pages."""
    live = [f(ctx) for f in PAGES]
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
    return live
