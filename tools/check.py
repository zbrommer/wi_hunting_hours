#!/usr/bin/env python3
"""Checks the built site before it ships. Run after build.py:  python tools/check.py
Exits non-zero (and the Pages deploy stops) if anything looks wrong. Runs in .github/workflows/pages.yml.
"""
import calendar, datetime as dt, html as htmllib, json, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

T_START = time.perf_counter()
TIMES = []   # (check name, seconds), printed at the end (dx-v: keep CI well under the 15-min job timeouts)


def check_jobs():
    """Threads for par_map (dx17). CHECK_JOBS=<n> wins; else 16-wide on GitHub runners and 4 locally: each thread starts
    bash or Node: locally 16 threads peaked at ~0.6 GB / 83 bash.exe, 4 threads at ~0.4 GB in the same ~3 min."""
    import os
    v = os.environ.get("CHECK_JOBS", "")
    if v.isdigit() and int(v) > 0:
        return int(v)
    return min(16, max(2, (os.cpu_count() or 2) * 2)) if os.environ.get("GITHUB_ACTIONS") == "true" else 4


def par_map(fn, items):
    """fn over items on threads, results in order (dx-v). Only for work that waits on a subprocess (Node, bash, git), whose
    run releases the GIL; fn must not call check() (collect results, then check them in order)."""
    from concurrent.futures import ThreadPoolExecutor
    items = list(items)
    if len(items) < 2 or check_jobs() < 2:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(min(len(items), check_jobs())) as ex:
        return list(ex.map(fn, items))


def one_check_at_a_time():
    """dx17: one local check.py per machine. On Dec 5 an agent started three overlapping runs in one worktree (a foreground
    run that hit the 2-min tool timeout kept running in the background) and the PC ran out of page file (bash: MEM_COMMIT
    failed, Win32 error 1455). The OS drops the lock with the process, so a killed run never leaves a stale lock. Off on
    GitHub runners (one job per VM) and with CHECK_LOCK=off."""
    import os
    if os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("CHECK_LOCK") == "off":
        return None
    f = open(Path(tempfile.gettempdir()) / "wi-check.lock", "a+")
    t0, said = time.time(), False
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if not said:
                print("check.py: another check.py is running on this machine; waiting for it to finish (dx17)", flush=True)
                said = True
            if time.time() - t0 > 1800:
                sys.exit("check.py: waited 30 min for another check.py; find it with: tasklist | findstr python")
            time.sleep(5)


CHECK_LOCK = one_check_at_a_time()   # held until this process exits


def timed(fn):
    t0 = time.perf_counter()
    try:
        return fn()
    finally:
        TIMES.append((fn.__name__, time.perf_counter() - t0))

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build  # noqa: E402

fails = []
def check(ok, msg):
    if not ok:
        fails.append(msg)

html = (ROOT / "dist" / "index.html").read_text(encoding="utf-8")
check(not re.search(r"__[A-Z_]+__", html), "dist/index.html still has a __PLACEHOLDER__")
D = json.loads(re.search(r"const D=(\{.*?\}),EST=", html).group(1))
EST = json.loads(re.search(r"EST=new Set\((\[.*?\])\)", html).group(1))
PLACES = json.loads(re.search(r"const PLACES=(\[.*?\]);", html).group(1))
NORTH = set(re.findall(r"'([^']+)'", re.search(r"const NORTH=new Set\(\[(.*?)\]\)", html).group(1)))

years = sorted(D)
check(len(years) >= 3, f"expected at least one chart year plus 2 estimated years, got {years}")
check(EST == years[-len(EST):] and len(EST) == build.EXTRA_YEARS, f"estimated years {EST} should be the last {build.EXTRA_YEARS} of {years}")
check([int(y) for y in years] == list(range(int(years[0]), int(years[-1]) + 1)), f"years have a gap: {years}")


def dst_days(y):
    """Days where the clock changes (the first day of DST and the first day back on standard time)."""
    return {d for d in (dt.date(y, 1, 1) + dt.timedelta(i) for i in range(1, 366 + calendar.isleap(y)))
            if d.year == y and build.us_dst(d) != build.us_dst(d - dt.timedelta(1))}


for y in years:
    yi = int(y)
    changes = dst_days(yi)
    check(len(changes) == 2, f"{y}: expected 2 DST change days, got {changes}")
    for kind in ("big", "bird"):
        for r in "NS":
            months = D[y][kind][r]
            where = f"{y} {kind} {r}"
            check(len(months) == 12, f"{where}: {len(months)} months")
            for m, col in enumerate(months, 1):
                check(len(col) == calendar.monthrange(yi, m)[1], f"{where}: month {m} has {len(col)} days")
            prev = None
            for m, col in enumerate(months, 1):
                for d, (o, c) in enumerate(col, 1):
                    day = dt.date(yi, m, d)
                    check(240 <= o <= 510 and 960 <= c <= 1290 and o < c, f"{where} {day}: odd times {o}-{c}")
                    if prev and (abs(o - prev[0]) > 3 or abs(c - prev[1]) > 3):
                        check(day in changes, f"{where} {day}: jumps {prev} -> {[o, c]} but clocks don't change that day")
                    if day in changes and prev:
                        check(abs(abs(o - prev[0]) - 60) <= 3, f"{where} {day}: clocks change but open only moves {o - prev[0]} min")
                    prev = (o, c)
    # Waterfowl / spring turkey: same open, close exactly 20 min before deer & small game.
    for r in "NS":
        for m in range(12):
            for d, (b, w) in enumerate(zip(D[y]["big"][r][m], D[y]["bird"][r][m]), 1):
                check(b[0] == w[0] and b[1] - w[1] == 20, f"{y} {r} {m+1}/{d}: waterfowl {w} vs deer {b} (expected same open, close 20 min earlier)")

# A few times read off the 2026 DNR charts by hand, in case the PDF parser ever misreads a column.
ANCHORS = {("2026", 1, 1): {"N": [421, 997], "S": [415, 1005]},
           ("2026", 6, 21): {"N": [271, 1263], "S": [279, 1256]},
           ("2026", 3, 8): {"N": [406, 1147], "S": [405, 1149]},
           ("2026", 11, 30): {"N": [399, 988], "S": [394, 995]},
           ("2026", 12, 31): {"N": [421, 996], "S": [415, 1004]}}
for (y, m, d), want in ANCHORS.items():
    if y in D and y not in EST:
        for r, v in want.items():
            check(D[y]["big"][r][m - 1][d - 1] == v, f"{y}-{m}-{d} {r}: deer hours {D[y]['big'][r][m-1][d-1]}, chart says {v}")

# Early teal (sunrise to sunset): the page shows waterfowl open + 30 min. These are the DNR's 2026 early teal table
# (dnr.wisconsin.gov/node/119971), Zone A, Sept 1/5/9: [Northern open, close, Southern open, close].
TEAL_TABLE = {1: [371, 1168, 375, 1166], 5: [376, 1160, 379, 1159], 9: [381, 1153, 384, 1152]}
if "2026" in D and "2026" not in EST:
    for d, (no, nc, so, sc) in TEAL_TABLE.items():
        for r, o, c in (("N", no, nc), ("S", so, sc)):
            w = D["2026"]["bird"][r][8][d - 1]
            check([w[0] + 30, w[1]] == [o, c], f"2026-9-{d} {r}: waterfowl {w} + 30 min != DNR early teal table {[o, c]}")
teal = re.search(r"const TEAL=\{(.*?)\},TEAL_USUAL=\['(\d\d-\d\d)','(\d\d-\d\d)'\];", html)
check(bool(teal), "TEAL constant not found in the page")
if teal:
    for y, a, b in re.findall(r"(\d{4}):\['(\d\d-\d\d)','(\d\d-\d\d)'\]", teal.group(1)):
        check("09-01" <= a <= b <= "09-30", f"early teal {y} dates {a}..{b} look wrong")

# Season openers (data/season-dates.json): ISO dates, open <= close, known status/kind, a source for every record,
# 9 a.m. openers flagged, and the page carries exactly these openers (it never shows a date that isn't in the table).
SEASONS = json.loads((ROOT / "data" / "season-dates.json").read_text(encoding="utf-8"))
check(isinstance(SEASONS, list) and SEASONS, "data/season-dates.json must be a non-empty list")
for r in SEASONS:
    name = f"season-dates {r.get('season')!r} ({r.get('area')}, {r.get('open')})"
    try:
        o, cl = dt.date.fromisoformat(r["open"]), dt.date.fromisoformat(r["close"])
        check(o <= cl and len(r["open"]) == len(r["close"]) == 10, f"{name}: open {r['open']} after close {r['close']} or not YYYY-MM-DD")
    except (KeyError, TypeError, ValueError):
        check(False, f"{name}: open/close missing or not ISO dates")
    check(r.get("status") in ("published", "expected"), f"{name}: status {r.get('status')!r} not published/expected")
    check(r.get("kind") in ("big", "bird"), f"{name}: kind {r.get('kind')!r} not big/bird")
    check(str(r.get("source_url", "")).startswith("https://"), f"{name}: no source_url")
    check(r.get("season") and r.get("area"), f"{name}: season and area are required")
    # QA B22: the page shows `label` (short, plain) as the subtitle and filters by `region` (N/S, only when the record clearly
    # applies to just that area; DNR goose/duck/rabbit zones, deer units and metro sub-units don't follow our area line, so they stay unfiltered).
    lab = r.get("label")
    check(isinstance(lab, str) and len(lab) <= 42 and not re.search(r"\bsee\b|https?:", lab, re.I),
          f"{name}: label must be a short plain string (<= 42 chars, no 'see …' or links)")
    check(bool(lab) != r.get("area", "").lower().startswith("statewide"), f"{name}: label must be empty exactly for statewide records")
    check(r.get("region") in (None, "N", "S") and not (r.get("region") and r.get("area", "").lower().startswith("statewide")),
          f"{name}: region must be N or S (or absent) and never set on a statewide record")
    nine = bool(re.search(r"pheasant|quail|partridge", r.get("season", ""), re.I)) or ("rabbit" in r.get("season", "").lower() and "southern" in r.get("area", "").lower())
    check(r.get("opens_9am", False) is nine, f"{name}: opens_9am should be {nine} (pheasant, quail, partridge and Southern rabbit open at 9 a.m.)")
page_seasons = json.loads(re.search(r"const SEASONS=(\[.*?\]);", html).group(1))
check(sorted((s["open"], s["season"], s["area"]) for s in page_seasons) == sorted((s.get("open"), s.get("season"), s.get("area")) for s in SEASONS),
      "the page's SEASONS differ from data/season-dates.json; rebuild")
check('href="https://dnr.wisconsin.gov/topic/hunt/dates.html"' in html, "the season openers must link the DNR season dates page")

# The sunrise/sunset formula used for estimated years must still match the newest real chart.
last = max((y for y in years if y not in EST), default=None)
if last:
    worst = max(abs(a - b) for k in ("big", "bird") for r in "NS"
                for mc, mr in zip(build.computed_chart(int(last), r, k), D[last][k][r]) for dc, dr in zip(mc, mr) for a, b in zip(dc, dr))
    check(worst <= 2, f"estimate formula is off from the {last} charts by up to {worst} min; refit SUN_FIT in build.py")

# Widget data must be the same times.
widget = json.loads((ROOT / "app" / "widget" / "hours.json").read_text(encoding="utf-8"))
check(sorted(widget) == years, f"hours.json years {sorted(widget)} != page years {years}")
for y in years:
    for k in ("big", "bird"):
        for r in "NS":
            check(widget.get(y, {}).get(k, {}).get(r) == [x for mo in D[y][k][r] for x in mo], f"hours.json {y} {k} {r} differs from the page")

# Towns: Wisconsin only, every county known, the Northern list spelled the way the town data spells it.
counties = {p[1] for p in PLACES}
check(len(PLACES) > 500, f"only {len(PLACES)} towns")
check(len(counties) == 72, f"{len(counties)} counties in the town list, Wisconsin has 72")
check(NORTH <= counties, f"Northern counties not in the town data: {sorted(NORTH - counties)}")
check(len(NORTH) == 30, f"{len(NORTH)} Northern counties, expected 30")
for name, county, lat, lon, *tier in PLACES:
    check(42.4 <= lat <= 47.1 and 86.7 <= lon <= 92.95, f"{name}: {lat}, {lon} is outside Wisconsin")
    check(tier[:1] in ([1], [2], [3]), f"{name}: town tier {tier[:1]} should be 1, 2 or 3 (mini map, m40)")
# m40 mini map town tiers: tier 1 = build.TOWN_TIER1, tier 2 = the 72 county seats (one per county), tier 3 = the rest.
_tiers = {(p[0], p[1]): p[4] for p in PLACES if len(p) > 4}
check(len(build.COUNTY_SEATS) == 72 and set(build.COUNTY_SEATS) == counties, "COUNTY_SEATS must name one seat for each of the 72 counties")
check(all(_tiers.get((t, c)) in (1, 2) for c, t in build.COUNTY_SEATS.items()), "every county seat must be in PLACES as tier 1 or 2")
check(all(_tiers.get(t) == 1 for t in build.TOWN_TIER1) and sum(v == 1 for v in _tiers.values()) == len(build.TOWN_TIER1),
      "every TOWN_TIER1 city must be in PLACES as tier 1 (and only those)")
check(sum(v <= 2 for v in _tiers.values()) == len({(t, c) for c, t in build.COUNTY_SEATS.items()} | build.TOWN_TIER1),
      "tier 1-2 towns must be exactly the regional cities plus the county seats")
for town, county in (("Madison", "Dane"), ("Wausau", "Marathon"), ("Superior", "Douglas"), ("Kenosha", "Kenosha")):
    check(any(p[0] == town and p[1] == county for p in PLACES), f"{town} ({county}) missing from the town list")

# Northern/Southern Area line (same test as inNorth in the page): towns land in their county's area.
LINE = json.loads(re.search(r"const AREALINE=(\[.*?\]\]);", html).group(1))
check(LINE == json.loads((ROOT / "data" / "area-line.json").read_text(encoding="utf-8"))["line"], "page area line differs from data/area-line.json")
check(LINE[0][0] < -92.2 and LINE[-1][0] > -87.2, f"area line runs {LINE[0]} to {LINE[-1]}, should cross the whole state")
POLY = LINE + [[-86, LINE[-1][1]], [-86, 48], [-93.5, 48], [-93.5, LINE[0][1]]]
def in_north(lat, lon):
    x, c, j = -lon, False, len(POLY) - 1
    for i in range(len(POLY)):
        (xi, yi), (xj, yj) = POLY[i], POLY[j]
        if (yi > lat) != (yj > lat) and x < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c
for name, lat, lon, north in (("Wausau", 44.959, 89.630, True), ("Stevens Point", 44.524, 89.574, False),
                              ("Eau Claire", 44.811, 91.498, True), ("Black River Falls", 44.295, 90.851, False),
                              ("Green Bay", 44.513, 88.016, False), ("Sturgeon Bay", 44.834, 87.377, True),
                              ("Shawano", 44.782, 88.609, True), ("Marshfield", 44.669, 90.172, False),
                              ("Menomonie", 44.876, 91.919, True), ("Superior", 46.721, 92.104, True), ("Madison", 43.073, 89.401, False)):
    check(in_north(lat, lon) == north, f"area line puts {name} in the {'Northern' if not north else 'Southern'} Area")
wrong = [p[0] for p in PLACES if in_north(p[2], p[3]) != (p[1] in NORTH)]
check(len(wrong) <= 5, f"{len(wrong)} town centers fall on the wrong side of the area line: {wrong[:10]}")

# Contrast (WCAG AA): night-mode text tokens >= 4.5:1, night legal window >= 3:1, and no white text on blaze orange.
def lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
def ratio(a, b):
    x, y = sorted([lum(a), lum(b)], reverse=True)
    return (x + 0.05) / (y + 0.05)
nm = re.search(r":root\.night\{([^}]*)\}", html)
check(bool(nm), "night-mode tokens not found")
if nm:
    tok = dict(re.findall(r"--(\w+):(#[0-9a-f]{6})", nm.group(1)))
    for k in ("ink", "mute", "blazeInk"):
        check(ratio(tok[k], tok["card"]) >= 4.5, f"night --{k} on card is {ratio(tok[k], tok['card']):.2f}:1, under 4.5")
    check(ratio("#000000", tok["blaze"]) >= 4.5, "night: black text on --blaze is under 4.5:1")
    win = re.search(r"\.night \.bar \.win\{background:(#[0-9a-f]{6})\}", html)
    check(bool(win) and ratio(win.group(1), "#120100") >= 3, "night legal window on the day bar is under 3:1")
    # Night top bar (Option A, never a blaze fill): label, countdown, caption and the Notify switch readable on the bar,
    # the switch's on-track and the rail fill visible (3:1), and the knob dot dark on the on-track.
    tbn = re.search(r"\.night \.topbar\{background:(#[0-9a-f]{6});color:var\(--ink\)\}", html)
    tsw = re.search(r"\.night \.sw\{color:var\(--(\w+)\)", html)
    tfl = re.search(r"\.night #tbfill\{background:(#[0-9a-f]{6})\}", html)
    check(bool(tbn and tsw and tfl), "night top bar rules (.night .topbar / .night .sw / .night #tbfill) not found")
    if tbn and tsw and tfl:
        bg = tbn.group(1)
        for what, k in (("countdown/time", "ink"), ("label/caption", "ink2"), ("accent label", "flare"), ("Notify label", tsw.group(1))):
            r = ratio(tok[k], bg)
            check(r >= 4.5, f"night top bar {what} (--{k}) is {r:.2f}:1, under 4.5")
        check(ratio(tfl.group(1), bg) >= 3, f"night top bar rail fill is {ratio(tfl.group(1), bg):.2f}:1, under 3")
        # u13: the on-track is the dim legal-window red (#b4250f), still >= 3:1 on the bar; units at full opacity (--ink >= 4.5).
        ntr = re.search(r"\.night \.sw\[aria-checked=true\] \.knob\{background:(#[0-9a-f]{6})\}", html)
        check(bool(ntr) and ntr.group(1) == "#b4250f" and ratio(ntr.group(1), bg) >= 3,
              "night top bar: the switch's on-track must be #b4250f (>= 3:1 on the bar)")
        check(".night #tbmain u,.night #tbtime u{opacity:1}" in html and ratio(tok["ink"], bg) >= 4.5,
              "night top bar: countdown/time units must be full-opacity --ink (AA)")
        check(".night .tbdot{background:var(--ink);box-shadow:none}" in html, "night top bar: the legal dot must be solid --ink")
    check(".night .sw[aria-checked=true] .knob::after{background:#000}" in html, "night top bar: the switch knob dot isn't dark")
    check(".night .topbar.last #tbmain{color:var(--ink)}" in html, "night top bar: the last-light countdown must use --ink")
# Day top bar (light and dark color scheme backgrounds of --night): label/caption --ink2 and accent --flare >= 4.5:1,
# white countdown >= 4.5:1, blaze last-light countdown (large bold text) and the switch on-track >= 3:1. No blaze fill.
rt = re.search(r":root\{([^}]*)\}", html)
rtok = dict(re.findall(r"--(\w+):(#[0-9a-f]{6})", rt.group(1))) if rt else {}
nb = re.search(r"--night:light-dark\((#[0-9a-f]{6}),(#[0-9a-f]{6})\)", html)
check(bool(nb) and {"ink2", "flare", "blaze"} <= set(rtok), "top bar day tokens (--ink2, --flare, --blaze, --night) not found")
if nb and {"ink2", "flare", "blaze"} <= set(rtok):
    for bg in nb.groups():
        for what, col, need in (("label/caption --ink2", rtok["ink2"], 4.5), ("accent --flare", rtok["flare"], 4.5),
                                ("countdown white", "#ffffff", 4.5), ("last-light countdown / switch track --blaze", rtok["blaze"], 3)):
            check(ratio(col, bg) >= need, f"top bar {what} on {bg} is {ratio(col, bg):.2f}:1, under {need}")
check(".topbar.on" not in html, "the top bar no longer turns blaze (.topbar.on, Option A): remove the rule")
# u13: last-light units are --flare at full opacity (the blaze digits are large text; the small units need 4.5:1), the
# last-light tick is cut out in the bar color, and the target time's AM/PM is full opacity, bold.
if nb and "flare" in rtok:
    for bg in nb.groups():
        check(ratio(rtok["flare"], bg) >= 4.5, f"top bar last-light units --flare on {bg} is {ratio(rtok['flare'], bg):.2f}:1, under 4.5")
check(".topbar.last #tbmain u{color:var(--flare);opacity:1}" in html, "top bar: last-light units must be --flare at full opacity (u13)")
check(".topbar.last #tbtick{background:var(--night)}" in html and "#tbtime u{margin:0 0 0 2px;opacity:1;font-weight:700}" in html,
      "top bar: last-light tick in the bar color / bold full-opacity time units missing (u13)")
check(".sw[aria-checked=true] .knob::after{left:19px;background:var(--spruce)}" in html, "top bar switch: the on knob must be spruce on the blaze track")
check(not re.search(r"background:var\(--blaze\);color:#fff", html), "white text on blaze orange (3.05:1); use var(--spruce)")

# First visit (no spot saved): no install / App Store banner, and the top bar asks instead of counting down the example spot.
check("seen&&!first&&" in html, "the promo banner must wait for a saved spot (seen&&!first)")
check("if(first){st='ask';lbl=['Set your spot','Set your spot'];hero='Where are you hunting?';" in html,
      "first-visit top bar must ask 'Where are you hunting?'")
# w1: the first town / location / coordinates pick closes the panel and scrolls to the times (only on the first pick,
# and not when the result warns about a zone or area line; then today's times go in the result line instead).
check("wasFirst=first;" in html and "if(wasFirst&&!edge&&!areaEdge)showAnswer();" in html and "else if(wasFirst){" in html
      and re.search(r"function showAnswer\(\)\{setOpen\(false\);.{0,120}?\$\('card'\)\.scrollIntoView\(\{block:'start'", html, re.S),
      "the first pick must close the spot panel and scroll the times card into view (w1)")
# w2: the chart-math line under the times (chart or sunrise/sunset formula + zone minutes); never claims to be official.
mt = re.search(r"put\('math',[^\n]*", html)
check('id="math"' in html and bool(mt) and "official" not in mt.group(0).lower() and "Figured from sunrise and sunset" in html,
      "the times card must show the chart math line (#math), not worded as official (w2)")

# Map Step A: the mini map is tappable (pointer + keyboard), the tapped spot goes through the same inNorth + zone logic,
# "Use this spot" is a real 44px+ button, the cross-hair uses a night-safe token, and taps are counted on the website only
# as an anonymous GoatCounter event (no coordinates in it), never in the apps.
check('id="mapsvg" tabindex="0" role="group"' in html and "$('mapsvg').addEventListener('click'" in html
      and "$('mapsvg').addEventListener('keydown'" in html, "the mini map must take taps and arrow keys (#mapsvg, tabindex 0)")
mr = re.search(r"function mapResult\(\)\{.*?\n\}", html, re.S)
check(bool(mr) and "inNorth(lat,lon)" in mr.group(0) and "zoneFor(lon)" in mr.group(0) and "hoursAt(" in mr.group(0)
      and "inStateW(lat,lon)" in mr.group(0), "a map tap must use inNorth + zoneFor + hoursAt, and say when it's outside Wisconsin")
check('class="btn mapuse" id="mapuse"' in html and re.search(r"\.btn\{min-height:(4[4-9]|[5-9]\d)px", html),
      "'Use this spot' must be a .btn (at least 44px tall)")
check(".minimap .probe{fill:none;stroke:var(--ink)" in html, "the map cross-hair must use --ink (contrast-checked in night mode)")
ct = re.search(r"function countTap\(\)\{[^\n]*", html)
check(bool(ct) and ct.group(0) == "function countTap(){countEv('map-tap','Map tap')}" and "function countEv(path,title){if(wiApp)return;" in html,
      "map-tap must be an anonymous GoatCounter event, website only (countEv returns in the apps)")
check("+miniMap(" not in html, "the map lives in #mapsvg, not inside the #found result")
# QA B25: the first-pick "Today: opens/closes" line is refreshed by render (hunt-type change), not written once.
check("tick();natSync();liveSync();fTimes();" in html and "function fTimes(){" in html and html.count('class="ftimes">Today') == 0,
      "the #found 'Today: opens … closes' line must come from fTimes(), called by render (QA B25)")
# QA B26: while the cross-hair is shown, the bold zone label is the cross-hair's zone.
check("on=pr&&inStateW(pr[0],pr[1])?zoneFor(pr[1]):zone" in html and "z===on?' class=\"on\"'" in html,
      "the mini map must bold the cross-hair's zone while it's shown (QA B26)")
# QA B27: a used map spot passes its tap tolerance separately (not as GPS accuracy) and gets map-spot wording.
mu = re.search(r"\$\('mapuse'\)\.addEventListener\('click'.*?\n.*?\n", html)
check(bool(mu) and "tol=mapTol()" in mu.group(0) and ",true,0,tol);" in mu.group(0) and "This map spot is about" in html,
      "'Use this spot' must pass tapKm, not GPS accuracy, and word the area warning for a map spot (QA B27)")
check("map" in (ROOT / "src" / "privacy.html").read_text(encoding="utf-8").lower(), "privacy.html must mention map taps")
# m40 mini map zoom (part 1): viewBox zoom up to 16x, 48 px +/-/whole-state buttons, "Zoom in here" on line warnings
# below 8x, pinch / ctrl-wheel / keys, constant on-screen size, a tolerance that shrinks with zoom (also passed as tapKm),
# town label caps, a separate polite zoom announcement, page font + tokens (night mode), and no outside requests.
_mj = html[html.find("// Small map: state outline"):html.find("const inWI=")]
check(len(_mj) > 2000 and "MZMAX=16" in _mj and "s.setAttribute('viewBox'" in _mj and "transform" not in _mj,
      "mini map zoom must change the SVG viewBox (max 16x), not a CSS transform")
for _id, _lbl in (("mapzi", "Zoom in"), ("mapzo", "Zoom out"), ("mapza", "Show whole state")):
    check(re.search(rf'<button type="button" class="zb" id="{_id}" aria-label="{_lbl}"', html), f"mini map button #{_id} ({_lbl}) missing")
check(".zb{width:48px;height:48px;" in html and ".zb[aria-disabled=true]{opacity:.4" in html and "aria-disabled',mz>=MZMAX" in _mj,
      "mini map zoom buttons must be 48x48 and aria-disabled (not hidden) at the limits")
check('class="btn mapzin" id="mapzin" hidden>Zoom in here<' in html and "$('mapzin').hidden=!(w.length&&far)" in _mj
      and "far=mz<8" in _mj and "mapGo(Math.max(8,mz),MX(probe[1]),MY(probe[0]),true)" in _mj,
      "'Zoom in here' must show on line warnings below 8x and jump to 8x on the cross-hair")
check("const mapTol=()=>Math.max(0.3,6*mapKmPx()/mz);" in _mj and "tol=mapTol()" in _mj.split("function mapResult(){")[1][:600]
      and "miTxt(zkm)" in _mj and "miTxt(akm)" in _mj and "kmTxt" not in html and "You're within ${miTxt(km)}" in html
      and not any(u in html for u in (" km`", "' km'", "+' m'")) and "zd*78.8<tapKm" in html,
      "map tolerance must be max(0.3 km, 6 px x km/px / zoom), used by the tap answer and the saved spot, with the real distance in miles (card m30)")
check(".minimap{" in html and "touch-action:pan-y" in html.split(".minimap{")[1][:400] and ".minimap.zoomed{touch-action:none" in html
      and "const ctrl=e.ctrlKey||e.metaKey,z=mapWheelZ(e.deltaY,e.deltaMode,ctrl,MA.on,mz)" in _mj and "{passive:false}" in _mj and "dblclick" not in _mj
      and "MP.pinch" in _mj and "if(MP.moved&&mz>1.01)" in _mj,
      "mini map gestures: page scrolls at 1x (pan-y), pans only when zoomed, pinch, ctrl/cmd-wheel or an active map's wheel (m45), no double-tap zoom")
check("e.key==='+'||e.key==='='" in _mj and "e.key==='-'" in _mj and "e.key==='0'" in _mj and "(e.shiftKey?0.25:0.05)/mz" in _mj
      and "setProbe(b[0]+k[0]*st,b[1]+k[1]*st,1)" in _mj, "mini map keys: + / - / 0 zoom, arrows step 0.05/zoom and the view follows")
check(all(f".minimap .{c}{{" in html and "vector-effect:non-scaling-stroke" in html.split(f".minimap .{c}{{")[1].split("}")[0]
          for c in ("land", "al", "probe", "you", "ring"))
      and "font-size:${f(12*k)}px" in _mj and "r=\"${f(6*k)}\"" in _mj and "stroke-dasharray=\"${f(3*k)}" in _mj,
      "mini map marks, labels (12 px) and line widths must stay a constant size on screen")
check("c.slice(0,150)" in _mj and "nl<25" in _mj and "[0,2,4,8][p[4]]" in _mj and "measureText" in _mj,
      "mini map towns: tiers from 2x/4x/8x, at most 150 dots and 25 measured labels per view")
check('id="mapzoom" aria-live="polite"' in html and 'aria-describedby="maphint mapkeys maptxt"' in html and 'class="vh" id="mapkeys"' in html
      and "$('mapzoom').textContent=" in _mj and "put('maptxt',`Zoomed" not in _mj,
      "mini map a11y: zoom changes go to the hidden #mapzoom region, key hint in aria-describedby")
check(".minimap text{fill:var(--mute);font-family:var(--sans)" in html and "system-ui" not in html.split(".mapbox{")[1].split(".zlvl{")[0]
      and not re.search(r"#[0-9a-f]{3,6}(?![\w-])", html.split(".mapbox{")[1].split(".zlvl{")[0]),
      "mini map styles must use the page font (--sans, system font in the apps) and color tokens (night mode)")
check(not re.search(r"https?:|fetch\(|XMLHttpRequest|new Image", _mj), "the mini map makes no outside requests")
check("function setOpen(o){if(!o)mapReset();" in html and "spotPt=[lat,lon];spotExact=!!exact;probe=null;mapReset();" in html
      and html.count("spotPt=probe=null;mapReset();") == 2, "the mini map goes back to 1x when the panel closes, a spot is used, or area/zone is picked")

# m41 mini map counties: data/wi-counties.json inlined as COUNTIES (no fetch), 72 counties = the town list's, every ring
# closes, a border is shared by at most two counties, label points sit inside their county, county seats / tier 1 cities
# (and nearly all towns: ZIP centroids of border towns can cross a line) fall in their county by the page's point-in-polygon,
# the lines are drawn under the zone and area lines from 4x, a tap names the county from the shapes, and the inline map
# data stays in budget (spec: <= 60 KB raw).
_com = re.search(r"const COUNTIES=(\{.*?\});", html)
check(bool(_com), "the page must inline the county shapes (const COUNTIES=)")
if _com:
    _co = json.loads(_com.group(1))
    _arcs = []
    for _a in _co["a"]:
        _x, _y, _p = _a[0], _a[1], [(_a[0] / 1e3, _a[1] / 1e3)]
        for _i in range(2, len(_a), 2):
            _x, _y = _x + _a[_i], _y + _a[_i + 1]
            _p.append((_x / 1e3, _y / 1e3))
        _arcs.append(_p)
    _use, _shapes = [0] * len(_arcs), []
    for _n, _rings, _l in _co["c"]:
        _R = []
        for _r in _rings:
            _pts = []
            for _j, _i in enumerate(_r):
                _use[_i if _i >= 0 else ~_i] += 1
                _sg = _arcs[_i] if _i >= 0 else _arcs[~_i][::-1]
                check(not _pts or _pts[-1] == _sg[0], f"county {_n}: arcs don't join")
                _pts += _sg if not _pts else _sg[1:]
            check(len(_pts) >= 4 and _pts[0] == _pts[-1], f"county {_n}: a ring doesn't close")
            _R.append(_pts)
        _shapes.append((_n, _R, _l))
    _names = [s[0] for s in _shapes]
    check(len(_names) == 72 and set(_names) == counties, f"COUNTIES must be the 72 counties of the town list, got {len(_names)}")
    check(max(_use) <= 2 and min(_use) >= 1, "every county arc must be used by one or two counties (shared borders once)")

    def _county_at(lat, lon):
        x = -lon
        for n, R, _ in _shapes:
            c = False
            for P in R:
                for (xi, yi), (xj, yj) in zip(P, [P[-1]] + P[:-1]):
                    if (yi > lat) != (yj > lat) and x < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                        c = not c
            if c:
                return n
    check(all(_county_at(l[1], -l[0]) == n for n, _, l in _shapes), "every county's label point must be inside it")
    _key = {(t, c) for c, t in build.COUNTY_SEATS.items()} | build.TOWN_TIER1
    _wrong = [p[0] for p in PLACES if (p[0], p[1]) in _key and _county_at(p[2], p[3]) != p[1]]
    check(not _wrong, f"county seats / regional cities outside their county on the county shapes: {_wrong}")
    _off = [p[0] for p in PLACES if _county_at(p[2], p[3]) != p[1]]
    check(len(_off) <= len(PLACES) * 0.03, f"{len(_off)} towns fall outside their county on the county shapes: {_off[:10]}")
    _inl = sum(len(m.group(1)) for m in re.finditer(r"const (?:WIMAP|AREALINE|COUNTIES|ROADS|WATER)=(.*?);\n", html))
    check(len(_com.group(1)) <= 30_000 and _inl <= 60_000, f"mini map inline data over budget: counties {len(_com.group(1))} B (<= 30 KB), all {_inl} B (<= 60 KB)")
    print(f"mini map data: counties {len(_com.group(1)) / 1024:.1f} KB, all inline map data {_inl / 1024:.1f} KB; {len(_off)} border towns cross a county line")
check("wi-counties" not in html and "census.gov" not in html, "the county shapes are inline, not fetched")
_mb = re.search(r"function mapBase\(\)\{.*?\n\}", html, re.S)
check(bool(_mb) and _mb.group(0).find('class="north"') < _mb.group(0).find('class="cl"') < _mb.group(0).find('class="zls"') < _mb.group(0).find('class="al"'),
      "county lines must be drawn above the Northern shade and under the zone and area lines")
check("co=mz>=3.95" in _mj and "if(mz>=1.95){COUNTIES.c.forEach" in _mj and "!hit(b)&&!tdots.some(o=>ob(b,o))" in _mj.split("if(i<0){")[1][:400]
      and ".minimap .cl{fill:none;stroke:var(--mute);stroke-width:.8;opacity:.45" in html and "vector-effect:non-scaling-stroke" in html.split(".minimap .cl{")[1].split("}")[0],
      "county lines from 4x (0.8 px --mute, 45%), county names from 2x through the label collision pass (m45)")
_mres = _mj.split("function mapResult(){")[1][:1500]
check("cy=countyAt(lat,lon)" in _mres and "County →" in _mres and "inNorth(lat,lon)" in _mres and "countyAt(lat,lon)||PLACES[i][1]" in html,
      "a map tap names its county by point-in-polygon (countyAt), keeps the area from inNorth, and Use this spot passes it")

# "Alerts & screen" has its own always-visible summary row under "Your spot" (owner: it wasn't discoverable behind Change):
# hidden only on a first visit, opened by its own 44px+ button, independent of the spot panel, open state for the session only.
check('class="spotbox" id="alertcard"' in html and 'id="alertbtn" aria-expanded="false" aria-controls="alertbody"' in html and 'id="alertsum"' in html,
      "Alerts & screen needs its summary row (#alertcard.spotbox > #alertbtn[aria-controls=alertbody] + #alertsum)")
check("$('alertcard').hidden=first;" in html, "the Alerts & screen row must show whenever a spot is saved (showFirst)")
so = re.search(r"function setOpen\(o\)\{[^\n]*", html)
check(bool(so) and "alert" not in so.group(0), "Change (setOpen) must not open/close the Alerts & screen card")
check("sessionStorage.setItem('wiAlertsOpen'" in html and "localStorage.setItem('wiAlertsOpen'" not in html,
      "the Alerts & screen open state is for the session only (sessionStorage wiAlertsOpen)")
mh = re.search(r"#alertbtn\{min-height:(\d+)px", html)
check(bool(mh) and int(mh.group(1)) >= 44, "the Alerts & screen button must be at least 44px tall")
for fn in ("setAlert", "setLead", "setNight", "setWake", "setLive"):
    m = re.search(rf"function {fn}\([^\n]*", html)
    check(bool(m) and "alertSum()" in m.group(0), f"{fn} must refresh the Alerts & screen summary (alertSum)")

# Notify me vs the extra warning (owner: "Off" read as alerts being off): the warning is an add-on nested under Notify me,
# its no-lead chip says "None" (wiLead 0), a hint says the main alerts still come, and the summary says "early warning".
check("<small>Alert at legal light and when hours end</small>" in html and 'aria-label="Notify me: alert at legal light and when hours end"' in html,
      "Notify me (card row and top-bar switch label) must say it alerts at legal light and when hours end")
lb = re.search(r'<div id="alertopts" hidden>\s*<div id="leadbox">\s*<label id="ll">Extra warning before(.*?)</div>\s*</div>', html, re.S)
check(bool(lb) and '<button type="button" data-l="0">None</button>' in lb.group(0) and ">Off<" not in lb.group(0)
      and "You’ll still get the alert at legal light and close." in lb.group(0),
      "the lead chips must sit in #leadbox under 'Extra warning before', with 'None' (not 'Off') and the still-alerted hint")
check(re.search(r"#leadbox\{[^}]*border-left:", html) and re.search(r"\.leads button\{[^}]*min-height:(4[4-9]|[5-9]\d)px", html),
      "#leadbox must be visibly nested (border-left) and the lead chips at least 44px tall")
check("min early warning`" in html and "heads-up`" not in html, "the Alerts & screen summary must say 'N min early warning'")

# Alerts & screen summary (QA B24): Night mode is named only when it's on ("Notify on", not "Notify on · Night mode off").
asum = re.search(r"function alertSum\(\)\{[^\n]*\n[^\n]*\n[^\n]*", html)
check(bool(asum) and "Night mode off" not in asum.group(0) and "'Night mode on'" in asum.group(0),
      "alertSum must list Night mode only when it's on (QA B24)")
check(bool(asum) and "'Lock Screen countdown on'" in asum.group(0) and "Lock Screen countdown off" not in asum.group(0),
      "alertSum must name the Lock Screen countdown like Night mode: 'Lock Screen countdown on', only when on (QA i11)")
# Lead chips (QA B23): the "None" column sizes to its word so the apps' wider system font can't clip it.
check(".zones.leads{grid-template-columns:minmax(max-content," in html, "the 'None' lead chip column must size to its content (QA B23)")

# Brand (owner 2026-12-01): people read "WI Shooting Hours". "WI Hours" is only the icon label / the name iPhone Settings
# shows: the Home Screen title meta, "the new <b>WI Hours</b> icon", and Settings paths (→ WI Hours / Notifications, then WI Hours).
BRAND_OK = (r'<meta name="apple-mobile-web-app-title" content="WI Hours">', r"new <b>WI Hours</b> icon",
            r"→ (?:<b>)?WI Hours", r"<b>Notifications</b>, then <b>WI Hours</b>")
for name, txt in (("src/template.html", (ROOT / "src" / "template.html").read_text(encoding="utf-8")),
                  ("src/privacy.html", (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")),
                  ("src/seo.json", (ROOT / "src" / "seo.json").read_text(encoding="utf-8")),
                  ("src/sw.js", (ROOT / "src" / "sw.js").read_text(encoding="utf-8"))):
    for pat in BRAND_OK:
        txt = re.sub(pat, "", txt)
    check("WI Hours" not in txt, f"{name}: visible 'WI Hours' outside the icon label / Settings name; say 'WI Shooting Hours'")
for f in (ROOT / "app" / "widget").glob("*.swift"):
    code = "\n".join(l for l in f.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("//"))
    lits = re.findall(r'"(?:[^"\\\n]|\\.)*"', code)
    check(not [x for x in lits if "WI Hours" in x], f"{f.name}: a string says 'WI Hours'; say 'WI Shooting Hours'")
man = json.loads((ROOT / "src" / "manifest.webmanifest").read_text(encoding="utf-8"))
check(man.get("name") == "WI Shooting Hours" and man.get("short_name") == "WI Hours", "manifest: name 'WI Shooting Hours', short_name 'WI Hours' (icon label)")

# Top bar (Option A; QA B19/B21 intent): label, countdown, time and caption never wrap (the apps' system fonts are wider), the
# label and caption fall back to short wording (tbFit) and the countdown shrinks to fit (fitMain, >= 22px), so the ~68px bar
# stays under the 100px scroll padding (in the iOS app plus the safe-area inset).
for sel in ("#tblbl", "#tbmain", "#tbtime", "#tbcap", ".sw"):
    check(re.search(re.escape(sel) + r"\{[^}]*white-space:nowrap", html), f"top bar {sel} must be white-space:nowrap (QA B19)")
check("tbSet($('tbmain'),hero,true);tbFit(lbl,cap);fitMain();" in html and "Math.max(first?16:22," in html
      and "if(L.scrollWidth>L.clientWidth)tbSet(T,lbl[1]);" in html and "tbSet(C,cap[1])" in html,
      "top bar: short label/caption fallback (tbFit) and countdown shrink (fitMain, >= 22px) missing")
for full, short in (("Legal light in", "Legal in"), ("Legal now · ends in", "Legal · ends in"), ("Last light · ends in", "Last light"),
                    ("Geese legal · teal in", "Geese · teal in"), ("Shooting hours ended", "Ended"), ("end of shooting", "close")):
    check(f"['{full}','{short}']" in html, f"top bar copy pair [{full!r}, {short!r}] missing (UX spec)")
# u13: while it's legal (legal, last light, geese-before-teal) the short label still says so.
legal_lbls = re.findall(r"st=(?:lastL\?'last':)?'(legal)';lbl=(?:lastL\?\['[^']*','[^']*'\]:)?\['([^']*)','([^']*)'\]", html)
check(len(legal_lbls) == 2, "top bar legal label pairs (geese-before-teal, legal/last light) not found")
for st, a, b in legal_lbls:
    check(any(w in b for w in ("Legal", "Geese", "Last light")), f"top bar short label {b!r} drops the legal cue (u13)")
check(len(re.findall(r"lbl=lastL\?\['Last light · ends in','Last light'\]", html)) == 1, "top bar last-light label pair missing")
# t1: top-bar state classes must not pick up page rules meant for other elements (the old 'ended' state got the card chip's
# pill border). No bare .<state>{ rule for any state tick() sets.
states = set(re.findall(r"st='(\w+)'", html)) | {"teal"}
check("over" in states and "ended" not in states, "top bar past-the-data state must be 'over', not 'ended' (QA t1)")
for st in states:
    check(not re.search(r"(?:^|[},\n])\." + st + r"(?:[{,:\[]|$)", html, re.M), f"a bare .{st} rule would style the top bar's {st} state (QA t1)")
# t2: notes ("Alert on…") sit below the sticky bar, not inside it, so the bar never grows past the scroll padding.
check('<div class="tbrail" aria-hidden="true"><i id="tbfill"></i><b id="tbtick" hidden></b></div>\n  <p id="tbnote" role="status" hidden></p>\n</div>' in html
      and re.search(r"#tbnote\{position:absolute;left:0;right:0;top:100%", html) and "#tbnote[hidden]{display:none}" in html,
      "top bar note (#tbnote) must be an absolutely positioned status line under the bar (QA t2)")
# t4: the note overlaps the page under the bar for 8 s; it must let taps through (it's a role=status line, nothing to tap).
check(re.search(r"#tbnote\{[^}]*pointer-events:none", html), "#tbnote must be pointer-events:none so it doesn't swallow taps (QA t4)")
# t5: the big Opens/Closes times shrink together (>= 32px) when either is wider than its column, refit on render, resize and
# font load, so the apps' system fonts at 320px never overlap them (teal days too: the same #open element).
check("function fitTimes(force){const bs=[$('open'),$('close')]" in html and "Math.max(32,Math.floor(" in html
      and "bs.forEach(b=>b.style.fontSize=f)" in html, "times card: fitTimes() pair shrink (>= 32px) missing (QA t5)")
check(re.search(r"put\('open',[^\n]*\n[^\n]*\n[^\n]*\n\s*fitTimes\(\);", html),"render() must call fitTimes() after setting #open/#close (QA t5)")
check("fitMain();fitTimes()});" in html and "fitTimes(true)})" in html, "fitTimes() must rerun on resize and when fonts load (QA t5)")
check(re.search(r"\.times b\{[^}]*white-space:nowrap", html), ".times b must stay white-space:nowrap (QA t5)")
# t1b: the screen-reader sentence rounds minutes up, so it changes once a minute on the phase-change beat.
check("const spoken=s=>{const m=Math.ceil(s/60)," in html, "spoken() must round minutes up (QA t1b)")
check(re.search(r"\.tb-in\{[^}]*min-height:64px", html) and re.search(r"\.tbrail\{[^}]*height:4px", html)
      and "html{scroll-padding-top:100px}" in html and "html.app{scroll-padding-top:calc(100px + env(safe-area-inset-top))}" in html,
      "top bar: 64px row + 4px rail under the 100px scroll padding, plus the safe-area inset in the iOS app")
# Countdown format: units always shown, minutes/seconds zero-padded ("6h 02m", "52m 14s", "45s").
check("const tbLeft=s=>s>=3600?`${Math.floor(s/3600)}${U('h')} ${pad2(Math.floor(s%3600/60))}${U('m')}`:s>=60?`${Math.floor(s/60)}${U('m')} ${pad2(s%60)}${U('s')}`:`${s}${U('s')}`;" in html,
      "top bar countdown format (tbLeft) changed: units always shown, zero-padded")
# Teal: on an early teal day, between chart open and open + 30 the countdown targets teal start; alerts stay on the chart times.
check("else if(tealT&&s<(o+30)*60&&o+30<c){st='legal';lbl=['Geese legal · teal in','Geese · teal in'];hero=tbLeft((o+30)*60-s);tgt=o+30;" in html
      and "const pts=[o-lead,o,c-lead,c]" in html, "top bar teal countdown (geese legal → teal start) or chart-time alerts missing")
# Screen readers: the visible pieces are aria-hidden; one hidden sentence (#tbsr) written only when it changes; role=timer kept.
check('<span class="tb-row" aria-hidden="true">' in html and 'class="vh" id="tbsr"' in html and "tbSet($('tbsr'),sr);" in html
      and 'id="topbar" role="timer"' in html, "top bar screen-reader text: aria-hidden visible row + one #tbsr sentence")
check('<div class="tbrail" aria-hidden="true">' in html and re.search(r"@media\(prefers-reduced-motion:no-preference\)\{[^\n]*#tbfill\{transition", html),
      "top bar rail must be aria-hidden and only animate without reduced motion")

# Search basics: title/description length, canonical, share tags, JSON-LD, FAQ visible on the page, robots + sitemap.
title = re.search(r"<title>(.*?)</title>", html, re.S)
desc = re.search(r'<meta name="description" content="([^"]*)">', html)
check(bool(title) and 10 <= len(htmllib.unescape(title.group(1))) <= 60, f"<title> missing or not 10-60 characters: {title and htmllib.unescape(title.group(1))!r}")
check(bool(desc) and 50 <= len(htmllib.unescape(desc.group(1))) <= 155, f"meta description missing or not 50-155 characters: {desc and htmllib.unescape(desc.group(1))!r}")
check('<link rel="canonical" href="https://wishootinghours.com/">' in html, "canonical link missing")
for tag in ("og:title", "og:description", "og:image", "og:url", "twitter:card"):
    check(re.search(rf'(property|name)="{tag}" content="[^"]+"', html), f"{tag} meta tag missing")
check((ROOT / "dist" / "icons" / "og.png").read_bytes()[16:24] == (1200).to_bytes(4, "big") + (630).to_bytes(4, "big"), "icons/og.png isn't 1200x630")
ld = {}
for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
    try:
        o = json.loads(block)
        ld[o.get("@type")] = o
    except ValueError as e:
        check(False, f"JSON-LD doesn't parse: {e}")
app = ld.get("WebApplication", {})
check(app.get("url") == "https://wishootinghours.com/" and app.get("offers", {}).get("price") == "0" and app.get("name"), "WebApplication JSON-LD missing or incomplete")
# Don't name the Android app before the Play app is live (both store apps live first). Drop this check then.
check("android" not in app.get("operatingSystem", "android").lower(), f"JSON-LD operatingSystem names Android before the Play app is live: {app.get('operatingSystem')!r}")
faq = ld.get("FAQPage", {}).get("mainEntity", [])
check(len(faq) >= 2, "FAQPage JSON-LD missing or has fewer than 2 questions")
text = htmllib.unescape(html)
for q in faq:  # Google requires FAQ structured data to match text visible on the page
    check(f"<h3>{q['name']}</h3><p>{q['acceptedAnswer']['text']}</p>" in text, f"FAQ question not shown on the page: {q['name']!r}")
about = re.search(r'<section class="about".*?</section>', html, re.S)
check(bool(about) and all(c in about.group(0) for c in NORTH), "rules text must list every Northern county (NORTH)")
robots = (ROOT / "dist" / "robots.txt").read_text(encoding="utf-8")
check("Allow: /" in robots and "Sitemap: https://wishootinghours.com/sitemap.xml" in robots, "robots.txt must allow all and point to the sitemap")
import xml.etree.ElementTree as ET  # noqa: E402
locs = [e.text for e in ET.parse(ROOT / "dist" / "sitemap.xml").getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
check(locs == ["https://wishootinghours.com/", "https://wishootinghours.com/map/", "https://wishootinghours.com/privacy.html"],
      f"sitemap.xml URLs: {locs}")

check(all(y in text for y in EST), f"the FAQ should name the estimated years {EST} ({{next}}/{{next2}} in seo.json)")

# App privacy ("Data Not Collected"): Google Fonts and GoatCounter are only requested from if(!wiApp){...} blocks inside a
# <script>, and wiApp is decided in the head before the first of them (iOS app = capacitor:, Android TWA = referrer/wiTwa).
third = [m.start() for m in re.finditer(r"fonts\.googleapis\.com|fonts\.gstatic\.com|gc\.zgo\.at|goatcounter\.com/count", html)]
check(len(third) >= 4, "Google Fonts / GoatCounter URLs not found in the page")
appchk = html.find("var wiApp=")
check(0 <= appchk < min(third or [0]), "the wiApp app check must come before any font or counter URL")
check(all(s in html[appchk:appchk + 1500] for s in ("capacitor:", "android-app://com.wishootinghours.twa", "wiTwa")),
      "the wiApp check must cover the iOS app (capacitor:) and the Android TWA (referrer + wiTwa)")
check("sessionStorage.setItem('wiTwa'" in html and "localStorage.setItem('wiTwa'" not in html,
      "wiTwa must live in sessionStorage: a TWA shares Chrome's localStorage, so it would stick to normal Chrome visits (QA B20)")
for pos in third:
    start = html.rfind("<script>", 0, pos)
    check(start > html.rfind("</script>", 0, pos) and "if(!wiApp){" in html[start:pos],
          f"font/counter URL loaded outside an if(!wiApp) script block: {html[pos - 60:pos + 30]!r}")

# Every element the script looks up with $('id') must exist in the page.
ids = set(re.findall(r'\bid="([\w-]+)"', html))
missing = sorted(set(re.findall(r"\$\('([\w-]+)'\)", html)) - ids)
check(not missing, f"script uses element ids missing from the page: {missing}")

# Lock Screen banner: every key LiveHunt.swift reads is sent by liveSync, every widget Swift file is added to the
# Xcode project by add_widget.rb (and to the preview renderer), and the brand name lives only in Brand.name.
live = (ROOT / "app" / "widget" / "LiveHunt.swift").read_text(encoding="utf-8")
keys = set(re.findall(r'call\.get(?:String|Double|Bool)\("(\w+)"\)', live))
m = re.search(r"nativePromise\('LiveHunt','start',\{(.*?)\}\)", html, re.S)
sent = set(re.findall(r"(?:^|,)\s*(\w+)(?=\s*[:,]|\s*$)", m.group(1))) if m else set()
check(m and keys <= sent, f"liveSync doesn't send LiveHunt keys {sorted(keys - sent)}")
add_widget = (ROOT / "app" / "add_widget.rb").read_text(encoding="utf-8")
preview = (ROOT / ".github" / "workflows" / "widget-preview.yml").read_text(encoding="utf-8")
for f in (ROOT / "app" / "widget").glob("*.swift"):
    check(f.name in add_widget, f"app/add_widget.rb doesn't add {f.name}")
    if f.name not in ("LiveHunt.swift", "WIHoursWidget.swift"):
        check(f.name in preview, f"widget-preview.yml doesn't compile {f.name}")
check("name: Widget App Intents metadata\n        continue-on-error: true\n" in preview,
      "widget-preview.yml: the q9 App Intents metadata step is diagnostic only (continue-on-error: true) (dx2)")
views = (ROOT / "app" / "widget" / "HuntViews.swift").read_text(encoding="utf-8")
check(len(re.findall(r'"WI (?:Shooting )?Hours"', views)) == 1, "HuntViews.swift: put the brand name only in Brand.name")

# Lock Screen countdown switch (iOS app only): hidden on the web/Android, off (wiLive '0') skips liveSync and ends the
# banner, and LiveHunt.start keeps a running banner for the same window instead of ending + restarting it every open.
check('id="livebtn" aria-pressed="true" hidden>' in html and "if(NATIVE){$('livebtn').hidden=false;" in html,
      "the Lock Screen countdown switch (#livebtn) must be hidden except in the iOS app")
check("if(!NATIVE||first||!liveOn)return;" in html and "localStorage.getItem('wiLive')!=='0'" in html,
      "liveSync must do nothing while the Lock Screen countdown switch is off (wiLive)")
sl = re.search(r"function setLive\(on\)\{[^\n]*\n[^\n]*\n", html)
check(bool(sl) and "nativePromise('LiveHunt','stop'" in sl.group(0), "turning the Lock Screen countdown off must end the banner (LiveHunt.stop)")
st = re.search(r"@MainActor static func run\(.*?\n    \}\n", live, re.S)
check(bool(st) and "Self.same(" in st.group(0) and "Self.maxAge" in st.group(0)
      and st.group(0).index("Self.same(") < st.group(0).index("await Self.endAll()"),
      "LiveHunt.start (run) must keep a running banner for the same window (same/maxAge) before ending and restarting it")
# QA i11: overlapping start calls (both waiting for the app to become active) must not make two banners: each start
# waits for the one before it (startQueue) and only then decides; stop waits for a start in flight too.
sq = re.search(r"@objc func start\(.*?\n    \}\n", live, re.S)
check(bool(sq) and "let before = Self.startQueue" in sq.group(0) and "await before?.value" in sq.group(0)
      and "Self.startQueue = mine" in sq.group(0) and "await Self.run(" in sq.group(0)
      and "@MainActor static var startQueue" in live,
      "LiveHunt.start must run one at a time (startQueue) so two overlapping calls can't leave two banners")
# QA i12: stop joins the same queue (an off -> on within seconds can't end the new banner), and a start answers
# within answerWithin (< the page's 10 s "didn't answer" timer) however long it waited in the queue.
sp = re.search(r"@objc func stop\(.*?\n    \}\n", live, re.S)
check(bool(sp) and "let before = Self.startQueue" in sp.group(0) and "Self.startQueue = mine" in sp.group(0)
      and "await Self.endAll()" in sp.group(0), "LiveHunt.stop must go through startQueue (QA i12)")
aw = re.search(r"static let answerWithin: TimeInterval = (\d+)", live)
check(bool(aw) and int(aw.group(1)) < 10 and "1e4));" in html and "deadline: deadline)" in live
      and "waitUntilActive(by: deadline" in live and "guard Date() < deadline" in live,
      "LiveHunt.start must answer within answerWithin (< the page's 10 s timeout) (QA i12)")
check("why==='busy'?'':" in html, "the page must stay quiet on a 'busy' LiveHunt answer (it retries on the next refresh)")

# Banner / rect widget headers (QA i11): above the default text size they use the short labels so they don't truncate.
check("s.label(phase, large: dts > .large)" in views and views.count("m.label(large: dts > .large)") == 2
      and '"Tomorrow") : teal ? "Tomorrow · teal legal in"' in views and 'large ? "Ends in" : "Legal · ends in"' in views,
      "banner and widget header labels must switch to short wording above the default text size (QA i11)")
check(".padding(.bottom, 10)" in views, "the banner's bottom padding is 10 pt so the default banner stays under 160 pt (QA i11)")

# iOS build hygiene (i4): privacy manifests in both targets, a pinned runner image + Xcode, unique build numbers,
# Swift 6 prep (no static var in the widget).
import plistlib
for f, apis in (("app/privacy/PrivacyInfo.xcprivacy", {"NSPrivacyAccessedAPICategoryUserDefaults"}),
                ("app/widget/PrivacyInfo.xcprivacy", set())):
    pm = plistlib.loads((ROOT / f).read_bytes())
    check(pm.get("NSPrivacyTracking") is False and pm.get("NSPrivacyTrackingDomains") == []
          and pm.get("NSPrivacyCollectedDataTypes") == []
          and {a["NSPrivacyAccessedAPIType"] for a in pm.get("NSPrivacyAccessedAPITypes", [])} == apis,
          f"{f}: no tracking, no collected data, required-reason APIs exactly {sorted(apis) or 'none'}")
check("UserDefaults" in live, "LiveHunt.swift no longer uses UserDefaults: drop it from app/privacy/PrivacyInfo.xcprivacy")
check("group.new_file('PrivacyInfo.xcprivacy')" in add_widget and "FileUtils.cp('privacy/PrivacyInfo.xcprivacy'" in add_widget
      and "app.add_resources(" in add_widget and "PrivacyInfo.xcprivacy]" in add_widget,
      "add_widget.rb must add PrivacyInfo.xcprivacy to the widget and the app targets")
ios_yml = (ROOT / ".github" / "workflows" / "ios.yml").read_text(encoding="utf-8")
for name, y in (("ios.yml", ios_yml), ("widget-preview.yml", preview)):
    runs = re.findall(r"runs-on: (.+)", y)
    check(runs and all(r.strip() == "${{ inputs.runner || 'macos-latest' }}" for r in runs)
          and re.search(r'runner:\n(?:        .*\n)*?        default: "macos-latest"\n', y)
          and '- "macos-26-intel"' in y and '- "macos-26"\n' not in y and "- macos-26\n" not in y
          and re.search(r'XCODE: "\d+\.\d+"', y) and 'X="/Applications/Xcode_${XCODE}.app"' in y
          and 'sudo xcode-select -s "$X"' in y and "ls -d /Applications/Xcode*; exit 1" in y,
          f"{name}: runs-on the runner input (default macos-latest, Intel fallback macos-26-intel; macos-26 arm64 never got a runner) "
          "with Xcode pinned (XCODE + xcode-select, newest 26.x if missing, fail listing versions)")
    check(re.search(r"^concurrency:\n  group: ios-mac\n  cancel-in-progress: false", y, re.M),
          f"{name}: top-level concurrency group ios-mac with cancel-in-progress: false (board c28)")
xv = [re.search(r'XCODE: "([\d.]+)"', y) for y in (ios_yml, preview)]
check(all(xv) and xv[0].group(1) == xv[1].group(1), "ios.yml and widget-preview.yml must pin the same Xcode")
check("BUILD=$(( GITHUB_RUN_NUMBER * 10 + GITHUB_RUN_ATTEMPT ))" in ios_yml and 'CURRENT_PROJECT_VERSION="$BUILD"' in ios_yml
      and '[ "$BUILD" -gt 22 ]' in ios_yml,
      "ios.yml build number must be run_number*10 + run_attempt (unique on re-runs, above build 22)")

# Repo + workflow hygiene (SecOps S7, S8, S9, S16, S17).
try:
    tracked = subprocess.run(["git", "ls-files", "--", "store"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    check(tracked.strip() == "", "store/ (private company notes) is tracked by git: git rm -r --cached store")
except (OSError, subprocess.CalledProcessError):
    print("  (git not available: skipped the store/ tracking check)")
check(re.search(r"^store/$", (ROOT / ".gitignore").read_text(encoding="utf-8"), re.M),
      ".gitignore must list store/ (private notes never go in the public repo)")
for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
    y = wf.read_text(encoding="utf-8")
    for u in re.findall(r"uses:\s*(\S+)(.*)", y):
        if u[0].startswith("./.github/workflows/"):   # a reusable workflow in this repo (same commit)
            continue
        check(re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u[0]) and re.match(r"\s+# v\d", u[1]),
              f"{wf.name}: pin {u[0]} to a full commit SHA with a '# vX.Y.Z' comment")
    top = y.split("\njobs:", 1)[0]
    check(not re.search(r"^\s*[\w-]+:\s*write", top, re.M),
          f"{wf.name}: no write permissions or id-token at the workflow level; grant them per job")
    # run: scripts must not interpolate ${{ }} (inputs reach them through env:)
    for m in re.finditer(r"^( *)(?:- )?run: \|?(.*)\n((?:\1  .*\n|\s*\n)*)", y, re.M):
        check("${{" not in m.group(2) + m.group(3), f"{wf.name}: a run: script interpolates ${{{{ }}}}; pass it via env:")
    # dx2: every job that runs on a runner has a timeout-minutes (a hung Mac job otherwise burns up to 6 h);
    # Mac jobs get >= 60 (builds take ~15-30 min), map-data's county job >= 120 (one county's first run with new basemap
    # and DNR caches; mbC1b matrix).
    # Jobs that call a reusable workflow (uses: ./...) can't set one; the called job has its own.
    _body = y.split("\njobs:\n", 1)[1] if "\njobs:\n" in y else ""
    for jn, jt in re.findall(r"^  ([\w-]+):\n((?:(?:    .*|\s*)\n)*)", _body + "\n", re.M):
        if "runs-on:" not in jt:
            continue
        tm = re.search(r"^    timeout-minutes: (\d+)\s*$", jt, re.M)
        floor = 60 if "macos" in jt else 120 if (wf.name, jn) == ("map-data.yml", "county") else 1
        check(tm and floor <= int(tm.group(1)) <= 360,
              f"{wf.name}: job {jn} needs timeout-minutes (>= {floor}, <= 360) (dx2)")
pages_yml =(ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
map_yml = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")


def jobs_of(y):
    """{job name: job text} for a workflow's top-level jobs."""
    body = y.split("\njobs:\n", 1)[1]
    return dict(re.findall(r"^  ([\w-]+):\n((?:(?:    .*|\s*)\n)*)", body + "\n", re.M))


pj, mj = jobs_of(pages_yml), jobs_of(map_yml)
check(set(pj) == {"changes", "map", "map-alert", "names-dry-run", "map-s3", "names-off", "names-off-alert", "names-served"}
      and set(mj) == {"counties", "county", "assemble", "names-publish"},
      f"pages.yml jobs should be changes/map/map-alert/names-dry-run/map-s3/names-off/names-off-alert/names-served (no Pages deploy, card H7; names API kill "
      f"switch NA4; names served check, PR 85) and map-data.yml counties/county/assemble (mbC1b matrix)/names-publish (NA4), got {sorted(pj)} / {sorted(mj)}")
# H7: GitHub Pages no longer deploys anything; site.yml + map-data.yml's S3 publish are the deploys.
_wfs_all = "".join(f.read_text(encoding="utf-8") for f in (ROOT / ".github" / "workflows").glob("*.yml"))
check(not re.search(r"deploy-pages|configure-pages|upload-pages-artifact|pages: write|name: github-pages", _wfs_all),
      "card H7: no workflow deploys GitHub Pages (deploy-pages / configure-pages / pages: write / the github-pages artifact)")
# mb19 (owner, Dec 2 2026): removals go out in a weekly rebuild (Mondays ~06:00 Chicago) plus manual runs, not an hourly
# removal-list check. Every scheduled and manual run builds; a push builds when it changed a map input (e48,
# check_e48_map_paths); map_data.py still fails closed without the list.
_cron = re.findall(r'^\s+- cron: "([^"]+)"', pages_yml, re.M)
check(_cron == ["7 12 * * 1"] and "workflow_dispatch:" in pages_yml and "\n  push:\n    branches: [main]" in pages_yml
      and "needs: removals" not in pages_yml and "removals-seen" not in pages_yml
      and re.findall(r"^    if: (.*)$", pj["map"], re.M) == ["${{ !cancelled() && needs.changes.outputs.build != 'false' }}"],
      f"pages.yml: one weekly schedule (Monday 12:07 UTC = ~06:00 Chicago) + push + manual; the map builds unless the "
      f"changes job said false (mb19, e48), got {_cron}")
for name, j in list(pj.items()) + [("map-data " + k, v) for k, v in mj.items()]:
    check(not re.search(r"^\s+environment:", j, re.M),
          f"{name}: no environment: outside deploy (the removals role trusts only the plain refs/heads/main OIDC subject)")
    check("permissions:" in j, f"{name}: set permissions per job")
    if "id-token: write" in j:
        check(name in ("map", "map-data county", "map-data assemble", "names-off", "names-served", "map-data names-publish"),
              f"{name}: no id-token: write needed here")
check("id-token: write" in pj["map"] and "id-token: write" in mj["county"] and "id-token: write" in mj["assemble"]
      and "id-token" not in pj["map-alert"] and "id-token" not in pj.get("names-off-alert", "") and "id-token" not in mj["counties"] and "secrets." not in mj["counties"],
      "pages.yml / map-data.yml: id-token only for the removals read (county jobs) and the map-data role "
      "(county + assemble); the county list job has no secrets")
_up_secrets = re.findall(r"^      ([A-Z_]+): \$\{\{ secrets\.([A-Z_]+) \}\}$", pj["map"], re.M)
check("uses: ./.github/workflows/map-data.yml" in pj["map"] and "secrets: inherit" not in pages_yml
      and sorted(a for a, b in _up_secrets if a == b) == ["CWD_HIDE", "MAPDATA_ROLE_ARN", "NAMES_BUCKET", "NAMES_PUBLISH_ROLE_ARN",
                                                          "REMOVALS_BUCKET", "REMOVALS_ROLE_ARN", "SITE_BUCKET",
                                                          "SITE_DISTRIBUTION_ID"] and len(_up_secrets) == 8,
      "pages.yml: job map calls map-data.yml and passes only the removals, map-data, names API and CWD hide-list secrets")
# Parallel Engineering (p1): PRs to main get a read-only build + check ("pr-check / build") and may not change dist/.
pr_yml = (ROOT / ".github" / "workflows" / "pr-check.yml").read_text(encoding="utf-8")
prj = jobs_of(pr_yml)
check("name: pr-check\n" in pr_yml and set(prj) == {"build"} and re.search(r"^on:\n  pull_request:\n    branches: \[main\]", pr_yml, re.M)
      and "pull_request_target" not in pr_yml and "secrets." not in pr_yml and re.findall(r"^\s+[\w-]+: write", pr_yml, re.M) == []
      and "id-token" not in pr_yml and "deploy-pages" not in pr_yml and "environment:" not in pr_yml,
      "pr-check.yml: workflow 'pr-check', one job 'build', on pull_request to main only, read-only, no secrets/deploy")
check("python build.py" in prj["build"] and "python tools/check.py" in prj["build"] and "node-version: 22" in prj["build"]
      and "requirements.txt" in prj["build"],
      "pr-check.yml: build installs requirements.txt, runs build.py + check.py with Node 22 (JS syntax check)")
check("git diff --name-only HEAD^1 HEAD -- dist" in prj["build"] and "fetch-depth: 2" in prj["build"]
      and prj["build"].index("-- dist") < prj["build"].index("python build.py"),
      "pr-check.yml: fail a PR that changes dist/ (checked before the build rewrites it)")
# Map Step B (B2/B3): the removal list and owner names never reach the repo, logs, caches, artifacts or the iOS app.
sys.path.insert(0, str(ROOT / "tools"))
import map_data  # noqa: E402  (tools/map_data.py; its planning logic is stdlib-only)
# IN2: the CWD station list (finish() / restore() through cwd_once) never reaches the network in the checks; check_in2
# tests the real cwd_layer / cwd_once (_CWD_LAYER, _CWD_ONCE) with the network faked.
_CWD_LAYER, _CWD_ONCE = map_data.cwd_layer, map_data.cwd_once
map_data.cwd_once, map_data.cwd_mark_skipped = (lambda live: None), (lambda: None)


def _rings_cache(real):
    """dx-v: county_rings() parses data/wi-counties.json on every call, and the fake publishes / builds below call it
    thousands of times (~45 s). Same answer for the same file: remember it per (county, file, size, mtime) and hand out
    fresh lists, so nothing a caller does to them leaks. Errors (an unknown county) still come from the real function.
    With no path it reads map_data.ROOT's file at call time, like the real function, so a test that points map_data.ROOT
    at a fake repo gets that repo's outlines (keyed by the resolved file), never the cached real ones."""
    memo = {}

    def county_rings(name, path=None):
        p = Path(path or Path(map_data.ROOT) / "data" / "wi-counties.json")
        try:
            st = p.stat()
            key = (str(name).lower(), str(p.resolve()), st.st_size, st.st_mtime_ns)
        except (OSError, AttributeError, TypeError):
            return real(name, path)
        if key not in memo:
            memo[key] = real(name, p)
        return [list(r) for r in memo[key]]
    county_rings.__doc__, county_rings.__wrapped__ = real.__doc__, real
    return county_rings


map_data.county_rings = _rings_cache(map_data.county_rings)
IDS_MIN_REAL = dict(map_data.IDS_MIN)
map_data.IDS_MIN = {}   # the fake counties below have a handful of parcels; check_na7a() tests the real minimums
try:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    bad = [f for f in files if re.search(r"(^|/)suppressions[^/]*\.json$|(^|/)names-[^/]*\.json$|(^|/)ids-\d{3}\.json$|"
                                         r"^dist/map/data/|\.pmtiles$", f)]
    check(not bad, f"map data / removal list files are tracked by git: {len(bad)} file(s) under dist/map/data or named like them")
except (OSError, subprocess.CalledProcessError):
    print("  (git not available: skipped the map data tracking check)")
check(re.search(r"^dist/map/data/$", (ROOT / ".gitignore").read_text(encoding="utf-8"), re.M),
      ".gitignore must list dist/map/data/ (map data is built in CI only)")
for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
    y = wf.read_text(encoding="utf-8")
    for line in y.splitlines():
        code = line.split(" #", 1)[0]
        check(not re.search(r"(?<![\w-])(cat|echo|printf|jq|head|tail|less|more|tee|base64|xxd|od)(?![\w-])[^|;]*(suppressions|names-|map-work)", code)
              and not re.search(r"(suppressions|names-|map-work)[^|;]*\|\s*(cat|jq|head|tail|tee|base64)(?![\w-])", code)
              and "aws s3 cp" not in code,
              f"{wf.name}: never print the removal list, names or raw parcels: {code.strip()[:60]}")
    for m in re.finditer(r"uses: actions/(cache[\w/]*|upload-artifact)@.*\n(?:\s+(?!path:).*\n)*?\s+path:\s*(.*)", y):
        path = m.group(2).strip()
        if m.group(1).startswith("cache"):
            check(re.search(r"map-cache/(base|dnr)$", path),
                  f"{wf.name}: cache only the basemap / DNR layers, not {path}")
        elif wf.name in ("pages.yml", "map-data.yml"):
            check(False, f"{wf.name}: no artifacts at all (fragments with names go only to the private S3 prefix)")
    if wf.name not in ("pages.yml", "map-data.yml"):
        check("map_data" not in y and "map-data.yml" not in y and "REMOVALS_" not in y,
              f"{wf.name}: only pages.yml / map-data.yml build map data or read the removal list")
check("upload-artifact" not in map_yml + pages_yml and "download-artifact" not in map_yml + pages_yml,
      "map-data.yml / pages.yml upload and download no artifacts (H7: no Pages artifact; fragments go via private S3)")
check('rm -rf "$RUNNER_TEMP/suppressions.json" "$RUNNER_TEMP/map-work"' in map_yml and "if: always()" in map_yml
      and 'f="$RUNNER_TEMP/suppressions.json"' in map_yml,
      "map-data.yml: the removal list lives only in $RUNNER_TEMP and is deleted at the end (if: always())")
check("secrets.REMOVALS_ROLE_ARN" in map_yml and "secrets.REMOVALS_BUCKET" in map_yml
      and "vars.REMOVALS" not in map_yml + pages_yml and "vars.NAMES_LIVE" in map_yml
      and "mask-aws-account-id: true" in map_yml
      and all("aws-actions/" not in j for k, j in pj.items() if k not in ("names-off", "names-served"))
      and "REMOVALS_" not in pj["map-s3"] + pj["names-served"],
      "removals role ARN and bucket come from Actions secrets (masked), NAMES_LIVE from a variable")
_rm_assume = re.findall(r"continue-on-error: true\n\s+uses: aws-actions/configure-aws-credentials@.*\n\s+with:\n"
                        r"\s+role-to-assume: \$\{\{ secrets\.REMOVALS_ROLE_ARN \}\}", mj["county"])
check(len(_rm_assume) == 1 and map_yml.count("secrets.REMOVALS_ROLE_ARN }}\n") == 1 + len(_rm_assume)
      and "REMOVALS_" not in mj["assemble"] + mj["counties"] + mj["names-publish"] + pj["names-off"]
      and map_yml.count("aws-actions/configure-aws-credentials@") == 6   # county 2, assemble 3 (NA6 pointer), names-publish 1
      and mj["county"].count("aws-actions/configure-aws-credentials@") == 2 and "continue-on-error: true\n" in mj["county"].split("strategy:")[0],
      "an AWS/OIDC hiccup must not stop the site deploy: the removals assume is continue-on-error (map_data.py still "
      "fails without the list when NAMES_LIVE is true), only the county jobs read the list, and a county job can't fail the run")
check(re.search(r"PMTILES_SHA256: [0-9a-f]{64}", map_yml) and "sha256sum -c" in map_yml
      and re.search(r'PROTOMAPS_BUILD: "\d{8}"', map_yml),
      "map-data.yml: go-pmtiles checked by sha256 and the Protomaps build date pinned")
for name, y in (("ios.yml", ios_yml), ("widget-preview.yml", preview)):
    gen = y.split("npx cap add ios", 1)[0].rsplit("run: |", 1)[-1]
    check("rm -rf ../dist/map/data" in gen, f"{name}: remove dist/map/data before npx cap add/sync (never bundle map data)")
check("/map/data/" in (ROOT / "src" / "sw.js").read_text(encoding="utf-8").split("if (url.origin === location.origin) {")[0],
      "sw.js: let /map/data/ requests pass through (no Cache Storage copy of names)")
check(set(map_data.V12_FIELDS) == {"STATEID", "OWNERNME1", "OWNERNME2", "AUXCLASS"},
      "map_data.py: read only STATEID, owner names and AUXCLASS from V12 (never PSTLADRESS / SITEADRESS)")
check(all("OWNER" not in f for L in map_data.LAYERS for f in L[3].values()) and "OWNER" not in json.dumps(map_data.LAYERS),
      "map_data.py: never request OWNER_TEXT (or any owner field) from the DNR layers")
# Fail-closed planning with fake parcels (never real data). No Fail message may quote an ID or a name.
_rows = [("FAKE01", ["ALPHA A"]), ("FAKE02", ["BRAVO B"]), ("FAKE02", ["BRAVO B"]), ("FAKE03", None),
         ("FAKE04", ["DELTA D"]), ("FAKE05", ["ECHO E"]), ("FAKE05", ["OTHER O"]), ("", ["NOID"])]


def _plan(supp, live=False):
    try:
        return map_data.plan(_rows, "JACKSON", supp, live)
    except map_data.Fail as e:
        check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO|ZZZ", str(e)), "map_data.Fail messages must not quote IDs or names")
        return str(e)


def _s(parcels, pending=()):
    return {"version": 1, "parcels": [{"id": i, "county": c, "added": "2026-12-02"} for i, c in parcels],
            "pending_noise": [{"county": c, "seed": "x", "n": 20, "added": "2026-12-02"} for c in pending]}


_r = _plan(_s([("FAKE02", "JACKSON"), ("ZZZ9", "ADAMS")]))
check(not isinstance(_r, str) and sorted(_r[0]) == ["FAKE01", "FAKE04"] and _r[1]["dup_ids"] == 2 and _r[1]["matched"] == 1,
      "map_data.plan: a removed STATEID must hide every row with it; disagreeing duplicate rows show no name")
check(isinstance(_plan(_s([("FAKE99", "JACKSON")])), str), "map_data.plan: an unmatched removal must fail the build")
check(isinstance(_plan(_s([("FAKE01", "ADAMS")])), str), "map_data.plan: a removal naming the wrong county must fail")
# mb19: decoys are off (owner, Dec 2 2026). An empty pending_noise is a no-op; any pending set, for any county, names
# live or not, fails the names layer (so it shows up in the "Map data build failing" issue).
check(isinstance(_plan(_s([], ["JACKSON"]), live=True), str) and isinstance(_plan(_s([], ["JACKSON"])), str)
      and isinstance(_plan(_s([], ["ADAMS"]), live=True), str) and not isinstance(_plan(_s([]), live=True), str)
      and not isinstance(_plan({"version": 1, "parcels": []}, live=True), str),
      "map_data.plan: any pending decoy set fails the names layer (decoys are off, mb19); none is a no-op")
check(isinstance(_plan(None, live=True), str) and not isinstance(_plan(None), str),
      "map_data.plan: an unreadable removal list is fatal when NAMES_LIVE is true")
check(isinstance(_plan({"version": 2, "parcels": []}), str) and isinstance(_plan(_s([(" ", "JACKSON")])), str),
      "map_data.plan: a malformed removal list must fail")
check(map_data.owner("NOT AVAILABLE NOT AVAILABLE", "") is None and map_data.owner("A B", "NOT AVAILABLE") is None
      and map_data.owner("UNKNOWN-POND", "") is None and map_data.owner("  ", "") is None
      and map_data.owner(" SMITH  JOHN ", "SMITH JANE") == ["SMITH JOHN", "SMITH JANE"],
      "map_data.owner: blank / NOT AVAILABLE / UNKNOWN show as Private")
check(map_data.land_class("W5") == "mfl-open" and map_data.land_class("X4,W8") == "mfl-closed"
      and map_data.land_class("G1") is None,
      "map_data.land_class: AUXCLASS W5/W7 = MFL open, W6/W8 closed, MFL wins over other codes")

# The map never blocks the hours deploy (source failure -> last good map data from the live site; removal-list failure
# -> names layer withheld only). Fake files and a fake fetch only; no network.
# Only the alert jobs (map-alert, names-off-alert) may write issues (NA4 v3); each writes its one deduped issue inside its
# own concurrency group (never cancel-in-progress), so two overlapping runs can't create it twice.
_issue_jobs = sorted(k for w in (pj, mj) for k, j in w.items() if re.search(r"issues:\s*write", j))
check(_issue_jobs == ["map-alert", "names-off-alert"] and "issues:" not in map_yml
      and all(re.search(r"^      [a-z-]+: write$", j, re.M) is None or re.findall(r"^      ([a-z-]+): write$", j, re.M) == ["issues"]
              for j in (pj["map-alert"], pj.get("names-off-alert", "")))
      and "concurrency:\n      group: issue-map-data\n      cancel-in-progress: false" in pj["map-alert"]
      and "concurrency:\n      group: issue-names-kill-switch\n      cancel-in-progress: false" in pj.get("names-off-alert", "")
      and all("REMOVALS_" not in j and "checkout" not in j and "secrets." not in j for j in (pj["map-alert"], pj.get("names-off-alert", ""))),
      f"pages.yml: only map-alert and names-off-alert have issues: write (and nothing else to write), each in its own "
      f"issue concurrency group (no duplicate issues): {_issue_jobs}")
check("map-alert" in pj and "issues: write" in pj["map-alert"]
      and "if: ${{ !cancelled() && needs.map.result != 'cancelled' && needs.map.result != 'skipped' }}" in pj["map-alert"]
      and re.search(r"^    needs: \[map, names-served\]$", pj["map-alert"], re.M)
      and '[ "$STATUS" = "ok" ] && [ "$S3" = "success" ] && [ "$SWEEP" != "failure" ] && [ "$MAPJOB" = "success" ]' in pj["map-alert"]
      and "Build fragments not deleted" in pj["map-alert"] and "kill switch" in pj["map-alert"]
      and "steps.sweepnames.outcome == 'failure' && 'failure' || steps.sweep.outcome }}" in mj["assemble"] and "SWEEP: ${{ needs.map.outputs.sweep }}" in pj["map-alert"]
      and '[ -n "$SITE_DISTRIBUTION_ID" ]' in mj["county"]
      and 't="Map data build failing"' in pj["map-alert"] and "gh issue edit" in pj["map-alert"]
      and "gh issue close" in pj["map-alert"],
      "pages.yml: map-alert needs only map (and names-served, PR 85) and opens one 'Map data build failing' issue (edit, don't duplicate), closes "
      "it when the map builds again")
_mstep = mj["county"].split("name: Map data (counts only)", 1)[-1].split("\n      - ", 1)[0]
_astep = mj["assemble"].split("- name: Assemble map data (counts only)", 1)[-1].split("\n      - ", 1)[0]
check("id: map" in _mstep and "|| {" in _mstep and "--fragment" in _mstep and '--counties "$FIPS"' in _mstep
      and "continue-on-error" not in _mstep and '--simulate "$SIMULATE"' in _mstep and "SIMULATE: ${{ inputs.simulate }}" in _mstep
      and '--removals-key "$KEY"' in _mstep
      and "id: map" in _astep and "|| {" in _astep and 'rm -rf "$RUNNER_TEMP/mapdata"' in _astep and "map_status=error" in _astep
      and "--assemble" in _astep and "--pages-out" not in _astep and "dist/map/data" not in _astep and "continue-on-error" not in _astep
      and '--simulate "$SIMULATE"' in _astep and "SIMULATE: ${{ inputs.simulate }}" in _astep
      and "map_status: ${{ steps.map.outputs.map_status }}" in mj["assemble"]
      and "value: ${{ jobs.assemble.outputs.map_status }}" in map_yml
      and "simulate: ${{ inputs.simulate_map_failure }}" in pj["map"] and "simulate_map_failure:" in pages_yml,
      "map-data.yml: the map step never fails the job (a crash ships no map data, map_status=error); dry-run input wired")
check(map_data.LIVE == "https://wishootinghours.com/map/data/" and map_data.SIMULATE == ("", "source", "privacy"),
      "map_data.py: restores from the live site's /map/data/; dry runs are source / privacy")
import contextlib, hashlib as _hl, io, os, tempfile as _tf  # noqa: E402
# PR 85: the fake builds stage their names API plan under a run tag like CI's (<run id>-<attempt>); outside Actions
# map_data.run_tag() is "local-1", which write_names_api refuses, and that now fails closed (markers removed).
os.environ.setdefault("GITHUB_RUN_ID", "9000000000")
os.environ.setdefault("GITHUB_RUN_ATTEMPT", "1")


# NA7bc: the fake builds have no parcel geometry, so no names API shards: _fake_handover stands in for map_data.handover()
# (which is tested on its own) and records the names each county would hand to the names API staging.
_HANDED = {}


_REAL_HANDOVER = map_data.handover


def _fake_handover(api, r, fips):
    """The real handover (no staging folder -> no marker), recording the names each county handed to the staging. The
    build helpers pass --names-api, as the assemble job always does."""
    if not _REAL_HANDOVER(api, r, fips):
        return False
    _HANDED[fips] = api[fips][1]
    return True


def _fake_site(names_key=None, corrupt=None, kind="all", legacy=False):
    """A fake deployed /map/data/: {url: bytes}. names_key not None: the county is on the names API (api: 1, an ownership
    file, removals = names_key when set); legacy: a names file from before NA7bc too. kind None: a pre-NA7a names index
    (no ids_kind)."""
    # Every parcel ID (mbC1b-2; a names county's too since NA7a): more IDs than names (S46 C4).
    fl = {"base-053.pmtiles": b"BASE", "overlays-053.pmtiles": b"OVER", "ids-053.json": b'["FAKE01","FAKE09"]'}
    c = {"fips": "053", "name": "Jackson", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles",
         "ids": "ids-053.json", "names": None}
    if kind is not None:
        c["ids_kind"] = kind
    if names_key is not None:
        fl["own-053.pmtiles"] = b"OWN"
        c.update(api=1, api_run="100-1", own="own-053.pmtiles")
    if legacy:
        fl["names-053-0123456789ab.json"] = b'{"FAKE01":["ALPHA A"]}'
        c["names"] = "names-053-0123456789ab.json"
    if names_key:
        c["removals"] = names_key
    man = {"version": 1, "built": "2026-12-01T00:00:00Z", "counties": [c],
           "files": {k: {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()} for k, v in fl.items()}}
    site = {"L/" + k: v for k, v in fl.items()}
    site["L/manifest.json"] = json.dumps(man).encode()
    if corrupt:
        site["L/" + corrupt] += b"x"
    return site


def _restore(site, key):
    d = Path(_tf.mkdtemp()) / "data"
    try:
        st = map_data.restore("L/", d, key, fetch=lambda u: (site[u], {}))
        return st, sorted(p.name for p in d.iterdir()), (d / "manifest.json").read_bytes(), d
    except map_data.Fail as e:
        check(not re.search(r"FAKE|ALPHA", str(e)), "map_data.Fail messages must not quote IDs or names")
        return str(e), [], b"", d


_site = _fake_site()
_r = _restore(_site, "")
# NA7bc review: a whole-set restore where one county loses its names stages an empty names API plan, so no county keeps
# its marker (manifest and names API agree): Jackson matches K1, a second county was built with K0.
_s2 = _fake_site("K1")
_m2 = json.loads(_s2["L/manifest.json"])
_m2["counties"].append(dict(_m2["counties"][0], fips="081", name="Monroe", removals="K0", own=None))
_s2["L/manifest.json"] = json.dumps(_m2).encode()
_r2 = _restore(_s2, "K1")
_c2 = json.loads(_r2[2])["counties"] if _r2[2] else []
check(_r2[0] == "restored-no-names" and _c2 and not any("api" in c or c.get("own") for c in _c2)
      and "own-053.pmtiles" not in _r2[1],
      f"map_data.restore (NA7bc): one county losing its names drops every county's names API marker and ownership file: {_r2[:2]}")
check(_r[0] == "restored" and _r[1] == ["base-053.pmtiles", "ids-053.json", "manifest.json", "overlays-053.pmtiles"]
      and _r[2] == _site["L/manifest.json"],
      "map_data.restore: a source failure republishes the deployed map data with a byte-identical manifest")
check(_r[0] == "restored" and map_data.guard(_r[3], names_ok=False) is None,
      "map_data.guard: the restored set passes the last-line check")
check(_restore(_fake_site(corrupt="overlays-053.pmtiles"), "")[0].startswith("last good map data"),
      "map_data.restore: a file that doesn't match the deployed manifest's sha256 is refused")
_s2 = _fake_site()
_m2 = json.loads(_s2["L/manifest.json"])
_m2["files"]["evil.json"] = {"bytes": 1, "sha256": "0" * 64}
_s2["L/manifest.json"] = json.dumps(_m2).encode()
check(_restore(_s2, "")[0].startswith("last good map data"), "map_data.restore: unexpected file names in the manifest are refused")
_r = _restore(_fake_site("K1"), "K1")
check(_r[0] == "restored" and "own-053.pmtiles" in _r[1] and json.loads(_r[2])["counties"][0].get("api") == 1,
      "map_data.restore: keeps the names API marker + ownership file only when the removal list version is the one "
      "they were built with")
for _k, _why in (("K2", "the removal list changed"), ("", "the list wasn't read / names aren't live")):
    _r = _restore(_fake_site("K1"), _k)
    _m = json.loads(_r[2] or b"{}")
    _c0 = _m.get("counties", [{}])[0]
    check(_r[0] == "restored-no-names" and not any(n.startswith(("names-", "own-")) for n in _r[1])
          and _c0.get("names") is None and _c0.get("own") is None and "api" not in _c0 and "removals" not in _c0
          and not any(n.startswith(("names-", "own-")) for n in _m.get("files", {})),
          f"map_data.restore: drop the names API marker and ownership file when {_why}")
_r = _restore(_fake_site(""), "K1")
check(_r[0] == "restored-no-names", "map_data.restore: a names API marker with no recorded removal-list version is dropped")
_r = _restore(_fake_site("K1", legacy=True), "K1")
_m = json.loads(_r[2] or b"{}")
check(_r[0] == "restored" and not any(n.startswith("names-") for n in _r[1]) and _m["counties"][0].get("names") is None
      and _m["counties"][0].get("api") == 1 and not any(n.startswith("names-") for n in _m["files"])
      and map_data.guard(_r[3], names_ok=True) is None,
      "map_data.restore (NA7bc): a deployed names file from before NA7bc is always dropped (names only via the API)")
_r = _restore(_fake_site(None, legacy=True), "K1")
check(_r[0] == "restored-no-names" and not any(n.startswith("names-") for n in _r[1]),
      "map_data.restore (NA7bc): a names file without the names API marker is dropped (restored-no-names)")
for _ok in (False, True):
    _d = Path(_tf.mkdtemp())
    (_d / "names-053-0123456789ab.json").write_bytes(b"{}")
    (_d / "manifest.json").write_text(json.dumps({"files": {"names-053-0123456789ab.json": {}}}))
    try:
        map_data.guard(_d, names_ok=_ok)
        check(False, f"map_data.guard (NA7bc): a names file must fail the last-line check (names allowed: {_ok})")
    except map_data.Fail:
        pass


def _fake_build(supp, live, site, v12_fail=False, simulate="", dry=False):
    """Runs map_data.main() with the network tools faked. Returns (status, files, manifest)."""
    saved = {k: getattr(map_data, k) for k in ("v12", "dnr_layers", "basemap", "run", "get", "water_index", "handover")}
    _HANDED.clear()
    map_data.handover = _fake_handover
    env = {k: os.environ.pop(k) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY") if k in os.environ}
    tmp = Path(_tf.mkdtemp())
    out_status = tmp / "status"
    os.environ["GITHUB_OUTPUT"] = str(out_status)

    def v12(county, work, *_):
        if v12_fail:
            raise OSError("fake network failure FAKE01")
        (work / "parcel.geojson").write_text("")
        return list(_rows), work / "parcel.geojson", "2026-06-17"

    def basemap(cfg, cache, build, dest):
        dest.write_bytes(b"NEWBASE")

    def run(cmd, quiet=False, timeout=None):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"NEWOVER")

    map_data.v12, map_data.dnr_layers, map_data.basemap, map_data.run = v12, lambda c, k: ("2026-12-01", {}), basemap, run
    map_data.water_index = lambda path, bbox, z=13: None   # the fake basemap isn't a PMTiles file (PL2w)
    map_data.get = lambda u, *a_, **k_: (site[u.replace(map_data.LIVE, "L/")], {})
    sp = tmp / "supp.json"
    if supp is not None:
        sp.write_text(json.dumps(supp))
    argv = sys.argv
    sys.argv = ["map_data.py", "--out", str(tmp / "out"), "--cache", str(tmp / "c"), "--work", str(tmp / "w"),
                "--suppressions", str(sp), "--removals-key", "K1", "--names-live", "true" if live else "false",
                "--protomaps-build", "20261201", "--simulate", simulate, "--names-dry-run", "true" if dry else "false",
                "--counties", "053",   # the one-county build (data/map-counties.json builds 7 since mbC1b-2)
                "--names-api", str(tmp / "napi")]   # as the assemble job: handover() needs a staging folder (NA7bc)
    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            map_data.main()
    finally:
        sys.argv = argv
        for k, v in saved.items():
            setattr(map_data, k, v)
        os.environ.pop("GITHUB_OUTPUT", None)
        os.environ.update(env)
    out = tmp / "out"
    files = sorted(p.name for p in out.iterdir()) if out.exists() else []
    man = json.loads((out / "manifest.json").read_text()) if out.exists() else {}
    check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO", log.getvalue()), "map_data.main: the log must not quote IDs or names")
    return "\n".join(ln for ln in out_status.read_text().strip().splitlines() if not ln.startswith("names_missing=")), \
        files, man, out


_site = _fake_site("K1")
_b = _fake_build(_s([("FAKE01", "JACKSON")]), True, _site)
check(_b[0] == "map_status=ok" and not any(n.startswith("names-") for n in _b[1]) and _b[2]["counties"][0].get("removals") == "K1"
      and _b[2]["counties"][0].get("api") == 1 and _b[2]["counties"][0].get("names") is None
      and _HANDED.get("053") == {"FAKE02": ["BRAVO B"], "FAKE04": ["DELTA D"]},
      "map_data.main: a normal build hands names minus removals to the names API (api: 1, no names file) and records "
      "the removal-list version")
for _supp, _why in ((_s([("FAKE99", "JACKSON")]), "an unmatched removal"), (_s([], ["JACKSON"]), "pending decoys"),
                    (None, "an unreadable removal list")):
    _b = _fake_build(_supp, True, _site)
    check(_b[0] == "map_status=names-withheld" and not any(n.startswith("names-") for n in _b[1])
          and _b[2]["counties"][0]["names"] is None and _b[2]["counties"][0]["ids_kind"] == "all"
          and "api" not in _b[2]["counties"][0] and not _HANDED
          and json.loads((_b[3] / "ids-053.json").read_text()) == ["FAKE01", "FAKE02", "FAKE03", "FAKE04", "FAKE05"]
          and (_b[3] / "overlays-053.pmtiles").read_bytes() == b"NEWOVER",
          f"map_data.main: {_why} while NAMES_LIVE withholds only the names layer (no names file, a fresh all-parcels "
          f"ids file, fresh overlays), never fails the deploy")
_b = _fake_build(_s([]), True, _site, simulate="privacy")
check(_b[0] == "map_status=names-withheld" and not any(n.startswith("names-") for n in _b[1]),
      "map_data.main: the privacy dry run withholds the names layer")
_b = _fake_build(_s([]), False, _fake_site(), v12_fail=True)
check(_b[0] == "map_status=restored" and (_b[3] / "manifest.json").read_bytes() == _fake_site()["L/manifest.json"]
      and (_b[3] / "overlays-053.pmtiles").read_bytes() == b"OVER",
      "map_data.main: a source failure restores the last good map data (same manifest)")
_b = _fake_build(_s([]), False, _fake_site(), simulate="source")
check(_b[0] == "map_status=restored", "map_data.main: the source dry run restores the last good map data")
_b = _fake_build(_s([("FAKE01", "JACKSON")]), True, _fake_site("K0"), v12_fail=True)
check(_b[0] == "map_status=restored-no-names" and not any(n.startswith(("names-", "own-")) for n in _b[1])
      and "api" not in _b[2]["counties"][0],
      "map_data.main: a source failure after the removal list changed restores the map without its names API marker")
_b = _fake_build(_s([]), False, {}, v12_fail=True)
check(_b[0].splitlines() == ["none_why=unread", "map_status=none"] and _b[1] == [],
      "map_data.main: the last good copy can't be read -> no map data (none, none_why=unread), still no failure")

# mb14: verify_names re-checks every names file before it's published (live builds and the names dry run), from the raw
# rows and the removal list. Fake parcels only.
_sv = _s([("FAKE01", "JACKSON")])
_nv = map_data.plan(_rows, "JACKSON", _sv, True)[0]


def _vn(names=None, raw=None, supp=_sv):
    try:
        return map_data.verify_names(raw if raw is not None else map_data.names_bytes(_nv if names is None else names),
                                     _rows, "JACKSON", supp)
    except map_data.Fail as e:
        check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO|OTHER", str(e)), "map_data.verify_names: Fail messages must not quote IDs or names")
        return str(e)


_v = _vn()
check(isinstance(_v, dict) and _v["names"] == 2 and _v["hidden"] == 1 and _v["entries"] == 1 and _v["pending"] == 0
      and _v["dup_ids"] == 2 and _v["dup_hidden"] == 1 and _v["private"] == 3,
      f"map_data.verify_names: a good names file passes with the right counts, got {_v}")
for _bad, _why in (
        (dict(_nv, FAKE01=["ALPHA A"]), "a removed parcel with a name"),
        (dict(_nv, FAKE05=["ECHO E"]), "a duplicate ID whose rows disagree"),
        (dict(_nv, FAKE03=["NOT AVAILABLE"]), "a redaction string"),
        (dict(_nv, FAKE02=["BRAVO  B"]), "a name that doesn't match its rows"),
        (dict(_nv, FAKE02=["BRAVO B", "X", "Y"]), "more than two names"),
        (dict(_nv, FAKE02={"name": "BRAVO B", "addr": "1 MAIN ST"}), "other fields (an address)"),
        (dict(_nv, FAKE99=["ZULU Z"]), "an ID that isn't a parcel"),
        ({k: v for k, v in _nv.items() if k != "FAKE04"}, "a named parcel left out")):
    check(isinstance(_vn(_bad), str), f"map_data.verify_names: must fail on {_why}")
check(isinstance(_vn(raw=json.dumps(_nv, indent=1).encode()), str) and isinstance(_vn(raw=b"[1]"), str)
      and isinstance(_vn(supp=None), str) and isinstance(_vn(supp=_s([("FAKE01", "JACKSON")], ["JACKSON"])), str)
      and isinstance(_vn(supp=_s([("FAKE01", "JACKSON")], ["ADAMS"])), str),
      "map_data.verify_names: must fail on a non-canonical file, a non-object, no removal list, or pending decoys")
check(map_data.verify_names(map_data.names_bytes({"FAKE02": ["BRAVO B"], "FAKE04": ["DELTA D"]}), _rows, "JACKSON",
                            _s([("FAKE01", "JACKSON"), ("ZZZ9", "ADAMS")]))["hidden"] == 1,
      "map_data.verify_names: removal entries for other counties are ignored")


def _dry(supp, read_err=None):
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        res = map_data.names_dry_run(list(_rows), "JACKSON", supp, read_err)
    check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO|OTHER", log.getvalue()), "map_data.names_dry_run: the log must not quote IDs or names")
    return res, log.getvalue()


_d = _dry(_sv)
check(_d[0] == "pass" and "2 parcels would show a name" in _d[1] and "1 hidden in this county" in _d[1]
      and re.search(r"sha256 [0-9a-f]{64}\. Not published", _d[1])
      and f"sha256 {_hl.sha256(map_data.names_bytes(_nv)).hexdigest()}" in _d[1],
      f"map_data.names_dry_run: passes with counts, size and the hash of the exact live bytes: {_d[1][:200]}")
check(_dry(None)[0] == "fail" and _dry(_s([], ["JACKSON"]))[0] == "fail" and _dry(_s([("FAKE99", "JACKSON")]))[0] == "fail"
      and _dry(_sv, "removal list: not valid JSON")[0] == "fail",
      "map_data.names_dry_run: fails closed on no list, pending decoys, an unmatched removal or an unreadable list")
_b = _fake_build(_s([("FAKE01", "JACKSON")]), False, _fake_site(), dry=True)
check(_b[0].splitlines() == ["map_status=ok", "names_dry_run=pass"] and not any(n.startswith("names-") for n in _b[1])
      and _b[2]["counties"][0]["names"] is None and _b[2]["counties"][0]["ids_kind"] == "all"
      and json.loads((_b[3] / "ids-053.json").read_text()) == ["FAKE01", "FAKE02", "FAKE03", "FAKE04", "FAKE05"],
      "map_data.main: the names dry run publishes no names file (manifest names null) and reports pass; with names off "
      "the ids file lists every parcel ID (removals can't be found by comparing it with the tax roll)")
_b = _fake_build(_s([], ["JACKSON"]), False, _fake_site(), dry=True)
check(_b[0].splitlines() == ["map_status=names-withheld", "names_dry_run=fail"] and not any(n.startswith("names-") for n in _b[1]),
      "map_data.main: a names dry run that fails a check reports fail and still deploys the map without names")
_b = _fake_build(_s([]), False, _fake_site(), simulate="source", dry=True)
check(_b[0].splitlines() == ["map_status=restored", "names_dry_run=fail"],
      "map_data.main: a names dry run whose build stops before the names are built reports fail")
_b = _fake_build(_s([("FAKE01", "JACKSON")]), True, _site, dry=True)
check(_b[0].splitlines() == ["map_status=ok", "names_dry_run=pass"] and not any(n.startswith("names-") for n in _b[1])
      and _b[2]["counties"][0].get("api") == 1,
      "map_data.main: a names dry run while names are live checks the same names that go to the names API")

lock = json.loads((ROOT / "app" / "package-lock.json").read_text(encoding="utf-8"))
pkg = json.loads((ROOT / "app" / "package.json").read_text(encoding="utf-8"))
check(lock.get("packages", {}).get("", {}).get("dependencies") == pkg.get("dependencies")
      and all("integrity" in v for k, v in lock["packages"].items() if k),
      "app/package-lock.json is out of date with app/package.json: run npm-lock.yml and commit its lockfile")
# S18: tar < 8.0.2 (via @capacitor/cli) carries the Dependabot alerts; package.json overrides it.
def _tar_ok(v):  # plain x.y.z >= 8.0.2; a prerelease ("8.0.2-rc.1") is below its release, so refuse any
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v or "")
    return bool(m) and tuple(map(int, m.groups())) >= (8, 0, 2)
_tars = [v.get("version", "") for k, v in lock.get("packages", {}).items() if k == "node_modules/tar" or k.endswith("/node_modules/tar")]
check(_tars and all(_tar_ok(t) for t in _tars) and _tar_ok(re.sub(r"^\^", "", pkg.get("overrides", {}).get("tar", ""))),
      "app/package.json must keep overrides tar ^8.0.2+ and every tar in app/package-lock.json must be >= 8.0.2 (S18)")
# tar 8 needs Node >= 22: the workflows that npm ci / lock the app must set it up.
for _wf in ("ios.yml", "widget-preview.yml", "npm-lock.yml"):
    _nv = re.findall(r"node-version:\s*['\"]?(\d+)", (ROOT / ".github" / "workflows" / _wf).read_text(encoding="utf-8"))
    check(_nv and all(int(n) >= 22 for n in _nv), f"{_wf}: node-version must be 22 or newer (tar 8 in app/ needs it)")
for name, y in (("ios.yml", ios_yml), ("widget-preview.yml", preview)):
    check("npm ci --ignore-scripts" in y and "npm install" not in y,
          f"{name}: install with npm ci --ignore-scripts from app/package-lock.json, never npm install")
wsw = (ROOT / "app" / "widget" / "WIHoursWidget.swift").read_text(encoding="utf-8")
check(not re.search(r"^\s*static var ", wsw + views, re.M), "Swift 6 prep: use static let, not static var, in the widget")

# Widgets / banner / island (i2, i3): text scales with Dynamic Type (text styles or scaledFont, never a bare
# .system(size:)), each surface caps it, countdowns speak words, and the Home small widget adapts when iOS drops its
# background (StandBy) or tints it.
check(views.count(".system(size:") == 1 and "func scaledFont(" in views,
      "HuntViews.swift: use text styles or scaledFont(...) instead of .system(size:) so text follows Dynamic Type")
calls = re.findall(r"scaledFont\(\d+, \.\w+, (.*)", views)
check(calls and all(c.startswith("min(dts, TypeCap.") for c in calls),
      "scaledFont calls must pass min(dts, TypeCap.x): a view's own dynamicTypeSize is read before its cap")
for cap in ("TypeCap.banner", "TypeCap.widget", "TypeCap.island", "TypeCap.compact"):
    check(f".dynamicTypeSize(...{cap})" in views, f"HuntViews.swift: apply .dynamicTypeSize(...{cap})")
wv0 = (ROOT / "app" / "widget" / "WIHoursWidget.swift").read_text(encoding="utf-8")
cd = re.search(r"struct Countdown: View \{.*?\n\}\n", views, re.S)
check(bool(cd) and cd.group(0).count(".accessibilityLabel(spokenLeft(") == 1,
      "Countdown gives VoiceOver words (spokenLeft) only in the frozen previews; on the phone the timer reads itself")
# q9: a date-styled Text (style: .relative / .timer / timerInterval) as an accessibility label left every widget
# family on the redacted placeholder in build 281. Widget / Live Activity accessibility labels are plain strings.
labels = re.findall(r"\.accessibilityLabel\((.*?)\)\n", views + wv0, re.S)
check(labels and not any(re.search(r"Text\(|style:|timerInterval", a) for a in labels),
      "widget views: accessibilityLabel takes plain strings only (no Text / date styles; board q9)")
check("style: .relative" not in views and "spokenLeft(range.upperBound, frozen: nil)" not in views,
      "widget views: no Text(date, style: .relative) (it went into accessibility labels; board q9)")
wv = (ROOT / "app" / "widget" / "WIHoursWidget.swift").read_text(encoding="utf-8")
check("showsWidgetContainerBackground" in wv and "widgetRenderingMode" in wv and "look: look" in wv,
      "WIHoursView must pass the widget look (container background shown / rendering mode) to WidgetFaceView")

# iOS 26 app icon (Liquid Glass): ios_patch.py writes dark (transparent) and tinted (grayscale) appearance variants.
patch = (ROOT / "app" / "ios_patch.py").read_text(encoding="utf-8")
check(all(x in patch for x in ('"AppIcon-1024-dark.png", "dark"', '"AppIcon-1024-tinted.png", "tinted"', '"appearance": "luminosity"')),
      "ios_patch.py must add the dark and tinted app icon variants")
sys.path.insert(0, str(ROOT / "tools"))
import make_icons  # noqa: E402
_d, _t = make_icons.png(16, variant="dark"), make_icons.png(16, variant="tinted")
check(_d[25] == 6 and _t[25] == 2 and make_icons.png(16)[25] == 2, "app icon: dark variant RGBA, default and tinted opaque RGB")

# Land map page (Map Step B, card B4): dist/map/index.html from src/map.html. Vendored MapLibre GL JS 5.24.1 (UMD),
# pmtiles 4.5.0 and the Noto Sans glyph ranges, fetched by map-vendor.yml (npm integrity / pinned commit) and pinned here.
# A vendor change = rerun map-vendor.yml, update these hashes and bump CACHE in sw.js.
VENDOR = {
    "LICENSE-maplibre.txt": "ee5fc05a0677eaf69601d2c7db0d9ecd6cc27c3abc1d0733bc9ed34707cf8ef2",
    "LICENSE-pmtiles.txt": "9500fb7d824af20acfb30e32e8350d98ba60525610a91008e91fd83e16da7bb5",
    "glyphs/OFL.txt": "7713cfc8e3c36d5ec4aa3d6cffe7500a1b3310f8a86d914b8ea09c2a9dee7c2d",
    "glyphs/noto-medium/0-255.pbf": "ba2f0118dd024e3041b158e5f9eb49bc0a658019f53f458e9f5c0b8efcd79b91",
    "glyphs/noto-medium/256-511.pbf": "d5e801a1a5b1d409d3298c3a1e1ca76328e2314a751078833a618620e8e66e4d",
    "glyphs/noto-medium/512-767.pbf": "985e56060887a8e774fdf62ec4619f26bd44d264fcb837d315023f87d768f8e2",
    "glyphs/noto-medium/8192-8447.pbf": "cc38e4956207f0edba1aaf749b61e8f6f1678ef1ad443d32ee285b21d0eb67aa",
    "glyphs/noto-regular/0-255.pbf": "62c6d49b15fa836eb6aa45e259c7ca6762f44b011b09e47776efbe4a6db1b397",
    "glyphs/noto-regular/256-511.pbf": "2eca7561f9f566bcacfda5dd04fb5880baec1328ec0f5484678289a13994de8a",
    "glyphs/noto-regular/512-767.pbf": "6abc80badad0e823e228ab739515be257c8b33bc68bb077dd873030e9b2d143a",
    "glyphs/noto-regular/8192-8447.pbf": "8ea977a587352fe31b4159ffdbc9a40be79056f2472017c742ea1e4a931864b9",
    "maplibre-gl.css": "ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732",
    "maplibre-gl.js": "a9c9e2aa36d4d5b63b131f27c1272f1a28883eeecc0eddd1e0dbfae4033bc7c9",
    "pmtiles.js": "caf981bc46f6327ee7e65d5dc964d89d38a69f60edca2bd4c5c890c21b554c6c",
}
import hashlib  # noqa: E402
from urllib.parse import urlparse  # noqa: E402
for where in (ROOT / "src" / "map" / "vendor", ROOT / "dist" / "map" / "vendor"):
    got = {f.relative_to(where).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in where.rglob("*") if f.is_file()} \
        if where.is_dir() else {}
    bad = sorted(k for k in set(got) | set(VENDOR) if got.get(k) != VENDOR.get(k))
    check(not bad, f"{where.relative_to(ROOT).as_posix()}: vendored map files missing, extra or changed: {bad[:5]}")
_ga = (ROOT / ".gitattributes").read_text(encoding="utf-8") if (ROOT / ".gitattributes").exists() else ""
check("src/map/vendor/** -text" in _ga, ".gitattributes must keep src/map/vendor byte-exact (-text), or Windows checkouts change the pinned hashes")
mp_src = (ROOT / "src" / "map.html").read_text(encoding="utf-8")
mp = (ROOT / "dist" / "map" / "index.html").read_text(encoding="utf-8")
check(not re.search(r"__[A-Z_]+__", mp), "dist/map/index.html still has a __PLACEHOLDER__")
for pat in (r"const D=(\{.*?\}),EST=", r"EST=new Set\((\[.*?\])\)", r"const PLACES=(\[.*?\]);", r"const AREALINE=(\[.*?\]);", r"const WIMAP=(\[.*?\]);"):
    a, b = re.search(pat, html), re.search(pat, mp)
    check(bool(a and b) and a.group(1) == b.group(1), f"map page data differs from the home page: {pat[:20]}")
shared = (ROOT / "src" / "shared.js").read_text(encoding="utf-8").rstrip()
check(shared in html and shared in mp and "__SHARED__" in mp_src and "__SHARED__" in (ROOT / "src" / "template.html").read_text(encoding="utf-8"),
      "src/shared.js (inNorth, zoneFor, hoursAt, ...) must be pasted into both the home page and the map page")
# One copy of each shared function: a page that redefines one would be a parse error (duplicate const) or drift.
_shared_names = re.findall(r"^(?:const|let|function)\s+([A-Za-z_$][\w$]*)", shared, re.M)
for _name, _src in (("src/template.html", (ROOT / "src" / "template.html").read_text(encoding="utf-8")), ("src/map.html", mp_src)):
    _dup = [n for n in _shared_names if re.search(rf"(?:\bconst|\blet|\bfunction)\s+{re.escape(n)}\b", _src)]
    check(not _dup, f"{_name} redefines functions that live in src/shared.js: {_dup}")
# App privacy: the same wiApp check as the home page, before any stylesheet or script file; no third-party requests at all
# except GoatCounter inside an if(!wiApp) block; links (<a href>) to other sites are fine (not requests).
_app = html[html.find("var wiApp="):html.find("if(wiApp)document.documentElement.classList.add('inapp');")]
_ma = mp.find("var wiApp=")
check(len(_app) > 200 and _app in mp and 0 <= _ma < min(i for i in (mp.find("<script src="), mp.find('<link rel="stylesheet"'), mp.find("gc.zgo.at")) if i >= 0),
      "map page: the wiApp check must match the home page's and come before any script file, stylesheet or counter")
for m in re.finditer(r"https?://[^\s\"'`<>)]+", mp_src):
    host, before = urlparse(m.group(0)).hostname, mp_src[:m.start()]
    if host == "wishootinghours.com":
        continue
    if host in ("gc.zgo.at", "wishootinghours.goatcounter.com"):
        st = before.rfind("<script>")
        check(st > before.rfind("</script>") and "if(!wiApp){" in before[st:], "map page: GoatCounter only inside an if(!wiApp) script block")
    else:
        check(bool(re.search(r'<a [^>]*href="$', before[-300:])), f"map page: third-party URL that isn't a plain link: {m.group(0)[:60]}")
check(not re.search(r'<(script|link|img|iframe|source)\b[^>]*\b(src|href)="(https?:)?//(?!wishootinghours\.com/)', mp_src)
      and "@import" not in mp_src and "url(http" not in mp_src, "map page: no script/style/image from another site")
check("new pmtiles.PMTiles(DATA+f+'?v='" in mp_src and "new pmtiles.FileSource(new File([" in mp_src and "indexedDB.open('wiMap'" in mp_src
      and "fetch(DATA+name,{cache:'no-store'})" in mp_src and "maplibregl.addProtocol('wi',wiTile)" in mp_src
      and "const pm=PACKS.get(f)||(RANGE?remote(f):null)" in mp_src,
      "map page: tiles from our own county files: saved whole files (IndexedDB, FileSource) first, else range reads (FetchSource) (mbC1)")
check("function countEv(path,title){if(wiApp)return;" in mp and "countEv('map-open'" in mp_src and "countEv('map-layer-'+l.key," in mp_src
      and not re.search(r"countEv\([^)]*(lat|lng|lon|center|pid)", mp_src), "map page: map-open / map-layer-<key> are anonymous, website-only events")
# Attribution always visible: the credits line (design section 6) as plain text over the map; MapLibre's collapsible one is off.
_cr = re.search(r'<p class="credits" id="credits">(.*?)</p>', mp_src)
check(bool(_cr) and re.sub(r"<[^>]+>", "", _cr.group(1)) == "Parcels: Wisconsin Statewide Parcel Map Initiative V12 · Land: Wisconsin DNR, USFS/USGS · Map: Protomaps © OpenStreetMap"
      and "attributionControl:false" in mp_src and not re.search(r"\.credits\{[^}]*display:none", mp_src) and "$('credits')" not in mp_src,
      "map page: the credits line with 'Protomaps © OpenStreetMap' must always be shown")
# Accessibility: labelled map region, aria-live panel, Check a spot (arrows + Enter), 44 px+ toggles and zoom buttons.
check('role="region" aria-label="Land map' in mp_src and 'id="panel" aria-live="polite"' in mp_src and 'id="check" aria-pressed="false"' in mp_src
      and "e.key==='Enter'" in mp_src and "checkCenter()" in mp_src, "map page: labelled region, aria-live panel and keyboard Check a spot")
_lb = re.search(r"\.layers button\{[^}]*min-height:(\d+)px", mp_src)
check(bool(_lb) and int(_lb.group(1)) >= 44 and ".maplibregl-ctrl-group button{width:44px;height:44px}" in mp_src
      and bool(re.search(r"\.btn\{min-height:(4[4-9]|[5-9]\d)px", mp_src)), "map page: layer toggles, buttons and zoom buttons must be 44 px+")
_keys = re.findall(r"\{key:'(\w+)',label:'([^']+)'", mp_src)
check([k for k, _ in _keys] == ["closed", "dnr", "cfl", "fed", "vpa", "mfl", "dmu", "parcel", "cwd"] and "type:'raster'" not in mp_src and "Satellite" in mp_src,
      f"map page: layer toggles DNR land, county forest, federal, VPA/THAP, MFL likely open, DMU, parcels (+ Satellite slot, no imagery yet): {_keys}")
check(not any(re.search(r"\bopen\b", l, re.I) and "likely open" not in l.lower() for _, l in _keys), "map page: MFL is 'likely open', never plain 'Open'")
_sh = re.search(r"function show\(lat,lng,why\)\{.*?\n\}", mp_src, re.S)
check(bool(_sh) and all(x in _sh.group(0) for x in ("inNorth(lat,lon)", "zoneFor(lon)", "hoursFor(", "inState(lat,lng)")) and "hoursAt(iso,rg,zn)" in mp_src,
      "map page: a tap uses the Step A inNorth + zoneFor + hoursAt")
_ids = set(re.findall(r'\bid="([\w-]+)"', mp_src))
_miss = set(re.findall(r"\$\('([\w-]+)'\)", mp_src)) - _ids
check(not _miss, f"map page: $('id') without an element: {sorted(_miss)}")
# Map style contrast (day and night): labels on their halo and on land >= 4.5:1, overlay lines on land >= 3:1;
# night uses the home page's :root.night tokens (dim red on black) and nothing but reds.
_mn = re.search(r":root\.night\{[^}]*\}", mp_src)
check(bool(_mn and nm) and _mn.group(0) == nm.group(0), "map page: :root.night must match the home page's night tokens")
_co = re.search(r"const COLORS=\{\s*day:\{(.*?)\},\s*night:\{(.*?)\}\};", mp_src, re.S)
check(bool(_co), "map page: COLORS (day / night map style) not found")
if _co and nm:
    for mode, body in (("day", _co.group(1)), ("night", _co.group(2))):
        c = dict(re.findall(r"(\w+):'(#[0-9a-f]{6})'", body))
        for k in ("text", "mute"):
            for bg in ("halo", "earth"):
                check(ratio(c[k], c[bg]) >= 4.5, f"map {mode}: {k} on {bg} is {ratio(c[k], c[bg]):.2f}:1, under 4.5")
        for k in ("dnr", "cfl", "fed", "vpa", "mfl", "dmu", "parcel", "cwd"):
            check(ratio(c[k], c["earth"]) >= 3, f"map {mode}: {k} lines on land are {ratio(c[k], c['earth']):.2f}:1, under 3")
        if mode == "night":
            check(c["text"] == tok["ink"] and c["mute"] == tok["mute"] and c["bg"] == "#000000",
                  "map night: labels must use --ink / --mute on black, like :root.night")
            check(all(int(v[1:3], 16) >= max(int(v[3:5], 16), int(v[5:7], 16)) for v in c.values()), "map night: only dim reds (no green/blue)")
check('<a class="webonly maplink" id="maplink" href="map/">Open land map</a>' in html and ".inapp .webonly{display:none}" in html.replace(".apponly,.inapp .webonly", ".inapp .webonly"),
      "home page: the land map link sits under the mini map and is website only (.webonly) until the iOS build ships it")
_sw = (ROOT / "dist" / "sw.js").read_text(encoding="utf-8")
_cv = re.search(r"const CACHE = 'wi-v(\d+)'", _sw)
check("root + 'map/vendor/'" in _sw and "root + 'map/index.html' ? 'map/'" in _sw and "endsWith('/index.html')" not in _sw and bool(_cv) and int(_cv.group(1)) >= 4,
      "sw.js: cache the map page and its vendor files (CACHE bumped to wi-v4+), and only the root index.html is the home page")
_pv = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")
check("The land map" in _pv and "our own domain" in _pv and "opening the land map" in _pv, "privacy.html: the land map loads only from our own domain (and its counts)")

# AN2 (website counts): every countEv path is a fixed name from EV_GAP (shared.js) or one family with its variable part
# from a fixed list, and each is listed in privacy.html's tap list (AN_EVENTS / AN_FAMILIES below are that list: add an
# event here, to EV_GAP and to privacy.html together). Only countEv calls GoatCounter, it returns in the apps (wiApp), and
# no countEv sits in app-only (NATIVE) code. The counter script carries no settings that change what it records.
def check_an2():
    AN_EVENTS = {
        "app-store-click": "tapping the App Store link", "town-search": "searching for a town (not what you typed or which town)",
        "use-location": "tapping “Use my location” (not where you are)", "here-row": "tapping “Here” on the Your spot row (not where you are)",
        "map-link-row": "tapping the land map link on the Your spot row (not where it opens)", "area-pick": "picking an area or a zone", "zone-pick": "picking an area or a zone",
        "mode-bird": "switching between deer and small-game hours and waterfowl and spring-turkey hours",
        "mode-big": "switching between deer and small-game hours and waterfowl and spring-turkey hours",
        "spot-open": "opening the spot panel or the alerts panel", "alerts-open": "opening the spot panel or the alerts panel",
        "notify-on": "turning on alerts", "notify-lead": "setting the early warning", "day-change": "looking at another day",
        "share": "sharing a spot (not which one)", "night-mode": "turning on night mode or keep-screen-on", "screen-on": "turning on night mode or keep-screen-on",
        "install-prompt": "installing the website from our install prompt", "add-home": "tapping the Add to Home Screen button or the install banner’s button",
        "promo-close": "closing the install banner", "map-tap": "tapping, zooming or using a spot on the small map (not where)",
        "map-zoom": "tapping, zooming or using a spot on the small map (not where)", "map-use": "tapping, zooming or using a spot on the small map (not where)",
        "map-open": "opening the land map", "map-locate": "“My location” (not where you are)", "map-crosshair": "tapping “Check a spot,”",
        "map-picker": "the county list", "map-zoomhint": "the zoom hint", "map-night": "turning on night mode; saving a county",
        "map-save": "saving a county or an area’s owner names for offline use", "map-save-area": "saving a county or an area’s owner names for offline use",
        "map-unsave": "removing a saved copy (not which one)", "cwd-card": "opening a CWD station’s card",
        "cwd-show": "showing a station on the map (not which station)", "name-removal-click": "tapping “Request name removal.”"}
    # family prefix -> (the one allowed path expression, its title expression, privacy.html wording)
    AN_FAMILIES = {
        "map-layer-": ("'map-layer-'+l.key", "'Map layer: '+l.label", "switching each of its layers (which layer"),
        "map-check-": ("'map-check-'+LANDK", "'Map spot details: '+LANDK", "the kind of land tapped, never the parcel"),
        "map-county-": ("'map-county-'+c.fips", "'Map county '+c.fips", "which county the land map is showing, as a county total"),
        "help-": ("'help-'+k", "'Help: '+k", "opening a help box (which one)")}
    _tp_src = (ROOT / "src" / "template.html").read_text(encoding="utf-8")
    _eg = re.search(r"const EV_GAP=\{(.*?)\};", shared, re.S)
    _ef = re.search(r"const EV_FAM=\[(.*?)\];\n", shared, re.S)
    check(bool(_eg) and set(re.findall(r"'([a-z-]+)':", _eg.group(1))) == set(AN_EVENTS),
          "AN2: EV_GAP in shared.js must hold exactly the allowlisted events (AN_EVENTS)")
    check(bool(_ef) and re.findall(r"\[/\^([a-z-]+)", _ef.group(1)) == list(AN_FAMILIES),
          "AN2: EV_FAM in shared.js must be exactly the allowlisted path families, in order")
    check(shared.count("function countEv(path,title){if(wiApp)return;") == 1 and "if(g===undefined)return;" in shared
          and shared.count("goatcounter.count(") == 1 and shared.count("countEv(") == 1 and "goatcounter.count(" not in _tp_src and "goatcounter.count(" not in mp_src
          and "function countEv(" not in _tp_src + mp_src,
          "AN2: countEv (shared.js) is the only GoatCounter event call; it returns in the apps (wiApp) and on unknown paths")
    _used, _calls = set(), []
    for _nm, _s in (("src/template.html", _tp_src), ("src/map.html", mp_src)):
        for m in re.finditer(r"countEv\(([^,()]*(?:\([^()]*\))?[^,()]*),([^()]*?)\)", _s):
            _calls.append((_nm, m.group(1), m.group(2)))
        check(len(re.findall(r"countEv\(", _s)) == sum(1 for c in _calls if c[0] == _nm),
              f"AN2: {_nm}: every countEv call must be countEv(<path>,<title>) with a plain path")
    for _nm, a, t in _calls:
        lit = re.fullmatch(r"'([a-z-]+)'", a)
        if lit:
            _used.add(lit.group(1))
            check(lit.group(1) in AN_EVENTS and re.fullmatch(r"'[A-Za-z ,:]+'", t) is not None,
                  f"AN2: {_nm}: countEv path {a} is not allowlisted, or its title isn't a fixed string")
        else:
            fam = [k for k, v in AN_FAMILIES.items() if v[0] == a]
            check(bool(fam) and AN_FAMILIES[fam[0]][1] == t, f"AN2: {_nm}: countEv path {a} is built from something other than a fixed list")
            _used.update(fam)
    check(_used == set(AN_EVENTS) | set(AN_FAMILIES), f"AN2: allowlisted events never counted: {sorted(set(AN_EVENTS) | set(AN_FAMILIES) - _used)}")
    # The variable parts come from fixed lists only.
    check("const k=b.dataset.k,l=LAYERS.find(x=>x.key===k);if(!l)return;" in mp_src
          and "const LAND_KINDS=['public-dnr','county-forest','federal','tribal','private','mfl-open','vpa','unknown'];" in mp_src
          and "if(!mine&&LAND_KINDS.includes(LANDK))countEv('map-check-'+LANDK," in mp_src
          and "c=n&&MAN.counties.find(x=>x.name===n&&hasData(x));if(!c||!/^\\d{3}$/.test(c.fips)||CSEEN.has(c.fips))return;" in mp_src
          and "{const n=countyAt(lat,lng),c=n&&MAN&&MAN.counties.find(x=>x.name===n);if(c)CSEEN.add(c.fips)}" in mp_src
          and "else{const b=have[0].bbox,n=b&&countyAt((b[1]+b[3])/2,(b[0]+b[2])/2),c=n&&MAN.counties.find(x=>x.name===n);CSEEN.add(have[0].fips);if(c)CSEEN.add(c.fips)}" in mp_src
          and "function help(k){const [title,steps,nt]=HELP[k],d=$('help');countEv('help-'+k," in _tp_src,
          "AN2: layer keys from LAYERS, land kinds from LAND_KINDS (not for My location), county FIPS from the manifest once per "
          "load (never My location's county, never the county the map opens on, saved view or first visit; QA AN2), help keys from HELP")
    for _p, _w in list(AN_EVENTS.items()) + [(k, v[2]) for k, v in AN_FAMILIES.items()]:
        check(_w in _pv, f"AN2: privacy.html must list the {_p} count ({_w!r})")
    check("never the parcel" in _pv and "We never send a parcel or its owner, an exact spot on a map, your location, a town you searched for, or anything you typed." in _pv,
          "AN2: privacy.html says what the counts never carry")
    check("browser, operating system and screen size, the hour, and an approximate location" in _pv
          and "it keeps a scrambled code made from your connection and browser in its memory for up to 8 hours; this is never saved, and we never see it." in _pv
          and "(no cookies; location only to country and US state; never the parcel, your location or where you tapped)" in mp_src,
          "AN2: privacy.html names what GoatCounter records (OS, hour, the 8-hour visit code); the map footer says location only to country and US state")
    # No-build usage route (owner, Dec 5): county use comes only from map-county-<fips>; CloudFront reports are not read.
    check("we don’t copy or use Amazon’s built-in traffic reports" in _pv and "We don’t keep or read those requests." in _pv
          and not re.search(r"private summary|Popular objects|daily totals of how many times", _pv),
          "AN2: privacy.html says Amazon's traffic reports are not copied or used (county use only from the GoatCounter count)")
    # No countEv in app-only code: functions that start with if(!NATIVE)return, and if(NATIVE) lines.
    for m in re.finditer(r"function \w+\([^)]*\)\{\s*if\(!NATIVE\)return;", _tp_src):
        _end = _tp_src.find("\n}", m.end())
        check("countEv(" not in _tp_src[m.end():_end], f"AN2: countEv inside app-only code ({m.group(0)[:40]})")
    check(not any("countEv(" in l and re.search(r"if\(NATIVE\)", l) for l in _tp_src.splitlines()), "AN2: countEv on an if(NATIVE) line")
    for m in re.finditer(r"if\(NATIVE\)\{", _tp_src):  # and none inside an if(NATIVE){...} block (to its matching brace)
        d, j = 1, m.end()
        while d and j < len(_tp_src):
            d += {"{": 1, "}": -1}.get(_tp_src[j], 0)
            j += 1
        check("countEv(" not in _tp_src[m.end():j], f"AN2: countEv inside an if(NATIVE){{...}} block at {_tp_src[:m.start()].count(chr(10)) + 1}")
    _appsrc = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "app").rglob("*") if p.is_file() and p.suffix in (".swift", ".js", ".ts", ".json"))
    check("countEv" not in _appsrc and "goatcounter" not in _appsrc.lower(), "AN2: no counts in the app/ sources")
    # (d) GoatCounter keeps its defaults (time and device are recorded by GoatCounter itself): no settings attribute or option.
    check(not re.search(r"goatcounter-settings|goatcounter_settings|no_onload|no_events|allow_local", _tp_src + mp_src, re.I)
          and _tp_src.count("gc.dataset.goatcounter='https://wishootinghours.goatcounter.com/count'") == 1
          and mp_src.count("gc.dataset.goatcounter='https://wishootinghours.goatcounter.com/count'") == 1
          and "gc.onload=function(){var q=window.wiGcQ||[];window.wiGcQ=null;q.forEach(function(f){f()})}" in _tp_src,
          "AN2: the counter script keeps GoatCounter's defaults and both pages send queued events once it loads")


check_an2()

# JavaScript must at least parse (needs Node; GitHub runners have it).
node = shutil.which("node")
if node:
    scripts = [b for a, b in re.findall(r"<script( [^>]*)?>(.*?)</script>", html + mp, re.S) if "ld+json" not in a]
    with tempfile.TemporaryDirectory() as tmp:
        for i, s in enumerate([s for s in scripts if s.strip()] + [(ROOT / "dist" / "sw.js").read_text(encoding="utf-8")]):
            f = Path(tmp) / f"s{i}.js"
            f.write_text(s, encoding="utf-8")
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            check(r.returncode == 0, f"script {i} doesn't parse: {r.stderr.strip()[:300]}")
else:
    print("note: node not found, skipped the JavaScript syntax check")

for s in build.STATIC:
    check((ROOT / "dist" / s).exists(), f"dist/{s} missing")

# Map B5: tap panel + name removal (design sections 1, 4-6). Owner names come only from the names file, one parcel at a
# time; the removal mailto carries only the parcel ID and county; one address; MFL never plain "Open".
_rm_addr = "removals@wishootinghours.com"
check(mp_src.count("const REMOVAL_EMAIL='removals@wishootinghours.com';") == 1 and mp_src.count(_rm_addr) == 1
      and set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", mp_src)) == {_rm_addr},
      "map page: REMOVAL_EMAIL is the one constant and the only email address on the page")
_rh = re.search(r"function removalHref\(pid,county\)\{(.*?)\}\n", mp_src, re.S)
check(bool(_rh) and "`Name removal request: parcel ${pid}`" in _rh.group(1)
      and "`Please remove the owner name shown for parcel ${pid} in ${county} County on wishootinghours.com.`" in _rh.group(1)
      and set(re.findall(r"\$\{([^}]*)\}", _rh.group(1))) == {"pid", "county"}
      and not re.search(r"lat|lng|lon|navigator|NAMES|ownerOf|userAgent|location", _rh.group(1)),
      "map page: the removal mailto (subject + body) holds only the parcel ID and county: no name, coordinates or device info")
check(mp_src.count("removalHref(") == 2 and "removalHref(pid,COUNTY)" in mp_src
      and "Or email ${esc(REMOVAL_EMAIL)} with the parcel number ${esc(pid)}." in mp_src,
      "map page: every parcel result gets the removal link and the plain-text fallback")
check("countEv('name-removal-click','Name removal link')" in mp_src and not re.search(r"countEv\('name-removal-click'[^)]*pid", mp_src),
      "map page: name-removal-click is an anonymous, web-only event (no parcel ID)")
check(not re.search(r"<input|<datalist|type=\"search\"|contenteditable", mp_src, re.I)
      and re.findall(r"<select\b[^>]*>", mp_src, re.I) == ['<select id="county">']
      and "o=(n,d)=>`<option value=\"${esc(n)}\"" in mp_src and "all=COUNTIES.c.map(c=>c[0]).sort()" in mp_src
      and not re.search(r"(Object\.(keys|values|entries)\((NAMES|N)\b|\b(in|of)\s+(NAMES|N)\b|NAMES\.(filter|find|some|forEach|map|keys|values|entries))", mp_src)
      and mp_src.count("N[pid]") == 1 and mp_src.count("NAMES.get(") == 1,
      "map page: no owner-name search: no text inputs (the one select lists county names only), and names are only read one parcel at a time")
_ow = re.search(r"function ownerOf\(pid\)\{(.*?)\}\n", mp_src, re.S)
check(bool(_ow) and "nameOf(pid)" in _ow.group(1) and "'Private'" in _ow.group(1) and mp_src.count("ownerOf(") == 2
      and mp_src.count("function ownerOf(") == 1,
      "map page: blank, redacted, removed and decoy parcels share one path (ownerOf: absent from the names file = 'Private')")
_fakes = [("BLANK1", map_data.owner("", "")), ("REDACT1", map_data.owner("NOT AVAILABLE", "")), ("SUPP1", ["ALPHA OWNER"]),
          ("DECOY1", ["BRAVO OWNER"]), ("SHOWN1", ["DELTA OWNER"])]
_nm, _ = map_data.plan(_fakes, "JACKSON", {"version": 1, "parcels": [{"id": "SUPP1", "county": "JACKSON"}, {"id": "DECOY1", "county": "JACKSON"}]}, True)
check(set(_nm) == {"SHOWN1"}, "map_data.plan: blank, redacted, removed and decoy parcels are all simply absent from the names file")
check("card(`Likely open MFL land (DNR ${esc(yr)} list)`,[`On foot only: ${MFL_RULES}.`," in mp_src
      and "const MFL_RULES='hunting, fishing, hiking, sight-seeing, cross-country skiing';" in mp_src
      and not re.search(r"MFL[^<`'\n]{0,25}\bOpen\b|\bOpen\b[^<`'\n]{0,25}MFL|['\">`]Open['\"<`]", mp_src),
      "map page: MFL is labelled 'Likely open MFL land (DNR <year> list)' + 'On foot only: ...', never plain 'Open'")
check("THAP: turkey only" in mp_src and "VPA (rules per property)" in mp_src and "don't contact the landowner" in mp_src
      and "Not a survey" in mp_src and "<summary>" in mp_src and "Signs and postings on the ground override this map" in mp_src
      and "<details><summary>Not a survey; signs on the ground override this map.<span>More</span></summary>" in mp_src,
      "map page: THAP / VPA labels and the disclaimer short form + More (design section 6)")
check("names-" not in mp_src.replace("/^names-/.test(k)", "").replace("'names-file-delete'", "") and "if(!c.names||!m.files[c.names]){if(db)" in mp_src
      and "NAME_DAYS=30" in mp_src and "if(!NAMES_FILES||!(window.crypto&&crypto.subtle))return;" in mp_src,
      "map page: the names file is loaded only when the manifest lists one (else any saved copy is deleted), only with a "
      "sha256 check, and names older than 30 days aren't shown")
# NA7bc: owner names come only from the names API. The names-file path is switched off by one constant, checked at every
# entry (load, ensure, in-view, the read), and start() deletes every saved names file.
check(mp_src.count("const NAMES_FILES=false;") == 1
      and "function ensureNames(fips){if(NAPI.on||!NAMES_FILES)return Promise.resolve();" in mp_src
      and "function nameOf(pid){if(NAPI.on)return napiName(pid);if(!NAMES_FILES)return null;" in mp_src
      and "if(NAPI.on){napiAge();napiLabels();return}if(!NAMES_FILES||" in mp_src
      and "const namesOf=c=>'';" in mp_src
      and "async function namesFilesDrop(){if(DB)try{for(const k of await tx(DB,'readonly',s=>s.getAllKeys()))if(/^names-/.test(k))" in mp_src,
      "map page (NA7bc): the names-file path is off (NAMES_FILES false at every entry), no names file is saved, and "
      "every saved names file is deleted")
# mb14 go-live preflight: the names path end to end in Node with a fake names file, a fake fetch and a fake IndexedDB
# (real getFile / loadNames / ownerHtml): network-first, sha256 checked, 30-day expiry, names off (manifest names null)
# clears the saved copy, a removed parcel and an expired file read "Private", and names are escaped text.
if node:
    _a = mp_src.index("const REMOVAL_EMAIL=")
    _b = mp_src.index("function dnrCard(")
    _gf = re.search(r"async function getFile\(.*?\n\}\n", mp_src, re.S).group(0)
    _js = ("globalThis.window=globalThis;\nlet map=null,OWN='',OWNF=new Set(),MAN=null;\n" + "\n".join(re.search(p, mp_src).group(0) for p in
           (r"const esc=[^\n]*", r"const val=[^\n]*", r"const hex=[^\n]*", r"const apiOn=[^\n]*")) + "\nconst DATA='https://x.test/map/data/';\n" + _gf + "\n"
           + mp_src[_a:mp_src.index("\n", _b)].replace("const NAMES_FILES=false;", "let NAMES_FILES=false;") + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
let KEEP=true;const keepNames=c=>KEEP;
const STORE=new Map();let FETCHES=[];const SITE={};
const tx=(db,mode,fn)=>{const s={get:k=>({result:STORE.get(k)}),put:v=>{STORE.set(v.file,v);return {}},delete:k=>{STORE.delete(k);return {}},
  getAllKeys:()=>({result:[...STORE.keys()]})};const q=fn(s);return Promise.resolve(q?q.result:undefined)};
globalThis.fetch=async u=>{FETCHES.push(u);const k=u.split('/').pop();if(!(k in SITE))return {ok:false,status:404};
  const b=new TextEncoder().encode(SITE[k]);return {ok:true,status:200,body:null,arrayBuffer:async()=>b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength)}};
const sha=async s=>hex(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s)));
const NF='names-053-0123456789ab.json',PID='053010203040',XSS='053000000001',IMG='053000000002',GONE='053000000003';
const FILE=JSON.stringify({[PID]:['SMITH JOHN','SMITH JANE'],[XSS]:['<script>alert(1)</script>'],[IMG]:['<img src=x onerror=alert(1)> & "Q"']});
const man=async(fresh,names=NF)=>({fresh,counties:[{fips:'053',base:'b.pmtiles',overlays:'o.pmtiles',names}],
  files:Object.assign({'b.pmtiles':{},'o.pmtiles':{}},names?{[names]:{bytes:new TextEncoder().encode(SITE[names]||FILE).length,sha256:await sha(SITE[names]||FILE)}}:{})});
const load=async m=>{await loadNames('db',m,m.counties[0]);return NAMES};
(async()=>{COUNTY='Jackson';
  // NA7bc: with the real switch (NAMES_FILES false) a manifest listing a names file loads nothing and shows no name.
  SITE[NF]=FILE;FETCHES=[];await load(await man(true));
  t('NA7bc no names file',FETCHES.length===0&&!STORE.has(NF)&&!NAMES.size&&ownerOf(PID)==='Private'&&nameOf(PID)===null);
  // The rest tests the dead names-file code (NA7d deletes it) with the switch on.
  NAMES_FILES=true;
  // Fresh manifest lists the names file: fetched (network-first), sha256 checked, saved with today's time.
  SITE[NF]=FILE;FETCHES=[];await load(await man(true));
  t('fetched',FETCHES.length===1&&STORE.has(NF)&&Date.now()-STORE.get(NF).fetched<5e3);
  t('named',ownerOf(PID)==='SMITH JOHN & SMITH JANE'&&ownerHtml(PID,'').includes('<p>SMITH JOHN &amp; SMITH JANE</p>'));
  // Names are text: escaped before they reach the panel's HTML, never markup.
  const x=ownerHtml(XSS,''),y=ownerHtml(IMG,'');
  t('xss script',x.includes('<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>')&&!/<script/i.test(x));
  t('xss img',y.includes('&lt;img src=x onerror=alert(1)&gt; &amp; &quot;Q&quot;')&&!/<img/i.test(y));
  // A removed (or decoy) parcel is simply absent: "Private", with the same removal link as everyone.
  const g=ownerHtml(GONE,'');t('removed private',g.includes('<p>Private</p>')&&g.includes('Request name removal')&&g.includes('parcel%20'+GONE));
  t('same shape',g.split(GONE).join(PID)===ownerHtml(PID,'').replace('SMITH JOHN &amp; SMITH JANE','Private'));
  // Next open with the same file: no download, the saved copy is confirmed (fetched refreshed).
  STORE.get(NF).fetched=Date.now()-40*864e5;FETCHES=[];await load(await man(true));
  t('no refetch',FETCHES.length===0&&ownerOf(PID)!=='Private'&&Date.now()-STORE.get(NF).fetched<5e3);
  // Offline (stored manifest): shown up to 30 days after the last fresh confirmation, "Private" after that.
  const stale=await man(false);
  STORE.get(NF).fetched=Date.now()-29*864e5;await load(stale);t('29 days shown',ownerOf(PID)!=='Private');
  STORE.get(NF).fetched=Date.now()-31*864e5;await load(stale);t('31 days private',ownerOf(PID)==='Private'&&ownerHtml(XSS,'').includes('<p>Private</p>'));
  // A file that doesn't match the manifest's sha256 is never shown.
  STORE.clear();const m2=await man(true);SITE[NF]=FILE.replace('SMITH JOHN','SMITH JOHX');FETCHES=[];await load(m2);
  t('checksum',FETCHES.length===1&&ownerOf(PID)==='Private'&&!STORE.has(NF));SITE[NF]=FILE;
  // No WebCrypto: no names (the hash can't be checked).
  STORE.clear();const m3=await man(true);globalThis.window={};await load(m3);t('no subtle',ownerOf(PID)==='Private'&&!STORE.has(NF));globalThis.window=globalThis;
  // Kill switch: the manifest's names is null -> no names, and the saved names file is deleted from IndexedDB.
  await load(await man(true));t('back on',ownerOf(PID)!=='Private'&&STORE.has(NF));
  STORE.set('manifest.json',{file:'manifest.json'});STORE.set('b.pmtiles',{file:'b.pmtiles'});STORE.set('o.pmtiles',{file:'o.pmtiles'});
  FETCHES=[];await load(await man(true,null));
  t('names off',ownerOf(PID)==='Private'&&!STORE.has(NF)&&STORE.has('manifest.json')&&STORE.has('b.pmtiles')&&STORE.has('o.pmtiles')&&FETCHES.length===0);
  // QC2: a county that isn't saved keeps its names in memory only (never written to IndexedDB), and offline shows none.
  KEEP=false;STORE.clear();FETCHES=[];await load(await man(true));
  t('unsaved not stored',FETCHES.length===1&&ownerOf(PID)!=='Private'&&!STORE.has(NF));
  await load(await man(false));t('unsaved offline private',ownerOf(PID)==='Private');KEEP=true;
  console.log(JSON.stringify(r));
})().catch(e=>console.log(JSON.stringify(['threw '+e])));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mb14.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: mb14 names-path tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")
# QC1 / QC2 (QA q13): an open from saved counties without range streaming says so in #mstat (never stuck on "Opening");
# a county's names file is kept in IndexedDB only while the county is saved (deleted on Remove and by start()'s cleanup),
# is downloaded with Save, and is counted in the size shown.
check("else say(savedMsg(have.filter(c=>PACKS.has(c.base)).map(c=>c.name),MAN.fresh));" in mp_src
      and "for(const f of [c.base,c.overlays,c.own,c.names].filter(Boolean)){PACKS.delete(f);" in mp_src
      and "flatMap(c=>[c.base,c.overlays,c.own,c.names])" in mp_src and r"(/\.pmtiles$/.test(k)||nm.has(k))&&!keep.has(k)" in mp_src
      and "const kdb=db&&keepNames(c)?db:null;" in mp_src and "+(namesOf(c)?MAN.files[c.names].bytes:0)" in mp_src
      and "if(nf&&DB)try{await getFile(DB,nf,MAN.files[nf]" in mp_src,
      "map page: offline status from saved counties (QC1); names file saved with its county, removed with it, counted in its size (QC2)")
if node:
    _js = re.search(r"const savedMsg=.*?\n.*?\n", mp_src).group(0) + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
t('one offline',savedMsg(['Jackson'],false)==='Offline: showing your saved Jackson County map.');
t('one online',savedMsg(['Jackson'],true)==='Showing your saved Jackson County map.');
t('two',savedMsg(['Jackson','Monroe'],false)==='Offline: showing your saved Jackson and Monroe County maps.');
t('many',savedMsg(['A','B','C'],false)==='Offline: showing your 3 saved county maps.');
console.log(JSON.stringify(r));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "qc1.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: QC1 savedMsg tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")
# mb14 names dry run: pages.yml input names_dry_run -> map-data.yml -> map_data.py --names-dry-run; a names-dry-run job
# turns the run red on a failure without holding back the deploy; nothing named names-* may ship while names are off.
check("names_dry_run:" in pages_yml and "names_dry_run: ${{ inputs.names_dry_run == true }}" in pages_yml
      and "names-dry-run" in pj and "needs: map" in pj["names-dry-run"] and "permissions: {}" in pj["names-dry-run"]
      and "needs: [map, names-dry-run]" not in pages_yml
      and '--names-dry-run "${NAMES_DRY_RUN:-false}"' in map_yml and "names_dry_run: ${{ steps.map.outputs.names_dry_run }}" in map_yml
      and "find \"$d\" -name 'names-*'" in mj["assemble"] and 'd="$RUNNER_TEMP/mapdata"' in mj["assemble"]
      and '[ -e "$RUNNER_TEMP/frag/names.json" ]' in mj["county"],
      "names dry run: pages.yml input -> map-data.yml -> map_data.py; its own job reports it; "
      "no names-* file ships while names are off")
# Tiles: parcels carry the public STATEID (pid) so every parcel can get a removal link; descriptive layer fields never
# include owner or address fields; parcels are tiled in their own run (no per-feature minzoom key, QA M2).
check(all(not re.search(r"OWNER|ADRESS|ADDRESS|ADDR", f) for L in map_data.LAYERS for f in L[3].values()),
      "map_data.py: descriptive DNR fields never include owner or address fields")
_mdsrc = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
check('props = {"pid": sid} if sid else {}' in _mdsrc and '"tippecanoe": {"minzoom"' not in _mdsrc.replace("'", '"').split("def feature")[1]
      and "tile-join" in _mdsrc and map_data.LAND_ZOOMS[0] <= 8 and map_data.PARCEL_PROBE[3] >= 100,
      "map_data.py: parcels keep pid (STATEID), are tiled without a per-feature minzoom, land layers from z8, parcel count checked")
_pz = re.search(r"const PZ=(\d+)[,;]", mp_src)
check(bool(_pz) and int(_pz.group(1)) == map_data.PARCEL_ZOOMS[0] and "minZoom:7.5" in mp_src and "'area-line'" in mp_src
      and ".night .maplibregl-ctrl-group{" in mp_src and "if(map&&map.isStyleLoaded())" not in mp_src,
      "map page: parcel lines from the tiles' parcel min zoom, minZoom 7.5, area line drawn, night zoom control, toggles without isStyleLoaded (QA M1-M5, M7)")
check("For landowners" in _pv and "10 business days" in _pv and "90 days" in _pv and _rm_addr in _pv and "proof" in _pv,
      "privacy.html: For landowners (where names come from, removal, 10 business days, email kept 90 days, no proof)")
# mb19 disclosure (owner, Dec 2 2026): the same plain words on the map's removal fallback and in privacy.html.
_disc = ("Removing your name from our map doesn’t remove it from county records. "
         "Someone comparing the two could notice the difference.")
_wk = "Removals take effect in our weekly map update, within 10 business days."
check(_disc in _pv and _wk in _pv and mp_src.count("const REMOVAL_NOTE='" + _wk + " " + _disc + "';") == 1
      and "${esc(pid)}. ${REMOVAL_NOTE}</p>" in mp_src,
      "map page + privacy.html: removal fallback says weekly update within 10 business days and that county records keep the name (mb19)")

# m43 mini-map fixes. Q2: no USPS short names as town names (they're folded into the full name's row as search
# aliases, PLACES[i][5]), no town twice in a county, and town search reads the aliases.
_short = sorted(p[0] for p in PLACES if set(p[0].split()) & set(build.USPS_WORDS))
check(not _short, f"town names still in USPS short form (QA Q2): {_short[:10]}")
_pk = [(p[0], p[1]) for p in PLACES]
check(len(_pk) == len(set(_pk)), "a town is listed twice in the same county (QA Q2)")
check(all(len(p) == 5 or (len(p) == 6 and isinstance(p[5], str) and p[5]) for p in PLACES), "PLACES rows are [name, county, lat, lon, tier, aliases?]")
for _full, _ab in (("Wisconsin Dells", "Wisc Dells"), ("Wisconsin Rapids", "Wisc Rapids"), ("Little Suamico", "Ltl Suamico"),
                   ("Lake Nebagamon", "Lk Nebagamon"), ("Richland Center", "Richland Ctr"), ("Mount Pleasant", "Mt Pleasant")):
    check(any(p[0] == _full and _ab in p[5:6][0].split("|") for p in PLACES if len(p) > 5), f"{_full} should carry the alias {_ab} (QA Q2)")
check('const NP=PLACES.map(p=>[p[0],...(p[5]||"").split("|").filter(Boolean)].map(norm));' in html and "n.some(x=>x.startsWith(q))" in html,
      "town search must match the USPS short spellings too (QA Q2)")
# Q1/Q1b: a forced town label goes right/left/above/below, pushed clear of the cross-hair and spot marks (lblSpots);
# the placement math itself is tested with Node at the end (dots 0-14 px from the cross-hair).
check("at=sp.find(r=>!hit([r[0],r[1],w,16]))||sp.find(inb)||sp[0]" in html and "const sp=lblSpots(X,Y,w,marks)" in html,
      "forced map labels must use lblSpots so they never cover the cross-hair (QA Q1b)")
# Q3: no county note right on the area line. Q4: #maptxt rewritten only when the meaning changes, not the decimals.
check("cw=cy&&akm>=0.3&&NORTH.has(cy)" in html, "map county note skipped under 0.3 km from the area line (QA Q3)")
check("if(mapResult.p!==probe||mapResult.r!==rest)" in html and html.count("put('maptxt',") == 3,
      "#maptxt must change only when the tap answer's meaning changes (QA Q4)")

# DNR land access (R&D dnr-land-codes.md, ~7% of DNR parcels are closed to hunting): the tap panel's hunting line comes from
# EASE_USE_CODE (3rd digit = hunting) and an unknown code never reads as open. Table test against the DNR's code list.
_ez = re.search(r"const EASE=\{(.*?)\};", mp_src, re.S)
_ease = dict((k, (v, t)) for k, v, t in re.findall(r"'(\d{4})':\['(open|no|unk)','([^']*)'\]", _ez.group(1))) if _ez else {}
_want = {"1111": "open", "1112": "open", "1211": "open", "2111": "open", "2112": "open", "2211": "open", "2212": "open",
         "1121": "no", "1122": "no", "1222": "no", "2122": "no"}
check({k: v for k, (v, _) in _ease.items()} == _want, f"map page: EASE table must be exactly the DNR codes: {sorted(_ease)}")
check(all(t.startswith("No hunting here.") == (v == "no") for v, t in _ease.values())
      and all(k[2] == ("1" if v == "open" else "2") for k, (v, _) in _ease.items())
      and _ease.get("1111", ("", ""))[1] == "DNR lists this parcel open to hunting, fishing, trapping and hiking."
      and _ease.get("2111", ("", ""))[1].startswith("Easement open only for hunting, fishing and trapping")
      and _ease.get("2112", ("", ""))[1].startswith("Easement open only for hunting and fishing")
      and _ease.get("2212", ("", ""))[1].startswith("Easement open for hunting only"),
      "map page: EASE lines: 'No hunting here.' exactly for 3rd digit 2, open only for 3rd digit 1, wording per the R&D note")
check("const EASE_UNK='Hunting rules unknown: check with the DNR" in mp_src
      and "return /^[12]{2}2[12]$/.test(k)?['no','No hunting here." in mp_src and ":['unk',EASE_UNK]}" in mp_src
      and "k==='open'?esc(t):warnTxt(esc(t))" in mp_src and ".panel .no{" in mp_src,
      "map page: easeLine: unlisted 3rd-digit-2 codes = no hunting, anything else unknown (never open); not-open lines styled as a warning")
check("DNR_FN" not in mp_src and "FUNCTION_MGT" not in mp_src and "DNR property code" not in mp_src and "Rules differ by property" not in mp_src
      and "NF:'DNR Northern Forest'" in mp_src and "SF:'DNR Southern Forests'" in mp_src and "WR:'DNR Rivers and Resource Area'" in mp_src
      and "DNR_ADM[adm]||'Wisconsin DNR'" in mp_src and "'2':'DNR easement on private land: stay on the easement.'" in mp_src,
      "map page: no FUNCTION_MGT 'type' line or property-code line; ADMIN_CODE labels incl. NF/SF/WR, others 'Wisconsin DNR'; easement line")
_dl = {L[0]: L for L in map_data.LAYERS}
check("closed" in _dl and _dl["dnr"][3].get("tt") == "TRANS_TYPE_CODE" and "FUNCTION_MGT_CODE" not in _dl["dnr"][3].values()
      and _dl["closed"][1].endswith("WM_CLOSED_RESTRICTED_AREAS_WTM_Ext/MapServer/0") and map_data.DNR_CACHE_VERSION >= 3,
      "map_data.py: dnr layer requests TRANS_TYPE_CODE (not FUNCTION_MGT_CODE), closed/restricted areas layer, DNR cache version bumped")
check("for(const q of by('closed'))" in mp_src and mp_src.index("for(const q of by('closed'))") < mp_src.index("for(const q of by('dnr'))")
      and "'Restrictions: '+esc(q.rest)" in mp_src and "'Closed: '+esc(q.closed)" in mp_src and "esc(val(q.name)?q.name:'DNR closed area')" in mp_src
      and "const LINK_HOSTS=['dnr.wisconsin.gov','dnr.wi.gov','widnr.widen.net','docs.legis.wisconsin.gov'];" in mp_src
      and "const u=dnrHref(q.url)||dnrHref(q.auth)" in mp_src and "N:'No public entry.'" in mp_src and "L:'Limited entry." in mp_src
      and "Y:'Restricted area:" in mp_src,
      "map page: closed-area card above the DNR card, DNR text escaped, links only to DNR / statute hosts, N/L/Y labels")
check("No land data at this spot" not in mp_src and "if(!L.length)L.push(card('No public land here'" in mp_src,
      "map page: a spot with no public layer and no parcel reads 'No public land here', never as public")
# No grid (owner, Dec 2): no line layer on an overlay polygon source-layer except parcel lines, DMU lines (off by default) and
# the tapped-feature highlight; every overlay fill has no outline (fill-antialias off); county lines from wi-counties.json.
_st = mp_src[mp_src.index("function style(){"):mp_src.index("// The tapped (or cross-hair) spot")]
_ovl = re.findall(r"\{id:([^,]+),type:'line',source:'ov'", _st)
check(sorted(_ovl) == ["'dmu-line'", "'hl-'+k", "'parcel-line'", "'parcel-tax-line'"], f"map page: line layers on overlay tiles only parcels, DMU and highlight: {_ovl}")
_ovf = [m.group(0) for m in re.finditer(r"\{id:([^,]+),type:'fill',source:'ov'[^\n]*", _st)]
check(all("...noEdge" in f or "'hit-'" in f for f in _ovf) and "noEdge={'fill-antialias':false" in _st and len(_ovf) >= 4,
      "map page: every land fill (DNR, BCPL, county forest, federal, VPA, MFL, closed) has no outline (noEdge)")
check("{id:'county-line',type:'line',source:'lines'" in _st and "const COUNTIES=__COUNTIES__;" in mp_src and "\"__COUNTIES__\"" in (ROOT / "build.py").read_text(encoding="utf-8")
      and "let off=new Set(['dmu']);" in mp_src and "'fill-pattern':'hatch-'" in _st and "styleimagemissing" in mp_src,
      "map page: county lines drawn, DMU off by default, closed areas hatched")
if _co:
    for mode, body in (("day", _co.group(1)), ("night", _co.group(2))):
        c = dict(re.findall(r"(\w+):'(#[0-9a-f]{6})'", body))
        for k in ("closed", "county"):
            check(k in c and ratio(c[k], c["earth"]) >= 3, f"map {mode}: {k} must be >= 3:1 on land")
if node:
    _a, _b = mp_src.index("const EASE={"), mp_src.index("function dnrCard(")
    _js = (re.search(r"const esc=[^\n]*", mp).group(0) + "\n" + re.search(r"const val=[^\n]*", mp_src).group(0) + "\n"
           + mp_src[_a:mp_src.index("\n", _b)] + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
for(const [c,k] of [['1111','open'],['1112','open'],['1211','open'],['2111','open'],['2112','open'],['2212','open'],['1122','no'],['1222','no'],
  ['1121','no'],['2122','no'],[1111,'open'],[1122,'no'],['1221','no'],['','unk'],[null,'unk'],[undefined,'unk'],['0','unk'],['11111','unk'],
  ['1131','unk'],['abcd','unk'],['1212','unk'],[' 1111 ','open']])t('ease '+c,easeLine(c)[0]===k);
const x=closedCard({name:'<b>X</b>',entry:'N',rest:'<img src=x onerror=alert(1)>',closed:'a & b',url:'javascript:alert(1)',auth:'https://evil.example/x'});
t('esc',!/<img|<b>X/.test(x)&&x.includes('&lt;img')&&x.includes('a &amp; b')&&!/href/.test(x)&&x.includes('No public entry.'));
t('link',closedCard({entry:'L',url:'https://widnr.widen.net/s/abc'}).includes('href="https://widnr.widen.net/s/abc"'));
t('unkentry',closedCard({entry:'?'}).includes('Restricted area'));
const d=dnrCard({name:'A',ease:'9999',adm:'ZZ',tt:2});
t('dnr',d.includes('Hunting rules unknown')&&d.includes('Managed by Wisconsin DNR')&&d.includes('stay on the easement')&&!/ type|property code/i.test(d));
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "ease.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]", f"map page: easeLine / closedCard / dnrCard tests failed: {rr.stdout.strip()[:300]} {rr.stderr.strip()[:300]}")

# mb11: land merged by property before tiling (QA M6/M10). A merged feature never mixes access codes (EASE_USE_CODE,
# TRANS_TYPE_CODE) or any other property; the GDAL step only sees group numbers, and its failure keeps the pieces.
_dg = map_data.dissolve_groups([
    {"properties": {"code": "A", "ease": "1111", "tt": 1, "name": "X"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
    {"properties": {"code": "A", "ease": "1111", "tt": 1, "name": "X"}, "geometry": {"type": "Polygon", "coordinates": [[[1, 0], [2, 0], [2, 1], [1, 0]]]}},
    {"properties": {"code": "A", "ease": "1122", "tt": 1, "name": "X"}, "geometry": {"type": "Polygon", "coordinates": [[[2, 0], [3, 0], [3, 1], [2, 0]]]}},
    {"properties": {"code": "A", "ease": "1111", "tt": 2, "name": "X"}, "geometry": {"type": "Polygon", "coordinates": [[[3, 0], [4, 0], [4, 1], [3, 0]]]}},
    {"properties": {"code": "A", "ease": "1111", "tt": 1, "name": "X", "adm": None}, "geometry": {"type": "Polygon", "coordinates": [[[4, 0], [5, 0], [5, 1], [4, 0]]]}}])
check([(p["ease"], p["tt"], len(g)) for p, g in _dg] == [("1111", 1, 3), ("1122", 1, 1), ("1111", 2, 1)],
      f"map_data.dissolve_groups: merge only pieces with every property equal (never mixed access codes): {[(p, len(g)) for p, g in _dg]}")
check(set(map_data.DISSOLVE) == {"dnr", "cfl", "bcpl", "fed", "vpa", "mfla"} and "closed" not in map_data.DISSOLVE,
      "map_data.py: DNR, county forest, BCPL, federal, VPA land and open MFL tracts are merged before tiling")
_bsrc = _mdsrc[_mdsrc.index("def build_county("):]
check("dissolve(name, layers[name], work, int(fips) * 10 ** 5," in _bsrc and _bsrc.index("dissolve(name") < _bsrc.index("land = [x for name"),
      "map_data.build: land layers are merged (dissolve) before the land tippecanoe run")


def _fake_dissolve(name, feats, fail=False):
    saved = map_data.run
    tmp = Path(_tf.mkdtemp())

    def run(cmd, quiet=False, timeout=None):
        if fail:
            raise map_data.Fail("ogr2ogr failed (exit 1)")
        src, dst, by = Path(cmd[-1]), Path(cmd[-2]), {}
        check("GROUP BY gid" in cmd[cmd.index("-sql") + 1] and "ST_Union" in cmd[cmd.index("-sql") + 1], "map_data.dissolve: union by group number")
        for line in src.read_text(encoding="utf-8").splitlines():
            ft = json.loads(line)
            check(set(ft["properties"]) == {"gid"}, "map_data.dissolve: GDAL sees only the group number")
            by.setdefault(ft["properties"]["gid"], []).append(ft["geometry"]["coordinates"])
        dst.write_text("".join(json.dumps({"type": "Feature", "properties": {"gid": g},
                                           "geometry": {"type": "MultiPolygon", "coordinates": c}}) + "\n" for g, c in by.items()))
    src = tmp / f"{name}.raw"
    src.write_text("".join(json.dumps(f) + "\n" for f in feats), encoding="utf-8")
    map_data.run = run
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            f, n_in, n_out = map_data.dissolve(name, src, tmp)
    finally:
        map_data.run = saved
    return f == src, [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()], n_in, n_out


_sq = lambda x: {"type": "Polygon", "coordinates": [[[x, 0], [x + 1, 0], [x + 1, 1], [x, 0]]]}
_fd = [{"type": "Feature", "properties": {"code": "A", "ease": e, "tt": t}, "geometry": _sq(i)} for i, (e, t) in enumerate([("1111", 1), ("1111", 1), ("1122", 1), ("1111", 2)])]
_same, _o, _ni, _no = _fake_dissolve("dnr", _fd)
check(not _same and _ni == 4 and _no == 3 and sorted((f["properties"]["ease"], f["properties"]["tt"]) for f in _o) == [("1111", 1), ("1111", 2), ("1122", 1)]
      and all("gid" not in f["properties"] for f in _o) and len(_o[0]["geometry"]["coordinates"]) == 2,
      "map_data.dissolve: one feature per property + access codes, original properties kept")
_same, _o, _, _ = _fake_dissolve("bcpl", [{"type": "Feature", "properties": {}, "geometry": _sq(i)} for i in range(3)])
check(not _same and [f["properties"].get("n") for f in _o] == [1, 2, 3] and all(f["geometry"]["type"] == "Polygon" for f in _o),
      "map_data.dissolve: BCPL (no fields) split into numbered pieces (n) for the tap highlight")
_same, _o, _, _ = _fake_dissolve("mfla", [{"type": "Feature", "properties": {}, "geometry": _sq(i)} for i in range(3)])
check(not _same and len(_o) == 3 and all(f["properties"] == {} and f["geometry"]["type"] == "Polygon" for f in _o),
      "map_data.dissolve: open MFL tracts (mfla) split into connected pieces with no properties at all")
# MFL1 (owner Dec 5): one open MFL tract draws as one shape with at most one marker. The area source carries no
# property (never a parcel ID); the points: one drawn per tract (piece) or per chain of same-order points, the rest h=1.
_mt = Path(_tf.mkdtemp())
(_mt / "parcel.geojsonl").write_text("".join(json.dumps(x) + "\n" for x in [
    {"type": "Feature", "properties": {"pid": "053A", "cls": "mfl-open"}, "geometry": _sq(0)},
    {"type": "Feature", "properties": {"pid": "053B", "cls": "mfl-closed"}, "geometry": _sq(1)},
    {"type": "Feature", "properties": {"pid": "053C"}, "geometry": _sq(2)},
    {"type": "Feature", "properties": {"pid": "053D", "cls": "mfl-open"}, "geometry": _sq(3)}]), encoding="utf-8")
_mf, _mn = map_data.mfl_area_src(_mt / "parcel.geojsonl", _mt)
_ml = [json.loads(x) for x in _mf.read_text(encoding="utf-8").splitlines()]
check(_mn == 2 and all(f["properties"] == {} for f in _ml) and "053" not in _mf.read_text(encoding="utf-8"),
      "map_data.mfl_area_src: only open MFL parcels (never closed MFL), geometry only, no parcel ID")
_msq = lambda x0, y0, w: [[[x0, y0], [x0 + w, y0], [x0 + w, .01 + y0], [x0, .01 + y0], [x0, y0]]]
_mk = map_data.mfl_marks([(.005, .005, "k"), (.015, .005, "k"), (.0101, .005, "j"), (.5, .5, "k"), (.505, .5, "k"),
                          (.51, .5, "x"), (.9, .9, "k"), (.95, .9, "k")], [_msq(0, 0, .02)])
check(_mk == [False, False, True, True, False, True, True, True],
      f"map_data.mfl_marks: one drawn point per tract (nearest its middle), per same-order chain within 600 m: {_mk}")
(_mt / "mfl.geojsonl").write_text("".join(json.dumps({"type": "Feature", "properties": {"access": "O", "h": 1},
    "geometry": {"type": "Point", "coordinates": [x, .005]}}) + "\n" for x in (.005, .015)), encoding="utf-8")
(_mt / "mfla.geojsonl").write_text(json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "Polygon",
    "coordinates": _msq(0, 0, .02)}}) + "\n", encoding="utf-8")
with contextlib.redirect_stdout(io.StringIO()):
    _mf, _mp, _ms = map_data.mark_mfl(_mt / "mfl.geojsonl", _mt / "mfla.geojsonl", _mt)
_ml = [json.loads(x)["properties"] for x in _mf.read_text(encoding="utf-8").splitlines()]
check((_mp, _ms) == (2, 1) and sorted(map(json.dumps, _ml)) == sorted(map(json.dumps, [{"access": "O"}, {"access": "O", "h": 1}])),
      f"map_data.mark_mfl: every point kept (the tap card reads them all), all but one per tract get h=1: {_ml}")
with contextlib.redirect_stdout(io.StringIO()):
    _mf, _mp, _ms = map_data.mark_mfl(_mt / "mfl.geojsonl", _mt / "missing.geojsonl", _mt)
check(_mf == _mt / "mfl.geojsonl" and _mp is None and _ms is None, "map_data.mark_mfl: any problem keeps every point drawn (no counts)")
_bc = _mdsrc[_mdsrc.index("def build_county("):]
check("mfl_area_src(parcel, work)" in _bc and _bc.index("mfl_area_src(") < _bc.index("dissolve(name")
      and _bc.index("clip(name, layers[name]") < _bc.index("mark_mfl(") < _bc.index("land = [x for name")
      and map_data.LOW_KEYS["mfla"] == set() and "mfla" in map_data.LOW_OV_LAYERS and "h" in map_data.LOW_KEYS["mfl"],
      "map_data.build: open MFL areas built from the parcels before the merge, points marked after the clip; low zoom allows mfla")
_mfill = re.search(r"\{id:'mfl-fill'[^\n]*", mp_src).group(0)
check("'source-layer':'mfla'" in _mfill and "...noEdge" in _mfill and "{id:'mfl-pt',type:'circle',source:'ov','source-layer':'mfl',filter:['!',['has','h']]," in mp_src
      and "{id:'hit-mfl',type:'circle',source:'ov','source-layer':'mfl',paint:" in mp_src
      and "mflDim=o=>off.has('mfl')?o:['case',['==',['get','cls'],'mfl-open'],o/5,o]" in mp_src and "PZ,mflDim(.7),13,mflDim(1)" in mp_src,
      "map page (MFL1): open MFL filled per tract (mfla), one drawn point per tract (hit layer reads all), faint tax lines inside")
# MFL1 review: a county file without mfla (built before MFL1, restored, saved offline) keeps its per-parcel MFL fill, a
# county with it gets only the merged fill (never both); the build marks its entry "mfla": 1 through the fragment.
check('r["mfla"] = True' in _bc and 'print(f"MFL open parcels: {n_mfla}")' in _bc
      and 'if r.get("mfla"):   # MFL1' in _mdsrc and 'e["mfla"] = 1' in _mdsrc and 'mfla=bool(r.get("mfla"))' in _mdsrc
      and '"mfla": fr.get("mfla") is True,' in _mdsrc and 'timeout=MFLA_TIMEOUT if name == "mfla" else None' in _bc
      and "timeout=timeout)" in _mdsrc[_mdsrc.index("def dissolve("):_mdsrc.index("def mfl_area_src(")],
      "map_data.py (MFL1): build entry carries mfla: 1 (also through the matrix fragment), the open parcel count is always "
      "printed, the mfla union has a time limit")
check("MFLO=new Set(have.filter(c=>!c.mfla).map(c=>c.fips));" in mp_src and "ids:['mfl-fill','mfl-fill-old','mfl-pt']" in mp_src
      and "...(MFLO.size?[{id:'mfl-fill-old',type:'fill',source:'ov','source-layer':'parcel',filter:mflOld()," in mp_src,
      "map page (MFL1): the per-parcel MFL fill only for counties without mfla (MFLO), in the MFL toggle")
if node:
    _ml1 = re.search(r"\{id:'mfl-fill',[^\n]*", mp_src).group(0).rstrip(",")
    _ml2 = re.search(r"\{id:'mfl-fill-old',[^\n]*?\}\}(?=\]:\[\])", mp_src).group(0)
    _js = (re.search(r"const mflOld=[^\n]*", mp_src).group(0) + "\n" + r"""
let MFLO=new Set(['025']);const C={mfl:'#000'},vis=()=>({}),night=()=>false,noEdge={};
function ev(e,f){if(!Array.isArray(e))return e;const [op,...a]=e;
  switch(op){case 'literal':return a[0];case 'get':return f[a[0]]==null?null:f[a[0]];case 'to-string':return String(ev(a[0],f)??'');
    case 'slice':return ev(a[0],f).slice(ev(a[1],f),ev(a[2],f));case 'in':return ev(a[1],f).includes(ev(a[0],f));
    case '==':return ev(a[0],f)===ev(a[1],f);case 'all':return a.every(x=>ev(x,f));default:throw new Error('op '+op)}}
const L=()=>[""" + _ml1 + ",\n" + _ml2 + r"""];
// fills drawn for a feature of source-layer sl
const fills=(sl,f)=>L().filter(l=>l['source-layer']===sl&&(l.filter==null||ev(l.filter,f))).map(l=>l.id);
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
t('old county: per-parcel fill',JSON.stringify(fills('parcel',{pid:'025000000001',cls:'mfl-open'}))==='["mfl-fill-old"]');
t('old county: closed MFL not filled',fills('parcel',{pid:'025000000001',cls:'mfl-closed'}).length===0);
t('new county: no per-parcel fill (no double fill)',fills('parcel',{pid:'053000000001',cls:'mfl-open'}).length===0);
t('mfla areas filled once',JSON.stringify(fills('mfla',{}))==='["mfl-fill"]');
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mflo.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page (MFL1): per-parcel fill only without mfla: {rr.stdout.strip()[:300]} {rr.stderr.strip()[:300]}")
# MFL2 (QA MFL1-D1): the MFL card lists one line per order (the point nearest the tap), never the same text twice;
# the faint MFL parcel lines (mflDim) only while the MFL layer is on, on restyle and on the toggle click.
if node:
    _mfj = "\n".join(re.search(p_, mp_src).group(0) for p_ in (
        r"const esc=[^\n]*", r"const val=[^\n]*", r"const acres=[^\n]*", r"function mflLines\(pts,dist\)\{[\s\S]*?\n  return out\}",
        r"const mflDim=[^\n]*", r"const parcelOp=[^\n]*")) + "\n" + r"""
const PZ=10;let off=new Set();
const P=(x,tax,access,exp,acres,h)=>({geometry:{type:'Point',coordinates:[x,0]},properties:Object.assign({tax,access,exp,acres},h?{h:1}:{})});
const d=f=>Math.abs(f.geometry.coordinates[0]);
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// Price z12 repro: the same order twice (one hidden), raw acres 38.929 / 38.998
let l=mflLines([P(3,'MFL','O','2032',38.929,1),P(1,'MFL','O','2032',38.998)],d);
t('same order shown once: '+JSON.stringify(l),l.length===1&&l[0]==='MFL order listed as open to the public · order ends 2032 · 39 acres listed open');
// three points of one order with 40 / 32 / 30 acres: one line, from the nearest point
l=mflLines([P(5,'MFL','O','2048',40),P(2,'MFL','O','2048',32,1),P(4,'MFL','O','2048',30)],d);
t('one line per order, nearest point: '+JSON.stringify(l),l.length===1&&/32 acres/.test(l[0]));
// different orders stay separate, nearest first
l=mflLines([P(5,'MFL','O','2032',40),P(1,'FCL','B','2040',20),P(2,'MFL','O','2042',10)],d);
t('different orders kept, nearest first: '+JSON.stringify(l),l.length===3&&/^FCL order, only part/.test(l[0])&&/2042/.test(l[1])&&/2032/.test(l[2]));
t('no points, no lines',mflLines([],d).length===0);
t('no geometry still listed',mflLines([{properties:{tax:'MFL',access:'O',exp:'2030'}}],()=>Infinity).length===1);
// mflDim follows the toggle
t('layer on: MFL lines faint',JSON.stringify(parcelOp())===JSON.stringify(['interpolate',['linear'],['zoom'],10,['case',['==',['get','cls'],'mfl-open'],.7/5,.7],13,['case',['==',['get','cls'],'mfl-open'],.2,1]]));
off.add('mfl');
t('layer off: full lines',JSON.stringify(parcelOp())===JSON.stringify(['interpolate',['linear'],['zoom'],10,.7,13,1]));
console.log(JSON.stringify(r));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mfl2.js"
        f.write_text(_mfj, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page (MFL2): MFL card one line per order, faint MFL lines only with the layer on: {rr.stdout.strip()[:300]} {rr.stderr.strip()[:300]}")
check("const mp=mflLines(pts," in mp_src and "...mp," in mp_src and "uniq(pts)" not in mp_src
      and "if(map&&k==='mfl'&&map.getLayer('parcel-line'))map.setPaintProperty('parcel-line','line-opacity',parcelOp());" in mp_src
      and "'line-opacity':parcelOp()," in mp_src,
      "map page (MFL2): the MFL card uses mflLines, the MFL toggle resets parcel-line's opacity, parcel-line uses parcelOp")
_same, _o, _ni, _no = _fake_dissolve("dnr", _fd, fail=True)
check(_same and _ni == _no == 4, "map_data.dissolve: a GDAL failure tiles the pieces unmerged (never drops land, never fails the build)")
# mb11: zooms (QA M9/M12), highlight, public owner (M11), night roads / water edges.
check(map_data.LAND_ZOOMS[0] <= 7 and map_data.PARCEL_ZOOMS[0] <= 10 and "if(map.getZoom()<PZ-.95)map.jumpTo({zoom:PZ-.95});" in mp_src,
      "map: land tiles from z7 (minZoom 7.5), parcels from z10, the map opens within one + of property lines")
check("bcpl:['bcpl','n',null]" in mp_src and "h.bcpl=bc[0].n" in mp_src and "'line-color':C.hlp" in mp_src
      and "k==='parcel'?{'line-color':C.hl" in mp_src,
      "map page: BCPL gets a tap outline; the property outline uses hlp, not the tapped parcel's color")
check("${esc(publicOwner(cls)||ownerOf(pid))}" in mp_src and "state:'State of Wisconsin'" in mp_src and "fed:'United States'" in mp_src
      and "cn+' County Forest'" in mp_src and "cn+' County'" in mp_src and "function publicOwner(cls,cn=COUNTY)" in mp_src
      and mp_src.count("function publicOwner(") == 1 and "publicOwner(c,pc.name)" in mp_src,
      "map page: public parcels (state / county / federal / county forest) name the public owner instead of 'Private' (QA M11)")
check("{id:'water-edge',type:'line',source:'base'" in mp_src and "'line-color':C.waterEdge" in mp_src,
      "map page: water polygons get an edge line (night contrast)")
if _co:
    for mode, body in (("day", _co.group(1)), ("night", _co.group(2))):
        c = dict(re.findall(r"(\w+):'(#[0-9a-f]{6})'", body))
        check("hlp" in c and c["hlp"] != c["hl"] and ratio(c["hlp"], c["earth"]) >= 3, f"map {mode}: property highlight (hlp) must differ from hl and be >= 3:1")
        if mode == "night":
            for k in ("road", "path", "waterEdge", "hl"):
                for bg in ("earth", "forest"):
                    check(ratio(c[k], c[bg]) >= 3, f"map night: {k} on {bg} is {ratio(c[k], c[bg]):.2f}:1, under 3")

# m44 / QA Q1b: lblSpots never puts a forced label on the cross-hair (28 px box) or the spot dot (20 px box), for town
# dots 0-14 px from the cross-hair in any direction, label widths 20-160 px, with and without a spot dot nearby.
_m = re.search(r"\nconst lblSpots=.*?\.sort\(\(a,b\)=>b\[5\]-a\[5\]\)\};\n", html, re.S)
check(bool(_m), "lblSpots (forced map label spots) not found in the page")
if node and _m:
    _js = _m.group(0) + r"""
const bad=[],ov=(r,w,o)=>r[0]<o[0]+o[2]&&o[0]<r[0]+w&&r[1]<o[1]+o[3]&&o[1]<r[1]+16;
for(let dx=-14;dx<=14;dx+=0.5)for(let dy=-14;dy<=14;dy+=0.5)for(const w of[20,47,90,160])for(const sd of[null,[6,-4],[-9,3],[0,12]]){
  const cx=150,cy=100,X=cx+dx,Y=cy+dy,marks=[[cx-14,cy-14,28,28]];if(sd)marks.push([cx+sd[0]-10,cy+sd[1]-10,20,20]);
  const sp=lblSpots(X,Y,w,marks);
  if(sp.length!==4)bad.push('n '+dx+','+dy);
  for(const r of sp){if(marks.some(o=>ov(r,w,o)))bad.push([dx,dy,w,sd,r.slice(0,2)].join(' '));
    if(Math.abs(r[4]-r[1]-12)>1e-9)bad.push('ty '+dx+','+dy)}
  const d=Math.hypot(dx,dy),f=sp[0];
  if(d>1&&(f[0]+w/2-X)*dx+(f[1]+8-Y)*dy<0)bad.push('away '+[dx,dy,w].join(' '))}
console.log(JSON.stringify(bad.slice(0,10)));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "lbl.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map labels: lblSpots put a forced label on the cross-hair or spot dot (QA Q1b): {rr.stdout.strip()[:300]} {rr.stderr.strip()[:300]}")

# mb12 (QA MB1-MB3): outside the pilot county no "No public land here"; a closed / restricted area at the spot means the DNR
# card never says "open to hunting"; a low-zoom note; no removal link on public owners and right-of-way / water placeholders.
_lh = mp_src[mp_src.index("function landHtml(lat,lng){"):mp_src.index("let landTok=0;")]
check("const cn=countyAt(lat,lng);" in _lh and "if(!COVER.has(cn)&&" in _lh and _lh.index("outsideHtml(cn)") < _lh.index("if(map.getZoom()<PZ)")
      and "COVER=new Set(have.map(x=>x.name))" in mp_src
      and "${n?`No land data for ${esc(n)} County yet.`:'No land data here.'} Check the DNR's maps." in mp_src,
      "map page: a tap outside the counties with land data says 'No land data for X County yet' before anything else (QA MB1, mbC1)")
check("L.push(dnrCard(q,cz))" in _lh and "const k=closedState(q);if(CZ_RANK[k]>CZ_RANK[cz])cz=k" in _lh
      and _lh.index("by('closed')") < _lh.index("by('dnr')"),
      "map page: the strongest closed-area state at the spot goes into dnrCard (QA MB2)")
check("map.getZoom()<12?'<p class=\"warn\">Zoom in to check exact boundaries.</p>" in _lh and "own=ownerHtml(pid,cls,trl)" in _lh,
      "map page: land results below z12 add 'Zoom in to check exact boundaries.'; the owner block comes from ownerHtml (QA MB3)")
if node:
    _a = mp_src.index("const REMOVAL_EMAIL=")
    _b = mp_src.index("function dnrCard(")
    _c0, _c1 = mp_src.index("const ARCS="), mp_src.index("// Area line (AREALINE")
    _js = ("let FAKE='2026-07-15';const chi=()=>({iso:FAKE});\n"   # a fixed "today" for the dated closed areas (mbC2b)
           + re.search(r"const esc=[^\n]*", mp).group(0) + "\n" + re.search(r"const val=[^\n]*", mp_src).group(0) + "\n"
           + re.search(r"const COUNTIES=\{.*?\};", mp).group(0) + "\n" + mp_src[_c0:_c1] + "\n"
           + mp_src[_a:mp_src.index("\n", _b)].replace("const NAMES_FILES=false;", "const NAMES_FILES=true;") + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// closedState: N or hunting-closed text = no; text about hunting = restricted; anything else = other.
for(const [q,k] of [[{entry:'N'},'no'],[{entry:'n '},'no'],[{entry:'Y',rest:'Closed to hunting and trapping'},'no'],[{entry:'L',closed:'Wildlife Refuge'},'no'],
  [{entry:'Y',rest:'NO HUNTING Sept 1 - Dec 31'},'restricted'],[{entry:'Y',rest:'Hunting by permit only'},'restricted'],[{entry:'L',rest:'Waterfowl hunting only'},'restricted'],
  [{entry:'L',rest:'Closed to motor vehicles'},'other'],[{entry:'Y'},'other'],[{},'other'],[{entry:'Y',rest:'N/A'},'other']])t('state '+JSON.stringify(q),closedState(q)===k);
// The strongest state wins (landHtml): QA repro 44.3565,-90.6547 (N area over DNR 1111) and 44.2133,-90.6182 (Y, closed to hunting).
// Discharge bans (QA Gate 3, Havenwoods): a plain ban on firearms AND bows / crossbows = no hunting; any other discharge rule
// naming a firearm = restricted; "no firearms" only for a plain ban on firearms (no bows, no hunting / exception / distance words).
const HW='No person may discharge any firearm, airgun, bow, or crossbow',GL='Hunting restricted here: no firearms. Check the rules below.',GEN='Hunting restricted here: check the rules below.';
for(const [q,k,lead] of [[{entry:'Y',rest:HW},'no','No hunting here. Closed to hunting.'],[{entry:'Y',closed:'NO DISCHARGE OF CROSSBOWS OR FIREARMS'},'no',''],
  [{entry:'L',rest:'Discharging a bow or a rifle is prohibited'},'no',''],
  [{entry:'Y',rest:'Discharge of firearms prohibited'},'restricted',GL],[{entry:'Y',rest:'No person may discharge a gun'},'restricted',GEN],
  [{entry:'Y',rest:'Discharge of firearms prohibited; bow hunting only'},'restricted',GEN],
  [{entry:'Y',rest:'No person may discharge a firearm, bow or crossbow except while hunting during the open season'},'restricted',GEN],
  [{entry:'Y',rest:'Discharge of rifles prohibited; shotguns and muzzleloaders only'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms within 100 yards of the campground'},'restricted',GEN],
  [{entry:'Y',rest:'Gun deer hunting by permit only; no discharge of firearms by non-permit holders'},'restricted',GEN],
  [{entry:'Y',rest:'Wastewater discharge outfall; Gunderson Rd closed'},'other',''],[{entry:'Y',rest:'Work has begun; no discharge of fill'},'other',''],
  [{entry:'Y',rest:'No person may discharge a bow or crossbow'},'restricted',GEN],[{entry:'Y',rest:'No person may discharge an airgun'},'restricted',GEN],
  [{entry:'Y',rest:'Elbow Lake boat launch, no wake'},'other',''],[{entry:'Y',rest:'Bow fishing allowed'},'other','']]){
  t('discharge '+JSON.stringify(q),closedState(q)===k);if(lead)t('lead '+JSON.stringify(q),closedCard(q).includes(lead))}
// mbC2b: word boundaries, negated exception words are ban words, and date / season-limited bans read "restricted at certain
// times" (never "open", never weaker than restricted); an unconditional ban stays "no".
const TL='Hunting restricted here at certain times: check the rules below.';
for(const [q,k,lead] of [
  [{entry:'Y',rest:'No discharge of firearms or bows; hunting not permitted'},'no','No hunting here. Closed to hunting.'],
  [{entry:'Y',rest:'No discharge of firearms or bows; hunting is not allowed'},'no',''],
  [{entry:'Y',rest:'Hunting prohibited'},'no',''],[{entry:'Y',rest:'Hunting and trapping are prohibited'},'no',''],
  [{entry:'Y',rest:'Hunting not permitted'},'no',''],[{entry:'Y',rest:'Hunting is not allowed'},'no',''],
  [{entry:'Y',rest:'Discharge of firearms or bows is not permitted'},'no',''],
  [{entry:'Y',rest:'Discharge of firearms or bows not allowed'},'no',''],
  [{entry:'Y',rest:'No discharge of firearms or bows permitted'},'no',''],
  [{entry:'Y',rest:'No person may discharge a firearm, bow or crossbow within the property'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or crossbows within the property boundary'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows. Allowance for staff only'},'no',''],
  [{entry:'Y',rest:'Discharge of firearms not permitted'},'restricted',GL],
  [{entry:'Y',rest:'No discharge of firearms; bow hunting allowed'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows except by permit'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows within 200 feet of the trail'},'restricted',GEN],
  [{entry:'Y',rest:'Allowed uses: hiking. Discharge of a firearm or bow prohibited'},'no',''],
  // date / season-limited bans
  [{entry:'Y',rest:'Closed to hunting Sept 1 - Nov 30'},'restricted',TL],[{entry:'Y',rest:'Closed to hunting Sept. 1 to Nov. 30'},'restricted',TL],
  [{entry:'Y',rest:'No hunting during the waterfowl season'},'restricted',TL],[{entry:'Y',rest:'No hunting 9/1 - 11/30'},'restricted',TL],
  [{entry:'Y',rest:'No hunting',closed:'September 15th through December 1st'},'restricted',TL],
  [{entry:'L',rest:'Waterfowl refuge: closed to all entry Sept 15 - Nov 30'},'restricted','Refuge Sep 15–Nov 30: no entry or hunting then. Check the rules below. Limited entry.'],
  [{entry:'Y',rest:'No discharge of firearms or bows during the gun deer season'},'restricted',TL],
  [{entry:'Y',rest:'Discharge of firearms prohibited Sept 1 - Nov 30'},'restricted',TL],
  [{entry:'Y',rest:'No hunting Sept 1 - Nov 30 except by permit'},'restricted',GEN],
  // a timed clause next to an unconditional ban, all-year wording, entry N and "may": still no
  [{entry:'Y',rest:'Closed to hunting; no entry Sept 1 - Nov 30'},'no','No hunting here. Closed to hunting.'],
  [{entry:'Y',rest:'Refuge. Closed to entry Sept 15 - Nov 30.'},'restricted','Refuge Sep 15–Nov 30: no entry or hunting then. Check the rules below.'],
  [{entry:'Y',rest:'Closed to hunting all seasons'},'no',''],[{entry:'Y',rest:'No hunting year-round'},'no',''],
  [{entry:'Y',rest:'No hunting all year'},'no',''],[{entry:'Y',rest:'Closed to hunting until further notice'},'no',''],
  [{entry:'N',rest:'Closed to hunting Sept 1 - Nov 30'},'no','No hunting here. No public entry.'],
  [{entry:'Y',rest:'No person may discharge a firearm or bow'},'no',''],
  [{entry:'Y',rest:'No hunting within 1/4 mile of the dam'},'restricted',GEN],[{entry:'Y',rest:'Discharge of firearms or bows prohibited within 1/2 mile of the building'},'restricted',GEN],[{entry:'Y',rest:'No discharge of firearms or bows within 50 meters'},'restricted',GEN],
  // PR 31 review: a "no …" across a comma isn't a negation; exceptions still weaken the new prohibited forms; all-time
  // wording stays no; distance forms are limits; fractions and abbreviations aren't dates / clause breaks.
  [{entry:'Y',rest:'No dogs, hunting allowed'},'restricted',GEN],[{entry:'Y',rest:'No vehicles, bow hunting allowed'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows, except bow hunting is allowed'},'restricted',GEN],
  [{entry:'Y',rest:'Hunting not allowed except by permit'},'restricted',GEN],[{entry:'Y',rest:'Hunting is not permitted except for waterfowl'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting at any time during the year'},'no',''],[{entry:'Y',rest:'No hunting during any season'},'no',''],
  [{entry:'Y',rest:'Closed to hunting in all hunting seasons'},'no',''],[{entry:'Y',rest:'No hunting at all times'},'no',''],
  [{entry:'Y',rest:"No discharge of firearms or bows within 100' of the building"},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows within sight of the trail'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows within the safety zone'},'restricted',GEN],
  [{entry:'Y',rest:'No discharge of firearms or bows within 1 km of the dam'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting within 1/4-mile of the dam'},'restricted',GEN],[{entry:'Y',rest:'No hunting within 1/2 of a mile'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting 9/1/2026 through 11/30/2026'},'restricted',TL],
  // PR 31 review 2: comma lists of weapons are one ban; a lone date (order / adoption / since) isn't a time limit.
  [{entry:'Y',rest:'No discharge of firearms, bows or crossbows permitted'},'no','No hunting here. Closed to hunting.'],
  [{entry:'Y',rest:'No discharge of firearms, bows, or crossbows permitted'},'no',''],
  [{entry:'Y',rest:'No discharge of firearms, bows or crossbows permitted except by permit'},'restricted',GEN],
  [{entry:'Y',rest:'No firearms, dogs allowed'},'other',''],[{entry:'Y',rest:'No dogs, bow hunting allowed'},'restricted',GEN],
  [{entry:'Y',rest:'Closed to hunting per order dated 5/1/2020'},'no',''],[{entry:'Y',rest:'No hunting (Ord. 12/3/1998)'},'no',''],
  [{entry:'Y',rest:'Closed to hunting since Dec 5, 1998'},'no',''],[{entry:'Y',rest:'No hunting per NR 45.06 adopted Jan 1 2001'},'no',''],
  [{entry:'Y',rest:'No hunting effective 9/1/2020'},'no',''],[{entry:'Y',rest:'Closed to hunting Sept 1'},'no',''],
  [{entry:'Y',rest:'Closed to hunting from Sept 1 to Nov 30'},'restricted',TL],[{entry:'Y',rest:'No hunting until Nov 30'},'restricted',TL],
  [{entry:'Y',rest:'Closed to hunting Sept 1 – Nov 30 (order dated 5/1/2020)'},'restricted',TL],
  // PR 31 review 3: other unconditional wordings, a full-year range, and time-of-day "during" are all-time bans.
  [{entry:'Y',rest:'Hunting: not permitted'},'no',''],[{entry:'Y',rest:'Hunting is never allowed'},'no',''],
  [{entry:'Y',rest:'Hunting forbidden'},'no',''],[{entry:'Y',rest:'Closed to hunting Jan. 1 - Dec. 31'},'no',''],
  [{entry:'Y',rest:'No hunting 1/1 - 12/31'},'no',''],[{entry:'Y',rest:'No hunting during daylight hours'},'no',''],
  [{entry:'Y',rest:'No discharge of firearms or bows during hours of darkness'},'no',''],
  [{entry:'Y',rest:'Closed to hunting at Mt. Hope Sept 1 - Nov 30'},'restricted',TL],[{entry:'Y',rest:'Closed to hunting at St. Croix during the waterfowl season'},'restricted',TL],
  // word boundaries: words that only contain an exception word are not exceptions
  [{entry:'Y',rest:'No discharge of firearms or bows; onlyx unlessy exceptional reseasoned'},'no',''],
  // not about hunting
  [{entry:'Y',rest:'Closed to vehicles Sept 1 - Nov 30'},'other',''],[{entry:'Y',rest:'Bow fishing allowed'},'other',''],
  [{entry:'Y',rest:'No wake. Boats allowed'},'other',''],[{entry:'Y',rest:'Elbow Lake boat launch, no wake'},'other',''],
  [{entry:'Y',rest:'Wastewater discharge outfall; Gunderson Rd closed'},'other',''],
  [{entry:'Y',rest:HW},'no','No hunting here. Closed to hunting.'],[{entry:'Y',rest:HW+' during the deer season'},'restricted',TL],
  // Merger (PR 31): species / method, an unrelated "no", excepted / allowable, conditional bans only limit hunting.
  [{entry:'Y',rest:'Bow hunting prohibited'},'restricted',GEN],[{entry:'Y',rest:'Deer hunting not allowed'},'restricted',GEN],
  [{entry:'Y',rest:'No vehicles beyond the gate but hunting permitted'},'restricted',GEN],
  [{entry:'Y',rest:'Discharge of firearms and bows prohibited, licensed hunters excepted'},'restricted',GEN],
  [{entry:'Y',rest:'Discharge of firearms and bows prohibited, licensed hunters excepting'},'restricted',GEN],
  [{entry:'Y',rest:'Discharge of firearms and bows prohibited, allowable for licensed hunters'},'restricted',GEN],
  [{entry:'Y',rest:'Hunting prohibited without permission'},'restricted',GEN],[{entry:'Y',rest:'Hunting prohibited near buildings'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting Nov 1-30'},'restricted',TL],[{entry:'Y',rest:'No hunting effective Sept 1 through Nov 30'},'restricted',TL],
  [{entry:'Y',rest:'Closed to hunting through Nov 30'},'restricted',TL],
  [{entry:'Y',rest:'Closed to public vehicles'},'other',''],[{entry:'L',rest:'Year-round no entry'},'no','No hunting here. No public entry.'],
  [{entry:'Y',rest:'Firearms prohibited'},'restricted',GEN],
  // PR 31 review 4: access limits for vehicles / boats / a structure aren't no-entry bans; abbreviations don't split a
  // clause from its dates; a year after the range start keeps the range; scoped bans; a later clause's exception or range.
  [{entry:'Y',rest:'No access by motor vehicle'},'other',''],[{entry:'Y',rest:'No public access from Hwy 21'},'other',''],
  [{entry:'Y',rest:'No access to the island by boat'},'other',''],[{entry:'Y',rest:'No public access to the dam structure'},'other',''],
  [{entry:'Y',rest:'Closed to the public for hunting'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting Sat. and Sun. during the deer season'},'restricted',TL],[{entry:'Y',rest:'Hunting prohibited Nov. thru Jan.'},'restricted',TL],
  [{entry:'Y',rest:'No hunting from Oct. through Dec.'},'restricted',TL],
  [{entry:'Y',rest:'No hunting effective Sept 1, 2026 - Nov 30, 2026'},'restricted',TL],
  [{entry:'Y',rest:'No hunting',closed:'Effective Sept 1, 2026 - Nov 30, 2026'},'restricted',TL],
  [{entry:'Y',rest:'No hunting with firearms'},'restricted',GEN],[{entry:'Y',rest:'No hunting of waterfowl'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting on Sundays'},'restricted',''],[{entry:'Y',rest:'No hunting after Sept 1'},'restricted',TL],
  [{entry:'Y',rest:'No hunting in Oct and Nov'},'restricted',TL],
  [{entry:'Y',rest:'No hunting; bow hunting permitted'},'restricted',GEN],
  [{entry:'Y',rest:'Closed area: no hunting Sept 1 - Nov 30. Waterfowl refuge.'},'restricted',TL],
  [{entry:'Y',rest:'No entry',closed:'Jan 1 - Dec 31'},'no','No hunting here. No public entry.'],
  [{entry:'Y',rest:'No vehicles, discharge of firearms and bows permitted'},'restricted',GEN],
  [{entry:'Y',rest:'No hunting; hunters must park only in the lot'},'no','No hunting here. Closed to hunting.'],
  [{entry:'Y',rest:'Closed to hunting in Brockway Twp. Sept 1 - Nov 30'},'restricted',TL],
  [{entry:'Y',rest:'No hunting after 1 p.m.'},'restricted',TL],[{entry:'Y',rest:'No hunting before noon'},'restricted',TL],
  [{entry:'Y',rest:'No hunting after sunset'},'no',''],[{entry:'Y',rest:'No firearms, dogs allowed'},'other','']]){
  t('mbc2b '+JSON.stringify(q),closedState(q)===k);if(lead)t('mbc2b lead '+JSON.stringify(q)+' '+closedLead(q),closedLead(q)===lead);
  t('mbc2b never open '+JSON.stringify(q),!/open/i.test(closedLead(q))&&!/open to hunting/i.test(dnrCard({name:'X',ease:'1111',adm:'WM',tt:1},closedState(q))))}
// Every distinct RESTRICTIONS / CLOSED / PUBLIC_ENTRY value in the statewide DNR closed / restricted layer (37 values on
// 290 areas, Dec 3 2026; table with counts in store/company/eng/closed-texts.md). Third field 1 = judged by hand (16): the
// expectation needs knowledge beyond the words (refuges, no entry, closed areas, timed refuges); R&D checked all 37 against
// NR 11 (Dec 2026). States as of Dec 3 2026 (dated refuges follow the date, see the window table below). Never open.
const REAL=[
  [{entry:'Y',rest:'Hunting/trapping Restrictions',closed:'See property map link provided'},'restricted',0],
  [{entry:'Y',rest:'Closed to hunting and trapping',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'L',rest:'No entry wildlife refuge',closed:'Sep 1 - Nov 30'},'restricted',1],
  [{entry:'Y',rest:'State Fish Hatchery Closed Area; No hunting or trapping',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'L',rest:'No entry wildlife refuge',closed:'Sep 1 - Dec 31'},'no',1],
  [{entry:'Y',rest:'Year round closed area: No person may discharge any firearm, airgun, bow, or crossbow or trap upon',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'N',rest:'Closed to Public',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'Y',rest:'Year-round game refuge',closed:'Jan 1 - Dec 31'},'no',1],
  [{entry:'Y',rest:'Closed to Hunting',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'N',rest:'Closed to Public Access/Entry',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'Y',rest:'Hunting/trapping Restrictions',closed:'See property maps at link provided'},'restricted',0],
  [{entry:'N',rest:'No public access',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'L',rest:'No entry wildlife refuge, rookeries, special areas when posted with department signs',closed:'Apr 1 - Aug 24'},'restricted',1],
  [{entry:'Y',rest:'Hunting/Firearm Restrictions',closed:'See property maps at link provided'},'restricted',0],
  [{entry:'Y',rest:'Marten protection area',closed:'Jan 1 - Dec 31'},'other',1],
  [{entry:'Y',rest:'Waterfowl closed area',closed:'OPEN AND CLOSED DATES ESTABLISHED ANNUALLY'},'restricted',1],
  [{entry:'L',rest:'Year-round no entry',closed:'Jan 1 - Dec 31'},'no',1],
  [{entry:'N',rest:'Closed to Public Access',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'Y',rest:'Archery only; firearms prohibited; trapping permitted by special permit',closed:'Jan 1 - Dec 31'},'restricted',0],
  [{entry:'Y',rest:'Beaver/otter closed area',closed:'Jan 1 - Dec 31'},'other',1],
  [{entry:'N',rest:'Closed no Entry',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'Y',rest:'Closed to hunting and trapping',closed:'See property map link provided'},'no',0],
  [{entry:'Y',rest:'Closed to hunting; trapping permitted by special permit',closed:'Jan 1 - Dec 31'},'no',1],
  [{entry:'Y',rest:'Closed to jump shooting dove hunting',closed:'Jan 1 - Dec 31'},'restricted',0],
  [{entry:'Y',rest:'Early waterfowl closed area',closed:'OPEN AND CLOSED DATES ESTABLISHED ANNUALLY'},'restricted',1],
  [{entry:'Y',rest:'Horicon Marsh Fur Farm',closed:'Jan 1 - Dec 31'},'restricted',1],
  [{entry:'Y',rest:'Hunting/Firearm Restrictions',closed:'See property map link provided'},'restricted',0],
  [{entry:'Y',rest:'Hunting/trapping Restrictions',closed:'Jan 1 - Dec 31'},'restricted',0],
  [{entry:'Y',rest:'No Hunting or Trapping',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'L',rest:'No entry wildlife refuge',closed:'Dec 1 - Mar 31'},'no',1],
  [{entry:'L',rest:'No entry wildlife refuge',closed:'Jan 1 - Dec 31'},'no',1],
  [{entry:'Y',rest:'No firearm hunting during all gun/muzzleloader deer seasons',closed:'Jan 1 - Dec 31'},'restricted',0],
  [{entry:'Y',rest:'Quiet area zone',closed:'Jan 1 - Dec 31'},'other',1],
  [{entry:'Y',rest:'Sandhill Wildlife Area public access, hunting, and trapping seasons are administered through Administrative Code NR10.22 and are managed separately from statewide regulations',closed:'Jan 1 - Dec 31'},'restricted',0],
  [{entry:'N',rest:'Temporary no entry year round',closed:'Jan 1 - Dec 31'},'no',0],
  [{entry:'Y',rest:'Waterfowl closed area',closed:'No hunting from first day of waterfowl season to first Sat. in December'},'restricted',1],
  [{entry:'L',rest:'Year-round no entry wildlife refuge',closed:'Jan 1 - Dec 31'},'no',1]];
FAKE='2026-12-03';
for(const [q,k,h] of REAL){t('real '+JSON.stringify(q)+' '+closedState(q),closedState(q)===k);
  t('real never open '+JSON.stringify(q),!/open/i.test(closedLead(q))&&!/open to hunting/i.test(dnrCard({name:'X',ease:'1111',adm:'WM',tt:1},closedState(q))))}
t('real count',REAL.length===37&&REAL.filter(x=>x[2]).length===16);
// Dated refuges / closed areas (R&D, NR 11.04-11.08, 11.10): 'no' inside the window (today, America/Chicago), 'restricted'
// with the dates outside it; boundary days, the year wrap and a year-specific range; never open.
const RF='No entry wildlife refuge';
for(const [q,d,k,lead] of [
  [{entry:'L',rest:RF,closed:'Sep 1 - Nov 30'},'2026-12-03','restricted','Refuge Sep 1–Nov 30: no entry or hunting then. Check the rules below. Limited entry.'],
  [{entry:'L',rest:RF,closed:'Sep 1 - Nov 30'},'2026-09-01','no','No entry or hunting here now, until Nov 30. (Refuge Sep 1–Nov 30.)'],
  [{entry:'L',rest:RF,closed:'Sep 1 - Nov 30'},'2026-11-30','no',''],[{entry:'L',rest:RF,closed:'Sep 1 - Nov 30'},'2026-08-31','restricted',''],
  [{entry:'L',rest:RF,closed:'Sep 1 - Nov 30'},'2026-12-01','restricted',''],
  [{entry:'L',rest:RF,closed:'Sep 1 - Dec 31'},'2026-12-03','no','No entry or hunting here now, until Dec 31. (Refuge Sep 1–Dec 31.)'],
  [{entry:'L',rest:RF,closed:'Sep 1 - Dec 31'},'2026-12-31','no',''],[{entry:'L',rest:RF,closed:'Sep 1 - Dec 31'},'2027-01-01','restricted',''],
  [{entry:'L',rest:RF,closed:'Dec 1 - Mar 31'},'2026-12-03','no','No entry or hunting here now, until Mar 31. (Refuge Dec 1–Mar 31.)'],
  [{entry:'L',rest:RF,closed:'Dec 1 - Mar 31'},'2027-01-15','no',''],[{entry:'L',rest:RF,closed:'Dec 1 - Mar 31'},'2027-03-31','no',''],
  [{entry:'L',rest:RF,closed:'Dec 1 - Mar 31'},'2027-04-01','restricted','Refuge Dec 1–Mar 31: no entry or hunting then. Check the rules below. Limited entry.'],
  [{entry:'L',rest:RF,closed:'Dec 1 - Mar 31'},'2026-11-30','restricted',''],
  [{entry:'L',rest:RF+', rookeries, special areas when posted with department signs',closed:'Apr 1 - Aug 24'},'2026-06-01','no',''],
  [{entry:'L',rest:RF+', rookeries, special areas when posted with department signs',closed:'Apr 1 - Aug 24'},'2026-08-25','restricted',''],
  [{entry:'Y',rest:'Closed to hunting Sept 1 - Nov 30'},'2026-10-10','no','No hunting here now, until Nov 30. (Closed to hunting Sep 1–Nov 30.)'],
  [{entry:'Y',rest:'Closed to hunting Sept 1 - Nov 30'},'2026-07-15','restricted',TL],
  [{entry:'Y',rest:'No hunting Nov 1-30'},'2026-11-15','no',''],[{entry:'Y',rest:'No hunting 9/1 - 11/30'},'2026-09-30','no',''],
  [{entry:'Y',rest:'No hunting',closed:'September 15th through December 1st'},'2026-12-01','no',''],
  [{entry:'Y',rest:'No hunting effective Sept 1, 2026 - Nov 30, 2026'},'2026-10-01','no',''],
  [{entry:'Y',rest:'Waterfowl closed area',closed:'No hunting from first day of waterfowl season to first Sat. in December'},'2026-10-15','restricted',TL],
  [{entry:'N',rest:RF,closed:'Sep 1 - Nov 30'},'2026-07-01','no','No hunting here. No public entry.'],
  [{entry:'L',rest:'Year-round no entry wildlife refuge',closed:'Jan 1 - Dec 31'},'2026-07-01','no','No hunting here. No public entry.'],
  // PR 31 review 5: an all-year CLOSED range is no window; years end a dated ban; a refuge borrows only a ban's range.
  [{entry:'Y',rest:'No hunting during the waterfowl season',closed:'Jan 1 - Dec 31'},'2026-07-01','restricted',TL],
  [{entry:'Y',rest:'No hunting on Sundays',closed:'Jan 1 - Dec 31'},'2026-07-01','restricted',GEN],
  [{entry:'Y',rest:'No hunting effective Sept 1, 2026 - Nov 30, 2026'},'2027-10-01','restricted',''],
  [{entry:'Y',rest:'No hunting 9/1/2026 through 11/30/2026'},'2027-10-01','restricted',''],
  [{entry:'Y',rest:'No hunting 9/1/2026 through 11/30/2026'},'2026-10-01','no',''],
  [{entry:'Y',rest:'Wildlife refuge. Closed to vehicles Sept 1 - Nov 30'},'2026-12-03','no',''],
  [{entry:'Y',rest:'Wildlife refuge. Closed to vehicles Sept 1 - Nov 30'},'2026-10-01','no','']]){
  FAKE=d;t('window '+d+' '+JSON.stringify(q)+' '+closedState(q),closedState(q)===k);if(lead)t('window lead '+d+' '+closedLead(q),closedLead(q)===lead);
  t('window never open '+d,!/open/i.test(closedLead(q))&&!/open to hunting/i.test(dnrCard({name:'X',ease:'1111',adm:'WM',tt:1},closedState(q))));
  t('window explicit today '+d,closedState(q,d)===k)}
FAKE='2026-07-15';
t('mbc2b no firearms lead not on timed bans',!closedLead({entry:'Y',rest:'Discharge of firearms prohibited Sept 1 - Nov 30'}).includes('no firearms'));
t('havenwoods not restricted',!/Restricted area/.test(closedCard({entry:'Y',rest:HW})));
t('firearm-only limited entry',closedCard({entry:'L',rest:'Discharge of firearms prohibited'}).includes(GL+' Limited entry.'));
const worst=qs=>qs.reduce((cz,q)=>{const k=closedState(q);return CZ_RANK[k]>CZ_RANK[cz]?k:cz},'');
t('worst',worst([{entry:'L',rest:'x'},{entry:'N'}])==='no'&&worst([{entry:'Y',rest:'hunting by permit'},{entry:'L'}])==='restricted'&&worst([])==='');
const OPEN=/open to hunting|lists this parcel open/i,dn=(e,cz)=>dnrCard({name:'Black River SF',ease:e,adm:'NF',tt:1},cz);
t('dnr N',dn('1111',worst([{entry:'N'}])).includes('<span class="no">No hunting here: closed area (see above).</span>')&&!OPEN.test(dn('1111','no'))&&dn('1111','no').includes('lc stop'));
t('dnr Y closed',dn('1111',worst([{entry:'Y',rest:'Closed to hunting and trapping'}])).includes('No hunting here: closed area (see above).'));
t('dnr restricted',dn('1111','restricted').includes('<span class="no">Hunting restricted here: see the rules above.</span>')&&!OPEN.test(dn('1111','restricted')));
t('dnr other',!OPEN.test(dn('1111','other'))&&dn('1111','other').includes('lc stop'));
t('dnr unk',!OPEN.test(dn('9999',''))&&!OPEN.test(dn('9999','no'))&&!OPEN.test(dn(null,'restricted'))&&dn('9999','').includes('Hunting rules unknown'));
t('dnr open',OPEN.test(dn('1111',''))&&OPEN.test(dn('1111',undefined))&&!dn('1111','').includes('lc stop'));
t('dnr no kept',dn('1122','no').includes('No hunting here. DNR lists it open to hiking and fishing only.'));
for(const cz of ['no','restricted','other'])for(const e of ['1111','1112','1211','2111','2112','2211','2212','1122','',null,'abc'])t('never open '+cz+e,!OPEN.test(dn(e,cz))&&!/>Easement open/.test(dn(e,cz)));
t('closed lead',closedCard({entry:'Y',rest:'Closed to hunting and trapping'}).includes('No hunting here. Closed to hunting.')
  &&closedCard({entry:'N'}).includes('No hunting here. No public entry.')&&closedCard({entry:'L',rest:'Hunting by permit'}).includes('Hunting restricted here: check the rules below. Limited entry.')
  &&closedCard({entry:'L',rest:'No vehicles'}).includes('Limited entry. Check the rules'));
// Owner block: removal link on every parcel that goes through ownerOf, never on public owners or right-of-way / water placeholders.
COUNTY='Jackson';const RM='Request name removal';
for(const [pid,k] of [['053DEEDED ROW','row'],['053ROW','row'],['053 RIGHT OF WAY','row'],['053RAILROAD','row'],['053WATER','water'],['053HYDRO','water'],
  ['053UNIDENTIFIED',''],['053010203040','',],['053-0102-0304',''],['',''],[null,''],['ROW','']])t('pid '+pid,pidKind(pid)===k);
for(const cls of ['state','county','fed','cfl'])t('pub '+cls,!ownerHtml('053010203040',cls).includes(RM)&&ownerHtml('053010203040',cls).includes(publicOwner(cls)));
t('pub county name',ownerHtml('053010203040','county').includes('Jackson County'));
for(const pid of ['053DEEDED ROW','053WATER'])t('row '+pid,!ownerHtml(pid,'').includes(RM)&&!ownerHtml(pid,'').includes('Private'));
NAMES.clear();const priv=ownerHtml('053010203040','');
t('private',priv.includes('<p>Private</p>')&&priv.includes(RM)&&priv.includes('parcel%20053010203040'));
for(const cls of ['','mfl-open','mfl-closed','exempt'])t('private cls '+cls,ownerHtml('053010203040',cls).includes(RM));
t('unidentified',ownerHtml('053UNIDENTIFIED','').includes(RM));
NAMES.set('053',{'053010203040':['A B']});const named=ownerHtml('053010203040','');
t('named',named.includes('<p>A B</p>')&&named.replace('A B','Private')===priv&&ownerHtml('053999','')===priv.split('053010203040').join('053999'));
t('outside',outsideHtml('Monroe').includes("No land data for Monroe County yet. Check the DNR's maps.")&&outsideHtml('').includes("No land data here. Check the DNR's maps.")&&!/No public land|Private|pilot/.test(outsideHtml('Monroe')+outsideHtml('')));
// countyAt (QA MB1 repro points): inside Jackson / Juneau / Trempealeau / Dane, and Lake Michigan.
for(const [la,ln,n] of [[44.3,-90.85,'Jackson'],[44.3565,-90.6547,'Jackson'],[44.2133,-90.6182,'Jackson'],[44.06,-90.15,'Juneau'],[44.30,-91.40,'Trempealeau'],
  [43.07,-89.4,'Dane'],[43.0,-87.0,'']])t('county '+la+','+ln,countyAt(la,ln)===n);
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mb12.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]", f"map page: mb12 closed-area / owner / county tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")

# mb13 (QA MB4): below PZ a tap within EDGE_KM of a covered county's border gets "Zoom in closer", not "Outside the pilot"
# (the ~100 m simplified border misses taps just inside the Jackson/Monroe line).
check("&&!(map.getZoom()<PZ&&coverKm(lat,lng)<=EDGE_KM)){" in _lh and "const EDGE_KM=.3;" in mp_src,
      "map page: below PZ a tap near a covered county's border reads 'Zoom in closer', not 'Outside the pilot' (QA MB4)")
if node:
    _c0, _c1 = mp_src.index("const ARCS="), mp_src.index("// Area line (AREALINE")
    _js = (re.search(r"const COUNTIES=\{.*?\};", mp).group(0) + "\n" + mp_src[_c0:_c1] + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
t('no cover',coverKm(44.14970,-90.92153)===Infinity);
COVER=new Set(['Jackson']);
// QA MB4 repro points on the Jackson/Monroe line (inside Jackson, read Outside at z9.5).
for(const [la,ln] of [[44.14970,-90.92153],[44.12915,-90.97360]])t('edge '+la+','+ln,coverKm(la,ln)<=EDGE_KM);
// Well inside Jackson (the county test handles those) and well outside: never near the edge.
for(const [la,ln] of [[44.3,-90.85],[44.30,-91.40],[44.06,-90.15],[44.24,-90.25],[44.55,-91.39],[43.07,-89.4]])t('far '+la+','+ln,coverKm(la,ln)>1);
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mb13.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]", f"map page: mb13 county-edge tests failed (QA MB4): {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")

# QA MB-H1: the WI outline (WIMAP) is simplified to ~1 km, so a tap ~400 m inside the Montreal River border at Hurley
# (Iron) read "outside Wisconsin" with no hours or land. Both maps count a spot as in Wisconsin when it is in the outline
# or in a county (~100 m borders; the land map also when a parcel is under the tap), and the area / zone stay right there.
_sh = mp_src[mp_src.index("function show(lat,lng,why){"):mp_src.index("// ---- Land at a tapped spot")]
check("if(!inState(lat,lng))" in _sh and "inLand(" not in _sh,
      "map page: show() must use inState (outline, county or parcel), not the ~1 km outline alone (QA MB-H1)")
_tp = (ROOT / "src" / "template.html").read_text(encoding="utf-8")
_mr = _tp[_tp.index("function mapResult(){"):]
_mr = _mr[:_mr.index("\n}\n")]
check("if(!inStateW(lat,lon))" in _mr and "inLand(" not in _mr
      and re.search(r"const inStateW=\(lat,lon\)=>inLand\(lat,lon\)\|\|!!countyAt\(lat,lon\)", _tp),
      "home page: mapResult() must use inStateW (outline or county), not the ~1 km outline alone (QA MB-H1)")
if node:
    _c0, _c1 = mp_src.index("const ARCS="), mp_src.index("// Area line (AREALINE")
    _js = (re.search(r"const WIMAP=.*?;\n", mp).group(0) + re.search(r"const AREALINE=.*?;\n", mp).group(0)
           + re.search(r"const COUNTIES=\{.*?\};", mp).group(0) + "\n" + shared + "\n" + mp_src[_c0:_c1] + "\n"
           + (_ist.group(0) if (_ist := re.search(r"\nconst parcelUnder=.*?\nfunction inState\(lat,lng\)\{.*?\n", mp_src, re.S))
              else "const inState=()=>false;\n"))
    _js = "let map=null;const PZ=10;\n" + _js + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// Hurley (Iron), ~400 m inside the Montreal River: outside the 1 km outline, inside Iron County; Northern Area, Zone D.
const H=[46.43884,-90.17660];
t('hurley outline is the cause',!inLand(H[0],-H[1]));
t('hurley in state',inState(H[0],H[1]));
t('hurley county',countyAt(H[0],H[1])==='Iron');
t('hurley area/zone',inNorth(H[0],-H[1])&&zoneFor(-H[1])==='D');
// Still outside: Michigan across the river, Lake Superior, Iowa, Minnesota.
for(const [la,ln] of [[46.50,-90.10],[47.0,-90.0],[42.9,-91.3],[45.0,-93.2]])t('outside '+la+','+ln,!inState(la,ln));
// Ordinary inland spots stay inside.
for(const [la,ln] of [[44.3,-90.85],[43.07,-89.4],[45.9,-89.25]])t('inside '+la+','+ln,inState(la,ln));
console.log(JSON.stringify(r));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mbh1.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]", f"map page: MB-H1 in-Wisconsin tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")

# mb13: the closed-area layer is clipped to the built county (+ CLIP_PAD) before tiling, so its hatch doesn't draw where a
# tap says "Outside the pilot" (Meadow Valley, Buffalo River trail). Pieces GEOS drops but that touch the county stay whole.
_md = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
check("closed" in map_data.CLIP and 0.002 <= map_data.CLIP_PAD <= 0.006
      and "clip(name, layers[name], work, rings, others)" in _md and _md.index("for name in CLIP:") < _md.index('run(["tippecanoe", "-o", str(land_mb)'),
      "map_data.py: clip the closed / restricted areas to the county (CLIP, CLIP_PAD ~300-450 m) before tiling")
_jr = map_data.county_rings("Jackson")
_wkt = map_data.county_wkt(_jr)
check(len(_jr) >= 1 and all(r[0] == r[-1] and len(r) > 10 for r in _jr) and _wkt.startswith("MULTIPOLYGON(((") and _wkt.endswith(")))"),
      "map_data.county_rings / county_wkt: Jackson's outline as closed rings / a MULTIPOLYGON")
_sq = lambda lat, lng, d=0.01: {"type": "Polygon", "coordinates": [[[lng - d, lat - d], [lng + d, lat - d], [lng + d, lat + d], [lng - d, lat + d], [lng - d, lat - d]]]}
check(map_data.touches(_sq(44.3, -90.85), _jr) and not map_data.touches(_sq(44.24, -90.25), _jr)
      and not map_data.touches(_sq(44.55, -91.39), _jr) and not map_data.touches(None, _jr),
      "map_data.touches: a closed area inside Jackson touches it; Meadow Valley (44.24,-90.25) and the Buffalo River trail (44.55,-91.39) don't")
try:
    map_data.county_rings("Nowhere")
    check(False, "map_data.county_rings must fail for an unknown county")
except map_data.Fail:
    pass

# m45 (owner, Dec 2): county names on the mini map from 2x (as many as fit, each narrower than its county) and at 4x with
# the county lines; none at 1x. Priority: forced labels, tier 1 cities, county names, county seats, tier 3 (from 4x seats
# before county names, m46). County names are
# 10 px letter-spaced capitals in --mute (>= 4.5:1 on the card and on the Northern tint in day / dark / night). The node
# test paints the real mapPaint at 300 px (a 390 px phone) over a grid of views and checks that no two labels overlap, no
# county name covers a drawn town dot, there are none at 1x and some at 2x / 4x, and prints how many show.
check(".minimap text.cn{font-weight:500;letter-spacing:.08em}" in html and "COUNTIES.c[~i][0].toUpperCase(),w=mapTW(t,2,fam)+4" in _mj
      and "font-size:${f(10*k)}px;letter-spacing:${f(.8*k)}px" in _mj and "c.push([mz>=3.95?2.5:1.5," in _mj and "inCo(co,r,w)" in _mj
      and "[0,2,4,8][p[4]]" in _mj, "m45/m46: county names from 2x, inside their county, priority 1.5 (under 4x) / 2.5 (from 4x, after county seats), 10 px capitals")
_root = re.search(r":root\{([^}]*)\}", html).group(1)
_hx = lambda h: h if len(h) == 7 else "#" + "".join(c * 2 for c in h[1:])
_ld = {k: (_hx(a), _hx(b)) for k, a, b in re.findall(r"--(\w+):light-dark\((#[0-9a-f]{3}(?:[0-9a-f]{3})?),(#[0-9a-f]{3}(?:[0-9a-f]{3})?)\)", _root)}
_blz = re.search(r"--blaze:(#[0-9a-f]{6})", _root).group(1)
def _mix(a, b, t):  # color a over b at opacity t
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * t + int(b[i:i + 2], 16) * (1 - t)):02x}" for i in (1, 3, 5))
_themes = [("day", _ld["mute"][0], _ld["card"][0], _ld["ink"][0], _blz), ("dark", _ld["mute"][1], _ld["card"][1], _ld["ink"][1], _blz)]
if nm:
    # Night: --mute is 4.1:1 on the Northern tint, so county names use --ink there.
    check(".night .minimap text.cn{fill:var(--ink)}" in html, "m45: night county names must use --ink (--mute is under 4.5:1 on the Northern tint)")
    _themes.append(("night", tok["ink"], tok["card"], tok["ink"], tok["blaze"]))
for _th, _mu, _cd, _ik, _bz in _themes:
    for _bg, _what in ((_cd, "card"), (_mix(_bz, _cd, .13), "Northern tint")):
        check(ratio(_mu, _bg) >= 4.5, f"m45 county names ({_th}): text on the {_what} is {ratio(_mu, _bg):.2f}:1, under 4.5")
    _hb = _mix(_ik, _cd, .92)
    check(ratio(_cd, _hb) >= 4.5, f"m45 wheel hint ({_th}): --card text on --ink at 92% is {ratio(_cd, _hb):.2f}:1, under 4.5")
_mp = re.search(r"\nconst MX=.*?\nfunction mapPaint\(\)\{.*?\n\}\n", html, re.S)
_pl = re.search(r"const PLACES=\[.*?\];", html)
check(bool(_mp and _pl and _com), "m45: mapPaint / PLACES / COUNTIES not found for the county-name test")
if node and _mp and _pl and _com:
    _js = _pl.group(0) + "\n" + _com.group(0) + "\n" + r"""
const W=300,A={setAttribute(){}},ov={innerHTML:''},cl={a:{},getAttribute(n){return this.a[n]},setAttribute(n,v){this.a[n]=v}},zls={innerHTML:''};
const svg={setAttribute(){},querySelector:q=>q==='.cl'?cl:q==='.zls'?zls:ov};
const els={mapsvg:{getBoundingClientRect:()=>({width:W}),querySelector:()=>svg,classList:{toggle(){}}},mapzi:A,mapzo:A,mapza:A,mapzl:{}};
const $=id=>els[id],getComputedStyle=()=>({fontFamily:'x'}),requestAnimationFrame=f=>0;
const cw=(t,px)=>[...t].reduce((s,c)=>s+(c===' '?.25:/[A-Z]/.test(c)?.62:/[.,']/.test(c)?.25:.5)*px,0);
const document={createElement:()=>({getContext:()=>({font:'',measureText(t){return{width:cw(t,+/(\d+)px/.exec(this.font)[1])}}})})};
const esc=s=>String(s),inLand=()=>true,zoneFor=()=>'C',zone='C';
const nearest=(lat,lon)=>{let b=0,d=1e9;PLACES.forEach((p,i)=>{const e=(p[2]-lat)**2+(p[3]-lon)**2;if(e<d){d=e;b=i}});return b};
""" + _mp.group(0) + r"""
const bad=[],cnt={1:[],2:[],4:[],8:[]},t1=[];
const box=(cls,x,y,t,k,x0,y0)=>{const X=(x-x0)/k,Y=(y-y0)/k;if(cls==='cn'){const w=cw(t,10)+.8*t.length;return[X-w/2,Y-12,w,16]}
  const w=cw(t,12);return cls.includes('ts')?[X,Y-12,w,16]:cls.includes('te')?[X-w,Y-12,w,16]:[X-w/2,Y-12,w,16]};
const ob=(a,b)=>a[0]<b[0]+b[2]-.01&&b[0]<a[0]+a[2]-.01&&a[1]<b[1]+b[3]-.01&&b[1]<a[1]+a[3]-.01;
for(const z of[1,2,4,8])for(let gx=0;gx<=8;gx++)for(let gy=0;gy<=8;gy++)for(const pr of[null,'c']){
  mz=z;mcx=MW*gx/8;mcy=MH*gy/8;mapClamp();probe=pr&&[47.15-mcy/40,92.95-mcx/28.4];spotPt=null;mapPaint();
  const k=MW/W/mz,x0=mcx-MW/mz/2,y0=mcy-MH/mz/2,h=ov.innerHTML,L=[],D=[];
  for(const m of h.matchAll(/<text class="(cn|tn[^"]*)" x="([-\d.]+)" y="([-\d.]+)"[^>]*>([^<]*)<\/text>/g))L.push([m[1],box(m[1],+m[2],+m[3],m[4],k,x0,y0),m[4]]);
  for(const m of h.matchAll(/<circle class="td[^"]*" cx="([-\d.]+)" cy="([-\d.]+)" r="([-\d.]+)"/g)){const X=(m[1]-x0)/k,Y=(m[2]-y0)/k,r=m[3]/k;D.push([X-r,Y-r,2*r,2*r])}
  for(let i=0;i<L.length;i++)for(let j=i+1;j<L.length;j++)if(ob(L[i][1],L[j][1]))bad.push(`overlap ${z}x: ${L[i][2]} / ${L[j][2]}`);
  for(const l of L)if(l[0]==='cn'&&D.some(d=>ob(l[1],d)))bad.push(`dot under ${l[2]} at ${z}x`);
  if(L.length>25)bad.push(`over 25 labels at ${z}x`);
  if(!pr){cnt[z].push(L.filter(l=>l[0]==='cn').length);if(z===2)t1.push(L.filter(l=>l[0].includes('t1')).length)}}
const av=a=>a.reduce((s,v)=>s+v,0)/a.length;
if(cnt[1].some(v=>v))bad.push('county names at 1x');if(!(av(cnt[2])>=3))bad.push('too few county names at 2x: '+av(cnt[2]));if(!(av(cnt[4])>=2))bad.push('too few at 4x: '+av(cnt[4]));
console.log(JSON.stringify({bad:[...new Set(bad)].slice(0,10),avg:[2,4,8].map(z=>[z,+av(cnt[z]).toFixed(1),Math.min(...cnt[z]),Math.max(...cnt[z])]),t1:+av(t1).toFixed(1)}));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "cn.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        try:
            _r = json.loads(rr.stdout.strip().splitlines()[-1])
        except Exception:
            _r = None
        check(rr.returncode == 0 and _r is not None and _r["bad"] == [], f"m45 county names: {rr.stdout.strip()[:500]} {rr.stderr.strip()[:400]}")
        if _r:
            print("m45 county names at 300 px ([zoom, avg, min, max] per view):", _r["avg"], "; tier 1 labels at 2x avg", _r["t1"])

# m45 (owner, Dec 2): mouse wheel. A plain wheel zooms the mini map only while it's active (clicked / tapped / focused, until
# the pointer leaves, a click lands outside, or the page scrolls); inactive it scrolls the page and shows a Ctrl / ⌘ hint
# (at most every 4 s, aria-hidden, announced once per session). Ctrl/⌘ always zooms. Limits pass a plain wheel through.
_mw = re.search(r"\nconst mapWheelZ=.*?\n.*?\n", html)
_ma = re.search(r"\nconst mapActNext=.*?\n", html)
_mh = re.search(r"\nconst mapHintText=.*?\n", html)
check(bool(_mw and _ma and _mh), "m45: mapWheelZ / mapActNext / mapHintText not found")
check("document.addEventListener('pointerdown',e=>{MA.on=mapActNext(MA.on,'down',$('mapsvg').parentNode.contains(e.target))},true)" in html
      and "$('mapsvg').addEventListener('focus',()=>{MA.on=mapActNext(MA.on,'focus')})" in html
      and "addEventListener('pointerleave',e=>{if(e.pointerType!=='touch')MA.on=mapActNext(MA.on,'leave')})" in html
      and "addEventListener('scroll',()=>{MA.on=mapActNext(MA.on,'scroll')},{passive:true})" in html
      and "if(ctrl)e.preventDefault();if(!z){if(!ctrl&&!MA.on)mapHint();return}" in html
      and "if(now-MA.hint<4e3)return" in html and "setAttribute('aria-hidden','true')" in html and "sessionStorage.getItem('wiWheelHint')" in html
      and "setTimeout(()=>h.classList.remove('on'),1500)" in html and ".mwhint{" in html and "pointer-events:none" in html.split(".mwhint{")[1][:400],
      "m45 wheel wiring: active on pointerdown inside / focus, off on leave / outside click / scroll; hint 1.5 s, every 4 s at most, aria-hidden, once-per-session announcement")
if node and _mw and _ma and _mh:
    _js = "const MZMAX=16;" + _mw.group(0) + _ma.group(0) + _mh.group(0) + r"""
const bad=[],t=(c,m)=>{if(!c)bad.push(m)},near=(a,b)=>Math.abs(a-b)<1e-6;
for(const dy of[-100,-3,3,100])for(const z of[1,4,16])t(mapWheelZ(dy,0,false,false,z)===0,'inactive wheel must scroll the page '+dy+' '+z);
t(near(mapWheelZ(-100,0,false,true,1),1.25),'one notch in = 1.25x');t(near(mapWheelZ(100,0,false,true,4),3.2),'one notch out = /1.25');
t(mapWheelZ(100,0,false,true,1)===0,'zoom out at 1x passes through');t(mapWheelZ(-100,0,false,true,16)===0,'zoom in at 16x passes through');
t(near(mapWheelZ(100,0,false,true,16),12.8),'zoom out from 16x');t(mapWheelZ(-1e4,0,false,true,12)===16,'kept to 16x');t(mapWheelZ(1e4,0,false,true,1.5)===1,'kept to 1x');
t(near(mapWheelZ(-3,1,false,true,2),2*1.25**.99),'line mode x33');const tp=mapWheelZ(-4,0,false,true,2);t(tp>2&&tp<2.05,'trackpad deltas scale smoothly');
t(mapWheelZ(-100,0,true,false,1)>1,'ctrl-wheel zooms an inactive map');t(mapWheelZ(-10,0,true,false,2)>2,'pinch (ctrl, small delta) zooms');
t(mapActNext(false,'down',true)===true,'click on the map activates');t(mapActNext(true,'down',false)===false,'click outside deactivates');
t(mapActNext(false,'focus')===true,'keyboard focus activates');t(mapActNext(true,'leave')===false,'pointer leaving deactivates');
t(mapActNext(true,'scroll')===false,'page scroll deactivates');t(mapActNext(true,'other')===true&&mapActNext(false,'other')===false,'other events keep the state');
t(/^Hold Ctrl and scroll/.test(mapHintText(false))&&/click the map/.test(mapHintText(false)),'hint leads with Ctrl');t(/^Hold ⌘ and scroll/.test(mapHintText(true)),'Mac hint leads with ⌘');
console.log(JSON.stringify(bad));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "wh.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]", f"m45 wheel logic: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")
check("Hold ${mac?'⌘':'Ctrl'} and scroll to zoom the map (or click the map first)" in html, "m45: the wheel hint must lead with Ctrl (⌘ on a Mac)")

# m46 (QA run 9): county names were drawn outside their county (RACINE in Milwaukee County and DOOR on Green Bay at 2x /
# 3x; RUSK, PIERCE, ONEIDA, SHAWANO, TAYLOR, JACKSON, IOWA at 320 px) because only the centered spot's bounding-box width
# was checked. Now every spot is point-in-polygon tested (inCo) and from 4x county seats come before county names. The
# node test paints at 300 px and 200 px widths, 2x / 3x / 4x / 8x, over a 9 x 9 grid of views with and without a
# cross-hair, and checks (with its own point-in-polygon) that each drawn name's ink box (corners and centre, 1 px inset)
# is inside its county, and at 4x / 8x that no county-seat dot is left unlabeled when one of its label spots was free of
# everything placed before seats (bounds, zone strip, scale bar, cross-hair, tier 1-2 and forced labels).
if node and _mp and _pl and _com:
    _js = _pl.group(0) + "\n" + _com.group(0) + "\n" + r"""
let W=300;const A={setAttribute(){}},ov={innerHTML:''},cl={a:{},getAttribute(n){return this.a[n]},setAttribute(n,v){this.a[n]=v}},zls={innerHTML:''};
const svg={setAttribute(){},querySelector:q=>q==='.cl'?cl:q==='.zls'?zls:ov};
const els={mapsvg:{getBoundingClientRect:()=>({width:W}),querySelector:()=>svg,classList:{toggle(){}}},mapzi:A,mapzo:A,mapza:A,mapzl:{}};
const $=id=>els[id],getComputedStyle=()=>({fontFamily:'x'}),requestAnimationFrame=f=>0;
const cw=(t,px)=>[...t].reduce((s,c)=>s+(c===' '?.25:/[A-Z]/.test(c)?.62:/[.,']/.test(c)?.25:.5)*px,0);
const document={createElement:()=>({getContext:()=>({font:'',measureText(t){return{width:cw(t,+/(\d+)px/.exec(this.font)[1])}}})})};
const esc=s=>String(s),inLand=()=>true,zoneFor=()=>'C',zone='C';
const nearest=(lat,lon)=>{let b=0,d=1e9;PLACES.forEach((p,i)=>{const e=(p[2]-lat)**2+(p[3]-lon)**2;if(e<d){d=e;b=i}});return b};
""" + _mp.group(0) + r"""
// Independent decode + point-in-polygon (ring points are [-lon, lat]; pip takes lon in degrees W).
const Ad=COUNTIES.a.map(a=>{let x=a[0],y=a[1];const p=[[x/1e3,y/1e3]];for(let i=2;i<a.length;i+=2){x+=a[i];y+=a[i+1];p.push([x/1e3,y/1e3])}return p});
const RG={};COUNTIES.c.forEach(([n,rings])=>{RG[n.toUpperCase()]=rings.map(r=>r.flatMap((i,j)=>{const s=i<0?[...Ad[~i]].reverse():Ad[i];return j?s.slice(1):s}))});
const pip=(R,lon,lat)=>{let c=false;for(const P of R)for(let i=0,j=P.length-1;i<P.length;j=i++){const ax=-P[i][0],ay=P[i][1],bx=-P[j][0],by=P[j][1];
  if((ay>lat)!==(by>lat)&&lon<(bx-ax)*(lat-ay)/(by-ay)+ax)c=!c}return c};
const bad=[],out=[],seat=[];let n=0;
// obF: overlap or within 0.05 px (a seat spot counts as free only if clearly free; Whitehall's label sits 15.99 px over
// Black River Falls at 4x / 200 px, a 0.01 px overlap the page rightly treats as a hit).
const obF=(a,b)=>a[0]<b[0]+b[2]+.05&&b[0]<a[0]+a[2]+.05&&a[1]<b[1]+b[3]+.05&&b[1]<a[1]+a[3]+.05;
for(const w of[300,200])for(const z of[2,3,4,8])for(let gx=0;gx<=8;gx++)for(let gy=0;gy<=8;gy++)for(const pr of[null,'c']){
  W=w;mz=z;mcx=MW*gx/8;mcy=MH*gy/8;mapClamp();probe=pr&&[47.15-mcy/40,92.95-mcx/28.4];spotPt=null;mapPaint();
  const k=MW/W/mz,x0=mcx-MW/mz/2,y0=mcy-MH/mz/2,Hp=W*MH/MW,h=ov.innerHTML,L=[];
  for(const m of h.matchAll(/<text class="(cn|tn[^"]*)" x="([-\d.]+)" y="([-\d.]+)"[^>]*>([^<]*)<\/text>/g)){
    const X=(m[2]-x0)/k,Y=(m[3]-y0)/k,t=m[4];
    if(m[1]==='cn'){n++;const tw=cw(t,10)+.8*t.length,R=RG[t];if(!R){bad.push('unknown county '+t);continue}
      for(const[px,py]of[[X-tw/2+1,Y-6],[X+tw/2-1,Y-6],[X-tw/2+1,Y-1],[X+tw/2-1,Y-1],[X,Y-3.5]]){
        const lon=92.95-(x0+px*k)/28.4,lat=47.15-(y0+py*k)/40;if(!pip(R,lon,lat)){out.push(`${t} outside its county at ${z}x, ${w} px`);break}}}
    else{const tw=cw(t,12)+4,c=m[1];L.push([c.includes('ts')?[X-2,Y-12,tw,16]:c.includes('te')?[X-tw+2,Y-12,tw,16]:[X-tw/2,Y-12,tw,16],t])}}
  if(z<4||h.split('<text').length-1>=25)continue;
  const ip=pr?nearest(probe[0],probe[1]):-1,blk=[[0,Hp-20,W,20],[4,0,112,30]];if(pr)blk.push([W/2-14,Hp/2-14,28,28]);
  for(const[b,t]of L){const q=PLACES.find(p=>p[0]===t);if(!q||q[4]<3||PLACES.indexOf(q)===ip)blk.push(b)}
  for(const m of h.matchAll(/<circle class="td" cx="([-\d.]+)" cy="([-\d.]+)" r="([-\d.]+)"/g)){
    if(Math.abs(m[3]/k-2.5)>.01)continue;const X=(m[1]-x0)/k,Y=(m[2]-y0)/k,
      q=PLACES.find(p=>p[4]===2&&Math.abs(MX(p[3])-m[1])<.01&&Math.abs(MY(p[2])-m[2])<.01);if(!q||L.some(l=>l[1]===q[0]))continue;
    const tw=cw(q[0],12)+4;
    const fr=[[X+3,Y-8],[X-3-tw,Y-8],[X-tw/2,Y-22]].find(r=>{const b=[r[0],r[1],tw,16];return b[0]>=2.05&&b[1]>=.05&&b[0]+tw<=W-2.05&&b[1]+16<=Hp-.05&&!blk.some(o=>obF(b,o))});
    if(fr)seat.push(`${q[0]} unlabeled at ${z}x, ${w} px (view ${gx},${gy}${pr?' +cross-hair':''}; free spot ${fr.map(v=>v.toFixed(1))}; labels ${L.map(l=>l[1]+' '+l[0].map(v=>v.toFixed(1))).join(' | ')}; names ${[...h.matchAll(/class="cn" x="([-\d.]+)" y="([-\d.]+)"[^>]*>([^<]*)</g)].map(m=>m[3]+' '+((m[1]-x0)/k).toFixed(1)+','+((m[2]-y0)/k).toFixed(1)).join(' | ')})`)}}
if(!n)bad.push('no county names drawn');
console.log(JSON.stringify({bad:[...bad,...new Set(out),...new Set(seat)].slice(0,12),names:n}));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "cn46.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        try:
            _r = json.loads(rr.stdout.strip().splitlines()[-1])
        except Exception:
            _r = None
        check(rr.returncode == 0 and _r is not None and _r["bad"] == [], f"m46 county names inside their county / seats first at 4x: {rr.stdout.strip()[:2000]} {rr.stderr.strip()[:400]}")
        if _r:
            print("m46 county names checked inside their county:", _r["names"])

# mb16: ownership lines + owner labels. Touching tax parcels with the same normalized owner name merge into one property
# shape; removed / decoy / blank / redacted / disagreeing / public / placeholder parcels never merge and never get a label
# point; the layer exists only with a verified names file; tiles carry no names (shapes: o only; label points: p only).
# Synthetic fixture: a 3x2 grid of 1x1 squares, FAKE IDs and names only.
_osq = lambda x, y: {"type": "Polygon", "coordinates": [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]}
_ofx = [("053F01", None, ["SMITH JOHN"], (0, 0)), ("053F02", None, ["Smith,  John"], (1, 0)),  # same owner, normalized
        ("053F03", None, ["SMITH JOHN"], (2, 0)),           # removal list (same owner): never merged, no label
        ("053F04", None, ["NOT AVAILABLE"], (0, 1)),        # redacted
        ("053F05", "county", ["JACKSON COUNTY"], (1, 1)),   # public class
        ("053DEEDED ROW", None, ["SMITH JOHN"], (2, 1)),    # placeholder ID
        ("053F07", None, ["BROWN B"], (5, 5)), ("053F07", None, ["GREEN G"], (5, 5)),   # rows disagree
        ("053F08", "mfl-open", ["SMITH JOHN"], (9, 9)),     # same owner, not touching: its own shape
        # PL1: public land merges by tax-roll class (state / county / fed / cfl) and county only, never by name.
        ("053P1", "state", ["STATE OF WISCONSIN"], (0, 3)), ("053P2", "state", ["STATE OF WIS DNR"], (1, 3)),   # one shape
        ("053P3", "county", ["JACKSON COUNTY"], (2, 3)),    # touches P2, other class: county group (with F05)
        ("053P4", "exempt", ["ST MARY CHURCH"], (3, 3)),    # exempt: never merged, no label
        ("053P5", "state", ["STATE OF WISCONSIN"], (5, 3)),  # on the removal list: still merges by class (state group)
        ("053STATE FOREST", "state", ["STATE OF WISCONSIN"], (7, 3))]   # placeholder ID: never merged
_orows = [(p, map_data.owner(*(o + [""])[:2]) if o else None) for p, _, o, _ in _ofx]
_osupp = _s([("053F03", "JACKSON"), ("053P5", "JACKSON")])
_onames = map_data.plan(_orows, "JACKSON", _osupp, True)[0]
_opar = [(p, c) for p, c, _, _ in _ofx]
_og, _ost = map_data.ownership_groups(_opar, _onames, map_data.hidden_ids(_osupp, "JACKSON"), "053")
_merge = {tuple(sorted({_opar[i][0] for i in ix})) for m, ix in _og if m is True}
_pubg = {m + ":" + ",".join(sorted({_opar[i][0] for i in ix})) for m, ix in _og if m == "public"}
check(_merge == {("053F01", "053F02", "053F08")} and _ost["private"] == 4 and _ost["public"] == 1 and _ost["placeholder"] == 2
      and _ost["pub"] == 5 and _ost["pubmulti"] == 2 and _ost["exempt"] == 1 and _ost["phid"] == 2,
      f"map_data.ownership_groups: only named, unremoved, private-class parcels with the same normalized owner merge: {_merge} {_ost}")
check(_pubg == {"public:053F05,053P3", "public:053P1,053P2,053P5"}
      and sorted(map_data.public_key(_opar[ix[0]][0], _opar[ix[0]][1], "053") for m, ix in _og if m == "public") == [("county", "053"), ("state", "053")],
      f"map_data.ownership_groups: public parcels merge by class and county only (a removed state parcel too; two classes "
      f"never share a group; public never with private): {_pubg}")
check(all(not m and len(ix) == 1 for m, ix in _og if any(_opar[i][0] in ("053F03", "053F04", "053DEEDED ROW", "053F07", "053P4", "053STATE FOREST") for i in ix)),
      "map_data.ownership_groups: removed / decoy, redacted, exempt, placeholder and disagreeing parcels are never merged")
check(map_data.public_key("053X", "exempt", "053") is None and map_data.public_key("053WATER", "state", "053") is None
      and map_data.public_key("", "state", "053") is None and map_data.public_key("053X1", "mfl-open", "053") is None
      and map_data.public_key("053X1", "cfl", "053") == ("cfl", "053") and map_data.public_key("081X1", "cfl", "053") is None
      and map_data.public_key("053X1", "cfl", None) is None,
      "map_data.public_key: only state / county / fed / cfl parcels of the built county with a real ID get a public merge key")
_og81 = map_data.ownership_groups(_opar, _onames, map_data.hidden_ids(_osupp, "JACKSON"), "081")[0]
_og0 = map_data.ownership_groups(_opar, _onames, map_data.hidden_ids(_osupp, "JACKSON"))[0]
check(not any(m == "public" for m, _ in _og81) and not any(m == "public" for m, _ in _og0),
      "map_data.ownership_groups: no public group for parcels outside the built county, or without a county")
try:
    map_data.verify_ownership(_og, _opar, _orows, "JACKSON", _osupp, "053")
except map_data.Fail as e:
    check(False, f"map_data.verify_ownership: the real grouping must pass: {e}")


def _ovf(groups, supp=_osupp, fips="053"):
    try:
        map_data.verify_ownership(groups, _opar, _orows, "JACKSON", supp, fips)
        return None
    except map_data.Fail as e:
        check(not re.search(r"F0\d|SMITH|BROWN|GREEN|DEEDED", str(e)), "map_data.verify_ownership: Fail messages must not quote IDs or names")
        return str(e)


_ix = {p: i for i, (p, _) in reversed(list(enumerate(_opar)))}
for _bad, _why in (([(True, [_ix["053F01"], _ix["053F02"], _ix["053F03"]])], "a removed parcel"),
                   ([(True, [_ix["053F01"], _ix["053F04"]])], "a redacted parcel"),
                   ([(True, [_ix["053F01"], _ix["053F05"]])], "a public parcel"),
                   ([(True, [_ix["053F01"], _ix["053DEEDED ROW"]])], "a placeholder parcel"),
                   ([(True, [_ix["053F01"], 6])], "a parcel whose rows disagree"),
                   ([("public", [_ix["053P1"], _ix["053F01"]])], "a private parcel in a public group"),
                   ([("public", [_ix["053P1"], _ix["053P3"]])], "two public classes in one group"),
                   ([("public", [_ix["053P1"], _ix["053P4"]])], "an exempt parcel in a public group"),
                   ([("public", [_ix["053P1"], _ix["053STATE FOREST"]])], "a placeholder parcel in a public group"),
                   ([("public", [_ix["053P1"]]), ("public", [_ix["053P2"]])], "one public class split over two groups"),
                   ([("maybe", [_ix["053P1"]])], "an unknown group kind")):
    _rest = [(False, [i]) for i in range(len(_opar)) if not any(i in g[1] for g in _bad)]
    check(_ovf(_bad + _rest) is not None, f"map_data.verify_ownership: must fail on a merge group with {_why}")
check(_ovf([(False, [i]) for i in range(len(_opar) - 1)]) is not None and _ovf(_og, None) is not None,
      "map_data.verify_ownership: must fail when a parcel is left out, or with no removal list")
check(_ovf(_og, fips="081") is not None and _ovf(_og, fips=None) is not None,
      "map_data.verify_ownership: a public group must be of the built county (f == fips)")


def _box_run(cmd, quiet=False, timeout=None):
    """Fake ogr2ogr union for the fixture's unit squares: each group's touching squares on one row become one box."""
    src, dst, by = Path(cmd[-1]), Path(cmd[-2]), {}
    check("GROUP BY gid" in cmd[cmd.index("-sql") + 1] and "ST_Union" in cmd[cmd.index("-sql") + 1], "map_data.ownership: union by group number")
    for line in src.read_text(encoding="utf-8").splitlines():
        ft = json.loads(line)
        check(set(ft["properties"]) == {"gid"}, "map_data.ownership: GDAL sees only the group number")
        by.setdefault(ft["properties"]["gid"], []).append(ft["geometry"]["coordinates"][0][0])
    out = []
    for g, corners in by.items():
        boxes = []
        for x, y in sorted(corners, key=lambda c: (c[1], c[0])):
            if boxes and boxes[-1][1] == y and boxes[-1][2] == x:
                boxes[-1][2] = x + 1
            else:
                boxes.append([x, y, x + 1, y + 1])
        polys = [[[[a, b], [c, b], [c, e], [a, e], [a, b]]] for a, b, c, e in boxes]
        out.append(json.dumps({"type": "Feature", "properties": {"gid": g}, "geometry": {"type": "MultiPolygon", "coordinates": polys}}))
    dst.write_text("\n".join(out) + "\n")


# PL2: the fixture's parcels are 1-degree squares (~110 km), so its public label grid would have tens of thousands of
# ~500 m nodes; a 0.25-degree lattice keeps it small and countable here (restored after the names dry run below; the real
# lattice is tested on real-size shapes further down).
_GRID_REAL = (map_data.PUB_GRID_DLON, map_data.PUB_GRID_DLAT)
map_data.PUB_GRID_DLON = map_data.PUB_GRID_DLAT = .25
try:


    def _own_build(fail=False):
        """map_data.build_own on the fixture with GDAL faked (_box_run): 053F01 + 053F02 become one shape, 053F08 stays its own."""
        saved, tmp = map_data.run, Path(_tf.mkdtemp())

        def run(cmd, quiet=False, timeout=None):
            if fail:
                raise map_data.Fail("ogr2ogr failed (exit 1)")
            _box_run(cmd)
        pf = tmp / "parcel.geojson"
        pf.write_text("".join(json.dumps(map_data.feature("parcel", dict({"pid": p}, **({"cls": c} if c else {})), _osq(*xy))) + "\n"
                              for p, c, _, xy in _ofx), encoding="utf-8")
        map_data.run = run
        try:
            return map_data.build_own(pf, _onames, _orows, "JACKSON", _osupp, tmp, fips="053"), pf, tmp
        except map_data.Fail as e:   # the files as written so far are still checked below
            return (tmp / "own.geojson", tmp / "ownpt.geojson", "FAILED: " + str(e)), pf, tmp
        finally:
            map_data.run = saved


    (_osh, _opt, _oline), _opf, _otmp = _own_build()
    check(not _oline.startswith("FAILED"), f"map_data.build_own: the fixture builds: {_oline}")
    for _f in (_osh, _opt):
        if not _f.exists():
            _f.write_text("")
    _shp = [json.loads(x) for x in _osh.read_text(encoding="utf-8").splitlines() if x.strip()]
    _pts = [json.loads(x) for x in _opt.read_text(encoding="utf-8").splitlines() if x.strip()]
    # PL2: public shapes also get label grid points {c, f, g}; owner-name groups never (one-label rule, MB-L1).
    _gpts = [f for f in _pts if "g" in f["properties"]]
    _pts = [f for f in _pts if "g" not in f["properties"]]
    _gn = [map_data.on_grid(f["geometry"]["coordinates"]) for f in _gpts]
    check(len(_gpts) == 44 and all(set(f["properties"]) == {"c", "f", "g", "d"} for f in _gpts)
          and sum(f["properties"]["c"] == "state" for f in _gpts) == 28 and all(_gn)
          and all(map_data.grid_level(*n) == f["properties"]["g"] for n, f in zip(_gn, _gpts))
          and len({(f["properties"]["c"],) + n for n, f in zip(_gn, _gpts)}) == len(_gpts)
          and not {(1.0, 3.5), (5.5, 3.5), (1.5, 1.5), (2.5, 3.5)} & {tuple(f["geometry"]["coordinates"]) for f in _gpts}
          and all(y not in (1, 2, 3, 4) and x not in (0, 2, 3, 5, 6) for x, y in (f["geometry"]["coordinates"] for f in _gpts)),
          f"map_data.ownership: public shapes get label grid points only inside, off their edges and away from their pole, "
          f"each lattice node once with its level g (PL2): {len(_gpts)} {sorted(f['properties']['c'] for f in _gpts)[:3]}")
    check(_oline.count("(44 on public land's label grid)") == 1, f"map_data.build_own: the log counts the label grid points: {_oline}")
    # OL1: every label point carries its room d (whole metres): poles their inscribed radius (the fixture's 1-degree
    # squares: capped at ROOM_MAX_M), grid points a GRID_ROOM_M step.
    check(all(type(f["properties"]["d"]) is int for f in _pts + _gpts) and all(f["properties"]["d"] == map_data.ROOM_MAX_M for f in _pts)
          and all(f["properties"]["d"] in map_data.GRID_ROOM_M for f in _gpts),
          f"map_data.ownership: label points carry their room d (OL1): {sorted({f['properties']['d'] for f in _pts + _gpts})}")
    # OL1 floor mark: exactly one pole per group (its deepest, MB-L1's always-labelled one) carries b = 1; grid points never.
    _tops = [(f["properties"].get("p"), f["properties"].get("c")) for f in _pts if f["properties"].get("b") == 1]
    check(sorted(_tops, key=str) == sorted([("053F01", None), (None, "county"), (None, "state")], key=str)
          and not any("b" in f["properties"] for f in _gpts),
          f"map_data.ownership: one floor point (b = 1) per merge group, none on the grid (OL1): {_tops}")
    # OL1 sanity counts: a grid_room failure is counted and warned (grid points keep GRID_OK_M); label points that can
    # never show (can_show false) are counted, with a warning past half of a county's points. Counts only.
    _saved_gr, _saved_cs = map_data.grid_room, map_data.can_show
    _ow = io.StringIO()
    try:
        map_data.grid_room = lambda *a, **k: 1 / 0
        map_data.can_show = lambda d, lat, top=False: False
        with contextlib.redirect_stdout(_ow):
            (_rsh, _rpt, _rline), _, _ = _own_build()
    finally:
        map_data.grid_room, map_data.can_show = _saved_gr, _saved_cs
    _rg = [json.loads(x)["properties"] for x in _rpt.read_text(encoding="utf-8").splitlines() if x.strip()]
    check("::warning::ownership: public land label grid: 2 land groups' label room not measured (ZeroDivisionError" in _ow.getvalue()
          and "::warning::ownership: 48 of 48 public land label points have too little room to ever show" in _ow.getvalue()
          and "2 public label grid groups without measured room" in _rline and "48 public land label points too small to ever show" in _rline
          and sum(q.get("d") == map_data.GRID_OK_M for q in _rg if "g" in q) == 44
          and not re.search(r"F0\d|SMITH|BROWN", _ow.getvalue() + _rline),
          f"map_data.ownership: grid room failures and points that can't show are counted and warned (OL1): {_ow.getvalue()[-400:]} {_rline[-200:]}")
    # mbC1b-2: these warnings never carry an owner-derived count: removing the fixture's owner group (its points drop)
    # leaves every OL1 warning line the same.
    _saved_on, _saved_su = _onames, _osupp
    _ow2 = io.StringIO()
    try:
        _osupp = _s([("053F03", "JACKSON"), ("053P5", "JACKSON"), ("053F01", "JACKSON"), ("053F02", "JACKSON"), ("053F08", "JACKSON")])
        _onames = map_data.plan(_orows, "JACKSON", _osupp, True)[0]
        map_data.grid_room = lambda *a, **k: 1 / 0
        map_data.can_show = lambda d, lat, top=False: False
        with contextlib.redirect_stdout(_ow2):
            (_, _rpt2, _), _, _ = _own_build()
    finally:
        _onames, _osupp = _saved_on, _saved_su
        map_data.grid_room, map_data.can_show = _saved_gr, _saved_cs
    _owl = lambda t: [re.sub(r"check\.py:\d+", "check.py:N", x) for x in t.splitlines() if "label room not measured" in x or "too little room" in x]
    _rp2 = [json.loads(x)["properties"] for x in _rpt2.read_text(encoding="utf-8").splitlines() if x.strip()]
    check(not any("p" in q for q in _rp2) and len(_owl(_ow.getvalue())) == 2 and _owl(_ow.getvalue()) == _owl(_ow2.getvalue()),
          f"map_data.ownership: the OL1 warnings count public land only, the same with or without owner points (mbC1b-2): "
          f"{_owl(_ow.getvalue())} {_owl(_ow2.getvalue())}")
    # S92 (privacy, mbC1b-2): the ownership log line and the assemble job's totals never change with the removal list.
    # Totals are summed over whichever counties built ownership in a run, so a removal-dependent field would give one
    # county's removal count by subtracting two runs. The fixture plus a one-parcel owner (WHITE) and three in a row
    # (GRAY) is built twice; the second list also removes WHITE (its shape stays, its pole drops), GRAY's middle parcel
    # (one shape becomes three), SMITH's far parcel (its pole drops) and the exempt church (exempt -> Private).
    # Synthetic IDs and names only.
    import inspect
    _OWN_LOG_FIELDS_PIN = ("parcels", "pubpoints", "pubgrid", "pub", "pubmulti", "publoose", "gridfail", "polemove",
                           "poledrop", "polenobudget", "roomfail", "nofit", "exempt", "placeholder")
    _s92_fx = _ofx + [("053F10", None, ["WHITE W"], (4, 0)), ("053F11", None, ["GRAY G"], (6, 0)),
                      ("053F12", None, ["GRAY G"], (7, 0)), ("053F13", None, ["GRAY G"], (8, 0))]
    _s92_rows = [(p, map_data.owner(*(o + [""])[:2]) if o else None) for p, _, o, _ in _s92_fx]
    _s92_base = [("053F03", "JACKSON"), ("053P5", "JACKSON")]
    _s92_more = _s92_base + [("053F10", "JACKSON"), ("053F12", "JACKSON"), ("053F08", "JACKSON"), ("053P4", "JACKSON")]

    def _s92_build(lst):
        """build_own on the S92 fixture with this removal list: (nums, log line, build warnings, shapes, owner points, Private)."""
        tmp, supp = Path(_tf.mkdtemp()), _s(lst)
        names = map_data.plan(_s92_rows, "JACKSON", supp, True)[0]
        pf = tmp / "parcel.geojson"
        pf.write_text("".join(json.dumps(map_data.feature("parcel", dict({"pid": p}, **({"cls": c} if c else {})), _osq(*xy))) + "\n"
                              for p, c, _, xy in _s92_fx), encoding="utf-8")
        nums, log, saved = {}, io.StringIO(), map_data.run
        map_data.run = _box_run
        try:
            with contextlib.redirect_stdout(log):
                sh, pt, line = map_data.build_own(pf, names, _s92_rows, "JACKSON", supp, tmp, nums=nums, fips="053")
            shapes = sum(1 for x in sh.read_text(encoding="utf-8").splitlines() if x.strip())
            owner_pts = sum('"p":' in x for x in pt.read_text(encoding="utf-8").splitlines())
        finally:
            map_data.run = saved
            shutil.rmtree(tmp, ignore_errors=True)
        private = map_data.ownership_groups([(p, c) for p, c, _, _ in _s92_fx], names, map_data.hidden_ids(supp, "JACKSON"), "053")[1]["private"]
        return nums, line, log.getvalue(), shapes, owner_pts, private

    def _s92_totals(*nums):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            map_data.print_lines([{"lines": [{"k": "own", **n}]} for n in nums])
        return out.getvalue()

    def _s92_bad():
        """The S92 invariance tests; returns the names of those that failed (none with the real code)."""
        a, b = _s92_build(_s92_base), _s92_build(_s92_more)
        bad = []
        if not (a[3] != b[3] and a[4] != b[4] and a[5] != b[5]):
            bad.append("fixture: the extra removals don't change the shapes, owner points and Private")
        if a[1] != b[1] or map_data.own_line(a[0]) != map_data.own_line(b[0]):
            bad.append("own_line changes with the removal list")
        if re.sub(r"check\.py:\d+", "", a[2]) != re.sub(r"check\.py:\d+", "", b[2]):
            bad.append("build warnings change with the removal list")
        if _s92_totals(a[0]) != _s92_totals(b[0]):
            bad.append("print_lines (one county) changes with the removal list")
        # Counties {X, Y} vs {X}: the totals with Y don't depend on Y's removals, so {X, Y} minus {X} can't give them.
        x = _s92_build([])[0]
        if _s92_totals(x, a[0]) != _s92_totals(x, b[0]):
            bad.append("print_lines totals over {X, Y} change with Y's removals")
        if tuple(map_data.OWN_LOG_FIELDS) != _OWN_LOG_FIELDS_PIN or set(a[0]) != set(_OWN_LOG_FIELDS_PIN):
            bad.append("own_nums keys aren't exactly the pinned OWN_LOG_FIELDS")
        # Allowlist: own_line prints only OWN_LOG_FIELDS values, never a removal-dependent key it's handed.
        sent = dict({k: 7000 + i for i, k in enumerate(_OWN_LOG_FIELDS_PIN)},
                    pub=9000, private=99001, shapes=99002, multi=99003, points=99004, public=99005, phid=99006, named=99007)
        ok = {str(sent[k]) for k in _OWN_LOG_FIELDS_PIN} | {str(sent["pub"] - sent["publoose"])}
        printed = set(re.findall(r"\d+", map_data.own_line(sent))) | set(re.findall(r"\d+", _s92_totals(sent).split("totals)", 1)[-1]))
        okt = ok | {str(2 * int(v)) for v in ok}
        if not printed <= okt:
            bad.append("own_line prints a field outside OWN_LOG_FIELDS")
        return bad

    _s92_real = _s92_bad()
    check(not _s92_real, f"map_data (S92): the ownership log line and totals are removal-free (OWN_LOG_FIELDS only): {_s92_real}")
    # Mutants (each must fail the tests above): Private, all label points or the owner shapes back in the log line.
    _s92_src = {f: inspect.getsource(getattr(map_data, f)) for f in ("own_nums", "own_line", "build_own")}
    _s92_feed = [("build_own", "f, fp, n_in, _, _ = ownership(", 'f, fp, n_in, ost["shapes"], ost["points"] = ownership('),
                 ("build_own", "    d = own_nums(st, n_in, ost)", '    ost["private"] = st["private"]\n    d = own_nums(st, n_in, ost)')]

    def _s92_mutant(edits, fns=_s92_src, run=_s92_bad):
        """Runs run() with map_data's functions edited (old -> new, each exactly once); "drift" if an edit didn't apply."""
        src, saved = dict(fns), {f: getattr(map_data, f) for f in fns}
        for fn, old, new in edits:
            if src[fn].count(old) != 1:
                return "drift"
            src[fn] = src[fn].replace(old, new)
        try:
            for fn in src:
                exec(src[fn], vars(map_data))
            return run()
        finally:
            for f, v in saved.items():
                setattr(map_data, f, v)

    for _x in ("private", "points", "shapes"):
        _mv = _s92_mutant(_s92_feed + [
            ("own_nums", "for k in OWN_LOG_FIELDS if k not in d", f"for k in OWN_LOG_FIELDS + ({_x!r},) if k not in d"),
            ("own_line", "d = {k: d.get(k, 0) for k in OWN_LOG_FIELDS}", f"d = {{k: d.get(k, 0) for k in OWN_LOG_FIELDS + ({_x!r},)}}"),
            ("own_line", "{d['placeholder']} placeholder IDs\")", f"{{d['placeholder']}} placeholder IDs, {{d[{_x!r}]}} {_x}\")")])
        check(_mv != "drift" and bool(_mv), f"map_data (S92): the mutant that logs {_x} again must fail the tests: {_mv}")
    # Mutants that keep own_nums' keys (so only the two-list comparison can catch them): Private folded into the
    # placeholder count, all label points as the public ones, the shape count as the grid count.
    for _x, _ed in (("private", ("own_nums", '"placeholder": st["phid"]}', '"placeholder": st["phid"] + st["private"]}')),
                    ("points", ("build_own", "f, fp, n_in, _, _ = ownership(", 'f, fp, n_in, _, ost["pubpoints"] = ownership(')),
                    ("shapes", ("build_own", "f, fp, n_in, _, _ = ownership(", 'f, fp, n_in, ost["pubgrid"], _ = ownership('))):
        _mv = _s92_mutant([_ed])
        check(_mv != "drift" and "own_line changes with the removal list" in _mv,
              f"map_data (S92): the key-keeping mutant that counts {_x} must fail the removal-invariance test: {_mv}")
    check(map_data.can_show(5, 42.5, top=True) and not map_data.can_show(5, 42.5) and map_data.can_show(7, 42.5)
          and not map_data.can_show(6, 42.5) and map_data.can_show(50, 46.9),
          "map_data.can_show: 28 px at z17 by latitude, a floor point always (OL1)")
    # The build's can_show mirrors the page: ROOM_TOP_Z is the map's maxZoom, ROOM_FIT_PX its LBLFIT16.
    check(f"maxZoom:{map_data.ROOM_TOP_Z}" in mp_src and mp_src.count("maxZoom:") == 1
          and re.search(r"\bLBLFIT16=(\d+)\b", mp_src) and int(re.search(r"\bLBLFIT16=(\d+)\b", mp_src).group(1)) == map_data.ROOM_FIT_PX,
          "map_data: ROOM_TOP_Z / ROOM_FIT_PX match the land map's maxZoom and LBLFIT16 (OL1)")
    check(map_data.room_m(5.4) == 5 and map_data.room_m(15.6) == 16 and map_data.room_m(1e6) == map_data.ROOM_MAX_M
          and map_data.room_m(-3) == 0 and type(map_data.room_m(7.0)) is int, "map_data.room_m: whole metres, 0..ROOM_MAX_M (OL1)")
    check(len(_shp) == 13 and len(_shp) <= len(_ofx) and all(set(f["properties"]) == {"o"} for f in _shp)
          and len({f["properties"]["o"] for f in _shp}) == len(_shp),
          f"map_data.ownership: shapes <= parcels, each with only its number o: {len(_shp)} shapes")
    check(sorted(f["properties"]["p"] for f in _pts if "p" in f["properties"]) == ["053F01", "053F01"]
          and sorted((f["properties"].get("c"), f["properties"].get("f")) for f in _pts if "p" not in f["properties"])
          == [("county", "053"), ("county", "053"), ("state", "053"), ("state", "053")]
          and all(set(f["properties"]) - {"b"} in ({"p", "d"}, {"c", "f", "d"}) for f in _pts) and all(f["geometry"]["type"] == "Point" for f in _pts),
          f"map_data.ownership: label points only for merge-group shapes: a member ID p (owner names) or only class + county "
          f"(public, PL1): {[f['properties'] for f in _pts]}")
    # PL1: public label points never reach the names API shards (lbls), which stay owner-name points only.
    _olb = []
    _saved_run, map_data.run = map_data.run, _box_run
    try:
        _lt = Path(_tf.mkdtemp())
        map_data.build_own(_opf, _onames, _orows, "JACKSON", _osupp, _lt, lbls=_olb, fips="053")
        shutil.rmtree(_lt, ignore_errors=True)
    finally:
        map_data.run = _saved_run
    check(sorted(x[0] for x in _olb) == ["053F01", "053F01"],
          f"map_data.build_own: only owner-name label points go to the names API shards, never public ones: {len(_olb)}")
    _vt = map_data.verify_shards(map_data.name_shards(_onames, map_data.parcel_boxes(_opf), _olb, "053"), _orows, "JACKSON",
                                 _osupp, "053", map_data.parcel_boxes(_opf), _opar)
    check(_vt["labels"] == 2, f"map_data.verify_shards: the fixture's shards (public groups present) pass, owner points only: {_vt}")
    # mbC2b: a parcel with no ID gets a negative ownership shape number: own-line skips o < 0, so only parcel-line (whose
    # filter keeps pid-less parcels) draws its outline, once; a tap still outlines it through hl-own.
    _nt = Path(_tf.mkdtemp())
    _npf = _nt / "parcel.geojson"
    _npar = [("053F01", None), ("", None), ("053F09", None)]
    _npf.write_text("".join(json.dumps(map_data.feature("parcel", {"pid": p} if p else {}, _osq(i, 0))) + "\n"
                            for i, (p, _) in enumerate(_npar)), encoding="utf-8")
    _nsh, _, _nin, _nout, _ = map_data.ownership(_npf, [(False, [0]), (False, [1]), (False, [2])], _nt, _npar)
    _nl = [json.loads(x) for x in _nsh.read_text(encoding="utf-8").splitlines() if x.strip()]
    shutil.rmtree(_nt, ignore_errors=True)
    _no = [f["properties"]["o"] for f in _nl]
    check(len(_nl) == 3 and _nout == 3 and _nin == 3 and sum(1 for v in _no if v < 0) == 1 and _no[1] < 0 and len(set(map(abs, _no))) == 3,
          f"map_data.ownership: a parcel with no ID gets one negative-numbered shape (own-line skips it, a tap outlines it): {_no}")
    _otxt = _osh.read_text(encoding="utf-8") + _opt.read_text(encoding="utf-8")
    check(not re.search(r"SMITH|Smith|BROWN|GREEN|JACKSON COUNTY|WISCONSIN|CHURCH|NOT AVAILABLE|053F0[3-7]|053P|DEEDED|STATE FOREST", _otxt),
          "map_data.ownership: no names in the ownership tile inputs, and no removed / redacted / public / placeholder / "
          "disagreeing parcel ID on a label point")
    check(_oline.startswith("15 parcels; 48 public label points (44 on") and "5 public parcels merged by land class (2 classes" in _oline
          and _oline.endswith("; never merged by rule: 1 public not merged (exempt), 2 placeholder IDs")
          and not re.search(r"F0\d|SMITH|BROWN", _oline), f"map_data.build_own: a count-only log line: {_oline}")
    _lp = map_data.label_point([[[0, 0], [4, 0], [4, 1], [1, 1], [1, 4], [0, 4], [0, 0]]])
    check(0 < _lp[0] < 1 and 0 < _lp[1] < 1, f"map_data.label_point: the label sits inside an L-shaped property: {_lp}")
    # MB-L1 (owner Dec 2: an owner label showed twice, one copy on a neighbor's property line): a sliver piece of a merge group
    # (a tax-roll strip ~1 m wide) gets no label; the group's deepest piece always does; a real second piece with room does.
    _rect = lambda x, y, w, h: [[[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]]
    _big, _sliv = _rect(-91.07, 44.47, .006, .004), _rect(-91.07, 44.474, .006, .00001)   # ~480 x 440 m; ~480 x 1 m on its top
    _far, _thin = _rect(-91.05, 44.47, .003, .003), _rect(-91.04, 44.47, .006, .0002)        # ~240 m square; ~22 m wide strip
    _gl = map_data.group_labels([[_sliv], [_big]])
    check(len(_gl) == 1 and _gl[0][0] == 1 and -91.07 + .001 < _gl[0][1][0] < -91.064 - .001 and 44.471 < _gl[0][1][1] < 44.473,
          f"map_data.group_labels: a sliver piece gets no owner label, the main piece one near its center: {_gl}")
    _gl = map_data.group_labels([[_sliv, _big], [_far], [_sliv]])
    check([k for k, _ in _gl] == [0, 1] and 44.471 < _gl[0][1][1] < 44.473,f"map_data.group_labels: one label per roomy piece (multi-part shape: in its deep part), none on slivers: {_gl}")
    check([k for k, _ in map_data.group_labels([[_thin], [_sliv]])] == [0] and map_data.group_labels([[_sliv]]) == []
          and map_data.label_spot(_thin[:])[1] < map_data.LABEL_MIN_M <= map_data.label_spot(_far)[1],
          "map_data.group_labels: a narrow-but-real only piece is still labelled; a group that is only a sliver gets no label")
    for _bad, _why in (({"o": 1, "name": "SMITH JOHN"}, "a name on a shape"), ({"o": 1, "p": "053F01"}, "a parcel ID on a shape"),
                       ({"o": 1, "c": "state"}, "a class on a shape")):
        _f = _otmp / "bad.geojson"
        _f.write_text(json.dumps({"type": "Feature", "properties": _bad, "geometry": _osq(0, 0)}) + "\n")
        try:
            map_data.verify_own_file(_f, _opt, 99, {"053F01"})
            check(False, f"map_data.verify_own_file: must fail on {_why}")
        except map_data.Fail:
            pass
    _f = _otmp / "badpt.geojson"
    _f.write_text(json.dumps({"type": "Feature", "properties": {"p": "053F03", "d": 20}, "geometry": {"type": "Point", "coordinates": [2.5, .5]}}) + "\n")
    try:
        map_data.verify_own_file(_osh, _f, 99, {"053F01", "053F02", "053F08"})
        check(False, "map_data.verify_own_file: must fail on a label point for a removed parcel")
    except map_data.Fail:
        pass
    for _bad, _why in (({"c": "state", "f": "053", "d": 20}, "a public point without a public group"),
                       ({"c": "exempt", "f": "053", "d": 20}, "an exempt point"), ({"c": "state", "f": "081", "d": 20}, "another county's public point"),
                       ({"c": "state", "f": "053", "p": "053P1", "d": 20}, "a parcel ID on a public point"),
                       ({"c": "state", "f": "053", "n": "STATE OF WISCONSIN", "d": 20}, "a name on a public point")):
        _f.write_text(json.dumps({"type": "Feature", "properties": _bad, "geometry": {"type": "Point", "coordinates": [.5, 3.5]}}) + "\n")
        try:
            map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")} if _why != "a public point without a public group" else set())
            check(False, f"map_data.verify_own_file: must fail on {_why}")
        except map_data.Fail:
            pass
    _f.write_text(json.dumps({"type": "Feature", "properties": {"c": "state", "f": "053", "d": 20, "b": 1}, "geometry": {"type": "Point", "coordinates": [.5, 3.5]}}) + "\n")
    check(map_data.verify_own_file(_osh, _f, 99, set(), {("state", "053")})[1] == 1, "map_data.verify_own_file: a public group's point passes")
    # OL1: every label point the build writes carries its room d, an int 0..ROOM_MAX_M; without it (or a bool, float,
    # negative or too big value) the ownership layer fails its check. (The page itself still labels a point without d, from
    # an older own file, by the pre-OL1 rules; d is no privacy gate.)
    for _bad, _why in (({"p": "053F01"}, "an owner point without d"), ({"c": "state", "f": "053"}, "a public point without d"),
                       ({"p": "053F01", "d": True}, "a boolean d"), ({"p": "053F01", "d": 20.5}, "a fractional d"),
                       ({"p": "053F01", "d": -1}, "a negative d"), ({"p": "053F01", "d": map_data.ROOM_MAX_M + 1}, "d over ROOM_MAX_M"),
                       ({"p": "053F01", "d": "20"}, "a text d"), ({"c": "state", "f": "053", "g": 0, "d": None}, "a grid point without d")):
        _f.write_text(json.dumps({"type": "Feature", "properties": _bad, "geometry": {"type": "Point", "coordinates": map_data.grid_node(1, 13)}}) + "\n")
        try:
            map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")})
            check(False, f"map_data.verify_own_file: must fail on {_why} (OL1)")
        except map_data.Fail as _e:
            check("room d" in str(_e), f"map_data.verify_own_file: fails on {_why} for the room rule (OL1): {_e}")
    _f.write_text(json.dumps({"type": "Feature", "properties": {"p": "053F01", "d": 0, "b": 1}, "geometry": {"type": "Point", "coordinates": [.5, .5]}}) + "\n"
                  + json.dumps({"type": "Feature", "properties": {"c": "state", "f": "053", "d": map_data.ROOM_MAX_M, "b": 1}, "geometry": {"type": "Point", "coordinates": [.5, 3.5]}}) + "\n")
    check(map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")})[1] == 2, "map_data.verify_own_file: d 0 and ROOM_MAX_M pass (OL1)")
    # OL1 floor mark b: only the int 1, only on a pole (never a grid point), at most once per group.
    _bp = lambda q, xy: json.dumps({"type": "Feature", "properties": q, "geometry": {"type": "Point", "coordinates": xy}}) + "\n"
    _f.write_text(_bp({"p": "053F01", "d": 5, "b": 1}, [.5, .5]) + _bp({"c": "state", "f": "053", "d": 9, "b": 1}, [.5, 3.5]))
    check(map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")})[1] == 2, "map_data.verify_own_file: one floor mark per group passes (OL1)")
    for _bad, _why in ((_bp({"p": "053F01", "d": 5, "b": True}, [.5, .5]), "a boolean b"), (_bp({"p": "053F01", "d": 5, "b": 2}, [.5, .5]), "b = 2"),
                       (_bp({"p": "053F01", "d": 5, "b": 1}, [.5, .5]) * 2, "two floor marks in one group"),
                       (_bp({"p": "053F01", "d": 50}, [.5, .5]), "an owner group without its floor mark"),
                       (_bp({"p": "053F01", "d": 5, "b": 1}, [.5, .5]) + _bp({"c": "state", "f": "053", "d": 9}, [.5, 3.5]), "a public group without its floor mark"),
                       (_bp({"c": "state", "f": "053", "g": 0, "d": 100, "b": 1}, map_data.grid_node(1, 13)), "a floor mark on a grid point")):
        _f.write_text(_bad)
        try:
            map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")})
            check(False, f"map_data.verify_own_file: must fail on {_why} (OL1)")
        except map_data.Fail:
            pass
    # PL2: label grid points: only {c, f, g} of a public group, exactly on a lattice node with its own level, each node once
    # per group (they're not bounded by the shape count: one big forest has many).
    _gp = lambda q, xy: json.dumps({"type": "Feature", "properties": {"d": 100, **q}, "geometry": {"type": "Point", "coordinates": xy}}) + "\n"
    _gok = [_gp({"c": "state", "f": "053", "g": map_data.grid_level(i, 14)}, map_data.grid_node(i, 14)) for i in range(1, 40)]
    _f.write_text("".join(_gok))
    check(map_data.verify_own_file(_osh, _f, 99, set(), {("state", "053")})[1] == 39,
          "map_data.verify_own_file: public label grid points pass, more of them than shapes")
    _f.write_text(_gp({"c": "county", "f": "053", "g": 2}, map_data.grid_node(4, 12)) + _gp({"c": "state", "f": "053", "g": 2}, map_data.grid_node(4, 12)))
    check(map_data.verify_own_file(_osh, _f, 99, set(), {("state", "053"), ("county", "053")})[1] == 2,
          "map_data.verify_own_file: two public groups may share a lattice node")
    for _bad, _why in ((_gp({"c": "state", "f": "053", "g": 0}, map_data.grid_node(4, 12)), "a wrong grid level"),
                       (_gp({"c": "state", "f": "053", "g": True}, map_data.grid_node(1, 13)), "a boolean grid level"),
                       (_gp({"c": "state", "f": "053", "g": 0}, [map_data.grid_node(1, 13)[0] + 1e-4, map_data.grid_node(1, 13)[1]]),
                        "a grid point off the lattice"),
                       (_gok[0] * 2, "a lattice node twice"),
                       (_gp({"c": "state", "f": "081", "g": 0}, map_data.grid_node(1, 13)), "another county's grid point"),
                       (_gp({"c": "exempt", "f": "053", "g": 0}, map_data.grid_node(1, 13)), "an exempt grid point"),
                       (_gp({"p": "053F01", "g": 0}, map_data.grid_node(1, 13)), "a grid level on an owner point"),
                       (_gp({"c": "state", "f": "053", "g": 0, "p": "053P1"}, map_data.grid_node(1, 13)), "a parcel ID on a grid point")):
        _f.write_text(_bad)
        try:
            map_data.verify_own_file(_osh, _f, 99, {"053F01"}, {("state", "053")})
            check(False, f"map_data.verify_own_file: must fail on {_why}")
        except map_data.Fail:
            pass
    check(_own_build(fail=True)[0][2].startswith("FAILED"),"map_data.build_own: a GDAL failure raises (the build then ships tax-parcel lines only)")
    # PL1 review: the public union runs on its own; if GDAL fails on it, only public land stays unmerged and unlabelled (owner
    # shapes and labels still built), with a warning; tippecanoe keeps the public points' c / f fields (-y), else they'd vanish.
    _PUBX = [map_data.Fail("ogr2ogr failed (exit 1)")]
    _PUBT = []


    def _pub_fail_run(cmd, quiet=False, timeout=None):
        if "-pub" in cmd[-1]:
            _PUBT.append(timeout)
            raise _PUBX[0]
        check(timeout is None, "map_data.ownership: the owner-name union keeps no time limit (as before)")
        _box_run(cmd)


    def _pub_fail(exc):
        """build_own with the public union raising exc: (shapes, points, log line, say lines, stdout, nums) or the error."""
        _PUBX[0], said, nums, out = exc, [], {}, io.StringIO()
        saved, map_data.run = map_data.run, _pub_fail_run
        lt = Path(_tf.mkdtemp())
        try:
            with contextlib.redirect_stdout(out):
                sh, pt, line = map_data.build_own(_opf, _onames, _orows, "JACKSON", _osupp, lt, nums=nums, fips="053", say=said.append)
            return ([json.loads(x) for x in sh.read_text(encoding="utf-8").splitlines() if x.strip()],
                    [json.loads(x)["properties"] for x in pt.read_text(encoding="utf-8").splitlines() if x.strip()],
                    line, said, out.getvalue(), nums)
        except Exception as e:
            return e
        finally:
            map_data.run = saved
            shutil.rmtree(lt, ignore_errors=True)


    for _exc in (map_data.Fail("ogr2ogr failed (exit 1)"), map_data.Fail("ogr2ogr timed out after 1200 s"), OSError("disk"),
                 ValueError("bad json")):
        _PUBT.clear()
        _r = _pub_fail(_exc)
        _ok = not isinstance(_r, Exception)
        check(_ok and len(_r[0]) == 14 and [{k: v for k, v in q.items() if k not in ("d", "b")} for q in _r[1]] == [{"p": "053F01"}, {"p": "053F01"}] and len(_r[3]) == 1
              and "public land not merged" in _r[3][0] and not _r[4] and _r[5].get("publoose") == 5
              and "0 public parcels merged by land class" in _r[2] and "5 public parcels left unmerged this build" in _r[2]
              and not re.search(r"F0\d|053P|SMITH|WISCONSIN", _r[2] + "".join(_r[3])) and _PUBT == [map_data.PUB_UNION_SECS],
              f"map_data.ownership: a failed / timed-out public union ({type(_exc).__name__}) leaves only public land unmerged "
              f"and unlabelled, counted (publoose), warned through say, with the time limit passed: "
              f"{_r if not _ok else (len(_r[0]), _r[1], _r[2][:160], _r[3], _r[4][:80], _r[5].get('publoose'), _PUBT)}")
    _r = _pub_fail(RuntimeError("unexpected"))
    check(isinstance(_r, RuntimeError), f"map_data.ownership: an unexpected error in the public union fails the layer (tax lines): {_r}")
    _r = _pub_fail(map_data.Fail("x"))
    _pl = io.StringIO()
    with contextlib.redirect_stdout(_pl):
        map_data.print_lines([{"lines": [{"k": "own", **_r[5]}]}, {"lines": [{"k": "own", **_r[5]}]}])
    check(map_data.line_ok({"k": "own", **_r[5]}) and "::warning::ownership lines: 10 public parcels left unmerged" in _pl.getvalue()
          and "10 public parcels left unmerged this build" in _pl.getvalue(),
          f"map_data.print_lines: the public-unmerged count is carried and totalled, with a warning: {_pl.getvalue()[:300]}")
    _pl = io.StringIO()
    with contextlib.redirect_stdout(_pl):
        map_data.print_lines([{"lines": [{"k": "own", **dict(_r[5], publoose=0)}]}])
    check("::warning::" not in _pl.getvalue() and "left unmerged" not in _pl.getvalue(),
          "map_data.print_lines: no unmerged warning when every public union worked")
    try:
        map_data.run([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.5)
        check(False, "map_data.run: a run past its time limit must raise Fail")
    except map_data.Fail as e:
        check("timed out" in str(e), f"map_data.run: a run past its time limit raises Fail: {e}")
    check('union(pub, "-pub", PUB_UNION_SECS)' in _mdsrc and "except (Fail, OSError, ValueError) as e:   # GDAL failed" in _mdsrc
          and 10 * 60 <= map_data.PUB_UNION_SECS <= 30 * 60,
          "map_data.ownership: the public union has a time limit and only expected failures fall back to unmerged")
    check(re.search(r'run\(\["tippecanoe", "-o", str\(own_mb\), \*keep, "-y", "o", "-y", "p", "-y", "c", "-y", "f", "-y", "g", "-y", "d", "-y", "b",\n\s+f"-Z', _mdsrc) is not None,
          "map_data: the ownership tippecanoe run keeps o, p, the public points' c / f / g and the label room d (-y), nothing else")
    # The names dry run builds and checks the ownership layer too (counts only, nothing published); a failure fails it.
    for _run, _want in ((_box_run, "pass"), (lambda cmd, quiet=False, timeout=None: None, "fail")):
        _dl = io.StringIO()
        with contextlib.redirect_stdout(_dl):
            _saved_run, map_data.run = map_data.run, _run
            try:
                _dres = map_data.names_dry_run(list(_orows), "JACKSON", _osupp, None, _opf, _otmp, fips="053")
            finally:
                map_data.run = _saved_run
        check(_dres == _want and "ownership" in _dl.getvalue() and not re.search(r"F0\d|SMITH|BROWN|GREEN|DEEDED", _dl.getvalue())
              and (_want == "fail" or "ownership dry run: PASS. 15 parcels; 48 public label points" in _dl.getvalue()),
              f"map_data.names_dry_run: ownership layer built and checked ({_want}), counts only: {_dl.getvalue()[:400]}")
        check(not (_otmp / "own-dry-run").exists(), "map_data.names_dry_run: the ownership dry run leaves nothing behind")

    # PL1f: the names dry run and the live build in one county job union public land once (pub_cache): the live build
    # reuses the dry run's public shapes (same file, same output), and a failed / timed-out union isn't run again.
    def _pub_count(fail=None, dry=True):
        """(public union runs, dry-run result, live shapes, live points, live log, say lines) with a shared cache."""
        calls = []

        def fake(cmd, quiet=False, timeout=None):
            if "own-in-pub" in cmd[-1]:
                calls.append(1)
                if fail:
                    raise map_data.Fail(fail)
            _box_run(cmd)
        cache, said, out, dres = {}, [], io.StringIO(), None
        saved, map_data.run = map_data.run, fake
        lt = Path(_tf.mkdtemp())
        try:
            with contextlib.redirect_stdout(out):
                if dry:
                    dres = map_data.names_dry_run(list(_orows), "JACKSON", _osupp, None, _opf, _otmp, fips="053",
                                                  pub_cache=cache)
                sh, pt, line = map_data.build_own(_opf, _onames, _orows, "JACKSON", _osupp, lt, fips="053", say=said.append,
                                                  pub_cache=cache)
            return len(calls), dres, sh.read_text(encoding="utf-8"), pt.read_text(encoding="utf-8"), line, said
        finally:
            map_data.run = saved
            shutil.rmtree(lt, ignore_errors=True)
    _pref, _pc = _pub_count(dry=False), _pub_count()
    check(_pref[0] == 1 and _pc[0] == 1 and _pc[1] == "pass" and _pc[2:] == _pref[2:] and not _pc[5]
          and "public parcels merged by land class" in _pc[4],
          f"map_data.ownership (PL1f): dry run + live build run the public union once, the live output unchanged: "
          f"{_pc[0]} runs, {_pc[1]}, {_pc[4][:120]}")
    _pc = _pub_count("ogr2ogr timed out after 1200 s")
    check(_pc[0] == 1 and _pc[1] == "pass" and len(_pc[5]) == 1 and "public land not merged" in _pc[5][0]
          and "timed out" in _pc[5][0] and "5 public parcels left unmerged this build" in _pc[4],
          f"map_data.ownership (PL1f): a public union that failed in the dry run isn't retried by the live build (one "
          f"time limit, not two), which still warns and counts it: {_pc[0]} runs, {_pc[5]}, {_pc[4][:160]}")
    check("pub_cache = {}" in _bsrc
          and re.search(r"names_dry_run\(rows, county, supp, a\.read_err, parcel, work, label, dry_errs, lines, fips,\s+pub_cache, water\)", _bsrc)
          and re.search(r"fips, say, pub_cache, water\)", _bsrc),
          "map_data.build_county (PL1f): the dry run and the live ownership build share one pub_cache")

    # PL2 review: the label grid is isolated like the public union. A public_grid error (or too many points) skips that
    # group's grid only, with one warning and the removal-free count gridfail; a bad point is dropped by grid_ok (counted);
    # owner shapes, owner labels and pole labels still ship; an unexpected error still fails the layer (tax lines).
    _real_grid = map_data.public_grid


    def _grid_run(fake):
        """build_own on the fixture with public_grid replaced: (point properties, log line, say lines, nums) or the error."""
        said, nums, out = [], {}, io.StringIO()
        saved, map_data.run, map_data.public_grid = map_data.run, _box_run, fake
        lt = Path(_tf.mkdtemp())
        try:
            with contextlib.redirect_stdout(out):
                _, pt, line = map_data.build_own(_opf, _onames, _orows, "JACKSON", _osupp, lt, nums=nums, fips="053", say=said.append)
            return [json.loads(x)["properties"] for x in pt.read_text(encoding="utf-8").splitlines() if x.strip()], line, said, nums
        except Exception as e:
            return e
        finally:
            map_data.run, map_data.public_grid = saved, _real_grid
            shutil.rmtree(lt, ignore_errors=True)


    def _grid_raise(exc):
        def f(*a):
            raise exc
        return f


    for _exc in (ZeroDivisionError("x"), IndexError("x"), ValueError("x"), TypeError("x")):
        _r = _grid_run(_grid_raise(_exc))
        _ok = not isinstance(_r, Exception)
        check(_ok and sorted(q.get("p", "~") for q in _r[0]) == ["053F01", "053F01", "~", "~", "~", "~"]
              and not any("g" in q for q in _r[0]) and _r[3].get("gridfail") == 2 and _r[3].get("pubgrid") == 0
              and len(_r[2]) == 1 and "label grid: 2 land groups skipped" in _r[2][0] and type(_exc).__name__ in _r[2][0]
              and "2 public label grid groups / points skipped" in _r[1] and not re.search(r"F0\d|053P|SMITH|WISCONSIN", _r[1] + _r[2][0]),
              f"map_data.ownership: a {type(_exc).__name__} in public_grid skips only the grid (owner + pole labels ship, "
              f"warned once, counted): {_r if not _ok else (_r[0], _r[1][-120:], _r[2], _r[3].get('gridfail'))}")
    _r = _grid_run(_grid_raise(RuntimeError("unexpected")))
    check(isinstance(_r, RuntimeError), f"map_data.ownership: an unexpected public_grid error fails the layer (tax lines): {_r}")
    _saved_max, map_data.PUB_GRID_MAX = map_data.PUB_GRID_MAX, 20
    try:
        _r = _grid_run(_real_grid)
    finally:
        map_data.PUB_GRID_MAX = _saved_max
    check(not isinstance(_r, Exception) and sum("g" in q for q in _r[0]) == 16 and _r[3].get("gridfail") == 1,
          f"map_data.ownership: a group over PUB_GRID_MAX grid points is skipped (the other keeps its grid): "
          f"{_r if isinstance(_r, Exception) else (sum('g' in q for q in _r[0]), _r[3].get('gridfail'))}")


    def _grid_bad(shapes, poles, land=None, water=None):
        good = _real_grid(shapes, poles)
        n = map_data.on_grid(good[0][0])
        return good + [(good[0][0], good[0][1]), (map_data.grid_node(n[0] + 1, n[1]), 9), (map_data.grid_node(-400, -400), 0),
                       ([good[0][0][0] + 1e-4, good[0][0][1]], 0), (good[1][0], True)]


    _r = _grid_run(_grid_bad)
    check(not isinstance(_r, Exception) and sum("g" in q for q in _r[0]) == 44 and _r[3].get("gridfail") == 10
          and _r[3].get("pubgrid") == 44 and len(_r[2]) == 1 and "10 points dropped" in _r[2][0],
          f"map_data.ownership: grid points that fail grid_ok (repeat, wrong level, outside the group, off the lattice, "
          f"boolean level) are dropped and counted, the rest ship: "
          f"{_r if isinstance(_r, Exception) else (sum('g' in q for q in _r[0]), _r[3].get('gridfail'), _r[2])}")
    _pl = io.StringIO()
    with contextlib.redirect_stdout(_pl):
        map_data.print_lines([{"lines": [{"k": "own", **_r[3]}]}, {"lines": [{"k": "own", **_r[3]}]}])
    check(map_data.line_ok({"k": "own", **_r[3]}) and "::warning::ownership lines: 20 public land label grid groups / points skipped" in _pl.getvalue(),
          f"map_data.print_lines: gridfail is carried and totalled, with a warning: {_pl.getvalue()[-300:]}")
    _f = _otmp / "capgrid.geojson"
    _f.write_text("".join(json.dumps({"type": "Feature", "properties": {"c": "state", "f": "053", "g": map_data.grid_level(i, 14), "d": 100},
                                      "geometry": {"type": "Point", "coordinates": map_data.grid_node(i, 14)}}) + "\n" for i in range(1, 8)))
    _saved_max, map_data.PUB_GRID_MAX = map_data.PUB_GRID_MAX, 6
    try:
        map_data.verify_own_file(_osh, _f, 99, set(), {("state", "053")})
        check(False, "map_data.verify_own_file: must fail on more grid points per group than PUB_GRID_MAX")
    except map_data.Fail:
        pass
    finally:
        map_data.PUB_GRID_MAX = _saved_max
finally:
    map_data.PUB_GRID_DLON, map_data.PUB_GRID_DLAT = _GRID_REAL
import math, time  # noqa: E402
# PL2 on the real lattice (~500 m) and real-size shapes near Jackson County's forests (QA PL1 O1: inside a big merged
# forest at z14-15 no owner label was in view). A 10 x 8 km block with a 2 km hole and a 300 m wide strip.
_kx, _ky = 111320 * math.cos(math.radians(44.32)), 110540
_blk = [[[-90.80, 44.28], [-90.80 + 10000 / _kx, 44.28], [-90.80 + 10000 / _kx, 44.28 + 8000 / _ky], [-90.80, 44.28 + 8000 / _ky],
         [-90.80, 44.28]],
        [[-90.75, 44.30], [-90.75, 44.30 + 2000 / _ky], [-90.75 + 2000 / _kx, 44.30 + 2000 / _ky], [-90.75 + 2000 / _kx, 44.30],
         [-90.75, 44.30]]]
_strip = [[[-90.60, 44.28], [-90.60 + 300 / _kx, 44.28], [-90.60 + 300 / _kx, 44.34], [-90.60, 44.34], [-90.60, 44.28]]]
_gs = map_data.group_spots([[_blk], [_strip]])
_gpole = [s[1] for s in _gs]
_grid = map_data.public_grid([[_blk], [_strip]], _gpole)
_gxy = [(p[0] * _kx, p[1] * _ky) for p, _ in _grid]
_bm = [[[x * _kx, y * _ky] for x, y in r] for r in _blk]
_sm = [[[x * _kx, y * _ky] for x, y in r] for r in _strip]
_step = min(map_data.PUB_GRID_DLON * _kx, map_data.PUB_GRID_DLAT * _ky)
check(len(_gs) == 2 and 200 <= len(_grid) <= 300 and all(map_data.on_grid(p) for p, _ in _grid)
      and all(map_data.grid_level(*map_data.on_grid(p)) == g for p, g in _grid) and len({tuple(p) for p, _ in _grid}) == len(_grid)
      and all(map_data._sdist(x, y, _bm[:1]) >= map_data.PUB_GRID_MIN_M - 1 for x, y in _gxy)
      and all(map_data._sdist(x, y, _bm[1:]) <= -(map_data.PUB_GRID_HOLE_M - 1) for x, y in _gxy)
      and all(map_data._sdist(x, y, _sm) < 0 for x, y in _gxy)
      and all(math.hypot(x - a * _kx, y - b * _ky) >= map_data.PUB_GRID_POLE * _step for x, y in _gxy for a, b in _gpole)
      and 400 < _step < 600,
      f"map_data.public_grid: ~500 m lattice nodes only deep inside the block (>= PUB_GRID_MIN_M from its outer edge, "
      f">= PUB_GRID_HOLE_M from its hole, never in it), "
      f"none on the 300 m strip (its pole label only), none next to a pole, each once with its level: {len(_grid)} points, "
      f"step {_step:.0f} m")
# OL1: a grid point's room d is the largest GRID_ROOM_M step not over its true distance to the block's edges (hole too).
_groom = map_data.grid_room([[_blk], [_strip]], [p for p, _ in _grid])
_gtrue = [min(map_data._sdist(x, y, _bm[:1]), -map_data._sdist(x, y, _bm[1:])) for x, y in _gxy]
_gwant = [max([t for t in map_data.GRID_ROOM_M if t <= v + 1e-6] or [0]) for v in _gtrue]
check(len(_groom) == len(_grid) and sum(a != b for a, b in zip(_groom, _gwant)) <= 2 and all(a <= v + 1 for a, v in zip(_groom, _gtrue))
      and {200, 1600} <= set(_groom) and map_data.grid_room([[_blk]], [[-91.5, 44.0]]) == [0],
      f"map_data.grid_room: each grid point's room is the GRID_ROOM_M step under its distance to the edges (OL1): "
      f"{sum(a != b for a, b in zip(_groom, _gwant))} off, steps {sorted(set(_groom))}")
# Coverage: a portrait phone view (390 x 700 px) wholly inside a big public block's deep part always holds a label (a grid
# point the page draws there, or a pole), the owner's complaint: at every half-step zoom the page uses (refreshLabels passes
# floor(z * 2) / 2 to lblGrid = floor(14.5 - that), clamped 0..2) and just under the next step (the smallest view with
# that level), in Jackson (44.3 N) and Vilas / Iron (46.5 N). OL1: from OWNZ (13, where the layer draws) only points the
# page's room rule keeps (2 d in px at the half-step zoom >= 64; d from grid_room / the pole's radius, as the build writes).
_lblg = lambda zh: max(0, min(map_data.PUB_GRID_LEVELS, math.floor(14.5 - zh)))
_fits = lambda d, y, zh: zh < 13 or 2 * d * 2 ** zh / (78271.517 * math.cos(math.radians(y))) >= (28 if zh >= 16 else 64)
_miss = []
for _lat in (44.3, 46.5):
    _ckx = 111320 * math.cos(math.radians(_lat + 4000 / _ky / 2))
    _cb = [[[-90.80, _lat], [-90.80 + 10000 / _ckx, _lat], [-90.80 + 10000 / _ckx, _lat + 8000 / _ky], [-90.80, _lat + 8000 / _ky],
            [-90.80, _lat]]]
    _cspots = map_data.group_spots([[_cb]])
    _cpole = [s[1] for s in _cspots]
    _cgrid = map_data.public_grid([[_cb]], _cpole)
    _croom = map_data.grid_room([[_cb]], [p for p, _ in _cgrid])
    for _zh in (12.5, 13, 13.5, 14, 14.5, 15):
        _pts_z = ([(p[0] * _ckx, p[1] * _ky) for (p, g), d in zip(_cgrid, _croom) if g >= _lblg(_zh) and _fits(d, p[1], _zh)]
                  + [(a * _ckx, b * _ky) for _, (a, b), r in _cspots if _fits(map_data.room_m(r), b, _zh)])
        for _z in ((_zh, _zh + .49) if _zh < 15 else (15,)):   # above z15 the 500 m lattice can miss (documented)
            _mpp = 40075016 * math.cos(math.radians(_lat)) / (512 * 2 ** _z)
            _w, _h = 390 * _mpp, 700 * _mpp
            _x0, _y0 = -90.80 * _ckx + 250, _lat * _ky + 250
            for _i in range(0, int((10000 - 500 - _w) // 100) + 1):
                for _j in range(0, int((8000 - 500 - _h) // 100) + 1):
                    _a, _b = _x0 + _i * 100, _y0 + _j * 100
                    if not any(_a <= x <= _a + _w and _b <= y <= _b + _h for x, y in _pts_z):
                        _miss.append((_lat, _z, _i, _j))
check(not _miss, f"map_data.public_grid: every phone-sized view inside a big public block holds a label at z12.5-15: "
                 f"{len(_miss)} misses, first {_miss[:3]}")
# A huge polygon looks at only every 2nd (4th, ...) node, so those points all have g >= 1; a detailed outline stays fast.
_saved_cand, map_data.PUB_GRID_CAND = map_data.PUB_GRID_CAND, 100
try:
    _gc = map_data.public_grid([[_blk]], _gpole[:1])
finally:
    map_data.PUB_GRID_CAND = _saved_cand
_circ = [[[-90.7 + 8000 / _kx * math.cos(t / 5000 * 2 * math.pi), 44.3 + 8000 / _ky * math.sin(t / 5000 * 2 * math.pi)]
          for t in range(5000)] + [[-90.7 + 8000 / _kx, 44.3]]]
_t0 = time.time()
_gcirc = map_data.public_grid([[_circ]], [])
check(_gc and all(g >= 1 for _, g in _gc) and len(_gc) < len(_grid) / 2 and 700 < len(_gcirc) < 900 and time.time() - _t0 < 20,
      f"map_data.public_grid: past PUB_GRID_CAND nodes only coarser ones (g >= 1); a 5000-vertex 8 km circle is quick: "
      f"{len(_gc)} {len(_gcirc)} {time.time() - _t0:.1f} s")
# The bucketed search (_deep_nodes) gives exactly the brute-force answer on a star with long diagonal edges and a hole.
_rng = __import__("random").Random(7)
_star = []
for _k in range(40):
    _r = _rng.uniform(3000, 15000)
    _star.append([-90.7 + _r * math.cos(_k / 40 * 2 * math.pi) / _kx, 44.3 + _r * math.sin(_k / 40 * 2 * math.pi) / _ky])
_star = [_star + [_star[0]], [[-90.7, 44.3], [-90.7, 44.31], [-90.69, 44.31], [-90.69, 44.3], [-90.7, 44.3]]]
_sgot = {tuple(p) for p, _ in map_data.public_grid([[_star]], [])}
_skx = 111320 * math.cos(math.radians((min(p[1] for p in _star[0]) + max(p[1] for p in _star[0])) / 2))   # as public_grid
_sm = [[[x * _skx, y * _ky] for x, y in r] for r in _star]
_swant = {tuple(map_data.grid_node(i, j)) for i in range(math.ceil(-90.95 / map_data.PUB_GRID_DLON), math.floor(-90.45 / map_data.PUB_GRID_DLON) + 1)
          for j in range(math.ceil(44.1 / map_data.PUB_GRID_DLAT), math.floor(44.5 / map_data.PUB_GRID_DLAT) + 1)
          if map_data._sdist(map_data.grid_node(i, j)[0] * _skx, map_data.grid_node(i, j)[1] * _ky, _sm[:1]) >= map_data.PUB_GRID_MIN_M
          and map_data._sdist(map_data.grid_node(i, j)[0] * _skx, map_data.grid_node(i, j)[1] * _ky, _sm[1:]) <= -map_data.PUB_GRID_HOLE_M}
check(_sgot == _swant and len(_sgot) > 300, f"map_data.public_grid: the bucketed search matches brute force: {len(_sgot)} vs {len(_swant)}")
# PL2v (QA PL2 O2, Vilas lake country): lakes are holes in the merged state land. A 3 x 3.5 km state block whose every
# deep lattice node has a 250 m lake 85 m east (or west) of it, plus one lake right on a node: with PUB_GRID_MIN_M from every edge (the old
# rule) no grid point at all; with PUB_GRID_HOLE_M from holes each of those nodes gets one, none in a lake (on the water),
# all >= PUB_GRID_HOLE_M from every lake and >= PUB_GRID_MIN_M from the outer edge, and grid_ok keeps every one.
check(map_data.GRID_OK_M == 50 and map_data.GRID_OK_M < map_data.PUB_GRID_HOLE_M < map_data.PUB_GRID_MIN_M,
      "map_data.PUB_GRID_HOLE_M (PL2v): between grid_ok's own GRID_OK_M (50 m, PL2w) check and PUB_GRID_MIN_M")
_vkx = 111320 * math.cos(math.radians(46.0 + 3500 / _ky / 2))
_vw, _vs = -89.71, 46.0
_vout = [[_vw, _vs], [_vw + 3000 / _vkx, _vs], [_vw + 3000 / _vkx, _vs + 3500 / _ky], [_vw, _vs + 3500 / _ky], [_vw, _vs]]
_vom = [[[x * _vkx, y * _ky] for x, y in _vout]]
_vnodes = [(i, j) for i in range(math.ceil(_vw / map_data.PUB_GRID_DLON), math.floor((_vw + 3000 / _vkx) / map_data.PUB_GRID_DLON) + 1)
           for j in range(math.ceil(_vs / map_data.PUB_GRID_DLAT), math.floor((_vs + 3500 / _ky) / map_data.PUB_GRID_DLAT) + 1)
           if map_data._sdist(map_data.grid_node(i, j)[0] * _vkx, map_data.grid_node(i, j)[1] * _ky, _vom) >= map_data.PUB_GRID_MIN_M + 1]


def _lake(cx, cy, w=250):
    """A w x w m square ring (clockwise, like a hole) with its center cx, cy in lon / lat."""
    a, b = w / 2 / _vkx, w / 2 / _ky
    return [[cx - a, cy - b], [cx - a, cy + b], [cx + a, cy + b], [cx + a, cy - b], [cx - a, cy - b]]


_vwet = _vnodes[len(_vnodes) // 2]   # this node is in a lake
_veast = _vw + 3000 / _vkx   # each lake on the side of its node away from the nearer outer edge (holes stay inside)
_vholes = [_lake(*map_data.grid_node(*_vwet))] + [
    _lake(map_data.grid_node(i, j)[0] + (1 if (_veast - map_data.grid_node(i, j)[0]) * _vkx > 450 else -1) * (85 + 125) / _vkx,
          map_data.grid_node(i, j)[1]) for i, j in _vnodes if (i, j) != _vwet]
_vpoly = [_vout] + _vholes
_vpm = [[[x * _vkx, y * _ky] for x, y in r] for r in _vpoly]
_saved_hole = map_data.PUB_GRID_HOLE_M
map_data.PUB_GRID_HOLE_M = map_data.PUB_GRID_MIN_M
try:
    _vold = map_data.public_grid([[_vpoly]], [])
finally:
    map_data.PUB_GRID_HOLE_M = _saved_hole
_vgrid = map_data.public_grid([[_vpoly]], [])
_vxy = [(p[0] * _vkx, p[1] * _ky) for p, _ in _vgrid]
check(len(_vnodes) >= 20 and not _vold and len(_vgrid) == len(_vnodes) - 1
      and tuple(map_data.grid_node(*_vwet)) not in {tuple(p) for p, _ in _vgrid}
      and all(map_data._sdist(x, y, [h]) <= -(map_data.PUB_GRID_HOLE_M - 1) for x, y in _vxy for h in _vpm[1:])
      and all(map_data._sdist(x, y, _vpm[:1]) >= map_data.PUB_GRID_MIN_M - 1 for x, y in _vxy)
      and all(map_data._sdist(x, y, _vpm) > 0 for x, y in _vxy)
      and len(map_data.grid_ok([[_vpoly]], _vgrid)) == len(_vgrid),
      f"map_data.public_grid (PL2v): lake holes need only PUB_GRID_HOLE_M, never a point on the water: {len(_vnodes)} deep "
      f"nodes, old rule {len(_vold)}, now {len(_vgrid)}")
# A hole holding a land parcel (a private inholding) keeps the full PUB_GRID_MIN_M; a lake or road placeholder parcel
# (FIPS + letters) doesn't count as land. Land = land_points() of the parcel features, by their box centers.


def _vsq(cx, cy, w=60):
    a_, b_ = w / 2 / _vkx, w / 2 / _ky
    return {"type": "Polygon", "coordinates": [[[cx - a_, cy - b_], [cx + a_, cy - b_], [cx + a_, cy + b_], [cx - a_, cy + b_],
                                                [cx - a_, cy - b_]]]}


_vctr = [((min(q[0] for q in h) + max(q[0] for q in h)) / 2, (min(q[1] for q in h) + max(q[1] for q in h)) / 2) for h in _vholes]
_vpriv = map_data.land_points([(f"125P{k}", None) for k in range(len(_vctr))] + [("", None)],
                              [_vsq(*c) for c in _vctr] + [_vsq(*_vctr[0])])
_vwater = map_data.land_points([("125LAKE", None), ("125DEEDED ROW", None)] * (len(_vctr) // 2 + 1),
                               [_vsq(*c) for c in _vctr])
_vin = map_data.land_points([(f"125P{k}", None) for k in range(len(_vctr) // 2)], [_vsq(*c) for c in _vctr[:len(_vctr) // 2]])
_vg_priv = map_data.public_grid([[_vpoly]], [], _vpriv)
_vg_water = map_data.public_grid([[_vpoly]], [], _vwater)
_vg_half = map_data.public_grid([[_vpoly]], [], _vin)
check(not _vg_priv and _vg_water == _vgrid and 0 < len(_vg_half) < len(_vgrid)
      and sum(len(v) for v in _vpriv.values()) == len(_vctr) + 1 and not _vwater,
      f"map_data.public_grid (PL2v): holes with a private parcel keep PUB_GRID_MIN_M (no point), lake / road placeholders "
      f"don't count as land: {len(_vg_priv)} {len(_vg_water)} {len(_vg_half)} of {len(_vgrid)}")
# PR #59 review: an L-shaped private inholding whose box center lies on the public land around it (in the notch) still
# counts as land (a point inside the parcel: its pole), so no grid point comes within PUB_GRID_MIN_M of it; other
# placeholders (053UNIDENTIFIED: a normal parcel to the page) count as land too, only water / right-of-way ones don't.
_lx0, _ly0 = -89.5, 46.0
_lout = [[_lx0, _ly0], [_lx0 + 0.1, _ly0], [_lx0 + 0.1, _ly0 + 0.07], [_lx0, _ly0 + 0.07], [_lx0, _ly0]]
_lkx = 111320 * math.cos(math.radians(46.035))


def _lshape(ox, oy):
    cx, cy = _lx0 + 0.05 + ox, _ly0 + 0.035 + oy
    return [[cx, cy], [cx + 0.012, cy], [cx + 0.012, cy + 0.003], [cx + 0.003, cy + 0.003], [cx + 0.003, cy + 0.009],
            [cx, cy + 0.009], [cx, cy]]


_lbad = []
for _li in range(40):
    _L = _lshape(_li * 0.0003, _li * 0.00021)
    _bc = ((min(q[0] for q in _L) + max(q[0] for q in _L)) / 2, (min(q[1] for q in _L) + max(q[1] for q in _L)) / 2)
    for _pid in ("053123456789", "053UNIDENTIFIED"):
        _lland = map_data.land_points([(_pid, None)], [{"type": "Polygon", "coordinates": [_L]}])
        _lpts = map_data.public_grid([[[_lout, list(reversed(_L))]]], [], _lland)
        _lm = [[[x * _lkx, y * _ky] for x, y in _L]]
        _near = [p for p, _ in _lpts if -map_data._sdist(p[0] * _lkx, p[1] * _ky, _lm) < map_data.PUB_GRID_LAND_M - 1]
        if _near or map_data._open_hole(list(reversed(_L)), _lland) or map_data._in_ring(*_bc, _L):
            _lbad.append((_li, _pid[3:6], len(_near)))
check(not _lbad and map_data.open_pid("125LAKE") and map_data.open_pid("053DEEDED ROW") and not map_data.open_pid("053UNIDENTIFIED")
      and not map_data.open_pid("053123456789") and not map_data.open_pid(""),
      f"map_data.land_points (PL2v): an L-shaped inholding (box center outside it) and an UNIDENTIFIED placeholder keep "
      f"the full distance; only water / right-of-way placeholders are open: {_lbad[:3]}")
check("land = land_points(parcels, geoms)" in _mdsrc and "public_grid(polys, [s[1] for s in spots], land, water)" in _mdsrc,
      "map_data.ownership (PL2v): the label grid gets the county's land parcels (inholdings keep the full distance)")
# PL2w (QA 2026-12-05, Vilas): phone views at z14.5-15 had no public label (lattice nodes ~150-170 m from the shape's
# edge, under the old 200 m rule, or on a lake), and a pole label sat ~135 m into a lake that's inside the state tax
# parcel (not a hole). Now: PUB_GRID_MIN_M 100 m, PUB_GRID_POLE 0.35 steps, and poles / grid points kept off the basemap's
# water, read from the county's own Protomaps extract (water_index: a stdlib PMTiles v3 + vector tile reader).
check(map_data.PUB_GRID_MIN_M <= 100 and map_data.PUB_GRID_POLE <= 0.4 and map_data.PUB_GRID_LAND_M >= 200
      and "spots = dry_spots(polys, spots, water, dry_budget, pole_cnt)" in _mdsrc and "ok = grid_ok(polys, cand, water)" in _mdsrc
      and "water = water_index(out / r_base, cfg[\"bbox\"])" in _mdsrc and "pub_cache, water)" in _mdsrc
      and "                                              fips, say, pub_cache, water)" in _mdsrc,
      "map_data (PL2w): 100 m from the edge, 0.35 steps from a pole, the county's basemap water passed to the dry run "
      "and the live ownership build (poles moved off water, grid points not on it)")


def _pl2w_varint(n):
    b = bytearray()
    while True:
        b.append((n & 0x7f) | (0x80 if n > 0x7f else 0))
        n >>= 7
        if not n:
            return bytes(b)


def _pl2w_field(f, v):
    """protobuf: f bytes (length-delimited) or an int (varint)."""
    if isinstance(v, int):
        return _pl2w_varint(f << 3) + _pl2w_varint(v)
    return _pl2w_varint(f << 3 | 2) + _pl2w_varint(len(v)) + v


def _pl2w_tile(layers):
    """A Mapbox vector tile: {layer: [polygon rings in tile px (exterior clockwise on screen, holes counter-clockwise)]}."""
    out = b""
    for name, polys in layers.items():
        lb = _pl2w_field(15, 2) + _pl2w_field(1, name.encode())
        for rings in polys:
            cmds, cx, cy = [], 0, 0
            for ring in rings:
                pts = ring[:-1]
                for k, (x, y) in enumerate(pts):
                    if k < 2:
                        cmds.append(9 if k == 0 else (2 | (len(pts) - 1) << 3))
                    cmds += [((x - cx) << 1) ^ ((x - cx) >> 31), ((y - cy) << 1) ^ ((y - cy) >> 31)]
                    cx, cy = x, y
                cmds.append(15)
            lb += _pl2w_field(2, _pl2w_field(3, 3) + _pl2w_field(4, b"".join(_pl2w_varint(c) for c in cmds)))
        out += _pl2w_field(3, lb + _pl2w_field(5, 4096))
    return out


def _pl2w_pmtiles(tiles, gz=True):
    """A PMTiles v3 file holding {(z, x, y): tile bytes} (one root directory, tiles gzipped)."""
    import gzip, struct as _st
    ents = sorted((map_data.pm_tileid(*k), gzip.compress(v) if gz else v) for k, v in tiles.items())
    data, offs = b"", []
    for _, b in ents:
        offs.append(len(data))
        data += b
    d = _pl2w_varint(len(ents))
    last = 0
    for t, _ in ents:
        d += _pl2w_varint(t - last)
        last = t
    d += b"".join(_pl2w_varint(1) for _ in ents) + b"".join(_pl2w_varint(len(b)) for _, b in ents)
    d += b"".join(_pl2w_varint(o + 1) for o in offs)
    head = b"PMTiles\x03" + _st.pack("<11Q", 127, len(d), 127 + len(d), 0, 127 + len(d), 0, 127 + len(d), len(data),
                                       len(ents), len(ents), len(ents))
    head += bytes([0, 1, 2 if gz else 1, 1, 0, 15]) + b"\0" * (127 - len(head) - 6)
    return head + d + data


# A Vilas-like case on the real lattice at 46.0 N: a 4 x 3 km state block (one shape) with a 1.4 km lake inside it that
# ISN'T a hole (it's in the tax parcel) right on the block's pole, an island in the lake, and a 360 m wide public strip
# along a lattice column (every node ~180 m from both edges: none under the old 200 m rule).
_wz = 13
_wx, _wy = map_data.tile_xy(_wz, 46.0, -89.70)
_wn = 2 ** _wz


def _w_ll(px, py):
    return [(_wx + px / 4096) / _wn * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (_wy + py / 4096) / _wn))))]


def _w_px(lon, lat):
    return [round(((lon + 180) / 360 * _wn - _wx) * 4096),
            round(((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * _wn - _wy) * 4096)]


_wkx = 111320 * math.cos(math.radians(46.0))
_wc = _w_ll(2048, 2048)   # the tile's center
_wblk = [[[_wc[0] - 2000 / _wkx, _wc[1] - 1500 / _ky], [_wc[0] + 2000 / _wkx, _wc[1] - 1500 / _ky],
          [_wc[0] + 2000 / _wkx, _wc[1] + 1500 / _ky], [_wc[0] - 2000 / _wkx, _wc[1] + 1500 / _ky],
          [_wc[0] - 2000 / _wkx, _wc[1] - 1500 / _ky]]]
_wpole = map_data.group_spots([[_wblk]])[0][1]


def _w_sq(cx, cy, half_m, cw=True):
    a_, b_ = half_m / _wkx, half_m / _ky
    r = [[cx - a_, cy + b_], [cx + a_, cy + b_], [cx + a_, cy - b_], [cx - a_, cy - b_], [cx - a_, cy + b_]]
    return [_w_px(*q) for q in (r if cw else r[::-1])]   # clockwise on screen (y down) = an exterior ring


_wlake = [_w_sq(*_wpole, 700), _w_sq(_wpole[0], _wpole[1], 80, cw=False)]   # the lake + an island in it
_wpm = Path(_tf.mkdtemp()) / "base-125.pmtiles"
_wpm.write_bytes(_pl2w_pmtiles({(_wz, _wx, _wy): _pl2w_tile({"water": [_wlake], "roads": [[_w_sq(_wc[0], _wc[1] + 0.01, 50)]]})}))
_wbbox = [_wc[0] - 0.05, _wc[1] - 0.03, _wc[0] + 0.05, _wc[1] + 0.03]
try:
    _W = map_data.water_index(_wpm, _wbbox)
    _werr = None
except Exception as _e:   # noqa: BLE001
    _W, _werr = None, f"{type(_e).__name__}: {_e}"
check(_W is not None and len(_W["polys"]) == 1 and map_data.in_water(_W, *_wpole) is False   # the island
      and map_data.in_water(_W, _wpole[0] + 300 / _wkx, _wpole[1]) and not map_data.in_water(_W, _wpole[0] + 900 / _wkx, _wpole[1])
      and not map_data.in_water(_W, _wc[0], _wc[1] + 0.01),
      f"map_data.water_index (PL2w): reads the water layer (only) of a PMTiles v3 extract, lake and island right: "
      f"{_werr or (_W and len(_W['polys']))}")
_wbad = _wpm.with_name("bad.pmtiles")
_wbad.write_bytes(b"NEWBASE")
try:
    map_data.water_index(_wbad, _wbbox)
    _wraise = None
except (OSError, *map_data.PUB_GRID_ERRORS) as _e:
    _wraise = type(_e).__name__
check(_wraise == "ValueError", f"map_data.water_index (PL2w): a file that isn't PMTiles raises a ValueError: {_wraise}")
if _W is not None:
    # OL1: a grid point's room is also capped by basemap water (a lake inside the tax parcel isn't a hole): 1000 m east
    # of the lake's center is ~1000 m from the block's edge but ~300 m from the shore; on the lake it's 0.
    _wr = [[_wpole[0] + 1000 / _wkx, _wpole[1]], [_wpole[0] + 300 / _wkx, _wpole[1]]]
    _wrr, _wrd = map_data.grid_room([[_wblk]], _wr), map_data.grid_room([[_wblk]], _wr, _W)
    check(_wrr[0] >= 800 and _wrd == [280, 0], f"map_data.grid_room: room capped by basemap water (OL1): {_wrr} {_wrd}")
    # The pole: off the water (on the island it would have 80 m; the shore beats it), still inside the block.
    _wsp = map_data.group_spots([[_wblk]])
    _wdry = map_data.dry_spots([[_wblk]], _wsp, _W)
    _wdx = _wdry[0][1] if _wdry else None
    check(map_data.in_water(_W, *_wpole) is False and len(_wdry) == 1 and _wdx is not None
          and not map_data.in_water(_W, *_wdx) and map_data._sdist(_wdx[0] * _wkx, _wdx[1] * _ky, [[[x * _wkx, y * _ky] for x, y in _wblk[0]]]) > 0,
          f"map_data.dry_spots (PL2w): a dry pole (here on the island) stays dry inside its shape: {_wdry}")
    _wsp2 = [(0, [_wpole[0] + 300 / _wkx, _wpole[1]], 1500.0)]   # a pole in the lake
    _wdry2 = map_data.dry_spots([[_wblk]], _wsp2, _W)
    check(len(_wdry2) == 1 and not map_data.in_water(_W, *_wdry2[0][1]) and _wdry2[0][2] >= map_data.LABEL_MIN_M
          and map_data._sdist(_wdry2[0][1][0] * _wkx, _wdry2[0][1][1] * _ky, [[[x * _wkx, y * _ky] for x, y in _wblk[0]]]) > 0
          and map_data.dry_spots([[_wblk]], _wsp2, None) == _wsp2
          and map_data.dry_spots([[_wblk]], _wsp2, _W, {"left": 0}) == []
          and map_data.dry_spots([[_wblk]], _wdry, _W, {"left": 0}) == _wdry
          and map_data.shore_m(_W, *_wdry2[0][1]) >= map_data.PUB_GRID_HOLE_M,
          f"map_data.dry_spots (PL2w): a pole on a lake inside the tax parcel moves to dry land in its shape (no water "
          f"index: unchanged; out of work budget: dropped, a dry one kept): {_wdry2}")
    # A pole on land but 30 m from the lake's shore moves too (its label would sit across the water), to >= 70 m.
    _wshore = [(0, [_wpole[0] + 730 / _wkx, _wpole[1]], 900.0)]
    _wds = map_data.dry_spots([[_wblk]], _wshore, _W)
    _wc1, _wc2, _wc3 = {}, {}, {}
    _wds1 = map_data.dry_spots([[_wblk]], _wshore, _W, {"left": 10 ** 12}, _wc1)
    _wds0 = map_data.dry_spots([[_wblk]], _wshore + _wsp2, _W, {"left": 0}, _wc2)
    _wtiny = map_data.dry_spots([[_wblk]], _wsp2, _W, {"left": 4 * map_data.DRY_STEPS * 6}, _wc3)   # shape alone, no water
    check(not map_data.in_water(_W, *_wshore[0][1]) and 25 < map_data.shore_m(_W, *_wshore[0][1]) < 35
          and len(_wds) == 1 and map_data.shore_m(_W, *_wds[0][1]) >= map_data.PUB_GRID_HOLE_M
          and _wds1 == _wds and _wc1 == {"moved": 1}
          and _wds0 == _wshore and _wc2 == {"nobudget": 2, "dropped": 1}
          and _wtiny == [] and _wc3 == {"nobudget": 1, "dropped": 1},
          f"map_data.dry_spots (PL2w): a pole 30 m from a shore moves inland; out of budget a dry one stays put and a wet "
          f"one is dropped (counted); the budget counts the water in the shape's box too: {_wds} {_wc1} {_wc2} {_wc3}")
    # Counts reach the log line and the assemble totals (with a warning when poles went unmoved for budget).
    _wl = map_data.own_line(map_data.own_nums({"pub": 0, "pubmulti": 0, "exempt": 0, "phid": 0}, 1,
                                              {"polemove": 3, "poledrop": 2, "polenobudget": 1}))
    _wpl = io.StringIO()
    with contextlib.redirect_stdout(_wpl):
        map_data.print_lines([{"lines": [{"k": "own", **map_data.own_nums({"pub": 0, "pubmulti": 0, "exempt": 0, "phid": 0},
                                                                          1, {"polenobudget": 2})}]}] * 2)
    check("3 public poles moved off water" in _wl and "2 public poles dropped" in _wl and "1 public poles near water not moved" in _wl
          and "::warning::ownership lines: 4 public poles near water not moved" in _wpl.getvalue(),
          f"map_data.own_line / print_lines (PL2w): pole counts in the log and totalled with a warning: {_wl[-200:]} {_wpl.getvalue()[-200:]}")
    # pm_tile keeps parsed directories in the dict it's given (water_index reads hundreds of tiles per county).
    _wdirs = {}
    with open(_wpm, "rb") as _wf:
        _whead = _wf.read(127)
        _wt1 = map_data.pm_tile(_wf, _whead, _wz, _wx, _wy, _wdirs)
        _wf.seek(0)
        _wt2 = map_data.pm_tile(_wf, _whead, _wz, _wx, _wy, _wdirs)
        _wt3 = map_data.pm_tile(_wf, _whead, _wz, _wx + 1, _wy, _wdirs)
    check(_wt1 and _wt1 == _wt2 and _wt3 is None and len(_wdirs) == 1,
          f"map_data.pm_tile (PL2w): directories parsed once and reused; a missing tile is None: {len(_wdirs)}")
    # Grid: no node on the lake or within PUB_GRID_HOLE_M of its shore (the island's nodes too), none near a pole;
    # grid_ok drops a wet point it's handed.
    _wg = map_data.public_grid([[_wblk]], [_wdry[0][1]], None, _W)
    _wg0 = map_data.public_grid([[_wblk]], [_wdry[0][1]])
    _wlk = [[[x * _wkx, y * _ky] for x, y in (_w_ll(*q) for q in r)] for r in _wlake]
    _wwet = [p for p, _ in _wg0 if map_data.in_water(_W, *p)]
    check(_wg and _wwet and not any(map_data.in_water(_W, *p) for p, _ in _wg)
          and all(abs(map_data._sdist(p[0] * _wkx, p[1] * _ky, _wlk)) >= map_data.PUB_GRID_HOLE_M - 1 for p, _ in _wg)
          and len(_wg) < len(_wg0)
          and len(map_data.grid_ok([[_wblk]], _wg0, _W)) == len(_wg0) - len(_wwet)
          and len(map_data.grid_ok([[_wblk]], _wg, _W)) == len(_wg),
          f"map_data.public_grid / grid_ok (PL2w): no grid point on basemap water or within PUB_GRID_HOLE_M of its shore: "
          f"{len(_wg)} of {len(_wg0)} nodes, {len(_wwet)} wet without the water index")
# The narrow strip: a 360 m wide public strip centred on a lattice column, 6 km long. Under the old 200 m rule no node;
# now one every ~500 m, so a portrait phone view (390 x 700 px) at z14.5 and z15 centred anywhere on the strip holds a
# label (QA's -89.70,46.00 z15 case: the node there was ~170 m from the edge).
_scol = math.ceil(-89.70 / map_data.PUB_GRID_DLON) * map_data.PUB_GRID_DLON
_sstrip = [[[_scol - 180 / _wkx, 45.97], [_scol + 180 / _wkx, 45.97], [_scol + 180 / _wkx, 45.97 + 6000 / _ky],
            [_scol - 180 / _wkx, 45.97 + 6000 / _ky], [_scol - 180 / _wkx, 45.97]]]
_ssp = [s[1] for s in map_data.group_spots([[_sstrip]])]
_sg = map_data.public_grid([[_sstrip]], _ssp)
_saved_min = map_data.PUB_GRID_MIN_M
map_data.PUB_GRID_MIN_M = 200
try:
    _sg_old = map_data.public_grid([[_sstrip]], _ssp)
finally:
    map_data.PUB_GRID_MIN_M = _saved_min
_smiss = []
for _zh in (14.5, 15):
    _pts = [p for p, g in _sg if g >= _lblg(_zh)] + _ssp
    _mpp = 40075016 * math.cos(math.radians(46.0)) / (512 * 2 ** _zh)
    _hh = 350 * _mpp / _ky
    for _k in range(0, 50):
        _cy = 45.97 + 400 / _ky + _k * (5200 / _ky) / 49
        if not any(abs(p[1] - _cy) <= _hh and abs(p[0] - _scol) * _wkx <= 195 * _mpp for p in _pts):
            _smiss.append((_zh, round(_cy, 4)))
check(not _sg_old and len(_sg) >= 9 and not _smiss and len(map_data.grid_ok([[_sstrip]], _sg)) == len(_sg),
      f"map_data.public_grid (PL2w): a 360 m public strip gets a label in every phone view at z14.5-15 (none with the "
      f"old 200 m): {len(_sg_old)} old, {len(_sg)} now, misses {_smiss[:3]}")
# Published only with names: a live build has own-053.pmtiles in the manifest; names off / withheld -> none.
_b = _fake_build(_s([("FAKE01", "JACKSON")]), True, _fake_site("K1"))
check("own-053.pmtiles" in _b[1] and _b[2]["counties"][0].get("own") == "own-053.pmtiles" and _b[2]["counties"][0].get("api") == 1,
      "map_data.main: a names-live build publishes the ownership file own-053.pmtiles (with the names API marker)")
for _supp, _live, _why in ((_s([]), False, "names are off"), (_s([("FAKE99", "JACKSON")]), True, "names are withheld")):
    _b = _fake_build(_supp, _live, _fake_site("K1"))
    check(not any(n.startswith("own-") for n in _b[1]) and _b[2]["counties"][0].get("own") is None,
          f"map_data.main: no ownership lines when {_why} (tax-parcel lines unchanged)")
_osite = _fake_site("K1")
_om = json.loads(_osite["L/manifest.json"])
_om["counties"][0]["ids_kind"] = "all"   # NA7a: a names county's ids file lists every parcel too
_osite["L/manifest.json"] = json.dumps(_om).encode()
check(_restore(_osite, "K1")[1] == sorted(["base-053.pmtiles", "ids-053.json", "manifest.json", "overlays-053.pmtiles",
                                           "own-053.pmtiles"])
      and "own-053.pmtiles" not in _restore(_osite, "")[1] and _restore(_osite, "")[0] == "restored-no-names",
      "map_data.restore: the ownership file is restored only together with its names API marker")
try:
    _d = Path(_tf.mkdtemp())
    (_d / "own-053.pmtiles").write_bytes(b"x")
    (_d / "manifest.json").write_text(json.dumps({"files": {"own-053.pmtiles": {}}}))
    map_data.guard(_d, names_ok=False)
    check(False, "map_data.guard: an ownership file must fail the last-line check unless names are allowed")
except map_data.Fail:
    pass
# NA7bc guard: own only next to its county's api marker; api only exactly 1, only with names allowed and in NAMES_COUNTIES.
for _cnt, _fl, _ok, _nf, _why in (
        ({"fips": "053", "api": 1, "api_run": "100-1", "own": "own-053.pmtiles", "ids": "ids-053.json", "ids_kind": "all"},
         ["own-053.pmtiles", "ids-053.json"], True, {"053"}, None),   # S46 C2: with its all-parcels index
        ({"fips": "053", "api": 1, "api_run": "100-1", "own": "own-053.pmtiles"}, ["own-053.pmtiles"], True, {"053"},
         "the marker without an all-parcels index (S46 C2)"),
        ({"fips": "053", "own": "own-053.pmtiles"}, ["own-053.pmtiles"], True, {"053"}, "an ownership file without the marker"),
        ({"fips": "053", "api": 1, "own": "own-081.pmtiles"}, ["own-081.pmtiles"], True, {"053", "081"}, "another county's ownership file"),
        ({"fips": "053", "api": True}, [], True, {"053"}, "api true instead of 1"),
        ({"fips": "053", "api": 2}, [], True, {"053"}, "api 2"),
        ({"fips": "053", "api": 1, "api_run": "100-1"}, [], False, {"053"}, "the marker while names aren't allowed"),
        ({"fips": "053", "api": 1, "api_run": "100-1"}, [], True, {"081"}, "the marker outside NAMES_COUNTIES"),
        ({"fips": "053", "api": 1, "ids": "ids-053.json", "ids_kind": "all"}, ["ids-053.json"], True, {"053"},
         "the marker without its api_run (fail closed: names-publish can't check what serves it)"),
        ({"fips": "053", "api": 1, "api_run": "abc", "ids": "ids-053.json", "ids_kind": "all"}, ["ids-053.json"], True,
         {"053"}, "a malformed api_run"),
        ({"fips": "053", "api_run": "100-1"}, [], True, {"053"}, "an api_run without the marker"),
        ({"fips": "053", "names": "names-053-0123456789ab.json"}, ["names-053-0123456789ab.json"], True, {"053"}, "a names file")):
    _d = Path(_tf.mkdtemp())
    for _n in _fl:
        (_d / _n).write_bytes(b'["053A","053B"]' if _n.startswith("ids-") else b"x")
    (_d / "manifest.json").write_text(json.dumps({"counties": [_cnt], "files": {n: {} for n in _fl}}))
    try:
        map_data.guard(_d, names_ok=_ok, names_fips=_nf)
        check(_why is None, f"map_data.guard (NA7bc): must refuse {_why}")
    except map_data.Fail as _e:
        check(_why is not None, f"map_data.guard (NA7bc): refused a good names API county {_cnt} ({_e})")
# Page: ownership lines are the property lines when present (tax parcels faint from TAXZ 15, no grid), the tapped
# ownership shape gets the dashed property outline, owner labels only from the verified names file.
check("const PZ=10,TAXZ=15,OWNZ=13;" in mp_src and "filter:['!',ownIn()],minzoom:PZ," in mp_src and "{id:'parcel-tax-line',type:'line',source:'ov','source-layer':'parcel',filter:ownIn(),minzoom:TAXZ," in mp_src
      and "{id:'own-line',type:'line',source:'own','source-layer':'own',minzoom:PZ,filter:['>',['get','o'],0]," in mp_src
      and "{id:'hl-own',type:'line',source:'own','source-layer':'own',filter:hlFilter(HL.own)," in mp_src
      and "OWNF=new Set(have.filter(c=>apiOn(c)&&c.own&&MAN.files[c.own]).map(c=>c.fips));OWN=OWNF.size?'own':'';" in mp_src and "const f=k==='base'?c.base:k==='ov'?c.overlays:(apiOn(c)&&c.own);" in mp_src
      and "const apiOn=c=>!!c&&c.api===1;" in mp_src
      and "label:'Property lines',ids:['own-line','parcel-line','parcel-tax-line','own-label']" in mp_src,
      "map page: ownership lines are the property lines (only with names), tax parcels faint from z15, tapped property outlined")
check("{id:'own-label',type:'symbol',source:'ownlbl',minzoom:OWNZ" in mp_src and "'text-field':['get','t']" in mp_src
      and "'text-allow-overlap':false" in mp_src and "'text-transform':'uppercase'" in mp_src
      and "async function loadNames(db,m,c){NAMES.delete(c.fips);LBLN++;refreshLabels();try{await namesFile(db,m,c)}finally{LBLN++;refreshLabels()}}" in mp_src
      and "map.on('idle',()=>{namesInView();refreshLabels()});map.on('sourcedata',ownTile);" in mp_src
      and mp_src.count("ownLabels(") == 3,
      "map page: owner labels are a symbol layer (text field, no HTML, collisions dropped) built only by ownLabels from "
      "NAMES, refreshed (cleared first) by every loadNames")
if node:
    _a = mp_src.index("const REMOVAL_EMAIL=")
    _b2 = mp_src.index("function dnrCard(")
    _gf = re.search(r"async function getFile\(.*?\n\}\n", mp_src, re.S).group(0)
    _js = ("globalThis.window=globalThis;\nlet map=null,OWN='',OWNF=new Set(),MAN=null;\n" + "\n".join(re.search(p, mp_src).group(0) for p in
           (r"const esc=[^\n]*", r"const val=[^\n]*", r"const hex=[^\n]*", r"const PZ=[^\n]*", r"const apiOn=[^\n]*")) +"\nconst DATA='https://x.test/map/data/';\n" + _gf + "\n"
           + mp_src[_a:mp_src.index("\n", _b2)].replace("const NAMES_FILES=false;", "const NAMES_FILES=true;") + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
const keepNames=()=>true;
const STORE=new Map();const SITE={};
const tx=(db,mode,fn)=>{const s={get:k=>({result:STORE.get(k)}),put:v=>{STORE.set(v.file,v);return {}},delete:k=>{STORE.delete(k);return {}},
  getAllKeys:()=>({result:[...STORE.keys()]})};const q=fn(s);return Promise.resolve(q?q.result:undefined)};
globalThis.fetch=async u=>{const k=u.split('/').pop();if(!(k in SITE))return {ok:false,status:404};
  const b=new TextEncoder().encode(SITE[k]);return {ok:true,status:200,body:null,arrayBuffer:async()=>b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength)}};
const sha=async s=>hex(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(s)));
const NF='names-053-0123456789ab.json',A='053000000010',B='053000000011',GONE='053000000012',RED='053000000013';
SITE[NF]=JSON.stringify({[A]:['SMITH JOHN','SMITH JANE'],[B]:['<b>DOE</b>']});
const man=async(fresh,names=NF)=>({fresh,counties:[{fips:'053',base:'b.pmtiles',overlays:'o.pmtiles',own:names?'own-053.pmtiles':null,names}],
  files:Object.assign({'b.pmtiles':{},'o.pmtiles':{}},names?{[names]:{bytes:new TextEncoder().encode(SITE[names]).length,sha256:await sha(SITE[names])}}:{})});
const pt=(p,x,y)=>({properties:{p,d:400},geometry:{type:'Point',coordinates:[x,y]}});
const PTS=[pt(A,-90.8,44.3),pt(A,-90.8,44.3),pt(A,-90.800006,44.299994),pt(A,-90.79997,44.30004),pt(A,-90.7,44.3),pt(B,-90.6,44.3),pt(GONE,-90.5,44.3),pt(RED,-90.4,44.3),{properties:{},geometry:{type:'Point',coordinates:[0,0]}}];
let SET=null,Z=14;map={getSource:k=>k==='ownlbl'?{setData:d=>{SET=d}}:undefined,getZoom:()=>Z,
  getBounds:()=>({getWest:()=>-91,getSouth:()=>44.2,getEast:()=>-90.3,getNorth:()=>44.4}),querySourceFeatures:(s,o)=>s==='own'&&o.sourceLayer==='ownpt'?PTS:[]};OWN='pmtiles://own-053.pmtiles';
const txt=()=>SET?SET.features.map(f=>f.properties.t).sort():null;
(async()=>{
  refreshLabels();t('no names, no labels',SET&&SET.features.length===0);
  await loadNames('db',await man(true),(await man(true)).counties[0]);
  t('labels from names, one per point (tile / zoom copies a few cm off dropped, MB-L1)',JSON.stringify(txt())===JSON.stringify(['<b>DOE</b>','SMITH JOHN & SMITH JANE','SMITH JOHN & SMITH JANE']));
  t('only text props + placement order',SET.features.every(f=>Object.keys(f.properties).join()==='t,r,k,m'&&[0,1,2].includes(f.properties.r)&&f.properties.k===f.properties.r*1e4+9599&&f.properties.m>0));
  t('removed / redacted never labelled',!SET.features.some(f=>/0012|0013/.test(JSON.stringify(f))));
  // Expired: offline (stored manifest) more than 30 days after the last fresh confirmation -> no labels.
  const stale=await man(false);STORE.get(NF).fetched=Date.now()-31*864e5;await loadNames('db',stale,stale.counties[0]);
  t('expired, no labels',!NAMES.size&&SET.features.length===0);
  // Back on, then the kill switch (manifest names null) clears the label source.
  const on=await man(true);await loadNames('db',on,on.counties[0]);t('back on',SET.features.length===3);
  const off=await man(true,null);await loadNames('db',off,off.counties[0]);
  t('kill switch clears labels',!NAMES.size&&SET.features.length===0&&!STORE.has(NF));
  // A bad checksum: no names, no labels.
  const m2=await man(true);SITE[NF]=SITE[NF].replace('SMITH','SMYTH');await loadNames('db',m2,m2.counties[0]);
  t('checksum, no labels',SET.features.length===0);
  console.log(JSON.stringify(r));
})().catch(e=>console.log(JSON.stringify(['threw '+e])));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mb16.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: mb16 owner-label tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")
    # MB-L4: Milwaukee has ~95k label points; refreshLabels sent all of them (~12 MB, JSON-compared) on every idle and froze
    # the page for up to 2.6 s on a phone. With the real refreshLabels on a 95k-point fixture: labels only for the view plus
    # its margin, at most one per 32 x 12 px cell of a grid fixed to the map (pans up, down and sideways keep the labels
    # of points that stay in view), an idle with nothing changed does no work, a pan, an own tile of the zoom in use or
    # loadNames rebuilds (cached tiles come back without an event), built from OWNZ - .5, below that or without names
    # the source is emptied once.
    _js4 = ("const PZ=10,TAXZ=15,OWNZ=13;\nlet OWN='own',OWNF=new Set(),MAN=null,DB=null;const meets=()=>false;\n"
            + re.search(r"const apiOn=[^\n]*", mp_src).group(0) + "\n"
            + mp_src[mp_src.index("const NAMES=new Map()"):mp_src.index("// The one owner path.")].replace("const NAMES_FILES=false;", "const NAMES_FILES=true;") + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
let view={w:-87.995,s:43.04,e:-87.935,n:43.09},Z=13,SET=null,SETS=0,Q=0;
const PTS=[],names={};let seed=1;const rnd=()=>(seed=(seed*16807)%2147483647)/2147483647;
for(let i=0;i<95000;i++){const p='079'+String(1e8+i);if(i%7)names[p]=['OWNER '+i];
  PTS.push({properties:{p,d:Math.round(20+600*rnd())},geometry:{type:'Point',coordinates:[-88.05+0.17*rnd(),42.99+0.14*rnd()]}})}
map={getSource:k=>k==='ownlbl'?{setData:d=>{SET=d;SETS++}}:undefined,getZoom:()=>Z,
  getBounds:()=>({getWest:()=>view.w,getSouth:()=>view.s,getEast:()=>view.e,getNorth:()=>view.n}),
  querySourceFeatures:(s,o)=>{Q++;return s==='own'&&o.sourceLayer==='ownpt'?PTS:[]}};
NAMES.set('079',names);LBLG++;refreshLabels();
const inBox=(f,m)=>{const[x,y]=f.geometry.coordinates,dx=(view.e-view.w)*m,dy=(view.n-view.s)*m;
  return x>=view.w-dx&&x<=view.e+dx&&y>=view.s-dy&&y<=view.n+dy};
const named=PTS.filter(f=>inBox(f,0)&&names[f.properties.p]).length;
t('labels only near the view',SET.features.length>0&&SET.features.every(f=>inBox(f,.2501)));
t('thinned to screen cells (not every in-view point)',SET.features.length<named/2);
t('payload small (was ~12 MB)',JSON.stringify(SET).length<1e6);
t('every label is a named parcel',SET.features.every(f=>/^OWNER \d+$/.test(f.properties.t)));
const q=Q,n=SETS;refreshLabels();
t('idle with nothing changed does no work',Q===q&&SETS===n);
LBLG++;refreshLabels();t('a tile load rebuilds',Q===q+1&&SETS===n+1);
const lab=()=>new Map(SET.features.map(f=>[f.geometry.coordinates.join(),f.properties.t]));
const inner=(f,v)=>{const[x,y]=f.geometry.coordinates;return x>=v.w&&x<=v.e&&y>=v.s&&y<=v.n};
const same=(dx,dy,c)=>{const v0=view,m0=SET.features.filter(f=>inner(f,v0)).map(f=>f.geometry.coordinates.join()+f.properties.t).sort().join();
  view={w:v0.w+dx,s:v0.s+dy,e:v0.e+dx,n:v0.n+dy};refreshLabels();
  const m1=SET.features.filter(f=>inner(f,v0)).map(f=>f.geometry.coordinates.join()+f.properties.t).sort().join();t(c,m0.length>0&&m0===m1)};
same(0,.003,'pan up: labels that stay in view are unchanged (grid fixed to the map)');
same(0,-.0047,'pan down: labels unchanged');
same(.0031,0,'pan sideways: labels unchanged');
same(-.0013,.0021,'diagonal pan: labels unchanged');
t('a pan rebuilds (cached tiles fire no event)',Q>=q+5);
const q2=Q,g=LBLG,ev=z=>({sourceId:'own',tile:{tileID:{canonical:{z}}}});
ownTile(ev(12));ownTile({sourceId:'base',tile:{tileID:{canonical:{z:13}}}});t('only own tiles of the zoom in use count',LBLG===g);
ownTile(ev(13));t('an own tile of the zoom in use counts',LBLG===g+1);
Z=12.4;ownTile(ev(12));t('no count below OWNZ - .5',LBLG===g+1);
Z=12.6;refreshLabels();t('from OWNZ - .5: built ahead of the layer',SET.features.length>0&&Q===q2+1);
Z=13;refreshLabels();t('back at OWNZ',SET.features.length>0&&Q===q2+2);
LBLN++;refreshLabels();t('names changed: rebuilt',Q===q2+3);
Z=12.4;refreshLabels();t('below OWNZ - .5: emptied, no query',SET.features.length===0&&Q===q2+3);
const s2=SETS;refreshLabels();t('emptied once',SETS===s2);
Z=13;refreshLabels();t('back again',SET.features.length>0);
NAMES.clear();LBLG++;refreshLabels();t('no names, no labels',SET.features.length===0);
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mbl4.js"
        f.write_text(_js4, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: MB-L4 owner-label performance tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")
    # PL1: a merged public shape's label point (only class c + county f) is labelled with publicOwner's wording from the
    # tiles alone: no names file, no names API lookup (fetch never called), on both names paths; never for exempt, a
    # county whose names the manifest doesn't list (kill switch), or with the names API off.
    _js5 = ("const PZ=10,TAXZ=15,OWNZ=13;\nlet OWN='own',OWNF=new Set(['053']),DB=null;const meets=()=>false;\n"
            + re.search(r"const apiOn=[^\n]*", mp_src).group(0) + "\n"
            "let MAN={counties:[{fips:'053',name:'Jackson',api:1},{fips:'081',name:'Monroe'}]};\n"
            + "const TRIBAL=" + json.dumps(json.loads((ROOT / "data" / "wi-tribal.json").read_text(encoding="utf-8"))["areas"]) + ";\n"
            + mp_src[mp_src.index("let TRB=null;"):mp_src.index("return hit}") + len("return hit}")] + "\n"   # TL1 (pubLabel)
            + mp_src[mp_src.index("const NAMES=new Map()"):mp_src.index("// Placeholder STATEIDs")].replace("const NAMES_FILES=false;", "const NAMES_FILES=true;") + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};let F=0;globalThis.fetch=async()=>{F++;return {ok:false,status:500}};
const pt=(q,x,y)=>({properties:Object.assign({d:400},q),geometry:{type:'Point',coordinates:[x,y]}});
const PTS=[pt({c:'state',f:'053'},-90.8,44.3),pt({c:'cfl',f:'053'},-90.7,44.3),pt({c:'county',f:'053'},-90.6,44.3),pt({c:'fed',f:'053'},-90.65,44.25),
  pt({c:'exempt',f:'053'},-90.5,44.3),pt({c:'state',f:'081'},-90.45,44.3),pt({c:'state',f:'053',p:'053000000010'},-90.4,44.3),pt({p:'053000000011'},-90.35,44.3)];
let SET=null,Z=14;const map={getSource:k=>k==='ownlbl'?{setData:d=>{SET=d}}:undefined,getZoom:()=>Z,
  getBounds:()=>({getWest:()=>-91,getSouth:()=>44.2,getEast:()=>-90.3,getNorth:()=>44.4}),querySourceFeatures:(s,o)=>s==='own'&&o.sourceLayer==='ownpt'?PTS:[]};
const txt=()=>SET?SET.features.map(f=>f.properties.t).sort().join('|'):'';
const want='Jackson County|Jackson County Forest|State of Wisconsin|United States';
refreshLabels();t('names-file path, no names loaded: public labels from the tiles alone ('+txt()+')',txt()===want);
t('no lookup for public labels',F===0);
NAMES.set('053',{'053000000011':['DOE JANE'],'053000000010':['SECRET']});LBLN++;refreshLabels();
t('with names: owner labels too, a point with p is never worded as public ('+txt()+')',txt()==='DOE JANE|'+want.replace('State of Wisconsin','SECRET|State of Wisconsin'));
NAMES.clear();NAPI.on=true;NAPI.fips=new Set(['053']);LBLN++;refreshLabels();
t('names API path, no answers yet: public labels, no lookup ('+txt()+')',txt()===want&&F===0);
NAPI.off=true;LBLN++;refreshLabels();t('names API off: no labels',txt()==='');
NAPI.off=false;NAPI.on=false;NAPI.bad=true;LBLN++;refreshLabels();t('bad manifest check: public labels like owner ones (file path)',txt()===want);
NAPI.bad=false;delete MAN.counties[0].api;LBLN++;refreshLabels();t('county names off (kill switch): no public labels',txt()==='');
MAN.counties[0].api=true;LBLN++;refreshLabels();t('api must be exactly 1',txt()==='');
MAN.counties[0].api=1;OWNF=new Set();LBLN++;refreshLabels();t('no own file: no public labels',txt()==='');
t('one wording with the tap panel',publicOwner('cfl','Jackson')==='Jackson County Forest'&&publicOwner('county','Jackson')==='Jackson County'
  &&publicOwner('state','Jackson')==='State of Wisconsin'&&publicOwner('exempt','Jackson')===''&&(COUNTY='Monroe',publicOwner('cfl'))==='Monroe County Forest');
// PL2: label grid points (g) are drawn only from g >= floor(14.5 - the half-step zoom) (~145-290 px apart), the pole
// points (no g) always; the choice depends on the zoom only, so panning never swaps them.
t('lblGrid by zoom',[17,15,14.5,14,13.5,13,12.5,12,10].map(lblGrid).join()==='0,0,0,0,1,1,2,2,2'&&lblGrid(null)===0);
OWNF=new Set(['053']);MAN.counties[0].api=1;
const G=[pt({c:'cfl',f:'053'},-90.70,44.30)];for(let i=0;i<8;i++)G.push(pt({c:'cfl',f:'053',g:i%4===0?2:i%2===0?1:0},-90.75+i*.00625,44.32));
const at=z=>ownLabels(G,null,null,z,pubLabel).features.length;
t('grid points by zoom ('+[15,14,13.5,13,12.5].map(at)+')',at(15)===9&&at(14)===9&&at(13.5)===5&&at(13)===5&&at(12.5)===3);
const B=[-91,44.2,-90.3,44.4];t('with the map cells too',ownLabels(G,null,B,15,pubLabel).features.length===9&&ownLabels(G,null,B,12.5,pubLabel).features.length===3);
// PL2 review: owner names are placed before public labels (r 0 / 1 pole / 2 grid: own-label's symbol-sort-key and the feature order), so a public label never wins the collision pass over the owner label next door.
NAMES.set('053',{'053000000011':['DOE JANE']});const O=ownLabels([...G,pt({p:'053000000011'},-90.701,44.301)],nameOf,null,15,pubLabel).features;
t('owner names placed first ('+O.map(f=>f.properties.r)+')',O[0].properties.t==='DOE JANE'&&O[0].properties.r===0&&O.every((f,i)=>!i||O[i-1].properties.r<=f.properties.r)
  &&O.filter(f=>f.properties.r===1).length===1&&O.filter(f=>f.properties.r===2).length===8);
// OL1 (owner Dec 6, onX-like owner labels). Synthetic names only. Room = 2 d in screen px at the zoom and latitude:
// at 44.86 N z13 is ~6.77 m/px, so 64 px needs d >= ~217 m; from z16 only 28 px (z16: d >= ~12 m).
const CB=[-90,44.8,-89.8,44.9],cx=-89.931,cy=44.861;
const own=(p,d,x,y)=>({properties:d==null?{p}:{p,d},geometry:{type:'Point',coordinates:[x,y]}});
NAMES.set('073',{'073000000001':['ALPHA FARMS'],'073000000002':['BRAVO'],'073000000003':['CHARLIE'],'073000000004':['DELTA'],
  '073000000005':['ECHO ONE','ECHO TWO'],'073000000006':['FOXTROT ALPHA LONGNAME','FOXTROT BRAVO LONGNAME','FOXTROT C'],
  '073000000007':['G'.repeat(40)]});
const n1=(F,z,box)=>ownLabels(F,nameOf,box||null,z,null).features.map(f=>f.properties.t);
// A point without d (an own file built before OL1) keeps the old rules: always eligible (no room test), sorted after
// points with d, base size (m 0). A non-numeric d counts as none.
const OLD=ownLabels([own('073000000001',null,-89.93,44.86)],nameOf,null,13,null).features;
t('OL1: a point without d is still labelled, at any zoom',OLD.length===1&&OLD[0].properties.m===0&&OLD[0].properties.k===9999
  &&n1([own('073000000001',null,-89.93,44.86)],15).length===1&&n1([own('073000000001',null,-89.93,44.86)],null).length===1);
t('OL1: a non-numeric d counts as none',n1([own('073000000001','5',-89.93,44.86)],13).length===1&&n1([own('073000000001',true,-89.93,44.86)],13).length===1);
t('OL1: 64 px of room at z13',n1([own('073000000001',210,-89.93,44.86)],13).length===0&&n1([own('073000000001',225,-89.93,44.86)],13).length===1);
t('OL1: room grows with zoom',n1([own('073000000002',60,-89.93,44.86)],15).length===1&&n1([own('073000000002',60,-89.93,44.86)],14).length===0);
t('OL1: 28 px from z16',n1([own('073000000003',13,-89.93,44.86)],16).length===1&&n1([own('073000000003',10,-89.93,44.86)],16).length===0
  &&n1([own('073000000003',13,-89.93,44.86)],15.5).length===0);
// A group's floor point (b = 1, its deepest pole) skips the room test from z16: a 5 m strip lot at 42.5 N (~23 px at
// z17, under 28) keeps its only label; without b it can't show; below z16 the 64 px rule still holds for it.
const fl=(b,z)=>n1([{properties:Object.assign({p:'073000000003',d:5},b?{b:1}:{}),geometry:{type:'Point',coordinates:[-89.93,42.5]}}],z).length;
t('OL1: a d = 5 floor point at 42.5 N is labelled at z17 and z16 (not without b, not at z15)',fl(true,17)===1&&fl(true,16)===1&&fl(false,17)===0&&fl(true,15)===0
  &&lblRoom(5,42.5,17)<LBLFIT16);
t('OL1: room by latitude (same d, farther north = more px)',lblRoom(100,46.5,14)>lblRoom(100,43,14)&&Math.abs(lblRoom(100,0,0)*78271.517/2-100)<1e-9);
// The roomiest point wins a map cell (not the lowest parcel ID); an owner still beats a roomier public pole in its cell.
// A mixed file (old points without d next to new ones): a new point wins a shared cell, a lone old point keeps its
// label, new points sort first, and the room rule still drops a new point without room.
const MIX=ownLabels([own('073000000001',null,cx,cy),own('073000000004',300,cx+1e-5,cy+1e-5),own('073000000002',null,cx+.02,cy),
  own('073000000003',10,cx+.04,cy)],nameOf,CB,13,null).features;
t('OL1: mixed old and new points ('+MIX.map(f=>f.properties.t+':'+f.properties.k)+')',MIX.map(f=>f.properties.t).join('|')==='DELTA|BRAVO'
  &&MIX[0].properties.m>0&&MIX[1].properties.m===0&&MIX[1].properties.k===9999);
t('OL1: the most room wins a cell',n1([own('073000000001',300,cx,cy),own('073000000004',900,cx+1e-5,cy+1e-5)],15,CB).join()==='DELTA'
  &&n1([own('073000000004',300,cx,cy),own('073000000001',300,cx+1e-5,cy+1e-5)],15,CB).join()==='ALPHA FARMS');
const pubIn=[{properties:{c:'state',f:'053',d:2000},geometry:{type:'Point',coordinates:[-90.70001,44.30001]}},own('053000000011',100,-90.7,44.3)];
const PO=ownLabels(pubIn,nameOf,[-90.8,44.25,-90.6,44.35],15,pubLabel).features;
t('OL1: an owner keeps its cell over a roomier public pole ('+PO.map(f=>f.properties.t)+')',PO.length===1&&PO[0].properties.t==='DOE JANE');
const SK=ownLabels([own('073000000001',80,-89.95,44.86),own('073000000004',800,-89.90,44.86),{properties:{c:'state',f:'053',d:2000},geometry:{type:'Point',coordinates:[-90.7,44.3]}}],nameOf,null,15,pubLabel).features;
t('OL1: sort key k = r * 10000 + 9999 - min(d, 9999): owners first, then the most room ('+SK.map(f=>f.properties.k)+')',
  SK.map(f=>f.properties.t).join('|')==='DELTA|ALPHA FARMS|State of Wisconsin'&&SK.map(f=>f.properties.k).join()==='9199,9919,17999');
// Label text: at most ~3 lines. Several owners past 26 characters: the first + " +N"; one name past 32: cut with an ellipsis.
const tx=p=>n1([own(p,400,-89.93,44.86)],15)[0];
t('OL1: label text ('+[5,6,7].map(i=>tx('07300000000'+i))+')',tx('073000000005')==='ECHO ONE & ECHO TWO'&&tx('073000000006')==='FOXTROT ALPHA LONGNAME +2'
  &&tx('073000000007')==='G'.repeat(31)+'…'&&tx('073000000001')==='ALPHA FARMS'&&lblText(['A B','C D'])==='A B & C D');
t('OL1: the tap panel keeps the full text',ownerOf('073000000006')==='FOXTROT ALPHA LONGNAME & FOXTROT BRAVO LONGNAME & FOXTROT C');
// Size: 11.5 / 12.5 / 14 px at z13 / 15 / 17, one step bigger with >= 140 px of room at that zoom, 11.5..16 px always.
const SZ=lblSize(),stops=[];for(let i=3;i<SZ.length;i+=2)stops.push([SZ[i],SZ[i+1]]);
const ev=(z,m)=>{const st=stops.find(q=>q[0]===z);return st[1][1][2]*1<=m?st[1][2]:st[1][3]};
t('OL1: label size by zoom and room',SZ[0]==='interpolate'&&SZ[2][0]==='zoom'&&stops.length===5&&ev(13,0)===11.5&&ev(15,0)===12.5&&ev(17,0)===14
  &&stops.every(([z,c])=>c[0]==='case'&&c[1][0]==='>='&&c[1][1][1]==='m'&&Math.abs(c[1][2]*2**z-140)<1e-9&&c[2]>c[3]&&c[3]>=11.5&&c[2]<=16)
  &&ev(17,lblRoom(30,44.86,0))===16&&ev(17,lblRoom(20,44.86,0))===14);
const MF=ownLabels([own('073000000004',300,-89.93,44.86)],nameOf,null,15,null).features[0].properties;
t('OL1: m = the room at z0 (m * 2^z = px)',Math.abs(MF.m*2**15-lblRoom(300,44.86,15))<1e-6);
console.log(JSON.stringify(r));""")
    _ol = mp_src[mp_src.index("{id:'own-label',"):][:1100]
    check("'symbol-sort-key':['get','k']" in _ol and "properties:{t:lblText(n),r,k:r*1e4+9999-Math.min(Math.max(d,0),9999),m:d<0?0:lblRoom(d,y,0)}" in mp_src,
          "map page: own-label places by the sort key k = r * 10000 + 9999 - min(d, 9999) (owner names before public labels, "
          "then the most room first; OL1)")
    _flt = "if(q.g!=null&&!(q.g>=lblGrid(z)))continue;"
    check(mp_src.count(_flt) == 1, "map page: ownLabels has the PL2 label grid zoom filter")
    _fit = "if(d>=0&&z!=null&&!(q.b===1&&z>=16)&&lblRoom(d,y,z)<(z>=16?LBLFIT16:LBLFIT))continue;"
    _win = "if(!o||r<o.r||(r===o.r&&(d>o.d||(d===o.d&&p<o.p))))win.set(k,{p,n,x,y,r,d})"
    check(mp_src.count(_fit) == 1 and mp_src.count(_win) == 1,
          "map page: ownLabels has the OL1 room rule (under LBLFIT px of room: no label; no d: the old rules) and the roomiest-wins cell rule")
    # Mutants (each must fail the tests): the PL2 grid filter dropped; the OL1 room rule dropped; a point without d
    # labelled; the lowest parcel ID winning a cell again.
    for _js, _want in ((_js5, True), (_js5.replace(_flt, ""), False),
                       (_js5.replace(_fit, ""), False),
                       (_js5.replace(_fit, "if(d<0||(z!=null&&!(q.b===1&&z>=16)&&lblRoom(d,y,z)<(z>=16?LBLFIT16:LBLFIT)))continue;"), False),
                       (_js5.replace(_fit, "if(d>=0&&z!=null&&lblRoom(d,y,z)<(z>=16?LBLFIT16:LBLFIT))continue;"), False),
                       (_js5.replace(_fit, "if(d>=0&&z!=null&&!(q.b===1)&&lblRoom(d,y,z)<(z>=16?LBLFIT16:LBLFIT))continue;"), False),
                       (_js5.replace(_win, "if(!o||p<o.p)win.set(k,{p,n,x,y,r,d})"), False)):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "pl1.js"
            f.write_text(_js, encoding="utf-8")
            rr = subprocess.run([node, str(f)], capture_output=True, text=True)
            check((rr.returncode == 0 and rr.stdout.strip() == "[]") == _want,
                  f"map page: PL1 / PL2 / OL1 label tests {'failed' if _want else 'pass with a rule mutated (grid filter, OL1 room or cell rule)'}: "
                  f"{rr.stdout.strip()[:600]} {rr.stderr.strip()[:300]}")

# mb21 (owner Dec 2: a tap on a merged ownership of four 40s still showed four boxes): the tap highlight is ONE solid line
# from the own source filtered by shape number o (line only, so tile pieces join and clip edges don't show), it replaces
# the tax-parcel outline (no hl-parcel when an ownership shape is under the tap; never one highlight per member parcel),
# and without the own file (names off) the tax parcel is highlighted as before.
_hlo = re.search(r"\{id:'hl-own',[^\n]*?\}\}", mp_src)
check(_hlo and "source:'own','source-layer':'own'" in _hlo.group(0) and "filter:hlFilter(HL.own)" in _hlo.group(0)
      and "'line-color':C.hl," in _hlo.group(0) and "dasharray" not in _hlo.group(0)
      and "HL={own:['own','o',null]" in mp_src and mp_src.count("h.parcel=") == 1 and mp_src.count("h.own=") == 1
      and "tapHL(h,pid,!trl&&map.getLayer('hit-own')?map.queryRenderedFeatures(p,{layers:['hit-own']}):[])" in mp_src
      and "{id:'hl-own',type:'fill'" not in mp_src,
      "map page: the tap highlight is one solid hl-own line from the own source by shape id o, set only through tapHL (mb21)")
if node:
    _th = re.search(r"function tapHL\(.*", mp_src).group(0)
    _js = "let OWN='',OWNF=new Set(['053']);\n" + re.search(r"const fipsOf=[^\n]*", mp_src).group(0) + "\n" + _th + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// Four tile pieces of one ownership shape (o 7) under a tap: one shape highlighted, no tax parcel.
const pieces=[{properties:{o:7}},{properties:{o:7}},{properties:{o:7}},{properties:{o:7}}];
OWN='pmtiles://own-053.pmtiles';
let h=tapHL({},'053000000010',pieces);t('own shape, no tax parcel',JSON.stringify(h)==='{"own":7}');
h=tapHL({},'053000000010',[{properties:{}},{properties:{o:0}}]);t('shape 0 counts',h.own===0&&!('parcel' in h));
h=tapHL({},'053000000010',[]);t('no shape there: tax parcel',JSON.stringify(h)==='{"parcel":"053000000010"}');
h=tapHL({},'025000000010',pieces);t('tile-only county (Dane, MB-C2) under an own shape: tax parcel',JSON.stringify(h)==='{"parcel":"025000000010"}');
OWNF=new Set(['053','081']);h=tapHL({},'081000000010',pieces);t('Monroe with its own file: own shape',JSON.stringify(h)==='{"own":7}');OWNF=new Set(['053']);
h=tapHL({},'025000000010',[]);t('tile-only county (Dane, MB-C2): tax parcel',JSON.stringify(h)==='{"parcel":"025000000010"}');
// mbC2b: a parcel with no ID in a county with ownership lines: its own negative-numbered shape is outlined.
h=tapHL({},'',[{properties:{o:-12}}]);t('no-ID parcel in an own county: its shape',JSON.stringify(h)==='{"own":-12}');
h=tapHL({},'081000000010',pieces);t('Monroe parcel under a Jackson own shape: tax parcel',JSON.stringify(h)==='{"parcel":"081000000010"}');
OWN='';
h=tapHL({},'053000000010',pieces);t('names off: tax parcel',JSON.stringify(h)==='{"parcel":"053000000010"}');
h=tapHL({},'',[]);t('no pid: nothing',JSON.stringify(h)==='{}');
console.log(JSON.stringify(r));"""
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mb21.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: mb21 tap-highlight tests failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")

# MB-C2 (QA Gate 3): ownership lines exist only for counties with names (Jackson). Tile-only counties (Dane, Monroe, …)
# must still draw their tax-parcel lines from PZ at full strength; only counties with an own file get the faint tax lines
# from TAXZ. The test takes every parcel line layer in style() as written and evaluates it with a tiny expression evaluator.
_st2 = mp_src[mp_src.index("function style(){"):mp_src.index("// The tapped (or cross-hair) spot")]
_pl = [ln.strip() for ln in _st2.splitlines() if "type:'line',source:'ov','source-layer':'parcel'" in ln]
check(len(_pl) >= 1, "map page: style() has a parcel line layer (MB-C2)")
if node and _pl:
    _d0 = mp_src.index("const disclaimer=")
    _d1 = mp_src.index("</details>`};", _d0) + len("</details>`};")
    _js = ("const PZ=10,TAXZ=15;let OWN='own',OWNF=new Set(['053']),off=new Set();const C={parcel:'#000'},vis=k=>({visibility:off.has(k)?'none':'visible'});\n"
           + (re.search(r"const ownIn=[^\n]*", mp_src).group(0) if "const ownIn=" in mp_src else "") + "\n"
           + (re.search(r"const mflDim=[^\n]*", mp_src).group(0) if "const mflDim=" in mp_src else "") + "\n"
           + (re.search(r"const parcelOp=[^\n]*", mp_src).group(0) if "const parcelOp=" in mp_src else "") + "\n"
           + re.search(r"const esc=[^\n]*", mp).group(0) + "\n" + re.search(r"const apiOn=[^\n]*", mp_src).group(0) + "\n"
           + mp_src[_d0:_d1] + "\n"
           + "const L=()=>[\n" + "\n".join(_pl) + "\n];\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// Minimal MapLibre expression evaluator for what the parcel layers use.
function ev(e,f,z){if(!Array.isArray(e))return e;const [op,...a]=e;
  switch(op){case 'literal':return a[0];case 'get':return f[a[0]]==null?null:f[a[0]];case 'zoom':return z;
    case 'to-string':{const v=ev(a[0],f,z);return v==null?'':String(v)}
    case 'slice':{const v=ev(a[0],f,z);return v.slice(ev(a[1],f,z),a.length>2?ev(a[2],f,z):undefined)}
    case 'in':{const n=ev(a[0],f,z),h=ev(a[1],f,z);return h.includes(n)}
    case '!':return !ev(a[0],f,z);case '==':return ev(a[0],f,z)===ev(a[1],f,z);
    case 'case':{for(let i=0;i+1<a.length;i+=2)if(ev(a[i],f,z))return ev(a[i+1],f,z);return ev(a[a.length-1],f,z)}
    case 'interpolate':{const x=ev(a[1],f,z),s=a.slice(2);if(x<=s[0])return ev(s[1],f,z);
      for(let i=2;i<s.length;i+=2)if(x<=s[i]){const x0=s[i-2],y0=ev(s[i-1],f,z),y1=ev(s[i+1],f,z);return y0+(y1-y0)*(x-x0)/(s[i]-x0)}
      return ev(s[s.length-1],f,z)}
    default:throw new Error('op '+op)}}
const shown=(f,z)=>L().filter(l=>(l.layout||{}).visibility!=='none'&&z>=(l.minzoom||0)&&(l.filter==null||ev(l.filter,f,z))&&ev(l.paint['line-opacity']==null?1:l.paint['line-opacity'],f,z)>0&&ev(l.paint['line-width'],f,z)>0);
const op=(f,z)=>Math.max(0,...shown(f,z).map(l=>ev(l.paint['line-opacity']==null?1:l.paint['line-opacity'],f,z)));
const dane={pid:'025000000001'},jack={pid:'053000000001'},none={};
t('Dane parcel line at z13 (tile-only county, full strength)',op(dane,13)>=.99);
t('Dane parcel line from PZ',op(dane,10)>0&&op(dane,9.9)===0);
t('Jackson tax line hidden at z13 (ownership lines there)',op(jack,13)===0);
t('Jackson tax line faint from TAXZ',op(jack,15)>0&&op(jack,15)<.6);
t('no pid: drawn like a tile-only county',op(none,13)>=.99);
// MFL1: inside an open MFL tract the tax lines are faint (one area, not 40-acre squares); closed MFL at full strength.
t('open MFL parcel line faint',op({pid:'025000000002',cls:'mfl-open'},13)>0&&op({pid:'025000000002',cls:'mfl-open'},13)<=.25);
t('closed MFL parcel line full',op({pid:'025000000003',cls:'mfl-closed'},13)>=.99);
off=new Set(['mfl']);t('MFL layer off: open MFL parcel line full (MFL2)',op({pid:'025000000002',cls:'mfl-open'},13)>=.99);off=new Set();
off=new Set(['parcel']);t('Property lines off: none in Jackson at z15 or Dane at z13',op(jack,15)===0&&op(dane,13)===0);off=new Set();
// The disclaimer's ownership-line sentence only for a tap in a county with ownership lines.
const MAN={counties:[{fips:'053',name:'Jackson'},{fips:'025',name:'Dane'}]};let COUNTY='Jackson',ASOF={};
const OS='Property lines join touching tax parcels';
t('disclaimer Jackson',disclaimer().includes(OS));COUNTY='Dane';t('disclaimer Dane',!disclaimer().includes(OS));COUNTY='';t('disclaimer no county',!disclaimer().includes(OS));
OWN='';OWNF=new Set();
t('names off: Jackson tax lines from PZ',op(jack,13)>=.99&&op(dane,13)>=.99);
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mbc2.js"
        f.write_text(_js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: MB-C2 parcel lines per county failed: {rr.stdout.strip()[:400]} {rr.stderr.strip()[:300]}")

# Layer toggles: every id in a LAYERS entry that style() defines literally carries layout vis('<key>'), so the
# "Property lines" switch hides parcel-tax-line too (MB-C2 review). Generated ids (land(): '-fill') are skipped.
_lay = re.findall(r"\{key:'(\w+)',label:'[^']*',ids:\[([^\]]*)\]\}", mp_src)
_bad = []
for _k, _ids in _lay:
    for _id in re.findall(r"'([\w-]+)'", _ids):
        _m = re.search(r"\{id:'" + re.escape(_id) + r"'.*?(?=\{id:|$)", _st2, re.M)
        if _m and f"vis('{_k}')" not in _m.group(0):
            _bad.append(_id)
check(len(_lay) >= 8 and not _bad and re.search(r"\{id:'parcel-tax-line'[^\n]*layout:vis\('parcel'\)", _st2),
      f"map page: every layer a toggle names carries its toggle's visibility: {_bad}")

# mbC2b: in forced colors (Windows High Contrast) the masked night zoom icons keep a system-color fill (the forced
# Canvas background would hide a mask over a background color).
_fc = re.search(r"@media \(forced-colors: ?active\)\{([^@]*?\}\})", mp_src[:mp_src.index("</style>")])
check(_fc and ".night .maplibregl-ctrl button.maplibregl-ctrl-zoom-in .maplibregl-ctrl-icon" in _fc.group(1)
      and ".maplibregl-ctrl-zoom-out .maplibregl-ctrl-icon" in _fc.group(1)
      and "forced-color-adjust:none" in _fc.group(1) and "background:ButtonText" in _fc.group(1),
      "map page: night zoom icons stay visible in forced colors (forced-color-adjust:none + ButtonText)")
# Night zoom icons (QA Gate 3): reds only. The +/- shapes are masks over the night --ink red; no CSS filter recolors them
# (invert/sepia/hue-rotate landed on yellow-olive), and the selectors outrank the vendor CSS's background-image rules.
_css = mp_src[:mp_src.index("</style>")]
_zi = re.search(r"\n\.night \.maplibregl-ctrl button\.maplibregl-ctrl-zoom-in \.maplibregl-ctrl-icon,"
                r"\.night \.maplibregl-ctrl button\.maplibregl-ctrl-zoom-out \.maplibregl-ctrl-icon\{([^}]*)\}", _css)
_ink = re.search(r":root\.night\{[^}]*--ink:#([0-9a-f]{6})", _css)
_rgb = [int(_ink.group(1)[i:i + 2], 16) for i in (0, 2, 4)] if _ink else [0, 0, 0]
check(_zi is not None and "background:var(--ink)" in _zi.group(1) and "mask:var(--zi)" in _zi.group(1)
      and "-webkit-mask:var(--zi)" in _zi.group(1)
      and ".night .maplibregl-ctrl-zoom-in{--zi:url(\"data:image/svg+xml," in _css and ".night .maplibregl-ctrl-zoom-out{--zi:url(\"data:image/svg+xml," in _css
      and not re.search(r"ctrl-icon\{[^}]*filter:", _css)
      and _rgb[0] >= 2 * max(_rgb[1], _rgb[2]),
      f"map page: night zoom +/- icons are masks over the red night --ink (no color filter; reds only): ink #{_ink.group(1) if _ink else '?'}")


# mbC1 (statewide land map, phase 1): the county list, per-county builds that fail on their own, names gated per county
# (NAMES_LIVE + NAMES_COUNTIES), removal-list problems withholding names everywhere, manifest v2 and shared-arc clipping.
def check_mbc1_counties():
    cos, bl, nl = map_data.load_counties()
    pilot = {"053": "Jackson", "081": "Monroe", "079": "Milwaukee", "025": "Dane", "059": "Kenosha", "125": "Vilas", "051": "Iron"}
    north1 = {"085": "Oneida", "041": "Forest", "099": "Price", "003": "Ashland", "007": "Bayfield", "113": "Sawyer",
              "031": "Douglas"}   # Northern batch 1 (county-rollout Gate 2, Dec 4 2026): tiles only
    # North rest (statewide go-ahead Dec 5): the other 23 Northern-area counties' tiles + Wood, Juneau, Adams.
    north2 = {"037": "Florence", "067": "Langlade", "069": "Lincoln", "075": "Marinette", "083": "Oconto",
              "119": "Taylor", "107": "Rusk", "129": "Washburn", "013": "Burnett", "095": "Polk", "005": "Barron",
              "019": "Clark", "017": "Chippewa", "073": "Marathon", "115": "Shawano", "109": "St. Croix",
              "093": "Pierce", "033": "Dunn", "035": "Eau Claire", "029": "Door", "141": "Wood", "057": "Juneau",
              "001": "Adams"}
    # South (statewide go-ahead Dec 5, Gate 2): the remaining Southern-area counties' tiles (S1-S3 + Waukesha, Outagamie).
    # Tiles only.
    south = {"011": "Buffalo", "091": "Pepin", "121": "Trempealeau", "063": "La Crosse", "123": "Vernon",
             "023": "Crawford", "103": "Richland", "043": "Grant", "049": "Iowa", "065": "Lafayette",
             "097": "Portage", "137": "Waushara", "077": "Marquette", "135": "Waupaca", "047": "Green Lake",
             "021": "Columbia", "111": "Sauk", "027": "Dodge", "039": "Fond du Lac", "055": "Jefferson",
             "061": "Kewaunee", "071": "Manitowoc", "117": "Sheboygan", "009": "Brown", "045": "Green", "105": "Rock",
             "127": "Walworth", "131": "Washington", "089": "Ozaukee", "101": "Racine", "133": "Waukesha",
             "087": "Outagamie"}
    # NM1 (statewide-fast N1): names for the 28 Northern counties + Kenosha, only through the names API (needs NA7bc).
    NM1 = ["003", "005", "007", "013", "017", "019", "029", "031", "033", "035", "037", "041", "067", "069", "073", "075",
           "078", "083", "085", "093", "095", "099", "107", "109", "113", "115", "119", "129", "059"]
    # NM2 (names batch 2): the other 37 counties, privacy-cleared (Portage, Walworth, Waukesha, Waupaca holds lifted),
    # API only. With it every one of the 72 counties has names.
    NM2 = ["001", "009", "011", "015", "021", "023", "027", "039", "043", "045", "047", "049", "055", "057", "061", "063",
           "065", "071", "077", "087", "089", "091", "101", "103", "105", "111", "117", "121", "123", "131", "137", "139",
           "141", "097", "127", "133", "135"]
    # LAST3 (owner: whole state): Menominee (tribal land, TL1) and Calumet / Winnebago (Fox Cities prefixes, CROSS_PREFIX).
    last3 = {"078": "Menominee", "015": "Calumet", "139": "Winnebago"}
    check({f: c["name"] for f, c in cos.items()} == pilot | north1 | north2 | south | last3 and len(cos) == 72,
          f"data/map-counties.json: all 72 counties (7 pilot + Northern batch 1 + North rest + South + LAST3) with their "
          f"FIPS codes: {sorted(cos)}")
    check(bl == list(pilot) + list(north1) + list(north2) + list(south) + list(last3)
          and nl == ["053", "081", "079", "025", "125", "051"] + NM1 + NM2,
          "data/map-counties.json: the live build makes the 7 pilot counties (mbC1b-2) + Northern batch 1 + North rest "
          "+ South + LAST3 (tiles only), "
          "one matrix job each; names for "
          "Jackson, Monroe, Milwaukee, Dane, Vilas and Iron (NAMES_COUNTIES, Gate 4 Dec 3 2026) + names batch NM1 (the 28 "
          "Northern counties and Kenosha, owner O5; API only, after NA7bc) + names batch NM2 (the other 37 "
          "privacy-cleared counties: all 72): a county joins names after its names dry run "
          "(county-rollout)")
    check(len(nl) == len(set(nl)) == 72, "data/map-counties.json: names for all 72 counties, each once (NM2)")
    check(len(bl) == len(set(bl)) and set(bl) <= set(cos) and set(nl) <= set(bl),
          "data/map-counties.json: build lists each county once, only listed counties; names only for built counties")
    # Interim rule (statewide-fast N1): a county beyond the original six gets owner names only through the names API,
    # never as a whole names file. Until NA7bc (API only) is on main, `names` stays the original six; once it is (no names
    # file can be published: guard() refuses one and the page never reads one), more counties may join.
    _six = {"053", "081", "079", "025", "125", "051"}
    _api_only = ('raise Fail("dist/map/data has a names file (owner names come only from the names API)")' in _mdsrc
                 and "const NAMES_FILES=false;" in mp_src)   # guard()'s raise line, not a comment or docstring
    check(set(nl) <= _six or _api_only,
          f"data/map-counties.json: names beyond the original six ({len(set(nl) - _six)}) only after NA7bc (names API "
          f"only, no names files); until then NAMES_COUNTIES stays Jackson, Monroe, Milwaukee, Dane, Vilas and Iron")
    mjc = jobs_of((ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8"))["county"]
    # Statewide: GitHub runs ~20 jobs at once (Free plan), so the county jobs go in waves of max-parallel 16-18 (room for
    # the assemble job and other workflows). A county job's timeout starts when it starts, so waves don't eat into it;
    # at most 5 waves (72 counties at 16 = 5; warm jobs 2-15 min, cold 10-20) keeps a full run ~1-1.5 h, and the
    # assemble job (waits for every wave, then handles all counties' files) gets >= 90 min.
    par = re.search(r"max-parallel: (\d+)", mjc)
    check(par and 16 <= int(par.group(1)) <= 18 and -(-len(bl) // int(par.group(1))) <= 5,
          f"map-data.yml: county max-parallel ({par.group(1) if par else None}) is 16-18 (under GitHub's ~20 concurrent "
          f"jobs) and the {len(bl)} built counties run in at most 5 waves")
    _atm = re.search(r"^    timeout-minutes: (\d+)\s*$", jobs_of(map_yml)["assemble"], re.M)
    check(_atm and int(_atm.group(1)) >= 90,
          "map-data.yml: the assemble job has >= 90 min (all counties' fragments, the S3 publish and sweeps)")
    check(re.search(r"^\s+df -h ", jobs_of(map_yml)["assemble"], re.M),
          "map-data.yml: the assemble job logs free disk space (df -h) around the fragment download / assemble")
    check(cos["053"]["bbox"] == (-91.204, 44.0439, -90.2747, 44.624),
          "data/map-counties.json: Jackson keeps its B1 box (the same DNR / basemap extract as before)")
    for f, c in cos.items():
        w, s, e, n = c["bbox"]
        rs = map_data.county_rings(c["name"])
        check(all(w < x < e and s < y < n for r in rs for x, y in r) and -93.2 < w and e < -86.5 and 42.3 < s and n < 47.4,
              f"map_data.load_counties: {c['name']}'s box holds its whole outline (+ ~3 km) inside Wisconsin")
    # mbC1b-2: every built county has a dense parcel check tile inside it (QA M2), and the largest z10-12 parcel tile
    # is measured from the .mbtiles (sqlite).
    for f in bl:
        pr = map_data.PARCEL_PROBES.get(f)
        check(pr and pr[0] == 15 and pr[3] >= 50
              and map_data._in_rings(pr[2], pr[1], map_data.county_rings(cos[f]["name"])),
              f"map_data.PARCEL_PROBES: built county {cos[f]['name']} has a z15 check tile inside it (min >= 50)")
    import sqlite3
    mb = Path(_tf.mkdtemp()) / "t.mbtiles"
    con = sqlite3.connect(mb)
    con.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
    con.executemany("INSERT INTO tiles VALUES (?,?,?,?)", [(10, 0, 0, b"x" * 5), (10, 1, 0, b"x" * 9), (12, 0, 0, b"x" * 7),
                                                           (13, 0, 0, b"x" * 99)])
    con.commit()
    con.close()
    check(map_data.biggest_tiles(mb) == {10: 9, 12: 7} and map_data.biggest_tiles(Path(_tf.mkdtemp()) / "none") == {},
          "map_data.biggest_tiles: largest tile per zoom 10-12 from the .mbtiles; {} when it can't be read")
    bad = Path(_tf.mkdtemp()) / "c.json"
    for d, why in (({"counties": [{"fips": "53", "name": "Jackson"}], "build": ["53"], "names": []}, "a 2-digit FIPS"),
                   ({"counties": [{"fips": "053", "name": "Jackson"}], "build": ["081"], "names": []}, "an unlisted build county"),
                   ({"counties": [{"fips": "053", "name": "Jackson"}], "build": [], "names": []}, "no build county"),
                   ({"counties": [{"fips": "053", "name": "Jackson"}], "build": ["053"], "names": ["081"]}, "an unlisted names county"),
                   ({"counties": [{"fips": "053", "name": "Nowhere"}], "build": ["053"], "names": []}, "a name without an outline")):
        bad.write_text(json.dumps(d))
        try:
            map_data.load_counties(bad)
            check(False, f"map_data.load_counties must fail on {why}")
        except map_data.Fail:
            pass
    check([c["fips"] for c in map_data.pick_counties(cos, bl, "")] == bl
          and [c["fips"] for c in map_data.pick_counties(cos, bl, "081, Jackson,053")] == ["081", "053"],
          "map_data.pick_counties: --counties takes FIPS codes or names; default is the list's build")
    # Shared-arc clipping: Jackson and Monroe share the identical border arc, and the clip query cuts the padded county
    # by every neighbor (the pad only reaches past the state edge).
    jr, mr = map_data.county_rings("Jackson"), map_data.county_rings("Monroe")
    common = {p for r in jr for p in r} & {p for r in mr for p in r}
    nb = map_data.neighbor_rings("Jackson")
    check(len(common) >= 10 and len(nb) >= 6 and any(r == mr for r in nb) and not any(r == jr for r in nb),
          f"map_data.neighbor_rings: Jackson's neighbors (Monroe among them) share its border points exactly ({len(common)} shared)")
    q = map_data.clip_sql(jr, nb, "t")
    check(q.count("ST_Difference(") == 2 * len(nb)   # the clip shape is in the query twice (ST_Intersects, ST_Intersection)
          and q.startswith("SELECT CASE WHEN ST_Intersects(geometry, SetSRID(ST_Union(")
          and "THEN COALESCE(AsGeoJSON(ST_Intersection(geometry, SetSRID(ST_Union(" in q
          and f"{map_data.CLIP_PREC}), '{map_data.CLIP_ERR}') ELSE '' END AS gj, gid FROM" in q and " AS geometry" not in q
          and f"ST_Buffer(GeomFromText('{map_data.county_wkt(jr)}'), {map_data.CLIP_PAD})" in q and 'FROM "t"' in q
          and "ST_Difference" not in map_data.clip_sql(jr, [], "t"),
          "map_data.clip_sql: county + (county grown by CLIP_PAD - every neighbor); no neighbors = the padded county; "
          "the cut shape comes back as GeoJSON text, never a geometry column (CF-DUP2)")
    check(set(map_data.CLIP) == {"closed", "dnr", "cfl", "bcpl", "fed", "vpa", "mfl"} and "dmu" not in map_data.CLIP and "mfla" not in map_data.CLIP,
          "map_data.py: every land layer is clipped to its county (not the deer units, whose outline is drawn)")
    mw = map_data.county_rings("Milwaukee")
    ex = max((p for r in mw for p in r), key=lambda p: p[0])
    check(map_data.keep_point((-90.85, 44.3), jr, nb) and not map_data.keep_point((-90.62, 43.95), jr, nb)
          and map_data.keep_point((-90.62, 43.95), mr, map_data.neighbor_rings("Monroe"))
          and map_data.keep_point((ex[0] + .002, ex[1]), mw, map_data.neighbor_rings("Milwaukee"))
          and not map_data.keep_point((ex[0] + .02, ex[1]), mw, map_data.neighbor_rings("Milwaukee")),
          "map_data.keep_point: a point belongs to the county it's in; past the state edge only within CLIP_PAD")
    _check_cf_dup(jr, mr, nb, map_data.neighbor_rings("Monroe"))


def _check_cf_dup(jr, mr, nbj, nbm):
    """CF-DUP (QA SW-Z): GEOS refused to clip some shapes (OGC-invalid), so clip() tiled them whole and Juneau and Wood
    County Forest drew twice. Now the shapes are repaired (ogr2ogr -makevalid) before the clip, and the repair counts the
    shapes it lost. A shape that still can't be clipped is tiled whole in every county it touches (each county merges its
    own pieces, so dropping it in one could lose the land with no alert; the page's mergeMVT dedupes identical copies).
    CF-DUP2 (QA web5, Price / Sawyer / Washburn ...): OGR's SQLite dialect decides from the first row whether a computed
    column is a geometry, so a layer whose first feature lay outside the county lost every row's shape and each one was
    tiled whole. The fake ogr2ogr below models that rule; the clip must read its shapes back as GeoJSON text."""
    J, M = [-90.85, 44.3], [-90.62, 43.95]   # inside Jackson / inside Monroe
    mix = lambda nj, nm: {"type": "Polygon", "coordinates": [[[J[0] + i * 1e-3, J[1]] for i in range(nj)]
                                                            + [[M[0] + i * 1e-3, M[1]] for i in range(nm)] + [J]]}
    check(not hasattr(map_data, "owns"), "map_data: no owns() drop path; an unclippable shape is never left to a neighbor")
    feats = [map_data.feature("cfl", {"name": n}, g) for n, g in
             (("IN", {"type": "Polygon", "coordinates": [[J, [J[0] + .01, J[1]], [J[0], J[1] + .01], J]]}),
              ("JMOST", mix(5, 2)), ("MMOST", mix(2, 5)))]
    calls, got = [], []

    def fake(valid_ok, rings, mode=None):
        def run(cmd, quiet=False, timeout=None):
            src, dst = Path(cmd[-1]), Path(cmd[-2])
            calls.append("makevalid" if "-makevalid" in cmd else "clip")
            if "-makevalid" in cmd:
                if valid_ok is None:   # a repair that leaves no polygon at all: the shapes are clipped as they are
                    dst.write_text("", encoding="utf-8")
                    return
                if not valid_ok:
                    raise map_data.Fail("ogr2ogr failed (exit 1)")
                if valid_ok == "partial":   # gid 1 comes back as a line, gid 2 not at all
                    fts = [json.loads(x) for x in src.read_text(encoding="utf-8").splitlines()]
                    fts[1]["geometry"] = {"type": "LineString", "coordinates": [J, M]}
                    dst.write_text("".join(json.dumps(f) + "\n" for f in fts[:2]), encoding="utf-8")
                    return
                dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
                return
            sql = cmd[cmd.index("-sql") + 1]
            check(f'FROM "{src.stem}"' in sql, "map_data.clip: the clip reads the file it's given")
            rows = []
            for line in src.read_text(encoding="utf-8").splitlines():
                ft = json.loads(line)
                check(set(ft["properties"]) == {"gid"}, "map_data.clip / make_valid: GDAL sees only the feature number")
                # the shapes crossing the line are "invalid": GEOS gives no geometry unless they went through -makevalid
                # ("still": the repair ran but GEOS still refuses them); a shape outside the county cuts to nothing (NULL)
                bad = ft["properties"]["gid"] > 0 and (not src.name.startswith("valid-") or valid_ok == "still")
                meets = map_data.touches(ft["geometry"], rings)
                rows.append((ft["properties"]["gid"], ft["geometry"] if meets and not bad else None, meets))
            if "CASE WHEN ST_Intersects(" in sql and f"'{map_data.CLIP_ERR}') ELSE '' END AS gj" in sql \
                    and "COALESCE(AsGeoJSON(ST_Intersection(" in sql:
                # a text column that is never NULL: every row read as it is ('' = doesn't meet the county, ERR = GEOS gave up)
                out = [{"type": "Feature", "geometry": None, "properties": {
                    "gid": gid, "gj": json.dumps(g) if g else map_data.CLIP_ERR if meets else ""}} for gid, g, meets in rows]
                if mode == "badjson":
                    out[0]["properties"]["gj"] = "not json"
                if mode == "drop":
                    out.pop()
            else:   # a computed geometry column: OGR keeps it a geometry only if the first row's value is one
                geo = bool(rows) and rows[0][1] is not None
                out = [{"type": "Feature", "properties": {"gid": gid}, "geometry": g if geo else None} for gid, g, _ in rows]
            dst.write_text("".join(json.dumps(x) + "\n" for x in out), encoding="utf-8")
        return run

    def clip(rings, others, valid_ok, layer="cfl", mode=None, fs=None):
        tmp = Path(_tf.mkdtemp())
        src = tmp / "cfl.raw"
        src.write_text("".join(json.dumps(f) + "\n" for f in fs or feats), encoding="utf-8")
        saved, map_data.run = map_data.run, fake(valid_ok, rings, mode)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                f, n_in, n_out = map_data.clip(layer, src, tmp, rings, others)
        finally:
            map_data.run = saved
        got[:] = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        names = [x["properties"]["name"] for x in got]
        return names, buf.getvalue(), sorted(p.name for p in tmp.iterdir())

    calls.clear()
    names, log, left = clip(jr, nbj, True)
    check(names == ["IN", "JMOST", "MMOST"] and calls == ["makevalid", "clip"] and "couldn't" not in log
          and left == ["cfl-clipped.geojson", "cfl.raw"],
          f"map_data.clip: shapes are repaired (-makevalid) before the clip, so they clip normally: {names} {calls} {left}")
    nm, lm, _ = clip(mr, nbm, True)
    check(nm == ["JMOST", "MMOST"] and "couldn't" not in lm,
          f"map_data.clip: a layer whose first feature lies outside the county still clips every shape (CF-DUP2): Monroe {nm} {lm!r}")
    nj, lj, _ = clip(jr, nbj, "still")
    nm, lm, _ = clip(mr, nbm, "still")
    check(nj == ["IN", "JMOST", "MMOST"] and nm == ["JMOST", "MMOST"] and "couldn't repair" not in lj
          and "2 cfl feature(s) couldn't be clipped; tiled whole" in lj and lj == lm and "neighbor" not in lj,
          f"map_data.clip: a repaired shape GEOS still can't clip is tiled whole in every county it touches (CF-DUP): Jackson {nj}, Monroe {nm}")
    nf, lf, _ = clip(jr, nbj, False)
    check(nf == ["IN", "JMOST", "MMOST"] and "couldn't repair the cfl shapes" in lf
          and "2 cfl feature(s) couldn't be clipped; tiled whole" in lf,
          f"map_data.clip: when the repair fails, a shape that can't be clipped is kept whole: {nf}")
    ne, le, fe = clip(jr, nbj, None)
    check(ne == nf and "no polygons left" in le and "3 cfl shape(s) had no polygon after repair" in le
          and "couldn't clip the cfl layer" not in le and fe == ["cfl-clipped.geojson", "cfl.raw"],
          f"map_data.clip: a repair with no polygons left (counted) clips the shapes as they are, kept whole; temp files gone: {ne} {fe}")
    npart, lp, _ = clip(jr, nbj, "partial")
    check(npart == ["IN", "JMOST", "MMOST"] and "2 cfl shape(s) had no polygon after repair" in lp
          and "2 cfl feature(s) couldn't be clipped; tiled whole" in lp,
          f"map_data.make_valid: input shapes missing or with no polygon after the repair are counted (counts only), still tiled whole: {npart}")
    nc, lc, _ = clip(mr, nbm, "still", "closed")
    check(nc == ["JMOST", "MMOST"] and "2 closed feature(s) couldn't be clipped; tiled whole" in lc,
          f"map_data.clip: a closed area GEOS can't clip is kept whole: {nc}")
    nb_, lb_, _ = clip(jr, nbj, True, mode="badjson")
    check(nb_ == ["IN", "JMOST", "MMOST"] and "couldn't clip the cfl layer" in lb_ and "tiling it unclipped" in lb_,
          f"map_data.clip: a clipped shape that isn't JSON tiles the layer unclipped (land kept, warned) (CF-DUP2): {nb_}")
    nd_, ld_, _ = clip(jr, nbj, True, mode="drop")
    check(nd_ == ["IN", "JMOST", "MMOST"] and "didn't return every shape" in ld_ and "tiling it unclipped" in ld_,
          f"map_data.clip: an output missing a shape tiles the layer unclipped (completeness check, CF-DUP2): {nd_}")
    sq = lambda x, y, d: [[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]
    holed = [[sq(J[0], J[1], .02), sq(J[0] + .005, J[1] + .005, .005)], [sq(J[0] + .03, J[1], .01)]]
    nh, lh, _ = clip(jr, nbj, True, fs=[map_data.feature("cfl", {"name": "HOLE"}, {"type": "MultiPolygon", "coordinates": holed})])
    check(nh == ["HOLE"] and "couldn't" not in lh and got[0]["geometry"] == {"type": "MultiPolygon", "coordinates": holed},
          f"map_data.clip: a MultiPolygon with a hole comes back from the GeoJSON text with its hole (CF-DUP2): {nh}")


def _site2(monroe=True, key="K1", jackson_names=True):
    """A fake deployed /map/data/ with Jackson and (optionally) Monroe, manifest v2."""
    fl = {"base-053.pmtiles": b"BASE", "overlays-053.pmtiles": b"OVER", "ids-053.json": b'["FAKE01","FAKE09"]'}
    cs = [{"fips": "053", "name": "Jackson", "status": "ok", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles",
           "ids": "ids-053.json", "ids_kind": "all", "names": None, "own": None}]
    if jackson_names:   # NA7bc: names via the names API (api: 1), no names file
        cs[0].update(api=1, api_run="100-1", removals=key)
    if monroe:
        fl.update({"base-081.pmtiles": b"MBASE", "overlays-081.pmtiles": b"MOVER", "ids-081.json": b'["0811A","0811B"]',
                   "own-081.pmtiles": b"MOWN"})
        cs.append({"fips": "081", "name": "Monroe", "status": "ok", "base": "base-081.pmtiles", "overlays": "overlays-081.pmtiles",
                   "ids": "ids-081.json", "ids_kind": "all", "names": None, "api": 1, "api_run": "100-1", "own": "own-081.pmtiles",
                   "removals": key})
    man = {"version": 2, "built": "2026-12-01T00:00:00Z", "base": None, "overlays": None, "own": None, "counties": cs,
           "files": {k: {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()} for k, v in fl.items()}}
    site = {"L/" + k: v for k, v in fl.items()}
    site["L/manifest.json"] = json.dumps(man).encode()
    return site


def _mbc1_build(supp, live, site, names=("053", "081"), fail=(), dry=False, simulate=""):
    """map_data.main() for Jackson + Monroe with the network tools faked (fail: county names whose V12 download fails)."""
    saved = {k: getattr(map_data, k) for k in ("v12", "dnr_layers", "basemap", "run", "get", "water_index", "load_counties", "handover")}
    _HANDED.clear()
    map_data.handover = _fake_handover
    env = {k: os.environ.pop(k) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY") if k in os.environ}
    tmp = Path(_tf.mkdtemp())
    os.environ["GITHUB_OUTPUT"] = str(tmp / "status")
    real = map_data.load_counties()

    def v12(county, work, *_):
        if county in fail:
            raise OSError("fake network failure 0811A")
        (work / "parcel.geojson").write_text("")
        rows = list(_rows) if county == "JACKSON" else [("0811A", ["MONROE M"]), ("0811B", None)]
        return rows, work / "parcel.geojson", "2026-06-17"

    def basemap(cfg, cache, build, dest):
        dest.write_bytes(b"NEWBASE")

    def run(cmd, quiet=False, timeout=None):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"NEWTILES")

    map_data.v12, map_data.dnr_layers, map_data.basemap, map_data.run = v12, lambda c, k: ("2026-12-01", {}), basemap, run
    map_data.water_index = lambda path, bbox, z=13: None   # the fake basemap isn't a PMTiles file (PL2w)
    map_data.get = lambda u, *a_, **k_: (site[u.replace(map_data.LIVE, "L/")], {})
    map_data.load_counties = lambda path=None, outlines=None: (real[0], ["053", "081"], list(names))
    sp = tmp / "supp.json"
    if supp is not None:
        sp.write_text(json.dumps(supp))
    argv = sys.argv
    sys.argv = ["map_data.py", "--out", str(tmp / "out"), "--cache", str(tmp / "c"), "--work", str(tmp / "w"),
                "--suppressions", str(sp), "--removals-key", "K1", "--names-live", "true" if live else "false",
                "--protomaps-build", "20261201", "--simulate", simulate, "--names-dry-run", "true" if dry else "false",
                "--names-api", str(tmp / "napi")]
    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            map_data.main()
    finally:
        sys.argv = argv
        for k, v in saved.items():
            setattr(map_data, k, v)
        os.environ.pop("GITHUB_OUTPUT", None)
        os.environ.update(env)
    out = tmp / "out"
    files = sorted(p.name for p in out.iterdir()) if out.exists() else []
    man = json.loads((out / "manifest.json").read_text()) if out.exists() else {}
    lg = log.getvalue()
    check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO|0811A|MONROE M", lg), "map_data.main (mbC1): the log must not quote IDs or names")
    check(not re.search(r"in this county", lg), "map_data.main (mbC1): with several counties no per-county removal count is printed")
    by = {c["fips"]: c for c in man.get("counties", [])}
    # The names API staging folder is passed only so handover() can mark counties (NA7bc); its names_missing output is
    # NA4's business (run_na4), not these tests'.
    return [ln for ln in (tmp / "status").read_text().strip().splitlines() if not ln.startswith("names_missing=")], \
        files, man, out, by, lg


def check_mbc1_pipeline():
    js = lambda out, n: json.loads((out / n).read_text(encoding="utf-8"))
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE01", "JACKSON")]), True, _site2())
    check(st == ["map_status=ok"] and man.get("version") == 2 and [by[f]["status"] for f in ("053", "081")] == ["ok", "ok"]
          and _HANDED.get("053") == {"FAKE02": ["BRAVO B"], "FAKE04": ["DELTA D"]} and by["053"]["api"] == by["081"]["api"] == 1
          and _HANDED.get("081") == {"0811A": ["MONROE M"]} and by["081"]["own"] == "own-081.pmtiles"
          and not any(n.startswith("names-") for n in files) and by["053"]["names"] is None
          and by["081"]["removals"] == "K1" and man["base"] is None and "Jackson ok, Monroe ok" in lg
          and "removal list: 1 parcels, 0 pending decoy sets" in lg and "matched" not in lg,
          f"map_data.main (mbC1): two counties build, each with its own names for the names API, manifest v2: {st} {files}")
    st, files, man, out, by, lg = _mbc1_build(_s([]), True, _site2(), names=("053",))
    check(st == ["map_status=ok"] and by["081"]["names"] is None and by["081"]["own"] is None and by["081"]["ids"] == "ids-081.json"
          and "api" not in by["081"] and "081" not in _HANDED
          and not any(n.startswith(("names-081", "own-081")) for n in files) and by["053"]["api"] == 1,
          "map_data.main (mbC1): names only for counties in NAMES_COUNTIES (others: ids, no names, no ownership lines)")
    for supp, why in ((_s([("FAKE99", "JACKSON")]), "an unmatched removal in one county"), (_s([], ["ADAMS"]), "a pending decoy set"),
                      (None, "an unreadable list")):
        st, files, man, out, by, lg = _mbc1_build(supp, True, _site2())
        check(st == ["map_status=names-withheld"] and not any(n.startswith(("names-", "own-")) for n in files)
              and all(by[f]["status"] == "names-withheld" and by[f]["names"] is None and "api" not in by[f] for f in ("053", "081"))
              and by["053"]["ids"] == "ids-053.json" and by["053"]["ids_kind"] == "all"
              and js(out, "ids-053.json") == ["FAKE01", "FAKE02", "FAKE03", "FAKE04", "FAKE05"]
              and js(out, "ids-081.json") == ["0811A", "0811B"] and not map_data.ids_named(man)
              and (out / "overlays-081.pmtiles").read_bytes() == b"NEWTILES",
              f"map_data.main (mbC1): {why} withholds names in every county (fresh all-parcels ids, fresh tiles)")
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE01", "JACKSON")]), True, _site2(), fail=("MONROE",))
    check(st == ["map_status=restored-no-names"] and by["053"]["status"] == "ok" and by["081"]["status"] == "restored-no-names"
          and (out / "base-081.pmtiles").read_bytes() == b"MBASE" and (out / "base-053.pmtiles").read_bytes() == b"NEWBASE"
          and by["081"]["names"] is None and "own-081.pmtiles" not in files and "api" not in by["081"] and by["053"]["api"] == 1,
          "map_data.main (mbC1): a county whose build fails keeps its last good files; the others publish fresh")
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE01", "JACKSON")]), True, _site2(key="K0"), fail=("MONROE",))
    check(st == ["map_status=restored-no-names"] and by["081"]["status"] == "restored-no-names" and by["081"]["names"] is None
          and not any(n.startswith(("names-081", "own-081")) for n in files) and by["053"]["api"] == 1 and "api" not in by["081"],
          "map_data.main (mbC1): a failed county's names API marker and ownership file are dropped (NA7bc: never carried)")
    st, files, man, out, by, lg = _mbc1_build(_s([]), True, _site2(), names=("053",), fail=("MONROE",))
    check(by["081"]["status"] == "restored-no-names" and not any(n.startswith(("names-081", "own-081")) for n in files),
          "map_data.main (mbC1): a restored county outside NAMES_COUNTIES gets no names")
    st, files, man, out, by, lg = _mbc1_build(_s([]), False, _site2(monroe=False), fail=("MONROE",))
    check(st == ["map_status=partial"] and by["081"] == {"fips": "081", "name": "Monroe", "bbox": by["081"]["bbox"], "status": "none"}
          and not any("-081" in n for n in files) and by["053"]["status"] == "ok",
          "map_data.main (mbC1): a failed county with no last good copy is listed with status none and no files")
    st, files, man, out, by, lg = _mbc1_build(_s([]), False, _site2(), fail=("JACKSON", "MONROE"))
    check(st == ["map_status=restored-no-names"] and json.loads(_site2()["L/manifest.json"])["counties"][1]["fips"] == "081"
          and "base-081.pmtiles" in files and not any(n.startswith("names-") for n in files),
          "map_data.main (mbC1): every county failing restores the whole deployed set (names dropped while names are off)")
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE01", "JACKSON")]), False, _site2(), dry=True)
    check(st == ["map_status=ok", "names_dry_run=pass"] and not any(n.startswith("names-") for n in files)
          and "names dry run (2 counties, totals): PASS" in lg and "(Jackson County): PASS" not in lg,
          "map_data.main (mbC1): the names dry run checks every built county (totals only), publishes none")
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE99", "JACKSON")]), False, _site2(), dry=True)
    check(st == ["map_status=names-withheld", "names_dry_run=fail"] and "(Jackson County): FAILED" not in lg
          and lg.count("names dry run: FAILED: removal list") == 1,
          "map_data.main (mbC1): a removal-list failure in the dry run is printed once, not next to a county")
    st, files, man, out, by, lg = _mbc1_build(_s([]), True, _site2(), dry=True, fail=("MONROE",))
    check(st[-1] == "names_dry_run=fail", "map_data.main (mbC1): a dry run where one county didn't build reports fail")
    # Unique numbers across counties: ownership shapes (o) and BCPL pieces (n) start after the county's FIPS block.
    check("int(fips) * 10 ** 7" in _mdsrc and "int(fips) * 10 ** 5" in _mdsrc and "o - obase" in _mdsrc,
          "map_data.py: ownership shape and BCPL piece numbers are county-prefixed (unique when counties are joined)")
    # last_good: v2 with a status-none county; statewide archives not expected yet; guard: names only for NAMES_COUNTIES.
    s2 = _site2()
    m2 = json.loads(s2["L/manifest.json"])
    m2["counties"].append({"fips": "025", "name": "Dane", "status": "none"})
    s2["L/manifest.json"] = json.dumps(m2).encode()
    try:
        map_data.last_good("L/", lambda u: (s2[u], {}))
        ok = True
    except map_data.Fail:
        ok = False
    m2["overlays"] = "overlays-wi.pmtiles"
    s2["L/manifest.json"] = json.dumps(m2).encode()
    try:
        map_data.last_good("L/", lambda u: (s2[u], {}))
        ok = False
    except map_data.Fail:
        pass
    check(ok, "map_data.last_good: reads manifest v2 (status-none counties) and refuses statewide archives until they exist")
    d = Path(_tf.mkdtemp())
    (d / "own-081.pmtiles").write_bytes(b"{}")
    (d / "manifest.json").write_text(json.dumps({"counties": [{"fips": "081", "api": 1, "own": "own-081.pmtiles"}],
                                                 "files": {"own-081.pmtiles": {}}}))
    try:
        map_data.guard(d, names_ok=True, names_fips={"053"})
        check(False, "map_data.guard: an ownership file of a county outside NAMES_COUNTIES must fail the last-line check")
    except map_data.Fail:
        pass
    _mwf = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    check("--county " not in _mwf and "map-counties.json" in _mwf,
          "map-data.yml: the county list comes from data/map-counties.json (no hard-coded county)")


_MBC_HOOK = {}   # S92c: check_s92c's fakes for _mbc1b_run (water_index), else the defaults below


def _mbc1b_run(args, site, supp=None, live=True, names=("053", "081"), fail=(), key="K1", build=("053", "081"), attempt="1", one_job=False):
    """map_data.main() with extra args (a county job --fragment, or --assemble) and the network tools faked, for Jackson +
    Monroe. Returns (GITHUB_OUTPUT lines, log)."""
    saved = {k: getattr(map_data, k) for k in ("v12", "dnr_layers", "basemap", "run", "get", "water_index", "load_counties", "handover")}
    _HANDED.clear()
    map_data.handover = _fake_handover
    env = {k: os.environ.pop(k) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY") if k in os.environ}
    tmp = Path(_tf.mkdtemp())
    os.environ["GITHUB_OUTPUT"] = str(tmp / "status")
    real = map_data.load_counties()

    def v12(county, work, *_):
        if county in fail:
            raise OSError("fake network failure 0811A")
        (work / "parcel.geojson").write_text("")
        rows = list(_rows) if county == "JACKSON" else [("0811A", ["MONROE M"]), ("0811B", None)]
        return rows, work / "parcel.geojson", "2026-06-17"

    def basemap(cfg, cache, build, dest):
        dest.write_bytes(b"NEWBASE" + cfg["fips"].encode())

    def run(cmd, quiet=False, timeout=None):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"NEWTILES")

    map_data.v12, map_data.dnr_layers, map_data.basemap, map_data.run = v12, lambda c, k: ("2026-12-01", {}), basemap, run
    map_data.water_index = _MBC_HOOK.get("water_index") or (lambda path, bbox, z=13: None)   # fake basemap: no PMTiles (PL2w)
    map_data.get = lambda u, *a_, **k_: (site[u.replace(map_data.LIVE, "L/")], {})
    map_data.load_counties = lambda path=None, outlines=None: (real[0], list(build), list(names))
    env.update({k: os.environ.pop(k) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT") if k in os.environ})
    os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"] = "123", attempt
    sp = tmp / "supp.json"
    if supp is not None:
        sp.write_text(json.dumps(supp))
    argv = sys.argv
    own_api = "--names-api" in args
    if ("--assemble" in args or one_job) and not own_api:   # as the assemble job (NA7bc: handover needs it)
        args = [*args, "--names-api", str(tmp / "napi")]
    sys.argv = ["map_data.py", "--cache", str(tmp / "c"), "--work", str(tmp / "w"), "--suppressions", str(sp),
                "--removals-key", key, "--names-live", "true" if live else "false", "--protomaps-build", "20261201", *args]
    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            try:
                map_data.main()
            except map_data.Fail as e:   # as map_data.py's __main__: the workflow step then sets map_status=error
                print(f"::error::map data: {e}")
    finally:
        sys.argv = argv
        for k, v in saved.items():
            setattr(map_data, k, v)
        for k in ("GITHUB_OUTPUT", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
            os.environ.pop(k, None)
        os.environ.update(env)
    lg = log.getvalue()
    check(not re.search(r"FAKE|ALPHA|BRAVO|DELTA|ECHO|0811A|MONROE M", lg), "map_data.main (mbC1b): the log must not quote IDs or names")
    check(one_job or len(build) == 1 or not re.search(r"in this county", lg),   # one county: its count is the total
          "map_data.main (mbC1b): no per-county removal count is printed")
    st = tmp / "status"
    lines = st.read_text().strip().splitlines() if st.exists() else []
    return [ln for ln in lines if own_api or not ln.startswith("names_missing=")], lg


def _mbc1b(supp, live=True, site=None, names=("053", "081"), fail=(), keys=("K1", "K1"), drop=(), extra=(), dry=False,
           simulate="", asm_live=None, build=("053", "081"), attempts=None, asm_attempt="1", ran=None, asm_extra=()):
    """The matrix end to end: one county job per county (--fragment), then the assemble job (--assemble). drop: counties
    whose fragment never arrived; extra: counties whose fragment gets an unexpected file. Returns (status lines, files,
    manifest, out, by fips, assemble log, county logs, the fragments folder). asm_live: NAMES_LIVE as the assemble job
    reads it (the kill switch flipped mid-run); attempts: each county job's run attempt, asm_attempt the assemble job's;
    ran: the counties whose job ran in the assemble job's attempt (default: those whose attempt equals it; "unknown" =
    no job list)."""
    site = site if site is not None else _site2()
    tmp = Path(_tf.mkdtemp())
    frags, out = tmp / "frags", tmp / "out"
    flags = ["--simulate", simulate, "--names-dry-run", "true" if dry else "false"]
    clogs = {}
    for i, (fips, k) in enumerate(zip(build, keys)):
        _, clogs[fips] = _mbc1b_run(["--counties", fips, "--fragment", str(frags / fips), *flags], site, supp, live, names,
                                    fail, k, build, (attempts or ["1"] * len(build))[i])
        if fips in drop:
            shutil.rmtree(frags / fips)
        if fips in extra:
            (frags / fips / "evil.json").write_text("{}")
    atts = attempts or ["1"] * len(build)
    if ran is None:
        ran = [f for f, a_ in zip(build, atts) if a_ == asm_attempt]
    rf = []
    if ran != "unknown":
        (tmp / "ran.txt").write_text("".join(f"map / county {map_data.load_counties()[0][f]['name']}" + chr(10) + "map / assemble" + chr(10)
                                             for f in ran) or "map / assemble" + chr(10))
        rf = ["--ran-file", str(tmp / "ran.txt")]
    st, lg = _mbc1b_run(["--assemble", str(frags), "--out", str(out), *flags, *rf, *asm_extra],
                        site, None, live if asm_live is None else asm_live, names, (), "", build, asm_attempt)
    files = sorted(p.name for p in out.iterdir()) if out.exists() else []
    man = json.loads((out / "manifest.json").read_text()) if (out / "manifest.json").exists() else {}
    by = {c["fips"]: c for c in man.get("counties", [])}
    return st, files, man, out, by, lg, clogs, frags


def check_mbc1b_matrix():
    """mbC1b: the map build as a GitHub matrix (one job per county -> fragment on the private S3 prefix) + one assemble
    job; S3 + CloudFront is the only map data host (H7). Fake counties and tools only."""
    js = lambda out, n: json.loads((out / n).read_text(encoding="utf-8"))
    # The matrix gives the same answer as the one-job build.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]))
    handed = dict(_HANDED)
    one = _mbc1_build(_s([("FAKE01", "JACKSON")]), True, _site2())
    check(st == ["map_status=ok"] and files == one[1] and [by[f]["status"] for f in ("053", "081")] == ["ok", "ok"]
          and handed.get("053") == {"FAKE02": ["BRAVO B"], "FAKE04": ["DELTA D"]} and by["053"]["api"] == by["081"]["api"] == 1
          and handed.get("081") == {"0811A": ["MONROE M"]} and by["081"]["own"] == "own-081.pmtiles"
          and by["053"]["removals"] == "K1" and (out / "base-081.pmtiles").read_bytes() == b"NEWBASE081"
          and "Jackson ok, Monroe ok" in lg and "removal list: 1 parcels, 0 pending decoy sets" in lg and "matched" not in lg
          and all("fragment: built" in c for c in cl.values()),
          f"map_data (mbC1b): county jobs + assemble publish what the one-job build does: {st} {files} vs {one[1]}")
    check("ownership lines (2 counties, totals):" in lg and not any("ownership lines" in c for c in cl.values())
          and not any("with an owner name" in c for c in cl.values()),
          "map_data (mbC1b): ownership lines are reported by the assemble job; county logs print no named count (next to "
          "the published count it would give a county's removals)")
    clean = cl
    # A removal-list problem in one county: printed once by the assemble job, never in that county's log, and every
    # county's own (public) log reads exactly as in a run without the problem (numbers aside); names withheld everywhere.
    norm = lambda t: [re.sub(r"\d+", "N", ln) for ln in t.splitlines()]
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE99", "JACKSON")]))
    check(st == ["map_status=names-withheld"] and not any(n.startswith(("names-", "own-")) for n in files)
          and all(by[f]["status"] == "names-withheld" and by[f]["names"] is None and "api" not in by[f] for f in ("053", "081"))
          and lg.count("removal list: an entry matches no parcel") == 1 and not any("removal list: an entry" in c for c in cl.values())
          and all(norm(cl[f]) == norm(clean[f]) for f in ("053", "081")) and "ownership lines" not in lg,
          "map_data (mbC1b): one county's removal-list problem withholds names everywhere, printed once (assemble), not in "
          "the county's own log, which reads like every other county's")
    # The list changed between county jobs: no single version, so the names layer waits.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K1", "K2"))
    check(st == ["map_status=names-withheld"] and not any(n.startswith(("names-", "own-")) for n in files)
          and "changed while the counties were being built" in lg,
          "map_data (mbC1b): county jobs that read different removal-list versions publish no names file")
    # A county whose fragment never arrived (job failed / timed out) or is malformed keeps its last good map data.
    for kw, why in (({"drop": ("081",)}, "a missing fragment"), ({"extra": ("081",)}, "a fragment with an unexpected file"),
                    ({"fail": ("MONROE",)}, "a county build that failed")):
        st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), **kw)
        check(st == ["map_status=restored-no-names"] and by["053"]["status"] == "ok" and by["081"]["status"] == "restored-no-names"
              and (out / "base-081.pmtiles").read_bytes() == b"MBASE" and by["081"]["names"] is None and "api" not in by["081"]
              and "own-081.pmtiles" not in files and by["053"]["api"] == 1 and "evil.json" not in files,
              f"map_data (mbC1b): {why} -> that county keeps its last good files (never its names API marker, NA7bc), "
              f"the other publishes fresh")

    # S92: with one names county restored (its build failed), the names lines give the county count only: a parcel or
    # shard total over the counties published this run, subtracted from another run's, would give that county's named
    # count (and so its removals). Mutants that print the totals again must fail.
    def names_totals():
        st_, _, _, _, by_, lg_, cl_, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), fail=("MONROE",))
        lines = [ln for ln in "\n".join([lg_, *cl_.values()]).splitlines() if re.match(r"(::\w+::)?names( API)?:", ln)]
        bad = [ln for ln in lines if re.search(r"\d", re.sub(r"\b\d+ count(y|ies)\b", "", ln))]
        ok = st_ == ["map_status=restored-no-names"] and by_["053"].get("api") == 1 and by_["081"]["status"] == "restored-no-names"
        return ok, bad, lines

    ok92, bad92, lines92 = names_totals()
    check(ok92 and not bad92 and "names: for the names API in 1 county" in lines92,
          f"map_data (S92): one names county restored -> the names lines print county counts only: {bad92} {lines92}")
    import inspect
    src92 = {f: inspect.getsource(getattr(map_data, f)) for f in ("finish", "write_names_api")}
    for fn, old, new in (("finish", """print(f"names: for the names API in {counties(shown['published'][0])}")""",
                          """print(f"names: for the names API in {counties(shown['published'][0])}, {shown['published'][1]} parcels in all")"""),
                         ("write_names_api", """print(f"names API: staged {counties(len(counties_))}\"""",
                          """print(f"names API: staged {files} shard files for {counties(len(counties_))}\"""")):
        saved = getattr(map_data, fn)
        try:
            ok_, bad_m = src92[fn].count(old) == 1, []
            if ok_:
                exec(src92[fn].replace(old, new), vars(map_data))
                ok_, bad_m, _ = names_totals()   # the scenario itself must still run as before: only the total fails it
        finally:
            setattr(map_data, fn, saved)
        check(ok_ and bool(bad_m), f"map_data (S92): the mutant that prints {fn}'s total again must fail the names-line test")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, site=_site2(monroe=False), drop=("081",))
    check(st == ["map_status=partial"] and by["081"]["status"] == "none" and not any("-081" in n for n in files),
          "map_data (mbC1b): a county with no fragment and no last good copy is listed with status none (run: partial)")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, drop=("053", "081"))
    check(st == ["map_status=restored-no-names"] and "base-081.pmtiles" in files and not any(n.startswith("names-") for n in files),
          "map_data (mbC1b): no fragment at all restores the whole deployed set (names dropped while names are off)")
    # Names off (kill switch): no county job writes a names file, nothing named names-* anywhere.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), live=False)
    check(st == ["map_status=ok"] and not any(n.startswith(("names-", "own-")) for n in files)
          and all(by[f]["names"] is None and by[f]["own"] is None and "api" not in by[f] for f in ("053", "081")),
          "map_data (mbC1b): NAMES_LIVE not true -> no names / ownership file from any county job")
    # NAMES_COUNTIES: only listed counties' jobs keep names.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), names=("053",))
    check(by["053"].get("api") == 1 and "api" not in by["081"] and not any(n.startswith(("names-081", "own-081")) for n in files),
          "map_data (mbC1b): names only for counties in NAMES_COUNTIES")
    # Dry runs.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), simulate="source")
    check(st == ["map_status=restored"] and all("simulated source failure" in c for c in cl.values()),
          "map_data (mbC1b): the source dry run builds no county and restores the last good map data")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), simulate="privacy")
    check(st == ["map_status=names-withheld"] and not any(n.startswith("names-") for n in files),
          "map_data (mbC1b): the privacy dry run withholds the names layer")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), live=False, dry=True)
    check(st == ["map_status=ok", "names_dry_run=pass"] and not any(n.startswith("names-") for n in files)
          and "names dry run (2 counties, totals): PASS" in lg and "ownership dry run (2 counties, totals): PASS" in lg
          and not any("PASS" in c for c in cl.values()),
          "map_data (mbC1b): the names dry run checks every county in its own job, reports it from the assemble job, "
          "publishes none, passes overall")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE99", "JACKSON")]), live=False, dry=True)
    check(st == ["map_status=names-withheld", "names_dry_run=fail"] and lg.count("names dry run: FAILED: removal list") == 1
          and not any("FAILED" in c or "PASS" in c for c in cl.values()) and "PASS" not in lg,
          "map_data (mbC1b): a removal-list failure in the dry run is printed once by the assemble job (and no county's "
          "PASS line, so none stands out)")
    # mbC1b-2 (merger finding on #28): with several counties the assemble log prints no per-county names, Private,
    # ownership or dry-run count (next to the public V12 roll it would place removals in a county), only totals; with
    # one county its own lines are the totals. Names live for both + the dry run: every kind of count line is exercised.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), dry=True)
    cty = re.compile(r"Jackson|Monroe|\(\w+ County\)")
    per = [ln for ln in lg.splitlines() if cty.search(ln) and re.search(r"\d", ln) and not ln.startswith("map data (")]
    tot = {k: re.search(k + r" \(2 counties, totals\): (PASS\. )?(\d+) parcels", lg) for k in
           ("ownership dry run", "ownership lines")}
    tot["names dry run"] = re.search(r"names dry run \(2 counties, totals\): PASS\. Removal list \d+ entries", lg)
    singles = {}
    for f in ("053", "081"):
        _, _, _, _, _, lg1, cl1, _ = _mbc1b(_s([("FAKE01", "JACKSON")] if f == "053" else []), dry=True, build=(f,), names=(f,))
        singles[f] = "\n".join([lg1, *cl1.values()])   # one county: S92, still totals (of one) from the assemble job
    one = lambda t, k: int(re.search(k + r" \(1 county, totals\): (?:PASS\. )?(\d+) parcels", t).group(1))
    check(st == ["map_status=ok", "names_dry_run=pass"] and not per and all(tot.values())
          and "names: for the names API in 2 counties" in lg and "names file:" not in lg and "names: served" not in lg
          and int(tot["ownership dry run"].group(2)) == sum(one(singles[f], "ownership dry run") for f in singles)
          and int(tot["ownership lines"].group(2)) == sum(one(singles[f], "ownership lines") for f in singles)
          and all(re.search(r"names dry run \(1 county, totals\): PASS\. Removal list \d+ entries", singles[f]) for f in singles)
          # S92: no named / Private / names-file size total in any dry-run line (they follow the removal list)
          and not re.search(r"would show a name|Private \(blank|names files \d", lg + "\n".join(singles.values())),
          f"map_data (mbC1b-2): several counties -> the assemble log has totals only (names, dry run, ownership), equal to "
          f"the single-county sums; per-county count lines: {per[:3]}")
    # S92: a CI build list of one county (--fragment / --assemble) logs like several: never the single-county lines (its
    # named count, the removals matched in it, its names API shard counts), whose numbers follow its removals.
    _md92 = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    check(all(not re.search(r"matched \d|with an owner name|names: served|names API shards:|^ownership lines:|parcels in all|named parcels",
                            singles[f], re.M) for f in singles)
          and _md92.count("write_fragment(a, todo[0], Path(a.fragment), work, supp, names_live, names_fips, True)") == 1
          and _md92.count("        multi, lst = True, None") == 1,
          "map_data (S92): the CI paths (--fragment, --assemble) always log as several counties, even with one built")
    # S92b: step outputs and env values show in the public Actions log. No removal-dependent count may go there: the
    # names stage's outputs, names_publish's emit() keys and map_data's emit_var() names are pinned (a new one fails
    # here until it's classified as removal-free), and the staged object count never leaves the private bucket.
    _np92 = (ROOT / "tools" / "names_publish.py").read_text(encoding="utf-8")
    _wf92 = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / ".github" / "workflows").glob("*.yml")))
    _emit_np = {k for args in re.findall(r"\bemit\(([^)]*)\)", _np92) for k in re.findall(r"(\w+)=", args)}
    _emit_md = set(re.findall(r'\bemit_var\("(\w+)"', _md92))
    _nstage = set(re.findall(r"steps\.nstage\.outputs\.(\w+)", _wf92))
    check(_emit_np == {"staged", "run", "built", "counties", "switched"} and _nstage <= {"staged", "run", "built", "counties"}
          and _emit_md == {"names_missing", "cwd_status", "status_words", "none_why", "refused", "names_failclosed",
                           "names_thin"}   # S92c: a county count from the raw roll only
          and not re.search(r"API_FILES|names_files|nstage\.outputs\.files", _wf92 + _np92)
          and "MARK_RE.fullmatch" in _np92,
          f"S92b: step outputs / env carry no removal-dependent count (pinned output names): {_emit_np} {_nstage} {_emit_md}")
    # Names published for one county, the other built without names (like Kenosha today): still no per-county count.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",))
    check(st == ["map_status=ok"] and "names: for the names API in 1 county\n" in lg
          and "names: not published for 1 county (not in NAMES_COUNTIES)" in lg and "would show a name" not in lg
          and not [ln for ln in lg.splitlines() if cty.search(ln) and re.search(r"\d", ln) and not ln.startswith("map data (")],
          "map_data (mbC1b-2): names for one of several counties -> totals per kind, no county named next to a count")
    # Merger nit on #28: without a readable list while names are live, a county outside NAMES_COUNTIES doesn't claim
    # names are off.
    _, lgm = _mbc1b_run(["--counties", "081", "--fragment", str(Path(_tf.mkdtemp()) / "f")], _site2(), None, True, ("053",))
    _, lgo = _mbc1b_run(["--counties", "081", "--fragment", str(Path(_tf.mkdtemp()) / "f")], _site2(), None, False, ("053",))
    check("removal list: not available (no names are published from this run)" in lgm and "not live" not in lgm
          and "owner names are not live, so continuing without names" in lgo,
          "map_data: the 'removal list: not available' line says what happens with names live / off")
    # One county left in a totals bucket (the other's fragment missing): its counts would be its own, so none printed.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, dry=True, drop=("081",))
    check("names dry run: PASS in 1 county; counts are printed only when every built county passes" in lg
          and "ownership dry run: PASS in 1 county;" in lg
          and not re.search(r"dry run \(1 count[^)]*\)[^\n]*\d+ parcels", lg),
          "map_data (mbC1b-2): a dry run where not every built county passed prints no counts")
    # Names off and no removal list yet (nothing read): a re-run still reuses the other counties' names-free fragments.
    st, files, man, out, by, lg, cl, _ = _mbc1b(None, live=False, keys=("", ""), attempts=["2", "1"], asm_attempt="2")
    check(st == ["map_status=ok"] and by["081"]["status"] == "ok" and "earlier run attempt" not in lg,
          f"map_data (mbC1b-2): with no list read, a re-run reuses earlier names-free fragments: {st}")
    # mbC1b-2 review (code reviewer): two runs, one where Monroe failed (restored), must not differ in any number on a
    # line both logs print (so no total can be subtracted to give one county's count). Not compared: county counts and
    # the sizes line (file bytes are in the public manifest anyway).
    def _numlines(t):
        out = {}
        for ln in t.splitlines():
            if ln.startswith("sizes: "):
                continue
            ln = re.sub(r"\d+ count(y|ies)", "C", ln)
            if re.search(r"\d", ln):
                out.setdefault(re.sub(r"\d+", "N", ln), []).append(re.findall(r"\d+", ln))
        return out
    for kw in ({}, {"dry": True}, {"dry": True, "live": False}):
        _, _, _, _, _, lga, _, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",), **kw)
        _, _, _, _, _, lgb, _, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",), fail=("MONROE",), **kw)
        na, nb = _numlines(lga), _numlines(lgb)
        diff = [k for k in set(na) & set(nb) if na[k] != nb[k]]
        check(not diff and "Monroe restored" in lgb,
              f"map_data (mbC1b-2): a run with a county failed prints no number that differs from a full run's on the "
              f"same line ({kw}): {diff[:2]}")
    # A fragment's carried log items are warnings or integer counts of a known kind only.
    check(map_data.line_ok("::warning::x") and map_data.line_ok({"k": "dry", "names": 3})
          and not map_data.line_ok({"k": "dry", "names": "SMITH"}) and not map_data.line_ok({"k": "other", "n": 1})
          and not map_data.line_ok({"k": "own", "n": True}) and not map_data.line_ok(["x"]),
          "map_data.line_ok: fragment log items are strings or integer-only count dicts of a known kind")
    # A fragment that says it built fine but has no ids file is malformed (never publish ids = null).
    tmp2 = Path(_tf.mkdtemp())
    for fips in ("053", "081"):
        _mbc1b_run(["--counties", fips, "--fragment", str(tmp2 / fips)], _site2(), _s([("FAKE01", "JACKSON")]))
    (tmp2 / "081" / "ids.json").unlink()
    fj = tmp2 / "081" / "fragment.json"
    fj.write_text(json.dumps(dict(json.loads(fj.read_text()), files=[n for n in json.loads(fj.read_text())["files"]
                                                                    if n != "ids.json"])))
    st, lg = _mbc1b_run(["--assemble", str(tmp2), "--out", str(tmp2 / "out")], _site2())
    m2 = js(tmp2 / "out", "manifest.json")
    check(st == ["map_status=restored-no-names"] and {c["fips"]: c["status"] for c in m2["counties"]} == {"053": "ok", "081": "restored-no-names"},
          "map_data (mbC1b): a built fragment without its ids file is malformed (that county keeps its last good data)")
    # mbC1b-2 re-runs: a county job re-run in attempt 2 proves the removal-list version; a county job that wasn't re-run
    # keeps its attempt-1 fragment, used only if it read that same version (review 8 / 83325ed: never names built
    # against another list version). Jackson re-run (attempt 2), Monroe from attempt 1.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["2", "1"], asm_attempt="2")
    check(st == ["map_status=ok"] and by["053"]["status"] == "ok" and by["081"]["status"] == "ok"
          and (out / "base-081.pmtiles").read_bytes() == b"NEWBASE081" and _HANDED.get("081") == {"0811A": ["MONROE M"]}
          and by["081"]["removals"] == "K1" and by["081"]["api"] == 1,
          f"map_data (mbC1b-2): a re-run reuses an earlier attempt's fragment read under the same removal list: {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K1"), attempts=["2", "1"],
                                                asm_attempt="2")
    check(st == ["refused=1", "map_status=restored-no-names"] and by["053"]["status"] == "ok" and by["053"]["removals"] == "K2"
          and by["081"]["status"] == "restored-no-names" and (out / "base-081.pmtiles").read_bytes() == b"MBASE"
          and by["081"]["names"] is None and not any(n.startswith(("names-081", "own-081")) for n in files)
          and "from an earlier run attempt" in lg,
          f"map_data (mbC1b-2): an earlier attempt's fragment read under another list version is refused (last good "
          f"files, its names API marker dropped): {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K2"), attempts=["2", "1"],
                                                asm_attempt="2")
    check(st == ["map_status=ok"] and by["081"]["removals"] == "K2" and by["053"]["removals"] == "K2",
          f"map_data (mbC1b-2): a changed list that both attempts read alike: both fresh, names with the new version: {st}")
    # Only the assemble job re-run (every fragment from attempt 1): the job list has no county job, which counts as
    # unknown (every county re-ran, review of ff5cac4), so no earlier fragment is used: names live -> nothing new is
    # published (no-proof); names off -> the last good map data is restored without names.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["1", "1"], asm_attempt="2")
    check(st == ["refused=2", "map_status=no-proof"] and not man and "::error::map data: no county fragment from this run attempt arrived" in lg,
          f"map_data (mbC1b-2): an assemble-only re-run with names live publishes nothing new (S3 keeps last good): {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), live=False, attempts=["1", "1"], asm_attempt="2")
    check(st == ["refused=2", "map_status=restored-no-names"] and (out / "base-081.pmtiles").read_bytes() == b"MBASE"
          and not any(n.startswith(("names-", "own-")) for n in files),
          f"map_data (mbC1b-2): an assemble-only re-run with names off uses no earlier fragment (last good, no names): {st}")
    # Kill switch flipped on before an assemble-only re-run: fragments with names are never used without proof.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), asm_live=False, attempts=["1", "1"],
                                                asm_attempt="2")
    check(st == ["refused=2", "map_status=restored-no-names"] and not any(n.startswith(("names-", "own-")) for n in files),
          f"map_data (mbC1b-2): an assemble-only re-run never uses fragments with names (names now off): {st}")
    # A later attempt's fragment (or another run's) is never read.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["2", "3"], asm_attempt="2")
    check(st == ["map_status=restored-no-names"] and by["081"]["status"] == "restored-no-names",
          f"map_data (mbC1b-2): a fragment from a later attempt than the assemble job's is refused: {st}")
    # mbC1b-2 review (silent failure 1): a county whose job ran again in this attempt but delivered no fragment (upload
    # failed) is never stood in for by its earlier attempt's fragment; with no job list (API down) every county counts
    # as re-run (fail closed).
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["2", "1"], asm_attempt="2",
                                                ran=["053", "081"])
    check(st == ["refused=1", "map_status=restored-no-names"] and by["081"]["status"] == "restored-no-names"
          and (out / "base-081.pmtiles").read_bytes() == b"MBASE" and "ran in this run attempt but delivered no fragment" in lg,
          f"map_data (mbC1b-2): a re-run county job without a fragment never falls back to its earlier attempt: {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["2", "1"], asm_attempt="2",
                                                ran="unknown")
    check(st == ["refused=1", "map_status=restored-no-names"] and by["081"]["status"] == "restored-no-names"
          and "job list was unavailable" in lg,
          f"map_data (mbC1b-2): without the attempt's job list no earlier-attempt fragment is used: {st}")
    check(map_data.read_ran("", map_data.load_counties()[0]) is None,
          "map_data.read_ran: no job list -> None (unknown)")
    _rf = Path(_tf.mkdtemp()) / "ran.txt"
    _rf.write_text("map / counties\nmap / county Monroe\nmap / assemble\ncounty Nowhere\n", encoding="utf-8")
    check(map_data.read_ran(str(_rf), map_data.load_counties()[0]) == {"081"},
          "map_data.read_ran: 'map / county <Name>' job names -> FIPS; other jobs and unknown names ignored")
    _rf.write_text("map / counties\nmap / assemble\n", encoding="utf-8")
    check(map_data.read_ran(str(_rf), map_data.load_counties()[0]) is None,
          "map_data.read_ran: a job list without any county job -> None (unknown, every county counts as re-run)")
    # (silent failure 7) an earlier attempt's failed fragment is dropped with a warning.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), fail=("MONROE",), attempts=["2", "1"],
                                                asm_attempt="2")
    check("its build failed in an earlier run attempt and its job wasn't re-run" in lg and by["081"]["status"] == "restored-no-names",
          f"map_data (mbC1b-2): an earlier attempt's failed fragment is dropped with a warning: {st}")
    # Test analyzer P1-P4 (mbC1b-2 review).
    def _asm(frags, live=True, attempt="2"):
        out = Path(_tf.mkdtemp()) / "out"
        st, lg = _mbc1b_run(["--assemble", str(frags), "--out", str(out)], _site2(), None, live, ("053", "081"), (), "",
                            ("053", "081"), attempt)
        man = js(out, "manifest.json") if (out / "manifest.json").exists() else {}
        return st, out, {c["fips"]: c for c in man.get("counties", [])}, lg
    # P1: an earlier attempt's FAILED fragment adds nothing (its older list state must not withhold names everywhere).
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K1"), fail=("MONROE",),
                                                attempts=["2", "1"], asm_attempt="2")
    check(by["053"]["status"] == "ok" and by["053"]["api"] == 1 and by["053"]["removals"] == "K2"
          and by["081"]["status"] == "restored-no-names", f"P1 old failed fragment ignored: {st} {by}")
    # P2: a fragment from another run id (same attempt number) is refused.
    frags = Path(_tf.mkdtemp()) / "frags"
    for f in ("053", "081"):
        _mbc1b_run(["--counties", f, "--fragment", str(frags / f), "--simulate", "", "--names-dry-run", "false"], _site2(),
                   _s([("FAKE01", "JACKSON")]), True, ("053", "081"), (), "K1", ("053", "081"), "1")
    p = frags / "081" / "fragment.json"
    fr = json.loads(p.read_text())
    fr["run"] = "999-1"
    p.write_text(json.dumps(fr))
    st, out, by, lg = _asm(frags, attempt="1")
    check(by["081"]["status"] == "restored-no-names" and (out / "base-081.pmtiles").read_bytes() == b"MBASE",
          f"P2 another run's fragment refused: {st} {by.get('081')}")
    # P3: this attempt read no single list version (unreadable) -> an earlier attempt's fragment WITH names is not used.
    frags = Path(_tf.mkdtemp()) / "frags"
    _mbc1b_run(["--counties", "053", "--fragment", str(frags / "053"), "--simulate", "", "--names-dry-run", "false"], _site2(),
               None, True, ("053", "081"), (), "K1", ("053", "081"), "2")
    _mbc1b_run(["--counties", "081", "--fragment", str(frags / "081"), "--simulate", "", "--names-dry-run", "false"], _site2(),
               _s([("FAKE01", "JACKSON")]), True, ("053", "081"), (), "K1", ("053", "081"), "1")
    st, out, by, lg = _asm(frags)
    check(by and (out / "base-081.pmtiles").read_bytes() == b"MBASE" and by["081"]["names"] is None and "api" not in by["081"],
          f"P3 named old fragment refused when this attempt read no version: {st} {by.get('081')}")
    # P4: assemble-only re-run, names live, earlier fragments all names-free (list unreadable in attempt 1): no-proof.
    st, files, man, out, by, lg, cl, _ = _mbc1b(None, attempts=["1", "1"], asm_attempt="2")
    check(st == ["refused=2", "map_status=no-proof"] and not man and "no county fragment from this run attempt arrived" in lg,
          f"P4 assemble-only re-run with names live and names-free fragments publishes nothing: {st}")
    # _read_one: a fragment carrying a non-count log item (a name in a counts dict) is malformed.
    frags = Path(_tf.mkdtemp()) / "frags"
    for f in ("053", "081"):
        _mbc1b_run(["--counties", f, "--fragment", str(frags / f)], _site2(), _s([("FAKE01", "JACKSON")]))
    p = frags / "081" / "fragment.json"
    fr = json.loads(p.read_text())
    fr["lines"] = [{"k": "dry", "names": "SOMEONE"}]
    p.write_text(json.dumps(fr))
    st, out, by, lg = _asm(frags, attempt="1")
    check(by["081"]["status"] == "restored-no-names" and "SOMEONE" not in lg,
          f"map_data._read_one: a fragment whose log items aren't integer counts is refused: {st}")
    # mbC1b-2 (Gate 1 follow-up) + NA7a (SecOps S46a): EVERY county's ids file lists every parcel ID (the tiles' pid
    # set, nothing about removals), names county or not, names withheld or not. The removals Lambda still finds every
    # real parcel in its index, so requests validate.
    jall = ["FAKE01", "FAKE02", "FAKE03", "FAKE04", "FAKE05"]
    for kw, why in (({}, "a clean run"), ({"supp": _s([("FAKE99", "JACKSON")])}, "a removal-list problem"),
                    ({"live": False}, "names off"), ({"supp": None}, "no removal list")):
        supp = kw.pop("supp", _s([("FAKE01", "JACKSON")]))
        st, files, man, out, by, lg, cl, _ = _mbc1b(supp, names=("053",), **kw)
        check(by["081"]["ids_kind"] == "all" and js(out, by["081"]["ids"]) == ["0811A", "0811B"]
              and by["053"]["ids_kind"] == "all" and js(out, by["053"]["ids"]) == jall and not map_data.ids_named(man),
              f"map_data (NA7a): every county's ids file lists every parcel ID ({why}): {by['081']} {by['053'].get('ids_kind')}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",))
    check(by["053"].get("api") == 1 and by["053"]["ids_kind"] == "all" and js(out, by["053"]["ids"]) == jall
          and "FAKE01" not in _HANDED.get("053", {"FAKE01": 1}),
          "map_data (NA7a): a names county's ids file lists every parcel, removed ones too (not the names file's keys)")
    # Privacy sign-off (1): a tiles-only county's "all" index is byte-identical whatever the removal list says: none, an
    # unreadable one, removals elsewhere, or a removal in that very county.
    raw = []
    for supp in (_s([("FAKE01", "JACKSON")]), _s([("FAKE01", "JACKSON"), ("0811A", "MONROE")]), _s([]), None):
        st, files, man, out, by, lg, cl, _ = _mbc1b(supp, names=("053",))
        raw.append((out / by["081"]["ids"]).read_bytes() if by["081"].get("ids") else None)
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("0811A", "MONROE")]), names=("053",), live=False)
    raw.append((out / by["081"]["ids"]).read_bytes() if by["081"].get("ids") else None)
    check(raw[0] is not None and all(r == raw[0] for r in raw),
          "map_data (mbC1b-2): a tiles-only county's all-parcels ids file is byte-identical with and without a removal "
          "list, with a removal in that county, and with names off")
    # guard (NA7a): a names-kind ids file (or one without a kind) is refused everywhere, names published or not.
    gd = Path(_tf.mkdtemp())
    (gd / "ids-081.json").write_text('["0811A"]')
    for kind, ok, nf, want in (("named", False, None, False), ("named", True, {"053"}, False), ("named", True, {"081"}, False),
                               ("named", True, None, False), ("all", False, None, True), ("all", True, {"081"}, True),
                               (None, False, None, False), (None, True, None, False), ("ALL", True, None, False)):
        c = {"fips": "081", "ids": "ids-081.json"}
        if kind:
            c["ids_kind"] = kind
        (gd / "manifest.json").write_text(json.dumps({"files": {"ids-081.json": {}}, "counties": [c]}))
        try:
            map_data.guard(gd, names_ok=ok, names_fips=nf)
            got = True
        except map_data.Fail:
            got = False
        check(got == want, f"map_data.guard: ids_kind {kind}, names ok {ok}, NAMES_COUNTIES {nf} -> allowed {want}")
    # restore (NA7a): a names-kind ids file is dropped, with or without its names file (kill switch, changed list, left
    # NAMES_COUNTIES, or names kept): the next build of the county writes an all-parcels one.
    r = _restore(_fake_site("K1", kind=None), "")
    check(r[0] == "restored-no-names" and "ids-053.json" not in r[1] and json.loads(r[2])["counties"][0]["ids"] is None,
          f"map_data.restore: a names index is dropped together with its names file: {r[1]}")
    # S46 C2: names never stay without the county's all-parcels index, so a dropped names index takes its names API
    # marker, ownership file (and status ok) with it, even for the same list version.
    r = _restore(_fake_site("K1", kind=None), "K1")
    c0 = json.loads(r[2])["counties"][0]
    check(r[0] == "restored-no-names" and "ids-053.json" not in r[1] and "own-053.pmtiles" not in r[1]
          and "api" not in c0 and c0["ids"] is None and not map_data.ids_named(json.loads(r[2])),
          f"map_data.restore (NA7a, S46): a names index is dropped with the names API marker, even for the same list: {r[:2]}")
    r = _restore(_fake_site("K1"), "K1")
    check(r[0] == "restored" and "ids-053.json" in r[1] and "own-053.pmtiles" in r[1]
          and json.loads(r[2])["counties"][0].get("api") == 1,
          f"map_data.restore (NA7bc, S46): an all-parcels index, the names API marker and the ownership file stay for the "
          f"same list version: {r[:2]}")
    r = _restore(_fake_site("K1", legacy=True), "K1")
    check(r[0] == "restored" and "ids-053.json" in r[1] and "own-053.pmtiles" in r[1]
          and not any(n.startswith("names-") for n in r[1]) and json.loads(r[2])["counties"][0].get("api") == 1
          and json.loads(r[2])["counties"][0]["names"] is None,
          f"map_data.restore (NA7bc): a pre-NA7bc names file is dropped next to a kept names API marker: {r[:2]}")
    cfg = {"fips": "053", "name": "Jackson", "bbox": [0, 0, 1, 1]}
    s5 = _fake_site("K1", kind=None)
    e, st = map_data.restore_county(json.loads(s5["L/manifest.json"]), "L/", Path(_tf.mkdtemp()), cfg, "",
                                    fetch=lambda u: (s5[u], {}))
    check(st == "restored-no-names" and e["ids"] is None and e["names"] is None and "api" not in e and e["own"] is None,
          f"map_data.restore_county: a names index is dropped with the names API marker: {e}")
    # Rollout (NA7a): the live manifest at the merge lists names indexes without ids_kind (or "named"). restore() and
    # restore_county() drop them whether the names file stays or not; guard() then passes.
    fl = {"base-053.pmtiles": b"BASE", "overlays-053.pmtiles": b"OVER", "ids-053.json": b'["FAKE01","FAKE09"]',
          "names-053-0123456789ab.json": b'{"FAKE01":["ALPHA A"]}', "own-053.pmtiles": b"OWN"}
    lc = {"fips": "053", "name": "Jackson", "bbox": [-91.17, 44.07, -90.31, 44.6], "status": "ok",
          "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles", "ids": "ids-053.json",
          "names": "names-053-0123456789ab.json", "own": "own-053.pmtiles", "removals": "K1",
          "asof": {"parcels": "2026-06-01", "parcels_release": "V12", "dnr": "2026-11-30", "basemap": "20261201"}}
    lman = {"version": 2, "built": "2026-12-03T00:00:00Z", "base": None, "overlays": None, "own": None,
            "files": {k: {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()} for k, v in fl.items()}, "counties": [lc]}
    lsite = {"L/" + k: v for k, v in fl.items()}
    lsite["L/manifest.json"] = json.dumps(lman).encode()
    lf = lambda u: (lsite[u], {})
    r = _restore(lsite, "K1")
    gok = True
    try:
        map_data.guard(r[3], names_ok=True, names_fips={"053"})
    except map_data.Fail:
        gok = False
    check(r[0] == "restored-no-names" and "ids-053.json" not in r[1] and not any(n.startswith(("names-", "own-")) for n in r[1])
          and json.loads(r[2])["counties"][0]["status"] == "restored" and gok,
          f"map_data.restore (NA7a, NA7bc, S46): a pre-ids_kind names index is dropped; a pre-NA7bc names file (no names "
          f"API marker) and its ownership file too (guard passes): {r[:2]}")
    r = _restore(lsite, "K2")
    check(r[0] == "restored-no-names" and "ids-053.json" not in r[1] and json.loads(r[2])["counties"][0]["ids"] is None,
          f"map_data.restore: a pre-ids_kind names index goes with its names file: {r[:2]}")
    cfg = {"fips": "053", "name": "Jackson", "bbox": lc["bbox"]}
    e, st = map_data.restore_county(json.loads(lsite["L/manifest.json"]), "L/", Path(_tf.mkdtemp()), cfg, "K1", fetch=lf)
    check(st == "restored-no-names" and e["ids"] is None and "ids_kind" not in e and not e.get("names") and not e.get("own"),
          f"map_data.restore_county (NA7a, NA7bc, S46): a pre-ids_kind names index is dropped, its names file too: {e.get('ids_kind')}")
    for kind in ("named", "all"):
        lm = json.loads(lsite["L/manifest.json"])
        lm["counties"][0]["ids_kind"] = kind
        e, st = map_data.restore_county(lm, "L/", Path(_tf.mkdtemp()), cfg, "K1", fetch=lf)
        check(st == "restored-no-names" and not e.get("names") and "api" not in e
              and (e["ids"] == "ids-053.json") == (kind == "all") and e.get("ids_kind") == (kind if kind == "all" else None),
              f"map_data.restore_county (NA7a): an ids_kind {kind} index is {'kept' if kind == 'all' else 'dropped'}: {e.get('ids')}")
    e, st = map_data.restore_county(json.loads(lsite["L/manifest.json"]), "L/", Path(_tf.mkdtemp()), cfg, "K2", fetch=lf)
    check(st == "restored-no-names" and e["ids"] is None and "ids_kind" not in e,
          "map_data.restore_county: a pre-ids_kind names index goes with its names file")
    # Reuse (merger nit): an earlier attempt's fragment that doesn't depend on the removal list (tiles-only county: no
    # names, all-parcels ids, no error) is reused even when it read another list version, and its stale list read
    # doesn't withhold names elsewhere.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",), keys=("K2", "K1"),
                                                attempts=["2", "1"], asm_attempt="2")
    check(st == ["map_status=ok"] and by["081"]["status"] == "ok" and by["081"]["ids_kind"] == "all"
          and by["053"].get("api") == 1 and by["053"].get("removals") == "K2",
          f"map_data (mbC1b-2): a list-free earlier fragment is reused across list versions; names still published: {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K1"),
                                                attempts=["2", "1"], asm_attempt="2")
    check("refused=1" in st and not by["081"].get("names") and "api" not in by["081"],
          f"map_data (mbC1b-2): an earlier fragment with names and another list version is still refused: {st}")
    # Code review of PR #29: a reused list-free fragment's removal-list ERROR still withholds names everywhere (an entry
    # that matches no parcel is only seen by the county it names, here Monroe's old attempt).
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON"), ("081Z", "MONROE")]), names=("053",),
                                                attempts=["2", "1"], asm_attempt="2")
    check("map_status=names-withheld" in st and "api" not in by["053"] and not any(n.startswith("names-") for n in files),
          f"map_data (mbC1b-2): a reused tiles-only fragment's list error withholds names in every county: {st}")
    # NA7a review: every county's ids file is "all" now, so a names county whose names were withheld (a removal-list
    # error in its own job) is NOT list-free: its earlier-attempt fragment is refused under another list version.
    check(not map_data.list_free({"pub": True, "ids_kind": "all"}) and map_data.list_free({"pub": False, "ids_kind": "all"}),
          "map_data.list_free (NA7a): a fragment built while names were live for its county is never list-free")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE99", "JACKSON")]), names=("053",), keys=("K1", "K2"),
                                                attempts=["1", "2"], asm_attempt="2")
    check("refused=1" in st and by["053"]["status"] != "ok",
          f"map_data (NA7a): a names county's earlier fragment withheld by a list error isn't reused as list-free: {st}")
    # NoProof still reports the fragments it refused before stopping (map-alert names them).
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), attempts=["1", "1"], asm_attempt="2",
                                                ran=["081"])
    check(st == ["refused=1", "map_status=no-proof"],
          f"map_data (mbC1b-2): no-proof after a refused fragment still emits refused: {st}")
    # restore(): dropping only a names index (after a names-withheld run) keeps status restored.
    wsite = _fake_site()
    wm = json.loads(wsite["L/manifest.json"])
    wm["counties"][0].pop("ids_kind", None)
    wsite["L/manifest.json"] = json.dumps(wm).encode()
    r = _restore(wsite, "")
    check(r[0] == "restored" and "ids-053.json" not in r[1],
          f"map_data.restore: only a names index dropped -> status restored (not restored-no-names): {r[:2]}")
    # A fragment folder with a file its fragment.json didn't list (left by an earlier upload) is refused.
    tmp3 = Path(_tf.mkdtemp())
    for fips in ("053", "081"):   # names for Jackson only, so Monroe's fragment lists no own / names file
        _mbc1b_run(["--counties", fips, "--fragment", str(tmp3 / fips)], _site2(), _s([("FAKE01", "JACKSON")]), True, ("053",))
    (tmp3 / "081" / "own.pmtiles").write_bytes(b"STALE OWN")
    (tmp3 / "081" / "names.json").write_bytes(b'{"0811A":["STALE"]}')
    st, lg = _mbc1b_run(["--assemble", str(tmp3), "--out", str(tmp3 / "out")], _site2(), None, True, ("053",))
    m3 = js(tmp3 / "out", "manifest.json")
    check(st == ["map_status=restored-no-names"] and {c["fips"]: c["status"] for c in m3["counties"]} == {"053": "ok", "081": "restored-no-names"}
          and not any(p.name.startswith(("names-081", "own-081")) for p in (tmp3 / "out").iterdir()),
          "map_data (mbC1b): a fragment with a file it didn't list (a stale own / names file) is refused")
    # (a) Kill switch flipped mid-run: county jobs built names, the assemble job reads NAMES_LIVE false -> no names / own.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), asm_live=False)
    check(st == ["map_status=ok"] and man.get("names") is None and all(by[f]["names"] is None and by[f]["own"] is None
                                                                       and "api" not in by[f] for f in ("053", "081"))
          and not any(n.startswith(("names-", "own-")) for n in files),
          f"map_data (mbC1b): NAMES_LIVE turned off mid-run -> nothing named names-* / own-* is published: {files}")
    check(all(by[f].get("ids_kind") == "all" for f in ("053", "081")) and not map_data.ids_named(man),
          f"map_data (NA7a): NAMES_LIVE turned off mid-run -> the all-parcels ids files are still published: {files}")
    # (b) One county fails while the removal list changed (K2, deployed K1): the restored county loses its names, the
    # fresh one publishes names; every county failing under K2 restores everything without names.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K2"), fail=("MONROE",))
    check(st == ["map_status=restored-no-names"] and by["081"]["status"] == "restored-no-names" and by["081"]["names"] is None
          and by["053"]["status"] == "ok" and by["053"]["api"] == 1 and by["053"]["removals"] == "K2",
          f"map_data (mbC1b): a failed county under a changed list restores without names, the other publishes: {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), keys=("K2", "K2"), drop=("053", "081"))
    check(st == ["map_status=restored-no-names"] and not any(n.startswith(("names-", "own-")) for n in files),
          f"map_data (mbC1b): every county failing under a changed list restores without names: {st} {files}")
    # (c) Production today: a one-county matrix (Jackson) gives what the one-job build gives.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), build=("053",), names=("053",))
    tmp4 = Path(_tf.mkdtemp())
    st1, _ = _mbc1b_run(["--out", str(tmp4)], _site2(), _s([("FAKE01", "JACKSON")]), True, ("053",), (), "K1", ("053",), one_job=True)
    m1 = js(tmp4, "manifest.json")
    check(st == st1 == ["map_status=ok"] and files == sorted(p.name for p in tmp4.iterdir())
          and [c["fips"] for c in man["counties"]] == ["053"]
          and {k: v for k, v in man["counties"][0].items() if k != "asof"} == {k: v for k, v in m1["counties"][0].items() if k != "asof"}
          and man["files"] == m1["files"],
          f"map_data (mbC1b): a one-county matrix publishes exactly what the one-job build does: {files}")
    # H7 kill switch end to end: names off -> the assembled set has no names / own, and publishing it to an S3 that still
    # has them deletes every one and invalidates them (fake aws CLI).
    import types
    import mapdata_s3 as ms
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), live=False)
    remote = {"Contents": [{"Key": "site/map/data/" + n, "ETag": '"x"', "Size": 1} for n in
                           ("manifest.json", "names-053-0123456789ab.json", "own-081.pmtiles", "names-081-0123456789ab.json",
                            "base-053.pmtiles")]}
    calls = []

    def fake(cmd):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(remote) if cmd[2] == "list-objects-v2" else "{}")
    with contextlib.redirect_stdout(io.StringIO()):
        pl = ms.publish(str(out), st[-1].split("=")[1], False, "b", "d", run=fake)
    dels = sorted(c[c.index("--key") + 1].rsplit("/", 1)[-1] for c in calls if c[2] == "delete-object")
    puts = [c[c.index("--key") + 1].rsplit("/", 1)[-1] for c in calls if c[2] == "put-object"]
    check(dels == ["names-053-0123456789ab.json", "names-081-0123456789ab.json", "own-081.pmtiles"] and puts[-1] == "manifest.json"
          and not any(n.startswith(("names-", "own-")) for n in puts)
          and {"/map/data/names-*", "/map/data/own-*", "/map/data/manifest.json"} <= set(pl["invalidate"])
          and calls[-1][2] == "create-invalidation",
          f"kill switch (H7, S3 only): NAMES_LIVE false -> the assembled map data has no names and the S3 publish deletes "
          f"every names / own object, manifest last, one invalidation; got {dels} {pl['invalidate']}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, dry=True, drop=("081",))
    check(st[-1] == "names_dry_run=fail", "map_data (mbC1b): a dry run where a county's fragment is missing reports fail")
    # The county list for the matrix comes from data/map-counties.json.
    lines = io.StringIO()
    argv = sys.argv
    sys.argv = ["map_data.py", "--matrix"]
    try:
        with contextlib.redirect_stdout(lines):
            map_data.main()
    finally:
        sys.argv = argv
    _, bl, _ = map_data.load_counties()
    mx = lines.getvalue().strip()
    check(mx.startswith("matrix=") and [c["fips"] for c in json.loads(mx[7:])] == bl and "\n" not in mx,
          f"map_data --matrix: one GITHUB_OUTPUT line listing data/map-counties.json build: {mx[:80]}")
    # The workflow: matrix from the counties job, a county can't fail the run, assemble runs anyway.
    y = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    jj = jobs_of(y)
    check("include: ${{ fromJSON(needs.counties.outputs.matrix) }}" in jj["county"] and "fail-fast: false" in jj["county"]
          and re.search(r"^    continue-on-error: true$", jj["county"], re.M) and "needs: counties" in jj["county"]
          and "needs: [counties, county]" in jj["assemble"] and "if: ${{ !cancelled() }}" in jj["assemble"]
          and "python3 tools/map_data.py --matrix" in jj["counties"]
          and all("${{ matrix.fips }}" in k and "${{ steps.ckey.outputs.bbox }}" in k and "hashFiles" not in k
                  for k in (jj["county"].split("key: map-base")[1].split("\n")[0],
                            jj["county"].split("key: map-dnr")[1].split("\n")[0]))
          and "${{ env.PROTOMAPS_BUILD }}" in jj["county"].split("key: map-base")[1].split("\n")[0]
          and "${{ steps.ckey.outputs.dnrv }}" in jj["county"].split("key: map-dnr")[1].split("\n")[0]
          and 'm.load_counties()[0][sys.argv[1]]["bbox"]' in jj["county"]
          and '[ -e "$RUNNER_TEMP/frag/names.json" ]' in jj["county"] and 'rm -rf "$RUNNER_TEMP/frag"' in jj["county"],
          "map-data.yml (mbC1b): county matrix from data/map-counties.json, per-county caches keyed on the county's own "
          "FIPS + bbox (e45: never the whole county list, so a new batch doesn't empty them), a county job never fails the "
          "run, no names file in a fragment while names are off, the assemble job always runs")


def check_mbc1b_s3_fragments():
    """mbC1b / IN1: tools/mapdata_s3.py moves the county fragments through the private build/runs/<run id>/ prefix on a
    fake aws CLI: one tar per county (names-marked .n.tar when it holds owner-derived files), expected file names only,
    only complete fragments of built counties pulled (new tars and old-layout folders), batched sweeps."""
    import contextlib, io, tarfile, types
    import mapdata_s3 as ms
    with tempfile.TemporaryDirectory() as tmp:
        fd = Path(tmp) / "frag"
        fd.mkdir()
        for n, b in (("base-053.pmtiles", b"b"), ("overlays-053.pmtiles", b"o"), ("ids.json", b"[]"), ("names.json", b"{}"),
                     ("fragment.json", b"{}")):
            (fd / n).write_bytes(b)
        calls, store, errs, tmo = [], {}, {}, {}   # errs: key -> how many delete-objects calls report it as an error first
        flaky = {}   # key -> how many get-object calls fail (SlowDown) first

        def run(cmd, timeout=None):
            calls.append(cmd)
            tmo[cmd[2]] = timeout
            k = cmd[cmd.index("--key") + 1] if "--key" in cmd else ""
            if cmd[2] == "put-object":
                store[k] = Path(cmd[cmd.index("--body") + 1]).read_bytes()
            elif cmd[2] == "list-objects-v2":
                pre = cmd[cmd.index("--prefix") + 1]
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                    {"Contents": [{"Key": x, "Size": len(v)} for x, v in store.items() if x.startswith(pre)]}))
            elif cmd[2] == "get-object":
                if flaky.get(k, 0) > 0:
                    flaky[k] -= 1
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown) on " + k)
                Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_bytes(store[k])
            elif cmd[2] == "delete-object":
                store.pop(k)
            elif cmd[2] == "delete-objects":
                body = json.loads(Path(cmd[cmd.index("--delete") + 1][len("file://"):]).read_text(encoding="utf-8"))
                assert body["Quiet"] is True and len(body["Objects"]) <= 1000
                bad = []
                for o in body["Objects"]:
                    if errs.get(o["Key"], 0) > 0:
                        errs[o["Key"]] -= 1
                        bad.append({"Key": o["Key"], "Code": "InternalError"})
                    else:
                        store.pop(o["Key"], None)
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"Errors": bad} if bad else {}))
            return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")

        def tar_names(b):
            with tarfile.open(fileobj=io.BytesIO(b), mode="r:") as tf:
                return [m.name for m in tf]

        def mktar(members):
            bio = io.BytesIO()
            with tarfile.open(fileobj=bio, mode="w") as tf:
                for n, b in members:
                    ti = tarfile.TarInfo(n)
                    ti.size = len(b)
                    tf.addfile(ti, io.BytesIO(b))
            return bio.getvalue()
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            ms.push_fragment(str(fd), "053", "123-2", "wi-site-123456789012", run=run)
        puts = [c[c.index("--key") + 1] for c in calls if c[2] == "put-object"]
        check(puts == ["build/runs/123-2/053.n.tar"] and not any(c[2] == "delete-object" for c in calls)
              and tmo.get("put-object") == ms.PUT_TIMEOUT
              and tar_names(store[puts[0]])[-1] == "fragment.json"
              and sorted(tar_names(store[puts[0]])) == sorted(p.name for p in fd.iterdir()),
              f"mapdata_s3.push_fragment (IN1): one tar of the county's files, fragment.json last, names-marked (.n.tar) "
              f"when it holds names: {puts}")
        # Review 8: stale objects (an earlier attempt's own / names / fragment.json, or a leftover of this attempt in
        # either layout) can never be published: this attempt's keys for the county go (in one batch) before the put,
        # and a pull of this attempt never sees an earlier attempt's.
        lean = Path(tmp) / "lean"
        lean.mkdir()
        for n in ("base-053.pmtiles", "overlays-053.pmtiles", "ids.json", "fragment.json"):
            (lean / n).write_bytes(b"new")
        saved_store = dict(store)
        store.clear()
        for k in ("build/runs/123-1/053/own.pmtiles", "build/runs/123-1/053/names.json", "build/runs/123-1/053/fragment.json",
                  "build/runs/123-2/053/own.pmtiles", "build/runs/123-2/053/names.json", "build/runs/123-2/053.n.tar",
                  "build/runs/123-2/081.tar"):
            store[k] = b"stale"
        calls.clear()
        with contextlib.redirect_stdout(log):
            ms.push_fragment(str(lean), "053", "123-2", "b", run=run)
        ops = [c[2] for c in calls]
        check(ops == ["list-objects-v2", "delete-objects", "put-object"]
              and sorted(k for k in store if k.startswith("build/runs/123-2/")) == ["build/runs/123-2/053.tar",
                                                                                   "build/runs/123-2/081.tar"]
              and len([k for k in store if k.startswith("build/runs/123-1/")]) == 3,
              f"mapdata_s3.push_fragment: this attempt's earlier copies of the county (both layouts) go before the put, "
              f"nothing else: {ops} {sorted(store)}")
        sd = Path(tmp) / "stale-pull"
        with contextlib.redirect_stdout(log):
            ms.pull_fragments(str(sd), {"053"}, "123-2", "b", run=run)
        check(sorted(p.name for p in (sd / "053").iterdir()) == ["base-053.pmtiles", "fragment.json", "ids.json", "overlays-053.pmtiles"]
              and all((sd / "053" / n).read_bytes() == b"new" for n in ("fragment.json", "ids.json")) and not (sd / ".pull").exists(),
              "mapdata_s3.pull_fragments: only this attempt's new files, never an earlier attempt's own / names")
        store.clear()
        store.update(saved_store)
        for bad, why in ((("evil.html", b"x"), "an unexpected file"), (("base-081.pmtiles", b"x"), "another county's tiles")):
            (fd / bad[0]).write_bytes(bad[1])
            try:
                ms.push_fragment(str(fd), "053", "123-2", "b", run=run)
                check(False, f"mapdata_s3.push_fragment must refuse {why}")
            except ms.Fail:
                pass
            (fd / bad[0]).unlink()
        for rid in ("", "12/../x", "abc", "123", "123-", "123-1/x"):
            try:
                ms.run_prefix(rid)
                check(False, "mapdata_s3.run_prefix must refuse anything but <run id>-<attempt> digits")
            except ms.Fail:
                pass
        # A half-uploaded old-layout fragment (no fragment.json) and a county outside the build list are never pulled; a
        # county whose job wasn't re-run gets its newest complete earlier attempt (mbC1b-2; tar or old-layout folder),
        # never files mixed from two attempts, never a later attempt's or another run's.
        store["build/runs/123-2/081/base-081.pmtiles"] = b"half"
        store["build/runs/123-2/025.tar"] = mktar([("fragment.json", b"{}")])
        store["build/runs/123-1/081/fragment.json"] = b"{}"
        store["build/runs/123-1/081/ids.json"] = b"[1]"
        store["build/runs/123-1/055.tar"] = mktar([("ids.json", b"[5]"), ("fragment.json", b"{}")])
        store["build/runs/123-3/079.tar"] = mktar([("fragment.json", b"{}")])
        store["build/runs/1234-1/079.tar"] = mktar([("fragment.json", b"{}")])
        store["build/runs/999-1/053/fragment.json"] = b"{}"
        dest = Path(tmp) / "frags"
        plog = io.StringIO()
        with contextlib.redirect_stdout(plog):
            got = ms.pull_fragments(str(dest), {"053", "081", "079", "055"}, "123-2", "b", run=run, workers=4)
        log.write(plog.getvalue())
        check(got == 3 and sorted(p.name for p in (dest / "053").iterdir()) == sorted(p.name for p in fd.iterdir())
              and (dest / "053" / "names.json").read_bytes() == b"{}"
              and sorted(p.name for p in (dest / "081").iterdir()) == ["fragment.json", "ids.json"]
              and (dest / "055" / "ids.json").read_bytes() == b"[5]"
              and not (dest / "025").exists() and not (dest / "079").exists()
              and "3 of 4 counties (2 from an earlier run attempt)" in plog.getvalue(),
              f"mapdata_s3.pull_fragments: complete fragments of built counties (tars and old-layout folders), this "
              f"attempt first, else the newest earlier attempt of this run (one attempt's files only): {plog.getvalue().strip()}")
        # Fail closed on a bad tar: a path, a link, another county's tiles, a duplicate, no fragment.json, or names in an
        # unmarked tar; that county gets nothing (no half folder), the others still arrive, and the step goes red.
        def link_tar():
            bio = io.BytesIO()
            with tarfile.open(fileobj=bio, mode="w") as tf:
                ti = tarfile.TarInfo("ids.json")
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tf.addfile(ti)
                fj = tarfile.TarInfo("fragment.json")
                fj.size = 2
                tf.addfile(fj, io.BytesIO(b"{}"))
            return bio.getvalue()
        def sparse_tar():   # a PAX GNU sparse 0.1 member: type REGTYPE, but sparse
            bio = io.BytesIO()
            with tarfile.open(fileobj=bio, mode="w", format=tarfile.PAX_FORMAT) as tf:
                ti = tarfile.TarInfo("ids.json")
                ti.size = 2
                ti.pax_headers = {"GNU.sparse.map": "0,2", "GNU.sparse.size": "10", "GNU.sparse.name": "ids.json"}
                tf.addfile(ti, io.BytesIO(b"[]"))
                fj = tarfile.TarInfo("fragment.json")
                fj.size = 2
                tf.addfile(fj, io.BytesIO(b"{}"))
            return bio.getvalue()

        def hard_tar():
            bio = io.BytesIO()
            with tarfile.open(fileobj=bio, mode="w") as tf:
                ti = tarfile.TarInfo("ids.json")
                ti.type, ti.linkname = tarfile.LNKTYPE, "fragment.json"
                tf.addfile(ti)
                fj = tarfile.TarInfo("fragment.json")
                fj.size = 2
                tf.addfile(fj, io.BytesIO(b"{}"))
            return bio.getvalue()
        bads = {"path": ("041.tar", mktar([("../ids.json", b"x"), ("fragment.json", b"{}")])),
                "link": ("041.tar", link_tar()),
                "tiles": ("041.tar", mktar([("base-053.pmtiles", b"x"), ("fragment.json", b"{}")])),
                "dup": ("041.tar", mktar([("ids.json", b"x"), ("ids.json", b"y"), ("fragment.json", b"{}")])),
                "incomplete": ("041.tar", mktar([("ids.json", b"x")])),
                "unmarked names": ("041.tar", mktar([("names.json", b"x"), ("fragment.json", b"{}")])),
                "not a tar": ("041.tar", b"hello"),
                "own.pmtiles in a plain tar": ("041.tar", mktar([("own.pmtiles", b"x"), ("fragment.json", b"{}")])),
                "shards.json in a plain tar": ("041.tar", mktar([("shards.json", b"x"), ("fragment.json", b"{}")])),
                "sparse member": ("041.tar", sparse_tar()),
                "hard link": ("041.tar", hard_tar()),
                "too large": ("041.tar", mktar([("ids.json", b"x" * 64), ("fragment.json", b"{}")])),
                "plain and names-marked tar in one attempt": ("041.n.tar", mktar([("names.json", b"x"), ("fragment.json", b"{}")]))}
        store["build/runs/123-1/041.tar"] = mktar([("fragment.json", b"{}")])   # never a fallback for a bad attempt
        kinds = {"not a tar": "unreadable tar"}
        for why, (name, body) in bads.items():
            store["build/runs/123-2/" + name] = body
            if name.endswith(".n.tar"):
                store["build/runs/123-2/041.tar"] = mktar([("fragment.json", b"{}")])
            bd = Path(tmp) / ("bad-" + why.replace(" ", "-"))
            blog = io.StringIO()
            cap = ms.MAX_FRAG_BYTES
            if why == "too large":
                ms.MAX_FRAG_BYTES = 32
            try:
                with contextlib.redirect_stdout(blog):
                    ms.pull_fragments(str(bd), {"041", "053"}, "123-2", "wi-site-123456789012", run=run)
                check(False, f"mapdata_s3.pull_fragments must fail on a bad tar ({why})")
            except ms.Fail as e:
                want = f"1 failed: {kinds.get(why, 'rejected tar')} 1"
                check(not (bd / "041").exists() and (bd / "053" / "fragment.json").exists() and not (bd / ".pull").exists()
                      and f"1 of 2 counties (0 from an earlier run attempt; {want})" in blog.getvalue()
                      and kinds.get(why, "rejected tar") in str(e)
                      and not re.search(r"build/runs|123456789012|\.tar\b", blog.getvalue() + str(e))
                      and not (Path(tmp) / "ids.json").exists(),
                      f"mapdata_s3.pull_fragments: a bad tar ({why}) gives that county nothing, the others arrive: {blog.getvalue().strip()}")
            finally:
                ms.MAX_FRAG_BYTES = cap
            del store["build/runs/123-2/" + name]
            store.pop("build/runs/123-2/041.tar", None)
        del store["build/runs/123-1/041.tar"]
        calls.clear()
        slog = io.StringIO()
        with contextlib.redirect_stdout(slog):
            ms.sweep_build("b", "123-2", run=run)
        check("7 fragment files deleted, 0 left; 2 of later runs not touched" in slog.getvalue()
              and [c[2] for c in calls] == ["list-objects-v2", "delete-objects"],
              f"mapdata_s3.sweep_build: one listing, one batch, prints counts (deleted / left / later runs): {slog.getvalue().strip()}")
        log.write(slog.getvalue())
        check(sorted(store) == ["build/runs/1234-1/079.tar", "build/runs/999-1/053/fragment.json"],
              f"mapdata_s3.sweep_build: deletes this run's and older runs' fragments (both layouts, names included), never "
              f"a later run's: {sorted(store)}")
        # Batches of 1,000 keys, errors retried, a key that keeps failing reported (and the step red).
        store.clear()
        for i in range(2101):
            store[f"build/runs/7-1/{i:03d}/ids.json" if i < 1000 else f"build/runs/7-1/x{i}.tar"] = b"x"
        errs.update({"build/runs/7-1/005/ids.json": 1, "build/runs/7-1/x2000.tar": 9})
        calls.clear()
        slog = io.StringIO()
        try:
            with contextlib.redirect_stdout(slog):
                ms.sweep_build("b", "7-1", run=run, pause=lambda s: None)
            check(False, "mapdata_s3.sweep_build must fail while a key is left")
        except ms.Fail:
            pass
        n_del = sum(c[2] == "delete-objects" for c in calls)
        check(sorted(store) == ["build/runs/7-1/x2000.tar"] and n_del == 3 + 2 * 1
              and "2100 fragment files deleted, 1 left" in slog.getvalue(),
              f"mapdata_s3.delete_batch: 1,000 keys a call, errored keys tried again (3 passes), the rest counted: "
              f"{n_del} calls, {slog.getvalue().strip()}")
        errs.clear()
        # IN1 review: what a plain (unmarked) tar may hold is exactly the tiles, ids.json and fragment.json; a new
        # fragment file must be classed here (owner-derived ones in NAMES_FRAG) before it can travel.
        import map_data as _md
        check(_md.FRAG_RE.pattern == r"(base|overlays)-\d{3}\.pmtiles|ids\.json|names\.json|own\.pmtiles|shards\.json|fragment\.json"
              and set(ms.NAMES_FRAG) == {"names.json", "own.pmtiles", "shards.json"}
              and {n for n in ("base-053.pmtiles", "overlays-053.pmtiles", "ids.json", "names.json", "own.pmtiles",
                               "shards.json", "fragment.json") if _md.FRAG_RE.fullmatch(n) and n not in ms.NAMES_FRAG}
              == {"base-053.pmtiles", "overlays-053.pmtiles", "ids.json", "fragment.json"},
              "mapdata_s3 (IN1): FRAG_RE files minus NAMES_FRAG are exactly the tiles, ids.json and fragment.json")
        # A tar download is retried (SlowDown twice, then ok) with a timeout; one that keeps failing is counted by its code.
        store.clear()
        store["build/runs/5-1/053.tar"] = mktar([("fragment.json", b"{}")])
        store["build/runs/5-1/081.tar"] = mktar([("fragment.json", b"{}")])
        flaky.update({"build/runs/5-1/053.tar": 2, "build/runs/5-1/081.tar": 9})
        pauses, rlog = [], io.StringIO()
        try:
            with contextlib.redirect_stdout(rlog):
                ms.pull_fragments(str(Path(tmp) / "retry"), {"053", "081"}, "5-1", "b", run=run, pause=pauses.append)
            check(False, "mapdata_s3.pull_fragments must fail when a download keeps failing")
        except ms.Fail as e:
            check((Path(tmp) / "retry" / "053" / "fragment.json").exists() and not (Path(tmp) / "retry" / "081").exists()
                  and "1 of 2 counties (0 from an earlier run attempt; 1 failed: download SlowDown 1)" in rlog.getvalue()
                  and len(pauses) == 2 + 2 and tmo.get("get-object") == ms.GET_TIMEOUT and "SlowDown" in str(e)
                  and "build/runs" not in rlog.getvalue() + str(e),
                  f"mapdata_s3.pull_fragments: downloads retried {ms.GET_TRIES} times with a timeout, failures counted by "
                  f"AWS code only: {rlog.getvalue().strip()} / {pauses}")
        flaky.clear()
        # delete_batch: a whole call failing (exit 255, an exception, a non-JSON answer, an error entry without a key)
        # is retried, then every key is reported left with its codes; never a key in the codes.
        for how, ans in (("exit 255", lambda: types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) x")),
                         ("exception", None),
                         ("non-JSON", lambda: types.SimpleNamespace(returncode=0, stdout="<html>", stderr="")),
                         ("keyless error", lambda: types.SimpleNamespace(returncode=0, stderr="",
                                                                         stdout=json.dumps({"Errors": [{"Code": "InternalError"}]})))):
            n_calls = []

            def bad_run(cmd, ans=ans):
                n_calls.append(cmd[2])
                if ans is None:
                    raise OSError("boom build/runs/1-1/x")
                return ans()
            left, codes = ms.delete_batch("b", ["build/runs/1-1/053.n.tar", "build/runs/1-1/081.tar"], bad_run, pause=lambda s: None)
            want = {"exit 255": ["AccessDenied"], "exception": ["OSError"], "non-JSON": ["unreadable answer"],
                    "keyless error": ["InternalError"]}[how]
            check(left == ["build/runs/1-1/053.n.tar", "build/runs/1-1/081.tar"] and codes == want
                  and n_calls == ["delete-objects"] * ms.DELETE_TRIES,
                  f"mapdata_s3.delete_batch: {how} -> retried {ms.DELETE_TRIES} passes, every key left, codes {codes}")
        # sweep_names: a .n.tar failing every pass -> Fail with the left count; the owner-derived batch still runs after
        # a failed fragment.json batch; counts only in the log.
        store.clear()
        for k in ("build/runs/8-1/053/fragment.json", "build/runs/8-1/053/names.json", "build/runs/8-1/081.n.tar",
                  "build/runs/8-1/055.tar"):
            store[k] = b"x"
        errs.update({"build/runs/8-1/053/fragment.json": 9, "build/runs/8-1/081.n.tar": 9})
        nlog = io.StringIO()
        try:
            with contextlib.redirect_stdout(nlog):
                ms.sweep_names("wi-site-123456789012", "8-1", run=run, pause=lambda s: None)
            check(False, "mapdata_s3.sweep_names must fail while an owner-derived file is left")
        except ms.Fail as e:
            check(sorted(store) == ["build/runs/8-1/053/fragment.json", "build/runs/8-1/055.tar", "build/runs/8-1/081.n.tar"]
                  and "1 owner-derived fragment files deleted, 2 left" in nlog.getvalue()
                  and "2 owner-derived" in str(e) and "InternalError" in str(e)
                  and not re.search(r"build/runs|123456789012|\.tar\b", nlog.getvalue() + str(e)),
                  f"mapdata_s3.sweep_names: failures counted (codes, no keys), names.json still deleted after the "
                  f"fragment.json batch failed: {nlog.getvalue().strip()} / {e} / {sorted(store)}")
        errs.clear()
        # push_fragment: a failed clear of this attempt's earlier copy stops the upload (no put).
        store.clear()
        store["build/runs/9-1/053.n.tar"] = b"old"
        errs["build/runs/9-1/053.n.tar"] = 9
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.push_fragment(str(lean), "053", "9-1", "b", run=run)
            check(False, "mapdata_s3.push_fragment must stop when the earlier copy can't be cleared")
        except ms.Fail as e:
            check(not any(c[2] == "put-object" for c in calls) and store == {"build/runs/9-1/053.n.tar": b"old"}
                  and "InternalError" in str(e) and "build/runs" not in str(e),
                  f"mapdata_s3.push_fragment: a failed pre-clear raises before any put: {[c[2] for c in calls]}")
        errs.clear()
        check("123456789012" not in log.getvalue() and "build/runs" not in log.getvalue()
              and "build/runs" not in slog.getvalue(),
              "mapdata_s3 fragments: the log prints counts only (no bucket, no keys)")

timed(check_mbc1b_matrix)


# MAP-UNBLOCK (run 47488756499): St. Croix's V12 link wasn't found ("ST. CROIX" vs the links file's "ST CROIX"), Burnett
# failed on one URLError, and because neither had a last good copy the whole run was "none" and S3 got nothing.
SCO_V12_NAMES = ("ADAMS|ASHLAND|BARRON|BAYFIELD|BROWN|BUFFALO|BURNETT|CALUMET|CHIPPEWA|CLARK|COLUMBIA|CRAWFORD|DANE|DODGE|"
                 "DOOR|DOUGLAS|DUNN|EAU CLAIRE|FLORENCE|FOND DU LAC|FOREST|GRANT|GREEN|GREEN LAKE|IOWA|IRON|JACKSON|"
                 "JEFFERSON|JUNEAU|KENOSHA|KEWAUNEE|LA CROSSE|LAFAYETTE|LANGLADE|LINCOLN|MANITOWOC|MARATHON|MARINETTE|"
                 "MARQUETTE|MENOMINEE|MILWAUKEE|MONROE|OCONTO|ONEIDA|OUTAGAMIE|OZAUKEE|PEPIN|PIERCE|POLK|PORTAGE|PRICE|"
                 "RACINE|RICHLAND|ROCK|RUSK|SAUK|SAWYER|SHAWANO|SHEBOYGAN|ST CROIX|TAYLOR|TREMPEALEAU|VERNON|VILAS|"
                 "WALWORTH|WASHBURN|WASHINGTON|WAUKESHA|WAUPACA|WAUSHARA|WINNEBAGO|WOOD").split("|")   # links_v1200.csv, Dec 2026


def check_map_unblock():
    import types, urllib.error
    import map_data
    import mapdata_s3 as ms
    host = map_data.V12_HOST + "v12_parcels/county/"
    lines = [f"{n},V12,GDB,{host}V1200_Wisconsin_Parcels_{n.replace(' ', '_')}_GDB.zip,SHP,"
             f"{host}V1200_Wisconsin_Parcels_{n.replace(' ', '_')}_SHP.zip" for n in SCO_V12_NAMES]
    ours = [c[0] for c in json.loads((ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))["counties"]]
    bad = []
    for n in ours + [c["name"] for c in json.loads((ROOT / "data" / "map-counties.json").read_text(encoding="utf-8"))["counties"]]:
        try:
            u = map_data.v12_url(lines, n.upper())
            if not u.endswith(f"_{map_data.county_key(n).replace(' ', '_')}_GDB.zip"):
                bad.append(n)
        except map_data.Fail:
            bad.append(n)
    check(len(ours) == 72 and len(SCO_V12_NAMES) == 72 and not bad,
          f"map_data.v12_url: every one of the 72 county names finds its own V12 GDB link (St. Croix, Fond du Lac, "
          f"Eau Claire, La Crosse, Green Lake...): misses {bad}")
    # A real row of links_v1200.csv (Dec 2026), as the SCO spells it.
    real = ["ST CROIX,V12,GDB,https://web.s3.wisc.edu/parcels/v12_parcels/county/V1200_Wisconsin_Parcels_ST_CROIX_GDB.zip,"
            "SHP,https://web.s3.wisc.edu/parcels/v12_parcels/county/V1200_Wisconsin_Parcels_ST_CROIX_SHP.zip"]
    check(map_data.v12_url(real, "ST. CROIX") == "https://web.s3.wisc.edu/parcels/v12_parcels/county/"
          "V1200_Wisconsin_Parcels_ST_CROIX_GDB.zip"
          and map_data.v12_url(lines, "FOND DU LAC").endswith("_FOND_DU_LAC_GDB.zip")
          and map_data.v12_url(lines, "EAU CLAIRE").endswith("_EAU_CLAIRE_GDB.zip")
          and map_data.v12_url(lines, "LA CROSSE").endswith("_LA_CROSSE_GDB.zip")
          and map_data.v12_url(lines, "GREEN LAKE").endswith("_GREEN_LAKE_GDB.zip"),
          "map_data.v12_url: the real St. Croix row is found for our 'St. Croix' (QA run 47488756499)")
    check(map_data.county_key("St. Croix") == map_data.county_key("Saint Croix") == "ST CROIX"
          and map_data.county_key("Green") != map_data.county_key("Green Lake")
          and map_data.v12_url(lines, "GREEN").endswith("_GREEN_GDB.zip")
          and map_data.v12_url(lines, "LAFAYETTE").endswith("_LAFAYETTE_GDB.zip"),
          "map_data.county_key: punctuation / Saint folded, Green != Green Lake, La Crosse != Lafayette")
    for why, ln in (("not on the expected host", ["ST CROIX,V12,GDB,https://evil.example/x_GDB.zip"]),
                    ("no row", lines[:5]), ("blank name", lines)):
        try:
            map_data.v12_url(ln, "" if why == "blank name" else "ST. CROIX")
            check(False, f"map_data.v12_url: {why} must fail")
        except map_data.Fail:
            pass
    # get(): transient errors retried with growing waits; a 404 fails at once.
    waits, calls = [], []
    old = (map_data._sleep, map_data.urllib.request.urlopen)

    class Resp:
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"ok"

    def opener(errs):
        def f(req, timeout=None):
            calls.append(1)
            if errs:
                raise errs.pop(0)
            return Resp()
        return f
    try:
        map_data._sleep = waits.append
        map_data.urllib.request.urlopen = opener([urllib.error.URLError("x"), TimeoutError(), ConnectionResetError(),
                                                  urllib.error.HTTPError("u", 503, "x", {}, None)])
        body = map_data.get("https://example.invalid/a")[0]
        check(body == b"ok" and len(calls) == 5 and len(waits) == 4 and map_data.GET_TRIES >= 5 and all(a < b for a, b in zip(waits, waits[1:]))
              and 5 <= waits[0] <= 6 and max(waits) <= 120 * 1.2,
              f"map_data.get: URLError / timeout / reset / 503 retried with growing waits: {len(calls)} calls, {waits}")
        calls.clear(); waits.clear()
        map_data.urllib.request.urlopen = opener([urllib.error.HTTPError("u", 404, "x", {}, None)])
        try:
            map_data.get("https://example.invalid/b")
            check(False, "map_data.get: a 404 must raise")
        except urllib.error.HTTPError:
            check(len(calls) == 1 and not waits, "map_data.get: a 404 (dead link) fails at once, no retry")
        import ssl
        for bad_ in (urllib.error.URLError(ssl.SSLCertVerificationError("x")), FileNotFoundError("x")):
            calls.clear(); waits.clear()
            map_data.urllib.request.urlopen = opener([bad_])
            try:
                map_data.get("https://example.invalid/d")
                check(False, "map_data.get: a bad certificate / local error must raise")
            except Exception:
                check(len(calls) == 1 and not waits, f"map_data.get: {type(bad_).__name__} isn't retried")
        calls.clear(); waits.clear()
        map_data.urllib.request.urlopen = opener([urllib.error.URLError("x")] * 10)
        try:
            map_data.get("https://example.invalid/c")
            check(False, "map_data.get: endless URLErrors must raise")
        except urllib.error.URLError:
            check(len(calls) == map_data.GET_TRIES and sum(waits) <= 600,
                  f"map_data.get: gives up after GET_TRIES ({len(calls)} calls, {sum(waits):.0f} s of waits)")
    finally:
        map_data._sleep, map_data.urllib.request.urlopen = old
    # overall(): a county with no data next to counties with data is "partial" (published); all none stays none.
    ov = map_data.overall
    check(ov(["ok", "none"]) == "partial" and ov(["restored", "none", "ok"]) == "partial" and ov(["none"]) == "none"
          and ov(["none", "none"]) == "none" and ov(["ok", "restored"]) == "restored" and ov(["ok"]) == "ok"
          and ov(["names-withheld", "ok"]) == "names-withheld" and ov(["ok", "none"], sure=False) == "none"
          and "partial" in ms.BUILT and "none" not in ms.BUILT and "no-proof" not in ms.BUILT and "error" not in ms.BUILT,
          "map_data.overall: ok + none -> partial (published), only-none -> none, other statuses unchanged")
    # End to end: a county with no fragment and no last good copy next to a fresh one -> the fresh one is published to S3.
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, site=_site2(monroe=False), drop=("081",))
    remote = {"Contents": [{"Key": "site/map/data/" + n, "ETag": '"x"', "Size": 1} for n in ("manifest.json", "base-053.pmtiles")]}
    s3 = []

    def fake(cmd):
        s3.append(cmd)
        return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(remote) if cmd[2] == "list-objects-v2" else "{}")
    gre = os.environ.pop("GITHUB_RUN_ID", None)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(out), st[-1].split("=")[1], False, "b", "d", run=fake)
    finally:
        if gre is not None:
            os.environ["GITHUB_RUN_ID"] = gre
    puts = [c[c.index("--key") + 1].rsplit("/", 1)[-1] for c in s3 if c[2] == "put-object"]
    dels = [c for c in s3 if c[2] == "delete-object"]
    check(st == ["map_status=partial"] and "base-053.pmtiles" in puts and "overlays-053.pmtiles" in puts
          and puts[-1] == "manifest.json" and not any("-081" in n for n in puts) and not dels
          and by["081"]["status"] == "none" and "failed with no last good copy" in lg,
          f"MAP-UNBLOCK: a partial run publishes the counties with data (manifest last) and lists the failed one as none: "
          f"{st} {puts}")
    # The live manifest unreadable: a failed county's "none" isn't proven (it may be live), so the run stays none and
    # publishes nothing (a partial publish would delete its live files from S3).
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, site={}, drop=("081",))
    check(st == ["none_why=unread", "map_status=none"] and "map_status=none" not in ms.BUILT
          and "last good copy couldn't be read" in lg,
          f"MAP-UNBLOCK: a failed county whose last good copy couldn't be read keeps the run none (no publish), and says "
          f"why (none_why=unread, MAP-UNBLOCK-2): {st}")
    check_map_unblock_2()


def check_map_unblock_2():
    """MAP-UNBLOCK-2 (PR #71 review follow-ups): TLS hiccups retried again, our own host asked briefly and once per run,
    every distinct non-ok county status reaches map-alert, and an unread last good copy isn't called missing."""
    import ssl, urllib.error
    import map_data
    # 1. transient(): a bare ssl.SSLError (UNEXPECTED_EOF mid-read) is retried; a certificate error never is.
    tr = map_data.transient
    eof = ssl.SSLEOFError(8, "EOF occurred in violation of protocol")
    check(tr(eof) and tr(ssl.SSLError(1, "x")) and tr(urllib.error.URLError(ssl.SSLError(1, "x")))
          and tr(urllib.error.URLError(eof))
          and not tr(ssl.SSLCertVerificationError(1, "x")) and not tr(urllib.error.URLError(ssl.SSLCertVerificationError(1, "x")))
          and not tr(urllib.error.HTTPError("u", 404, "x", {}, None)) and not tr(FileNotFoundError("x")),
          "map_data.transient: ssl.SSLError / SSLEOFError retried (bare or in URLError), SSLCertVerificationError never")
    # 2. live_get(): LIVE_TRIES tries with LIVE_TIMEOUT, then the live host isn't asked again this run.
    calls, waits = [], []
    old = (map_data.get, map_data._sleep, map_data.urllib.request.urlopen, dict(map_data.LIVE_STATE))
    try:
        def hang(req, timeout=None):
            calls.append(timeout)
            raise TimeoutError()
        map_data._sleep = waits.append
        map_data.urllib.request.urlopen = hang
        map_data.LIVE_STATE["down"] = False
        for i in range(4):
            try:
                map_data.last_good(map_data.LIVE) if i == 0 else map_data.pull(map_data.LIVE, f"base-0{i}.pmtiles",
                                                                               {"bytes": 1, "sha256": "0" * 64})
                check(False, "map_data.live_get: a hanging host must raise")
            except Exception:
                pass
        worst = sum(calls) + sum(waits)
        check(len(calls) == map_data.LIVE_TRIES <= 3 and all(t == map_data.LIVE_TIMEOUT <= 30 for t in calls)
              and map_data.LIVE_STATE["down"] and worst <= 180,
              f"map_data.live_get: a hanging live host costs one get of {map_data.LIVE_TRIES} tries x "
              f"{map_data.LIVE_TIMEOUT} s, then later last_good / pull calls fail at once ({len(calls)} calls, ~{worst:.0f} s)")
        calls.clear()
        map_data.LIVE_STATE["down"] = False
        map_data.urllib.request.urlopen = old[2]
        map_data.get = lambda u, tries=None, timeout=120: calls.append((tries, timeout)) or (b"x", {})
        b = map_data.pull(map_data.LIVE, "x", {"bytes": 1, "sha256": hashlib.sha256(b"x").hexdigest()})
        check(b == b"x" and calls == [(map_data.LIVE_TRIES, map_data.LIVE_TIMEOUT)] and map_data.GET_TRIES > map_data.LIVE_TRIES,
              f"map_data.pull: our own host through live_get (fewer tries, shorter timeout than the sources): {calls}")
        src = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
        check(src.count("(fetch or live_get)") == 2 and "(fetch or get)" not in src
              and src.count('LIVE_STATE["down"] = False') >= 2,
              "map_data: last_good() and pull() read the live host only through live_get, and the stop resets per run")
    finally:
        map_data.get, map_data._sleep, map_data.urllib.request.urlopen = old[:3]
        map_data.LIVE_STATE.clear(); map_data.LIVE_STATE.update(old[3])
    # 3. statuses_word(): every distinct non-ok status, worst first, words only, only when there are two or more.
    sw = map_data.statuses_word
    check(sw(["ok", "names-withheld", "restored", "restored"]) == "restored names-withheld"
          and sw(["names-withheld", "none", "ok"]) == "none names-withheld"
          and sw(["restored-no-names", "names-withheld", "restored", "none"]) == "none restored-no-names restored names-withheld"
          and sw(["ok", "restored"]) == "" and sw(["ok", "ok"]) == "" and sw(["none", "none"]) == ""
          and sw(["names-withheld", "brand-new"]) == "names-withheld brand-new",
          "map_data.statuses_word: distinct non-ok statuses worst first, only with two or more")
    src = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    check('emit_var("status_words", more)' in src and "partial_worst" not in src,
          "map_data.finish: emits status_words (partial_worst replaced)")
    wf = ROOT / ".github" / "workflows"
    md, pg = (wf / "map-data.yml").read_text(encoding="utf-8"), (wf / "pages.yml").read_text(encoding="utf-8")
    check("status_words: ${{ steps.map.outputs.status_words }}" in md and "none_why: ${{ steps.map.outputs.none_why }}" in md
          and "value: ${{ jobs.assemble.outputs.status_words }}" in md and "value: ${{ jobs.assemble.outputs.none_why }}" in md
          and "CSTAT: ${{ needs.map.outputs.status_words }}" in pg and "NONEWHY: ${{ needs.map.outputs.none_why }}" in pg
          and "partial_worst" not in md + pg,
          "map-data.yml / pages.yml: statuses and none_why reach map-alert")
    # 4. fallback(): a whole-set restore that fails says the copy couldn't be read.
    import types
    out = Path(_tf.mkdtemp()) / "out"
    o = io.StringIO()
    gh = os.environ.get("GITHUB_OUTPUT")
    go = Path(_tf.mkdtemp()) / "go"
    go.write_text("")
    os.environ["GITHUB_OUTPUT"] = str(go)
    oldr = map_data.restore
    try:
        map_data.restore = lambda *a_, **k_: (_ for _ in ()).throw(TimeoutError())
        with contextlib.redirect_stdout(o):
            r = map_data.fallback(types.SimpleNamespace(last_good=map_data.LIVE), out, "", set(), False, Exception("x"))
    finally:
        map_data.restore = oldr
        if gh is None:
            os.environ.pop("GITHUB_OUTPUT", None)
        else:
            os.environ["GITHUB_OUTPUT"] = gh
    check(r == "none" and go.read_text().splitlines() == ["none_why=unread"],
          f"map_data.fallback: a failed whole-set restore -> none with none_why=unread: {r} {go.read_text()!r}")
    go.write_text("")
    os.environ["GITHUB_OUTPUT"] = str(go)
    try:
        e404 = urllib.error.HTTPError(map_data.LIVE + "manifest.json", 404, "x", {}, None)
        map_data.restore = lambda *a_, **k_: (_ for _ in ()).throw(e404)
        with contextlib.redirect_stdout(io.StringIO()):
            r = map_data.fallback(types.SimpleNamespace(last_good=map_data.LIVE), out, "", set(), False, Exception("x"))
    finally:
        map_data.restore = oldr
        if gh is None:
            os.environ.pop("GITHUB_OUTPUT", None)
        else:
            os.environ["GITHUB_OUTPUT"] = gh
    check(r == "none" and go.read_text() == "",
          f"map_data.fallback: a 404 on the live manifest is no last good copy (no none_why): {go.read_text()!r}")
    # A 404 on one file doesn't stop the live host for the run (only a hang / drop does).
    oldg = map_data.get
    try:
        map_data.LIVE_STATE["down"] = False
        map_data.get = lambda u, *a_, **k_: (_ for _ in ()).throw(urllib.error.HTTPError(u, 404, "x", {}, None))
        try:
            map_data.live_get(map_data.LIVE + "x")
        except urllib.error.HTTPError:
            pass
        check(not map_data.LIVE_STATE["down"], "map_data.live_get: a 404 on one file doesn't stop the live host")
    finally:
        map_data.get = oldg
        map_data.LIVE_STATE["down"] = False


timed(check_map_unblock)
timed(check_mbc1b_s3_fragments)


def check_mbc1_redaction():
    """mbC1 (V12 statewide counts): whole owner values that mean 'no name' read Private, and verify_names refuses them."""
    for v in ("OWNER UNKNOWN", "No Owner Name", " private ", "PRIVATE OWNERS", "REDACTED"):
        check(map_data.owner(v, "") is None and map_data.REDACTED.search(" ".join(v.split())),
              f"map_data.owner / verify_names: the whole value {v.strip()!r} is no name (Private)")
    check(map_data.owner("SMITH JOHN", "PRIVATE") == ["SMITH JOHN"] and map_data.owner("PRIVATE FARMS LLC", "") == ["PRIVATE FARMS LLC"]
          and not map_data.REDACTED.search("PRIVATE FARMS LLC"),
          "map_data.owner: only whole values are dropped (a name containing PRIVATE stays a name)")


def check_na7a():
    """NA7a (SecOps S46a): every published ids file lists every parcel ID of its county (ids_kind "all"). A names index
    (the names file's keys) next to the public V12 roll gives the county's exact removal set, so none is built, kept
    or published: map_data.py never assigns "named", ids_named() spots one (no kind counts as named), guard() refuses
    one (check_s46() covers the rest of the ids gate on fixtures)."""
    src = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    check(not re.search(r'ids_kind[^\n]*=\s*[^=\n]*"named"', src) and "def last_ids(" not in src,
          "map_data.py (NA7a): no ids file is ever marked or published as a names index")
    # S46 C5: the only string literal ever assigned to ids_kind is "all": an AST walk over map_data.py and mapdata_s3.py
    # (x["ids_kind"] = ..., tuple assignments, {"ids_kind": ...}, ids_kind=... keywords; "a if c else b" counts both).
    import ast as _ast

    def _lits(v):
        if isinstance(v, _ast.Constant):
            return [v.value]
        if isinstance(v, _ast.IfExp):
            return _lits(v.body) + _lits(v.orelse)
        return []

    def _is_kind(t):
        return (isinstance(t, _ast.Subscript) and isinstance(t.slice, _ast.Constant) and t.slice.value == "ids_kind") \
            or (isinstance(t, _ast.Name) and t.id == "ids_kind") or (isinstance(t, _ast.Attribute) and t.attr == "ids_kind")
    lits = []
    for f in ("map_data.py", "mapdata_s3.py"):
        for n in _ast.walk(_ast.parse((ROOT / "tools" / f).read_text(encoding="utf-8"))):
            if isinstance(n, _ast.Assign):
                for t in n.targets:
                    if isinstance(t, _ast.Tuple) and isinstance(n.value, _ast.Tuple) and len(t.elts) == len(n.value.elts):
                        lits += [x for el, v in zip(t.elts, n.value.elts) if _is_kind(el) for x in _lits(v)]
                    elif _is_kind(t):
                        lits += _lits(n.value)
            elif isinstance(n, _ast.Dict):
                lits += [x for k, v in zip(n.keys, n.values) if isinstance(k, _ast.Constant) and k.value == "ids_kind"
                         for x in _lits(v)]
            elif isinstance(n, _ast.keyword) and n.arg == "ids_kind":
                lits += _lits(n.value)
    lits = [x for x in lits if x is not None]
    check(lits and set(lits) == {"all"} and len(lits) >= 3,
          f"map_data.py / mapdata_s3.py (S46): ids_kind is only ever \"all\" ({sorted(set(map(str, lits)))}, {len(lits)})")
    for c, want in (({"fips": "053", "ids": "ids-053.json", "ids_kind": "all"}, False),
                    ({"fips": "053", "ids": "ids-053.json", "ids_kind": "named"}, True),
                    ({"fips": "053", "ids": "ids-053.json"}, True),
                    ({"fips": "053", "ids": None, "ids_kind": "named"}, True),
                    ({"fips": "053", "ids": None}, False), ({"fips": "053", "status": "none"}, False)):
        check(map_data.ids_named({"counties": [c]}) is want, f"map_data.ids_named (NA7a): {c} -> {want}")
    # Hardening (PR #54 review): an index below the county's minimum, empty or not a list of IDs is unusable.
    # NA7af: the minimum is county-sized: the larger of the probe minimum and IDS_PER_KM2 x the outline's km2.
    _cos = map_data.load_counties()[0]
    _km2 = {f: map_data.county_km2(map_data.county_rings(c["name"])) for f, c in _cos.items()}
    check(set(IDS_MIN_REAL) == set(_cos) | set(map_data.PARCEL_PROBES) and set(map_data.load_counties()[1]) <= set(IDS_MIN_REAL)
          and all(IDS_MIN_REAL[f] == max(map_data.PARCEL_PROBES[f][3] if f in map_data.PARCEL_PROBES else 1,
                                         int(map_data.IDS_PER_KM2 * _km2[f])) for f in _cos)
          and 'raise Fail(f"the county-sized ids minimums' in _mdsrc
          and map_data.IDS_PER_KM2 >= 0.5 and 2400 < _km2["053"] < 2750 and 550 < _km2["079"] < 700,
          f"map_data.IDS_MIN (NA7a/NA7af): one county-sized minimum per listed county (probe minimum or "
          f"IDS_PER_KM2 x km2, whichever is larger): {IDS_MIN_REAL}")
    check(all(IDS_MIN_REAL[f] > map_data.PARCEL_PROBES[f][3] for f in ("051", "125", "053")),
          "map_data.IDS_MIN (NA7af): big counties with a low probe minimum (Iron, Vilas, Jackson) get a county-sized floor")
    check(map_data.IDS_MIN_ERR == "" and all(IDS_MIN_REAL.get(f, 0) >= p_[3] for f, p_ in map_data.PARCEL_PROBES.items()),
          f"map_data.IDS_MIN (NA7af): worked out at import (no fallback: {map_data.IDS_MIN_ERR!r}), never below a probe minimum")
    _jm = IDS_MIN_REAL["053"]
    saved = map_data.IDS_MIN
    map_data.IDS_MIN = IDS_MIN_REAL
    try:
        for fips, ids, want in (("053", [], False), ("053", None, False), ("053", [f"053{i}" for i in range(_jm - 1)], False),
                                ("053", [f"053{i}" for i in range(250)], False),   # passes the old probe-only minimum (200)
                                ("053", [f"053{i}" for i in range(_jm)], True), ("053", ["x", 3] * _jm, False),
                                ("053", [""] * (_jm + 5), False), ("999", ["999A"], True), ("999", [], False)):
            check(map_data.ids_ok(fips, ids) is want, f"map_data.ids_ok (NA7a): {fips} {len(ids or [])} IDs -> {want}")
    finally:
        map_data.IDS_MIN = saved
    # finish(): a county whose index is below its minimum fails and keeps its last good copy (never an empty index).
    map_data.IDS_MIN = {"081": 3}   # fake Monroe has 2 parcels
    try:
        st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), names=("053",), site=_site2(jackson_names=False))
    finally:
        map_data.IDS_MIN = saved
    check(by["081"]["status"] == "restored-no-names" and (out / "base-081.pmtiles").read_bytes() == b"MBASE"
          and by["081"].get("ids") is None and by["053"]["status"] == "ok" and by["053"]["ids_kind"] == "all"
          and st == ["map_status=restored-no-names"] and "no usable all-parcels index" in lg,
          f"map_data.finish (NA7a): a too-short ids list fails the county (last good copy, names index dropped): {st} {by.get('081')}")
    # guard(): every ids file is its own county's all-parcels index; an orphan or misnamed one is refused.
    gd = Path(_tf.mkdtemp())
    for name, counties, want in (
            ("ids-081.json", [{"fips": "081", "ids": "ids-081.json", "ids_kind": "all"}], True),
            ("ids-081.json", [{"fips": "081", "ids": None}], False),                                 # orphan file
            ("ids-081.json", [{"fips": "053", "ids": "ids-081.json", "ids_kind": "all"}], False),    # another county's
            ("ids-081.json", [{"fips": "081", "ids": "ids-081.json", "ids_kind": "all"},
                              {"fips": "053", "ids": "ids-081.json", "ids_kind": "all"}], False),    # shared
            (None, [{"fips": "081", "ids": "ids-081.json", "ids_kind": "all"}], False)):             # not listed
        for f in gd.iterdir():
            f.unlink()
        files = {}
        if name:
            (gd / name).write_text('["0811A"]')
            files[name] = {}
        (gd / "manifest.json").write_text(json.dumps({"files": files, "counties": counties}))
        try:
            map_data.guard(gd, names_ok=True)
            got = True
        except map_data.Fail:
            got = False
        check(got == want, f"map_data.guard (NA7a): ids file {name} with {counties} -> allowed {want}")
    # restore(): ids_kind goes even without an ids file (a leftover "named" kind would fail guard), counts-only warning.
    rs = _fake_site()
    rm = json.loads(rs["L/manifest.json"])
    rm["counties"][0].update(ids_kind="named")
    rm["counties"].append({"fips": "081", "name": "Monroe", "status": "none", "ids": None, "ids_kind": "named"})
    rs["L/manifest.json"] = json.dumps(rm).encode()
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        r = _restore(rs, "")
    rc = json.loads(r[2])["counties"]
    gok = True
    try:
        map_data.guard(r[3], names_ok=False)
    except map_data.Fail:
        gok = False
    check(r[0] == "restored" and all("ids_kind" not in c and c["ids"] is None for c in rc) and gok
          and "dropped 1 names index(es)" in log.getvalue() and "053" not in log.getvalue(),
          f"map_data.restore (NA7a): ids_kind dropped unconditionally, counts-only warning, guard passes: {rc}")
    # (S46 G1: the old "built manifest" check read dist/map/data, which never exists where check.py runs; check_s46()
    # tests the same rule, and more, on fixtures. The live manifest is checked after every publish: --check-live-ids.)


def check_s46():
    """S46 (SecOps 2026-12-05): map_data.ids_gate(), the all-parcels ids gate guard() and the post-publish live check
    (mapdata_s3.py --check-live-ids) run. Small synthetic fixtures only (fake IDs, never real data): one pass and one
    fail per condition (C1 kind, C2 coverage, C3 build list, C4 content), messages counts only, wiring in guard(),
    finish(), mapdata_s3.py and map-data.yml / pages.yml."""
    md = map_data
    gate = md.ids_gate

    def co(fips, ids=True, kind="all", **kw):
        c = {"fips": fips, "name": "Fake", "status": "ok", "ids": f"ids-{fips}.json" if ids is True else ids,
             "names": None, "own": None}
        if kind is not None:
            c["ids_kind"] = kind
        c.update(kw)
        return c

    nm = "names-081-0123456789ab.json"
    good = {"counties": [co("081"), co("053")]}
    # C1 kind (pass, then "named" / missing / "All" / a misnamed file / a leftover kind without a file).
    check(gate(good) == [] and gate(good, names_fips={"081"}, build=["081", "053"]) == [],
          "map_data.ids_gate (S46): a manifest of all-parcels ids files passes")
    for c in (co("081", kind="named"), co("081", kind=None), co("081", kind="All"), co("081", ids="ids-053.json"),
              co("081", ids=None, kind="named")):
        got = gate({"counties": [c, co("053")]})
        check(len(got) == 1 and got[0] == md.IDS_GATE_MSG["kind"].format(n=1), f"map_data.ids_gate (S46 C1): {c} -> {got}")
    check(gate({"counties": [co("081", ids=None, kind=None)]}) == [], "map_data.ids_gate (S46 C1): no ids file, no kind passes")
    # C2 coverage: names / own / api / names_api without an all-parcels ids file; NAMES_COUNTIES with status ok.
    for extra in ({"names": nm}, {"own": "own-081.pmtiles"}, {"api": 1}, {"names_api": {"v": 1, "run": "1-1"}}):
        got = gate({"counties": [co("081", ids=None, kind=None, **extra), co("053")]})
        check(got == [md.IDS_GATE_MSG["cover"].format(n=1)], f"map_data.ids_gate (S46 C2): {extra} with ids null -> {got}")
        check(gate({"counties": [co("081", **extra), co("053")]}) == [],
              f"map_data.ids_gate (S46 C2): {extra} with its all-parcels ids file passes")
    nc = {"counties": [co("081", ids=None, kind=None), co("053", ids=None, kind=None, status="restored")]}
    check(gate(nc) == [] and gate(nc, names_fips={"053"}) == []
          and gate(nc, names_fips={"081", "053"}) == [md.IDS_GATE_MSG["cover"].format(n=1)],
          "map_data.ids_gate (S46 C2): a NAMES_COUNTIES county with status ok needs its ids file (restored / none don't)")
    check(gate({"names_api": {"v": 1, "run": "1-1"}, "counties": [co("081", ids=None, kind=None)]})
          == [md.IDS_GATE_MSG["api"]] and gate(dict(good, names_api={"v": 1, "run": "1-1"})) == [],
          "map_data.ids_gate (S46 C2): the names API switch needs at least one all-parcels ids file")
    # C3 build list: missing, extra, duplicate.
    for cs, b, want in (([co("081")], ["081", "053"], (1, 0)), ([co("081"), co("053")], ["081"], (0, 1)),
                        ([co("081"), co("081")], ["081"], (0, 1)), ([co("081"), "x"], ["081"], (0, 1)),
                        ([co("081"), co("053", ids=None, kind=None, status="none")], ["081", "053"], None)):
        got = gate({"counties": cs}, build=b)
        exp = [] if want is None else [md.IDS_GATE_MSG["build"].format(n=want[0], k=want[1])]
        check(got == exp, f"map_data.ids_gate (S46 C3): {len(cs)} entries vs build {b} -> {got}")
    check(gate({"counties": [co("081")]}) == [], "map_data.ids_gate (S46 C3): no build list given, no build check")
    # C4 content (out given): ids files on disk, names files' keys.
    saved = md.IDS_MIN
    d = Path(_tf.mkdtemp())
    try:
        md.IDS_MIN = {"081": 3}
        ids = ["0811A", "0811B", "0811C", "0811D"]

        def folder(ids_v, names_v=None, raw=None):
            for f in d.iterdir():
                f.unlink()
            (d / "ids-081.json").write_text(raw if raw is not None else json.dumps(ids_v), encoding="utf-8")
            c = co("081")
            if names_v is not None:
                (d / nm).write_text(json.dumps(names_v), encoding="utf-8")
                c["names"] = nm
            return {"counties": [c]}

        named = {k: ["FAKE OWNER"] for k in ids[:2]}
        for ids_v, names_v, raw, want in (
                (ids, None, None, []), (ids, named, None, []),
                (ids[:2], None, None, ["bad"]),                        # below the county minimum
                (ids + ["0811A"], None, None, ["bad"]),                 # duplicate ID
                (ids[:3] + [""], None, None, ["bad"]), (ids[:3] + [7], None, None, ["bad"]),
                ({"0811A": 1}, None, None, ["bad"]), (None, None, "not json", ["bad"]),
                (ids, {k: ["FAKE OWNER"] for k in ids}, None, ["subset"]),           # ids = the names keys exactly
                (ids, dict(named, **{"081Z": ["FAKE OWNER"]}), None, ["subset"]),    # a name outside the index
                (ids, ["0811A"], None, ["subset"])):
            m = folder(ids_v, names_v, raw)
            got = gate(m, d)
            check(got == [md.IDS_GATE_MSG[k].format(n=1) for k in want],
                  f"map_data.ids_gate (S46 C4): ids {str(ids_v)[:40]} names {str(names_v)[:40]} -> {got}")
            check(gate(m) == [], "map_data.ids_gate (S46 C4): without out, file contents aren't read")
        m = folder(ids)
        (d / "ids-081.json").unlink()
        check(gate(m, d) == [md.IDS_GATE_MSG["bad"].format(n=1)], "map_data.ids_gate (S46 C4): a listed ids file that's missing fails")
        m = {"counties": [co("081", ids="../ids-081.json")]}
        check(md.IDS_GATE_MSG["bad"].format(n=1) in gate(m, d), "map_data.ids_gate (S46 C4): never reads a path outside out")
        check(gate(None) and gate({"counties": "x"}), "map_data.ids_gate (S46): a manifest without a county list fails")
        # guard() runs the gate (NA7bc: names only through the names API, so the gate's coverage is the api marker): a
        # county marked api: 1 passes with its all-parcels index and is refused without one (C2); any names file is
        # refused before the gate, even next to a proper index.
        def gfold(cnty, files):
            for f in d.iterdir():
                f.unlink()
            if "ids-081.json" in files:
                (d / "ids-081.json").write_text(json.dumps(ids), encoding="utf-8")
            if nm in files:
                (d / nm).write_text(json.dumps(named), encoding="utf-8")
            (d / "manifest.json").write_text(json.dumps({"counties": [cnty], "files": {n: {} for n in files}}), encoding="utf-8")
            try:
                md.guard(d, names_ok=True, names_fips={"081"}, build=["081"])
                return True, ""
            except md.Fail as e:
                return False, str(e)
        for cnty, files, ok, want in ((co("081", api=1, api_run="100-1"), ["ids-081.json"], True, ""),
                                      (co("081", ids=None, kind=None, api=1, api_run="100-1"), [], False,
                                       md.IDS_GATE_MSG["cover"].format(n=1)),
                                      (co("081", api=1, api_run="100-1", names=nm), ["ids-081.json", nm], False, None)):
            got, msg = gfold(cnty, files)
            check(got == ok and (want is None or msg == want) and "081" not in msg and "FAKE" not in msg,
                  f"map_data.guard (S46, NA7bc): api {cnty.get('api')} ids {cnty.get('ids')} names {bool(cnty.get('names'))} "
                  f"-> allowed {ok} ({msg})")
        gfold(co("081", api=1, api_run="100-1"), ["ids-081.json"])
        try:
            md.guard(d, names_ok=True, names_fips={"081"}, build=["081", "053"])
            msg = ""
        except md.Fail as e:
            msg = str(e)
        check(msg == md.IDS_GATE_MSG["build"].format(n=1, k=0), f"map_data.guard (S46): a build list mismatch is refused ({msg})")
    finally:
        md.IDS_MIN = saved
        shutil.rmtree(d, ignore_errors=True)
    # Messages: counts only (no FIPS, county, ID or per-county number): each is one of the templates with only {n} / {k}.
    tmpl = [re.escape(t).replace(r"\{n\}", r"\d+").replace(r"\{k\}", r"\d+") for t in md.IDS_GATE_MSG.values()]
    bad = gate({"names_api": {"v": 1, "run": "1-1"},
                "counties": [co("081", kind="named", names=nm), co("053", ids=None, kind=None, api=1)]},
               names_fips={"053"}, build=["081", "125"])
    check(len(bad) == 4 and all(any(re.fullmatch(t, x) for t in tmpl) for x in bad)
          and not any(re.search(r"081|053|999|125|Fake|FAKE", x) for x in bad)
          and not any(re.search(r"\d", t.replace("S46", "")) or re.search(r"\{(?![nk]\})", t) for t in md.IDS_GATE_MSG.values()),
          f"map_data.ids_gate (S46): messages are counts only: {bad}")
    # Restore paths keep only what the gate passes (review): an "all" index no bigger than its names file, or below a
    # raised minimum, goes with the county's names (status ok -> restored), so a fallback never fails guard().
    def site_with(ids_b):
        st_ = _fake_site("K1", legacy=True)   # NA7bc: api: 1 + own, and a pre-NA7bc names file still listed
        lm = json.loads(st_["L/manifest.json"])
        st_["L/ids-053.json"] = ids_b
        lm["files"]["ids-053.json"] = {"bytes": len(ids_b), "sha256": _hl.sha256(ids_b).hexdigest()}
        lm["counties"][0]["status"] = "ok"
        st_["L/manifest.json"] = json.dumps(lm).encode()
        return st_
    cfg = {"fips": "053", "name": "Jackson", "bbox": [0, 0, 1, 1]}
    for ids_b, mins, why in ((b'["FAKE01"]', {}, "the names keys exactly"),
                             (b'["FAKE01","FAKE09"]', {"053": 3}, "below a raised minimum")):
        saved = md.IDS_MIN
        md.IDS_MIN = mins
        try:
            st_ = site_with(ids_b)
            r = _restore(st_, "K1")
            rm_ = json.loads(r[2])["counties"][0]
            try:
                md.guard(r[3], names_ok=True, names_fips={"053"})
                gok_ = True
            except md.Fail:
                gok_ = False
            e, stc = md.restore_county(json.loads(st_["L/manifest.json"]), "L/", Path(_tf.mkdtemp()), cfg, "K1",
                                       fetch=lambda u, s_=st_: (s_[u], {}))
        finally:
            md.IDS_MIN = saved
        check(r[0] == "restored-no-names" and rm_["ids"] is None and rm_["names"] is None and rm_["status"] == "restored"
              and "api" not in rm_ and not rm_.get("own")
              and gok_ and stc == "restored-no-names" and e["ids"] is None and e["names"] is None and "api" not in e,
              f"map_data.restore / restore_county (S46): an all index that's {why} goes with its names: {r[:2]} {stc}")
    r = _restore(site_with(b'["FAKE01","FAKE09"]'), "K1")
    check(r[0] == "restored" and json.loads(r[2])["counties"][0].get("api") == 1
          and json.loads(r[2])["counties"][0]["names"] is None and "ids-053.json" in r[1],
          f"map_data.restore (S46, NA7bc): a passing all index keeps the names API marker for the same list version: {r[:2]}")
    check(not md.ids_keep({"fips": "053", "ids": None, "ids_kind": "all"}) and md.ids_keep(co("053")),
          "map_data.ids_keep (S46): an all kind without its own ids file isn't kept")
    check(md.names_within(["a", "b"], {"a": 1}) and not md.names_within(["a"], {"a": 1})
          and not md.names_within(["a", "b"], {"c": 1}) and not md.names_within(["a", "b"], ["a"]),
          "map_data.names_within (S46 C4): names keys a strict subset of the ids")
    fin_ = _mdsrc[_mdsrc.index("def finish("):_mdsrc.index("LINE_KINDS = ")]
    check("ids_list_ok(fips, r.get(\"ids\"))" in fin_ and "names_within(r[\"ids\"], _loads(r[\"names_b\"]))" in fin_,
          "map_data.finish (S46 C4): a county whose index fails the content rules fails on its own (last good copy)")
    # mapdata_s3.check_live_ids() against a fake aws CLI: ok, failed (counts only in the log), unread.
    sys.path.insert(0, str(ROOT / "tools"))
    import contextlib as _cl, io as _io, types as _ty
    import mapdata_s3 as ms
    _, bl, nl = md.load_counties()

    def live(m):
        def run(cmd):
            if cmd[2] == "get-object" and m is not None:
                Path(cmd[7]).write_text(json.dumps(m), encoding="utf-8")
                return _ty.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            return _ty.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (NoSuchKey)")
        return run
    okm = {"counties": [co(f) for f in bl]}
    badm = {"counties": [co(f, kind="named" if f == bl[0] else "all") for f in bl[1:]] + [co(bl[0], kind="named")]}
    res = {}
    for k, m in (("ok", okm), ("failed", badm), ("unread", None)):
        log = _io.StringIO()
        with _cl.redirect_stdout(log):
            res[k] = (ms.check_live_ids("b", run=live(m), pause=lambda s_: None), log.getvalue())
    check(res["ok"][0] == "ok" and res["failed"][0] == "failed" and res["unread"][0] == "unread"
          and md.IDS_GATE_MSG["kind"].format(n=1) in res["failed"][1]
          and not re.search(r"\d{3}", "".join(r_[1] for r_ in res.values()).replace("S46", "")),
          f"mapdata_s3.check_live_ids (S46): ok / failed / unread on a fake live manifest, counts only: "
          f"{[(k, v[0]) for k, v in res.items()]}")
    # Wiring: guard() calls the gate (with the build list from finish()), mapdata_s3 has the live check, the workflow
    # runs it after the S3 publish on the map-data role and map-alert reports it.
    g = _mdsrc[_mdsrc.index("def guard("):_mdsrc.index("def ids_named(")]
    fin = _mdsrc[_mdsrc.index("def finish("):_mdsrc.index("LINE_KINDS = ")]
    s3src = (ROOT / "tools" / "mapdata_s3.py").read_text(encoding="utf-8")
    live = s3src[s3src.index("def check_live_ids("):s3src.index("def unstaged(")]
    check("gate = ids_gate(m, out, names_fips, build)" in g and "raise Fail(gate[0])" in g
          and 'build=[r["cfg"]["fips"] for r in results]' in fin,
          "map_data.guard (S46): runs ids_gate() and refuses on its first message; finish() passes this run's counties")
    check("map_data.ids_gate(m, names_fips=set(names_list), build=list(build_list))" in live
          and "read_live_retry(" in live and 'emit_out(ids_gate=word)' in live and "--check-live-ids" in s3src,
          "mapdata_s3.py (S46): --check-live-ids runs ids_gate() on the live manifest (C1-C3) and reports ok / failed / unread")
    wf = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    pg = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    i_s3, i_live = wf.find("        id: s3\n"), wf.find("        id: liveids\n")
    # S46b: the workflow step lands in its own change (pushing workflow files needs the token's workflow scope). Until
    # then this checks that no half of the wiring is there without the other; once the step exists, all of it.
    if i_live < 0:
        check("--check-live-ids" not in wf and "IDSGATE" not in pg and "ids_gate" not in wf,
              "map-data.yml (S46b): the live ids gate wiring is all there or not at all")
        return
    step = wf[wf.rfind("      - if:", 0, i_live):wf.find("      # Only after a successful publish", i_live)]
    check(0 < i_s3 < i_live < wf.find("        id: ncreds\n") and "run: python3 tools/mapdata_s3.py --check-live-ids" in step
          and "steps.creds.outcome == 'success'" in step and "continue-on-error" not in step and "${{" not in step.split("run:")[1]
          and "ids_gate: ${{ steps.liveids.outputs.ids_gate }}" in wf and "value: ${{ jobs.assemble.outputs.ids_gate }}" in wf
          and "IDSGATE: ${{ needs.map.outputs.ids_gate }}" in pg and 'case "$IDSGATE" in' in pg
          and "ids_gate_step: ${{ steps.liveids.outcome }}" in wf and "value: ${{ jobs.assemble.outputs.ids_gate_step }}" in wf
          and "IDSSTEP: ${{ needs.map.outputs.ids_gate_step }}" in pg,
          "map-data.yml (S46): the live ids gate runs after the S3 publish, on the map-data role, and map-alert reports it "
          "(S46b: also a step that ran without writing ids_gate)")




timed(check_mbc1_counties)
timed(check_mbc1_redaction)
timed(check_mbc1_pipeline)
timed(check_na7a)
timed(check_s46)


def check_na7bc_failclosed():
    """PR 85 review (chief, Dec 5): the names API never keeps serving names built with an older removal list.
    (1) a restored county keeps api: 1 only with its api_run, and names-publish's served check withdraws the names API
    unless control serves every marked county from the run that marked it; (2) a failed names stage or flip, or a plan
    that couldn't be written, withdraws it and removes the markers. Synthetic fixtures only (fake IDs, fake runs)."""
    import contextlib as _cl, io as _io
    sys.path.insert(0, str(ROOT / "tools"))
    import mapdata_s3 as ms
    md = map_data
    T, OLD, NEW = "500-1", "400-1", "600-1"
    sv = ms.served_verdict
    Z = {"stale": "0"}   # S66: every marker carries this run's removal-list version
    ctl = lambda run, live=True, cs=("053", "081"): {"live": live, "run": run, "built": "x", "counties": list(cs)}
    for why, args, kw, want in (
            ("names off", (False, ctl(T), T, {"053": T}), {}, ("skip", 0)),
            ("control missing", (True, None, T, {"053": T}), {}, ("ok", 0)),
            ("control off", (True, ctl(T, live=False), T, {"053": T}), {}, ("ok", 0)),
            ("control unreadable", (True, "unreadable", T, {"053": T}), Z, ("withdraw", 1)),
            ("a newer run owns control", (True, ctl(NEW), T, {"053": T}), {"stage": "failure"}, ("left", 0)),
            ("served from the marking run", (True, ctl(T), T, {"053": T, "081": T}), Z, ("ok", 0)),
            ("no marker at all", (True, ctl(T), T, {}), Z, ("ok", 0)),
            ("stage failed", (True, ctl(OLD), T, {}), {"stage": "failure", **Z}, ("withdraw", 2)),
            ("plan not written", (True, ctl(OLD), T, {}), {"failclosed": "1", **Z}, ("withdraw", 2)),
            ("flip failed before switching", (True, ctl(OLD), T, {"053": T}), {"switch": "flip-failure", **Z},
             ("withdraw", 2)),
            ("flip cancelled", (True, ctl(OLD), T, {"053": OLD, "081": OLD}), {"switch": "flip-cancelled", **Z},
             ("withdraw", 2)),
            ("names-publish errored", (True, ctl(OLD), T, {"053": OLD, "081": OLD}), {"switch": "error", **Z},
             ("withdraw", 2)),
            ("flip cleanup failed after switching", (True, ctl(T), T, {"053": T}), {"switch": "flip-cleanup", **Z},
             ("ok", 0)),
            ("marked by a run control doesn't serve (cancelled before the flip)", (True, ctl(OLD), T, {"053": T}), Z,
             ("withdraw", 2)),
            ("restored marker from the served run", (True, ctl(OLD, cs=("053",)), T, {"053": OLD}), Z, ("ok", 0)),
            ("an older run serves a county the live manifest doesn't mark", (True, ctl(OLD), T, {"053": OLD}), Z,
             ("withdraw", 1)),
            ("a marked county control doesn't list", (True, ctl(T, cs=("081",)), T, {"053": T, "081": T}), Z,
             ("withdraw", 1)),
            ("no proof of the live manifest (no marked output)", (True, ctl(T), T, None), Z, ("withdraw", 2)),
            ("S66: a marker from an older removal list, nothing new staged", (True, ctl(OLD, cs=("053",)), T,
                                                                               {"053": OLD}), {"stale": "1"}, ("withdraw", 1)),
            ("S66: removal-list version unknown", (True, ctl(OLD, cs=("053",)), T, {"053": OLD}), {}, ("withdraw", 1)),
            ("S66: unknown list, nothing marked", (True, ctl(OLD, cs=("053",)), T, {}), {"stale": "0"}, ("withdraw", 1))):
        got = sv(*args, **kw)
        check(got == want, f"mapdata_s3.served_verdict (PR 85, fail closed): {why} -> {got}, want {want}")
    check(ms.parse_marked(ms.marked_word({"counties": [{"fips": "081", "api": 1, "api_run": T},
                                                       {"fips": "053", "api": 1, "api_run": OLD}, {"fips": "025"}]}))
          == {"053": OLD, "081": T} and ms.parse_marked("none") == {} and ms.parse_marked("") is None
          and ms.parse_marked("05:1-1") is None and ms.marked_word({"counties": []}) == "none" and ms.marked_word(None) == "",
          "mapdata_s3.marked_word / parse_marked (PR 85): the names-served job's view of the published markers")
    check(ms.list_stale({"counties": [{"fips": "053", "api": 1, "removals": "K1"}, {"fips": "081", "api": 1, "removals": "K0"},
                                      {"fips": "025", "removals": "K0"}]}, "K1") == 1
          and ms.list_stale({"counties": [{"fips": "053", "api": 1, "removals": "K1"}]}, "") == 1
          and ms.list_stale({"counties": []}, "") == 0 and ms.list_stale(None, "K1") is None,
          "mapdata_s3.list_stale (S66): marked counties whose removal-list version isn't this run's (unknown = all)")

    # check_served(): withdraws (names_publish.off) only on a withdraw verdict; outputs counts only.
    def served(env, control, off_fails=False):
        calls, outf = [], Path(_tf.mkdtemp()) / "out"
        outf.write_text("", encoding="utf-8")
        os.environ["GITHUB_OUTPUT"] = str(outf)
        body = json.dumps(control).encode() if isinstance(control, dict) else None

        def run(cmd):
            if cmd[2] == "get-object" and body is not None:
                Path(cmd[-3]).write_bytes(body)
                return types.SimpleNamespace(returncode=0, stdout='{"ETag": "\\"e\\""}', stderr="")
            return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (NoSuchKey)")
        def off(b, t, rr):
            calls.append(t)
            if off_fails:
                raise ms.Fail("fake: control write failed")
        try:
            with _cl.redirect_stdout(_io.StringIO()) as log:
                r = ms.check_served("nb", True, T, env, run=run, off=off)
        finally:
            os.environ.pop("GITHUB_OUTPUT", None)
        out = dict(l.split("=", 1) for l in outf.read_text(encoding="utf-8").splitlines() if "=" in l)
        return r, calls, out, log.getvalue()
    import types
    r, calls, out, log = served({"MARKED": f"053:{T}", "LIST_STALE": "0"}, ctl(T))
    check(r == "ok" and not calls and out.get("served") == "ok",
          f"mapdata_s3.check_served (PR 85): control serves the marking run -> ok, nothing withdrawn: {r} {out}")
    r, calls, out, log = served({"MARKED": f"053:{T}", "STAGE_RESULT": "failure"}, ctl(OLD))
    check(r == "withdrawn" and calls == [T] and out.get("served") == "withdrawn" and out.get("served_n") == "2"
          and not re.search(r"053|\d{3}-", log),
          f"mapdata_s3.check_served (PR 85): a failed stage withdraws the names API, counts only: {r} {calls} {out}")
    r, calls, out, log = served({"MARKED": "", "LIST_STALE": "0"}, ctl(T))
    check(r == "withdrawn" and calls == [T],
          f"mapdata_s3.check_served (SF HIGH 2): no marked output (cancelled / crashed) -> no proof -> withdrawn, never a "
          f"CDN read: {r} {calls}")
    r, calls, out, log = served({"MARKED": f"053:{OLD}", "LIST_STALE": "1"}, ctl(OLD, cs=("053",)))
    check(r == "withdrawn" and calls == [T],
          f"mapdata_s3.check_served (S66): nothing new staged and the removal list changed -> withdrawn: {r} {calls}")
    calls_l = []
    with _cl.redirect_stdout(_io.StringIO()):
        outf_l = Path(_tf.mkdtemp()) / "out"
        outf_l.write_text("", encoding="utf-8")
        os.environ["GITHUB_OUTPUT"] = str(outf_l)
        try:
            rl = ms.check_served("nb", True, T, {"MARKED": ""}, run=lambda c: types.SimpleNamespace(
                returncode=254, stdout="", stderr="An error occurred (SlowDown)"), off=lambda b, t, rr: (calls_l.append(t), "left")[1])
        finally:
            os.environ.pop("GITHUB_OUTPUT", None)
    check(rl == "left" and calls_l == [T] and "served=left" in outf_l.read_text(encoding="utf-8"),
          f"mapdata_s3.check_served (PR 85 review): a newer flip during the withdraw -> served=left (not withdrawn): {rl}")
    r, calls, out, log = served({"MARKED": f"053:{T}", "STAGE_RESULT": "failure"}, ctl(OLD), off_fails=True)
    check(r == "failed" and calls == [T] and out.get("served") == "failed" and "the withdraw failed (Fail)" in log
          and "fake" not in log,
          f"mapdata_s3.check_served (PR 85): a withdraw that fails -> served=failed (map-alert: NOT WITHDRAWN): {r} {out}")
    _ms_src = (ROOT / "tools" / "mapdata_s3.py").read_text(encoding="utf-8")
    _cm = _ms_src[_ms_src.index("    if a.check_served:"):_ms_src.index("    if a.names_control:")]
    check('return 1 if got in ("withdrawn", "failed") else 0' in _cm and 'failed) names="$names NAMES API NOT WITHDRAWN' in
          (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8"),
          "mapdata_s3 --check-served (PR 85): withdrawn / failed exit 1 (the job goes red); map-alert says NOT WITHDRAWN")
    # Default withdraw (no off injected): names_publish.off with keep_newer=True (S68).
    import names_publish as _np
    _real_off, seen = _np.off, []
    _np.off = lambda *a_, **k_: seen.append(k_)
    try:
        with _cl.redirect_stdout(_io.StringIO()):
            r = ms.check_served("nb", True, T, {"MARKED": ""}, run=lambda c: types.SimpleNamespace(
                returncode=254, stdout="", stderr="An error occurred (SlowDown)"))
    finally:
        _np.off = _real_off
    check(r == "withdrawn" and seen == [{"keep_newer": True}],
          f"mapdata_s3.check_served (S68): the withdraw keeps a newer run's staging (names_publish.off keep_newer): {r} {seen}")
    r, calls, out, log = served({"MARKED": f"053:{T}"}, ctl(NEW))
    check(r == "left" and not calls, f"mapdata_s3.check_served (PR 85): a newer run's control is left alone: {r}")

    # (1) restore(): a marker is kept only with a valid api_run (and the same list version, as before).
    site = _fake_site("K1")
    m0 = json.loads(site["L/manifest.json"])
    m0["counties"][0].pop("api_run")
    site["L/manifest.json"] = json.dumps(m0).encode()
    r = _restore(site, "K1")
    c0 = json.loads(r[2])["counties"][0]
    check(r[0] == "restored-no-names" and "api" not in c0 and "own-053.pmtiles" not in r[1],
          f"map_data.restore (PR 85): a marker without its api_run is never kept: {r[:2]}")
    r = _restore(_fake_site("K1"), "K1")
    check(json.loads(r[2])["counties"][0].get("api_run") == "100-1",
          "map_data.restore (PR 85): a kept marker keeps its api_run (names-publish checks control serves that run)")
    check(md.api_run_ok("123-1") and md.api_run_ok("local-1") and not md.api_run_ok("1-1-1") and not md.api_run_ok(1)
          and not md.api_run_ok(""), "map_data.api_run_ok (PR 85): run tags only")
    # (2) unmark_all(): a plan that couldn't be written leaves no marker, switch or own file in this run's map data.
    d = Path(_tf.mkdtemp())
    (d / "own-053.pmtiles").write_bytes(b"x")
    (d / "manifest.json").write_text(json.dumps({"names_api": {"v": 1, "run": OLD}, "files": {"own-053.pmtiles": {}},
                                                 "counties": [{"fips": "053", "api": 1, "api_run": T, "removals": "K",
                                                               "own": "own-053.pmtiles"}, {"fips": "081"}]}), encoding="utf-8")
    n = md.unmark_all(d)
    um = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    check(n == 1 and "names_api" not in um and um["files"] == {} and not (d / "own-053.pmtiles").exists()
          and um["counties"][0] == {"fips": "053", "own": None},
          f"map_data.unmark_all (PR 85): every marker, the switch and own files go: {n} {um}")
    main_src = _mdsrc[_mdsrc.index("def main():"):]
    check(0 < main_src.find('emit_var("names_failclosed", 1)') < main_src.find("n = unmark_all(out)"),
          "map_data.main (PR 85, SF M3): a names API plan that can't be written emits names_failclosed=1 BEFORE removing "
          "the markers (a failing unmark still withdraws)")
    # End to end (test-analyzer): the assemble job with write_names_api raising publishes no marker, switch, own file or
    # list version, says names_failclosed=1 and doesn't crash; the list key file still holds this run's list version.
    real_w = md.write_names_api

    def boom(*a_, **k_):
        raise OSError("fake disk full")
    md.write_names_api = boom
    try:
        lkf = Path(_tf.mkdtemp()) / "listkey.txt"
        st_, files, man, out, by, lg, _, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), asm_extra=["--list-key-file", str(lkf)])
    finally:
        md.write_names_api = real_w
    check("map_status=ok" in st_ and "names_failclosed=1" in st_ and "names_api" not in man
          and not any(k in c for c in man.get("counties", []) for k in ("api", "api_run", "removals"))
          and not any(c.get("own") for c in man.get("counties", [])) and not any(f.startswith("own-") for f in files)
          and lkf.read_text(encoding="utf-8") == "K1" and "fake disk full" not in lg,
          f"map_data.main (PR 85): write_names_api raising -> no api / api_run / removals / own / names_api, "
          f"names_failclosed=1, no crash: {st_} {files}")
    # SF HIGH 1: no names API folder (the names gate isn't ready) -> nothing is marked.
    st_, files, man, out, by, lg, _, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), asm_extra=["--names-api", ""])
    check(any(l == "map_status=ok" for l in st_) and not any(c.get("api") for c in man.get("counties", []))
          and not any(f.startswith("own-") for f in files),
          f"map_data.main (SF HIGH 1): with no names API folder (names gate not ready) no county is marked: {st_} {files}")
    # Wiring.
    wf = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    pg = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    ns_job, mp_job = pj["names-served"], pj["map"]
    check("--check-served" not in wf
          and "needs: map\n" in ns_job and "if: ${{ always() && vars.NAMES_LIVE == 'true' && needs.map.result != 'skipped' }}" in ns_job
          and "cancelled()" not in ns_job and "concurrency:" not in ns_job
          and "run: python3 tools/mapdata_s3.py --check-served" in ns_job
          and "role-to-assume: ${{ secrets.NAMES_PUBLISH_ROLE_ARN }}" in ns_job and "MAPDATA_ROLE_ARN" not in ns_job
          and all(f"{k}: ${{{{ needs.map.outputs.{v} }}}}" in ns_job for k, v in (
              ("STAGE_RESULT", "names_stage"), ("FAILCLOSED", "names_failclosed"), ("MARKED", "names_marked"),
              ("LIST_STALE", "names_list_stale"), ("SWITCH", "names_switch"))),
          "pages.yml names-served (PR 85, S67): the served check runs after map with always() (reachable when the run is "
          "cancelled after the S3 publish), names role only, no concurrency group, on this run's own outputs")
    check(re.search(r"\n    concurrency:\n      group: pages\n      cancel-in-progress: false\n", mp_job) is not None,
          "pages.yml map (S68): keeps concurrency group pages (no newer map job stages names while a withdraw runs)")
    check("value: ${{ jobs.assemble.outputs.names_marked }}" in wf and "value: ${{ jobs.assemble.outputs.names_list_stale }}" in wf
          and "names_list_stale: ${{ steps.pointer.outputs.list_stale || steps.s3.outputs.list_stale }}" in wf
          and wf.count("LIST_KEY_FILE: ${{ runner.temp }}/listkey.txt") == 2
          and "names_marked: ${{ steps.pointer.outputs.marked || steps.s3.outputs.marked }}" in wf
          and "names_failclosed: ${{ steps.map.outputs.names_failclosed }}" in wf
          and 0 < mj["assemble"].index("        id: ngate\n") < mj["assemble"].index("        id: map\n")
          and "        id: ngate\n        if: ${{ !cancelled() && vars.NAMES_LIVE == 'true' }}\n        continue-on-error: true\n" in wf
          and "NAPI_READY: ${{ steps.ngate.outputs.ready }}" in wf
          and 'napi=""; [ "$NAPI_READY" = "true" ] && napi="$RUNNER_TEMP/names-api"' in wf and '--names-api "$napi"' in wf
          and '--list-key-file "$RUNNER_TEMP/listkey.txt"' in wf and "LIST_KEY_FILE: ${{ runner.temp }}/listkey.txt" in wf
          and "|| steps.ngate.outcome == 'failure' || steps.ngate.outputs.ready != 'true'\n" in wf
          and "${{ steps.ngate.outcome == 'failure' || steps.ngate.outputs.ready != 'true'\n" in wf
          and "|| steps.ncreds.outcome == 'failure' || steps.nstage.outcome == 'failure') }}" in wf,
          "map-data.yml (PR 85 review): names gate before the build (no folder = no markers, SF HIGH 1), the pointer "
          "unmarks when it isn't ready or the stage failed, this run's list version reaches the S3 step (S66), and "
          "marked / list_stale reach names-served")
    check("needs: [map, names-served]" in pj["map-alert"] and "NSERVED: ${{ needs.names-served.outputs.served }}" in pg
          and 'case "$NSERVED" in' in pg and "NAMES API WITHDRAWN (fail closed)" in pg and "NAMES API NOT WITHDRAWN" in pg
          and "NAMES SERVED CHECK GAVE NO RESULT" in pg
          and '[ "$NAMESLIVE" = "true" ] && [ "$NSWITCH" != "skipped" ] && [ "$NSWITCH" != "misconfigured" ]' in pg,
          "pages.yml map-alert (PR 85): reports the served check (withdrawn, not withdrawn, and no result while names "
          "are live, SF M4)")

timed(check_na7bc_failclosed)


def check_mbc1_client():
    """mbC1 page side: streaming by default with the whole-file fallback, Save / Remove a county, the county picker,
    per-county names, no 'pilot' wording, and (Node, CI) the tile router and the vector-tile merge at county lines."""
    pv = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")
    check(not re.search(r"pilot", mp_src, re.I) and not re.search(r"pilot", pv, re.I) and "pilot" not in html.split('class="webonly maplink"')[1][:80],
          "map page / privacy.html / the home page's map link: no 'pilot' wording (the land map grows county by county, mbC1)")
    check("<title>Land map · WI Shooting Hours</title>" in mp_src and 'aria-label="Land map of Wisconsin"' in mp_src
          and '<small id="cov">' in mp_src, "map page: title, region label and header name Wisconsin, with the counties that have data")
    check("if(!RANGE&&!PACKS.size){" in mp_src and "saveCounty(c0,true)" in mp_src and "RANGE=await probeRange();" in mp_src
          and "catch(e){REMOTE.clear();return false}" in mp_src,
          "map page: range streaming is tried first; if the host or CORS refuses it (iOS app), the county is downloaded whole")
    check("navigator.storage.estimate()" in mp_src and "e.quota-(e.usage||0)-tot<100e6" in mp_src and "navigator.storage.persist()" in mp_src
          and "id=\"save\"" in mp_src and "data-rm=" in mp_src and "Safari can delete saved maps after 7 days" in mp_src,
          "map page: Save this county checks free space (100 MB margin), asks to persist storage; saved counties can be removed")
    check("const hasData=c=>!!(c&&c.base&&c.overlays&&c.status!=='none');" in mp_src and "COUNTY=pc.name" in mp_src
          and "const fipsOf=pid=>" in mp_src and "await ensureNames(f)" in mp_src and ".slice(0,4).forEach(c=>ensureNames(c.fips))" in mp_src,
          "map page: counties with status none have no data; a tap's county is the parcel's own (FIPS prefix); names load per county")
    check("if(k!=='manifest.json'&&!m.files[k])await tx(db,'readwrite',s=>s.delete(k))" in mp_src,
          "map page: names off for a county (kill switch) deletes every saved file the manifest doesn't list, its names file among them")
    _sw = (ROOT / "src" / "sw.js").read_text(encoding="utf-8")
    check("/map/data/" in _sw, "sw.js: /map/data/ (range reads included) passes straight to the network")
    if not node:
        return
    a, b = mp_src.index("let MAN=null,DB=null"), mp_src.index("function retile(")
    js = ("let map=null;const DATA='https://x.test/map/data/';\n" + mp_src[a:b] + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
// Hand-made vector tiles: layers with features (id, tags, a geometry), keys and string values.
function layer(name,feats,keys,vals){const l=pbOut();l.f(1,2,utf.encode(name));
  for(const f of feats){const o=pbOut();o.f(1,0,f.id);const tg=pbOut();f.tags.forEach(n=>tg.v(n));o.f(2,2,tg.a);o.f(3,0,3);const g=pbOut();[9,50,34,0].forEach(n=>g.v(n));o.f(4,2,g.a);l.f(2,2,o.a)}
  for(const k of keys)l.f(3,2,utf.encode(k));for(const v of vals){const q=pbOut();q.f(1,2,utf.encode(v));l.f(4,2,q.a)}l.f(5,0,4096);l.f(15,0,2);return l.a}
const tile=(...ls)=>{const o=pbOut();for(const l of ls)o.f(3,2,l);return new Uint8Array(o.a)};
const dec=u=>{const o={};for(const [f,,x] of pbFields(u))if(f===3){const fs=pbFields(x),nm=ftu.decode(fs.find(q=>q[0]===1)[2]),
    keys=fs.filter(q=>q[0]===3).map(q=>ftu.decode(q[2])),vals=fs.filter(q=>q[0]===4).map(q=>ftu.decode(pbFields(q[2])[0][2]));
  o[nm]={ext:(fs.find(q=>q[0]===5)||[])[2],raw:Array.from(x).join(),feats:fs.filter(q=>q[0]===2).map(q=>{const ff=pbFields(q[2]),tg=vlist(ff.find(z=>z[0]===2)[2]),p={};
    for(let i=0;i<tg.length;i+=2)p[keys[tg[i]]]=vals[tg[i+1]];return {id:ff.find(z=>z[0]===1)[2],p,g:Array.from(ff.find(z=>z[0]===4)[2]).join()}})}}return o};
const many=Array.from({length:151},(_,i)=>'k'+i);
const A=tile(layer('parcel',[{id:1,tags:[0,0,1,1]},{id:300000,tags:[0,2]}],['pid','cls'],['053A','mfl-open','053C']),layer('dnr',[{id:5,tags:[0,0]}],['name'],['X']));
const B=tile(layer('parcel',[{id:2,tags:[0,0,150,1]}],['pid',...many.slice(1)],['081B','v150']),layer('own',[{id:9,tags:[0,0]}],['o'],['81']));
const M=dec(mergeMVT([A,B])),dA=dec(A),dB=dec(B);
t('layers',Object.keys(M).join()==='parcel,dnr,own');
t('parcel merged',JSON.stringify(M.parcel.feats.map(f=>[f.id,f.p]))===JSON.stringify([[1,{pid:'053A',cls:'mfl-open'}],[300000,{pid:'053C'}],[2,{pid:'081B',k150:'v150'}]]));
t('geometry kept',M.parcel.feats.every(f=>f.g===dA.parcel.feats[0].g)&&M.parcel.ext===4096);
t('single layers byte for byte',M.dnr.raw===dA.dnr.raw&&M.own.raw===dB.own.raw);
t('keys once',(()=>{const fs=pbFields(pbFields(mergeMVT([A,B])).find(q=>q[0]===3)[2]);return fs.filter(q=>q[0]===3).length===152&&fs.filter(q=>q[0]===4).length===5})());
t('identical features once (CF-DUP)',dec(mergeMVT([A,A])).parcel.feats.length===2&&dec(mergeMVT([A,B,A])).parcel.feats.length===3&&dec(mergeMVT([A,A])).dnr.feats.length===1);
// The router: base from the first county file with the tile, overlays merged across the line, ownership lines only for
// counties with names, nothing from a county whose box misses the tile, range reads only when streaming works.
const xy=(z,lat,lon)=>[Math.floor((lon+180)/360*2**z),Math.floor((1-Math.asinh(Math.tan(lat*Math.PI/180))/Math.PI)/2*2**z)];
const fake=u=>({getZxy:async()=>u?{data:u.buffer}:undefined});
MAN={fresh:true,files:{b1:{sha256:'a'.repeat(64)},o1:{sha256:'b'.repeat(64)},w1:{},b2:{},o2:{sha256:'c'.repeat(64)},w2:{}},counties:[
  {fips:'053',bbox:[-91.2,44.04,-90.27,44.62],base:'b1',overlays:'o1',own:'w1',api:1},
  {fips:'081',bbox:[-90.99,43.71,-90.27,44.2],base:'b2',overlays:'o2',own:'w2',names:'n2'},{fips:'025',name:'Dane',status:'none'}]};
const T1=tile(layer('earth',[{id:1,tags:[]}],[],[])),T2=tile(layer('earth',[{id:2,tags:[]}],[],[])),W=tile(layer('own',[{id:7,tags:[0,0]}],['o'],['53']));
PACKS.set('b1',fake(T1));PACKS.set('b2',fake(T2));PACKS.set('o1',fake(A));PACKS.set('o2',fake(B));PACKS.set('w1',fake(W));PACKS.set('w2',fake(A));
const [bx,by]=xy(12,44.15,-90.6),[fx,fy]=xy(12,46,-89);
(async()=>{const get=async(k,x,y)=>(await wiTile({url:`wi://${k}/12/${x}/${y}?g=3`}))
  .data;
  t('base first',dec(await get('base',bx,by)).earth.feats[0].id===1);
  t('overlays merged',dec(await get('ov',bx,by)).parcel.feats.length===3);
  t('own only with the names API marker (a names file alone never)',dec(await get('own',bx,by)).own&&!dec(await get('own',bx,by)).parcel);
  t('box misses',(await get('ov',fx,fy)).length===0);
  PACKS.delete('o2');RANGE=false;t('no range: saved only',dec(await get('ov',bx,by)).parcel.feats.length===2);
  let asked=[];globalThis.pmtiles={PMTiles:class{constructor(u){asked.push(u)}async getZxy(){return {data:B.buffer}}}};RANGE=true;
  t('range read',dec(await get('ov',bx,by)).parcel.feats.length===3&&asked.join()==='https://x.test/map/data/o2?v=cccccccccccc');
  t('bad url',(await wiTile({url:'https://evil.test/x'})).data.length===0);
  console.log(JSON.stringify(r));
})().catch(e=>console.log(JSON.stringify(['threw '+e+' '+e.stack])));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "mbc1.js"
        f.write_text(js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: mbC1 tile router / merge tests failed: {rr.stdout.strip()[:500]} {rr.stderr.strip()[:300]}")


timed(check_mbc1_client)


def low_view_reads(cos, lon, lat, zoom, w=390, h=844):
    """SW-Z read model of one phone view (w x h css px, 512 px vector tiles at floor(zoom), as MapLibre asks): range reads
    and files with county routing (one header read per county file in view, one tile read per county file meeting each
    land tile, the first county's base tile) and with the low-zoom archives (2 header reads, one read per tile per kind)."""
    import math
    z, ws = math.floor(zoom), 512 * 2 ** zoom
    cx = (lon + 180) / 360 * ws
    cy = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * ws
    sc = 2 ** z / ws
    tiles = [(x, y) for x in range(math.floor((cx - w / 2) * sc), math.floor((cx + w / 2) * sc) + 1)
             for y in range(math.floor((cy - h / 2) * sc), math.floor((cy + h / 2) * sc) + 1)]
    n = 2 ** z

    def box(x, y):
        la = lambda v: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * v / n))))
        return (x / n * 360 - 180, la(y + 1), (x + 1) / n * 360 - 180, la(y))
    meets = lambda a, b: a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]
    files, reads = set(), 0
    for x, y in tiles:
        hit = [c for c in cos if meets(c["bbox"], box(x, y))]
        files |= {"o" + c["fips"] for c in hit}
        reads += len(hit)
        if hit:
            files.add("b" + hit[0]["fips"])
            reads += 1
    return {"tiles": len(tiles), "before_files": len(files), "before": len(files) + reads,
            "after_files": 2, "after": 2 + 2 * len(tiles)}


def check_sw_lowzoom():
    """SW-Z: the statewide low-zoom archives (build_low in the assemble job's finish(), manifest top-level "low") and the
    page's router using them below z10 while streaming; county files from z10 up, for saved counties and after a failed
    low read. Python: the PMTiles writer / reader, the merge, the land-only rule, guard / last_good / S3 rules and a read
    model of the QA phone views. Node (CI): the router."""
    import contextlib, inspect, io
    md, pfe = map_data, map_data._pfe

    def layer(name, feats, keys, vals):
        b = pfe(1, 2, name.encode())
        for fid, tags in feats:
            f = pfe(1, 0, fid) + pfe(2, 2, b"".join(map_data._venc(t) for t in tags)) + pfe(3, 0, 3) \
                + pfe(4, 2, b"".join(map_data._venc(t) for t in (9, 50, 34)))
            b += pfe(2, 2, f)
        for k in keys:
            b += pfe(3, 2, k.encode())
        for v in vals:
            b += pfe(4, 2, pfe(1, 2, v.encode()))
        return b + pfe(5, 0, 4096) + pfe(15, 0, 2)
    tile = lambda *ls: b"".join(pfe(3, 2, l) for l in ls)
    T = md.pm_tileid
    z7 = T(7, 32, 46)
    bA, bB = tile(layer("earth", [(1, [])], [], [])), tile(layer("earth", [(2, [])], [], []))
    oA = tile(layer("dnr", [(5, [0, 0])], ["name"], ["Sandhill WA"]), layer("parcel", [(9, [0, 0])], ["pid"], ["053A"]))
    oB = tile(layer("dnr", [(6, [0, 0, 1, 1])], ["name", "ease"], ["Meadow Valley", "1111"]), layer("mfl", [(7, [0, 0])], ["access"], ["O"]))
    pz = tile(layer("parcel", [(9, [0, 0])], ["pid"], ["053A"]))
    bounds = [-91.2, 43.7, -90.2, 44.7]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        (out / "base-053.pmtiles").write_bytes(md.pm_bytes({T(0, 0, 0): bA, z7: bA, T(12, 1000, 1500): bA}, 0, 12, bounds, "a"))
        (out / "base-081.pmtiles").write_bytes(md.pm_bytes({T(0, 0, 0): bB, z7: bB, T(9, 260, 370): bB}, 0, 9, bounds, "b"))
        (out / "overlays-053.pmtiles").write_bytes(md.pm_bytes({z7: oA, T(10, 520, 740): pz}, 7, 10, bounds, "c"))
        (out / "overlays-081.pmtiles").write_bytes(md.pm_bytes({z7: oB}, 7, 9, bounds, "d"))
        with open(out / "base-053.pmtiles", "rb") as f:
            head = f.read(127)
            check(md.pm_tile(f, head, 12, 1000, 1500) == bA and md.pm_tile(f, head, 7, 32, 46) == bA
                  and md.pm_tile(f, head, 5, 0, 0) is None, "map_data.pm_bytes: a file the existing PMTiles reader (pm_tile) reads back")
        base, ov = md.low_tiles([out / "base-053.pmtiles", out / "base-081.pmtiles"],
                                [out / "overlays-053.pmtiles", out / "overlays-081.pmtiles"])
        check(set(base) == {T(0, 0, 0), z7, T(9, 260, 370)} and base[z7] == bA and base[T(9, 260, 370)] == bB,
              "map_data.low_tiles: base tiles z0-9 only, the first county's tile wins (Protomaps tiles are the same in every extract)")
        k7 = md.mvt_layer_keys(ov.get(z7, b""))
        check(set(ov) == {z7} and k7 == {"dnr": {"name", "ease"}, "mfl": {"access"}}
              and len([1 for f, w, v in md._pbf(ov[z7]) if f == 3 for g, _, _ in md._pbf(v) if g == 2]) == 3,
              f"map_data.low_tiles: land tiles z7-9 merged across counties (features of both), never a parcel layer or z10+; got {k7}")
        dm = tile(layer("dmu", [(1, [0, 0])], ["unit"], ["70"]))
        check([len([1 for g, _, _ in md._pbf(v) if g == 2]) for f, w, v in md._pbf(md.merge_mvt([dm, dm, oB])) if f == 3] == [1, 1, 1],
              "map_data.merge_mvt: an identical feature from several counties (DMU isn't clipped) is kept once")
        check(md.low_ok(ov) and not md.low_ok({z7: oA}) and not md.low_ok({z7: tile(layer("dnr", [(1, [0, 0])], ["owner_txt"], ["X"]))}) and not md.low_ok({T(10, 520, 740): oB})
              and not md.low_ok({z7: tile(layer("dnr", [(1, [0, 0])], ["pid"], ["053A"]))}),
              "map_data.low_ok: refuses a parcel layer, a parcel ID key or a tile above z9")
        ents = [{"fips": "053", "status": "ok", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles", "bbox": bounds},
                {"fips": "081", "status": "restored", "base": "base-081.pmtiles", "overlays": "overlays-081.pmtiles", "bbox": bounds},
                {"fips": "025", "status": "none", "bbox": bounds}]
        with contextlib.redirect_stdout(io.StringIO()) as so:
            low = md.build_low(out, ents)
        lows = sorted(p.name for p in out.glob("low-*"))
        check(low and low["max"] == 9 and lows == sorted([low["base"], low["overlays"]]) and all(md.FILE_RE.fullmatch(n) for n in lows)
              and "053" not in so.getvalue() and "Jackson" not in so.getvalue(),
              f"map_data.build_low: low-base / low-ov files named by their sha256, the manifest's low entry, a counts-only log; got {low} {lows}")
        with open(out / low["overlays"], "rb") as f:
            head = f.read(127)
            check(md.pm_tile(f, head, 7, 32, 46) == ov[z7] and head[100:102] == bytes([7, 9]),
                  "map_data.build_low: the land archive reads back z7-9 with pm_tile")
        with contextlib.redirect_stdout(io.StringIO()):
            check(md.build_low(out, ents) == low, "map_data.build_low: deterministic (same tiles, same file names)")
        ok_m = {"low": low, "files": {low["base"]: {}, low["overlays"]: {}, "base-053.pmtiles": {}}}
        check(md.low_entry_ok(ok_m) and md.low_entry_ok({"low": None, "files": {}}) and md.low_entry_ok({"files": {}})
              and not md.low_entry_ok({"low": None, "files": {low["base"]: {}}})
              and not md.low_entry_ok({"low": {**low, "max": 10}, "files": ok_m["files"]})
              and not md.low_entry_ok({"low": {**low, "x": 1}, "files": ok_m["files"]})
              and not md.low_entry_ok({"low": {**low, "base": "names-053-0123456789ab.json"}, "files": ok_m["files"]}),
              "map_data.low_entry_ok: low is null, or exactly {base, overlays, max <= 9} naming the listed low-* files")
        # guard(): a listed low entry passes, an unlisted low file or an entry that doesn't match its files is refused.
        (out / "base-081.pmtiles").unlink()
        (out / "overlays-081.pmtiles").unlink()
        fl = {p.name: {"bytes": p.stat().st_size, "sha256": "0" * 64} for p in out.iterdir()}
        (out / "ids-053.json").write_text('["053A"]')
        fl["ids-053.json"] = {"bytes": 8, "sha256": "0" * 64}
        c = {"fips": "053", "name": "Jackson", "status": "ok", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles",
             "ids": "ids-053.json", "ids_kind": "all", "names": None, "own": None, "bbox": bounds}
        man = {"version": 2, "built": "x", "base": None, "overlays": None, "own": None, "low": low, "counties": [c], "files": fl}
        md.write_json(out / "manifest.json", man)
        def guarded(m):
            md.write_json(out / "manifest.json", m)
            try:
                md.guard(out, names_ok=False)
                return True
            except md.Fail:
                return False
        check(guarded(man) and not guarded({**man, "low": None}) and not guarded({**man, "low": {**low, "max": "9"}}),
              "map_data.guard: low-zoom files only as the manifest's low entry")
        raw = json.dumps(man).encode()
        check(md.last_good("x/", fetch=lambda u: (raw,))[0]["low"] == low
              and _fails(lambda: md.last_good("x/", fetch=lambda u: (json.dumps({**man, "low": None}).encode(),))),
              "map_data.last_good: accepts a manifest with low-zoom archives (restore() republishes them), refuses one that disagrees")
    import mapdata_s3 as ms
    check("immutable" in ms.rule_for("low-base-0123456789ab.pmtiles")[1] and "immutable" in ms.rule_for("low-ov-0123456789ab.pmtiles")[1]
          and not ms.named("low-ov-0123456789ab.pmtiles")
          and ms.scrub_manifest({"low": {"base": "low-base-0123456789ab.pmtiles"}, "counties": [],
                                 "files": {"low-base-0123456789ab.pmtiles": {}}})[0]["files"] == {"low-base-0123456789ab.pmtiles": {}},
          "mapdata_s3: low-zoom archives are content-hashed (immutable), not owner data, kept by the names-off scrub")
    fin = inspect.getsource(md.finish)
    check("low = build_low(out, entries)" in fin and "no low-zoom archive this run" in fin and '"low": low' in fin
          and fin.index("build_low(out, entries)") < fin.index("guard(out"),
          "map_data.finish: builds the low-zoom archives from out's county files before the manifest; a failure is a warning only")
    # Read model of the QA views (gate3-72: z7.5 at 44.75 N 89.9 W took 198 range reads over 69 county files).
    cos = [dict(v, fips=k) for k, v in md.load_counties()[0].items()]
    m75, m9 = low_view_reads(cos, -89.9, 44.75, 7.5), low_view_reads(cos, -89.9, 44.75, 9.0)
    print(f"SW-Z read model (390x844 phone, all 72 counties): z7.5 {m75['before']} reads / {m75['before_files']} files -> "
          f"{m75['after']} / 2; z9 {m9['before']} / {m9['before_files']} -> {m9['after']} / 2")
    check(m75["after"] * 5 <= m75["before"] and m9["after"] < m9["before"] and m75["after"] <= 12,
          f"SW-Z: the low-zoom archives cut a z7.5 phone view's range reads at least 5x; got {m75} {m9}")
    # The page.
    check("let LOWBAD=0,LOW_MS=6000;" in mp_src and "l.max<PZ" in mp_src and "lo=k!=='own'&&RANGE&&Date.now()-LOWBAD>6e4?lowOf(MAN):null" in mp_src
          and "if(lo&&z<=lo.max)try{let to;" in mp_src and "PACKS.has(c.base));" in mp_src and "LOWBAD=Date.now()}" in mp_src,
          "map page: base / land tiles up to low.max (< PZ, so never parcels) from the low-zoom archives while streaming; "
          "county files otherwise, and after a failed low read")
    if not node:
        return
    a, b = mp_src.index("let MAN=null,DB=null"), mp_src.index("function retile(")
    js = ("let map=null;const PZ=10;const DATA='https://x.test/map/data/';\n" + mp_src[a:b] + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
const L=n=>new Uint8Array([26,3,10,1,97+n]);   // a tile with one empty layer named a / b / c ...
let asked=[],fail=false,hang=false;
globalThis.pmtiles={PMTiles:class{constructor(u){this.u=u}async getZxy(z){asked.push(this.u.split('?')[0].split('/').pop()+'@'+z);if(fail&&/low-/.test(this.u))throw new Error('net');if(hang&&/low-/.test(this.u))return new Promise(()=>{});return {data:(/low-/.test(this.u)?L(0):L(1)).buffer}}}};
MAN={fresh:true,low:{base:'low-base-aaaaaaaaaaaa.pmtiles',overlays:'low-ov-bbbbbbbbbbbb.pmtiles',max:9},
  files:{'low-base-aaaaaaaaaaaa.pmtiles':{sha256:'a'.repeat(64)},'low-ov-bbbbbbbbbbbb.pmtiles':{sha256:'b'.repeat(64)},
    b1:{sha256:'c'.repeat(64)},o1:{sha256:'d'.repeat(64)},b2:{sha256:'e'.repeat(64)},o2:{sha256:'f'.repeat(64)}},
  counties:[{fips:'053',bbox:[-92,43,-89,46],base:'b1',overlays:'o1'},{fips:'081',bbox:[-92,43,-89,46],base:'b2',overlays:'o2'}]};
const xy=(z,lat,lon)=>[Math.floor((lon+180)/360*2**z),Math.floor((1-Math.asinh(Math.tan(lat*Math.PI/180))/Math.PI)/2*2**z)];
const get=async(k,z)=>{const [x,y]=xy(z,44.5,-90.5);return (await wiTile({url:`wi://${k}/${z}/${x}/${y}?g=1`})).data};
(async()=>{RANGE=true;
  asked=[];await get('ov',7);await get('base',9);t('low below z10: one read each, no county file',asked.join()==='low-ov-bbbbbbbbbbbb.pmtiles@7,low-base-aaaaaaaaaaaa.pmtiles@9');
  asked=[];await get('ov',10);t('county files from z10',asked.join()==='o1@10,o2@10');
  asked=[];await get('own',8);t('own never from low',!asked.some(a=>/low-/.test(a)));
  const keep=MAN.low;MAN.low={...keep,max:10};asked=[];await get('ov',10);t('low.max >= PZ refused (parcels only from county files)',asked.join()==='o1@10,o2@10');
  MAN.low=keep;RANGE=false;PACKS.set('o1',new pmtiles.PMTiles('o1'));asked=[];await get('ov',8);t('no streaming: saved county files',asked.join()==='o1@8');PACKS.clear();
  RANGE=true;PACKS.set('b2',new pmtiles.PMTiles('b2'));asked=[];await get('base',8);t('a saved county base tile is read from the device',asked.join()==='b2@8');
  asked=[];await get('ov',8);t('land still from low (a saved county holds only its own land)',asked.join()==='low-ov-bbbbbbbbbbbb.pmtiles@8');PACKS.clear();
  hang=true;LOW_MS=30;asked=[];await get('ov',8);t('slow low read: county files after LOW_MS',asked.join()==='low-ov-bbbbbbbbbbbb.pmtiles@8,o1@8,o2@8'&&LOWBAD>0);hang=false;LOWBAD=0;
  RANGE=true;fail=true;asked=[];const d=await get('ov',8);t('failed low read: county files, then no more low reads',asked.join()==='low-ov-bbbbbbbbbbbb.pmtiles@8,o1@8,o2@8'&&d.length>0&&LOWBAD>0);
  asked=[];await get('base',8);t('LOWBAD holds for a minute',asked.join()==='b1@8');
  LOWBAD=Date.now()-61e3;asked=[];await get('base',8);t('low tried again after a minute',asked.join()==='low-base-aaaaaaaaaaaa.pmtiles@8,b1@8');
  LOWBAD=0;fail=false;MAN.low=null;asked=[];await get('ov',8);t('no low entry: county files',asked.join()==='o1@8,o2@8');
  console.log(JSON.stringify(r));
})().catch(e=>console.log(JSON.stringify(['threw '+e+' '+e.stack])));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "swz.js"
        f.write_text(js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"map page: SW-Z low-zoom router tests failed: {rr.stdout.strip()[:500]} {rr.stderr.strip()[:300]}")


def _fails(fn):
    try:
        fn()
        return False
    except Exception:
        return True


timed(check_sw_lowzoom)


def check_mapdata_s3():
    """H4 + mbC1b: map-data.yml's assemble job publishes the full map data (every county) to S3 through
    tools/mapdata_s3.py, and the county jobs move their fragments through the private build/runs/ prefix; pages.yml job
    map-s3 only reports the publish. Upload / delete plan, kill switch and fail-closed paths on a fake aws CLI. Its own
    function (parallel branches)."""
    import contextlib, io, types
    sys.path.insert(0, str(ROOT / "tools"))
    import mapdata_s3 as ms
    py = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    my = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    j, mjs = jobs_of(py)["map-s3"], jobs_of(my)
    asm, cty = mjs["assemble"], mjs["county"]
    check("needs: map" in j and "permissions: {}" in j and "S3: ${{ needs.map.outputs.s3 }}" in j
          and "secrets." not in j and "aws" not in j and "value: ${{ jobs.assemble.outputs.s3 }}" in my
          and "s3: ${{ steps.s3.outcome }}" in asm and "host: ${{ steps.gate.outputs.ready }}" in asm
          and "HOST: ${{ needs.map.outputs.host }}" in j and "value: ${{ jobs.assemble.outputs.host }}" in my,
          "pages.yml map-s3: only reports the assemble job's S3 publish, no rights or secrets of its own")
    # mbC1b-2 (merger finding on #28): the fragments are swept only after a successful publish, so a re-run can still
    # use the earlier attempt's (map_data.reuse_ok decides which).
    sw = asm.split("name: Delete this run's fragments from the build prefix", 1)[0].rsplit("\n      - ", 1)[-1]
    check("if: always() && steps.gate.outputs.ready == 'true' && steps.s3.outcome == 'success' && steps.map.outputs.map_status == 'ok'" in sw
          and "--sweep-build" in asm.split("name: Delete this run's fragments from the build prefix", 1)[1].split("\n      - ")[0],
          "map-data.yml assemble: the fragment sweep runs only after a successful S3 publish of a fully built run "
          "(map_status ok); otherwise a county re-run needs the other counties' fragments")
    # mbC1b-2 (merger nit on #28): a skipped publish is flagged, not passed silently: red when the host is set up (nothing
    # published, kill switch not run), a warning only when the host secrets aren't set. Run the step's script for real.
    scr = j.split("- run: |\n", 1)[1]
    scr = "\n".join(ln[10:] for ln in scr.splitlines())
    import shutil as _sh
    bash = _sh.which("bash")
    if bash:
        for s3, host, code, word in (("success", "true", 0, ""), ("failure", "true", 1, "::error::"),
                                     ("skipped", "true", 1, "::error::"), ("", "", 1, "::error::"),
                                     ("skipped", "false", 0, "::warning::")):
            with tempfile.TemporaryDirectory() as td:
                r = subprocess.run([bash, "-c", scr], capture_output=True, text=True,
                                   env=dict(os.environ, S3=s3, HOST=host, GITHUB_STEP_SUMMARY=str(Path(td) / "sum")))
            check(r.returncode == code and word in r.stdout,
                  f"pages.yml map-s3: publish {s3 or 'missing'} with host {host or 'unknown'} -> exit {code} {word}: "
                  f"got {r.returncode} {r.stdout.strip()[-80:]}")
    else:
        print("  (bash not available: skipped running the map-s3 step)")
    for jn, jt in (("assemble", asm), ("county", cty)):
        check("id-token: write" in jt and not re.search(r"^\s+environment:", jt, re.M)
              and not re.search(r"^\s+[\w-]+: write", jt.replace("id-token: write", ""), re.M)
              and "role-to-assume: ${{ secrets.MAPDATA_ROLE_ARN }}" in jt and "MAPDATA_ROLE: ${{ secrets.MAPDATA_ROLE_ARN }}" in jt
              and "SITE_BUCKET: ${{ secrets.SITE_BUCKET }}" in jt and jt.count("mask-aws-account-id: true") == jt.count("role-to-assume:"),
              f"map-data.yml {jn}: only id-token: write, no environment: (the map-data role trusts the plain main subject); "
              f"role and bucket from Actions secrets, account ID masked")
    check("SITE_DISTRIBUTION_ID: ${{ secrets.SITE_DISTRIBUTION_ID }}" in asm and "NAMES_LIVE: ${{ vars.NAMES_LIVE }}" in asm
          and "STATUS: ${{ steps.map.outputs.map_status }}" in asm and "vars.SITE" not in py + my and "vars.MAPDATA" not in py + my,
          "map-data.yml assemble: distribution from a secret, NAMES_LIVE from the variable, status from the assemble step")
    steps = re.split(r"\n      - ", asm.split("steps:", 1)[1])
    pub = next((s for s in steps if "id: s3" in s), "")
    gate = next((s for s in steps if "id: gate" in s), "")
    check("ready=false" in gate and "::warning::" in gate
          and all("steps.gate.outputs.ready == 'true'" in s for s in steps if "run: python3 tools/mapdata_s3.py" in s or "uses: aws-actions/" in s)
          and "continue-on-error: true" in pub
          and '--data "$RUNNER_TEMP/mapdata" --status "$STATUS" --names-live "${NAMES_LIVE:-false}"' in pub
          and asm.index("id: s3") < asm.index("--sweep-build") and asm.index("id: map") < asm.index("id: s3")
          and asm.index("--pull-fragments") < asm.index("id: map") and asm.index("id: gate") < asm.index("name: Build")
          and "if: ${{ !cancelled() && steps.gate.outputs.ready == 'true' }}" in pub
          and 'rm -rf "$RUNNER_TEMP/mapdata"' in asm and 'rm -rf "$RUNNER_TEMP/frags"' in asm,
          "map-data.yml assemble: gate first, pull fragments, assemble, publish (continue-on-error; also after a failed "
          "check or the names tripwire, so the kill-switch deletes still run), "
          "sweep the build prefix; every AWS step gated on the secrets; map data deleted at the end")
    check("--push-fragment \"$RUNNER_TEMP/frag\" --fips \"$FIPS\"" in cty and "unset-current-credentials: true" in cty
          and cty.index("Delete the removal list") < cty.index("role-to-assume: ${{ secrets.MAPDATA_ROLE_ARN }}")
          < cty.index("--push-fragment"),
          "map-data.yml county: the removal list is deleted before the map-data role is assumed (dropping the removals keys) "
          "and the fragment uploaded")
    check(all(not re.search(r"aws s3 |--recursive|--content-type|cat |jq ", jt) for jt in (j, asm, cty))
          and "upload-artifact" not in cty + asm,
          "map data goes to S3 only through tools/mapdata_s3.py; no artifacts")
    # mbC1b-2 review: re-runs know which county jobs ran in this attempt (job names via the Actions API, read-only token),
    # the lifecycle rule for build/runs/ is checked, and map-alert names a refused reuse, a failed download, a missing
    # rule and the no-proof status.
    pa = pages_yml[pages_yml.index("\n  map-alert:"):] if "\n  map-alert:" in pages_yml else ""
    check("actions: read" in asm and "actions: read" not in cty and map_yml.count("actions: read") == 1
          and sorted(k for k, j in jobs_of(pages_yml).items() if "actions: read" in j) == ["changes", "map"]   # e48: changes reads past runs
          and pages_yml.count("actions: read") == 2 and "actions: read" in pages_yml.split("\n  map:", 1)[1].split("uses:", 1)[0]
          and "/attempts/$GITHUB_RUN_ATTEMPT/jobs" in asm and "select(.run_attempt ==" in asm
          and '--ran-file "$RUNNER_TEMP/ran.txt"' in asm and asm.index("ran.txt") < asm.index("id: map")
          and "--check-lifecycle" in asm and "id: lifecycle" in asm and "steps.creds.outcome == 'success'" in asm
          and "refused: ${{ steps.map.outputs.refused }}" in asm and "pull: ${{ steps.pull.outcome }}" in asm
          and "lifecycle: ${{ steps.lifecycle.outputs.lifecycle }}" in asm
          and all(f"value: ${{{{ jobs.assemble.outputs.{k} }}}}" in map_yml for k in ("refused", "pull", "lifecycle"))
          and all(x in pa for x in ("REFUSED: ${{ needs.map.outputs.refused }}", "PULL: ${{ needs.map.outputs.pull }}",
                                    "LIFECYCLE: ${{ needs.map.outputs.lifecycle }}", "no-proof)",
                                    "re-run only the latest failing run", '[ "$LIFECYCLE" != "missing" ]',
                                    '[ "${REFUSED:-0}" = "0" ]', '[ "$PULL" != "failure" ]')),
          "map-data.yml / pages.yml (mbC1b-2): this attempt's job list (actions: read only on the map job / assemble), "
          "--ran-file, the lifecycle check, and map-alert cases for no-proof, refused reuse, download failure, the rule")
    sn = asm.split("id: sweepnames", 1)[0].rsplit("\n      - ", 1)[-1] + asm.split("id: sweepnames", 1)[-1].split("\n      - ", 1)[0]
    check("--sweep-names" in sn and "always()" in sn and "steps.creds.outcome == 'success'" in sn
          and "vars.NAMES_LIVE != 'true'" in sn and "steps.s3.outcome != 'success'" in sn
          and "steps.map.outputs.map_status != 'ok'" in sn and "continue-on-error: true" in sn
          and asm.index("id: s3") < asm.index("id: sweepnames") < asm.index("--sweep-build"),
          "map-data.yml (mbC1b-2 review): owner-names fragment files are deleted whenever the full sweep won't run or "
          "names are off (no-proof included), after the publish")
    sn2 = asm.split("id: sweepnames2", 1)[0].rsplit("\n      - ", 1)[-1] + asm.split("id: sweepnames2", 1)[-1].split("\n      - ", 1)[0]
    check("--sweep-names" in sn2 and "always() && steps.gate.outputs.ready == 'true' && steps.sweep.outcome == 'failure'" in sn2 and "continue-on-error: true" in sn2
          and asm.index("--sweep-build") < asm.index("id: sweepnames2"),
          "map-data.yml (IN1 review): a failed full sweep is followed by the names sweep (no .n.tar left behind)")
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        y = wf.read_text(encoding="utf-8")
        if wf.name == "pages.yml":
            check(y.count("MAPDATA_ROLE_ARN") == 2 and "MAPDATA_ROLE_ARN: ${{ secrets.MAPDATA_ROLE_ARN }}" in jobs_of(y)["map"],
                  "pages.yml: the map-data role ARN is only passed to map-data.yml")
        elif wf.name != "map-data.yml":
            check("MAPDATA_ROLE_ARN" not in y, f"{wf.name}: only map-data.yml (from pages.yml) uses the map-data role")
    # Cache headers: manifest no-store; names / own 10-minute edge window; ids short; un-hashed archives revalidate.
    R = ms.rule_for
    check(R("manifest.json") == ("application/json", "no-store")
          and R("names-053-0123456789ab.json")[1] == "public, max-age=0, s-maxage=600"
          and R("own-053.pmtiles") == ("application/octet-stream", "public, max-age=0, s-maxage=600")
          and R("ids-053.json")[1] == "public, max-age=0, s-maxage=300"
          and "immutable" not in R("base-053.pmtiles")[1] and "immutable" not in R("overlays-053.pmtiles")[1]
          and "immutable" in R("base-wi-0123456789ab.pmtiles")[1],
          "mapdata_s3.RULES: manifest no-store, names/own s-maxage 600, ids 300, only content-hashed archives immutable")
    try:
        R("evil.html")
        check(False, "mapdata_s3: an unknown file name must stop the publish")
    except ms.Fail:
        pass
    # plan(): normal publish
    L = {"manifest.json": ("m2", 10), "base-053.pmtiles": ("b1", 5), "overlays-053.pmtiles": ("o2", 6),
         "ids-053.json": ("i2", 3), "names-053-aaaaaaaaaaaa.json": ("n2", 4), "own-053.pmtiles": ("w1", 7)}
    Rm = {"manifest.json": ("m1", 10), "base-053.pmtiles": ("b1", 5), "overlays-053.pmtiles": ("o1", 6),
          "ids-053.json": ("i1", 3), "names-053-bbbbbbbbbbbb.json": ("n1", 4), "own-053.pmtiles": ("w1", 7),
          "base-081.pmtiles": ("x", 1)}
    p = ms.plan(L, Rm, True)
    check(p["upload"] == ["ids-053.json", "names-053-aaaaaaaaaaaa.json", "overlays-053.pmtiles", "manifest.json"]
          and p["delete"] == ["base-081.pmtiles", "names-053-bbbbbbbbbbbb.json"] and not p["scrub"]
          and p["invalidate"] == ["/map/data/base-081.pmtiles", "/map/data/ids-053.json", "/map/data/manifest.json",
                                  "/map/data/names-*", "/map/data/overlays-053.pmtiles"],
          f"mapdata_s3.plan: changed files then manifest last, unlisted (old names, dropped county) deleted + invalidated; got {p}")
    # Kill switch: NAMES_LIVE false -> the manifest lists no names / own -> every one on S3 is deleted and invalidated.
    L2 = {k: v for k, v in L.items() if not k.startswith(("names-", "own-"))}
    p = ms.plan(L2, Rm, False)
    check({"names-053-bbbbbbbbbbbb.json", "own-053.pmtiles"} <= set(p["delete"]) and p["upload"][-1] == "manifest.json"
          and {"/map/data/names-*", "/map/data/own-*", "/map/data/manifest.json"} <= set(p["invalidate"]),
          f"mapdata_s3.plan kill switch: names off deletes every names-* / own-* object and invalidates them; got {p}")
    for bad in (L, {**L2, "own-053.pmtiles": ("w", 1)}):
        try:
            ms.plan(bad, Rm, False)
            check(False, "mapdata_s3.plan: a names / own file while NAMES_LIVE is not true must stop the publish")
        except ms.Fail:
            pass
    # No map data this run (error / none): keep the last good copy; with names off still delete names / own + scrub.
    p = ms.plan(None, Rm, True)
    check(p == {"upload": [], "delete": [], "scrub": False, "invalidate": []},
          f"mapdata_s3.plan: no map data and names live -> S3 untouched (last good kept); got {p}")
    p = ms.plan(None, Rm, False)
    check(p["upload"] == [] and p["delete"] == ["names-053-bbbbbbbbbbbb.json", "own-053.pmtiles"] and p["scrub"]
          and p["invalidate"] == ["/map/data/manifest.json", "/map/data/names-*", "/map/data/own-*"],
          f"mapdata_s3.plan: no map data and names off -> delete only names / own, scrub the manifest; got {p}")
    sm, _ = ms.scrub_manifest({"version": 2, "own": None, "names_api": {"v": 1, "run": "1-1"},
                               "counties": [{"fips": "053", "names": "names-053-bbbbbbbbbbbb.json", "api": 1,
                                             "own": "own-053.pmtiles", "removals": "k", "base": "base-053.pmtiles"}],
                               "files": {"names-053-bbbbbbbbbbbb.json": {}, "own-053.pmtiles": {}, "base-053.pmtiles": {}}})
    check(sm["counties"][0]["names"] is None and sm["counties"][0]["own"] is None and "removals" not in sm["counties"][0]
          and "api" not in sm["counties"][0] and "names_api" not in sm
          and list(sm["files"]) == ["base-053.pmtiles"],
          f"mapdata_s3.scrub_manifest: names / own nulled and dropped, the names API marker and switch removed; got {sm}")
    check(ms.has_marker({"counties": [{"api": 1}]}) and not ms.has_marker({"counties": [{"fips": "053"}]}),
          "mapdata_s3.has_marker (NA7bc): a county's names API marker left on S3 counts as names still on")
    # A fake publish against a fake aws CLI: order, guard re-run, fail-closed deletes, nothing secret in the log.
    with tempfile.TemporaryDirectory() as tmp:
        dd = Path(tmp) / "data"
        dd.mkdir()
        body = {"base-053.pmtiles": b"base", "overlays-053.pmtiles": b"over", "ids-053.json": b'["053A"]'}
        for n, b in body.items():
            (dd / n).write_bytes(b)
        man = {"version": 2, "files": {n: {"bytes": len(b), "sha256": _hl.sha256(b).hexdigest()} for n, b in body.items()},
               "counties": [{"fips": "053", "ids": "ids-053.json", "ids_kind": "all"}]}   # NA7a: an ids file has its county
        (dd / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
        md5 = lambda b: _hl.md5(b).hexdigest()
        listing = {"Contents": [{"Key": "site/map/data/base-053.pmtiles", "ETag": '"%s"' % md5(b"base"), "Size": 4},
                                {"Key": "site/map/data/names-053-bbbbbbbbbbbb.json", "ETag": '"x"', "Size": 9},
                                {"Key": "site/map/data/own-053.pmtiles", "ETag": '"y"', "Size": 9},
                                {"Key": "site/map/data/manifest.json", "ETag": '"z"', "Size": 9}]}
        calls = []
        old_env = os.environ.pop("GITHUB_RUN_ID", None)   # CI sets it; the run-id guard is tested on its own below

        def fake(err=None):
            def run(cmd):
                calls.append(cmd)
                if err and cmd[2] == err:
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (AccessDenied) on wi-site-123456789012 E2SECRETDIST")
                if cmd[2] == "list-objects-v2":
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps(listing), stderr="")
                if cmd[2] == "get-object":
                    Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps({"counties": [{"names": "names-053-bbbbbbbbbbbb.json"}],
                                                         "files": {"names-053-bbbbbbbbbbbb.json": {}}}), encoding="utf-8")
                return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            return run
        key = lambda c: c[c.index("--key") + 1].rsplit("/", 1)[-1] if "--key" in c else ""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ms.publish(str(dd), "names-withheld", False, "wi-site-123456789012", "E2SECRETDIST", run=fake())
        ops = [(c[2], key(c)) for c in calls]
        check(ops == [("list-objects-v2", ""), ("put-object", "ids-053.json"), ("put-object", "overlays-053.pmtiles"),
                      ("put-object", "manifest.json"), ("delete-object", "names-053-bbbbbbbbbbbb.json"),
                      ("delete-object", "own-053.pmtiles"), ("create-invalidation", "")]
              and all(c[c.index("--key") + 1].startswith("site/map/data/") for c in calls if "--key" in c),
              f"mapdata_s3.publish: list, changed files, manifest last, then the kill-switch deletes, one invalidation; got {ops}")
        mput = next(c for c in calls if key(c) == "manifest.json" and c[2] == "put-object")
        check(mput[mput.index("--cache-control") + 1] == "no-store", "mapdata_s3: manifest.json uploaded with no-store")
        check("123456789012" not in out.getvalue() and "E2SECRETDIST" not in out.getvalue() and "bbbbbbbbbbbb" not in out.getvalue(),
              "mapdata_s3: the log never names the bucket, distribution or a file hash")
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(dd), "error", True, "b", "d", run=fake(), api_client=True)   # unset: check_na6 (switch removed)
        check([c[2] for c in calls] == ["list-objects-v2", "get-object"],
              "mapdata_s3: status error + names live -> S3 untouched (last good kept; one read of the live manifest for "
              "the names served check)")
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(Path(tmp) / "missing"), "none", False, "b", "d", run=fake())
        ops = [(c[2], key(c)) for c in calls]
        check(ops == [("list-objects-v2", ""), ("get-object", "manifest.json"), ("put-object", "manifest.json"),
                      ("delete-object", "names-053-bbbbbbbbbbbb.json"), ("delete-object", "own-053.pmtiles"),
                      ("create-invalidation", "")],
              f"mapdata_s3: no map data + names off -> manifest scrubbed, names / own deleted, invalidated; got {ops}")
        calls.clear()
        # guard() failure (a names file while names are off) still removes names / own from S3, then stops.
        (dd / "names-053-cccccccccccc.json").write_bytes(b"{}")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(dd), "ok", False, "b", "d", run=fake())
            check(False, "mapdata_s3: a names file while NAMES_LIVE is not true must stop the publish")
        except ms.Fail:
            check(("delete-object", "names-053-bbbbbbbbbbbb.json") in [(c[2], key(c)) for c in calls]
                  and not any(c[2] == "put-object" and "cccccccccccc" in key(c) for c in calls),
                  "mapdata_s3: a folder that fails guard() uploads nothing and still deletes names / own (names off)")
        (dd / "names-053-cccccccccccc.json").unlink()
        # mbC1b-2: never older over newer. The manifest put carries run=<GITHUB_RUN_ID>; an older run (re-run) that finds a
        # newer run's manifest live publishes nothing (only the kill-switch deletes while names are off) and fails.
        def fake_live(live):
            base = fake()

            def run(cmd):
                if cmd[2] == "head-object":
                    calls.append(cmd)
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps({"Metadata": {"run": live}}), stderr="")
                return base(cmd)
            return run
        try:
            os.environ["GITHUB_RUN_ID"] = "500"
            for live, nl, want_fail, why in (("600", True, True, "a newer run is live (names live)"),
                                             ("600", False, True, "a newer run is live (names off)"),
                                             ("400", True, False, "an older run is live"),
                                             ("500", True, False, "this run's own earlier attempt is live"),
                                             ("", True, False, "no run recorded on the live manifest")):
                calls.clear()
                out = io.StringIO()
                failed = False
                try:
                    with contextlib.redirect_stdout(out):
                        ms.publish(str(dd), "ok", nl, "b", "d", run=fake_live(live))
                except ms.Fail:
                    failed = True
                ops = [(c[2], key(c)) for c in calls]
                puts = [c for c in calls if c[2] == "put-object"]
                if want_fail:
                    check(failed and "Re-run only the latest failing run" in out.getvalue()
                          and not any(key(c) != "manifest.json" for c in puts)
                          and (nl or ("delete-object", "names-053-bbbbbbbbbbbb.json") in ops)
                          and (not nl or not any(c[2] in ("put-object", "delete-object") for c in calls)),
                          f"mapdata_s3.publish: {why} -> nothing published, fails (kill-switch deletes still run); got {ops}")
                else:
                    mp = next((c for c in puts if key(c) == "manifest.json"), [])
                    check(not failed and "run=500" in mp and mp.index("--metadata") > 0,
                          f"mapdata_s3.publish: {why} -> publishes, manifest tagged run=500; got {ops}")
            # A failed read of the live manifest's run id (it's listed, so throttling / 5xx / 403) fails closed: nothing
            # published; with names off the kill-switch deletes still run.
            def fake_headfail():
                base = fake()

                def run(cmd):
                    if cmd[2] == "head-object":
                        calls.append(cmd)
                        return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown)")
                    return base(cmd)
                return run
            for nl in (True, False):
                calls.clear()
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        ms.publish(str(dd), "ok", nl, "b", "d", run=fake_headfail())
                    failed = False
                except ms.Fail as e:
                    failed = "SlowDown" in str(e)
                ops = [(c[2], key(c)) for c in calls]
                check(failed and not any(c[2] == "put-object" and str(dd) in " ".join(c) for c in calls)
                      and (nl or ("delete-object", "names-053-bbbbbbbbbbbb.json") in ops),
                      f"mapdata_s3.publish: a failed read of the live run id fails closed (names {'live' if nl else 'off'}): {ops}")
        finally:
            if old_env is None:
                os.environ.pop("GITHUB_RUN_ID", None)
            else:
                os.environ["GITHUB_RUN_ID"] = old_env
        # The scrub-only manifest put keeps the live manifest's run= metadata (else the older-run guard is skipped after
        # a names-off scrub); a live manifest without run= is published over with a warning.
        def fake_meta(live):
            base = fake()

            def run(cmd):
                r = base(cmd)
                if cmd[2] in ("get-object", "head-object"):
                    r.stdout = json.dumps({"Metadata": {"run": live} if live else {}})
                return r
            return run
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(Path(tmp) / "missing"), "none", False, "b", "d", run=fake_meta("600"))
        mp = next((c for c in calls if c[2] == "put-object" and key(c) == "manifest.json"), [])
        check("run=600" in mp, f"mapdata_s3: the names-off manifest scrub keeps the live run= metadata; got {mp[-3:]}")
        os.environ["GITHUB_RUN_ID"] = "700"
        try:
            out = io.StringIO()
            calls.clear()
            with contextlib.redirect_stdout(out):
                ms.publish(str(dd), "ok", True, "b", "d", run=fake_meta(""))
            check("::warning::" in out.getvalue() and "older-run check" in out.getvalue(),
                  "mapdata_s3: a live manifest without run= metadata is published over with a warning")
        finally:
            os.environ.pop("GITHUB_RUN_ID", None)
            if old_env is not None:
                os.environ["GITHUB_RUN_ID"] = old_env
        # Lifecycle: an enabled rule expiring build/runs/ (<= 7 days) -> ok; none -> missing (the step fails); a refused read
        # -> unverified (warning; the map-data role may lack s3:GetLifecycleConfiguration).
        def lc(rc, out="", err=""):
            return lambda cmd: types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)
        rule = lambda **k: json.dumps({"Rules": [dict({"ID": "build-runs-2-days", "Status": "Enabled",
                                                       "Filter": {"Prefix": "build/runs/"}, "Expiration": {"Days": 2},
                                                   "NoncurrentVersionExpiration": {"NoncurrentDays": 1}}, **k)]})
        for r, want, why in ((lc(0, rule()), "ok", "the build/runs/ rule"),
                             (lc(0, rule(Filter={"Prefix": "build/"})), "ok", "a rule on a parent prefix"),
                             (lc(0, rule(Status="Disabled")), "missing", "a disabled rule"),
                             (lc(0, rule(Filter={"Prefix": "site/"})), "missing", "a rule on another prefix"),
                             (lc(0, rule(Expiration={"Days": 30})), "missing", "a rule that waits 30 days"),
                             (lc(0, rule(NoncurrentVersionExpiration={})), "missing", "no noncurrent-version expiry"),
                             (lc(0, rule(Filter={})), "ok", "a whole-bucket rule"),
                             (lc(0, rule(Filter={"Tag": {"Key": "k", "Value": "v"}})), "missing", "a tag-only rule"),
                             (lc(0, rule(Filter={"And": {"Prefix": "build/runs/", "ObjectSizeGreaterThan": 1000}})),
                              "missing", "a size-filtered rule"),
                             (lc(0, rule(NoncurrentVersionExpiration={"NoncurrentDays": 30})), "missing",
                              "old versions kept 30 days"),
                             (lc(254, err="An error occurred (NoSuchLifecycleConfiguration) when calling"), "missing", "no rules"),
                             (lc(254, err="An error occurred (AccessDenied) when calling"), "unverified", "a refused read")):
            with contextlib.redirect_stdout(io.StringIO()):
                got = ms.check_lifecycle("b", run=r)
            check(got == want, f"mapdata_s3.check_lifecycle: {why} -> {want}; got {got}")
        # mbC1b-2 review (privacy): with names off, every ids file that isn't an all-parcels index goes too (scrub +
        # delete), including one from a manifest written before ids_kind; an all-parcels index stays.
        sm, dr = ms.scrub_manifest({"version": 2, "counties": [
            {"fips": "053", "ids": "ids-053.json", "ids_kind": "named", "names": None},
            {"fips": "081", "ids": "ids-081.json", "ids_kind": "all", "names": None},
            {"fips": "079", "ids": "ids-079.json", "names": None}],
            "files": {"ids-053.json": {}, "ids-081.json": {}, "ids-079.json": {}}})
        check(dr == {"ids-053.json", "ids-079.json"} and list(sm["files"]) == ["ids-081.json"]
              and [c["ids"] for c in sm["counties"]] == [None, "ids-081.json", None],
              f"mapdata_s3.scrub_manifest: names off drops named and pre-ids_kind indexes, keeps all-parcels ones: {dr}")

        def fake_s3(objs, man, err=None):
            def run(cmd):
                calls.append(cmd)
                if err and cmd[2] == err:
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (AccessDenied)")
                if cmd[2] == "list-objects-v2":
                    return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                        {"Contents": [{"Key": k, "ETag": '"e"', "Size": 1} for k in objs]}))
                if cmd[2] == "get-object":
                    Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps(man), encoding="utf-8")
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps({"Metadata": {"run": "42"}}), stderr="")
                return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            return run
        legacy = {"version": 2, "counties": [{"fips": "053", "ids": "ids-053.json", "names": None, "base": "base-053.pmtiles"}],
                  "files": {"ids-053.json": {}, "base-053.pmtiles": {}}}
        objs = ["site/map/data/manifest.json", "site/map/data/ids-053.json", "site/map/data/base-053.pmtiles"]
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake_s3(objs, legacy))
        ops = [(c[2], key(c)) for c in calls]
        inv = next((c for c in calls if c[2] == "create-invalidation"), [])
        check(("delete-object", "ids-053.json") in ops and ("put-object", "manifest.json") in ops
              and ("delete-object", "manifest.json") not in ops and "/map/data/ids-053.json" in " ".join(inv)
              and "run=42" in next(c for c in calls if c[2] == "put-object"),
              f"mapdata_s3: names off, no map data, a pre-ids_kind names index live -> scrubbed and deleted: {ops}")
        allm = {"version": 2, "counties": [{"fips": "053", "ids": "ids-053.json", "ids_kind": "all", "names": None}],
                "files": {"ids-053.json": {}}}
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake_s3(objs, allm))
        check([c[2] for c in calls] == ["list-objects-v2", "get-object"],
              f"mapdata_s3: names off, nothing owner-derived live -> manifest left alone: {[c[2] for c in calls]}")
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(dd), "ok", False, "b", "d", run=fake_s3(objs, legacy, err="put-object"))
            check(False, "mapdata_s3: a failed upload must stop the publish")
        except ms.Fail:
            check(("delete-object", "ids-053.json") in [(c[2], key(c)) for c in calls],
                  "mapdata_s3: a failed upload with names off still deletes the live names index")
        # Names sweep: owner-derived fragment files of this run's attempts and older runs (old layout: fragment.json
        # first, in a batch of its own, so the fragment is never reused half; IN1 layout: a names-marked .n.tar whole);
        # names-free fragments and later runs untouched.
        R = "build/runs/"
        objs = [R + "500-1/053/fragment.json", R + "500-1/053/names.json", R + "500-1/053/own.pmtiles",
                R + "500-1/053/base-053.pmtiles", R + "500-1/053/ids.json", R + "500-1/081/fragment.json",
                R + "500-1/081/base-081.pmtiles", R + "500-1/081/ids.json",
                R + "499-2/053/names.json", R + "600-1/053/fragment.json", R + "600-1/053/names.json",
                R + "500-2/055.n.tar", R + "500-2/057.tar", R + "498-1/059.n.tar", R + "600-1/055.n.tar"]
        batches = []
        inner = fake_s3(objs, {})

        def sweep_run(cmd):
            if cmd[2] == "delete-objects":
                batches.append([o["Key"] for o in json.loads(Path(cmd[cmd.index("--delete") + 1][len("file://"):])
                                                             .read_text(encoding="utf-8"))["Objects"]])
            return inner(cmd)
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.sweep_names("b", "500-2", run=sweep_run)
        dels = batches
        check(not any(c[2] == "delete-object" for c in calls)
              and dels == [[R + "500-1/053/fragment.json"],
                           [R + "498-1/059.n.tar", R + "500-2/055.n.tar", R + "499-2/053/names.json",
                            R + "500-1/053/names.json", R + "500-1/053/own.pmtiles", R + "500-1/053/ids.json"]],
              f"older, never a later run's: {dels}")
        # Code review: manifest unreadable during the names-off fallback -> every ids file goes too.
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.kill_fallback({"ids-053.json": ("e", 1), "ids-081.json": ("e", 1), "names-053-aaaaaaaaaaaa.json": ("e", 1),
                                  "base-053.pmtiles": ("e", 1), "manifest.json": ("e", 1)}, "b", fake_s3([], {}, err="get-object"))
        except ms.Fail:
            pass
        dels = sorted(key(c) for c in calls if c[2] == "delete-object")
        check(dels == ["ids-053.json", "ids-081.json", "names-053-aaaaaaaaaaaa.json"],
              f"mapdata_s3.kill_fallback: an unreadable manifest -> every ids file deleted with the names files: {dels}")
        # A live manifest that isn't valid JSON: the names-off publish still runs the kill switch, then stops cleanly.
        def fake_bad(objs):
            base = fake_s3(objs, {})

            def run(cmd):
                r = base(cmd)
                if cmd[2] == "get-object":
                    Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text("{not json", encoding="utf-8")
                return r
            return run
        objs = ["site/map/data/manifest.json", "site/map/data/ids-053.json", "site/map/data/names-053-aaaaaaaaaaaa.json"]
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake_bad(objs))
            failed = False
        except ms.Fail:
            failed = True
        dels = sorted(key(c) for c in calls if c[2] == "delete-object")
        check(failed and dels == ["ids-053.json", "names-053-aaaaaaaaaaaa.json"],
              f"mapdata_s3: a malformed live manifest with names off still deletes names and ids files, then fails: {dels}")
        # Invalidation: never more than 15 paths per call.
        many = {"version": 2, "counties": [{"fips": f"{k:03d}", "ids": f"ids-{k:03d}.json", "names": None}
                                           for k in range(1, 40, 2)],
                "files": {f"ids-{k:03d}.json": {} for k in range(1, 40, 2)}}
        objs = ["site/map/data/manifest.json"] + [f"site/map/data/ids-{k:03d}.json" for k in range(1, 40, 2)]
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake_s3(objs, many))
        inv = json.loads(next(c for c in calls if c[2] == "create-invalidation")[-1])
        check(inv["Paths"]["Quantity"] <= 15 and inv["Paths"]["Quantity"] == len(inv["Paths"]["Items"]),
              f"mapdata_s3: at most 15 invalidation paths per call (else a wildcard): {inv['Paths']['Quantity']}")
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(dd), "ok", False, "wi-site-123456789012", "E2SECRETDIST", run=fake(err="put-object"))
            check(False, "mapdata_s3: a failed upload must stop the publish")
        except ms.Fail as e:
            check("123456789012" not in str(e) and "AccessDenied" in str(e)
                  and [key(c) for c in calls if c[2] == "delete-object"] == ["names-053-bbbbbbbbbbbb.json", "own-053.pmtiles"]
                  and all("manifest.json" not in c[-1] for c in calls if c[2] == "create-invalidation") and not any(c[2] == "put-object" and key(c) == "manifest.json" and str(dd) in " ".join(c) for c in calls),
                  "mapdata_s3: a failed upload stops before the manifest, reports only the error code, still deletes names / own")
        (dd / "ids-053.json").write_bytes(b'["053B"]')   # valid (S46 gate) but not the manifest's bytes
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(dd), "ok", True, "b", "d", run=fake())
            check(False, "mapdata_s3: a file that doesn't match its manifest entry must stop the publish")
        except ms.Fail:
            pass


def check_site_deploy():
    """H2 (S3 + CloudFront hosting): site.yml, tools/site_deploy.py, src/404.html and the response-header values.
    Its own function so parallel branches rebase cleanly."""
    import contextlib, io, types
    sys.path.insert(0, str(ROOT / "tools"))
    import site_deploy as sd
    wfd = ROOT / ".github" / "workflows"
    sy = (wfd / "site.yml").read_text(encoding="utf-8")
    sj = jobs_of(sy)
    check(set(sj) == {"build", "deploy"} and "\n  push:\n    branches: [main]" in sy and "workflow_dispatch:" in sy
          and "schedule:" not in sy and "pull_request" not in sy,
          "site.yml: jobs build + deploy, on push to main and by hand only")
    check("secrets." not in sj["build"] and "id-token" not in sj["build"] and "aws-actions/" not in sj["build"]
          and "python build.py" in sj["build"] and "python tools/check.py" in sj["build"],
          "site.yml: build runs build.py + check.py with no secrets or AWS rights")
    check("--exclude=./map/data" in sj["build"], "site.yml: the site artifact never carries dist/map/data")
    d = sj["deploy"]
    check("needs: build" in d and "id-token: write" in d and not re.search(r"^\s+environment:", d, re.M)
          and not re.search(r"^\s+[\w-]+: write", d.replace("id-token: write", ""), re.M),
          "site.yml: deploy needs build, has only id-token: write and no environment: (OIDC subject is plain main)")
    check("role-to-assume: ${{ secrets.SITE_DEPLOY_ROLE_ARN }}" in d and "mask-aws-account-id: true" in d
          and "ROLE: ${{ secrets.SITE_DEPLOY_ROLE_ARN }}" in d and "SITE_BUCKET: ${{ secrets.SITE_BUCKET }}" in d
          and "SITE_DISTRIBUTION_ID: ${{ secrets.SITE_DISTRIBUTION_ID }}" in d and "vars.SITE" not in sy,
          "site.yml: role, bucket and distribution come from Actions secrets (account ID masked)")
    # Until the SITE_* secrets exist, the deploy skips green with a notice: every step after the gate is gated.
    steps = re.split(r"\n      - ", d.split("steps:", 1)[1])[1:]
    check(steps and "id: gate" in steps[0] and "::notice::" in steps[0] and "ready=false" in steps[0]
          and all(st.startswith("if: steps.gate.outputs.ready == 'true'") for st in steps[1:]),
          "site.yml: deploy skips (green, ::notice::) while the SITE_* secrets are missing; every later step is gated")
    check("python3 tools/site_deploy.py" in d and not re.search(r"aws s3 (sync|rm|cp|mv)|--recursive|--content-type", sy),
          "site.yml: uploads only through tools/site_deploy.py (one content-type table; no sync / rm / recursive)")
    for wf in wfd.glob("*.yml"):
        if wf.name != "site.yml":
            check("SITE_DEPLOY_ROLE_ARN" not in wf.read_text(encoding="utf-8"), f"{wf.name}: only site.yml uses the site deploy role")
    src = (ROOT / "tools" / "site_deploy.py").read_text(encoding="utf-8")
    check(src.count('"delete-object"') == 1 and not re.search(r"list-objects|\"rm\"|\"sync\"|delete-objects|--recursive", src),
          "site_deploy.py: deletes one known path at a time (never lists the bucket, never a recursive delete)")
    # One content-type / cache table covers every dist/ file; the critical ones are exact.
    dist = ROOT / "dist"
    files = sd.local_files(dist)
    for p in files:
        try:
            sd.rule_for(p)
        except sd.Fail:
            check(False, f"site_deploy.py: no content-type rule for dist/{p}")
    want = {".well-known/assetlinks.json": ("application/json", "public, max-age=300"),
            "index.html": ("text/html; charset=utf-8", sd.HTML_CC), "map/index.html": ("text/html; charset=utf-8", sd.HTML_CC),
            "privacy.html": ("text/html; charset=utf-8", sd.HTML_CC), "404.html": ("text/html; charset=utf-8", sd.HTML_CC),
            "sw.js": ("text/javascript; charset=utf-8", "no-cache"),
            "manifest.webmanifest": ("application/manifest+json", "public, max-age=300"),
            "robots.txt": ("text/plain; charset=utf-8", "public, max-age=300"), "sitemap.xml": ("application/xml", "public, max-age=300"),
            "icons/og.png": ("image/png", "public, max-age=86400"),
            "map/vendor/maplibre-gl.js": ("text/javascript; charset=utf-8", "public, max-age=86400"),
            "map/vendor/glyphs/noto-regular/0-255.pbf": ("application/x-protobuf", "public, max-age=86400")}
    for p, v in want.items():
        check(p in files and sd.rule_for(p) == v, f"site_deploy.py: {p} must be {v}")
    try:
        sd.rule_for("x/unknown.bin")
        check(False, "site_deploy.py: an unknown file type must stop the deploy, not be guessed")
    except sd.Fail:
        pass
    # plan(): sha256 diff; map/data never uploaded or deleted, even if an old state lists it; pages and sw.js last.
    up, gone = sd.plan({"a.png": "1", "index.html": "2", "sw.js": "3", "icons/b.png": "9", "map/data/manifest.json": "4"},
                       {"a.png": "1", "index.html": "0", "old.html": "5", "map/data/names-053-x.json": "6", "map/data/x": "7"})
    check(up == ["icons/b.png", "sw.js", "index.html"] and gone == ["old.html"],
          f"site_deploy.plan: changed/new uploaded (pages last), removed deleted, map/data untouched; got {up} / {gone}")
    check(sd.invalidation_paths(["index.html", "map/index.html", "icons/a.png", "icons/b.png", "map/vendor/x.js", "sw.js",
                                 ".well-known/assetlinks.json", "map/data/manifest.json"])
          == ["/", "/.well-known/assetlinks.json", "/icons/*", "/index.html", "/map/", "/map/index.html", "/map/vendor/*", "/sw.js"]
          and sd.invalidation_paths([]) == [],
          "site_deploy.invalidation_paths: changed pages (+ their / URL), wildcards only for icons/ and map/vendor/, never map/data")
    # A fake deploy against a fake aws CLI: puts and deletes only site/ keys outside map/data, invalidates once,
    # writes the state last, and logs no bucket / distribution / AWS error text.
    with tempfile.TemporaryDirectory() as tmp:
        dd = Path(tmp) / "dist"
        for p, body in (("index.html", "<p>new"), ("sw.js", "x"), ("icons/a.png", "png"), ("map/data/names-053-ab.json", "{}"),
                        ("map/data/manifest.json", "{}")):
            (dd / p).parent.mkdir(parents=True, exist_ok=True)
            (dd / p).write_text(body, encoding="utf-8")
        h = lambda t: __import__("hashlib").sha256(t.encode()).hexdigest()
        state = {"index.html": h("<p>old"), "sw.js": h("x"), "icons/a.png": h("png"), "gone.html": "0",
                 "map/data/names-053-old.json": "0"}
        calls = []

        def fake(state_out, err=None):
            def run(cmd):
                calls.append(cmd)
                if cmd[1:3] == ["s3api", "get-object"]:
                    if state_out is None:
                        return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (AccessDenied) when calling GetObject on wi-site-123456789012")
                    Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps({"version": 1, "files": state_out}), encoding="utf-8")
                if err and cmd[2] == err:
                    return types.SimpleNamespace(returncode=254, stdout="", stderr=f"An error occurred (AccessDenied) on wi-site-123456789012 E2SECRETDIST")
                return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            return run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sd.deploy(dd, "wi-site-123456789012", "E2SECRETDIST", run=fake(state))
        keys = [c[c.index("--key") + 1] for c in calls if "--key" in c]
        ops = [c[2] for c in calls]
        check(ops == ["get-object", "put-object", "delete-object", "create-invalidation", "put-object"]
              and keys == [sd.STATE_KEY, "site/index.html", "site/gone.html", sd.STATE_KEY]
              and not any("map/data" in k for k in keys),
              f"site_deploy: fake deploy should get state, put index.html, delete gone.html, invalidate, write state; got {ops} {keys}")
        inv = json.loads(calls[3][calls[3].index("--invalidation-batch") + 1])
        check(inv["Paths"]["Items"] == ["/", "/gone.html", "/index.html"], f"site_deploy: invalidation paths {inv['Paths']['Items']}")
        check("123456789012" not in out.getvalue() and "E2SECRETDIST" not in out.getvalue(),
              "site_deploy: the log never names the bucket or distribution")
        calls.clear()
        local = sd.local_files(dd)
        with contextlib.redirect_stdout(io.StringIO()):
            sd.deploy(dd, "b", "d", run=fake(local))
        check([c[2] for c in calls] == ["get-object"], "site_deploy: nothing changed -> no upload, invalidation or state write")
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            sd.deploy(dd, "b", "d", run=fake(None))
        check("delete-object" not in [c[2] for c in calls] and [c[2] for c in calls].count("put-object") == 4,
              "site_deploy: first deploy (no state) uploads every file but map/data, deletes nothing, writes the state")
        calls.clear()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                sd.deploy(dd, "wi-site-123456789012", "E2SECRETDIST", run=fake(state, err="create-invalidation"))
            check(False, "site_deploy: a failed AWS call must stop the deploy")
        except sd.Fail as e:
            check("123456789012" not in str(e) and "E2SECRETDIST" not in str(e) and "AccessDenied" in str(e),
                  "site_deploy: AWS failures report only the error code")
            check(calls[-1][2] == "create-invalidation", "site_deploy: a failed invalidation leaves the old state (next run redoes it)")
    # Response headers (the wi-site-headers policy must send exactly sd.SECURITY_HEADERS; print with --print-headers).
    csp = sd.CSP
    dirs = {x.split()[0]: x.split()[1:] for x in csp.split("; ")}
    hosts = {re.sub(r"^https://", "", t) for v in dirs.values() for t in v if t.startswith("https://")}
    check(hosts - {"wishootinghours.com"} <= sd.THIRD_PARTY and sd.THIRD_PARTY == {"fonts.googleapis.com", "fonts.gstatic.com",
          "gc.zgo.at", "wishootinghours.goatcounter.com"},
          f"CSP: the only third-party hosts are Google Fonts and GoatCounter, got {sorted(hosts)}")
    check(dirs.get("default-src") == ["'self'"] and dirs.get("frame-ancestors") == ["'none'"] and dirs.get("object-src") == ["'none'"]
          and dirs.get("form-action") == ["'none'"] and dirs.get("base-uri") == ["'self'"] and "'unsafe-eval'" not in csp
          and not re.search(r"(^|\s)(\*|https:|http:)(\s|;|$)", csp) and "https://gc.zgo.at" in dirs["script-src"]
          and "https://fonts.googleapis.com" in dirs["style-src"] and dirs.get("font-src") == ["https://fonts.gstatic.com"]
          and {"https://wishootinghours.goatcounter.com", "https://fonts.googleapis.com", "https://fonts.gstatic.com"} <= set(dirs["connect-src"])
          and "blob:" in dirs.get("worker-src", []),
          "CSP: default-src 'self', no wildcard / scheme sources or eval, GoatCounter script + beacon, Fonts css + files "
          "(+ connect-src for sw.js), blob: workers for MapLibre, frame-ancestors / object-src / form-action 'none'")
    H = sd.SECURITY_HEADERS
    check(H.get("Strict-Transport-Security", "").startswith("max-age=31536000") and H.get("X-Content-Type-Options") == "nosniff"
          and H.get("X-Frame-Options") == "DENY" and "geolocation=(self)" in H.get("Permissions-Policy", "")
          and H.get("Cross-Origin-Opener-Policy") == "same-origin" and "Cross-Origin-Embedder-Policy" not in H
          and H.get("Content-Security-Policy") == csp,
          "security headers: HSTS, nosniff, DENY, geolocation=(self), COOP same-origin, no COEP (GoatCounter), the CSP")
    # Every outside host a built page loads from (scripts, styles, fonts, fetches) is in the CSP; plain links don't count.
    for page in ("index.html", "map/index.html", "privacy.html", "404.html"):
        t = (dist / page).read_text(encoding="utf-8")
        t = re.sub(r'<script type="application/ld\+json">.*?</script>', "", t, flags=re.S)
        t = re.sub(r"<a\b[^>]*>|<meta\b[^>]*>|<link rel=\"canonical\"[^>]*>", "", t)
        t = re.sub(r"href=\\?\"https://[^\"]*\"", "", t)  # links built in script strings
        t = t.replace("const APPSTORE='https://apps.apple.com/", "")  # a link target (navigation isn't limited by the CSP)
        used = set(re.findall(r"https?://([\w.-]+)", t)) - {"www.w3.org"}
        check(used <= hosts, f"CSP: dist/{page} loads from hosts the CSP doesn't allow: {sorted(used - hosts)}")
    # 404 page: served for every missing path, so absolute links; brand; no outside requests; not in the sitemap.
    nf = (ROOT / "src" / "404.html").read_text(encoding="utf-8")
    check("404.html" in build.STATIC and 'href="/"' in nf and "Page not found" in nf and "WI Shooting Hours" in nf
          and "WI Hours" not in nf and not re.search(r"https?://", nf) and 'content="noindex"' in nf
          and 'href="icons/' not in nf and "404" not in (ROOT / "src" / "sitemap.xml").read_text(encoding="utf-8"),
          "404.html: in STATIC, brand, link home with absolute paths, noindex, no outside requests, not in the sitemap")


timed(check_site_deploy)
timed(check_mapdata_s3)


def check_h5_cutover():
    """H5 DNS cutover: the privacy page names the real host (CloudFront, request logs off), not GitHub Pages,
    and sw.js drops the copies cached from GitHub Pages (CACHE wi-v5+)."""
    pv = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")
    check("GitHub Pages" not in pv and "Amazon CloudFront" in pv and "We don’t turn on request or firewall logs" in pv
          and "send no analytics" in pv and "load no third-party fonts" in pv,
          "privacy.html: hosted by Amazon CloudFront with request logs off (no GitHub Pages wording); apps send no analytics")
    cv = re.search(r"const CACHE = 'wi-v(\d+)'", (ROOT / "src" / "sw.js").read_text(encoding="utf-8"))
    check(bool(cv) and int(cv.group(1)) >= 5, "sw.js: CACHE bumped to wi-v5+ for the move to CloudFront")


timed(check_h5_cutover)



def run_blocks(text):
    """Every run: script in a workflow file (block scalars and one-liners), for bash -n."""
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        m = re.match(r"^(\s*)(- )?run: (.*)$", lines[i])
        if m:
            ind, rest = len(m.group(1)) + len(m.group(2) or ""), m.group(3).strip()   # the run key's own column
            if rest in ("|", "|-", ">", ">-"):
                body, i = [], i + 1
                while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
                    body.append(lines[i])
                    i += 1
                import textwrap   # YAML strips the block's common indentation (heredoc terminators need it)
                txt = textwrap.dedent("\n".join(body))
                out.append(" ".join(txt.split("\n")) if rest.startswith(">") else txt)
                continue
            out.append(rest)
        i += 1
    return out


def run_bash(bash, script, env=None):
    """Run a workflow script the way GitHub does (bash --noprofile --norc -eo pipefail <file>). From a file, not -c:
    Git for Windows' bash.exe launcher cuts a long -c argument (~8 KB), which broke the map-alert tests locally."""
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "step.sh"
        f.write_text(script, encoding="utf-8", newline="\n")
        return subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", str(f)], env=env, capture_output=True,
                              text=True)


def check_workflow_bash():
    """PR #29 merger review: a quoting slip in map-alert made bash exit 127, so the 'Map data build failing' issue never
    opened. Every workflow run: block must parse (bash -n), and map-alert's script must run for each status with a
    fake gh. Skipped without bash."""
    bash = shutil.which("bash")
    if not bash:
        print("workflow bash checks skipped (no bash)")
        return
    wf = ROOT / ".github" / "workflows"
    bad, empty, todo = [], [], []
    for f in sorted(wf.glob("*.yml")):
        txt = f.read_text(encoding="utf-8")
        blocks = run_blocks(txt)
        if len(blocks) != len(re.findall(r"^\s*(?:- )?run: ", txt, re.M)):
            empty.append(f"{f.name}: {len(blocks)} blocks read")
        for k, b in enumerate(blocks):
            if not b.strip():
                empty.append(f"{f.name} run block {k + 1}")
            todo.append((f"{f.name} run block {k + 1}", b))
    n = len(todo)
    rcs = par_map(lambda t: subprocess.run([bash, "-n"], input=t[1], capture_output=True, text=True).returncode, todo)
    bad = [w for (w, _), rc in zip(todo, rcs) if rc]
    check(not bad and not empty and n >= 40,
          f"workflows: every run: block is read whole and parses with bash -n ({n} blocks): {bad} {empty}")
    pages = (wf / "pages.yml").read_text(encoding="utf-8")
    alert = pages[pages.index("\n  map-alert:"):]
    script = run_blocks(alert)[0]
    stub = ('gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then echo ""; fi; return 0; }\n')
    base = {"GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1",
            "GH_TOKEN": "x", "SIMULATED": "", "MAPJOB": "success", "SWEEP": "success", "S3": "success", "PULL": "success",
            "LIFECYCLE": "ok", "REFUSED": "", "STATUS": "ok", "CWD": "fresh"}
    cases = [("ok", {}, "close-or-ok"), ("restored", {"STATUS": "restored"}, "republished"),
             ("names-withheld", {"STATUS": "names-withheld"}, "fail-closed"), ("no-proof", {"STATUS": "no-proof"}, "re-run"),
             ("partial (MAP-UNBLOCK)", {"STATUS": "partial"}, "every other county was published"),
             ("partial + names withheld", {"STATUS": "partial", "CSTAT": "none names-withheld"}, "ALSO names-withheld"),
             ("partial: no ALSO none", {"STATUS": "partial", "CSTAT": "none names-withheld"}, "!ALSO none"),
             ("restored + names withheld (MAP-UNBLOCK-2)", {"STATUS": "restored", "CSTAT": "restored names-withheld"},
              "ALSO names-withheld"),
             ("partial + restored-no-names + names withheld",
              {"STATUS": "partial", "CSTAT": "none restored-no-names names-withheld"}, "ALSO restored-no-names"),
             ("none, no copy", {"STATUS": "none"}, "there was no last good copy"),
             ("none, copy unread (MAP-UNBLOCK-2)", {"STATUS": "none", "NONEWHY": "unread"}, "couldn't be read"),
             ("error", {"STATUS": "", "MAPJOB": "failure"}, "crashed"),
             ("S3 failure", {"S3": "failure"}, "Publishing it to S3"),
             ("refused + lifecycle missing", {"STATUS": "restored", "REFUSED": "2", "LIFECYCLE": "missing"}, "restore the rule"),
             # S46 / S46b: the live ids gate. A step that ran but wrote no ids_gate (e.g. SITE_BUCKET unset) is a failure;
             # a skipped or never-reached step (no publish this run; creds failures alert on their own) is not.
             ("ids gate ok", {"IDSGATE": "ok", "IDSSTEP": "success"}, "close-or-ok"),
             ("ids gate failed", {"IDSGATE": "failed", "IDSSTEP": "failure"}, "LIVE IDS GATE FAILED"),
             ("ids gate unread", {"IDSGATE": "unread", "IDSSTEP": "failure"}, "couldn't read the live map manifest"),
             ("ids gate silent (S46b)", {"IDSGATE": "", "IDSSTEP": "failure"}, "LIVE IDS GATE GAVE NO RESULT"),
             ("ids gate silent, exit 0 (S46b)", {"IDSGATE": "", "IDSSTEP": "success"}, "LIVE IDS GATE GAVE NO RESULT"),
             ("ids gate unknown word", {"IDSGATE": "maybe", "IDSSTEP": "success"}, "UNKNOWN RESULT"),
             ("ids gate skipped", {"IDSGATE": "", "IDSSTEP": "skipped"}, "close-or-ok"),
             ("ids gate never reached", {"IDSGATE": "", "IDSSTEP": ""}, "close-or-ok"),
             # IN2: the CWD station layer's status (never blocks the map; some states keep the issue open).
             ("cwd fresh", {"CWD": "fresh"}, "close-or-ok"), ("cwd kept", {"CWD": "kept"}, "close-or-ok"),
             ("cwd off season", {"CWD": "none-offseason"}, "close-or-ok"), ("cwd skipped", {"CWD": "skipped"}, "close-or-ok"),
             ("cwd kept 5+ days", {"CWD": "kept-stale"}, "5+ days old"), ("cwd drops", {"CWD": "fresh-drops"}, "unknown type"),
             ("cwd none-failed", {"CWD": "none-failed"}, "no CWD station layer"), ("cwd none-error", {"CWD": "none-error"}, "error building"),
             ("cwd kept-error", {"CWD": "kept-error"}, "keeps the last good list"),
             ("cwd missing with data", {"CWD": "", "STATUS": "ok"}, "no cwd_status"),
             ("cwd missing after a crash", {"CWD": "", "STATUS": "", "MAPJOB": "failure"}, "!no cwd_status"),
             ("cwd missing, status none", {"CWD": "", "STATUS": "none"}, "!no cwd_status"),
             ("cwd unknown word", {"CWD": "maybe"}, "unknown cwd_status")]
    with tempfile.TemporaryDirectory() as tmp:
        def one(c):
            name, env, _ = c
            own = Path(tempfile.mkdtemp(dir=tmp))   # each case its own log and step files (never the job's own)
            log = own / "gh.log"
            for f in ("out", "sum"):
                (own / f).write_text("", encoding="utf-8")
            e = {**os.environ, **base, **env, "LOG": str(log), "GITHUB_OUTPUT": str(own / "out"),
                 "GITHUB_STEP_SUMMARY": str(own / "sum")}
            r = run_bash(bash, stub + script, e)   # the flags GitHub runs run: steps with
            return r, log.read_text(encoding="utf-8") if log.exists() else ""
        for (name, env, want), (r, got) in zip(cases, par_map(one, cases)):
            if want.startswith("!"):
                ok = r.returncode == 0 and "GH issue create" in got and want[1:].lower() not in got.lower()
            elif want == "close-or-ok":
                ok = r.returncode == 0 and "map data: ok" in r.stdout and "issue create" not in got
            else:
                ok = r.returncode == 0 and "GH issue create" in got and want.lower() in got.lower()
            check(ok, f"pages.yml map-alert runs for status case '{name}' (exit {r.returncode}): {r.stderr[-200:]}")


# Card e48: what makes a push rebuild the map data. Every file the map build reads or runs to make map data, so a change
# to any of them must rebuild.
E48_MAP_INPUTS = {".github/workflows/pages.yml", ".github/workflows/map-data.yml", "tools/map_data.py",
                  "tools/mapdata_s3.py", "tools/names_publish.py",
                  "data/map-counties.json", "data/wi-counties.json", "data/wi-tribal.json",
                  "data/api-contract-names-v1.json"}
# NA12: the assemble job runs these only as the repo-wide site check (pr-check already ran it on the PR); they change no
# map byte, so a push touching only them skips the map build (an open "Map data build failing" issue still builds).
E48_SITE_ONLY = {"tools/check.py", "build.py", "requirements.txt"}


def check_e48_map_paths():
    """Card e48: pages.yml builds the map on a push only when needed: owner-name files the variables say must go are
    still on the live map (the S3 kill switch runs only in a map build), the map alert issue is open (retry), or a map
    input changed since the newest run whose map assemble + map-s3 succeeded. Manual and weekly runs always build, and
    anything unclear builds. names-off / names-off-alert never depend on it; a skipped map skips map-s3 / map-alert
    (nothing red, the issue left alone). Runs the changes job's script against a scratch git repo with a fake gh / curl
    when bash and git are available."""
    ch, mp = pj["changes"], pj["map"]
    head = ch.split("steps:", 1)[0]
    m = re.search(r"cat <<'MAP_INPUTS'\n(.*?)\n\s*MAP_INPUTS\n", ch, re.S)
    listed = {ln.strip() for ln in m.group(1).splitlines() if ln.strip()} if m else set()
    check(listed == E48_MAP_INPUTS,
          f"e48: pages.yml changes job lists exactly the map inputs (missing {sorted(E48_MAP_INPUTS - listed)}, "
          f"extra {sorted(listed - E48_MAP_INPUTS)})")
    check(not (listed & E48_SITE_ONLY) and not (E48_MAP_INPUTS & E48_SITE_ONLY)
          and all(f in (ROOT / ".github/workflows/map-data.yml").read_text(encoding="utf-8") for f in ("build.py", "tools/check.py")),
          "NA12: build.py / tools/check.py / requirements.txt aren't map inputs (the assemble job still runs them as the site check)")
    check(re.findall(r"^      ([a-z-]+): (\w+)", head, re.M) == [("contents", "read"), ("actions", "read"), ("issues", "read")]
          and "secrets." not in ch and "needs:" not in head and "id-token" not in ch and "persist-credentials: false" in ch
          and "if: github.event_name == 'push'" in ch and "GH_TOKEN: ${{ github.token }}" in ch
          and "NAMES_LIVE: ${{ vars.NAMES_LIVE }}" in ch and "NAMES_API_CLIENT: ${{ vars.NAMES_API_CLIENT }}" in ch
          and "build: ${{ steps.diff.outputs.build }}" in head,
          "e48: changes job: read-only (contents, actions, issues), no secrets or needs, checkout only on a push")
    check(re.search(r"^    needs: changes$", mp, re.M)
          and "if: ${{ !cancelled() && needs.changes.outputs.build != 'false' }}" in mp
          and "needs:" not in pj["names-off"] and "if: vars.NAMES_LIVE != 'true'" in pj["names-off"]
          and re.search(r"^    needs: names-off$", pj["names-off-alert"], re.M) and "changes" not in pj["names-off-alert"]
          and "changes" not in pj["names-off"].split("steps:", 1)[0],
          "e48: map needs changes and builds unless it said false (a failed changes job builds); names-off and "
          "names-off-alert stay independent of it")
    bash, git = shutil.which("bash"), shutil.which("git")
    if not (bash and git):
        print("e48 changes-script test skipped (no bash or git)")
        return
    script = run_blocks(ch)[0]
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}   # never the real repo (hooks)
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "r"
        repo.mkdir()
        genv = {**clean_env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

        def g(*a):
            return subprocess.run([git, "-C", str(repo), "-c", "commit.gpgsign=false", *a], capture_output=True,
                                  text=True, env=genv, check=True).stdout.strip()

        n = [0]

        def commit(*paths, rm=()):
            n[0] += 1
            for p in paths:
                f = repo / p
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(f"{p} {n[0]}\n", encoding="utf-8")
            for p in rm:
                (repo / p).unlink()
            g("add", "-A")
            g("commit", "-q", "-m", "c")
            return g("rev-parse", "HEAD")

        g("init", "-q")
        c0 = commit("src/template.html", "tools/map_data.py", "data/wi-counties.json", "build.py")
        c1 = commit("src/template.html", "dist/index.html")                       # hours-only
        c2 = commit("tools/map_data.py")                                           # map input
        c3 = commit("src/map.html", "data/season-dates.json")                      # hours-only again
        c4 = commit(rm=("data/wi-counties.json",))                                 # a map input deleted
        c5 = commit("build.py")
        c6 = commit("tools/check.py", "requirements.txt")                         # NA12: site check only
        c7 = commit("tools/check.py", "tools/mapdata_s3.py")                      # site check + a map input
        # Fake gh / curl, and python3 = this interpreter (Windows' python3 can be a store stub).
        stub = (f'python3() {{ "{Path(sys.executable).as_posix()}" "$@"; }}\n'
                'curl() { [ -n "$MANIFEST" ] || return 22; printf "%s" "$MANIFEST"; }\n'
                'gh() {\n'
                '  case "$1 $2" in\n'
                '    "issue list") [ "$ISSUE" != fail ] || return 1; echo "$ISSUE" ;;\n'
                '    api\\ */workflows/*) [ "$RUNS" != fail ] || return 1; printf "%s\\n" "$RUNS" ;;\n'
                # OKRUNS: assemble + map-s3 + "map data ok" succeeded (3); any other run: assemble + map-s3 only (2),
                # like a restored / names-withheld / no-proof run or a drill.
                '    api\\ */jobs*) id=${2#*/runs/}; id=${id%%/*}; case " $OKRUNS " in *" $id "*) echo 3 ;; *) echo 2 ;; esac ;;\n'
                '    *) return 1 ;;\n'
                '  esac\n'
                '}\n')

        def man(top=None, **c):
            return json.dumps({"version": 2, **(top or {}), "counties": [{"fips": "053", "base": "b", "overlays": "o", **c}]})
        clean_m = man(ids="i", ids_kind="all", names=None, own=None)
        named_m = man(ids="i", ids_kind="named", names="n.json", own="o.pmtiles")
        oldids_m = man(ids="i", names=None, own=None)   # a manifest from before ids_kind: its index counts as named
        api_m = man({"names_api": {"v": 1, "run": "1-1"}}, ids="i", ids_kind="named", names="n.json", own="o.pmtiles")

        import datetime as _dt

        def ago(days):
            return (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def run(event, after, runs, ok="9", issue="0", **env):
            own = Path(tempfile.mkdtemp(dir=td))   # dx-v: cases run in parallel, each with its own output files
            out, summ = own / "out", own / "sum"
            for f in (out, summ):
                f.write_text("", encoding="utf-8")
            if runs != "fail":   # "id sha" lines get a created_at of an hour ago
                runs = "\n".join(ln if len(ln.split()) > 2 else f"{ln} {ago(1 / 24)}" for ln in runs.splitlines())
            r = run_bash(bash, stub + f'cd "{repo.as_posix()}"\n' + script,
                         {**clean_env, "NAMES_LIVE": "true", "NAMES_API_CLIENT": "true", "MANIFEST": clean_m,
                          "GITHUB_EVENT_NAME": event, "GITHUB_SHA": after, "RUNS": runs, "OKRUNS": ok, "ISSUE": issue,
                          "GITHUB_RUN_ID": "100", "GITHUB_REPOSITORY": "o/r",
                          "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summ), **env})
            return r.returncode, re.findall(r"^build=(\w+)$", out.read_text(encoding="utf-8"), re.M), r.stdout + r.stderr
        P = "push"
        cases = [("manual", dict(event="workflow_dispatch", after=c1, runs="fail"), "true"),
                 ("weekly", dict(event="schedule", after=c1, runs="fail"), "true"),
                 ("hours-only push", dict(event=P, after=c1, runs=f"9 {c0}"), "false"),
                 ("map input push", dict(event=P, after=c2, runs=f"9 {c1}"), "true"),
                 ("two commits, one map input", dict(event=P, after=c2, runs=f"9 {c0}"), "true"),
                 ("later hours-only push", dict(event=P, after=c3, runs=f"9 {c2}"), "false"),
                 ("map input deleted", dict(event=P, after=c4, runs=f"9 {c3}"), "true"),
                 ("NA12: build.py only", dict(event=P, after=c5, runs=f"9 {c4}"), "false"),
                 ("NA12: check.py + requirements.txt only", dict(event=P, after=c6, runs=f"9 {c5}"), "false"),
                 ("NA12: check.py + a map input", dict(event=P, after=c7, runs=f"9 {c6}"), "true"),
                 ("NA12: check.py only, alert issue open: retry", dict(event=P, after=c6, runs=f"9 {c5}", issue="1"), "true"),
                 ("NA12: check.py only, manual run", dict(event="workflow_dispatch", after=c6, runs="fail"), "true"),
                 ("newer map build cancelled / failed: diff from the last one that published",
                  dict(event=P, after=c3, runs=f"11 {c2}\n10 {c0}", ok="10"), "true"),
                 ("the newest run that published is the base", dict(event=P, after=c3, runs=f"11 {c2}\n10 {c0}", ok="11 10"), "false"),
                 ("this run is never its own base", dict(event=P, after=c3, runs=f"100 {c2}\n10 {c1}", ok="100 10"), "true"),
                 ("no run that published", dict(event=P, after=c1, runs=f"9 {c0}", ok=""), "true"),
                 ("run list unreadable", dict(event=P, after=c1, runs="fail"), "true"),
                 ("base commit unknown (force-push)", dict(event=P, after=c1, runs="9 " + "1234567" * 5 + "12345"), "true"),
                 ("map alert issue open: retry", dict(event=P, after=c1, runs=f"9 {c0}", issue="1"), "true"),
                 ("map alert issue unreadable", dict(event=P, after=c1, runs=f"9 {c0}", issue="fail"), "true"),
                 ("names off, names files still live: kill switch",
                  dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST=named_m), "true"),
                 ("names off, old-style names index still live",
                  dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST=oldids_m), "true"),
                 ("names off, manifest unreadable", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST=""), "true"),
                 # NA7af: a names index (ids not of every parcel) builds whatever the variables say; so does an
                 # unreadable manifest, now read on every push.
                 ("names live, a names index still live",
                  dict(event=P, after=c1, runs=f"9 {c0}", MANIFEST=man(ids="i", ids_kind="named", names="n.json", own="o.pmtiles")), "true"),
                 ("names live, old-style (kind-less) index still live", dict(event=P, after=c1, runs=f"9 {c0}", MANIFEST=oldids_m), "true"),
                 ("names live, an unknown ids kind", dict(event=P, after=c1, runs=f"9 {c0}", MANIFEST=man(ids="i", ids_kind="some")), "true"),
                 ("names live, v1 manifest with a kind-less index", dict(event=P, after=c1, runs=f"9 {c0}",
                                                                       MANIFEST='{"version": 1, "base": "b", "ids": "i"}'), "true"),
                 ("names live, manifest unreadable", dict(event=P, after=c1, runs=f"9 {c0}", MANIFEST=""), "true"),
                 ("names live, names API markers with an all-parcels index", dict(event=P, after=c1, runs=f"9 {c0}",
                  MANIFEST=man(ids="i", ids_kind="all", api=1, own="o.pmtiles")), "false"),
                 # NA7bc: names only via the names API: a names file left on the live map builds whatever the variables say.
                 ("names live, a names file still live", dict(event=P, after=c1, runs=f"9 {c0}",
                  MANIFEST=man(ids="i", ids_kind="all", names="n.json", own="o.pmtiles")), "true"),
                 ("names off, a names API marker still live", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false",
                  MANIFEST=man(ids="i", ids_kind="all", api=1)), "true"),
                 ("names off, map clean", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST=clean_m), "false"),
                 ("API client off, names_api still live",
                  dict(event=P, after=c1, runs=f"9 {c0}", NAMES_API_CLIENT="", MANIFEST=api_m), "true"),
                 ("API client off, names API markers allowed",
                  dict(event=P, after=c1, runs=f"9 {c0}", NAMES_API_CLIENT="", MANIFEST=man(ids="i", ids_kind="all", api=1, own="o.pmtiles")), "false"),
                 # Review fixes (PR #51): a run without "map data ok" (restored, names-withheld, no-proof, a drill) is
                 # never the base; a base older than 6 days builds; JSON that isn't a manifest is unreadable.
                 ("restored / withheld run (no 'map data ok') isn't the base",
                  dict(event=P, after=c3, runs=f"11 {c2}\n10 {c1}", ok="10"), "true"),
                 ("base 5 days old", dict(event=P, after=c1, runs=f"9 {c0} {ago(5)}"), "false"),
                 ("base 7 days old: backs up a missed weekly run", dict(event=P, after=c1, runs=f"9 {c0} {ago(7)}"), "true"),
                 ("base date unreadable", dict(event=P, after=c1, runs=f"9 {c0} not-a-date"), "true"),
                 ("names off, JSON that isn't a manifest",
                  dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST='{"hello": 1}'), "true"),
                 ("names off, a JSON list", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false", MANIFEST="[]"), "true"),
                 ("names off, counties not a list", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false",
                                                         MANIFEST='{"version": 2, "counties": {"053": {}}}'), "true"),
                 ("names off, clean v1 manifest", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false",
                                                       MANIFEST='{"version": 1, "base": "b", "names": null, "own": null}'), "false"),
                 ("names off, v1 manifest with names", dict(event=P, after=c1, runs=f"9 {c0}", NAMES_LIVE="false",
                                                            MANIFEST='{"version": 1, "base": "b", "names": "n.json"}'), "true")]
        for (name, kw, want), (code, got, log) in zip(cases, par_map(lambda c: run(**c[1]), cases)):
            check(code == 0 and got == [want], f"e48: changes job, {name}: build={want} (got exit {code}, {got}) {log[-300:]}")
        code, got, log = run(event=P, after=c1, runs="9 " + "1234567" * 5 + "12345")
        check(got == ["true"] and re.search(r"git diff exit [1-9]\d*: \S", log),
              f"e48: a failed compare logs git diff's exit code and first error line: {log[-200:]}")
        # map-alert's "map data ok" step: its output only for a fresh, fully published build, never a drill.
        alert = run_blocks(pj["map-alert"])[0]
        stub_gh = 'gh() { if [ "$1 $2" = "issue list" ]; then echo ""; fi; return 0; }\n'
        base_env = {"GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1",
                    "GH_TOKEN": "x", "SIMULATED": "", "MAPJOB": "success", "SWEEP": "success", "S3": "success",
                    "PULL": "success", "LIFECYCLE": "ok", "REFUSED": "", "STATUS": "ok", "CWD": "fresh"}
        def alert_run(env):
            own = Path(tempfile.mkdtemp(dir=td))
            out, summ = own / "alert-out", own / "alert-sum"
            for f in (out, summ):
                f.write_text("", encoding="utf-8")
            r = run_bash(bash, stub_gh + alert, {**clean_env, **base_env, **env, "GITHUB_OUTPUT": str(out),
                                                 "GITHUB_STEP_SUMMARY": str(summ)})
            return r.returncode, "ok=true" in out.read_text(encoding="utf-8")
        acases = (("ok", {}, True), ("manual run, no drill", {"SIMULATED": "none"}, True),
                  ("restored", {"STATUS": "restored"}, False), ("names-withheld", {"STATUS": "names-withheld"}, False),
                  ("no-proof", {"STATUS": "no-proof"}, False), ("S3 failed", {"S3": "failure"}, False),
                  ("drill", {"SIMULATED": "source"}, False))
        for (name, env, want), (rc, got) in zip(acases, par_map(lambda c: alert_run(c[1]), acases)):
            check(rc == 0 and got is want, f"e48: map-alert marks 'map data ok'={want} for {name} (exit {rc})")
    ok_step = pj["map-alert"].split("- name: map data ok", 1)[-1]
    check("- name: map data ok\n        if: steps.alert.outputs.ok == 'true'\n" in pj["map-alert"] and "id: alert" in pj["map-alert"]
          and '.name == "map data ok" and .conclusion == "success"' in ch and '[ "$ok" = "3" ]' in ch
          and "--search" not in ch and "--limit 200" in ch and "per_page=100" in ch and "6 * 86400" in ch
          and "\n      - " not in ok_step,
          "e48: the changes job's base needs assemble + map-s3 + map-alert's 'map data ok' step (the last step of "
          "map-alert); the issue check lists open issues (no search index); 100 runs; 6-day cutoff")


def check_h8_support():
    """H8 step 1: public pages never send people to GitHub (the repo goes private). Feedback goes to the support
    address by a plain mailto (subject only, no body / user data), a 44 px footer link; privacy.html names both
    support@ and removals@; the map page keeps removals@ as its only address."""
    mt = "mailto:support@wishootinghours.com?subject=WI%20Shooting%20Hours%20feedback"
    pages = {p: (ROOT / "src" / p).read_text(encoding="utf-8")
             for p in ("template.html", "privacy.html", "404.html", "map.html", "seo.json", "sw.js", "manifest.webmanifest")}
    for p, t in pages.items():
        check("github.com" not in t.lower() and "github.io" not in t.lower(), f"src/{p}: no GitHub links on public pages (H8)")
    # Static pages: the only mailto is the support link (subject only, no body). The map's JS-built removal
    # mailto is checked near REMOVAL_EMAIL above.
    for p in ("template.html", "privacy.html", "404.html"):
        for m in re.findall(r'href="(mailto:[^"]*)"', pages[p]):
            check(m == mt, f"src/{p}: the only static mailto is the support link, subject only (H8)")
        check("'mailto:" not in pages[p] and "`mailto:" not in pages[p], f"src/{p}: no script-built mailto (H8)")
    tp, pv = pages["template.html"], pages["privacy.html"]
    check(f'<p class="fine flinks"><a href="privacy.html">Privacy</a> · Suggest a feature or report a problem: '
          f'<a href="{mt}">support@wishootinghours.com</a></p>' in tp
          and ".flinks a{display:inline-flex;align-items:center;min-height:44px}" in tp,
          "home footer: Privacy + support mailto on their own line, 44 px tap targets (H8)")
    check(f'<a href="{mt}">support@wishootinghours.com</a>' in pv and "removals@wishootinghours.com" in pv,
          "privacy.html: support questions go to support@, name removals to removals@ (H8)")
    check("support@" not in pages["map.html"], "map page: removals@ stays its only email address (H8)")


timed(check_h8_support)


# Card TL1 (R&D 2026-12-05 tribal land): trust land is federal (X1) or exempt (X4) on the tax roll, and merged as federal
# public land it read "United States". The boundaries (data/wi-tribal.json from tools/make_tribal.py, Census TIGER/Line
# 2024 AIANNH) plus the tax-roll class make it tribal land: the build keeps it out of public shapes / labels (parcel_list ->
# class "tribal"), and the page shows the tribal land card, owner "Tribal or trust land", no public label on it.
# QA repro points (lat, lon, nation, kind): inside points of each live county's areas, and spots outside every area.
TL1_IN = [(44.396, -90.731, "Ho-Chunk Nation", "t"),          # Jackson, east of Black River Falls
          (44.043, -90.517, "Ho-Chunk Nation", "t"),          # Monroe
          (44.036, -90.425, "Ho-Chunk Nation", "r"),          # Monroe (Ho-Chunk "reservation" rows)
          (45.987, -89.873, "Lac du Flambeau", "r"),          # Vilas
          (43.042, -87.954, "Forest County Potawatomi", "t"),  # Milwaukee, Menomonee Valley
          (46.536, -90.676, "Bad River", "r"),                # Ashland
          (46.893, -90.778, "Red Cliff", "r"),                # Bayfield
          (45.491, -88.989, "Sokaogon Chippewa (Mole Lake)", "r"),   # Forest
          (45.456, -88.650, "Forest County Potawatomi", "t"),  # Forest
          (45.861, -91.338, "Lac Courte Oreilles", "r"),      # Sawyer
          (44.875, -88.632, "Menominee", "r")]                # Menominee: Keshena (LAST3)
TL1_OUT = [(44.2947, -90.8515), (43.0747, -89.3842), (43.9847, -90.5040), (45.9172, -89.2443), (46.5925, -90.8838),
           (43.0389, -87.9065), (46.7867, -92.1005)]   # Black River Falls, Madison, Tomah, Eagle River, Ashland, Milwaukee, Superior
TL1_NATIONS = {"Bad River", "Forest County Potawatomi", "Ho-Chunk Nation", "Lac Courte Oreilles", "Lac du Flambeau",
               "Menominee", "Oneida Nation", "Red Cliff", "St. Croix Chippewa", "Sokaogon Chippewa (Mole Lake)",
               "Stockbridge-Munsee", "Lac Vieux Desert", "Fond du Lac Band", "Mille Lacs Band"}
TL1_CARD = "Tribal rules apply. Non-members need the tribe's permission to hunt here."
TL1_HOURS = "Hours shown are the state's; tribal hours may differ."


def check_tl1():
    import make_tribal
    raw = (ROOT / "data" / "wi-tribal.json").read_text(encoding="utf-8")
    d = json.loads(raw)
    areas = d.get("areas")
    ok = isinstance(areas, list) and len(areas) >= 10
    for a in areas or []:
        ok = ok and isinstance(a, list) and len(a) == 3 and a[0] in TL1_NATIONS and a[1] in ("r", "t") and a[2]
        for r in (a[2] if ok else []):
            # integers, first point absolute, deltas summing to zero (closed), at least a triangle
            ok = ok and all(isinstance(v, int) for v in r) and len(r) >= 8 and len(r) % 2 == 0 \
                and sum(r[2::2]) == 0 and sum(r[3::2]) == 0 and -9300000 < r[0] < -8600000 and 4240000 < r[1] < 4720000
    check(ok, "TL1: data/wi-tribal.json is [nation, r|t, closed delta rings] with known nation names, inside Wisconsin")
    check(make_tribal.SOURCE_SHA256 in d.get("source", "") and make_tribal.SOURCE_URL in d.get("source", "")
          and re.fullmatch(r"[0-9a-f]{64}", make_tribal.SOURCE_SHA256) and len(raw) < 80_000,
          "TL1: wi-tribal.json names the pinned TIGER file (URL + sha256) and stays under 80 KB (inlined in the map page)")
    check("__TRIBAL__" not in (ROOT / "dist" / "map" / "index.html").read_text(encoding="utf-8")
          and "const TRIBAL=__TRIBAL__;" in mp_src and "__TRIBAL__" not in (ROOT / "dist" / "index.html").read_text(encoding="utf-8"),
          "TL1: build.py inlines the tribal boundaries into the map page only")
    A = map_data.tribal_areas()
    bad = [(la, lo, n) for la, lo, n, _ in TL1_IN if map_data.tribal_at(lo, la, A) != n]
    bad += [(la, lo) for la, lo in TL1_OUT if map_data.tribal_at(lo, la, A)]
    check(not bad, f"TL1: tribal_at on the QA points (inside each live county's tribal land, outside elsewhere): {bad}")
    # Build side: parcel_list gives a federal / exempt parcel (or a TRIBAL placeholder) inside tribal land the class
    # "tribal": never in a public merge group, never owner-merged, no label point; state land there, federal land outside,
    # and a water placeholder inside keep their class.
    def sq(la, lo, h=0.001):
        return {"type": "Polygon", "coordinates": [[[lo - h, la - h], [lo + h, la - h], [lo + h, la + h], [lo - h, la + h], [lo - h, la - h]]]}
    la, lo = TL1_IN[0][:2]
    feats = [("053000000101", "fed", sq(la, lo)), ("053000000102", "exempt", sq(la + .0005, lo)),
             ("053000000103", "state", sq(la, lo + .0005)), ("053TRIBAL", None, sq(la - .0005, lo)),
             ("053WATER", "exempt", sq(la, lo - .0005)), ("053000000104", "fed", sq(44.2947, -90.8515)),
             ("053000000105", "fed", sq(44.2947, -90.8505)), ("053000000106", None, sq(la + .0008, lo + .0008)),
             ("053000000107", "fed", {"type": "MultiPolygon", "coordinates": [sq(la, lo + .0012)["coordinates"]]})]
    with tempfile.TemporaryDirectory() as tmp:
        pf = Path(tmp) / "parcel.geojsonl"
        pf.write_text("".join(json.dumps({"type": "Feature", "properties": {"pid": p, "cls": c}, "geometry": g}) + "\n"
                              for p, c, g in feats), encoding="utf-8")
        tally = {}
        pl = map_data.parcel_list(pf, tally)
        check([c for _, c in pl] == ["tribal", "exempt", "state", "tribal", "exempt", "fed", "fed", None, "tribal"]
              and tally == {"Ho-Chunk Nation": 3},
              f"TL1 / TL2: parcel_list marks federal / TRIBAL parcels inside tribal land only, exempt only in a wholly "
              f"tribal reservation ({[c for _, c in pl]}, {tally})")
        check([c for _, c in map_data.parcel_list(pf, None, [])] == [c for _, c, _ in feats],
              "TL1: parcel_list without boundaries keeps the tax-roll classes")
    # TL2 (QA 2026-12-05): Menominee's "999" forest parcel (no county code, no class) and its exempt parcels are tribal
    # land; the Keshena TIGER hole (M2) is filled, so a federal or exempt parcel there is too; a federal parcel in another
    # reservation's hole (Lac Courte Oreilles) is tribal land, an exempt one there isn't; a "999" ID outside tribal land is
    # a placeholder: never merged, no public key, not in the ids index; Oneida's exempt parcels stay exempt.
    check(map_data.no_fips("999") and map_data.no_fips(" 999 ") and map_data.no_fips("998000") and not map_data.no_fips("078TRIBAL")
          and not map_data.no_fips("053000000101") and not map_data.no_fips("FAKE01") and not map_data.no_fips("")
          and map_data.placeholder_id("999") and map_data.placeholder_id("053WATER") and not map_data.placeholder_id("053000000101"),
          "TL2: no_fips / placeholder_id: an ID whose 3-digit start isn't a Wisconsin county code is a placeholder")
    TL2_HOLE = (45.86715, -91.40259)   # a hole in the Lac Courte Oreilles reservation (TIGER)
    check(map_data.tribal_at(TL2_HOLE[1], TL2_HOLE[0], A) == "" and map_data.tribal_at(TL2_HOLE[1], TL2_HOLE[0], A, True) == "Lac Courte Oreilles"
          and map_data.tribal_at(-88.6337, 44.8683, A) == "Menominee"
          and [len(a[2]) for a in A if a[0] == "Menominee" and a[1] == "r"] == [1] and "Menominee" in make_tribal.FILL_HOLES,
          "TL2: Menominee's reservation has no holes (Keshena hole tap is inside); other reservations keep theirs, "
          "ignored only with outer=True")
    with tempfile.TemporaryDirectory() as tmp:
        pf = Path(tmp) / "parcel.geojsonl"
        hl, ho = TL2_HOLE
        tf = [("999", None, sq(45.014, -88.631, .01)), ("078000000201", "exempt", sq(44.95, -88.75)),
              ("078000000202", "fed", sq(44.8683, -88.6337, .0002)), ("078000000203", None, sq(44.95, -88.74)),
              ("113000000301", "fed", sq(hl, ho, .0002)), ("113000000302", "exempt", sq(hl, ho + .0004, .0001)),
              ("009000000401", "exempt", sq(44.48943, -88.15115, .0002)), ("009000000402", "fed", sq(44.47869, -88.10153, .0002)),
              ("999", "county", sq(43.0747, -89.3842)), ("998000", None, sq(43.08, -89.38))]
        pf.write_text("".join(json.dumps({"type": "Feature", "properties": {"pid": p, "cls": c}, "geometry": g}) + "\n"
                              for p, c, g in tf), encoding="utf-8")
        tt = {}
        tl = map_data.parcel_list(pf, tt)
        tg, tst = map_data.ownership_groups(tl, {p: ["SOME OWNER"] for p, _, _ in tf}, set(), "078")
        check([c for _, c in tl] == ["tribal", "tribal", "tribal", None, "tribal", "exempt", "exempt", "tribal", "county", None]
              and tt == {"Menominee": 3, "Lac Courte Oreilles": 1, "Oneida Nation": 1},
              f"TL2: '999' / exempt / Keshena-hole parcels in Menominee and a federal parcel in a reservation hole are tribal "
              f"land; an exempt one in the hole and Oneida's exempt parcels aren't ({[c for _, c in tl]}, {tt})")
        merged = {i for m, ix in tg if m is not False for i in ix}
        check(not ({0, 8, 9} & merged) and map_data.public_key("999", "county", "999") is None
              and map_data.merge_block("999", None, {"999": ["X"]}, set()) == "placeholder"
              and map_data.merge_block("998000", None, {"998000": ["X"]}, set()) == "placeholder",
              "TL2: an ID without a county code is never owner-merged or publicly merged")
        try:
            map_data.verify_ownership([(True, [8, 9])] + [(False, [i]) for i in range(8)], tl,
                                      [("999", ["SOME OWNER"]), ("998000", ["SOME OWNER"])], "MENOMINEE", {"parcels": []}, "078")
            v4 = False
        except map_data.Fail:
            v4 = True
        check(v4, "TL2: verify_ownership refuses an ID without a county code in an owner merge group")
    # Exempt counts only in Menominee's reservation, not its off-reservation trust land; the build ranks hits like the page.
    mt_areas = [a for a in A if a[0] == "Menominee" and a[1] == "t"]
    tp = map_data.inside_point({"type": "Polygon", "coordinates": [mt_areas[0][2][0]]}) if mt_areas else None
    check(tp and map_data.tribal_hit(tp[0], tp[1], A)[:2] == ("Menominee", "t")
          and map_data.tribal_nation("078000000999", "exempt", sq(tp[1], tp[0], .00001), A) == ""
          and map_data.tribal_nation("078000000999", "fed", sq(tp[1], tp[0], .00001), A) == "Menominee",
          "TL2: an exempt parcel on Menominee's off-reservation trust land isn't tribal land (a federal one is)")
    # No owner name is ever planned or accepted for an ID without a county code (no removal is offered for it).
    nrows = [("999", ["SOME OWNER"]), ("078000000201", ["A B"])]
    nn, _ = map_data.plan(nrows, "Menominee", {"version": 1, "parcels": []}, True)
    good = map_data.names_bytes(nn)
    bad = map_data.names_bytes({"999": ["SOME OWNER"], "078000000201": ["A B"]})
    try:
        map_data.verify_names(bad, nrows, "Menominee", {"version": 1, "parcels": []})
        vb = False
    except map_data.Fail:
        vb = True
    check(set(nn) == {"078000000201"} and map_data.verify_names(good, nrows, "Menominee", {"version": 1, "parcels": []})["names"] == 1 and vb,
          "TL2: plan() never names an ID without a county code and verify_names refuses a names file that does")
    bsrc = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    check('r["ids"], r["ids_kind"] = sorted({sid for sid, _ in rows if sid and not no_fips(sid)}), "all"' in bsrc
          and "labelable = {k for k in expect if k in cls and not placeholder_id(k)" in bsrc,
          "TL2: the ids index and the names API labels leave out IDs without a county code")
    with tempfile.TemporaryDirectory() as tmp:   # LAST3: Menominee's TRIBAL placeholder parcels (federal class) at Keshena
        pf = Path(tmp) / "parcel.geojsonl"
        mf = [("078TRIBAL", "fed", sq(44.875, -88.632)), ("078TRIBAL", "fed", sq(44.95, -88.70)), ("078TRIBAL", None, sq(44.9, -88.6))]
        pf.write_text("".join(json.dumps({"type": "Feature", "properties": {"pid": p, "cls": c}, "geometry": g}) + "\n"
                              for p, c, g in mf), encoding="utf-8")
        mt = {}
        ml = map_data.parcel_list(pf, mt)
        mg, _ = map_data.ownership_groups(ml, {"078TRIBAL": ["UNITED STATES"]}, set(), "078")
        check([c for _, c in ml] == ["tribal"] * 3 and mt == {"Menominee": 3}
              and not [m for m, _ in mg if m in (True, "public")] and all(map_data.public_key(*x, "078") is None for x in ml),
              f"LAST3: Menominee's TRIBAL placeholder parcels are tribal land, in no public or owner merge group "
              f"(no 'United States' shape or label): {[c for _, c in ml]} {mt}")
    names = {"053000000106": ["DOE JANE"], "053000000101": ["UNITED STATES"], "053000000102": ["HO CHUNK NATION"]}
    groups, st = map_data.ownership_groups(pl, names, set(), "053")
    pubs = [sorted(pl[i][0] for i in ix) for m, ix in groups if m == "public"]
    owners = [ix for m, ix in groups if m is True]
    trib = {i for i, (_, c) in enumerate(pl) if c == "tribal"}
    check(pubs == [["053000000103"], ["053000000104", "053000000105"]] and all(not (set(ix) & trib) for ix in owners)
          and all(map_data.public_key(*pl[i], "053") is None for i in trib),
          f"TL1: tribal parcels are in no public merge group (no 'United States' shape or label) and never owner-merged ({pubs})")
    rows = [(p, n) for p, n in names.items()]
    try:
        map_data.verify_ownership(groups, pl, rows, "JACKSON", {"parcels": []}, "053")
        v = True
    except map_data.Fail:
        v = False
    bad_groups = [(True, [0, 7])] + [(False, [i]) for i in range(len(pl)) if i not in (0, 7)]
    try:
        map_data.verify_ownership(bad_groups, pl, rows + [("053000000106", ["UNITED STATES"])], "JACKSON", {"parcels": []}, "053")
        v2 = False
    except map_data.Fail:
        v2 = True
    pub_bad = [("public", [0, 5, 6])] + [(False, [i]) for i in range(len(pl)) if i not in (0, 5, 6)]
    try:
        map_data.verify_ownership(pub_bad, pl, rows, "JACKSON", {"parcels": []}, "053")
        v3 = False
    except map_data.Fail:
        v3 = True
    check(v and v2 and v3, "TL1: verify_ownership passes the grouping and refuses a tribal parcel in an owner or public group")
    src = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    b = src[src.index("def build_county("):]
    check('"tribal" in PUBLIC_CLS' not in src and '"tribal"}' in src[src.index("PUBLIC_CLS = "):src.index("PUBLIC_MERGE = ")]
          and '"tribal"' not in src[src.index("PUBLIC_MERGE = "):src.index("PUBLIC_MERGE = ") + 60]
          and "parcel_list(parcel, tally)" in b and 'print(f"tribal land{label}: ' in b
          and b.index("parcel_list(parcel, tally)") < b.index("dnr_layers(cfg, cache)"),
          "TL1: 'tribal' is a public class that never merges; every county build logs its tribal parcel count (counts only)")
    # Page wiring.
    _lh = mp_src[mp_src.index("function landHtml(lat,lng){"):mp_src.index("let landTok=0;")]
    check("trl=!!parcel&&tribalLand(ta,cls,parcel.pid,by('fed').length>0)" in _lh and "if(trl)L.unshift(tribalCard(ta.n));" in _lh
          and "own=ownerHtml(pid,cls,trl)" in _lh and "if(!trl&&ta&&ta.k==='r'&&!ta.h)" in _lh
          and "resCard(ta.n,cls==='exempt'?'exempt':true)" in _lh and "if(!L.length&&parcel&&pk&&!trl&&!(pk==='nocode'&&publicOwner(cls)))" in _lh
          and _lh.index("if(trl)L.unshift") < _lh.index("if(!L.length&&parcel){const tr=")
          and "pub(q.c,q.f,x,y)" in mp_src and "function pubLabel(c,f,x,y){" in mp_src,
          "TL1: the tap panel puts the tribal land card first (no federal layer hit), the tribal owner line, the "
          "reservation note, and public labels check the boundaries")
    if not node:
        return
    js = ("const PZ=10,TAXZ=15,OWNZ=13;\nlet OWN='own',OWNF=new Set(['053']),DB=null;const meets=()=>false;\n"
          "let MAN={counties:[{fips:'053',name:'Jackson',api:1}]};\n"
          + mp_src[mp_src.index("const esc="):mp_src.index("\n", mp_src.index("const esc="))] + "\n"
          + re.search(r"const apiOn=[^\n]*", mp_src).group(0) + "\n"
          + "const TRIBAL=" + json.dumps(areas, separators=(",", ":")) + ";\n"
          + mp_src[mp_src.index("let TRB=null;"):mp_src.index("return hit}") + len("return hit}")] + "\n"
          + mp_src[mp_src.index("const REMOVAL_EMAIL="):mp_src.index("// DNR managed land codes")] + "\n"
          + mp_src[mp_src.index("const warnTxt="):mp_src.index("\n", mp_src.index("const warnTxt="))] + "\n"
          + mp_src[mp_src.index("const card="):mp_src.index("\n", mp_src.index("const card="))] + "\n"
          + "const IN=" + json.dumps(TL1_IN) + ",OUT=" + json.dumps(TL1_OUT) + ",CARD=" + json.dumps(TL1_CARD)
          + ",HOURS=" + json.dumps(TL1_HOURS) + ";\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};globalThis.fetch=async()=>({ok:false,status:500});
for(const [la,lo,n,k] of IN){const a=tribalAt(la,lo);t('tribalAt '+la+','+lo+' = '+JSON.stringify(a),a&&a.n===n&&a.k===k)}
for(const [la,lo] of OUT)t('tribalAt outside '+la+','+lo,tribalAt(la,lo)===null);
const T={n:'Ho-Chunk Nation',k:'t'};
t('fed inside, no federal layer: tribal',tribalLand(T,'fed','053000000101',false));
t('exempt inside a reservation that is not wholly tribal: not tribal (TL2)',!tribalLand(T,'exempt','053000000102',false)
  &&!tribalLand({n:'Oneida Nation',k:'r'},'exempt','009000000401',false));
{const M=tribalAt(44.95,-88.75),K=tribalAt(44.8683,-88.6337),H=tribalAt(45.86715,-91.40259);
 t('TL2 Menominee exempt and 999 (no class): tribal',M&&M.n==='Menominee'&&tribalLand(M,'exempt','078000000201',false)&&tribalLand(M,null,'999',false)&&tribalLand(M,'county','999',false));
 t('TL2 Keshena hole filled: inside the reservation ('+JSON.stringify(K)+')',K&&K.n==='Menominee'&&K.k==='r'&&!K.h&&tribalLand(K,'fed','078000000202',false));
 t('TL2 a hole in another reservation: h, federal tribal, exempt / private not ('+JSON.stringify(H)+')',H&&H.n==='Lac Courte Oreilles'&&H.k==='r'&&H.h===true
   &&tribalLand(H,'fed','113000000301',false)&&!tribalLand(H,'exempt','113000000302',false)&&!tribalLand(H,null,'113000000303',false));
 t('TL2 999 with a federal land layer: not tribal',!tribalLand(M,null,'999',true));
 t('TL2 exempt on Menominee trust land (k t): not tribal',!tribalLand({n:'Menominee',k:'t'},'exempt','078000000201',false)&&tribalLand({n:'Menominee',k:'t'},'fed','078000000201',false));
 {const hp=ownerHtml('999','county').replace(/<[^>]*>/g,' ');t('TL2 999 with a public class keeps the public owner ('+hp+')',hp.includes(publicOwner('county'))&&!hp.includes('No owner on file')&&!ownerHtml('999','county').includes('class="rm"'))}
 t('TL2 no pubLabel for federal in a hole',pubLabel('fed','053',-91.40259,45.86715)===null)}
t('TL2 pidKind nocode',pidKind('999')==='nocode'&&pidKind(' 999 ')==='nocode'&&pidKind('998000123')==='nocode'&&pidKind('078TRIBAL')===''&&pidKind('053000000101')===''&&pidKind('FAKE01')===''&&noFips('999')&&!noFips('078000'));
{const h=ownerHtml('999',null),hs=h.replace(/<[^>]*>/g,' ');
 t('TL2 999 outside tribal land: no owner, no removal link ('+hs+')',hs.includes('No owner on file')&&hs.includes('Parcel 999')&&!h.includes('class="rm"')&&!/Private|removal/i.test(hs));
 const ht=ownerHtml('999',null,true);t('TL2 999 inside: tribal owner, no placeholder parcel line (QA Dec 5)',ht.includes('Tribal or trust land')&&!ht.includes('class="rm"')&&!ht.includes('Parcel 999')&&!ownerHtml('998000123','fed',true).includes('Parcel ')&&ownerHtml('078TRIBAL','fed',true).includes('Parcel 078TRIBAL'))}
{const e=resCard('Oneida Nation','exempt').replace(/<[^>]*>/g,' ');t('TL2 exempt reservation note ('+e+')',e.includes('Inside the Oneida Nation reservation')&&e.includes('Tax-exempt land')&&!e.includes('Private land')&&!/\bopen\b|\bpublic\b/i.test(e))}
t('TRIBAL placeholder inside: tribal',tribalLand(T,null,'078TRIBAL',false)&&tribalLand(T,null,'078 TRIBAL LAND',false));
t('federal land layer under the tap (USFS / USFWS): not tribal',!tribalLand(T,'fed','053000000101',true));
t('state / county / private / MFL inside: not tribal',['state','county','cfl',null,'mfl-open'].every(c=>!tribalLand(T,c,'053000000103',false)));
t('water / right-of-way placeholder: not tribal',!tribalLand(T,'exempt','053WATER',false)&&!tribalLand(T,'exempt','053DEEDED ROW',false));
t('outside every area: not tribal',!tribalLand(null,'fed','053000000101',false));
{const M=tribalAt(44.875,-88.632);t('Menominee: the TRIBAL placeholder (federal or no class) is tribal land',M&&M.n==='Menominee'&&M.k==='r'
  &&tribalLand(M,'fed','078TRIBAL',false)&&tribalLand(M,null,'078TRIBAL',false)&&tribalLand(M,'exempt','078TRIBAL',false));
 const mc=tribalCard(M&&M.n).replace(/<[^>]*>/g,' '),mo=ownerHtml('078TRIBAL','fed',true).replace(/<[^>]*>/g,' ');
 t('Menominee reads "Tribal land: Menominee", owner tribal, never United States / public ('+mc+' | '+mo+')',
   mc.includes('Tribal land: Menominee')&&mo.includes('Tribal or trust land')&&!/United States|\bpublic\b|\bopen\b/i.test(mc+mo));
 t('Menominee: no public label on the reservation',pubLabel('fed','053',-88.632,44.875)===null&&pubLabel('exempt','053',-88.632,44.875)===null)}
t('TRIBALX is not a TRIBAL placeholder',!tribalLand(T,null,'078TRIBALX',false)&&!tribalLand(T,null,'078000TRIBAL',false));
const strip=h=>h.replace(/<[^>]*>/g,' ');
const c=tribalCard('Ho-Chunk Nation'),cs=strip(c);
t('card wording ('+cs+')',cs.includes('Tribal land: Ho-Chunk Nation')&&cs.includes(CARD)&&cs.includes(HOURS)&&c.includes('class="lc stop"')
  &&c.includes('href="https://dnr.wisconsin.gov/topic/Hunt/regulations/OnlineHuntingRegulations/PublicPrivateOtherLands"'));
t('card never says open / public / United States',!/\bopen\b|\bpublic\b|United States/i.test(cs));
t('card without a name',strip(tribalCard('')).includes('Tribal land ')&&!strip(tribalCard('')).includes('Tribal land:'));
t('card escapes the name',tribalCard('<b>x</b>').includes('&lt;b&gt;'));
const o=ownerHtml('053000000101','fed',true),os=strip(o);
t('owner: tribal or trust land, no United States, no removal link ('+os+')',os.includes('Tribal or trust land')&&!/United States/.test(os)&&!o.includes('class="rm"')&&os.includes('Parcel 053000000101'));
t('owner without tribal unchanged',strip(ownerHtml('053000000101','fed',false)).includes('United States'));
const rp=strip(resCard('Bad River',true)),rn=strip(resCard('Bad River',false));
t('reservation note ('+rp+')',rp.includes('Inside the Bad River reservation')&&rp.includes("Private land: get the landowner's permission.")&&rp.includes("Nearby tribal land needs the tribe's permission.")
  &&rn.includes("Nearby tribal land needs the tribe's permission.")&&!rn.includes('Private land')&&!/\bopen\b|\bpublic\b/i.test(rp+rn));
const [la,lo]=IN[0];
t('no United States label on tribal land',pubLabel('fed','053',lo,la)===null&&pubLabel('exempt','053',lo,la)===null);
t('state land label inside, federal outside',(pubLabel('state','053',lo,la)||[])[0]==='State of Wisconsin'&&(pubLabel('fed','053',-90.8515,44.2947)||[])[0]==='United States');
const P=[{properties:{c:'fed',f:'053',d:400},geometry:{type:'Point',coordinates:[lo,la]}},{properties:{c:'fed',f:'053',d:400},geometry:{type:'Point',coordinates:[-90.8515,44.2947]}}];
t('ownLabels passes the point to pubLabel',ownLabels(P,null,null,14,pubLabel).features.map(f=>f.properties.t).join()==='United States');
console.log(JSON.stringify(r));""")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "tl1.js"
        f.write_text(js, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True)
        check(rr.returncode == 0 and rr.stdout.strip() == "[]",
              f"TL1: tribal land page tests failed: {rr.stdout.strip()[:600]} {rr.stderr.strip()[:400]}")


timed(check_tl1)


# Card LAST3 (owner: whole state): Menominee, Calumet and Winnebago join the build (tiles only). Fox Cities: Calumet's V12
# file holds parcels with Outagamie's (087) and Winnebago's (139) STATEID prefix, Winnebago's some with 087 (map-data Gate 1,
# Dec 4 2026). The page, the removals Lambda and plan() all treat the prefix as the parcel's county, so map_data builds such
# rows with their prefix county (CROSS_PREFIX: that job also reads the host files, the host's job leaves them out), and a
# removal entry naming the host county for one counts for the prefix county (entry_county).
LAST3_EXTENTS = {"087": [-88.4254, 44.2076, -88.3426, 44.2445],   # 087 rows in the Calumet + Winnebago files (SCO V12 extent)
                 "139": [-88.4043, 44.2076, -88.3632, 44.2295]}   # 139 rows in the Calumet file
LAST3_MENOMINEE_IDS = 2227   # distinct STATEIDs in Menominee's V12 file (map-data Gate 1, Dec 4 2026; one TRIBAL placeholder)


def check_last3():
    import contextlib, io
    md = map_data
    cos, bl, nl = md.load_counties()
    cp, cn = md.CROSS_PREFIX, md.CROSS_NAMES
    check(cp == {"087": ("015", "139"), "139": ("015",)} and set(cn) == {"015", "087", "139"}
          and all(cn[f] == cos[f]["name"].upper() and f in bl for f in cn)
          and all(p not in hs and p in md.WI_FIPS for p, hs in cp.items()) and md.WI_FIPS == set(cos),
          "LAST3: CROSS_PREFIX names the Fox Cities prefixes (087 in Calumet / Winnebago, 139 in Calumet), all built, "
          "with names as in data/map-counties.json")
    # NM2: the Fox Cities counties get names, but only through the names API (NA7bc: no names file can be published),
    # whose shards, removals and page all take the STATEID prefix as the parcel's county.
    check(not set(nl) & set(cn) or ('raise Fail("dist/map/data has a names file (owner names come only from the names '
                                    'API)")' in _mdsrc and "const NAMES_FILES=false;" in mp_src),
          "LAST3: Fox Cities counties get names only through the names API (NA7bc), never as a names file")
    rh = [("015", "015000100", "here"), ("015", "087000100", "moved"), ("015", "139000100", "moved"),
          ("015", "", "here"), ("015", "015RD", "here"), ("015", "087ROW", "moved"), ("015", "053000100", "foreign"),
          ("139", "087000100", "moved"), ("139", "015000100", "foreign"), ("087", "139000100", "foreign"),
          ("087", "087000100", "here"), ("053", "087000100", "foreign"), ("053", "ABC", "here"), ("053", "998000", "here"), ("015", "078TRIBAL", "foreign")]
    bad = [(f, s, w, md.row_home(s, f)) for f, s, w in rh if md.row_home(s, f) != w]
    check(not bad, f"LAST3: row_home keeps a county's own prefix, moves the CROSS_PREFIX rows, fails other prefixes: {bad}")
    ec = [("087000100", "Calumet", "OUTAGAMIE"), ("087000100", " winnebago ", "OUTAGAMIE"), ("139000100", "Calumet", "WINNEBAGO"),
          ("087000100", "Outagamie", "OUTAGAMIE"), ("139000100", "Outagamie", "OUTAGAMIE"), ("015000100", "Outagamie", "OUTAGAMIE"),
          ("015000100", "Calumet", "CALUMET"), ("053000100", "Calumet", "CALUMET"), ("", None, "")]
    bad = [(i, c, w, md.entry_county(i, c)) for i, c, w in ec if md.entry_county(i, c) != w]
    check(not bad, f"LAST3: entry_county moves only a cross-prefix parcel named under its host county: {bad}")
    # plan(): every prefix county's build holds its rows (moved in from the host files).
    out_rows = [("087000001", ["A"]), ("087000100", ["B"]), ("087000200", ["C"])]   # 087000100 / 200 came from Calumet / Winnebago
    cal_rows = [("015000001", ["D"]), ("015000002", ["E"])]
    win_rows = [("139000001", ["F"]), ("139000100", ["G"])]                         # 139000100 came from Calumet
    def run(rows, county, entries):
        supp = {"version": 1, "parcels": [{"id": i, "county": c} for i, c in entries], "pending_noise": []}
        try:
            names = md.plan(rows, county, supp, True)[0]
            md.verify_names(md.names_bytes(names), rows, county, supp)
            return sorted(names), sorted(md.hidden_ids(supp, county))
        except md.ListFail as e:
            return "ListFail", str(e)
        except md.Fail as e:
            return "Fail", str(e)
    host_named = [("087000100", "Calumet"), ("087000200", "Winnebago"), ("139000100", "Calumet")]
    prefix_named = [("087000100", "Outagamie"), ("087000200", "Outagamie"), ("139000100", "Winnebago")]
    res = {(k, c): run(r, c, e) for k, e in (("host", host_named), ("prefix", prefix_named))
           for c, r in (("Outagamie", out_rows), ("Calumet", cal_rows), ("Winnebago", win_rows))}
    want = {"Outagamie": (["087000001"], ["087000100", "087000200"]), "Calumet": (["015000001", "015000002"], []),
            "Winnebago": (["139000001"], ["139000100"])}
    bad = {k: v for k, v in res.items() if v != want[k[1]]}
    check(not bad, f"LAST3: a removal of a Fox Cities cross-prefix parcel, named under its prefix or its host county, hides "
                   f"it in its prefix county's build and trips no county's plan(): {bad}")
    leak = {i: n for i, n in out_rows}   # a plan() that missed the host-county entries: verify_names must refuse it
    try:
        md.verify_names(md.names_bytes(leak), out_rows, "Outagamie",
                        {"version": 1, "parcels": [{"id": i, "county": c} for i, c in host_named], "pending_noise": []})
        leak_ok = False
    except md.Fail:
        leak_ok = True
    check(leak_ok, "LAST3: verify_names refuses a names file showing a cross-prefix parcel removed under its host county")
    lone = run(out_rows, "Outagamie", [("087009999", "Calumet")])
    wrong = run(cal_rows, "Calumet", [("015000001", "Outagamie")])
    check(lone[0] == "ListFail" and "matches no parcel" in lone[1] and wrong[0] == "ListFail" and "another county" in wrong[1]
          and not re.search(r"\d{6}", lone[1] + wrong[1]),
          f"LAST3: still fail closed: a cross-prefix entry that matches no parcel, a Calumet parcel named under Outagamie "
          f"({lone[0]}, {wrong[0]})")
    # v12_rows on fake converted V12 files: the host's own file leaves the moved rows out, the prefix county takes them.
    def ft(sid, x=-88.38, y=44.22, cls="X3"):
        return json.dumps({"type": "Feature", "properties": {"STATEID": sid, "OWNERNME1": "OWNER " + sid[-1:], "AUXCLASS": cls},
                           "geometry": {"type": "Polygon", "coordinates": [[[x, y], [x + .001, y], [x + .001, y + .001], [x, y]]]}})
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        cal = t / "cal.geojsonl"
        cal.write_text("\x1e" + "\n".join(ft(s) for s in ("015000001", "087000100", "139000100", "", "015RD")) + "\n",
                       encoding="utf-8")
        rows, cls = [], {}
        with open(t / "p1.geojson", "w", encoding="utf-8") as o:
            t1 = md.v12_rows(cal, o, "015", rows, cls)
        p1 = [json.loads(x)["properties"].get("pid") for x in (t / "p1.geojson").read_text(encoding="utf-8").splitlines()]
        rows2, cls2 = [("087000001", ["A"])], {}
        with open(t / "p2.geojson", "w", encoding="utf-8") as o:
            t2 = md.v12_rows(cal, o, "087", rows2, cls2, True)
        p2 = [json.loads(x)["properties"].get("pid") for x in (t / "p2.geojson").read_text(encoding="utf-8").splitlines()]
        check([r[0] for r in rows] == ["015000001", "", "015RD"] and p1 == ["015000001", None, "015RD"] and t1["moved"] == 2
              and [r[0] for r in rows2] == ["087000001", "087000100"] and p2 == ["087000100"] and t2["added"] == 1
              and t2["box"] and abs(t2["box"][0] + 88.38) < 1e-9 and cls2 == {"county": 1},
              f"LAST3: v12_rows: Calumet's build leaves the 087 / 139 rows out, Outagamie's takes its 087 rows from the "
              f"Calumet file ({[r[0] for r in rows]} {p1} {t1} | {[r[0] for r in rows2]} {p2} {t2})")
        # A padded ID in a host file still goes to its prefix county (no SQL filter, LAST3 review), and the host's own
        # build leaves it out; v12() fails the prefix county when a host file adds no rows.
        pad = t / "pad.geojsonl"
        pad.write_text(ft(" 087000300 ") + "\n" + ft("015000009") + "\n", encoding="utf-8")
        rp, rh = [], []
        with open(t / "p4.geojson", "w", encoding="utf-8") as o:
            md.v12_rows(pad, o, "087", rp, {}, True)
            md.v12_rows(pad, o, "015", rh, {})
        check([r[0] for r in rp] == ["087000300"] and [r[0] for r in rh] == ["015000009"],
              f"LAST3: a padded cross-prefix ID lands in its prefix county only ({rp} | {rh})")
        saved = {k: getattr(md, k) for k in ("get", "v12_url", "v12_gdb")}
        def fake_run(host_lines):
            def gdb(url, work, tag, where_sql=None):
                f = work / f"{tag}.geojsonl"
                f.write_text("\n".join(host_lines if tag != "v12" else [ft("087000001")]) + "\n", encoding="utf-8")
                return f, "2026-06-17"
            md.get, md.v12_url, md.v12_gdb = (lambda *a, **k: (b"", {})), (lambda lines, c: c), gdb
            w = t / ("w" + str(len(host_lines)))
            w.mkdir()
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    r = md.v12("OUTAGAMIE", w, "087", cos["087"]["bbox"])
                return [x[0] for x in r[0]], buf.getvalue()
            except md.Fail as e:
                return "Fail", str(e)
            finally:
                for k, f in saved.items():
                    setattr(md, k, f)
        none_ = fake_run([ft("015000001")])
        some = fake_run([ft("087000100"), ft("015000001")])
        check(none_[0] == "Fail" and "no rows with this county's STATEID prefix" in none_[1]
              and some[0] == ["087000001", "087000100", "087000100"] and "V12 cross-county prefixes: 2 rows" in some[1],
              f"LAST3: v12 fails the prefix county when a host file adds no rows, else adds them and logs the line "
              f"({none_} | {some})")
        bad_f = t / "bad.geojsonl"
        bad_f.write_text(ft("015000001") + "\n" + ft("053000777") + "\n", encoding="utf-8")
        try:
            with open(t / "p3.geojson", "w", encoding="utf-8") as o:
                md.v12_rows(bad_f, o, "015", [], {})
            msg = ""
        except md.Fail as e:
            msg = str(e)
        check("another Wisconsin county's STATEID prefix" in msg and "053000777" not in msg and "CROSS_PREFIX" in msg,
              f"LAST3: another county's prefix that no build picks up fails the county's build, quoting no ID ({msg!r})")
    # The prefix county's tile box reaches over the parcels it takes from the host files (else the page never asks).
    bad = [(p, cos[p]["bbox"]) for p, (w, s_, e, n) in LAST3_EXTENTS.items()
           if not (cos[p]["bbox"][0] <= w and cos[p]["bbox"][1] <= s_ and e <= cos[p]["bbox"][2] and n <= cos[p]["bbox"][3])]
    check(not bad, f"LAST3: Outagamie's / Winnebago's bbox covers their parcels in the Calumet / Winnebago files: {bad}")
    src = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    v = src[src.index("def v12(county, work"):src.index("def basemap(")]
    b = src[src.index("def build_county("):src.index("def build_parts(")]
    check('v12(county, work, fips, cfg["bbox"])' in b and "for h in CROSS_PREFIX.get(fips, ())" in v
          and "STATEID LIKE" not in v and 't["added"] == before' in v and "v12_rows(hraw, out, fips, rows, classes, True, t)" in v
          and "v12_rows(raw, out, fips, rows, classes)" in v
          and src.count("entry_county(e") == 2 and 'e["county"].strip().upper()))' not in src
          and "entry_county" not in src[src.index("def verify_names("):src.index("def names_dry_run(")]
          and "def v12(county, work, fips, bbox=None):" in src and "z.unlink(missing_ok=True)" in src
          and 'for f in cw.glob("v12*"):' in src and '"v12-{h}"' in v,
          "LAST3: build_county reads the host files for its prefix (deleted with the county's own V12 files), and "
          "plan() / hidden_ids match removal entries through entry_county (verify_names hides every listed ID of the "
          "county by its own rule)")
    # Menominee: its ids file floor (IDS_MIN) is under its distinct STATEIDs (mostly one TRIBAL placeholder).
    mmin = md.ids_minimums().get("078")   # (check.py empties md.IDS_MIN for its few-parcel fixtures)
    check(md.PARCEL_PROBES["078"][3] >= 50 and mmin and mmin < LAST3_MENOMINEE_IDS / 2,
          f"LAST3: Menominee's ids minimum ({mmin}) is well under its ~{LAST3_MENOMINEE_IDS} distinct IDs")


timed(check_last3)
timed(check_workflow_bash)
timed(check_e48_map_paths)


def check_s71():
    """S71 (SecOps 2026-12-05): the public per-county `removals` value must not be computable from the removal list's
    content or ETag (SSE-S3 ETag = MD5, so a small list could be guessed offline). map_data.list_version_key() hashes the
    S3 VersionId of the exact version read; equality only, stable per version, "" (names withheld) without a usable
    VersionId. The county job's read step takes the VersionId from get-object's own response and prints none of it.
    Runs that step with a fake aws when bash is available."""
    lk = map_data.list_version_key
    B, V1, V2 = "wi-removals-data-000000000000", "3HL4kqtJlcpXroDTDmJ.rmSpXd3dIbrHY", "Wq1vUjFJ8PzG.7SdR2eQvHn0bXy4MkLc"
    body = b'{"version":2,"parcels":[{"id":"0000001","county":"X","date":"2026-01-01"}]}'
    E = '"%s"' % hashlib.md5(body).hexdigest()
    k1 = lk(B, V1, E)
    old = [hashlib.sha256((B + E).encode()).hexdigest()[:32], hashlib.sha256((B + E.strip('"')).encode()).hexdigest()[:32],
           hashlib.sha256(body).hexdigest()[:32], hashlib.md5(body).hexdigest()]
    check(re.fullmatch(r"[0-9a-f]{32}", k1 or "") and k1 == lk(B, V1, E) and k1 == lk(f" {B} ", f"{V1}\n", E)
          and lk(B, V2, E) != k1 and lk(B, V1, '"0"') != k1 and lk("other-bucket", V1, E) != k1 and k1 not in old,
          "S71: list_version_key is 32 hex chars, stable for one object version, changes with the VersionId (same bytes, "
          "same ETag) and isn't the old sha256(bucket + ETag) or any hash of the content")
    check(all(lk(*a) == "" for a in ((B, "null", E), (B, "None", E), (B, "NULL", E), (B, "", E), (B, None, E), (B, V1, ""),
                                       ("", V1, E), (B, "short", E), (B, "bad id/with space", E), (B, "x" * 1025, E))),
          "S71: no usable VersionId (missing, S3's 'null' when versioning is off, malformed), ETag or bucket -> no key "
          "(names withheld, fail closed)")
    yml = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    county = jobs_of(yml)["county"]
    step = county.split("name: Read removal list (counts only)", 1)[-1].split("\n      - ", 1)[0]
    echos = [ln for ln in step.splitlines() if re.match(r"\s*(echo|printf)\b", ln.strip()) or "echo " in ln]
    check("--query VersionId" in step and "map_data as m" in step and "m.list_version_key(" in step
          and 'k=""' in step and 'rm -f "$f"' in step and "sha256sum" not in step and '"$B$e"' not in step
          and "::add-mask::" not in step and "set -x" not in step
          and all(not re.search(r"\$\{?[vek]\b", ln) or ln.strip() == 'echo "key=$k" >> "$GITHUB_OUTPUT"' for ln in echos)
          and step.count("$GITHUB_OUTPUT") == 1 and "--version-id" not in step
          and '--removals-key "$KEY"' in county and "KEY: ${{ steps.removals.outputs.key }}" in county,
          "S71: map-data.yml's removal-list read hashes get-object's own VersionId via map_data.list_version_key (no "
          "sha256 of bucket + ETag, no --version-id needing a new IAM action), prints neither the VersionId, ETag nor key "
          "(only the key output), and an empty key drops the list (names withheld)")
    bash = shutil.which("bash")
    if not bash:
        print("S71 removal-list step run skipped (no bash)")
        return
    script = run_blocks(step)[0] if run_blocks(step) else ""
    py = Path(sys.executable).as_posix()
    with tempfile.TemporaryDirectory() as tmp:
        def one(ver):
            own = Path(tempfile.mkdtemp(dir=tmp))
            (own / "out").write_text("", encoding="utf-8")
            stub = ('aws() { case "$2" in head-object) echo "$FAKE_ETAG";; get-object) '
                    'for a in "$@"; do last="$a"; done; echo "{}" > "$last"; echo "$FAKE_VER";; esac; }\n'
                    f'python3() {{ "{py}" "$@"; }}\ncd "{ROOT.as_posix()}"\n')
            e = {**os.environ, "ROLE": "arn:fake", "AWS_ACCESS_KEY_ID": "x", "B": B, "FAKE_ETAG": E, "FAKE_VER": ver,
                 "RUNNER_TEMP": str(own), "GITHUB_OUTPUT": str(own / "out")}
            r = run_bash(bash, stub + script, e)
            return r, (own / "out").read_text(encoding="utf-8").strip(), (own / "suppressions.json").exists()
        runs = par_map(one, [V1, V1, V2, "null", "None"])
    keys = [o for _, o, _ in runs]
    logs = "".join(r.stdout + r.stderr for r, _, _ in runs)
    check(all(r.returncode == 0 for r, _, _ in runs) and keys[0] == keys[1] == f"key={k1}" and keys[2] == f"key={lk(B, V2, E)}"
          and keys[3] == keys[4] == "key=" and [f for _, _, f in runs] == [True, True, True, False, False]
          and all(x not in logs for x in (V1, V2, E.strip('"'), k1, lk(B, V2, E)))
          and logs.count("removal list: read") == 3 and logs.count("removal list: not readable") == 2,
          f"S71: the removal-list read step (fake aws): same version -> same key, new version -> new key, 'null' "
          f"VersionId -> no key and the list deleted, nothing but counts-style lines printed "
          f"(exits {[r.returncode for r, _, _ in runs]}, {logs.count(chr(10))} log lines)")


timed(check_s71)


def check_names6():
    """Names gate for the six pilot counties (county-rollout Gate 4 prep; map-data Gate 1 notes, Dec 3 2026). Its own
    function (parallel branches). Fake rows and a fake aws CLI only."""
    import contextlib, io, types
    sys.path.insert(0, str(ROOT / "tools"))
    import mapdata_s3 as ms
    # 1. Owner values that aren't names: UNKNOWN as a word anywhere, and values starting with SEE not followed by a letter,
    # so "SEE:" / "SEE-" / "SEE079" / "SEE_" too (^SEE(?![A-Z]); name 1 -> Private, name 2 -> dropped), in owner() AND verify_names' REDACTED (also the ownership
    # check's rule). Hidden on purpose even though some may be real surnames (privacy review, Dec 3 2026).
    for v in ("SMITH UNKNOWN HEIRS", "Jones, Unknown", "UNKNOWN", "OWNER UNKNOWN", "UNKNOWN-POND", "ESTATE OF UNKNOWN",
              "SEE 081-0001-0000", "See attached list", "SEE", "SEE  ABOVE", "SEE: 079-1234", "SEE:079-1234", "SEE-ABOVE",
              "SEE - DOC 123", "see: attached", "SEE079-1234", "SEE_ABOVE", "SEE'S FARM LLC"):
        n = " ".join(v.split())
        check(map_data.owner(v, "") is None and map_data.owner(v, "SMITH JANE") is None and map_data.REDACTED.search(n)
              and map_data.owner("SMITH JANE", v) == ["SMITH JANE"],
              f"map_data.owner / verify_names: {v!r} is no name (Private), and dropped as a second name")
    for v in ("SEELEY JOHN", "SEELEY", "SEEBACH FARMS LLC", "OVERSEE LLC", "OVERSEE: LLC", "KNOWN JOHN", "SMITH JOHN & JANE"):
        check(map_data.owner(v, "") == [v] and not map_data.REDACTED.search(v)
              and map_data.owner("SMITH JANE", v) == ["SMITH JANE", v],
              f"map_data.owner / verify_names: {v!r} stays a name (only the word UNKNOWN and SEE not followed by a letter are dropped)")
    rows = [("0811A1", map_data.owner("SMITH UNKNOWN HEIRS", "")), ("0811A2", map_data.owner("SEE 0811A3", "")),
            ("0811A3", map_data.owner("ALPHA OWNER", "SEE 0811A2")), ("0811A4", map_data.owner("BRAVO OWNER", ""))]
    names, st = map_data.plan(rows, "MONROE", _s([]), True)
    check(names == {"0811A3": ["ALPHA OWNER"], "0811A4": ["BRAVO OWNER"]} and st["named"] == 2,
          f"map_data.plan: UNKNOWN / SEE rows publish no name: {sorted(names)}")
    check(map_data.verify_names(map_data.names_bytes(names), rows, "MONROE", _s([]))["names"] == 2,
          "map_data.verify_names: the names file without UNKNOWN / SEE values passes")
    for bad in ("SMITH UNKNOWN HEIRS", "SEE 0811A3"):
        raw = [("0811A1", [bad]), ("0811A4", ["BRAVO OWNER"])]   # as if owner() had let it through
        try:
            map_data.verify_names(map_data.names_bytes({"0811A1": [bad], "0811A4": ["BRAVO OWNER"]}), raw, "MONROE", _s([]))
            check(False, f"map_data.verify_names must refuse {bad!r} (independent of owner())")
        except map_data.Fail as e:
            check("redacted" in str(e) and "0811A1" not in str(e) and bad not in str(e),
                  "map_data.verify_names: refuses UNKNOWN / SEE values without quoting them")
    # 2. Placeholder IDs: the apostrophe (Vilas) in PLACEHOLDER, and pidKind's water words (Node test in the map checks).
    for pid in ("125O'BRIEN LAKE", "125O\u2019BRIEN LAKE", "125CRYSTAL CREEK", "125BIG SPRING", "125ROUND FLOWAGE",
                "125MUD POND", "125NORTH CHANNEL", "081GAP", "053DEEDED ROW"):
        check(map_data.PLACEHOLDER.fullmatch(pid), f"map_data.PLACEHOLDER: {pid!r} is a placeholder ID")
    for pid in ("125-001-0001", "0811234567", "125O'BRIEN 12"):
        check(not map_data.PLACEHOLDER.fullmatch(pid), f"map_data.PLACEHOLDER: {pid!r} is a parcel ID")
    check(map_data.merge_block("125O'BRIEN LAKE", "", {"125O'BRIEN LAKE": ["A B"]}, set()) == "placeholder",
          "map_data.merge_block: an apostrophe placeholder never merges into an ownership shape")
    mp_src = (ROOT / "src" / "map.html").read_text(encoding="utf-8")
    pk = re.search(r"function pidKind\(pid\)\{.*?\n.*?\n", mp_src)
    check(pk and "'\\u2019" in pk.group(0) and all(w in pk.group(0) for w in ("CREEK", "SPRING", "FLOWAGE", "POND", "CHANNEL", "BOG", "PVT")),
          "map.html pidKind: the apostrophe, the Vilas water words (CREEK, SPRING, FLOWAGE, POND, CHANNEL), Sawyer's BOG, private roads")
    # Northern batch 1: the build's open_pid (PL2v label grid) follows the page: BOG is water, a private road is land.
    check(map_data.open_pid("113BOG") and map_data.open_pid("113CEDAR BOGS") and not map_data.open_pid("113BOGUS")
          and not map_data.open_pid("067ROW PVT") and not map_data.open_pid("067PRIVATE ROAD") and map_data.open_pid("067ROW"),
          "map_data.open_pid: BOG placeholders are water, private-road placeholders are land (like pidKind)")
    import shutil as _sh
    if pk and _sh.which("node"):
        js = mp_src[mp_src.index("const WI_FIPS="):mp_src.index("\n", mp_src.index("const noFips=")) + 1] + pk.group(0) + r"""
const T=[['999','nocode'],['998000123','nocode'],['000123','nocode'],['142000','nocode'],['078000',''],['141000',''],
 ["125O'BRIEN LAKE",'water'],["125O\u2019BRIEN LAKE",'water'],['125CRYSTAL CREEK','water'],['125BIG SPRING','water'],
 ['125ROUND FLOWAGE','water'],['125MUD POND','water'],['125NORTH CHANNEL','water'],['125GAP',''],["125O'BRIEN",''],
 ['125TOWN ROAD','row'],['125-001-0001',''],['053WATER','water'],['125PONDEROSA',''],['081SPRINGVILLE',''],['125TWIN SPRINGS','water'],
 ['113BOG','water'],['113CEDAR BOGS','water'],['113BOGUS',''],['067ROW PVT',''],['067PRIVATE ROAD',''],['067PVT RD',''],['067RROW',''],['067ROW','row']];
console.log(JSON.stringify(T.filter(([p,k])=>pidKind(p)!==k)));"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        check(r.returncode == 0 and r.stdout.strip() == "[]", f"map.html pidKind (node): wrong kinds {r.stdout.strip()[:200]} {r.stderr[:200]}")
    else:
        print("  (node not available: skipped the pidKind run)")
    # 4. Names dry run for candidate counties: every built county is dry-run, in NAMES_COUNTIES or not, with one pass /
    # fail word per county (no counts); a removal-list problem fails every county's word.
    cos = [{"name": "Jackson"}, {"name": "Monroe"}]
    check(map_data.dry_by_county(cos, ["pass", "pass"], False) == "names dry run by county: Jackson pass, Monroe pass"
          and map_data.dry_by_county(cos, ["pass", "fail"], False) == "names dry run by county: Jackson pass, Monroe fail"
          and map_data.dry_by_county(cos, ["fail", "pass"], True).startswith("names dry run by county: Jackson fail, Monroe fail"),
          "map_data.dry_by_county: one word per county; a removal-list problem fails every county")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE01", "JACKSON")]), live=False, dry=True, names=("053",))
    check(st == ["map_status=ok", "names_dry_run=pass"] and "names dry run by county: Jackson pass, Monroe pass" in lg
          and not any(n.startswith(("names-", "own-")) for n in files),
          f"map_data (Gate 4): the names dry run covers a county outside NAMES_COUNTIES (Monroe) and names each county's "
          f"pass, publishing nothing: {st}")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([("FAKE99", "JACKSON")]), live=False, dry=True, names=("053",))
    check(st[-1] == "names_dry_run=fail" and "Jackson fail, Monroe fail" in lg and " pass" not in lg.split("by county:")[-1],
          "map_data (Gate 4): a removal-list problem (an entry that matches no parcel) fails every county's word")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, dry=True, names=("053",), drop=("081",))
    check(st[-1] == "names_dry_run=fail" and "Jackson pass, Monroe fail" in lg,
          "map_data (Gate 4): a county that didn't build reads fail, the others pass")
    st, files, man, out, by, lg, cl, _ = _mbc1b(_s([]), live=False, names=("053",))
    check("by county" not in lg, "map_data: no per-county dry-run words without a dry run")
    # Single-job path (main() without --assemble, build_all): the removal-list rule holds there too (test review, #32).
    st, files, man, out, by, lg = _mbc1_build(_s([("FAKE99", "JACKSON")]), False, _site2(), names=("053",), dry=True)
    check(st[-1] == "names_dry_run=fail" and "names dry run by county: Jackson fail, Monroe fail" in lg
          and "Monroe pass" not in lg,
          f"map_data (one job, Gate 4): a removal-list problem fails every county's word: {st}")
    st, files, man, out, by, lg = _mbc1_build(_s([]), False, _site2(), names=("053",), dry=True)
    check(st[-1] == "names_dry_run=pass" and "names dry run by county: Jackson pass, Monroe pass" in lg,
          "map_data (one job, Gate 4): every county's word, Monroe outside NAMES_COUNTIES included")
    # 3. Kill-switch gap (mbC2k): a delete that fails in the publish loop is retried; if it still fails, the kill-switch
    # fallback runs (names off), the invalidation still goes out, named_left goes to $GITHUB_OUTPUT and the publish stops.
    with tempfile.TemporaryDirectory() as tmp:
        objs = ["site/map/data/manifest.json", "site/map/data/names-053-aaaaaaaaaaaa.json", "site/map/data/own-053.pmtiles",
                "site/map/data/ids-053.json", "site/map/data/base-053.pmtiles"]
        man = {"version": 2, "counties": [{"fips": "053", "names": "names-053-aaaaaaaaaaaa.json", "own": "own-053.pmtiles",
                                           "ids": "ids-053.json", "ids_kind": "named"}],
               "files": {"names-053-aaaaaaaaaaaa.json": {}, "own-053.pmtiles": {}, "ids-053.json": {}}}
        calls, fails_left = [], {}

        def fake(fail_keys, times):
            def run(cmd):
                calls.append(cmd)
                k = cmd[cmd.index("--key") + 1].rsplit("/", 1)[-1] if "--key" in cmd else ""
                if cmd[2] == "delete-object" and k in fail_keys and fails_left.get(k, times) > 0:
                    fails_left[k] = fails_left.get(k, times) - 1
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown) wi-site-123456789012")
                if cmd[2] == "list-objects-v2":
                    return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                        {"Contents": [{"Key": o, "ETag": '"e"', "Size": 1} for o in objs]}))
                if cmd[2] == "get-object":
                    Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps(man), encoding="utf-8")
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps({"Metadata": {"run": "42"}}), stderr="")
                return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            return run
        dels = lambda k: sum(1 for c in calls if c[2] == "delete-object" and c[c.index("--key") + 1].endswith("/" + k))
        go = Path(tmp) / "out"
        old = os.environ.get("GITHUB_OUTPUT")
        old_rid0 = os.environ.get("GITHUB_RUN_ID")
        os.environ["GITHUB_OUTPUT"] = str(go)
        try:
            # A transient failure (once): retried, the publish succeeds, nothing left.
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake({"names-053-aaaaaaaaaaaa.json"}, 1),
                           pause=lambda s: None)
            check(dels("names-053-aaaaaaaaaaaa.json") == 2 and dels("own-053.pmtiles") == 1
                  and "named_left=0" in go.read_text() and any(c[2] == "create-invalidation" for c in calls),
                  f"mapdata_s3 (mbC2k): a delete that fails once is retried and the publish completes: {log.getvalue()[-200:]}")
            # A delete that keeps failing, names off: every try used, the kill-switch fallback tries again, the
            # invalidation still runs, the job fails, named_left counts it (no key, bucket or hash in the log).
            calls.clear(); fails_left.clear(); go.write_text("")
            log = io.StringIO()
            try:
                with contextlib.redirect_stdout(log):
                    ms.publish(str(Path(tmp) / "missing"), "error", False, "wi-site-123456789012", "E2SECRETDIST",
                               run=fake({"names-053-aaaaaaaaaaaa.json"}, 99), pause=lambda s: None)
                failed = None
            except ms.Fail as e:
                failed = str(e)
            check(failed and "1 file(s)" in failed and dels("names-053-aaaaaaaaaaaa.json") == 2 * ms.DELETE_TRIES
                  and dels("own-053.pmtiles") >= 1 and dels("ids-053.json") >= 1
                  and any(c[2] == "create-invalidation" for c in calls) and "named_left=1" in go.read_text()
                  and "aaaaaaaaaaaa" not in log.getvalue() + failed and "123456789012" not in log.getvalue() + failed,
                  f"mapdata_s3 (mbC2k): a delete that keeps failing with names off -> retried, kill-switch fallback, "
                  f"invalidation, red, named_left=1: {failed} {log.getvalue()[-300:]}")
            # Names live: a failed delete (e.g. a county just taken out of NAMES_COUNTIES) also turns the job red.
            calls.clear(); fails_left.clear(); go.write_text("")
            dd = Path(tmp) / "data"
            dd.mkdir()
            m2 = {"version": 2, "built": "x", "base": None, "overlays": None, "own": None,
                  "counties": [{"fips": "053", "name": "Jackson", "status": "ok", "base": "base-053.pmtiles", "names": None,
                                "own": None, "ids": "ids-053.json", "ids_kind": "all"}],   # S46: its all-parcels index
                  "files": {"base-053.pmtiles": {"bytes": 4, "sha256": hashlib.sha256(b"base").hexdigest()},
                            "ids-053.json": {"bytes": 8, "sha256": hashlib.sha256(b'["053A"]').hexdigest()}}}
            (dd / "base-053.pmtiles").write_bytes(b"base")
            (dd / "ids-053.json").write_bytes(b'["053A"]')
            (dd / "manifest.json").write_text(json.dumps(m2), encoding="utf-8")
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    ms.publish(str(dd), "ok", True, "b", "d", run=fake({"names-053-aaaaaaaaaaaa.json"}, 99), pause=lambda s: None)
                failed = None
            except ms.Fail as e:
                failed = str(e)
            check(failed and dels("names-053-aaaaaaaaaaaa.json") == ms.DELETE_TRIES and dels("own-053.pmtiles") == 1
                  and "named_left=1" in go.read_text(),
                  f"mapdata_s3 (mbC2k): names live, a names file that can't be deleted -> retried, then red: {failed}")
            # Review: after the new manifest is live, a failed delete + an unreadable manifest in the fallback must not
            # delete the all-parcels ids files the fresh manifest lists; an older-run stop keeps its own reason; the
            # error code is printed.
            calls.clear(); fails_left.clear()
            base_fake = fake({"names-053-aaaaaaaaaaaa.json"}, 99)

            def fake_noget(cmd):
                if cmd[2] == "get-object":
                    calls.append(cmd)
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown)")
                return base_fake(cmd)
            log = io.StringIO()
            try:
                with contextlib.redirect_stdout(log):
                    ms.publish(str(dd), "ok", False, "b", "d", run=fake_noget, pause=lambda s: None)
            except ms.Fail:
                pass
            # (S46: the fresh manifest lists Jackson's all-parcels ids file, so neither the plan nor the fallback deletes it.)
            check(dels("ids-053.json") == 0 and "SlowDown" in log.getvalue(),
                  f"mapdata_s3 (review): names off, new manifest live, fallback can't read it -> the listed ids file isn't "
                  f"swept, error code printed: ids deletes {dels('ids-053.json')}")
            calls.clear(); fails_left.clear()
            old_rid = os.environ.get("GITHUB_RUN_ID")
            os.environ["GITHUB_RUN_ID"] = "10"

            def fake_newer(cmd):
                if cmd[2] == "head-object":
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps({"Metadata": {"run": "99"}}), stderr="")
                return base_fake(cmd)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    ms.publish(str(dd), "ok", False, "b", "d", run=fake_newer, pause=lambda s: None)
                failed = None
            except ms.Fail as e:
                failed = str(e)
            os.environ.pop("GITHUB_RUN_ID", None)
            if old_rid is not None:
                os.environ["GITHUB_RUN_ID"] = old_rid
            check(failed and "later run" in failed and dels("names-053-aaaaaaaaaaaa.json") >= ms.DELETE_TRIES,
                  f"mapdata_s3 (review): an older run's stop keeps its reason when the kill-switch delete fails too: {failed}")
            # Merger review (#33): names off, the names / own deletes succeed but the named ids index (ids_kind not "all")
            # can't be deleted -> named_left counts it, the job is red, and map-alert says the kill switch is incomplete.
            calls.clear(); fails_left.clear(); go.write_text("")
            log = io.StringIO()
            try:
                with contextlib.redirect_stdout(log):
                    ms.publish(str(Path(tmp) / "missing"), "error", False, "b", "d", run=fake({"ids-053.json"}, 99),
                               pause=lambda s: None)
                failed = None
            except ms.Fail as e:
                failed = str(e)
            nl = re.findall(r"named_left=(\d+)", go.read_text())
            check(failed and nl and nl[-1] == "1" and dels("names-053-aaaaaaaaaaaa.json") >= 1
                  and dels("ids-053.json") == 2 * ms.DELETE_TRIES,
                  f"mapdata_s3 (#33): names off, a names index that can't be deleted counts in named_left: {nl} {failed}")
            bash = _sh.which("bash")
            if bash and nl:
                pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
                script = run_blocks(pages[pages.index("\n  map-alert:"):])[0]
                glog = Path(tmp) / "gh.log"
                stub = 'gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then echo ""; fi; return 0; }\n'
                env = {**os.environ, "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r",
                       "GITHUB_RUN_ID": "1", "GH_TOKEN": "x", "SIMULATED": "", "MAPJOB": "success", "SWEEP": "success",
                       "S3": "failure", "PULL": "success", "LIFECYCLE": "ok", "REFUSED": "", "STATUS": "ok",
                       "S3LEFT": nl[-1], "LOG": str(glog)}
                r = run_bash(bash, stub + script, env)
                got = glog.read_text(encoding="utf-8") if glog.exists() else ""
                check(r.returncode == 0 and "GH issue create" in got and "KILL SWITCH IS INCOMPLETE" in got,
                      f"pages.yml map-alert (#33): a names index left on S3 -> the issue says the kill switch is incomplete: "
                      f"{r.stderr[-200:]}")
            # Merger review 2 (#33): every delete-failure path ends red, nothing it tried to delete silently dropped.
            # names live / off x file kind x path (the plan's own delete, the names-off fallback's, the fallback after a
            # failed upload). named_left counts names / own always and any ids file with names off.
            F = {"names": "names-081-aaaaaaaaaaaa.json", "own": "own-081.pmtiles", "named-ids": "ids-081.json",
                 "all-ids": "ids-053.json", "other": "base-081.pmtiles"}
            live_m = {"version": 2, "counties": [{"fips": "081", "ids": "ids-081.json", "ids_kind": "named",
                                                  "names": "names-081-aaaaaaaaaaaa.json", "own": "own-081.pmtiles"},
                                                 {"fips": "053", "ids": "ids-053.json", "ids_kind": "all", "names": None}],
                      "files": {v: {} for v in F.values()}}
            rem = {v: ("e", 1) for v in F.values()} | {"manifest.json": ("e", 1), "base-099.pmtiles": ("e", 1)}

            def fk(bad, put_fail=False):
                def run(cmd):
                    calls.append(cmd)
                    k = cmd[cmd.index("--key") + 1].rsplit("/", 1)[-1] if "--key" in cmd else ""
                    if (cmd[2] == "delete-object" and k in bad) or (put_fail and cmd[2] == "put-object" and k != "manifest.json"):
                        return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (AccessDenied)")
                    if cmd[2] == "get-object":
                        Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps(live_m), encoding="utf-8")
                        return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
                    return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
                return run
            rows_ = []
            for live in (True, False):
                for kind_, f in F.items():
                    for path in ("plan", "fallback", "upload-fallback"):
                        if live and path != "plan":
                            continue   # no fallback while names are live
                        tried_by_fb = f in {F["names"], F["own"], F["named-ids"]}
                        if path != "plan" and not tried_by_fb:
                            continue   # the fallback never deletes all-parcels ids or tiles
                        if path == "plan":
                            p_ = {"upload": [], "delete": [f], "invalidate": [ms.URL + f], "scrub": False}
                            bad = {f}
                        elif path == "fallback":   # a plan delete fails (base-099), the fallback then fails on f
                            p_ = {"upload": [], "delete": ["base-099.pmtiles"], "invalidate": [], "scrub": False}
                            bad = {"base-099.pmtiles", f}
                        else:
                            p_ = {"upload": ["base-081.pmtiles"], "delete": [], "invalidate": [], "scrub": False}
                            bad = {f}
                        calls.clear(); go.write_text("")
                        try:
                            with contextlib.redirect_stdout(io.StringIO()):
                                ms.execute(p_, str(Path(tmp)), live, dict(rem), "b", "d",
                                           fk(bad, path == "upload-fallback"), pause=lambda s: None)
                            red = False
                        except ms.Fail:
                            red = True
                        nl_ = (re.findall(r"named_left=(\d+)", go.read_text()) or ["0"])[-1]
                        want = "1" if (kind_ in ("names", "own") or (not live and kind_.endswith("ids"))) else "0"
                        rows_.append((live, kind_, path, red, nl_))
                        check(red and nl_ == want and dels(f) >= ms.DELETE_TRIES,
                              f"mapdata_s3 (#33 table): names {'on' if live else 'off'}, {kind_} {path} delete fails -> "
                              f"red and named_left={want}; got red={red} named_left={nl_}")
            # Owner-derived files are deleted first, whatever their names sort as.
            calls.clear()
            check(ms.delete_keys("b", ["base-053.pmtiles", "ids-053.json", "own-053.pmtiles", "names-053-aaaaaaaaaaaa.json"],
                                 fake(set(), 0), lambda s: None) == []
                  and [c[c.index("--key") + 1].rsplit("/", 1)[-1] for c in calls if c[2] == "delete-object"]
                  == ["names-053-aaaaaaaaaaaa.json", "own-053.pmtiles", "base-053.pmtiles", "ids-053.json"],
                  "mapdata_s3.delete_keys: owner-names / ownership files go first")
        finally:
            if old_rid0 is None:
                os.environ.pop("GITHUB_RUN_ID", None)
            else:
                os.environ["GITHUB_RUN_ID"] = old_rid0
            if old is None:
                os.environ.pop("GITHUB_OUTPUT", None)
            else:
                os.environ["GITHUB_OUTPUT"] = old
    py = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    my = (ROOT / ".github" / "workflows" / "map-data.yml").read_text(encoding="utf-8")
    check("s3_left: ${{ steps.s3.outputs.named_left }}" in my and "value: ${{ jobs.assemble.outputs.s3_left }}" in my
          and "S3LEFT: ${{ needs.map.outputs.s3_left }}" in py and '[ "${S3LEFT:-0}" = "0" ]' in py
          and "KILL SWITCH IS INCOMPLETE" in py
          and any('[ "${S3LEFT:-0}" = "0" ]' in ln and ln.lstrip().startswith(("if ", "&&")) and not ln.lstrip().startswith("#")
                  for ln in py.splitlines())
          and any(any(x.strip() == "id: s3" for x in st_.splitlines()[:3]) and "run: python3 tools/mapdata_s3.py --data " in st_
                  for st_ in my.split("      - ")),
          "map-data.yml / pages.yml (mbC2k): the S3 publish's undeleted owner-names count reaches map-alert, which says so "
          "and never closes the issue while it's non-zero")


timed(check_names6)


# Card NA4: the names API writer (map_data shards / sections / staging) and publisher (tools/names_publish.py) against the
# lookup Lambda's contract fixture (wi-hours-removals PR #6, testdata/names-contract-v1.json; the same bytes here as
# data/api-contract-names-v1.json, sha256 pinned in both repos), plus the workflows. Fake data and a fake aws CLI only.
NAMES_CONTRACT_SHA256 = "ac0e99d10eac05ac34cabd89bcc599beb528b5c100725e299efd32c747a3d92f"


def _na4_label(shards, z, x, y, k=64):
    """The Lambda's label lookup (server.go labels) over {fips: {tile: shard}} of live counties."""
    pts = [row for sh in (c.get(f"{x >> (z - 13)}-{y >> (z - 13)}") for c in shards.values()) if sh
           for row in sh["l"] if map_data.in_tile(row[1], row[2], x, y, z)]
    pts.sort(key=lambda r: (-r[3], r[0]))
    out = {}
    for r in pts:
        if len(out) >= k:
            break
        out.setdefault(r[0], r[4:])
    return out


def check_na4():
    import contextlib, io, types
    import names_publish as npub
    cpath = ROOT / "data" / "api-contract-names-v1.json"
    raw = cpath.read_bytes()
    check(_hl.sha256(raw).hexdigest() == NAMES_CONTRACT_SHA256,
          "NA4: data/api-contract-names-v1.json must be byte-identical to the lookup Lambda's contract fixture (sha256 "
          "pinned in tools/check.py and wi-hours-removals internal/names/contract_test.go: change both together)")
    c = json.loads(raw)
    check(c.get("v") == 1 and "FAKE DATA ONLY" in c.get("about", ""), "NA4: the contract fixture is v1 fake data")
    objs = c["objects"]
    ctl = objs["control.json"]
    live = set(ctl["counties"])
    # The publisher's control.json has exactly the Lambda's fields and forms.
    mine = json.loads(npub.control_bytes(True, "9000000001-1", "2026-12-01T12:00:00Z", ["081", "053"]))
    check(mine == ctl and set(json.loads(npub.control_bytes(False, "9000000002-1", "2026-12-03T17:00:00Z", []))) == set(ctl),
          f"NA4: names_publish.control_bytes matches the contract's control.json: {mine}")
    # The fixture's shards: by county and tile; every one passes our strict shard form, every label point sits in its
    # tile by our tile math, and our tile_of() agrees.
    sh = {}
    for k, v in objs.items():
        m = re.fullmatch(r"names/[^/]+/(\d{3})/(\d+-\d+)\.json", k)
        if m:
            sh.setdefault(m.group(1), {})[m.group(2)] = v
    for f, tiles in sh.items():
        allt = {p: n for s_ in tiles.values() for p, n in s_["t"].items()}
        try:
            map_data._shard_form({k: v for k, v in tiles.items() if v["l"] or v["t"]}, f, allt.get)
            ok = True
        except map_data.Fail:
            ok = False
        check(ok, f"NA4: the contract's shards of one county pass map_data's strict shard form")
        for k, s_ in tiles.items():
            x, y = map(int, k.split("-"))
            check(all(map_data.tile_of(r[1], r[2]) == (x, y) for r in s_["l"]),
                  "NA4: map_data.tile_of() puts every contract label point in its shard's tile (the Lambda's inTile)")
    livesh = {f: t for f, t in sh.items() if f in live}
    # Every label / tap / section case the Lambda answers 200, re-derived from the shards with our tile math and our
    # section counts: the writer's layout means what the Lambda reads.
    for cs in c["cases"]:
        if cs["status"] != 200 or "?" in cs["get"]:
            continue
        kind, *rest = cs["get"].split("/")
        if kind == "l":
            got = _na4_label(livesh, *map(int, rest))
            check(got == cs["body"]["n"], f"NA4: label case '{cs['why']}' re-derived from the shards")
        elif kind == "p":
            x, y, pid = int(rest[0]), int(rest[1]), rest[2].replace("%20", " ")
            got = livesh.get(pid[:3], {}).get(f"{x}-{y}", {"t": {}})["t"].get(pid)
            check(got == cs["body"]["n"], f"NA4: tap case '{cs['why']}' re-derived from the shards")
        elif kind == "s":
            x0, y0, n = map(int, rest)
            names = {p: v for f, t in livesh.items() for xx in range(x0, x0 + n) for yy in range(y0, y0 + n)
                     for p, v in t.get(f"{xx}-{yy}", {"t": {}})["t"].items()}
            counts = map_data.section_counts([{k: set(v["t"]) for k, v in t.items()} for t in livesh.values()])
            check(names == cs["body"]["names"] and counts[str(n)][f"{x0}-{y0}"] == len(names)
                  == objs[f"names/{ctl['run']}/sections.json"]["sec"][str(n)][f"{x0}-{y0}"],
                  f"NA4: section case '{cs['why']}': bundle and section_counts() agree with the contract's sections.json")
    # The writer on fake parcels near the contract's tiles (IDs in the fake 9999 block, names TEST ...).
    P = lambda i: f"05399990001{i:03d}"
    box = lambda lon, lat, w=0.001: [lon, lat, lon + w, lat + w]
    edge = map_data.tile_lon(2029)   # a parcel across the 2028 / 2029 tile edge
    boxes = {P(1): box(-90.87, 44.335), P(2): box(edge - 0.0005, 44.335), P(3): box(-90.866, 44.334),
             P(4): box(-90.865, 44.333), P(5): box(-90.864, 44.332), P(6): box(-90.863, 44.331), P(7): box(-90.862, 44.330)}
    rows = [(P(1), ["TEST ONE"]), (P(2), ["TEST TWO", "TEST TWO B"]), (P(3), ["TEST GONE"]), (P(4), ["TEST X"]),
            (P(4), ["TEST Y"]), (P(5), ["TEST PUBLIC"]), (P(6), ["TEST\x01CTRL"]), (P(7), None), ("FAKE9", ["TEST NOFIPS"])]
    supp = _s([(P(3), "JACKSON")])
    names = map_data.plan(rows, "JACKSON", supp, True)[0]
    parcels = [(P(i), "state" if i == 5 else None) for i in range(1, 8)]
    labels = [(P(1), -90.8695, 44.3355, 40.0), (P(2), edge - 0.0002, 44.3355, 12.0), (P(3), -90.8655, 44.3345, 30.0)]
    tiles = map_data.name_shards(names, boxes, labels, "053")
    allp = {p for t in tiles.values() for p in t["t"]}
    # NA7bc: handover() hands a county to the names API staging (and so gives it the manifest marker) only with a
    # staging dict, names that passed verify_names, and this county's shards in the contract's form that pass check_shards.
    hn = {P(1): ["TEST ONE"]}
    hb = json.dumps(hn).encode()
    ht = map_data.name_shards(hn, {P(1): boxes[P(1)]}, [], "053")
    hd = Path(_tf.mkdtemp())

    def hcase(sh, names_b=hb, api="dict", fips="053"):
        f = hd / f"s{len(list(hd.iterdir()))}.json"
        if sh is not None:
            f.write_text(json.dumps(sh), encoding="utf-8")
        a = {} if api == "dict" else api
        ok = map_data.handover(a, {"names_b": names_b, "shards": f if sh is not None else None}, fips)
        return ok, a
    bad_t = json.loads(json.dumps(ht))
    next(iter(bad_t.values()))["t"][P(1)] = ["SOMEONE ELSE"]
    for why, kw, want in (("all good", dict(sh={"v": 1, "fips": "053", "tiles": ht}), True),
                          ("no staging folder (api None)", dict(sh={"v": 1, "fips": "053", "tiles": ht}, api=None), False),
                          ("names withheld (names_b None)", dict(sh={"v": 1, "fips": "053", "tiles": ht}, names_b=None), False),
                          ("no shards file", dict(sh=None), False),
                          ("another county's shards", dict(sh={"v": 1, "fips": "081", "tiles": ht}), False),
                          ("asked for another county", dict(sh={"v": 1, "fips": "053", "tiles": ht}, fips="081"), False),
                          ("shards v 2", dict(sh={"v": 2, "fips": "053", "tiles": ht}), False),
                          ("tiles not a dict", dict(sh={"v": 1, "fips": "053", "tiles": [ht]}), False),
                          ("shards not an object", dict(sh=["x"]), False),
                          ("a shard name that isn't the checked name (check_shards fails)",
                           dict(sh={"v": 1, "fips": "053", "tiles": bad_t}), False),
                          ("names not JSON", dict(sh={"v": 1, "fips": "053", "tiles": ht}, names_b=b"{"), False)):
        ok, a = hcase(**kw)
        check(ok is want and (bool(a) == want if isinstance(a, dict) else True),
              f"NA7bc: handover() {why} -> handed over {want}, got {ok}")
    ok_v = True
    try:
        v = map_data.verify_shards(tiles, rows, "JACKSON", supp, "053", boxes, parcels)
    except map_data.Fail as e:
        ok_v, v = False, str(e)
    check(ok_v and allp == {P(1), P(2), P(5)} and sum(P(2) in t["t"] for t in tiles.values()) == 2
          and [r[0] for t in tiles.values() for r in t["l"]] == [P(1), P(2)] or False,
          f"NA4: name_shards: named parcels in every tile they touch (a removed, disagreeing, unnamed, control-character or "
          f"other-county parcel never), label points only for named parcels: {v}")
    # verify_shards catches every privacy slip, re-derived from the raw rows.
    def bad(mut, why):
        t2 = json.loads(json.dumps(tiles))
        mut(t2)
        try:
            map_data.verify_shards(t2, rows, "JACKSON", supp, "053", boxes, parcels)
            check(False, f"NA4: verify_shards must refuse {why}")
        except map_data.Fail as e:
            check(not re.search(r"TEST|0539999", str(e)), "NA4: a verify_shards failure never quotes an ID or a name")
    k1 = map_data.tkey(*map_data.tile_of(-90.8695, 44.3355))
    bad(lambda t: t[k1]["t"].__setitem__(P(3), ["TEST GONE"]), "a removed parcel")
    bad(lambda t: t[k1]["t"].__setitem__(P(4), ["TEST X"]), "a parcel whose rows disagree")
    bad(lambda t: t[k1]["t"].__setitem__(P(1), ["TEST OTHER"]), "a wrong name")
    bad(lambda t: t[k1]["t"].__setitem__(P(1), ["TEST ONE", "TEST EXTRA"]), "an extra name")
    bad(lambda t: t[k1]["t"].pop(P(1)), "a named parcel missing from a tile it touches")
    bad(lambda t: t.setdefault("2000-2900", {"l": [], "t": {}})["t"].__setitem__(P(1), ["TEST ONE"]), "a parcel in a tile it doesn't touch")
    bad(lambda t: t[k1]["l"].append([P(5), -90.8635, 44.3315, 1.0, "TEST PUBLIC"]), "a label on a public parcel")
    bad(lambda t: t[k1]["l"].append([P(1), -80.0, 44.3355, 1.0, "TEST ONE"]), "a label point outside its tile")
    bad(lambda t: t[k1]["l"].insert(0, [P(1), -90.8695, 44.3355, 1.0, "TEST ONE"]), "label points out of r order")
    bad(lambda t: t[k1].__setitem__("x", 1), "an extra field")
    bad(lambda t: t[k1]["l"][0].append("TEST MORE"), "a label row with three names")
    # Raw rows the names file never names (redacted, SEE, unnormalized) and a placeholder ID: never in t, never labelled.
    PH = "053DEEDED ROW"
    rows2 = rows + [(P(8), ["TEST NOT AVAILABLE"]), (P(9), ["SEE 053-1"]), (P(10), ["TEST  DOUBLE"]), (PH, ["TEST ROAD"])]
    boxes2 = dict(boxes, **{P(8): box(-90.861, 44.33), P(9): box(-90.861, 44.33), P(10): box(-90.861, 44.33),
                            PH: box(-90.861, 44.33)})
    parcels2 = parcels + [(P(8), None), (P(9), None), (P(10), None), (PH, None)]
    names2 = {k: v for k, v in map_data.plan(rows2, "JACKSON", supp, True)[0].items() if k not in (P(8), P(9), P(10))}
    tiles2 = map_data.name_shards(names2, boxes2, labels, "053")   # (owner() / verify_names keep those three out)
    try:
        map_data.verify_shards(tiles2, rows2, "JACKSON", supp, "053", boxes2, parcels2)
        ok2 = PH in {p for t in tiles2.values() for p in t["t"]}
    except map_data.Fail:
        ok2 = False
    check(ok2, "NA4: a named placeholder parcel may be in t (it reads its name like the names file)")
    kb = map_data.tkey(*map_data.tile_of(-90.861, 44.33))
    for pid_, own_, why in ((P(8), ["TEST NOT AVAILABLE"], "a NOT AVAILABLE name"), (P(9), ["SEE 053-1"], "a SEE value"),
                            (P(10), ["TEST  DOUBLE"], "an unnormalized name")):
        t2 = json.loads(json.dumps(tiles2))
        t2.setdefault(kb, {"l": [], "t": {}})["t"][pid_] = own_
        try:
            map_data.verify_shards(t2, rows2, "JACKSON", supp, "053", boxes2, parcels2)
            check(False, f"NA4: verify_shards must refuse {why}")
        except map_data.Fail:
            pass
    t2 = json.loads(json.dumps(tiles2))
    t2[kb]["l"].append([PH, -90.8605, 44.3305, 1.0, "TEST ROAD"])
    try:
        map_data.verify_shards(t2, rows2, "JACKSON", supp, "053", boxes2, parcels2)
        check(False, "NA4: verify_shards must refuse a label on a placeholder ID")
    except map_data.Fail:
        pass
    tiles_e = map_data.name_shards(map_data.plan(rows, "JACKSON", _s([]), True)[0], boxes, labels, "053")
    try:
        map_data.verify_shards(tiles_e, rows, "JACKSON", _s([]), "053", boxes, parcels)
        map_data.verify_shards(tiles_e, rows, "JACKSON", None, "053", boxes, parcels)
        check(False, "NA4: verify_shards needs a removal list (supp None)")
    except map_data.Fail:
        pass
    try:
        map_data.verify_shards(tiles, rows, "JACKSON", _s([(P(3), "JACKSON")], pending=["JACKSON"]), "053", boxes, parcels)
        check(False, "NA4: verify_shards refuses a removal list with pending decoy sets")
    except map_data.Fail:
        pass
    # check_shards (assemble job) against the published names file; section counts; the staging folder.
    try:
        map_data.check_shards(tiles, {P(1): ["TEST ONE"], P(2): ["TEST TWO", "TEST TWO B"]}, "053")
        check(False, "NA4: check_shards refuses a parcel that isn't in the names file")
    except map_data.Fail:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "api"
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            plan = map_data.write_names_api(d, "123-2", "2026-12-07T12:00:00Z",
                                            {"053": (tiles, names), "081": ({"1-1": {"l": [], "t": {"FAKE": ["X"]}}}, {})}, "")
        idx = json.loads((d / "123-2" / "sections.json").read_text())
        got = sorted(p.relative_to(d / "123-2").as_posix() for p in (d / "123-2").rglob("*") if p.is_file())
        check(plan["counties"] == ["053"] and plan["files"] == len(got) == len(tiles) + 1 and plan["run"] == "123-2"
              and set(idx) == {"v", "run", "tiles", "sec"} and idx["run"] == "123-2"
              and all(v == ["053"] for v in idx["tiles"].values()) and set(idx["tiles"]) == set(tiles)
              and all(int(n) in (2, 3, 4) and all(int(k.split("-")[0]) % int(n) == 0 and int(k.split("-")[1]) % int(n) == 0
                                               for k in m) for n, m in idx["sec"].items())
              and json.loads((d / "123-2" / "053" / f"{k1}.json").read_text()) == tiles[k1]
              and "1 county left out" in log.getvalue() and not re.search(r"TEST|0539999|053|2028", log.getvalue()),
              f"NA4: write_names_api: shards per county and tile, sections.json in the Lambda's form, a county whose shards "
              f"fail the names file left out, totals-only log: {plan} {log.getvalue().strip()}")
        # NA4 v3 nit 2: a NAMES_COUNTIES county without shards (left out, restored, none built) -> a visible warning and
        # output names_missing=<n> for map-alert; a count only, never which county.
        mo = Path(tmp) / "miss-out"
        _go = os.environ.get("GITHUB_OUTPUT")
        os.environ["GITHUB_OUTPUT"] = str(mo)
        try:
            for exp_, api_, wd_, n_ in ((["053", "081"], {"053": (tiles, names)}, "", 1),
                                        (["053", "081"], {"053": (tiles, names), "081": ({"1-1": {"l": [], "t": {"FAKE": ["X"]}}}, {})}, "", 1),
                                        (["053"], {"053": (tiles, names)}, "", 0),
                                        (["053", "081"], {"053": (tiles, names)}, "removal-list problem", 0)):
                mo.write_text("")
                ml = io.StringIO()
                with contextlib.redirect_stdout(ml):
                    map_data.write_names_api(Path(tmp) / "m", "123-2", "2026-12-07T12:00:00Z", api_, wd_, exp_)
                check(f"names_missing={n_}\n" in mo.read_text() and (("::warning::" in ml.getvalue()) == bool(n_))
                      and not re.search(r"\b(053|081)\b|JACKSON|MONROE", ml.getvalue()),
                      f"NA4 v3: write_names_api warns about {n_} NAMES_COUNTIES county(ies) without shards (count only): "
                      f"{mo.read_text().strip()} {ml.getvalue().strip()}")
        finally:
            if _go is None:
                os.environ.pop("GITHUB_OUTPUT", None)
            else:
                os.environ["GITHUB_OUTPUT"] = _go
        with contextlib.redirect_stdout(log):
            wd = map_data.write_names_api(Path(tmp) / "w", "123-2", "2026-12-07T12:00:00Z", {"053": (tiles, names)},
                                          "removal-list problem")
        check(wd["counties"] == [] and wd["files"] == 1
              and json.loads((Path(tmp) / "w" / "123-2" / "sections.json").read_text())["tiles"] == {},
              "NA4: a removal-list problem withdraws every county from the names API (empty index, control lists none)")
        # names_publish on a fake aws CLI: stage, flip (If-Match, run order, older runs deleted), off.
        store, etag, cmds = {}, {"n": 0}, []

        def put(k, b):
            etag["n"] += 1
            store[k] = (b, f'"e{etag["n"]}"')

        def aws_(cmd):
            cmds.append(cmd)
            ok = lambda out="{}": types.SimpleNamespace(returncode=0, stdout=out, stderr="")
            err = lambda code: types.SimpleNamespace(returncode=255, stdout="", stderr=f"An error occurred ({code}) when calling")
            a = cmd[1:]
            arg = lambda n: a[a.index(n) + 1] if n in a else None
            if a[0] == "s3" and a[1] == "cp":
                src, dst = Path(a[2]), a[3].split("/", 3)[3]
                for p in src.rglob("*"):
                    if p.is_file():
                        put(dst + p.relative_to(src).as_posix(), p.read_bytes())
                return ok("")
            op = a[1]
            if op == "get-object":
                if arg("--key") not in store:
                    return err("NoSuchKey")
                Path(a[a.index("--key") + 2]).write_bytes(store[arg("--key")][0])
                return ok(json.dumps({"ETag": store[arg("--key")][1]}))
            if op == "put-object":
                k, cur = arg("--key"), store.get(arg("--key"))
                if ("--if-match" in a and (not cur or cur[1] != arg("--if-match"))) or ("--if-none-match" in a and cur):
                    return err("PreconditionFailed")
                put(k, Path(arg("--body")).read_bytes())
                return ok()
            if op == "list-objects-v2":
                return ok(json.dumps({"Contents": [{"Key": k} for k in store if k.startswith(arg("--prefix"))]}))
            if op == "delete-objects":
                for o in json.loads(Path(arg("--delete")[7:]).read_text())["Objects"]:
                    store.pop(o["Key"], None)
                return ok(json.dumps({}))
            return err("Unexpected")
        env = {k: os.environ.pop(k) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_OUTPUT") if k in os.environ}
        os.environ.update(GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="2", GITHUB_OUTPUT=str(Path(tmp) / "out"))
        plog = io.StringIO()
        pauses = []
        try:
            with contextlib.redirect_stdout(plog):
                put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
                put("names/100-1/sections.json", b"{}")
                put("names/100-1/053/1-1.json", b"{}")
                put("names/999-1/053/1-1.json", b"{}")   # a newer run's staging: never touched
                put("names/junk.json", b"{}")
                npub.stage(str(d), "wi-names-123456789012", run=aws_)
                outv = dict(ln.split("=", 1) for ln in (Path(tmp) / "out").read_text().splitlines())
                staged = sorted(k for k in store if k.startswith("names/123-2/"))
                npub.flip("wi-names-123456789012", outv["run"], outv["built"], outv["counties"].split(","),
                          run=aws_, pause=pauses.append)   # S92b: the count comes from the stage's marker object
            cj = json.loads(store["control.json"][0])
            check(outv["staged"] == "true" and set(outv) == {"staged", "run", "built", "counties"}
                  and len(staged) == plan["files"] + 1 and f"names/123-2/_staged-{plan['files']}" in staged
                  and cj == {"live": True, "run": "123-2", "built": "2026-12-07T12:00:00Z", "counties": ["053"]}
                  and pauses == [npub.FLIP_PAUSE] and not any(k.startswith("names/100-1/") for k in store)
                  and "names/junk.json" not in store and "names/999-1/053/1-1.json" in store
                  and all(k in store for k in staged),
                  f"NA4: names_publish stage + flip: staged objects counted, control written last with the Lambda's fields, "
                  f"older runs (and stray keys) deleted after the pause, a newer run's staging untouched: {cj}")
            put_ctl = [c_ for c_ in cmds if "put-object" in c_ and "control.json" in c_]
            check(len(put_ctl) == 1 and "--if-match" in put_ctl[-1],
                  "NA4: names_publish.flip writes control with If-Match on the ETag it read")
            # A newer names-off owns control: the flip stands down and removes its own staging.
            put("control.json", npub.control_bytes(False, "124-1", "2026-12-07T12:30:00Z", []))
            put("names/123-2/sections.json", b"{}")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=aws_, pause=pauses.append)
                check(False, "NA4: names_publish.flip must stand down under a newer names-off")
            except npub.Refused:
                pass
            check(not json.loads(store["control.json"][0])["live"] and "names/123-2/sections.json" not in store,
                  "NA4: a newer run's names-off beats an older publish (control stays off, the older staging is removed)")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.stage(str(d), "b", run=aws_)
                check(False, "NA4: names_publish.stage must refuse when a newer run owns control")
            except npub.Refused:
                pass
            check(not any(k.startswith("names/123-2/") for k in store), "NA4: a refused stage uploads nothing")
            # This run's own names-off (same run tag) also beats its publish.
            check(npub.stand_down({"live": False, "run": "123-2"}, "123-2") and not npub.stand_down({"live": True, "run": "123-1"}, "123-2")
                  and npub.stand_down({"live": True, "run": "124-1"}, "123-2") and not npub.stand_down(None, "123-2"),
                  "NA4: names_publish.stand_down: newer run or this run's names-off wins, older live run doesn't")
            # A names-off between the flip's read and write: the If-Match fails, control stays off.
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/123-2/sections.json", b"{}")
            real = aws_

            def racing(cmd):
                if "put-object" in cmd and "--if-match" in cmd:
                    put("control.json", npub.control_bytes(False, "124-1", "2026-12-07T12:30:00Z", []))
                return real(cmd)
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=racing, pause=pauses.append)
                check(False, "NA4: names_publish.flip must fail when control changes between its read and its write")
            except npub.Refused:
                check(False, "NA4: a racing names-off is a failure of the flip, not a stand-down")
            except npub.Fail:
                pass
            check(not json.loads(store["control.json"][0])["live"], "NA4: a names-off between read and write wins (If-Match)")
            # The kill switch: control off whatever was there (even a newer live run), every names/ object deleted.
            store.clear()
            put("control.json", npub.control_bytes(True, "200-1", "2026-12-07T12:00:00Z", ["053"]))
            for k in ("names/200-1/sections.json", "names/200-1/053/1-1.json", "names/100-1/053/2-2.json"):
                put(k, b"{}")
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=aws_, pause=pauses.append)
            co = json.loads(store["control.json"][0])
            check(co["live"] is False and co["run"] == "200-1" and co["counties"] == [] and set(co) == set(ctl)
                  and not any(k.startswith("names/") for k in store),
                  f"NA4: names_publish.off writes control off unconditionally (keeping a newer run's tag, so run order "
                  f"never goes backwards) and deletes every names/ object: {co}")
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=aws_, pause=pauses.append)
            check(json.loads(store["control.json"][0])["run"] == "200-1", "NA4: an older names-off keeps the newer run tag")
            # S68: the served-check withdraw (keep_newer) leaves a newer run's staging; the plain kill switch never does.
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-12-07T12:00:00Z", ["053"]))
            for k in ("names/200-1/053/1-1.json", "names/123-2/053/1-1.json", "names/100-1/053/2-2.json", "names/junk"):
                put(k, b"{}")
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=aws_, pause=pauses.append, keep_newer=True)
            check(sorted(k for k in store if k.startswith("names/")) == ["names/200-1/053/1-1.json"]
                  and json.loads(store["control.json"][0])["live"] is False,
                  "S68: names_publish.off(keep_newer=True) switches control off and deletes every names/ object except a "
                  "newer run's staging")
            # ... and a control that names a newer run (a flip that landed first) is left: nothing written or deleted.
            put("control.json", npub.control_bytes(True, "200-1", "2026-12-07T12:00:00Z", ["053"]))
            put("names/100-1/053/2-2.json", b"{}")
            with contextlib.redirect_stdout(plog):
                got = npub.off("b", "123-2", run=aws_, pause=pauses.append, keep_newer=True)
            check(got == "left" and json.loads(store["control.json"][0])["live"] is True and "names/100-1/053/2-2.json" in store,
                  f"PR 85 review: names_publish.off(keep_newer=True) leaves a newer run's live control alone: {got}")
            # A newer flip between the read and the write: the If-Match fails, the re-read sees it, left.
            put("control.json", npub.control_bytes(True, "100-1", "2026-12-07T12:00:00Z", ["053"]))

            def flip_first(cmd):
                if "put-object" in cmd and "control.json" in cmd and "--if-match" in cmd:
                    put("control.json", npub.control_bytes(True, "200-1", "2026-12-07T12:30:00Z", ["053"]))
                return aws_(cmd)
            with contextlib.redirect_stdout(plog):
                got = npub.off("b", "123-2", run=flip_first, pause=pauses.append, keep_newer=True)
            check(got == "left" and json.loads(store["control.json"][0])["run"] == "200-1"
                  and json.loads(store["control.json"][0])["live"] is True,
                  f"PR 85 review: a newer flip that lands during the served-check withdraw wins (no unconditional write): {got}")
            # A missing control.json can read as AccessDenied (the role lists names/ only): treated as missing, and the
            # flip then writes with If-None-Match, so an existing control is never overwritten blindly.
            def denied(cmd):   # S3 answers 403 for a MISSING key when the role can't list it
                if "get-object" in cmd and "control.json" not in store:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) when")
                return aws_(cmd)

            def deny_all(cmd):   # the role can't read control.json at all: an IAM fault
                if "get-object" in cmd:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) when")
                return aws_(cmd)
            store.clear()
            put("names/123-2/sections.json", b"{}")
            cmds.clear()
            with contextlib.redirect_stdout(plog):
                npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=denied, pause=pauses.append)
            check(json.loads(store["control.json"][0])["live"] is True
                  and any("--if-none-match" in c_ for c_ in cmds if "put-object" in c_),
                  "NA4: first publish: control unreadable as AccessDenied counts as missing, written with If-None-Match")
            put("control.json", npub.control_bytes(False, "124-1", "2026-12-07T12:30:00Z", []))
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=deny_all, pause=pauses.append)
                check(False, "NA4: a flip that can't read an existing control must not overwrite it")
            except npub.Fail as e:
                check("IAM fault" in str(e) and "changed while publishing" not in str(e),
                      f"NA4 fix 6: AccessDenied on an existing control is reported as an IAM fault, not a race: {e}")
            check(json.loads(store["control.json"][0])["live"] is False, "NA4: If-None-Match keeps an existing off control")
            check(not any(k.startswith("names/123-2/") for k in store),
                  "NA4: a flip refused by an unreadable existing control removes this run's staged objects")
            # Fix 6: AccessDenied on the post-pause re-read (control was just written) fails instead of skipping the deletes.
            store.clear()
            put("names/123-2/sections.json", b"{}")
            put("names/100-1/053/1-1.json", b"{}")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=deny_all, pause=pauses.append)
                check(False, "NA4 fix 6: a 403 on the post-flip control read must fail (old runs not deleted)")
            except npub.Fail as e:
                check("IAM fault" in str(e), f"NA4 fix 6: post-flip AccessDenied names the IAM fault: {e}")

            def stuck(cmd):
                if "delete-objects" in cmd:
                    return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"Errors": [{"Key": "x"}]}))
                return aws_(cmd)
            put("names/300-1/053/1-1.json", b"{}")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.off("b", "123-2", run=stuck, pause=pauses.append)
                check(False, "NA4: names_publish.off goes red when names objects remain")
            except npub.Fail:
                pass
            check(not json.loads(store["control.json"][0])["live"], "NA4: names-off writes control off before deleting")
            # Off ordering: control off is written before the first delete (live control, deletes stuck).
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/100-1/053/1-1.json", b"{}")
            cmds.clear()
            try:
                with contextlib.redirect_stdout(plog):
                    npub.off("b", "123-2", run=lambda c_: (cmds.append(c_), stuck(c_))[1], pause=pauses.append)
            except npub.Fail:
                pass
            ops = [c_[2] for c_ in cmds if c_[1] == "s3api"]
            check("put-object" in ops and "delete-objects" in ops and ops.index("put-object") < ops.index("delete-objects"),
                  f"NA4: names-off writes control off before its first delete: {ops}")
            # Off with an unreadable control (not 403): still switched off, with this run's tag.
            def broken_read(cmd):
                if "get-object" in cmd:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (InternalError) when")
                return aws_(cmd)
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=broken_read, pause=pauses.append)
            co = json.loads(store["control.json"][0])
            check(co["live"] is False and co["run"] == "123-2", f"NA4: names-off with an unreadable control still writes off: {co}")
            # Unreadable control but a newer run staged/live in names/: the off tag is that newer run (order never goes back).
            store.clear()
            put("control.json", npub.control_bytes(True, "300-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/300-1/053/1-1.json", b"{}")
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=deny_all, pause=pauses.append)
            co = json.loads(store["control.json"][0])
            check(co["live"] is False and co["run"] == "300-1" and not any(k.startswith("names/") for k in store),
                  f"NA4: names-off with an unreadable control keeps the newest run seen under names/: {co}")
            # Control write fails AND the listing fails: still KILL SWITCH INCOMPLETE (not a bare list error).
            def nothing_works(cmd):
                if "put-object" in cmd or "list-objects-v2" in cmd:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) when")
                return aws_(cmd)
            try:
                with contextlib.redirect_stdout(plog):
                    npub.off("b", "123-2", run=nothing_works, pause=pauses.append)
                check(False, "NA4: names-off with no rights at all must fail")
            except npub.Fail as e:
                check("KILL SWITCH INCOMPLETE" in str(e), f"NA4: a failed control write is always reported as incomplete: {e}")
            # Fix 3: the control write fails -> every delete is still attempted, then it fails (KILL SWITCH INCOMPLETE).
            def no_put(cmd):
                if "put-object" in cmd:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) when")
                return aws_(cmd)
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/100-1/053/1-1.json", b"{}")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.off("b", "123-2", run=no_put, pause=pauses.append)
                check(False, "NA4 fix 3: names-off must fail when control can't be switched off")
            except npub.Fail as e:
                check("KILL SWITCH INCOMPLETE" in str(e) and not any(k.startswith("names/") for k in store),
                      f"NA4 fix 3: a failed control write still deletes every names object, then fails: {e}")
            # Fix 4: a stand-down whose cleanup leaves objects fails (not a green Refused).
            store.clear()
            put("control.json", npub.control_bytes(False, "124-1", "2026-12-07T12:30:00Z", []))
            put("names/123-2/sections.json", b"{}")
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=stuck, pause=pauses.append)
                check(False, "NA4 fix 4: a refused flip whose cleanup leaves objects must fail")
            except npub.Refused:
                check(False, "NA4 fix 4: a refused flip whose cleanup leaves objects must fail, not stand down green")
            except npub.Fail:
                pass
            # Flip completeness: the staged count off by one, or sections.json missing -> Fail, control unchanged. S92b
            # (files_ None: the count from the stage marker): no marker, two markers, or a marker one object off.
            for files_, keys_, why in ((2, ("names/123-2/sections.json",), "an object short"),
                                       (1, ("names/123-2/053/1-1.json",), "sections.json missing"),
                                       (None, ("names/123-2/sections.json",), "no stage marker"),
                                       (None, ("names/123-2/sections.json", "names/123-2/_staged-2"), "a marker an object off"),
                                       (None, ("names/123-2/sections.json", "names/123-2/_staged-1", "names/123-2/_staged-0"),
                                        "two markers")):
                store.clear()
                put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
                before = store["control.json"]
                for k in keys_:
                    put(k, b"{}")
                try:
                    with contextlib.redirect_stdout(plog):
                        npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], files_, run=aws_, pause=pauses.append)
                    check(False, f"NA4: flip must refuse incomplete staging ({why})")
                except npub.Refused:
                    check(False, f"NA4: incomplete staging ({why}) is a failure")
                except npub.Fail:
                    pass
                check(store["control.json"] == before, f"NA4: incomplete staging ({why}) leaves control unchanged")
            # The post-pause re-read: a names-off during the pause means older runs are left to it (not deleted here).
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/123-2/sections.json", b"{}")
            put("names/100-1/053/1-1.json", b"{}")
            with contextlib.redirect_stdout(plog):
                npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=aws_,
                          pause=lambda t: put("control.json", npub.control_bytes(False, "124-1", "2026-12-07T12:30:00Z", [])))
            check("names/100-1/053/1-1.json" in store and not json.loads(store["control.json"][0])["live"],
                  "NA4: after the pause flip re-reads control and deletes nothing if it changed")
            # Stage: an upload that loses a file -> Fail, the staging removed.
            store.clear()

            def lossy(cmd):
                r_ = aws_(cmd)
                if cmd[1] == "s3" and cmd[2] == "cp":
                    store.pop(next(k for k in sorted(store) if k.endswith("sections.json")))
                return r_
            try:
                with contextlib.redirect_stdout(plog):
                    npub.stage(str(d), "b", run=lossy)
                check(False, "NA4: stage must fail when an upload loses a file")
            except npub.Refused:
                check(False, "NA4: a lossy upload is a failure")
            except npub.Fail:
                pass
            check(not any(k.startswith("names/") for k in store), "NA4: a failed stage removes what it uploaded")
            # Stage race (merger blocker 2): a names-off lands while the upload runs (control off, its deletes already
            # done) -> the upload is taken back and the stage fails, so no names object outlives the kill switch.
            for ctl0, off_tag_ in ((None, "130-1"), (npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]), "100-1"),
                                   (npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]), "130-1")):
                store.clear()
                if ctl0:
                    put("control.json", ctl0)

                def racy(cmd, tag_=off_tag_):
                    r_ = aws_(cmd)
                    if cmd[1] == "s3" and cmd[2] == "cp":
                        put("control.json", npub.control_bytes(False, tag_, "2026-12-07T12:10:00Z", []))
                    return r_
                try:
                    with contextlib.redirect_stdout(plog):
                        npub.stage(str(d), "b", run=racy)
                    check(False, f"NA4: a stage overtaken by a names-off ({off_tag_}) must fail")
                except npub.Fail:
                    pass
                check(not any(k.startswith("names/") for k in store),
                      f"NA4: a names-off during the upload ({off_tag_}) leaves no names object behind")
            # An unchanged live control after the upload: staged as normal.
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            with contextlib.redirect_stdout(plog):
                npub.stage(str(d), "b", run=aws_)
            check(any(k.startswith("names/123-2/") for k in store), "NA4: stage with an unchanged control keeps its upload")
            # NA4 v3 nit 3: the listing after the upload fails -> the stage still deletes every key it may have written.
            for fail_at in (1, 2):   # the first listing (count check), or the one after a names-off was seen
                store.clear()
                put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
                lists = {"n": 0}

                def nolist(cmd, fail_at=fail_at):
                    if "list-objects-v2" in cmd:
                        lists["n"] += 1
                        if lists["n"] >= fail_at:
                            return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (SlowDown) x")
                    r_ = aws_(cmd)
                    if fail_at == 2 and cmd[1] == "s3" and cmd[2] == "cp":
                        put("control.json", npub.control_bytes(False, "130-1", "2026-12-07T12:10:00Z", []))
                    return r_
                try:
                    with contextlib.redirect_stdout(plog):
                        npub.stage(str(d), "b", run=nolist)
                    check(False, f"NA4 v3: a stage whose listing fails ({fail_at}) must fail")
                except npub.Refused:
                    check(False, f"NA4 v3: a failed listing ({fail_at}) is a failure, not a stand-down")
                except npub.Fail:
                    pass
                check(not any(k.startswith("names/") for k in store),
                      f"NA4 v3: a failed listing after the upload ({fail_at}) still deletes every uploaded object")
            # NA4 v3 nit 4: control written, then the re-read after the pause fails -> the error says it was SWITCHED
            # (cleanup only) and the step outputs switched=true, so names-publish reports flip-cleanup, not a failed switch.
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            put("names/123-2/sections.json", b"{}")
            put("names/100-1/053/1-1.json", b"{}")
            (Path(tmp) / "out").write_text("")
            gets = {"n": 0}

            def noreread(cmd):
                if "get-object" in cmd:
                    gets["n"] += 1
                    if gets["n"] == 2:
                        return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (InternalError) x")
                return aws_(cmd)
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=noreread, pause=pauses.append)
                check(False, "NA4 v3: a failed re-read after the switch must still fail (older runs not deleted)")
            except npub.Refused:
                check(False, "NA4 v3: a failed re-read after the switch is a failure")
            except npub.Fail as e:
                check(str(e).startswith("SWITCHED, but control couldn't be re-read") and json.loads(store["control.json"][0])["run"] == "123-2"
                      and "switched=true" in (Path(tmp) / "out").read_text(),
                      f"NA4 v3: a failed re-read after the switch says SWITCHED (cleanup only) and outputs switched=true: {e}")
            # A flip that fails before control is written never outputs switched=true.
            (Path(tmp) / "out").write_text("")
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            try:
                with contextlib.redirect_stdout(plog):
                    npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=aws_, pause=pauses.append)
            except npub.Fail:
                pass
            check("switched" not in (Path(tmp) / "out").read_text(),
                  "NA4 v3: a flip that never wrote control doesn't output switched=true")
            # Off keeps the newest tag when a flip lands between its read and its write (conditional write, re-read).
            store.clear()
            put("control.json", npub.control_bytes(True, "100-1", "2026-11-30T12:00:00Z", ["053"]))
            flipped = []

            def flip_between(cmd):
                if "put-object" in cmd and "control.json" in cmd and not flipped:
                    flipped.append(1)
                    put("control.json", npub.control_bytes(True, "200-1", "2026-12-07T12:00:00Z", ["053"]))
                return aws_(cmd)
            with contextlib.redirect_stdout(plog):
                npub.off("b", "123-2", run=flip_between, pause=pauses.append)
            co = json.loads(store["control.json"][0])
            check(co["live"] is False and co["run"] == "200-1",
                  f"NA4: names-off never rewinds the run tag over a flip that lands between its read and write: {co}")
            # Stage: a first publish (control missing reads as 403) still stages; a plan whose count doesn't match the folder,
            # or a folder from another run, is refused.
            store.clear()
            with contextlib.redirect_stdout(plog):
                npub.stage(str(d), "b", run=denied)
            check(any(k.startswith("names/123-2/") for k in store), "NA4: stage tolerates a 403 on a missing control (first publish)")
            store.clear()
            pj_ = json.loads((d / "plan.json").read_text())
            for mut_, why in ((dict(pj_, files=pj_["files"] + 1), "a plan count that doesn't match the folder"),
                              (dict(pj_, run="123-1"), "a folder of another run")):
                (d / "plan.json").write_text(json.dumps(mut_))
                if mut_["run"] != pj_["run"]:
                    shutil.copytree(d / pj_["run"], d / mut_["run"])
                try:
                    with contextlib.redirect_stdout(plog):
                        npub.stage(str(d), "b", run=aws_)
                    check(False, f"NA4: stage must refuse {why}")
                except npub.Refused:
                    check(False, f"NA4: stage: {why} is a failure")
                except npub.Fail:
                    pass
                shutil.rmtree(d / "123-1", ignore_errors=True)
            (d / "plan.json").write_text(json.dumps(pj_))
            check(not store, "NA4: a refused stage uploads nothing")
            # A malformed control (no run tag) doesn't block a flip; If-Match on what was read still guards it.
            store.clear()
            put("control.json", b'{"live": true, "run": "garbage"}')
            put("names/123-2/sections.json", b"{}")
            with contextlib.redirect_stdout(plog):
                npub.flip("b", "123-2", "2026-12-07T12:00:00Z", ["053"], 1, run=aws_, pause=pauses.append)
            check(json.loads(store["control.json"][0])["run"] == "123-2", "NA4: a malformed control is replaced by a flip")
            # main(): --flip only for this run's staging (API_RUN); the object count only from the stage marker (S92b).
            # (another run's complete staging: only the API_RUN check stops it)
            store.clear()
            put("names/999-1/sections.json", b"{}")
            put("names/999-1/_staged-1", b"")
            put("names/123-2/sections.json", b"{}")   # this run's staging without its marker
            os.environ.update(NAMES_BUCKET="b", API_RUN="999-1", API_COUNTIES="053", API_BUILT="2026-12-07T12:00:00Z")
            with contextlib.redirect_stdout(plog):
                rc_other = npub.main(["--flip"], run=aws_)
                os.environ["API_RUN"] = "123-2"
                rc_files = npub.main(["--flip"], run=aws_)
            check("control.json" not in store, "NA4: --flip with another run's API_RUN (or no stage marker) writes no control")
            for k in ("NAMES_BUCKET", "API_RUN", "API_COUNTIES", "API_BUILT"):
                os.environ.pop(k, None)
            check(rc_other == 1 and rc_files == 1, "NA4: names_publish --flip refuses another run's API_RUN or a staging without its marker")
        finally:
            for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_OUTPUT"):
                os.environ.pop(k, None)
            os.environ.update(env)
        check(not re.search(r"wi-names(?!-publish role)|names/|053|2028|TEST|0539999|123456789012", plog.getvalue()),
              f"NA4: names_publish logs counts only (no bucket, key, county, tile, ID or name): {plog.getvalue()[:300]}")
    # The map pipeline: shards travel in the fragment (owner-derived: swept like names.json), and the assemble job stages
    # the counties whose names file it publishes; a removal-list problem withdraws all; names off stages nothing.
    import mapdata_s3 as ms
    check(map_data.FRAG_RE.fullmatch("shards.json") and "shards.json" in ms.NAMES_FRAG,
          "NA4: shards.json is a fragment file and the names sweep deletes it")

    def run_na4(supp, live=True, fail=(), names=("053", "081")):
        tmp = Path(_tf.mkdtemp())
        frags, api = tmp / "frags", tmp / "api"
        for fips in ("053", "081"):
            _mbc1b_run(["--counties", fips, "--fragment", str(frags / fips)], _site2(), supp, live, names, fail)
        st, lg = _mbc1b_run(["--assemble", str(frags), "--out", str(tmp / "out"), "--names-api", str(api)], _site2(),
                            None, live, names)
        pl = json.loads((api / "plan.json").read_text()) if (api / "plan.json").is_file() else None
        return st, lg, pl, frags
    st, lg, pl, frags = run_na4(_sv)
    check(st == ["map_status=ok", "names_missing=0"] and pl and pl["counties"] == ["053", "081"] and pl["run"] == "123-1"
          and (frags / "053" / "shards.json").is_file() and "names API: staged" in lg,
          f"NA4: the matrix stages the names API for every county whose names file it publishes: {st} {pl}")
    st, lg, pl, _ = run_na4(_s([("FAKE99", "JACKSON")]))
    check(st == ["map_status=names-withheld", "names_missing=0"] and pl and pl["counties"] == [] and "none (removal-list problem" in lg,
          f"NA4: a removal-list problem withdraws every county from the names API: {pl}")
    st, lg, pl, _ = run_na4(_sv, fail=("MONROE",))
    check(pl and pl["counties"] == ["053"], f"NA4: a county restored from its last good copy isn't in the names API: {pl}")
    st, lg, pl, frags = run_na4(_sv, live=False)
    check(pl is None and not (frags / "053" / "shards.json").exists(), "NA4: names off: no shards, nothing staged")
    saved_ns = map_data.name_shards
    map_data.name_shards = lambda n_, b_, l_, f_: dict(saved_ns(n_, b_, l_, f_), **(
        {"1-1": {"l": [], "t": {"0811A": ["MONROE M"]}}} if f_ == "081" else {}))
    try:
        st, lg, pl, frags = run_na4(_s([("FAKE01", "JACKSON"), ("0811A", "MONROE")]))
    finally:
        map_data.name_shards = saved_ns
    check(pl and pl["counties"] == ["053"] and not (frags / "081" / "shards.json").exists()
          and (frags / "053" / "shards.json").exists(),
          f"NA4: verify_shards in the county build stops shards holding a removed parcel (that county is left out): {pl}")
    st, lg, pl, _ = run_na4(_sv, names=("053",))
    check(pl and pl["counties"] == ["053"], f"NA4: only NAMES_COUNTIES are staged: {pl}")
    # Workflows: names-off (pages.yml) runs without needs or a concurrency group whenever NAMES_LIVE isn't true; pages.yml
    # has no workflow-level concurrency (it would hold names-off behind a map build); names-publish holds the group.
    no = pj["names-off"]
    check("if: vars.NAMES_LIVE != 'true'" in no and "needs:" not in no and "concurrency:" not in no
          and "python3 tools/names_publish.py --off" in no and "id-token: write" in no and "::notice::" in no
          and re.search(r"timeout-minutes: [1-5]\n", no) and "steps.gate.outputs.ready == 'true'" in no.split("uses: aws-actions/")[0].rsplit("- ", 1)[-1],
          "NA4: pages.yml names-off: no needs, no concurrency group, only while NAMES_LIVE isn't true, gated on the names "
          "secrets (notice), runs names_publish.py --off within 5 minutes")
    check(not re.search(r"^concurrency:", pages_yml, re.M) and "concurrency:\n      group: pages\n      cancel-in-progress: false" in pj["map"]
          and "needs.map.result != 'cancelled'" in pj["map-s3"],
          "NA4: pages.yml: the pages concurrency group is on the map job (not the workflow), so names-off never waits")
    check("names_missing: ${{ steps.map.outputs.names_missing }}" in mj["assemble"]
          and "value: ${{ jobs.assemble.outputs.names_missing }}" in map_yml
          and "NMISS: ${{ needs.map.outputs.names_missing }}" in pj["map-alert"]
          and "names_thin: ${{ steps.map.outputs.names_thin }}" in mj["assemble"]   # S92c
          and "value: ${{ jobs.assemble.outputs.names_thin }}" in map_yml
          and "NTHIN: ${{ needs.map.outputs.names_thin }}" in pj["map-alert"]
          and "SWITCHED: ${{ steps.sw.outputs.switched }}" in mj["names-publish"]
          and 'a.api, withdraw, [c["fips"] for c in todo if c["fips"] in names_fips])' in _md,
          "NA4 v3: names_missing (NAMES_COUNTIES without shards) and switched reach map-alert / the switch result")
    npj = mj["names-publish"]
    check("needs: assemble" in npj and "group: names-publish\n      cancel-in-progress: false" in npj
          and 'python3 tools/names_publish.py "--$MODE"' in npj
          and 'if [ "${NAMES_LIVE:-false}" != "true" ]; then echo "mode=off"' in npj
          and 'elif [ "$STAGED" = "true" ]; then echo "mode=flip"' in npj
          and "STAGED: ${{ needs.assemble.outputs.names_staged }}" in npj,
          "NA4: map-data.yml names-publish: concurrency group names-publish, flips a staged run, else the kill switch while names are off")
    asm = mj["assemble"]
    check('napi="$RUNNER_TEMP/names-api"' in asm and '--names-api "$napi"' in asm and 'rm -rf "$RUNNER_TEMP/names-api"' in asm
          and asm.index("name: Delete the full map data") < asm.index("role-to-assume: ${{ secrets.NAMES_PUBLISH_ROLE_ARN }}")
          < asm.index("names_publish.py --stage") and "steps.s3.outcome == 'success'" in asm.split("Stage the names API")[0].rsplit("- ", 1)[-1] and "unset-current-credentials: true" in asm.split("role-to-assume: ${{ secrets.NAMES_PUBLISH_ROLE_ARN }}")[1].split(chr(10) + "      - ")[0]
          and asm.split("- name: Delete the names API folder", 1)[1].lstrip().startswith("if: always()"),
          "NA4: assemble: names API staged outside the map data, after the map publish and sweeps, with the names role "
          "replacing the map-data role; the staging folder deleted with if: always()")
    _wfs = {f.name: f.read_text(encoding="utf-8") for f in (ROOT / ".github" / "workflows").glob("*.yml")}
    users = sorted(f"{w} {j}" for w, y in (("pages.yml", pj), ("map-data.yml", mj)) for j, t in y.items()
                   if "role-to-assume: ${{ secrets.NAMES_PUBLISH_ROLE_ARN }}" in t)
    check(users == ["map-data.yml assemble", "map-data.yml names-publish", "pages.yml names-off", "pages.yml names-served"]
          and all("NAMES_PUBLISH_ROLE_ARN" not in y and "NAMES_BUCKET" not in y for w, y in _wfs.items()
                  if w not in ("pages.yml", "map-data.yml")),
          f"NA4: only map-data assemble / names-publish and pages names-off / names-served use the names publish role: {users}")
    # Every names step is behind its secrets gate (names-off, names-publish; assemble's behind ngate).
    for jn, jt, g in (("names-off", no, "steps.gate.outputs.ready == 'true'"), ("names-publish", npj, "steps.gate.outputs.ready == 'true'"),
                      ("names-served", pj["names-served"], "steps.gate.outputs.ready == 'true'")):
        steps_ = re.split(r"\n      - ", jt.split("steps:", 1)[1])[1:]
        check(all(g in st_ for st_ in steps_ if "id: gate" not in st_ and "id: res" not in st_),
              f"NA4: every {jn} step after the gate runs only when the names secrets are set")
    asteps = re.split(r"\n      - ", asm.split("steps:", 1)[1])
    check(all("steps.ngate.outputs.ready == 'true'" in st_ or "steps.ncreds.outcome == 'success'" in st_
              for st_ in asteps if ("role-to-assume: ${{ secrets.NAMES_PUBLISH_ROLE_ARN" in st_ or "names_publish.py" in st_)),
          "NA4: assemble's names role and stage steps run only behind the names gate")
    # NA4 v3 blocker: a failed names-off is reported by names-off-alert, which needs ONLY names-off (never the map job,
    # which can wait up to ~150 min in the pages group) and runs whatever names-off's result; map-alert needs only map.
    noa = pj.get("names-off-alert", "")
    _nh = noa.split("steps:", 1)[0]
    check(re.search(r"^    needs: names-off$", _nh, re.M) and "needs.map" not in noa and "if: ${{ always() }}" in _nh
          and re.search(r"timeout-minutes: [1-5]\n", _nh) and re.search(r"^    needs: \[map, names-served\]$", pj["map-alert"], re.M)
          and "ran: ${{ steps.gate.outputs.ready }}" in no and "RAN: ${{ needs.names-off.outputs.ran }}" in noa
          and "names-off" not in pj["map-alert"].split("steps:", 1)[0],
          "NA4 v3: names-off-alert needs only names-off and always runs (a kill-switch failure is reported within minutes, "
          "not after a map build); map-alert no longer waits on names-off")
    _ma = pages_yml[pages_yml.index("\n  map-alert:"):]
    _cond = re.search(r"\n    if: \$\{\{ (.+) \}\}\n", _ma.split("steps:", 1)[0]).group(1)

    def gh_if(cond, names_off, mapjob, run_cancelled):
        e_ = (cond.replace("needs.names-off.result", repr(names_off)).replace("needs.map.result", repr(mapjob))
              .replace("!cancelled()", "(not RC)").replace("cancelled()", "RC").replace("always()", "True")
              .replace("&&", " and ").replace("||", " or "))
        check(re.fullmatch(r"[\w'() =!-]*", e_ := e_.replace("!=", " != ")) is not None, f"NA4: map-alert if parses: {e_}")
        return eval(e_, {"RC": run_cancelled, "True": True})
    _scond = re.search(r"\n    if: \$\{\{ (.+) \}\}\n", pj["map-s3"].split("steps:", 1)[0]).group(1)
    for mj_, rc_, want in (("cancelled", True, False), ("cancelled", False, False), ("failure", False, True),
                           ("success", False, True), ("success", True, False), ("skipped", False, False)):
        check(gh_if(_cond, "n/a", mj_, rc_) is want, f"NA4: map-alert runs={want} when map={mj_}, run cancelled={rc_}")
        check(gh_if(_scond, "n/a", mj_, rc_) is want, f"e48: map-s3 runs={want} when map={mj_}, run cancelled={rc_}")
    _ncond = (re.search(r"\n    if: \$\{\{ (.+) \}\}\n", _nh) or re.match("(.*)", "False")).group(1)
    for nf, rc_ in (("failure", True), ("failure", False), ("cancelled", True), ("success", False), ("skipped", False)):
        check(gh_if(_ncond, nf, "n/a", rc_) is True,
              f"NA4 v3: names-off-alert runs when names-off={nf}, run cancelled={rc_}")
    bash = shutil.which("bash")
    if bash:
        def sh(script, env):
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "out"
                r = run_bash(bash, script, {**os.environ, "GITHUB_OUTPUT": str(out), **env})
                return r.returncode, r.stdout, out.read_text() if out.exists() else ""
        gates = [run_blocks(t[t.index("Names API configured?"):])[0] for t in (no, npj, asm)]
        for gs in gates:
            c1 = sh(gs, {"NAMES_ROLE": "", "NAMES_BUCKET": "", "NAMES_API": "configured"})
            c2 = sh(gs, {"NAMES_ROLE": "", "NAMES_BUCKET": "", "NAMES_API": ""})
            c3 = sh(gs, {"NAMES_ROLE": "r", "NAMES_BUCKET": "b", "NAMES_API": ""})
            check(c1[0] == 1 and "::error::" in c1[1] and c2[0] == 0 and "ready=false" in c2[2] and "::notice::" in c2[1]
                  and c3[0] == 0 and "ready=true" in c3[2],
                  "NA4 fix 2: names gates fail when NAMES_API=configured and the secrets are empty, skip with a notice otherwise")
        nres = run_blocks(asm[asm.index("name: Names API stage result"):])[0]
        base_ = {"NAMES_LIVE": "true", "NGATE": "success", "NREADY": "true", "GATE": "true", "S3OUT": "success",
                 "CREDS": "success", "STAGE": "success", "STAGED": "true"}
        for env_, rc_, word in (({}, 0, "staged"), ({"STAGE": "failure"}, 1, "failure"), ({"CREDS": "failure"}, 1, "failure"),
                                ({"STAGED": ""}, 0, "nothing"), ({"S3OUT": "failure"}, 0, "not-run"),
                                ({"NGATE": "failure", "NREADY": ""}, 1, "misconfigured"), ({"NAMES_LIVE": "false"}, 0, "off")):
            r_ = sh(nres, {**base_, **env_})
            check(r_[0] == rc_ and f"names_stage={word}" in r_[2],
                  f"NA4 fix 1: the stage result {env_} -> {word}, exit {rc_} (a failed stage turns the run red): got {r_[0]} {r_[2]}")
        sres = run_blocks(npj[npj.index("name: Names API switch result"):])[0]
        for env_, word in (({"GATEO": "failure"}, "misconfigured"), ({"GATEO": "success", "READY": "true", "NAMES_LIVE": "true"}, "error"),
                           ({"GATEO": "success", "READY": "true"}, "off-error"),
                           ({"GATEO": "success", "READY": "false"}, "skipped"),
                           ({"GATEO": "success", "READY": "true", "MODE": "flip", "SW": "failure"}, "flip-failure"),
                           ({"GATEO": "success", "READY": "true", "MODE": "flip", "SW": "failure", "SWITCHED": "true"}, "flip-cleanup"),
                           ({"GATEO": "success", "READY": "true", "MODE": "flip", "SW": "success", "SWITCHED": "true"}, "flip-success"),
                           ({"GATEO": "success", "READY": "true", "MODE": "flip", "SW": "cancelled", "SWITCHED": "true"}, "flip-cleanup"),
                           ({"GATEO": "success", "READY": "true", "MODE": "flip", "SW": "cancelled"}, "flip-cancelled"),
                           ({"GATEO": "success", "READY": "true", "MODE": "off", "SW": "cancelled"}, "off-cancelled")):
            r_ = sh(sres, {"READY": "", "MODE": "", "SW": "", "SWITCHED": "", "NAMES_LIVE": "false", **env_})
            check(f"result={word}" in r_[2], f"NA4: the switch result {env_} -> {word}: got {r_[2]}")
        alert = run_blocks(pages_yml[pages_yml.index("\n  map-alert:"):])[0]
        stub = 'gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then echo ""; fi; return 0; }\n'
        ab = {"GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1", "GH_TOKEN": "x",
              "SIMULATED": "", "MAPJOB": "success", "SWEEP": "success", "S3": "success", "PULL": "success", "LIFECYCLE": "ok",
              "REFUSED": "", "STATUS": "ok", "NMISS": "", "NSTAGE": "", "NSWITCH": ""}
        with tempfile.TemporaryDirectory() as td:
            for env_, want, nowant in (({"NSWITCH": "off-failure", "MAPJOB": "failure"}, "KILL SWITCH INCOMPLETE", "crashed"),
                                       ({"NMISS": "1"}, "1 county(ies) in NAMES_COUNTIES got no names API shards", None),
                                       ({"NTHIN": "2"}, "Names health: in 2 county(ies) in NAMES_COUNTIES", None),   # S92c
                                       ({"NSWITCH": "flip-cleanup", "MAPJOB": "failure"}, "Names API switched to this run, but", "switch failed"),
                                       ({"NSTAGE": "failure", "MAPJOB": "failure"}, "Names API stage failed", "crashed"),
                                       ({"NSWITCH": "flip-failure", "MAPJOB": "failure"}, "Names API switch failed", "crashed"),
                                       ({"NSTAGE": "misconfigured", "MAPJOB": "failure"}, "misconfigured", "crashed"),
                                       ({"NSWITCH": "off-cancelled"}, "KILL SWITCH INCOMPLETE", None),
                                       ({"NSWITCH": "error", "MAPJOB": "failure"}, "Names API switch failed", "crashed"),
                                       ({"NSWITCH": "misconfigured", "MAPJOB": "failure"}, "misconfigured", "crashed"),
                                       ({"NSWITCH": "off-error", "MAPJOB": "failure"}, "KILL SWITCH INCOMPLETE", "switch failed")):
                log_ = Path(td) / "log"
                log_.unlink(missing_ok=True)
                r_ = sh(stub + alert, {**ab, **env_, "LOG": str(log_)})
                got = log_.read_text() if log_.exists() else ""
                check(r_[0] == 0 and "GH issue create" in got and want in got and (nowant is None or nowant not in got),
                      f"NA4 fix 5: map-alert reports {env_} as '{want}' (and never as a map_data.py crash)")
            log_ = Path(td) / "log"
            log_.unlink(missing_ok=True)
            r_ = sh(stub + alert, {**ab, "NSWITCH": "flip-success", "NSTAGE": "staged", "NMISS": "0", "NTHIN": "0", "LOG": str(log_)})
            check(r_[0] == 0 and "map data: ok" in r_[1], "NA4 fix 5: map-alert stays quiet for a good names API run")
            # S92d: names health has its own issue ("Map data: names health"), opened, edited and closed apart from
            # "Map data build failing". Fake gh: an open issue's number per title (HOPEN health, MOPEN build).
            stub_h = ('gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then '
                      'case "$*" in *"names health"*) [ -z "$HFAIL" ] || return 1; echo "$HOPEN" ;; *) echo "$MOPEN" ;; '
                      'esac; fi; return 0; }\n')
            hb_ = {**ab, "CWD": "fresh", "NSWITCH": "flip-success", "NSTAGE": "staged", "NMISS": "0", "NSERVED": "ok",
                   "NAMESLIVE": "true"}
            _hbad = []
            for env_, want, nowant, okrun in (
                    ({"NTHIN": "2"}, ["GH issue create -R o/r --title Map data: names health", "Names health: in 2 county(ies)"],
                     ["--title Map data build failing", "GH issue close"], True),
                    ({"NTHIN": "2", "HOPEN": "5", "MOPEN": "7"}, ["GH issue edit 5", "GH issue close 7"],
                     ["issue create", "issue close 5"], True),   # #114: the build issue closes, health moves out
                    ({"NTHIN": "0", "HOPEN": "5"}, ["GH issue close 5"], ["issue create", "issue edit"], True),
                    ({"NTHIN": "", "HOPEN": "5"}, ["GH issue close 5"], ["issue create"], True),
                    ({"NTHIN": "2", "STATUS": "restored"}, ["--title Map data build failing", "--title Map data: names health"],
                     [], False),
                    ({"NTHIN": "", "HOPEN": "5", "STATUS": "restored"}, ["--title Map data build failing"],
                     ["issue close 5", "Names health"], False),   # a restored county's roll wasn't read: proves nothing
                    ({"NTHIN": "", "HOPEN": "5", "STATUS": "", "MAPJOB": "failure"}, ["--title Map data build failing"],
                     ["issue close 5"], False),
                    ({"NTHIN": "", "HOPEN": "5", "NAMESLIVE": "false"}, [], ["issue close 5"], True),   # nothing checked
                    ({"NTHIN": "2", "MOPEN": "7", "STATUS": "restored"}, ["GH issue edit 7", "--title Map data: names health"],
                     [], False),   # an open build issue is edited without the health text
                    ({"NTHIN": "2", "STATUS": "restored", "SIMULATED": "restored"}, ["--title Map data build failing"],
                     ["names health"], False),   # a drill leaves the health issue alone
                    ({"NTHIN": "2", "STATUS": "restored", "HFAIL": "1"}, ["--title Map data build failing"],
                     ["--title Map data: names health"], False)):   # a gh failure never stops the build issue
                log_.unlink(missing_ok=True)
                r_ = sh(stub_h + alert, {"HOPEN": "", "MOPEN": "", **hb_, **env_, "LOG": str(log_)})
                got = log_.read_text() if log_.exists() else ""
                main_ = [ln for ln in got.splitlines()
                         if "--title Map data build failing" in ln or ln.startswith("GH issue edit 7")]
                if r_[0] != 0 or any(w not in got for w in want) or any(w in got for w in nowant) \
                        or ("map data: ok" in r_[1]) != okrun or ("ok=true" in r_[2]) != okrun \
                        or any("Names health" in ln for ln in main_):
                    _hbad.append(f"{env_}: exit {r_[0]} ok={okrun} {r_[1][-200:]!r}")
            check(not _hbad, f"S92d: map-alert keeps names health in its own issue: {_hbad}")
            # names-off-alert with a fake gh: failure / cancelled -> one issue (created, or the open one edited) saying
            # the kill switch is incomplete; success -> the open issue closed; skipped -> no gh call at all.
            nalert = (run_blocks(noa) or ["exit 1"])[0]
            nb = {k: ab[k] for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GH_TOKEN")}
            for nf, open_, want, ran_ in (("failure", "", "GH issue create", ""), ("cancelled", "", "GH issue create", "true"),
                                          ("failure", "7", "GH issue edit 7", "true"), ("success", "7", "GH issue close 7", "true"),
                                          ("success", "", None, "true"), ("skipped", "7", None, ""),
                                          ("success", "7", None, "false")):   # green but not set up: proves nothing
                log_.unlink(missing_ok=True)
                stub_n = ('gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then echo "$OPEN"; fi; return 0; }\n')
                r_ = sh(stub_n + nalert, {**nb, "NAMESOFF": nf, "OPEN": open_, "RAN": ran_, "LOG": str(log_)})
                got = log_.read_text() if log_.exists() else ""
                calls = [ln for ln in got.splitlines() if ln.startswith("GH ") and not ln.startswith("GH issue list")]
                ok_ = r_[0] == 0 and (calls == [] if want is None else (len(calls) == 1 and calls[0].startswith(want)))
                if want and "close" not in want:
                    ok_ = ok_ and "NAMES API KILL SWITCH INCOMPLETE" in got and "Names API kill switch failing" in got
                if nf == "skipped":
                    ok_ = ok_ and got == ""
                check(ok_, f"NA4 v3: names-off-alert with names-off={nf}, ran={ran_}, open issue={open_ or 'none'}: {calls} {r_[1][-200:]}")
    check("names-api" not in (ROOT / "build.py").read_text(encoding="utf-8") and "/dist" not in asm.split('--names-api "', 1)[1][:30],
          "NA4: the names API folder never goes under dist/")


timed(check_na4)


def _s94_keys(md3, wf):
    """S94: every step-output name mapdata_s3.py and the workflows' inline run: lines can write, from their source text.
    Returns (mapdata_s3 keys, workflow keys, GITHUB_OUTPUT writers in mapdata_s3, workflow lines writing no named key)."""
    import ast as _ast
    k3 = set()

    def dict_keys(v):   # **{...} or **({...} if x else {...}) in an emit_out call
        if isinstance(v, _ast.Dict):
            return {k.value if isinstance(k, _ast.Constant) else "<computed key>" for k in v.keys}
        if isinstance(v, _ast.IfExp):
            return dict_keys(v.body) | dict_keys(v.orelse)
        if isinstance(v, _ast.Call) and getattr(v.func, "id", "") == "marked_outs":
            return set()   # its keys are read from its body below
        if isinstance(v, _ast.Name) and v.id in ("outs", "kv"):
            return set()   # outs["..."] keys below; kv is emit_out's own parameter
        return {"<unparsed **>"}
    for node in _ast.walk(_ast.parse(md3)):
        if isinstance(node, _ast.Call) and getattr(node.func, "id", "") == "emit_out":
            for kw_ in node.keywords:
                k3 |= {kw_.arg} if kw_.arg else dict_keys(kw_.value)
    k3 |= set(re.findall(r'\bouts\["(\w+)"\]', md3))
    mo = re.search(r"\ndef marked_outs\(.*?\n(?=\S)", md3, re.S)
    k3 |= set(re.findall(r'"(\w+)":', mo.group(0))) if mo else {"<marked_outs missing>"}
    k3 |= set(re.findall(r'\bwrite\(f?"(\w+)=', md3))
    writers = md3.count('open(os.environ["GITHUB_OUTPUT"]')
    kw, odd = set(), []
    for ln in wf.splitlines():
        if "GITHUB_OUTPUT" not in ln or ln.lstrip().startswith("#"):
            continue
        got = set(re.findall(r'\becho "(\w+)=', ln)) | set(re.findall(r'\bprint\(f?"(\w+)=', ln))
        if "tools/map_data.py --matrix" in ln:
            got.add("matrix")   # map_data.py prints matrix=<county list> (FIPS and names, public)
        if not got:
            odd.append(ln.strip()[:80])
        kw |= got
    return k3, kw, writers, odd


def check_s92c():
    """S92c / S93 / S94 (privacy-safe observability after S92): a removal-free names-health flag from the raw roll
    (names_thin), county warnings printed whatever the removal list says (only totals and gated() lines wait), allowlisted
    names-check reason codes, names_publish's failure messages without an object count, and every step-output name pinned.
    Fake counties, IDs and names only; mutants of each must fail."""
    import inspect, types
    import names_publish as npub
    # --- names_thin: the raw roll only, a fixed floor. ---
    st_ = lambda named, ids: {"named": named, "ids": ids}
    check(map_data.NAMES_THIN_SHARE == 0.5 and map_data.names_thin(st_(0, 0)) and map_data.names_thin(st_(0, 10))
          and map_data.names_thin(st_(49, 100)) and not map_data.names_thin(st_(50, 100))
          and not map_data.names_thin(st_(50, 120), 20) and map_data.names_thin(st_(50, 120)),
          "S92c: names_thin flags a raw roll naming no parcel or under 50% of its parcel IDs with a county code")
    _bc = inspect.getsource(map_data.build_county)
    check("tb = thin_stats(rows, county)" in _bc and 'r["thin"] = names_thin(tb)' in _bc
          and "thin_acked(tb, 0, fips)" in _bc and "b = plan(rows, county, None, False)[1]" in _bc
          and "county, None, False)[1]" in inspect.getsource(map_data.thin_stats),
          "S92c / S92d: build_county's thin flag comes from thin_stats: plan(..., county, None, False) on the raw roll "
          "(no removal list), placeholder IDs left out")
    # S92d: placeholder IDs (FIPS + letters: gap, road, water; or no county code) are out of both counts. Fake roll: 5 of
    # 10 real IDs named, plus placeholder IDs (one with owner text): not thin; with the placeholders counted it was.
    _rows = ([(f"059{k:09d}", "FAKE OWNER" if k < 5 else None) for k in range(10)]
             + [(f"059 {w}", None) for w in ("GAP", "ROW", "WATER", "RIVER", "ROAD", "LAKE", "HWY", "RR", "STREAM",
                                            "POND", "CREEK", "MARSH")]
             + [("059 TOWN ROAD", "FAKE ROAD OWNER"), ("999000000001", None), ("999000000002", None), (None, "FAKE NO ID")])
    _ts = map_data.thin_stats(_rows, "KENOSHA")
    _raw = map_data.plan(_rows, "KENOSHA", None, False)[1]
    check(_ts["ids"] == 10 and _ts["named"] == 5 and not map_data.names_thin(_ts) and map_data.names_thin(_raw, 2)
          and map_data.thin_stats([], "KENOSHA")["ids"] == 0
          and map_data.names_thin(map_data.thin_stats([("059 GAP", "FAKE")], "KENOSHA")),
          f"S92d: thin_stats leaves placeholder IDs out of names_thin's counts: {_ts['ids']} {_ts['named']}")
    # S92d: Kenosha's own floor (map-data Dec 6 2026: the county redacts most V12 owner fields). At 5% accepted (warned,
    # not counted); at 3% or with no names, counted.
    _ks = lambda named: {"named": named, "ids": 100}
    check(map_data.NAMES_THIN_ACK.get("059") == 0.04
          and map_data.names_thin(_ks(5)) and map_data.thin_acked(_ks(5), 0, "059")
          and map_data.names_thin(_ks(3)) and not map_data.thin_acked(_ks(3), 0, "059")
          and map_data.names_thin(_ks(0)) and not map_data.thin_acked(_ks(0), 0, "059")
          and not map_data.thin_acked(_ks(5), 0, "053"),
          "S92d: NAMES_THIN_ACK Kenosha (059) at 0.04: a 5% roll is accepted, 3% or no names is counted")

    def thin_run(supp, live=True, dry=False, share=0.55, names=("053", "081")):
        """The matrix with Monroe's fake roll (1 of 2 parcels named) under the floor and Jackson's (3 of 5) above it."""
        saved = map_data.NAMES_THIN_SHARE
        map_data.NAMES_THIN_SHARE = share
        try:
            st, _, _, _, _, lg, cl, _ = _mbc1b(supp, live=live, dry=dry, names=names)
        finally:
            map_data.NAMES_THIN_SHARE = saved
        return st, lg, cl

    def thin_bad():
        bad = []
        st, lg, cl = thin_run(_s([]))
        warn = [ln for ln in lg.splitlines() if ln.startswith("::warning::names health")]
        if "names_thin=1" not in st or len(warn) != 1 or "081" not in warn[0] or re.search(r"\b053\b", warn[0]):
            bad.append(f"Monroe (081) thin: one warning naming 081 only and names_thin=1: {st} {warn}")
        if any("names health" in c for c in cl.values()):
            bad.append("county job logs print the names health line (only the assemble job does)")
        st2, lg2, _ = thin_run(_s([("FAKE01", "JACKSON")]))
        w2 = [ln for ln in lg2.splitlines() if "names health" in ln]
        if w2 != warn or [x for x in st2 if x.startswith("names_thin=")] != [x for x in st if x.startswith("names_thin=")]:
            bad.append("the names health line / names_thin change with the removal list")
        st3, lg3, _ = thin_run(_s([]), live=False)
        if any(x.startswith("names_thin=") for x in st3) or "::warning::names health" in lg3:
            bad.append("names health warned while NAMES_LIVE isn't true")
        st4, lg4, _ = thin_run(_s([]), share=0.5)
        if any(x.startswith("names_thin=") for x in st4) or "names health" in lg4:
            bad.append("a roll at the floor (50%) is flagged")
        st6, lg6, _ = thin_run(_s([]), names=("053",))
        if any(x.startswith("names_thin=") for x in st6) or "::warning::names health" in lg6:
            bad.append("names health counted a county outside NAMES_COUNTIES")
        # M3: accepted as thin with its own floor: warned, not counted while at or above it; counted below it.
        for floor, counted in ((0.4, False), (0.6, True)):
            map_data.NAMES_THIN_ACK = {"081": floor}
            try:
                st7, lg7, _ = thin_run(_s([]))
            finally:
                map_data.NAMES_THIN_ACK = {}
            if ("names_thin=1" in st7) != counted or "::warning::names health" not in lg7 \
                    or ("(accepted as thin, NAMES_THIN_ACK: 081)" in lg7) == counted:
                bad.append(f"NAMES_THIN_ACK floor {floor}: counted should be {counted}: {st7}")
        # M3: an acknowledgement never hides a roll with no names, whatever its floor.
        map_data.NAMES_THIN_ACK = {"081": 0.0}
        try:
            if map_data.thin_acked({"named": 0, "ids": 9}, 0, "081") or not map_data.thin_acked({"named": 1, "ids": 9}, 0, "081") \
                    or map_data.thin_acked({"named": 1, "ids": 9}, 0, "053"):
                bad.append("thin_acked hides a roll with no names, or acks a county outside NAMES_THIN_ACK")
        finally:
            map_data.NAMES_THIN_ACK = {}
        st5, lg5, _ = thin_run(_s([]), dry=True)
        if "names dry run: thin raw roll (no owner name, or names on under 55% of parcel IDs, public roll only): Monroe" not in lg5:
            bad.append("the names dry run doesn't print the thin-roll line (county-rollout Gate 4)")
        return bad

    _tb = thin_bad()
    check(not _tb, f"S92c: names health (removal-free, raw roll): {_tb}")
    _ta = inspect.getsource(map_data.thin_acked)
    _saved_ta = map_data.thin_acked
    _ta_ret = 'return fips in NAMES_THIN_ACK and b["named"] > 0 and not names_thin(b, nocode, NAMES_THIN_ACK[fips])'
    exec(_ta.replace(_ta_ret, "return fips in NAMES_THIN_ACK"), vars(map_data))   # an ack hides anything
    try:
        _mv = thin_bad()
    finally:
        map_data.thin_acked = _saved_ta
    check(_ta.count(_ta_ret) == 1 and bool(_mv),
          f"S92c M3: the mutant whose acknowledgement hides a roll with no names must fail the tests: {_mv}")
    _fin = inspect.getsource(map_data.finish)

    def fin_mutant(old, new, run):
        if _fin.count(old) != 1:
            return "drift"
        saved = map_data.finish
        exec(_fin.replace(old, new), vars(map_data))
        try:
            return run()
        finally:
            map_data.finish = saved
    for old, new, why in (('            emit_var("names_thin", len(tn) - len(ack))', "            pass", "no names_thin output"),
                          ('acked.get(c["fips"])]', 'c["fips"] in NAMES_THIN_ACK]', "acked by FIPS, whatever the floor"),
                          ("if names_live and c[\"fips\"] in names_fips", "if names_live", "every built county counted"),
                          ('thin = [r["cfg"] for r in results if not r.get("failed") and r.get("thin")]',
                           'thin = [r["cfg"] for r in results if r.get("thin") or r["cfg"]["fips"] == "053"]',
                           "a county flagged regardless of its roll")):
        _mv = fin_mutant(old, new, thin_bad)
        check(_mv != "drift" and bool(_mv), f"S92c: the names health mutant ({why}) must fail the tests: {_mv}")

    # --- Warnings outside the removal-list gate: plain strings always, gated() lines and totals only without a problem. ---
    nums = map_data.own_nums({"pub": 0, "pubmulti": 0, "exempt": 0, "phid": 0}, 3, {})

    def pl(totals):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            map_data.print_lines([{"lines": ["::warning::PLAIN-A", map_data.gated("::warning::GATED-A"), {"k": "own", **nums}]},
                                  {"lines": ["::warning::PLAIN-B"]}], totals=totals)
        return out.getvalue()
    _p1, _p0 = pl(True), pl(False)
    check(all(x in _p1 for x in ("PLAIN-A", "PLAIN-B", "GATED-A", "ownership lines (1 county, totals)"))
          and "PLAIN-A" in _p0 and "PLAIN-B" in _p0 and "GATED-A" not in _p0 and "ownership lines" not in _p0
          and map_data.line_ok(map_data.gated("x")) and not map_data.line_ok({"k": "gated", "s": 3})
          and not map_data.line_ok({"k": "gated", "s": "x", "n": 1}),
          "S92c: print_lines prints plain warnings always; gated() lines and numeric totals only with totals=True")

    def gate_bad():
        """A removal-list problem in Jackson (FAKE99): the basemap water warnings (plain) still print for both counties;
        Monroe's ownership warning (gated, its presence follows the list) and every total don't. Without the problem
        both print."""
        bad, saved_bo = [], map_data.build_own

        def boom(*a, **k):
            if a[3] == "MONROE":
                raise map_data.Fail("fake ownership failure")
            return saved_bo(*a, **k)

        def wi(path, bbox, z=13):
            raise map_data.Fail("fake water read failure")
        _MBC_HOOK["water_index"] = wi
        map_data.build_own = boom
        try:
            _, _, _, _, _, lg_bad, _, _ = _mbc1b(_s([("FAKE99", "JACKSON")]))
            _, _, _, _, _, lg_ok, _, _ = _mbc1b(_s([("FAKE01", "JACKSON")]))
        finally:
            _MBC_HOOK.clear()
            map_data.build_own = saved_bo
        water = lambda t: [ln for ln in t.splitlines() if "basemap water not read" in ln]
        if len(water(lg_bad)) != 2 or len(water(lg_ok)) != 2:
            bad.append(f"plain warnings not printed for every county under a removal-list problem: {len(water(lg_bad))}")
        if "Monroe County) no ownership lines this build" in lg_bad or "ownership lines (" in lg_bad:
            bad.append("a gated line or a total printed under a removal-list problem")
        if "(Monroe County) no ownership lines this build" not in lg_ok:
            bad.append("the gated ownership warning is missing without a list problem")
        return bad
    _gb = gate_bad()
    check(not _gb, f"S92c: county warnings print outside the removal-list gate, gated lines and totals stay in it: {_gb}")
    for fn, old, new, why in (
            ("finish", "    if multi:\n        print_lines(", "    if multi and not gerr and not lst.get(\"dry_err\"):\n        print_lines(",
             "the whole print_lines gated again"),
            ("print_lines", '                if totals:\n                    print(ln["s"])', '                print(ln["s"])',
             "gated lines printed under a list problem")):
        src = inspect.getsource(getattr(map_data, fn))
        if src.count(old) != 1:
            _mv = "drift"
        else:
            saved = getattr(map_data, fn)
            exec(src.replace(old, new), vars(map_data))
            try:
                _mv = gate_bad()
            finally:
                setattr(map_data, fn, saved)
        check(_mv != "drift" and bool(_mv), f"S92c: the gate mutant ({why}) must fail the tests: {_mv}")

    # --- Names-check reason codes: allowlisted, removal-free; every verify_names message classified exactly once. ---
    _vn = re.findall(r'raise Fail\("(names check: [^"]+)"\)', inspect.getsource(map_data.verify_names))
    _codes, _gen = map_data.NAMES_ERR_CODES, set(map_data.NAMES_ERR_GENERIC)
    check(len(_vn) >= 11 and all((m in _codes) != (m in _gen) for m in _vn) and set(_codes) | _gen == set(_vn)
          and set(_codes.values()) == {"address-field", "json", "canonical", "unknown-id", "entry-shape", "unnormalized",
                                       "row-mismatch"}
          and all(map_data.names_err_said(m) == f"the names checks failed (reason: {c})" for m, c in _codes.items())
          and all(map_data.names_err_said(m) == "the names checks failed" for m in [*_gen, "ownership lines: x", None, "", "new"]),
          f"S92c: names-check reason codes: every verify_names message is coded (removal-free) or generic: {_vn}")

    def s95_bad():
        """S95: every verify_names message that names removals, decoys or hidden parcels prints only the plain words (a
        code of its own, or one shared with a check that can't fail in practice, would place a removal in the county)."""
        src = inspect.getsource(map_data.verify_names)
        msgs = re.findall(r'raise Fail\("(names check: [^"]+)"\)', src)
        return [m for m in msgs if re.search(r"remov|decoy|hidden", m, re.I)
                and map_data.names_err_said(m) != "the names checks failed"]
    _s95 = s95_bad()
    check(not _s95 and len([m for m in _vn if re.search(r"remov|decoy|hidden", m, re.I)]) >= 4,
          f"S95: names-check messages about removals / decoys / hidden parcels print only the plain words: {_s95}")
    _saved_codes = dict(map_data.NAMES_ERR_CODES)
    map_data.NAMES_ERR_CODES["names check: a removed (or decoy) parcel still has a name"] = "unknown-id"
    try:
        _mv = s95_bad()
    finally:
        map_data.NAMES_ERR_CODES.clear()
        map_data.NAMES_ERR_CODES.update(_saved_codes)
    check(bool(_mv), "S95: the mutant that gives the removed-parcel check a shared code must fail the rule")

    def code_bad():
        """verify_names failing in the county jobs: a coded message prints its code next to the county (a removal one
        never: S95), an uncoded one only the plain words; never verify_names' own words."""
        bad, saved = [], map_data.verify_names
        for msg, want in (("names check: not valid JSON", "Jackson County: the names checks failed (reason: json)."),
                          ("names check: a removed (or decoy) parcel still has a name",
                           "Jackson County: the names checks failed."),
                          ("names check: the removal list has pending decoy sets, but decoys are off (mb19)",
                           "Jackson County: the names checks failed.")):
            def vn(b, rows, county, supp, _m=msg):
                if county == "JACKSON":
                    raise map_data.Fail(_m)
                return saved(b, rows, county, supp)
            map_data.verify_names = vn
            try:
                _, _, _, _, _, lg_, cl_, _ = _mbc1b(_s([("FAKE01", "JACKSON")]))
            finally:
                map_data.verify_names = saved
            allt = "\n".join([lg_, *cl_.values()])
            if want not in lg_ or "removed (or decoy)" in allt or "not valid JSON" in allt or "pending decoy sets, but" in allt:
                bad.append(f"{msg[13:30]}: {[ln for ln in lg_.splitlines() if 'names checks failed' in ln]}")
        return bad
    _cb = code_bad()
    check(not _cb, f"S92c: a county's failed names check prints only an allowlisted reason code: {_cb}")
    _nes = inspect.getsource(map_data.names_err_said)
    saved = map_data.names_err_said
    exec(_nes.replace('return f"the names checks failed (reason: {code})" if code else "the names checks failed"',
                      'return f"the names checks failed (reason: {code or msg})"'), vars(map_data))
    try:
        _mv = code_bad()
    finally:
        map_data.names_err_said = saved
    check(bool(_mv), f"S92c: the mutant that prints an unlisted names-check message must fail the tests: {_mv}")

    # --- S93: names_publish's failure messages say "none left" / "some left", never how many. ---
    def s93_bad(left_word=None):
        bad, store = [], {}
        saved_lw = npub.left_word
        if left_word:
            npub.left_word = left_word

        def aws_(cmd):
            ok = lambda out="{}": types.SimpleNamespace(returncode=0, stdout=out, stderr="")
            a = cmd[1:]
            arg = lambda n: a[a.index(n) + 1] if n in a else None
            op = a[1]
            if op == "get-object":
                if arg("--key") not in store:
                    return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (NoSuchKey) when")
                Path(a[a.index("--key") + 2]).write_bytes(store[arg("--key")])
                return ok(json.dumps({"ETag": '"e1"'}))
            if op == "put-object":
                store[arg("--key")] = Path(arg("--body")).read_bytes() if arg("--body") else b""
                return ok()
            if op == "list-objects-v2":
                return ok(json.dumps({"Contents": [{"Key": k} for k in store if k.startswith(arg("--prefix"))]}))
            if op == "delete-objects":   # every batch fails outright (an S3 outage): left = every key it held
                return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (InternalError) when")
            return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (Unexpected) when")

        def outcome(fn):
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                try:
                    fn()
                    return log.getvalue()
                except npub.Fail as e:
                    return log.getvalue() + "\nFAIL " + str(e)
        n_old, n_new = 1237, 1543   # distinctive object counts: neither may appear in any message
        env = {k: os.environ.pop(k) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_OUTPUT") if k in os.environ}
        os.environ.update(GITHUB_RUN_ID="300", GITHUB_RUN_ATTEMPT="1")
        try:
            # off(): control switched off, every delete fails.
            store.clear()
            store["control.json"] = npub.control_bytes(True, "200-1", "2026-12-01T12:00:00Z", ["053"])
            store.update({f"names/200-1/053/{i}-1.json": b"{}" for i in range(n_old)})
            outs = {"off": outcome(lambda: npub.off("wi-names-123456789012", "300-1", run=aws_, pause=lambda s: None))}
            # flip(): switched, then deleting the older run fails.
            store.clear()
            store["control.json"] = npub.control_bytes(True, "200-1", "2026-12-01T12:00:00Z", ["053"])
            store.update({f"names/200-1/053/{i}-1.json": b"{}" for i in range(n_old)})
            store.update({f"names/300-1/053/{i}-1.json": b"{}" for i in range(n_new - 1)})
            store["names/300-1/sections.json"] = b"{}"
            outs["flip-older"] = outcome(lambda: npub.flip("wi-names-123456789012", "300-1", "2026-12-07T12:00:00Z", ["053"],
                                                            files=n_new, run=aws_, pause=lambda s: None))
            # flip(): a newer run owns control, so it stands down and can't remove its own staging.
            store.clear()
            store["control.json"] = npub.control_bytes(True, "400-1", "2026-12-08T12:00:00Z", ["053"])
            store.update({f"names/300-1/053/{i}-1.json": b"{}" for i in range(n_new)})
            outs["flip-stand-down"] = outcome(lambda: npub.flip("wi-names-123456789012", "300-1", "2026-12-07T12:00:00Z",
                                                                 ["053"], files=n_new, run=aws_, pause=lambda s: None))
            # take_back (the stage's cleanup) on the same outage: the count it returns never reaches a message.
            store.clear()
            store.update({f"names/300-1/053/{i}-1.json": b"{}" for i in range(n_new)})
            with tempfile.TemporaryDirectory() as tmp:
                tb = npub.take_back("wi-names-123456789012", "names/300-1/", [], aws_, tmp)
        finally:
            os.environ.pop("GITHUB_RUN_ID", None)
            os.environ.pop("GITHUB_RUN_ATTEMPT", None)
            os.environ.update(env)
            npub.left_word = saved_lw
        for k, t in outs.items():
            nums = set(re.findall(r"\d+", t))
            if {str(n_old), str(n_new), str(n_old + n_new), str(n_new - 1)} & nums or re.search(r"\d+ (left|names objects|objects|of this)", t):
                bad.append(f"{k} prints an object count")
            if "FAIL" not in t or "some left" not in t and "some " not in t.split("FAIL", 1)[1]:
                bad.append(f"{k}: no failure saying some objects are left")
        if tb != n_new:
            bad.append(f"take_back returned {tb}, not every key (the fake outage didn't apply)")
        return bad
    _s93 = s93_bad()
    _np = (ROOT / "tools" / "names_publish.py").read_text(encoding="utf-8")
    check(not _s93 and npub.left_word(0) == "all removed (none left)" and npub.left_word(7) == "not all removed (some left)"
          and npub.left_word("unknown") == "removal not confirmed (how many are left is unknown)"
          and not re.search(r"\{left\}|\{left[^_\w]", _np),
          f"S93: names_publish's take_back / flip / off failure messages say none / some left, never a count: {_s93}")
    def m4_bad():
        """M4: take_back whose own listing fails but deletes every expected key returns "unknown" (objects the listing
        would have shown may remain), so the stage says "removal not confirmed", never "all removed"."""
        def aws_(cmd):
            op = cmd[2]
            if op == "list-objects-v2":
                return types.SimpleNamespace(returncode=255, stdout="", stderr="An error occurred (AccessDenied) when")
            return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
        with tempfile.TemporaryDirectory() as tmp:
            got = npub.take_back("wi-names-123456789012", "names/300-1/", ["a.json"], aws_, tmp)
            ok_list = npub.take_back("wi-names-123456789012", "names/300-1/", ["a.json"], aws_, tmp, ["names/300-1/a.json"])
        return [] if got == "unknown" and ok_list == 0 and npub.left_word(got).startswith("removal not confirmed") \
            else [f"take_back after a failed listing: {got!r}, with a listing: {ok_list!r}"]
    _m4 = m4_bad()
    check(not _m4, f"M4: take_back with its own listing failed reads 'removal not confirmed': {_m4}")
    _tbs = inspect.getsource(npub.take_back)
    _saved_tb = npub.take_back
    exec(_tbs.replace('return "unknown" if unlisted and not left else left', "return left"), vars(npub))
    try:
        _mv = m4_bad()
    finally:
        npub.take_back = _saved_tb
    check('return "unknown" if unlisted and not left else left' in _tbs and bool(_mv),
          f"M4: the mutant whose take_back reports 0 after a failed listing must fail: {_mv}")
    check('left == "unknown"' not in _np, "M4: off() has no unreachable left == 'unknown' branch")
    _mv = s93_bad(lambda left: f"{left} left")
    check(bool(_mv), f"S93: the mutant that prints the left count again must fail the tests: {_mv}")

    # --- S94: every step-output name is pinned (mapdata_s3 emit_out / emit_left / inline writes, workflow run: lines). ---
    _md3 = (ROOT / "tools" / "mapdata_s3.py").read_text(encoding="utf-8")
    _wf = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / ".github" / "workflows").glob("*.yml")))
    _S94_MD3 = {"named_left", "ids_gate", "marked", "list_stale", "api_on", "api_off", "api_failclosed", "api_off_control",
                "api_carry", "api_drop", "served", "served_n", "control", "control_run", "lifecycle"}
    _S94_WF = {"ready", "m", "bbox", "dnrv", "key", "map_status", "names_stage", "mode", "result", "build", "served", "ok",
               "matrix"}
    def s96_bad(md, wf):
        """S96: map_data.py opens $GITHUB_OUTPUT in exactly 3 places (emit_var, emit, emit_dry), emit / emit_dry write
        only map_status / names_dry_run, every emit_var key is a string literal, and no workflow writes $GITHUB_ENV."""
        import ast as _ast
        bad = []
        if md.count("open(os.environ[") != 3 or md.count('open(os.environ["GITHUB_OUTPUT"]') != 1:
            bad.append("map_data.py GITHUB_OUTPUT writers aren't exactly emit_var, emit and emit_dry")
        if set(re.findall(r'\("GITHUB_OUTPUT", f?"(\w+)=', md)) != {"map_status", "names_dry_run"}:
            bad.append("emit / emit_dry write an unpinned output")
        for node in _ast.walk(_ast.parse(md)):
            if isinstance(node, _ast.Call) and getattr(node.func, "id", "") == "emit_var" \
                    and not (node.args and isinstance(node.args[0], _ast.Constant) and isinstance(node.args[0].value, str)):
                bad.append("an emit_var key isn't a string literal")
        if re.search(r"GITHUB_ENV", wf):
            bad.append("a workflow writes $GITHUB_ENV")
        return bad
    _md96 = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    _s96 = s96_bad(_md96, _wf)
    check(not _s96, f"S96: map_data.py's output writers and emit_var keys are pinned, no workflow writes $GITHUB_ENV: {_s96}")
    for what, md, wf in (("fourth writer", _md96 + '\nf = open(os.environ["X"], "a")\n', _wf),
                         ("computed emit_var key", _md96 + "\nemit_var(name, 1)\n", _wf),
                         ("f-string emit_var key", _md96 + '\nemit_var(f"n_{k}", 1)\n', _wf),
                         ("GITHUB_ENV write", _md96, _wf + '\n          echo "N=$n" >> "$GITHUB_ENV"\n')):
        check(bool(s96_bad(md, wf)), f"S96: the mutant that adds a {what} must fail the pin")
    k3, kw, writers, odd = _s94_keys(_md3, _wf)
    check(k3 == _S94_MD3 and kw == _S94_WF and writers == 3 and not odd,
          f"S94: step-output names are pinned (a new one fails until it's classified removal-free): mapdata_s3 "
          f"{sorted(k3 ^ _S94_MD3)}, workflows {sorted(kw ^ _S94_WF)}, writers {writers}, unparsed {odd}")
    for what, md3, wf in (("emit_out kwarg", _md3 + "\nemit_out(named_total=n)\n", _wf),
                          ("emit_out dict", _md3 + '\nemit_out(**({"shards_n": 1} if n else {}))\n', _wf),
                          ("emit_out other **", _md3 + "\nemit_out(**counts)\n", _wf),
                          ("outs key", _md3 + '\nouts["shards_n"] = n\n', _wf),
                          ("inline write", _md3 + '\nf.write(f"names_n={n}\\n")\n', _wf),
                          ("new writer", _md3 + '\nf = open(os.environ["GITHUB_OUTPUT"], "a")\n', _wf),
                          ("workflow echo", _md3, _wf + '\n          echo "staged_n=$n" >> "$GITHUB_OUTPUT"\n'),
                          ("workflow printf", _md3, _wf + '\n          printf \'x=%s\\n\' "$n" >> "$GITHUB_OUTPUT"\n')):
        m3, mw, mwr, mod = _s94_keys(md3, wf)
        check(m3 != _S94_MD3 or mw != _S94_WF or mwr != 3 or bool(mod),
              f"S94: the mutant that adds a {what} must fail the output-name pin")


timed(check_s92c)


# NA5 / NA5b (names lookup on the land map, side by side with the names files): the page asks /api/names/v1/ only when
# the manifest's names_api (or the QA flag ?names=api) says so, and only for counties whose names file the manifest lists
# (the field the kill switch clears). The real page functions run in Node against a fake API seeded from the pinned
# contract (data/api-contract-names-v1.json): taps, labels, sections, off answers, 429 / network failures, the memory TTL,
# the 14-day sections, a removed parcel and a <script> name. Then every privacy rule is removed once (a mutant) and the
# same test must fail.
# dx-v: a virtual clock for the Node harnesses. setTimeout callbacks run in due order as soon as nothing else is pending
# (one setImmediate turn, so every promise chain has settled) and Date.now jumps ahead by the skipped time, so a wait
# costs no real time but every timer fires in the same order, at the same Date.now, as it would have (before: ~8 s of
# real waiting per NA5 run, 70 runs). The harness's own Date.now overrides still win; its "real" clock is this one.
NODE_CLOCK = (
    "(()=>{const RN=Date.now.bind(Date),Q=new Map();let off=0,seq=0,on=false;const now=()=>RN()+off;Date.now=now;"
    "const step=()=>{if(!Q.size){on=false;return}let b=null;for(const t of Q.values())if(!b||t.at<b.at||(t.at===b.at&&t.id<b.id))b=t;"
    "const d=b.at-now();if(d>0)off+=d;Q.delete(b.id);try{b.fn(...b.a)}finally{setImmediate(step)}};"
    "globalThis.setTimeout=(fn,ms,...a)=>{const id=++seq;Q.set(id,{id,at:now()+Math.max(0,+ms||0),fn,a});"
    "if(!on){on=true;setImmediate(step)}return {id,ref(){return this},unref(){return this},hasRef(){return true},"
    "refresh(){return this},[Symbol.toPrimitive](){return id}}};"
    "globalThis.clearTimeout=h=>{if(h!=null)Q.delete(typeof h==='object'?h.id:+h)};})();\n")


def node_many(node, scripts, timeout=60):
    """Run Node scripts in parallel (dx-v: mutants used to run one after another); [(returncode, stdout, stderr)] in order."""
    def one(js):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "t.js"
            f.write_text(js, encoding="utf-8")
            rr = subprocess.run([node, str(f)], capture_output=True, text=True, timeout=timeout)
            return rr.returncode, rr.stdout.strip(), rr.stderr.strip()
    return par_map(one, scripts)


def _na5_js(src, contract):
    shared = (ROOT / "src" / "shared.js").read_text(encoding="utf-8")
    a = src.index("const REMOVAL_EMAIL=")
    b = src.index("function dnrCard(")
    pick = "\n".join(re.search(p, src, re.S).group(0) for p in (
        r"const esc=[^\n]*", r"const val=[^\n]*", r"const hex=[^\n]*", r"const PZ=[^\n]*", r"const apiOn=[^\n]*",
        r"const tileBox=[^\n]*", r"const meets=[^\n]*", r"const idb=\(\)=>new Promise.*?r\.onerror=\(\)=>no\(r\.error\)\}\);"))
    loc = re.search(r"\$\('loc'\)\.addEventListener\('click',.*?maximumAge:60000\}\)\}\);", src, re.S).group(0)
    return (NODE_CLOCK + "const LOCBTN=" + json.dumps(loc) + ";\n"
            + "globalThis.window=globalThis;\nlet map=null,OWN='',OWNF=new Set(),MAN=null,DB='db',RETILED=0;const retile=()=>{RETILED++};\nconst DATA='https://wishootinghours.com/map/data/';\n"
            + "// AN2 counts: stubs (the counter itself is checked by check_an2).\nconst countEv=()=>{},CSEEN=new Set(),countyAt=()=>'';\n"
            + pick + "\n" + "\n".join(re.search(p_, shared, re.M).group(0) for p_ in (r"^const dist2=[^\n]*", r"^const nearest=[^\n]*"))
            + "\nconst PLACES=[['Black River Falls','Jackson',44.295,90.831,2],['Hurley','Iron',46.445,90.198,2],['Washington Island','Door',45.361,86.883,3]];"
            + "\nconst CONTRACT=" + json.dumps(contract) + ";\n" + src[a:src.index("\n", b)] + "\n" + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
const keepNames=()=>false;const STORE=new Map(),SECST=new Map();
const mk=st=>(db,mode,fn)=>{const s={get:k=>({result:st.get(k)}),getAll:()=>({result:[...st.values()].map(v=>JSON.parse(JSON.stringify(v)))}),
  put:v=>{st.set(v.file||v.sec,JSON.parse(JSON.stringify(v)));return {}},delete:k=>{st.delete(k);return {}},clear:()=>{st.clear();return {}},
  getAllKeys:()=>({result:[...st.keys()]})};const q=fn(s);return Promise.resolve(q?q.result:undefined)};
let CLEARFAIL=false;const LS=new Map();globalThis.localStorage={getItem:k=>LS.has(k)?LS.get(k):null,setItem:(k,v)=>LS.set(k,String(v)),removeItem:k=>LS.delete(k)};
let PUTFAIL=false,GETFAIL=false,DELFAIL=false,PUTHOOK=null,WARN=[];console.warn=m=>WARN.push(m);
const tx=mk(STORE),stx0=mk(SECST),stx=async(db,mode,fn)=>{let hook=null;const r=await stx0(db,mode,q=>fn({...q,clear:()=>{if(CLEARFAIL)throw new Error('clear');return q.clear()},getAll:()=>{if(GETFAIL)throw new Error('getAll');return q.getAll()},delete:k=>{if(DELFAIL)throw new Error('delete');return q.delete(k)},put:v=>{if(PUTFAIL)throw new Error('put');hook=PUTHOOK;PUTHOOK=null;return q.put(v)}}));if(hook)await hook();return r};
const ROOT='https://wishootinghours.com/api/names/v1/';let ASKED=[],OPTS=[],MODE='',OVR={};
// QA NA6 B1 helpers: HOLD / HOLDP keep label / tap requests open until released (HELD), INF / MAXINF count them in
// flight, SEQ[path] = answers given in turn, LBL429 = every label tile refused.
let HOLD=false,HOLDP=false,HELD=[],LBL429=false;const INF={l:0,p:0},MAXINF={l:0,p:0},SEQ={};
const TABLE={};for(const c of CONTRACT.cases)TABLE[c.get]=c;
let MANRESP=null;
globalThis.fetch=async(u,o)=>{if(u===DATA+'manifest.json'){if(MANRESP==='net')throw new TypeError('Failed to fetch');const st=typeof MANRESP==='number'?MANRESP:200,tx_=MANRESP==='junk'?'{nope':typeof MANRESP==='object'&&MANRESP?JSON.stringify(MANRESP):'{}';return {ok:st>=200&&st<300,status:st,text:async()=>{if(MANRESP==='bodyfail'){const e=new Error('aborted');e.name='AbortError';throw e}return tx_}}}
  ASKED.push(u);OPTS.push(o);if(!u.startsWith(ROOT))throw new Error('wrong host '+u);const path=u.slice(ROOT.length);
  if(MODE==='net')throw new TypeError('Failed to fetch');
  const ans=MODE==='off'?{status:200,body:CONTRACT.off_body}:MODE==='busy'?{status:429,body:{err:'unavailable'}}:
    OVR[path]||TABLE[path]||(path[0]==='l'?{status:200,body:{n:{}}}:path[0]==='p'?{status:200,body:{n:null}}:{status:400,body:{err:'bad-request'}});
  const fin=SEQ[path]&&SEQ[path].length?SEQ[path].shift():LBL429&&path[0]==='l'?{status:429,body:{Reason:'ReservedFunctionConcurrentInvocationLimitExceeded'}}:ans;
  const res={status:fin.status,json:async()=>JSON.parse(JSON.stringify(fin.body))},w=path[0];
  if((HOLD&&w==='l')||(HOLDP&&w==='p')){INF[w]++;MAXINF[w]=Math.max(MAXINF[w],INF[w]);return new Promise(k=>HELD.push({path,go:()=>{INF[w]--;k(res)}}))}
  return res};
const settle=()=>new Promise(k=>setTimeout(k,220)),tick=()=>new Promise(k=>setTimeout(k,5));
const nl=()=>ASKED.filter(u=>u.startsWith(ROOT+'l/')).length;
const rel=w=>{const i=HELD.findIndex(h=>h.path[0]===w);if(i<0){r.push('nothing held: '+w);return}HELD.splice(i,1)[0].go()};
const drain=async()=>{for(let i=0;i<200&&HELD.length;i++){HELD.shift().go();await tick()}await tick()};
const ctr=(x,y)=>[tLat(y+.5,13),tLon(x+.5,13)];
const ONE='05399990000001',TWO='05399990000002',THREE='05399990000003',GONE='05399990000099',LIVE125='12599990000007',FIVE='08199990000005';
const C=([la,lo])=>({la,lo});const T0=C(ctr(2028,2968)),T2=C(ctr(2030,2968));
const man=(o={})=>({fresh:true,names_api:{v:1,run:'9000000001-1'},files:{'names-053-a.json':{},'names-081-a.json':{}},counties:[
  {fips:'053',name:'Jackson',bbox:[-91.2,44.04,-90.27,44.62],names:null,api:1},
  {fips:'081',name:'Monroe',bbox:[-90.99,43.71,-90.27,44.2],names:null,api:1},
  {fips:'125',name:'Vilas',bbox:[-90.9,44.2,-90.8,44.4],names:null}],...o});
const pt=(p,x,y)=>({properties:{p,d:200},geometry:{type:'Point',coordinates:[x,y]}});
const PTS=[pt(ONE,-90.87,44.335),pt(TWO,-90.865,44.33),pt(FIVE,-90.81,44.33),pt(LIVE125,-90.86,44.30),pt(LIVE125,-90.866,44.333),pt(GONE,-90.868,44.334),pt('05399990000009',-90.869,44.332)];
let SET=null,Z=14;const VIEW={w:-90.875,s:44.325,e:-90.805,n:44.34};
const MAP={getSource:k=>k==='ownlbl'?{setData:d=>{SET=d}}:undefined,getZoom:()=>Z,
  getBounds:()=>({getWest:()=>VIEW.w,getSouth:()=>VIEW.s,getEast:()=>VIEW.e,getNorth:()=>VIEW.n}),
  querySourceFeatures:(s,o)=>s==='own'&&o.sourceLayer==='ownpt'?PTS:[]};
const lbl=()=>SET?SET.features.map(f=>f.properties.t).sort():[];
const shape=(h,pid,txt)=>h.split(pid).join('PID').replace(txt,'TXT');
(async()=>{COUNTY='Jackson';
  // Off unless the manifest says so (or the QA flag): the file path stays the default.
  await napiSetup(man({names_api:undefined}),'db');t('default off',!NAPI.on&&!NAPI_FLAG);
  ASKED=[];await napiTap(ONE,T0.la,T0.lo);t('default: no lookup',ASKED.length===0);
  await napiSetup(man(),'db');t('manifest on',NAPI.on&&NAPI.fips.has('053')&&!NAPI.fips.has('125'));
  // NA7bc: a county is looked up only with the names API marker (api exactly 1); a names file alone, or api true, never.
  await napiSetup(man({counties:man().counties.map(c=>c.fips==='053'?{...c,api:undefined,names:'names-053-a.json'}:c.fips==='081'?{...c,api:true}:c)}),'db');
  t('NA7bc marker only',NAPI.on&&!NAPI.fips.has('053')&&!NAPI.fips.has('081'));MAN=man();
  await namesApply(man({counties:man().counties.map(c=>c.fips==='053'?{...c,api:undefined,names:'names-053-a.json'}:c.fips==='081'?{...c,api:'1'}:c)}));
  t('NA7bc marker only (re-check)',!NAPI.fips.has('053')&&!NAPI.fips.has('081'));
  // NA7bc review: a county that lost its marker on a re-check loses its ownership lines / public labels in this tab.
  MAN=man();OWNF=new Set(['053','081']);OWN='own';RETILED=0;await napiSetup(MAN,'db');
  await namesApply(man({counties:man().counties.map(c=>c.fips==='053'?{...c,api:undefined}:c)}));
  t('NA7bc unmarked county drops its own lines',!OWNF.has('053')&&OWNF.has('081')&&!apiOn(MAN.counties[0])&&RETILED===1&&pubLabel('state','053')===null);
  OWNF=new Set();OWN='';
  await napiSetup(man(),'db');
  // Taps: the parcel's z13 tile and ID, same origin, no cookies, no cache.
  ASKED=[];OPTS=[];await napiTap(ONE,T0.la,T0.lo);
  t('tap url',ASKED.join()===ROOT+'p/2028/2968/'+ONE&&OPTS[0].cache==='no-store'&&OPTS[0].credentials==='omit');
  t('tap name',ownerOf(ONE)==='TEST OWNER ONE'&&ownerHtml(ONE,'').includes('<p>TEST OWNER ONE</p>'));
  await napiTap(TWO,T0.la,T0.lo);t('two names',ownerOf(TWO)==='TEST OWNER TWO & TEST SECOND OWNER');
  ASKED=[];await napiTap(ONE,T0.la,T0.lo);t('answer reused',ASKED.length===0);
  // A removed / blank / decoy parcel: the server's null, "Private", the same panel as everyone (removal link included).
  await napiTap(GONE,T0.la,T0.lo);const hg=ownerHtml(GONE,''),h1=ownerHtml(ONE,'');
  t('removed private',ownerOf(GONE)==='Private'&&hg.includes('Request name removal')&&hg.includes('parcel%20'+GONE));
  t('same shape',shape(hg,GONE,'Private')===shape(h1,ONE,'TEST OWNER ONE'));
  // A county without names (manifest names null): never asked, "Private".
  ASKED=[];await napiTap(LIVE125,T0.la,T0.lo);t('county off: no lookup',ASKED.length===0&&ownerOf(LIVE125)==='Private');
  // Placeholder IDs never asked (S42); other IDs percent-encoded.
  ASKED=[];await napiTap('053DEEDED ROW',T0.la,T0.lo);await napiTap('053UNIDENTIFIED',T0.la,T0.lo);
  t('placeholder: no lookup',ASKED.length===0&&ownerOf('053UNIDENTIFIED')==='Private');
  await napiTap('0531-2/3 A',T0.la,T0.lo);t('encoded',ASKED.join()===ROOT+'p/2028/2968/0531-2%2F3%20A');
  // Names are text: escaped before they reach the panel.
  const XSS='05300000000777';OVR['p/2028/2968/'+XSS]={status:200,body:{n:['<script>alert(1)</script>']}};await napiTap(XSS,T0.la,T0.lo);
  const hx=ownerHtml(XSS,'');t('xss',hx.includes('<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>')&&!/<script/i.test(hx));
  // 429 (limits / ceilings / break-glass) and no connection: one text for every parcel, never "Private".
  MODE='busy';await napiTap('05300000000100',T0.la,T0.lo);await napiTap('05300000000101',T0.la,T0.lo);
  const hb=ownerHtml('05300000000100','');
  t('429 unavailable',ownerOf('05300000000100')==='Owner name unavailable right now'&&ownerOf('05300000000101')==='Owner name unavailable right now'
    &&shape(hb,'05300000000100','Owner name unavailable right now')===shape(h1,ONE,'TEST OWNER ONE'));
  MODE='net';await napiTap('05300000000102',T0.la,T0.lo);t('offline text',ownerOf('05300000000102')==='Owner names need a connection');
  MODE='';OVR['p/2028/2968/05300000000103']={status:200,body:{n:[1,2,3]}};await napiTap('05300000000103',T0.la,T0.lo);
  t('malformed answer: unavailable',ownerOf('05300000000103')==='Owner name unavailable right now');
  await napiTap('05300000000100',T0.la,T0.lo);t('retried after a failure',ownerOf('05300000000100')==='Private');
  // Memory only, for at most an hour; dropped after 10 min in the background.
  NAPI.t.get(ONE).at=Date.now()-36e5-1;t('1 h ttl',ownerOf(ONE)!=='TEST OWNER ONE');napiAge();t('ttl swept',!NAPI.t.has(ONE));
  await napiTap(ONE,T0.la,T0.lo);napiResume(5*6e4);t('5 min hidden kept',ownerOf(ONE)==='TEST OWNER ONE');
  napiResume(11*6e4);t('11 min hidden dropped',NAPI.t.size===0);
  // Labels: z14 tiles in view over counties with names, names only from the answers (never county 125), text only.
  // A label answer naming a parcel of a county without names, or a malformed value, is never shown.
  OVR['l/14/4056/5936']={status:200,body:{n:{...TABLE['l/14/4056/5936'].body.n,[LIVE125]:['TEST COUNTY NOT LIVE'],'05399990000009':[1]}}};
  map=MAP;OWN='own';ASKED=[];Z=14;namesInView();await settle();t('a 429 pauses labels for a minute',ASKED.length===0);NAPI.busyAt=0;
  ASKED=[];namesInView();await settle();
  t('label urls',ASKED.length>0&&ASKED.length<=16&&ASKED.every(u=>/^https:\/\/wishootinghours\.com\/api\/names\/v1\/l\/14\/\d+\/\d+$/.test(u)));
  t('labels',JSON.stringify(lbl())===JSON.stringify(['TEST OWNER FIVE','TEST OWNER ONE','TEST OWNER TWO +1']));
  t('labels text only (+ placement order)',SET.features.every(f=>Object.keys(f.properties).join()==='t,r,k,m'&&[0,1,2].includes(f.properties.r)));
  ASKED=[];namesInView();await settle();t('label answers reused',ASKED.length===0);
  ASKED=[];Z=13.2;namesInView();t('label answers reused at 13.2',ASKED.length===0);Z=14;
  // Off answer (names off, control missing, the 8-day cutoff): everything dropped, labels cleared, no more lookups.
  await secSave(2,T0.la,T0.lo);await napiTap(GONE,T0.la,T0.lo);t('section saved',SECST.size===1&&NAPI.t.size>0);
  NAPI.l.clear();MODE='off';namesInView();await settle();
  t('off clears',NAPI.off&&NAPI.t.size===0&&SECS.length===0&&SECST.size===0&&lbl().length===0);
  MODE='';ASKED=[];await napiTap(TWO,T0.la,T0.lo);namesInView();t('off: no more lookups',ASKED.length===0&&ownerOf(TWO)==='Private');
  for(const c of CONTRACT.off_controls){await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);MODE='off';await napiTap('05300000000200',T2.la,T2.lo);MODE='';
    t('off: '+c.why,NAPI.off&&SECST.size===0&&ownerOf(THREE)==='Private')}
  // Sections: the contract bundle, stored as {sec, run, built, refreshed, names, tok} only.
  await napiSetup(man(),'db');ASKED=[];t('save 2x2',await secSave(2,T0.la,T0.lo)==='ok'&&ASKED.join()===ROOT+'s/2028/2968/2');
  const rec=SECST.get('s/2028/2968/2');t('record fields',Object.keys(rec).sort().join()==='built,names,refreshed,run,sec,tok'&&rec.names[THREE][0]==='TEST OWNER THREE');
  ASKED=[];await napiTap(THREE,T0.la,T0.lo);await napiTap(GONE,T0.la,T0.lo);
  t('section answers taps',ASKED.length===0&&ownerOf(THREE)==='TEST OWNER THREE'&&ownerOf(GONE)==='Private');
  t('save again',await secSave(2,T0.la,T0.lo)==='have');
  t('over the cap',await secSave(2,T2.la,T2.lo)==='big'&&SECST.size===1);
  // A bundle with a parcel of a county whose names are off keeps none of it.
  t('record drops counties off',!('12500000000001' in (secRecord({v:1,sec:'s/0/0/2',run:'1-1',built:'2026-12-01T12:00:00Z',tok:'x',names:{'12500000000001':['A'],[ONE]:['B']}},'s/0/0/2',1).names)));
  // Next open, online, a newer run: unusable until a refresh to the current run succeeds; a refused token deletes it.
  await napiSetup(man({names_api:{v:1,run:'9000000002-1'}}),'db');ASKED=[];await napiTap(THREE,T0.la,T0.lo);
  t('stale run: asks the API',ASKED.length===1);
  MODE='busy';await secRefreshAll();MODE='';t('failed refresh: still unusable',!secUsable(SECS[0]));
  OVR['s/2028/2968/2?tok='+SECS[0].tok]={status:200,body:{...TABLE['s/2028/2968/2'].body,run:'9000000002-1'}};
  await secRefreshAll();t('refresh confirms',secUsable(SECS[0])&&Date.now()-SECST.get('s/2028/2968/2').refreshed<5e3);
  OVR['s/2028/2968/2?tok='+encodeURIComponent(SECS[0].tok)]={status:410,body:{err:'token'}};await secRefresh(SECS[0]);
  t('refused token deletes',SECS.length===0&&SECST.size===0);
  // Offline (stored manifest): used for 14 days after the last refresh, then deleted even offline.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);
  const old=SECST.get('s/2028/2968/2');old.refreshed=Date.now()-13*864e5;await napiSetup(man({fresh:false}),'db');
  ASKED=[];await napiTap(THREE,T0.la,T0.lo);t('offline 13 days used',ASKED.length===0&&ownerOf(THREE)==='TEST OWNER THREE');
  SECS[0].refreshed=Date.now()-14*864e5-1;NAPI.t.clear();t('14 days: not used',napiName(THREE)===null);napiAge();t('14 days: deleted',SECST.size===0);
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);SECST.get('s/2028/2968/2').refreshed=Date.now()-15*864e5;
  await napiSetup(man({fresh:false}),'db');t('expired at open',SECS.length===0&&SECST.size===0);
  // Kill switch in the manifest (names null) or the API path off: saved areas deleted at open, nothing asked.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);
  OVR['s/2000/2900/2']={status:200,body:{v:1,sec:'s/2000/2900/2',run:'9000000001-1',built:'2026-12-01T12:00:00Z',names:{},tok:'1.x'}};
  t('empty area saved',await secSave(2,C(ctr(2000,2900)).la,C(ctr(2000,2900)).lo)==='ok'&&SECST.size===2);
  await napiSetup(man({counties:man().counties.map(c=>({...c,api:undefined}))}),'db');ASKED=[];await napiTap(ONE,T0.la,T0.lo);
  t('names off: areas deleted',SECST.size===0&&SECS.length===0&&ASKED.length===0&&ownerOf(ONE)==='Private');
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);await napiSetup(man({names_api:undefined}),'db');
  t('api off: areas deleted',SECST.size===0);
  // Removing a county's saved map removes its areas.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);await secDropCounty({fips:'053',bbox:[-91.2,44.04,-90.27,44.62]});
  t('county removed: areas deleted',SECST.size===0);
  // Review fixes: saving an area keeps lookups and label tiles; a 400 doesn't pause lookups; an empty-names neighbor
  // area survives another county's removal; "Use my location" text.
  await napiSetup(man(),'db');await napiTap(TWO,T0.la,T0.lo);NAPI.l.set('14/1/1',Date.now());await secSave(2,C(ctr(2000,2900)).la,C(ctr(2000,2900)).lo);
  t('area save keeps answers',NAPI.t.has(TWO)&&NAPI.l.has('14/1/1'));
  OVR['p/2028/2968/05300000000300']={status:400,body:{err:'bad-request'}};await napiTap('05300000000300',T0.la,T0.lo);
  t('400 not busy',NAPI.down!=='busy');
  NAPI.mine=true;t('location text',ownerOf('05300000000301')==='Tap the parcel on the map to look up its owner name');NAPI.mine=false;
  // Use my location inside a saved area: answered from the area, never sent; outside one, never sent.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);ASKED=[];NAPI.mine=true;
  await napiTap(GONE,T0.la,T0.lo,true);await napiTap('05300000000302',T2.la,T2.lo,true);
  t('location in an area',ASKED.length===0&&ownerOf(GONE)==='Private'&&ownerOf('05300000000302')==='Tap the parcel on the map to look up its owner name');NAPI.mine=false;
  // Open tab, kill switch: a confirmed area stops being used 30 min after the last names check, and the re-check that
  // sees names off (manifest) deletes it at once; a failed re-check counts as offline (14-day rule).
  MAN=man();await napiSetup(MAN,'db');await secRefresh(SECS[0]);t('confirmed',secUsable(SECS[0]));
  NAPI.checkedAt=Date.now()-NAPI_RECHECK-1;ASKED=[];NAPI.t.clear();await napiTap(THREE,T0.la,T0.lo);t('30 min: asks the server again',ASKED.length===1);
  await namesApply(man());t('re-check confirms',secUsable(SECS[0]));
  await namesApply(null);t('re-check failed: offline rule',!NAPI.fresh&&secUsable(SECS[0]));
  await namesApply(man({counties:man().counties.map(c=>({...c,api:undefined}))}));NAPI.t.clear();ASKED=[];await napiTap(THREE,T0.la,T0.lo);
  t('re-check names off: areas deleted',SECST.size===0&&SECS.length===0&&ASKED.length===0&&ownerOf(THREE)==='Private');
  MAN=man();await napiSetup(MAN,'db');await secSave(2,T0.la,T0.lo);await namesApply(man({names_api:undefined}));
  t('re-check api off: areas deleted',SECST.size===0&&!NAPI.on);
  // NA7bc: no names-file path. Off the API path no name is ever shown, even from a names file already in memory, and a
  // manifest listing a names file loads nothing.
  MAN=man({names_api:undefined,counties:man().counties.map(c=>({...c,api:undefined,names:'names-053-a.json'}))});
  await napiSetup(MAN,'db');NAMES.set('053',{[ONE]:['FILE OWNER']});t('NA7bc no names file path',ownerOf(ONE)==='Private'&&!NAPI.on);
  ASKED=[];await ensureNames('053');t('NA7bc no names file loaded',ASKED.length===0);NAMES.clear();
  // An off answer whose delete fails: tombstone, never loaded again (offline too) until a clear succeeds.
  MAN=man();await napiSetup(MAN,'db');await secSave(2,T0.la,T0.lo);CLEARFAIL=true;MODE='off';await napiTap('05300000000303',T2.la,T2.lo);MODE='';
  t('tombstone set',LS.get('wiSecDead')==='1'&&SECST.size===1);
  await napiSetup(man({fresh:false}),'db');t('tombstone honoured offline',SECS.length===0&&napiName(THREE)===null);
  t('off sticky offline',NAPI.off&&await secSave(2,T0.la,T0.lo)==='off');NAPI.off=false;t('no save while dead',await secSave(2,T0.la,T0.lo)==='nodb');
  CLEARFAIL=false;await napiSetup(man({fresh:false}),'db');t('tombstone cleared',SECST.size===0&&!LS.has('wiSecDead'));
  // Through the real visibility listener: hidden 11 min drops the answers, 5 min keeps them; each return re-checks names.
  const DOC={hidden:false,h:null,addEventListener:(e,f)=>{if(e==='visibilitychange')DOC.h=f}};let RECHECKS=0,NOW=Date.now();const realNow=Date.now;
  napiWatch(DOC,()=>{RECHECKS++});MAN=man();await napiSetup(MAN,'db');await napiTap(ONE,T0.la,T0.lo);
  Date.now=()=>NOW;DOC.hidden=true;DOC.h();NOW+=5*6e4;DOC.hidden=false;DOC.h();t('listener: 5 min kept',NAPI.t.has(ONE)&&RECHECKS===1);
  DOC.hidden=true;DOC.h();NOW+=11*6e4;DOC.hidden=false;DOC.h();t('listener: 11 min dropped',!NAPI.t.has(ONE)&&RECHECKS===2);Date.now=realNow;
  // One county's names off, another's on: at open the areas holding the off county's parcels are deleted, the others kept.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);
  OVR['s/2000/2900/2']={status:200,body:{v:1,sec:'s/2000/2900/2',run:'9000000001-1',built:'2026-12-01T12:00:00Z',names:{[THREE]:['TEST OWNER THREE']},tok:'1.y'}};
  await secSave(2,C(ctr(2000,2900)).la,C(ctr(2000,2900)).lo);t('two areas',SECST.size===2);
  await napiSetup(man({counties:man().counties.map(c=>c.fips==='081'?{...c,api:undefined}:c)}),'db');
  t('one county off: its areas deleted',!SECST.has('s/2028/2968/2')&&SECST.has('s/2000/2900/2')&&SECS.length===1);
  // A 413 on refresh drops the area like a 410.
  await napiSetup(man({names_api:{v:1,run:'9000000003-1'}}),'db');OVR['s/2000/2900/2?tok=1.y']={status:413,body:{err:'too-big'}};
  await secRefresh(SECS[0]);t('413 refresh deletes',SECST.size===0&&SECS.length===0);
  // Label tiles only over counties with names: a view elsewhere asks nothing.
  await napiSetup(man(),'db');map=MAP;const V0={...VIEW};Object.assign(VIEW,{w:-88.1,s:43.0,e:-88.0,n:43.05});ASKED=[];NAPI.l.clear();namesInView();
  t('no labels outside names counties',ASKED.length===0);Object.assign(VIEW,V0);
  // The API path deletes saved names files at open (start -> namesFilesDrop).
  STORE.set('names-053-a.json',{file:'names-053-a.json'});STORE.set('b.pmtiles',{file:'b.pmtiles'});MAN=man();DB='db';await napiSetup(MAN,'db');await namesFilesDrop();
  t('api path drops names files',!STORE.has('names-053-a.json')&&STORE.has('b.pmtiles'));
  STORE.set('names-053-b.json',{file:'names-053-b.json'});const sdel=STORE.delete;STORE.delete=()=>{throw new Error('x')};WARN=[];
  await namesFilesDrop();STORE.delete=sdel;t('NA7bc names file delete failure logged',WARN.includes('wi-names: names-file-delete'));STORE.delete('names-053-b.json');
  // The real idb() on a fake IndexedDB: a v1 device (files store with saved map files) upgrades to v2 keeping them and
  // gains sections; an upgrade blocked by an old tab rejects (the map opens without saved files) instead of hanging.
  const fakeIDB=(stores,oldv,blocked)=>({open:(name,v)=>{const q={};const d={objectStoreNames:{contains:n=>stores.has(n)},close(){},
      createObjectStore:n=>{if(stores.has(n))throw new Error('ConstraintError');stores.set(n,new Map())}};
    setTimeout(()=>{if(blocked){q.onblocked&&q.onblocked();return}q.result=d;if(v>oldv)try{q.onupgradeneeded()}catch(e){q.error=e;q.onerror();return}q.onsuccess()},0);return q}});
  const V1=new Map([['files',new Map([['b.pmtiles',{file:'b.pmtiles'}]])]]);globalThis.indexedDB=fakeIDB(V1,1,false);
  let up=null;try{up=await idb()}catch(e){}
  t('v1 -> v2 upgrade keeps files',!!up&&V1.get('files').has('b.pmtiles')&&V1.has('sections')&&typeof up.onversionchange==='function');
  globalThis.indexedDB=fakeIDB(new Map(),0,true);let bl='hang';await Promise.race([idb().then(()=>{bl='ok'},()=>{bl='rejected'}),settle()]);
  t('blocked upgrade rejects',bl==='rejected');
  // Re-check outcomes through the real recheckNames: a network failure = offline (14-day rule), a server answer that isn't
  // a usable manifest (500, junk) = no names from saved areas (never the stored copy), a good one re-enables them.
  CLEARFAIL=false;LS.clear();SECST.clear();MAN=man();await napiSetup(MAN,'db');await secSave(2,T0.la,T0.lo);
  MANRESP='net';await recheckNames();t('recheck net: offline rule',!NAPI.fresh&&secUsable(SECS[0]));
  MANRESP=500;await recheckNames();t('recheck 500: areas not used',NAPI.fresh&&!secUsable(SECS[0])&&napiName(THREE)===null);
  MANRESP=man();await recheckNames();t('recheck ok: areas back',secUsable(SECS[0]));
  MANRESP='junk';await recheckNames();t('recheck junk: areas not used',!secUsable(SECS[0]));
  MANRESP=man();await recheckNames();
  // Off is sticky in this tab: an offline check or an offline re-setup never re-enables names; a fresh check saying on does.
  MODE='off';await napiTap('05300000000304',T2.la,T2.lo);MODE='';
  await namesApply(null,'net');t('off: offline check keeps off',NAPI.off);
  SECST.set('s/2028/2968/2',{sec:'s/2028/2968/2',run:'9000000001-1',built:'2026-12-01T12:00:00Z',refreshed:Date.now(),names:{},tok:'1.z'});
  await napiSetup(man({fresh:false}),'db');t('off: offline setup keeps off, loads no area',NAPI.off&&SECS.length===0);
  await namesApply(man());t('off: fresh on re-enables',!NAPI.off);
  // Remove whose delete fails: marked dead, never loaded again, the page says so.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);DELFAIL=true;const dok=await secDrop(SECS[0]);DELFAIL=false;
  t('remove failed: reported',dok===false&&JSON.parse(LS.get('wiSecDead')||'[]').includes('s/2028/2968/2')&&SECST.size===1&&WARN.includes('wi-names: section-delete'));
  await napiSetup(man({fresh:false}),'db');t('dead area not loaded, then deleted',SECS.length===0&&SECST.size===0&&!LS.has('wiSecDead'));
  // A write in flight when names go off is deleted again.
  await napiSetup(man(),'db');PUTHOOK=async()=>{MODE='off';await napiTap('05300000000305',T2.la,T2.lo);MODE=''};
  const rr=await secSave(2,T0.la,T0.lo);t('write across off deleted',rr==='off'&&SECST.size===0&&SECS.length===0);
  // A sweep that can't read storage marks every area dead; a failed delete marks that one.
  LS.clear();await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);GETFAIL=true;WARN=[];await napiSetup(man({fresh:false}),'db');GETFAIL=false;
  t('unreadable: all dead',LS.get('wiSecDead')==='1'&&SECS.length===0&&WARN.includes('wi-names: sections-unreadable'));
  await napiSetup(man(),'db');t('cleared after',SECST.size===0&&!LS.has('wiSecDead'));
  await secSave(2,T0.la,T0.lo);DELFAIL=true;await napiSetup(man({counties:man().counties.map(c=>({...c,api:undefined}))}),'db');DELFAIL=false;
  t('sweep delete failed: marked',JSON.parse(LS.get('wiSecDead')||'[]').includes('s/2028/2968/2'));
  await napiSetup(man(),'db');t('marked area never loaded, deleted',SECS.length===0&&SECST.size===0&&!LS.has('wiSecDead'));
  // A refresh whose new copy can't be written (storage full): the old copy is dropped, never served again.
  LS.clear();SECST.clear();await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);
  await napiSetup(man({names_api:{v:1,run:'9000000005-1'}}),'db');OVR['s/2028/2968/2?tok='+SECS[0].tok]={status:200,body:{...TABLE['s/2028/2968/2'].body,run:'9000000005-1',names:{[ONE]:['TEST OWNER ONE']}}};
  PUTFAIL=true;const rf=await secRefresh(SECS[0]);PUTFAIL=false;NAPI.t.clear();
  t('refresh write failed: old copy dropped',rf==='fail'&&SECS.length===0&&SECST.size===0&&napiName(THREE)===null&&!NAPI.ok.has('s/2028/2968/2'));
  // Body read aborted / timed out: a network failure (offline rule), not a bad answer.
  MANRESP='bodyfail';await recheckNames();t('recheck body abort: offline',!NAPI.fresh&&!NAPI.bad);MANRESP=man();
  // A recheck picks up a county whose names were added and the API turning on.
  MAN=man();await napiSetup(MAN,'db');await namesApply(man({counties:man().counties.map(c=>c.fips==='125'?{...c,api:1}:c)}));
  t('recheck: county added',NAPI.fips.has('125'));
  MAN=man({names_api:undefined});await napiSetup(MAN,'db');t('starts off',!NAPI.on);await namesApply(man());t('recheck: api turned on',NAPI.on&&NAPI.fips.has('053'));
  // The label tile holding a "Use my location" fix is never asked; the others are.
  await napiSetup(man(),'db');map=MAP;Z=14;NAPI.gps=[-90.87,44.335];ASKED=[];NAPI.l.clear();namesInView();await settle();
  t('gps tile not asked',ASKED.length>0&&!ASKED.some(u=>u.endsWith('l/14/4056/5936')));NAPI.gps=null;
  // "Use my location" through the real button (geolocation fake -> map move -> label requests): the fix is recorded
  // before the map moves, so a map that settles (idle -> namesInView) before show() runs never asks the user's own tile.
  await napiSetup(man(),'db');NAPI.gps=null;NAPI.l.clear();ASKED=[];Z=14;
  {let click=null,SHOWN=null;const P={};const $f=id=>P[id]||(P[id]={innerHTML:'',addEventListener:(e,f)=>{if(id==='loc'&&e==='click')click=f}});
    const nav={geolocation:{getCurrentPosition:ok=>ok({coords:{latitude:tLat(5936.5,14),longitude:tLon(4056.5,14)}})}};
    // The fake map moves its view like the real one (3 x 1 z14 tiles): the user's own tile is the middle one, which a
    // fix recorded after the move would send first (the send-time check alone wouldn't catch it).
    const V1={...VIEW};map={...MAP,jumpTo:o=>{Z=o.zoom;const hw=.03,hh=.003;Object.assign(VIEW,{w:o.center[0]-hw,e:o.center[0]+hw,s:o.center[1]-hh,n:o.center[1]+hh});namesInView()}};
    (($,navigator,show)=>eval(LOCBTN))($f,nav,(la,ln,w)=>{SHOWN=[la,ln,w]});click();await settle();
    t('use my location: own label tile never asked',!!click&&!!SHOWN&&SHOWN[2]==='your location'&&ASKED.length>0&&!ASKED.some(u=>u.endsWith('l/14/4056/5936')));
    map=MAP;NAPI.gps=null;Object.assign(VIEW,V1)}
  // One refresh run at a time.
  await napiSetup(man(),'db');await secSave(2,T0.la,T0.lo);await napiSetup(man({names_api:{v:1,run:'9000000006-1'}}),'db');
  OVR['s/2028/2968/2?tok='+SECS[0].tok]={status:200,body:{...TABLE['s/2028/2968/2'].body,run:'9000000006-1'}};
  ASKED=[];await Promise.all([secRefreshAll(),secRefreshAll()]);t('one refresh run',ASKED.filter(u=>u.includes('?tok=')).length===1);
  // No database (IndexedDB upgrade blocked): saving fails and says so, nothing asked.
  await napiSetup(man(),null);ASKED=[];t('no db: save fails',await secSave(2,T0.la,T0.lo)==='nodb'&&ASKED.length===0&&SECS.length===0);
  // QA NA6 B1: at most LBL_MAX (2) label requests in flight, nearest the center first, the rest queued.
  await napiSetup(man(),'db');map=MAP;Z=14;NAPI.gps=null;NAPI.l.clear();ASKED=[];HELD=[];MAXINF.l=MAXINF.p=0;HOLD=true;namesInView();await tick();
  const lq0=NAPI.lq.length;t('labels: 2 in flight, the rest queued',nl()===2&&lq0>=2&&MAXINF.l===2);
  await drain();t('labels: all asked, never more than 2 at once',nl()===2+lq0&&MAXINF.l===2&&NAPI.lf===0&&NAPI.lq.length===0);
  // A tap goes out at once beside the 2 in flight; no queued label starts until it's answered.
  await napiSetup(man(),'db');NAPI.l.clear();ASKED=[];HELD=[];MAXINF.l=MAXINF.p=0;HOLD=true;HOLDP=true;namesInView();await tick();
  const tq=napiTap(TWO,T0.la,T0.lo);await tick();
  t('tap: sent at once beside 2 labels',ASKED.length===3&&ASKED[2]===ROOT+'p/2028/2968/'+TWO&&NAPI.lq.length>0);
  rel('l');await tick();
  t('tap: no queued label starts while a tap is pending',nl()===2);
  rel('p');await tq;await tick();
  t('tap: labels resume after the tap',nl()===3&&ownerOf(TWO)==='TEST OWNER TWO & TEST SECOND OWNER');
  HOLDP=false;await drain();HOLD=false;HELD=[];
  // A tile queued before a "Use my location" fix is dropped when its turn comes.
  await napiSetup(man(),'db');NAPI.l.clear();ASKED=[];HELD=[];HOLD=true;namesInView();await tick();
  const queued=NAPI.lq.map(j=>j.k);NAPI.gps=[-90.87,44.335];await drain();HOLD=false;NAPI.gps=null;
  t('queued gps tile never asked',queued.includes('14/4056/5936')&&!ASKED.some(u=>u.endsWith('l/14/4056/5936')));
  // A tap refused with 429 is retried once after 300-800 ms; a second 429 reads "unavailable" (no third request).
  await napiSetup(man(),'db');const R1='05300000000400',R2='05300000000401',B429={status:429,body:{Reason:'ReservedFunctionConcurrentInvocationLimitExceeded'}};
  SEQ['p/2028/2968/'+R1]=[B429,{status:200,body:{n:['TEST RETRY OWNER']}}];ASKED=[];let t0=Date.now();await napiTap(R1,T0.la,T0.lo);const dt=Date.now()-t0;
  t('429 tap retried once',ASKED.length===2&&ownerOf(R1)==='TEST RETRY OWNER'&&dt>=290&&dt<2000);
  SEQ['p/2028/2968/'+R2]=[B429,B429,{status:200,body:{n:['TEST RETRY OWNER']}}];ASKED=[];await napiTap(R2,T0.la,T0.lo);
  t('429 tap: no second retry',ASKED.length===2&&ownerOf(R2)==='Owner name unavailable right now');
  // A label 429 drops the queue and pauses labels for a minute, never taps.
  await napiSetup(man(),'db');map=MAP;Z=14;NAPI.l.clear();ASKED=[];LBL429=true;namesInView();await settle();LBL429=false;
  t('label 429: queue dropped',nl()===2&&NAPI.lq.length===0&&NAPI.lf===0);
  ASKED=[];NAPI.l.clear();namesInView();await settle();t('label 429: labels paused',ASKED.length===0);
  await napiTap(ONE,T0.la,T0.lo);t('label 429 never pauses taps',ASKED.length===1&&ownerOf(ONE)==='TEST OWNER ONE');
  NAPI.busyAt=Date.now()-6e4-1;ASKED=[];napiAge();await settle();t('labels resume after the pause without a map move',nl()>0);
  // QA 2026-12-05 (NA-lbl): a label 429 shows one quiet line (not again on the next refusal); a label answer clears it only
  // a full minute after the last 429 (no flapping); names off and a recheck that ends the API path clear it at once.
  {const NOTE=[];await napiSetup(man(),'db');map=MAP;Z=14;NAPI.note=v=>NOTE.push(v);NAPI.l.clear();LBL429=true;namesInView();await settle();
    t('label 429: paused line shown once',NOTE.join()==='true'&&NAPI.lp);
    NAPI.busyAt=Date.now()-6e4-1;NAPI.l.clear();namesInView();await settle();LBL429=false;t('label 429 again: not repeated',NOTE.join()==='true');
    MODE='busy';await napiTap('05300000000110',T0.la,T0.lo);MODE='';t('a tap answer leaves the line',NOTE.join()==='true');
    NAPI.busyAt=Date.now()-6e4-1;NAPI.l.clear();namesInView();await settle();t('a label answer within a minute of a 429 keeps the line',NOTE.join()==='true'&&NAPI.lp);
    NAPI.lpAt=Date.now()-6e4-1;NAPI.l.clear();namesInView();await settle();t('labels back a minute later: line cleared',NOTE.join()==='true,false'&&!NAPI.lp);
    LBL429=true;NAPI.busyAt=Date.now()-6e4-1;NAPI.l.clear();namesInView();await settle();LBL429=false;await napiOff();
    t('names off clears the line',NOTE.join()==='true,false,true,false'&&!NAPI.lp);
    MAN=man();await napiSetup(MAN,'db');NOTE.length=0;NAPI.l.clear();LBL429=true;namesInView();await settle();LBL429=false;
    await namesApply(man({names_api:undefined}));t('a recheck that ends the API path clears the line',NOTE.join()==='true,false'&&!NAPI.lp);
    MAN=man();await napiSetup(MAN,'db');NOTE.length=0;NAPI.l.clear();LBL429=true;namesInView();await settle();LBL429=false;
    await namesApply(man({counties:man().counties.map(c=>c.fips==='053'?{...c,api:undefined}:c)}));t('a recheck that drops a county clears the line',NOTE.join()==='true,false'&&!NAPI.lp);
    NAPI.note=()=>{}}
  await napiSetup(man(),'db');const R3='05300000000402';SEQ['p/2028/2968/'+R3]=[B429,{status:200,body:{n:null}}];await napiTap(R3,T0.la,T0.lo);
  t('a tap whose retry worked never pauses labels',NAPI.busyAt===0);
  const R4='05300000000403';SEQ['p/2028/2968/'+R4]=[B429,{status:200,body:{n:null}}];ASKED=[];await napiTap(R4,T0.la,T0.lo,false,'',()=>false);
  t('a 429 tap after a newer tap: not retried',ASKED.length===1);
  const R6='05300000000405';SEQ['p/2028/2968/'+R6]=[B429,{status:200,body:{n:null}}];ASKED=[];let cur6=true;const q6=napiTap(R6,T0.la,T0.lo,false,'',()=>cur6);await tick();cur6=false;await q6;
  t('a 429 tap outdated during its wait: not retried',ASKED.length===1);
  // Any other 429 (a saved-area save / refresh) pauses labels too, and they come back after the minute without a map move.
  SECST.clear();await napiSetup(man(),'db');map=MAP;Z=14;NAPI.l.clear();NAPI.lw=false;SEQ['s/2028/2968/2']=[B429];const sv429=await secSave(2,T0.la,T0.lo);
  ASKED=[];namesInView();await settle();t('section 429 pauses labels',sv429==='busy'&&NAPI.busyAt>0&&ASKED.length===0&&NAPI.lw);
  NAPI.busyAt=Date.now()-6e4-1;ASKED=[];napiAge();await settle();t('labels resume after a section 429',nl()>0);
  // The last label in flight refused with nothing queued: the refused tile is asked again after the pause, no map move.
  await napiSetup(man(),'db');NAPI.l.clear();NAPI.lw=false;{const at=Date.now(),k='14/4056/5936';NAPI.l.set(k,at);NAPI.lq=[{k,at,z:14,x:4056,y:5936}];
    LBL429=true;ASKED=[];lblPump();await settle();LBL429=false;t('last label 429: pause noted',nl()===1&&NAPI.lq.length===0&&NAPI.lw);
    NAPI.busyAt=Date.now()-6e4-1;NAPI.l.set(k,Date.now()-NAPI_TTL);ASKED=[];napiAge();await settle();t('last label 429: tile asked again',ASKED.some(u=>u.endsWith('l/'+k)))}
  const R5='05300000000404';SEQ['p/2028/2968/'+R5]=[B429,{status:200,body:{n:null}}];ASKED=[];await napiTap(R5,T0.la,T0.lo,false,'',()=>true);
  t('a 429 tap still current: retried',ASKED.length===2);
  // QA NA6 L1: no label request below the zoom where labels draw (OWNZ).
  await napiSetup(man(),'db');NAPI.l.clear();ASKED=[];Z=12.9;namesInView();await settle();t('no labels below OWNZ',ASKED.length===0);
  Z=13;namesInView();await settle();t('labels from OWNZ',nl()>0);Z=14;
  // QA NA6 L2: a public tax-roll class names its owner without a lookup.
  ASKED=[];for(const c of ['state','county','fed','cfl'])await napiTap('05300000000500',T0.la,T0.lo,false,c);
  t('public owner: no lookup',ASKED.length===0);await napiTap('05300000000500',T0.la,T0.lo,false,'mfl-open');t('other class: looked up',ASKED.length===1);
  // QA NA6 B2: a saved area's row names a nearby town (nearest() takes degrees west).
  t('saved area town',secTown(T0.la,T0.lo)==='Black River Falls');
  console.log(JSON.stringify(r));
})().catch(e=>console.log(JSON.stringify([...r,'threw '+e+' '+(e.stack||'').split('\n')[1]])));""")


# Each mutant removes one privacy rule from the page; the test above must then fail.
NA5_MUTANTS = [
    ("esc() on the owner text", "<p>${esc(publicOwner(cls)||ownerOf(pid))}</p>", "<p>${publicOwner(cls)||ownerOf(pid)}</p>"),
    ("off answers handled", "if(b&&b.off===true){await napiOff();", "if(b&&b.off===false){await napiOff();"),
    ("off deletes saved areas", "async function secClear(db){for(let i=0;i<2&&db;i++)", "async function secClear(db){return true;for(let i=0;i<2&&db;i++)"),
    ("off drops answers", "async function napiOff(){NAPI.off=true;NAPI.t.clear();", "async function napiOff(){NAPI.off=true;"),
    ("no lookups after off", "async function napiTap(pid,lat,lng,mine,cls,cur){if(!NAPI.on||NAPI.off||", "async function napiTap(pid,lat,lng,mine,cls,cur){if(!NAPI.on||"),
    ("1 h memory TTL", "const NAPI_TTL=36e5,", "const NAPI_TTL=36e9,"),
    ("dropped after 10 min hidden", "function napiResume(ms){if(ms>NAPI_HIDDEN){NAPI.t.clear();", "function napiResume(ms){if(ms>NAPI_HIDDEN){"),
    ("14-day saved areas", "SECTION_DAYS=14,", "SECTION_DAYS=1400,"),
    ("failure is never Private", "napiKnown(pid)?'Private':napiDown()", "'Private'"),
    ("failure text the same for all", "return n?n.map(String).join(' & '):napiKnown(pid)?'Private':napiDown()}",
     "return n?n.map(String).join(' & '):napiKnown(pid)?'Private':napiDown()+pid}"),
    ("names-off counties never asked", "NAPI.fips=new Set(NAPI.on?cs.filter(apiOn).map(c=>c.fips):[]);",
     "NAPI.fips=new Set(NAPI.on?cs.map(c=>c.fips):[]);"),
    ("NA7bc: only the names API marker turns a county on", "const apiOn=c=>!!c&&c.api===1;", "const apiOn=c=>!!c&&!!(c.api||c.names);"),
    ("NA7bc: re-check counts only marked counties", "fips=new Set(on?(m.counties||[]).filter(apiOn).map(c=>c.fips):[])",
     "fips=new Set(on?(m.counties||[]).filter(c=>c.api||c.names).map(c=>c.fips):[])"),
    ("NA7bc: the names-file path stays off", "const NAMES_FILES=false;", "const NAMES_FILES=true;"),
    ("NA7bc: re-check unmarks a county's own lines", "if(apiOn(c)&&!apiOn(n)){delete c.api;OWNF.delete(c.fips);unmark=true}", ""),
    ("NA7bc: nameOf never reads a names file", "if(!NAMES_FILES)return null;", ""),
    ("API path drops names files", "async function namesFilesDrop(){if(DB)try", "async function namesFilesDrop(){if(false)try"),
    ("NA7bc: a failed names file delete is logged", "catch(e){napiLog('names-file-delete')}", "catch(e){}"),
    ("visibility listener records hidden time", "doc.addEventListener('visibilitychange',()=>{if(doc.hidden)hidAt=Date.now();", "doc.addEventListener('visibilitychange',()=>{if(doc.hidden)hidAt=0;"),
    ("413 on refresh drops the area", "a.status===410||a.status===413)){await secDrop(s)", "a.status===410)){await secDrop(s)"),
    ("one county off deletes its areas", "SECTION_DAYS*864e5||Object.keys(s.names).some(p=>!napiAsk(p))){", "SECTION_DAYS*864e5){"),
    ("labels only over counties with names", "if(!NAPI.box.some(c=>meets(c,bb)))continue;", ""),
    ("v1 upgrade keeps files", "if(!d.objectStoreNames.contains('files'))d.createObjectStore", "d.createObjectStore"),
    ("blocked upgrade rejects", "r.onblocked=()=>no(new Error('blocked'));", ""),
    ("off clears the labels", "secDead(!await secClear(NAPI.db));\n  LBLN++;refreshLabels();", "secDead(!await secClear(NAPI.db));\n"),
    ("recheck: server answer never falls back to offline", "if(r){st='bad';try{", "if(r){st='net';try{"),
    ("recheck bad: saved areas not used", "const secUsable=s=>!NAPI.bad&&", "const secUsable=s=>"),
    ("off sticky across an offline setup", "NAPI.off=NAPI.off&&!(m&&m.fresh);", "NAPI.off=false;"),
    ("off sticky: sweep loads nothing", "if(!s||NAPI.off||!NAPI.on||", "if(!s||!NAPI.on||"),
    ("remove failure reported", "catch(e){ok=false;napiLog('section-delete');secDeadAdd(s.sec)}", "catch(e){}"),
    ("dead areas never loaded", "||(dead!==true&&dead.includes(r.sec))||", "||"),
    ("write across off deleted", "if(NAPI.off||!NAPI.on||Object.keys(s.names).some(p=>!napiAsk(p))){", "if(false){"),
    ("unreadable storage marks all dead", "catch(e){napiLog('sections-unreadable');secDead(true);return}", "catch(e){}"),
    ("sweep delete failure marked", "if(r&&typeof r.sec==='string')still.push(r.sec)}continue}", "}continue}"),
    ("refresh confirmed only after its write", "if(!await secPut(rec)){await secDrop(s);return NAPI.off?'off':'fail'}\n  NAPI.ok.add(s.sec);return 'ok'}", "NAPI.ok.add(s.sec);await secPut(rec);return 'ok'}"),
    ("gps tile never asked", "if(NAPI.gps){const g=tileXY(NAPI.gps[0],NAPI.gps[1],lz);if(g[0]===x&&g[1]===y){NAPI.l.delete(k);continue}}", ""),
    ("label requests capped in flight (NA6 B1)", "while(!NAPI.tp&&NAPI.lf<LBL_MAX&&", "while(!NAPI.tp&&"),
    ("taps go ahead of queued labels (NA6 B1)", "while(!NAPI.tp&&NAPI.lf<LBL_MAX&&", "while(NAPI.lf<LBL_MAX&&"),
    ("a 429 tap retried at most once (NA6 B1)", "if(a&&a.status===429&&!NAPI.off&&(!cur||cur())){", "for(let i=0;i<2&&a&&a.status===429&&!NAPI.off&&(!cur||cur());i++){"),
    ("a 429 tap retried (NA6 B1)", "if(a&&a.status===429&&!NAPI.off&&(!cur||cur())){", "if(false){"),
    ("label 429 never pauses taps (NA6 B1)", "async function napiTap(pid,lat,lng,mine,cls,cur){", "async function napiTap(pid,lat,lng,mine,cls,cur){if(Date.now()-NAPI.busyAt<6e4)return;"),
    ("labels resume after a pause (NA6 B1)", "else if(NAPI.lw&&Date.now()-NAPI.busyAt>=6e4)napiLabels()}", "}"),
    ("only an outdated tap skips the retry (NA6 B1)", "(!cur||cur())){await", "(!cur)){await"),
    ("no labels below the draw zoom (NA6 L1)", "const z=map.getZoom();if(z<OWNZ)return;", "const z=map.getZoom();if(z<OWNZ-1)return;"),
    ("public owners never looked up (NA6 L2)", "||!napiAsk(pid)||publicOwner(cls))return;", "||!napiAsk(pid))return;"),
    ("every 429 pauses labels (NA6 B1 review)", "NAPI.downAt=Date.now();if(!quiet)napiBusy()}", "NAPI.downAt=Date.now()}"),
    ("a pause schedules the resume (NA6 B1 review)", "const napiBusy=()=>{NAPI.busyAt=Date.now();NAPI.lw=true};", "const napiBusy=()=>{NAPI.busyAt=Date.now()};"),
    ("label 429 shows the paused line (NA-lbl)", "if(NAPI.on&&!NAPI.off&&a&&a.status===429)lblPaused(true);", "if(NAPI.on&&!NAPI.off&&a&&a.status===4290)lblPaused(true);"),
    ("a label answer clears the paused line (NA-lbl)", "else if(n&&typeof n==='object'&&!Array.isArray(n))lblPaused(false);", ""),
    ("the paused line clears only a minute after the last 429 (NA-lbl)", "else if(!force&&now-NAPI.lpAt<6e4)return;", ""),
    ("a recheck ending the API path clears the paused line (NA-lbl)", "  if(!on||lost||!fips.size)lblPaused(false,1);\n", ""),
    ("an outdated tap isn't retried after its wait (NA6 B1 review)", "if(!NAPI.off&&(!cur||cur()))a=await napiGet(path,1)}", "if(!NAPI.off)a=await napiGet(path,1)}"),
    ("saved area town in degrees west (NA6 B2)", "PLACES[nearest(la,-lo)]", "PLACES[nearest(la,lo)]"),
    ("Use my location: fix recorded by the button", "    NAPI.gps=[lng,lat];\n    if(map)map.jumpTo(", "    if(map)map.jumpTo("),
    ("Use my location: fix recorded before the map moves", "NAPI.gps=[lng,lat];\n    if(map)map.jumpTo({center:[lng,lat],zoom:Math.max(map.getZoom(),13)});",
     "if(map)map.jumpTo({center:[lng,lat],zoom:Math.max(map.getZoom(),13)});NAPI.gps=[lng,lat];"),
    ("body read failure is offline", "text=r.ok?await r.text():''}catch(e){r=null}", "text=r.ok?await r.text().catch(()=>''):''}catch(e){r=null}"),
    ("recheck picks up added counties", "NAPI.on=on;NAPI.fips=fips;NAPI.box=", "if(lost){NAPI.on=on;NAPI.fips=fips}NAPI.box="),
    ("one refresh run at a time", "return SECRF||(SECRF=", "return (SECRF="),
    ("placeholders never asked (S42)", "&&!/^\\d{3}\\s*[A-Z][A-Z .&\\/'\\u2019-]*$/i.test(pid);", ";"),
    ("IDs percent-encoded (S42)", "'p/'+x+'/'+y+'/'+encodeURIComponent(pid)", "'p/'+x+'/'+y+'/'+pid"),
    ("no cache, no cookies", "{cache:'no-store',credentials:'omit',", "{"),
    ("answers validated", "(a.body.n===null||okNames(a.body.n))", "true"),
    ("saved area used online only when current", "&&(NAPI.ok.has(s.sec)||secCurrent(s))))", "))"),
    ("refused token deletes", "if(a&&(a.status===410||a.status===413)){await secDrop(s);return 'gone'}", ""),
    ("names-off manifest deletes areas", "NAPI.off||!NAPI.on||!NAPI.fips.size||(dead", "NAPI.off||(dead"),
    ("areas expire at open", "||now-s.refreshed>=SECTION_DAYS*864e5||Object.keys", "||Object.keys"),
    ("areas expire in memory", "for(const s of SECS.slice())if(now-s.refreshed>=SECTION_DAYS*864e5){secDrop(s);ch=true}", ""),
    ("bundle keeps only counties with names", "if(v&&napiAsk(p))names[p]=v}", "if(v)names[p]=v}"),
    ("areas need a names check within 30 min", "(!NAPI.fresh||(Date.now()-NAPI.checkedAt<NAPI_RECHECK&&(", "(!NAPI.fresh||(true&&("),
    ("re-check: API off / county off deletes areas", "NAPI.t.clear();NAPI.l.clear();await secSweep()}", "NAPI.t.clear();NAPI.l.clear()}"),
    ("re-check failure is offline, not confirmed", "if(st==='net'){NAPI.fresh=false;return}", "if(st==='net'){NAPI.checkedAt=Date.now();return}"),
    ("off: tombstone when the delete fails", "secDead(!await secClear(NAPI.db));", "await secClear(NAPI.db);"),
    ("tombstone honoured at open", "if(secDead()){if(await secClear(db))secDead(false);return}", ""),
    ("no database: secSave refuses", "if(!NAPI.db||secDead())return 'nodb';", ""),
    ("Use my location never sent", "  if(mine)return;\n", ""),
    ("county removal deletes its areas", "if(ks.some(p=>fipsOf(p)===c.fips)||(!ks.length&&c.bbox&&meets(c.bbox,bb)))await secDrop(s)}}", "}}"),
    ("the API path is off by default", "NAPI.on=NAPI_FLAG||!!(m&&m.names_api&&m.names_api.v===1);", "NAPI.on=true;"),
    ("label names only for counties with names", "const v=okNames(n[p]);if(v&&napiAsk(p))NAPI.t.set(p,{n:v,at:t})", "NAPI.t.set(p,{n:n[p],at:t})"),
]


def na5_verdict(code, out, err=""):
    """A mutant run's verdict. killed: Node exited 0 and printed a JSON list of failed test names (no "threw " entry);
    survived: that list is empty; crashed: anything else (a SyntaxError in the mutated page, a harness throw, no
    output), which proves nothing about the rule and fails the check like a mutant that didn't apply."""
    try:
        got = json.loads(out) if code == 0 else None
    except ValueError:
        got = None
    if not isinstance(got, list) or not all(isinstance(x, str) for x in got) or any(x.startswith("threw ") for x in got):
        return "crashed"
    return "killed" if got else "survived"


def check_na5():
    contract = json.loads((ROOT / "data" / "api-contract-names-v1.json").read_text(encoding="utf-8"))
    sw = (ROOT / "src" / "sw.js").read_text(encoding="utf-8")
    cv = re.search(r"const CACHE = 'wi-v(\d+)'", sw)
    check("if (url.origin === location.origin && url.pathname.startsWith('/api/')) return;" in sw and bool(cv) and int(cv.group(1)) >= 6
          and sw.index("startsWith('/api/')) return;") < sw.index("if (url.origin === location.origin) {"),
          "NA5: sw.js passes /api/ (owner-name lookups) straight to the network before any caching (CACHE wi-v6+)")
    pv = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")
    check("<b>Saved map areas.</b>" in pv and "keeps no record of which places or parcels were looked up" in pv
          and "can’t be turned back into your IP address" in pv and "deleted if they haven’t been updated for 14 days" in pv
          and "answers owner-name lookups (AWS Lambda)" in pv and "one whole file per county" not in pv
          and "never show names more than 30 days old" not in pv and "we send its parcel number and the map square it’s in" in pv
          and "Saved county maps don’t keep owner names." in pv
          and "and for a map area you save for offline use (we send that area’s map square)" in pv
          and "Amazon’s firewall in front of the site also counts requests per IP address over a few minutes so it can "
              "block floods; we don’t turn on its logs." in pv
          and "blocks request floods (AWS WAF). We don’t turn on request or firewall logs, so we never see IP addresses, and we don’t copy or use Amazon’s built-in traffic reports." in pv,
          "NA5 / NA7bc: privacy.html describes owner names as lookups only (no whole county names file), the per-network "
          "counts, saved map areas (14 days, their map square sent), saved county maps without names, the lookup host and "
          "the WAF (per-IP counts, no firewall logs)")
    check("nothing you tap leaves your device." not in mp_src and "a tapped parcel’s number and the part of the map on screen may be sent to this site to look up owner names" in mp_src
          and "landAt(lat,lng,why==='your location');" in mp_src and "if(NAPI.on)await napiTap(pidAt(lat,lng),lat,lng,mine,parcelAt(lat,lng).cls,()=>tok===landTok);" in mp_src and "NAPI.mine=!!mine;if(mine)NAPI.gps=[lng,lat];" in mp_src
          and "if(!start.w){start.w=1;napiWatch(document,recheckNames);setInterval(napiAge,6e4);setInterval(()=>{if(!document.hidden)recheckNames()},NAPI_RECHECK);}" in mp_src
          and mp_src.index("napiWatch(document,recheckNames)") > mp_src.index("async function start(")
          and "await namesFilesDrop();" in mp_src and "setInterval(()=>{if(!document.hidden)recheckNames()},NAPI_RECHECK);" in mp_src
          and "r.onblocked=()=>no(new Error('blocked'))" in mp_src and "r.result.onversionchange=()=>r.result.close()" in mp_src,
          "NA5: the map's fine print says a tapped parcel's number and the view may be sent; Use my location is never looked up; "
          "the IndexedDB v2 upgrade can't hang behind an old tab")
    check("id=\"savesec\"" in mp_src and "const NAPI_DOWN={busy:'Owner name unavailable right now',net:'Owner names need a connection',mine:'Tap the parcel on the map to look up its owner name'};" in mp_src
          and "if(NAPI.on)await napiTap(pidAt(lat,lng),lat,lng,mine,parcelAt(lat,lng).cls,()=>tok===landTok);else if(f&&!NAMES.has(f))await ensureNames(f);" in mp_src
          and "NAPI.ui=drawSave;await napiSetup(MAN,DB);" in mp_src and mp_src.index("await napiSetup(MAN,DB)") < mp_src.index("map=new maplibregl.Map(")
          and "function nameOf(pid){if(NAPI.on)return napiName(pid);" in mp_src and "const namesOf=c=>'';" in mp_src
          and "function ensureNames(fips){if(NAPI.on||!NAMES_FILES)return Promise.resolve();" in mp_src
          and "indexedDB.open('wiMap',2)" in mp_src and "createObjectStore('sections',{keyPath:'sec'})" in mp_src
          and "napiResume(Date.now()-hidAt)" in mp_src and "setInterval(napiAge,6e4);" in mp_src
          and "await secDropCounty(c);" in mp_src,
          "NA5: the names API path is wired: taps looked up before the panel, set up (and saved areas swept) before the map is "
          "drawn, no names files on that path, the sections store, the memory TTL timers, county removal deletes its areas")
    check('<div class="mbot"><p class="lblnote" id="lblnote" role="status" aria-live="polite"></p><p class="credits" id="credits">' in mp_src
          and ".mbot{position:absolute;left:0;right:0;bottom:0;pointer-events:none}.mbot .credits{pointer-events:auto}" in mp_src
          and re.search(r"\.lblnote\{[^}]*pointer-events:none", mp_src) is not None
          and "const LBL_PAUSED='Owner labels paused: tap a property to see its owner.';" in mp_src
          and "NAPI.note=on=>{$('lblnote').textContent=on?LBL_PAUSED:''};NAPI.ui=drawSave;await napiSetup(MAN,DB);" in mp_src,
          "NA-lbl: label tiles paused by a 429 show the quiet line \"Owner labels paused: tap a property to see its owner.\" "
          "in its own polite status line (#lblnote) over the bottom of the map above the credits (absolute, taps pass through, nothing "
          "below moves), set once and cleared a minute after the last 429")
    check(mp_src.count("fetch(napiRoot()+path") == 1 and mp_src.count("napiRoot()") == 1
          and "const napiRoot=()=>new URL('../../api/names/v1/',DATA).href;" in mp_src,
          "NA5: one fetch for every names lookup, to /api/names/v1/ on the map data's own host")
    check([na5_verdict(*c) for c in ((0, '["a test"]'), (0, "[]"), (1, "", "SyntaxError"), (0, '["a", "threw Error: x"]'),
                                     (0, ""), (0, '{"a": 1}'), (0, "[1]"), (1, '["a test"]'))]
          == ["killed", "survived", "crashed", "crashed", "crashed", "crashed", "crashed", "crashed"],
          "NA5: a mutant counts as killed only when Node exits 0 with a list of failed test names and no 'threw' entry")
    if not node:
        return

    # The virtual clock itself: due order (not call order), ties in call order, a cleared timer never fires, Date.now
    # moves by the waits, promise chains settle before the next timer.
    ck = (NODE_CLOCK + "const o=[],t0=Date.now();setTimeout(()=>o.push('c'),8000);const x=setTimeout(()=>o.push('x'),10);"
          "setTimeout(()=>{o.push('a');Promise.resolve().then(()=>o.push('a2'))},220);setTimeout(()=>o.push('b'),220);"
          "clearTimeout(x);setTimeout(()=>{o.push('z');console.log(JSON.stringify([o,Date.now()-t0>=8000]))},8001);")
    ckr = node_many(node, [ck])[0]
    check(ckr[1] == '[["a","a2","b","c","z"],true]', f"dx-v: the Node harness's virtual clock: {ckr[1][:200]} {ckr[2][:200]}")
    code, out, err = node_many(node, [_na5_js(mp_src, contract)])[0]
    check(code == 0 and out == "[]", f"NA5: names API client tests failed: {out[:600]} {err[:300]}")
    # The QA flag: ?names=api turns the path on for the tab (sessionStorage), ?names=file off.
    flag = re.search(r"const NAPI_FLAG=.*?\}\)\(\);", mp_src, re.S).group(0)
    fjs = ("const S=new Map();globalThis.sessionStorage={getItem:k=>S.has(k)?S.get(k):null,setItem:(k,v)=>S.set(k,String(v)),removeItem:k=>S.delete(k)};\n"
           "const r=[];const f=q=>{globalThis.location={search:q};return eval(" + json.dumps(flag.replace("const NAPI_FLAG=", "")) + ")};\n"
           "r.push(f(''),f('?names=api'),f(''),f('?names=file'),f(''));console.log(JSON.stringify(r))")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "flag.js"
        f.write_text(fjs, encoding="utf-8")
        rr = subprocess.run([node, str(f)], capture_output=True, text=True, timeout=30)
        check(rr.stdout.strip() == "[false,true,true,false,false]", f"NA5: the ?names=api / ?names=file QA flag: {rr.stdout.strip()[:200]} {rr.stderr.strip()[:200]}")
    if code != 0 or out != "[]":
        return
    # A mutant whose code drifted (not in the page exactly once) didn't apply: reported on its own line, never counted as killed.
    drift = [why for why, old, new in NA5_MUTANTS if mp_src.count(old) != 1]
    live = [(why, old, new) for why, old, new in NA5_MUTANTS if mp_src.count(old) == 1]
    res = node_many(node, [_na5_js(mp_src.replace(old, new), contract) for _, old, new in live])
    verdicts = [(why, na5_verdict(*rr)) for (why, _, _), rr in zip(live, res)]
    alive = [why for why, v in verdicts if v == "survived"]
    crashed = [why for why, v in verdicts if v == "crashed"]
    check(not drift, f"NA5: {len(drift)} mutant(s) didn't apply (their code changed; update NA5_MUTANTS): {drift}")
    check(not alive, f"NA5: {len(alive)} mutant(s) survived (removing the rule didn't fail the tests): {alive}")
    check(not crashed, f"NA5: {len(crashed)} mutant(s) crashed (a syntax error or the harness threw, so no test failed by "
                       f"name; fix the replacement or the harness): {crashed}")
    print(f"NA5 mutants: {sum(v == 'killed' for _, v in verdicts)} killed, {len(alive)} survived, {len(crashed)} crashed, "
          f"{len(drift)} didn't apply")



def check_na6_prep():
    """NA6 prerequisite: nothing writes the manifest's names API switch (top-level "names_api") yet, but every names-off
    path already drops it (or refuses it): the S3 kill-switch scrub, the kill-switch publish (no map data, and a folder
    that carries it), restore() / restore_county() when names are dropped, and guard()."""
    import contextlib, io, types
    sys.path.insert(0, str(ROOT / "tools"))
    import mapdata_s3 as ms
    API = {"v": 1, "run": "9000000001-1"}
    # scrub_manifest: gone at the top level and on every county.
    sm, _ = ms.scrub_manifest({"version": 2, "names_api": API, "counties": [
        {"fips": "053", "names": "names-053-bbbbbbbbbbbb.json", "names_api": API}], "files": {"names-053-bbbbbbbbbbbb.json": {}}})
    check("names_api" not in sm and all("names_api" not in c for c in sm["counties"]),
          f"NA6 prep: mapdata_s3.scrub_manifest drops names_api (top level and per county): {sorted(sm)}")

    # The kill-switch publish (names off, no map data this run): the rewritten S3 manifest has no names_api, also when
    # nothing else owner-derived is live (the switch alone is enough to rewrite it).
    saved = {k: os.environ.pop(k, None) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID")}

    def fake(objs, man, put, putfail=False):
        def run(cmd):
            if putfail and cmd[2] == "put-object":
                return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown)")
            if cmd[2] == "list-objects-v2":
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                    {"Contents": [{"Key": k, "ETag": '"e"', "Size": 1} for k in objs]}))
            if cmd[2] == "get-object":
                Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_text(json.dumps(man), encoding="utf-8")
                return types.SimpleNamespace(returncode=0, stdout=json.dumps({"Metadata": {"run": "42"}}), stderr="")
            if cmd[2] == "put-object" and cmd[cmd.index("--key") + 1].endswith("manifest.json"):
                put.append(json.loads(Path(cmd[cmd.index("--body") + 1]).read_text(encoding="utf-8")))
            return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
        return run
    base = {"fips": "053", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles", "ids": "ids-053.json", "ids_kind": "all"}
    for why, c, files in (("names files live", dict(base, names="names-053-aaaaaaaaaaaa.json", own="own-053.pmtiles"),
                           ["names-053-aaaaaaaaaaaa.json", "own-053.pmtiles"]),
                          ("only the switch left", dict(base, names=None, own=None), [])):
        man = {"version": 2, "names_api": API, "counties": [c],
               "files": {n: {} for n in ["base-053.pmtiles", "overlays-053.pmtiles", "ids-053.json"] + files}}
        objs = ["site/map/data/" + n for n in ["manifest.json"] + list(man["files"])]
        put = []
        with contextlib.redirect_stdout(io.StringIO()):
            ms.publish(str(ROOT / "nonexistent-map-data"), "error", False, "b", "d", run=fake(objs, man, put))
        check(len(put) == 1 and "names_api" not in put[0] and put[0]["counties"][0].get("names") is None,
              f"NA6 prep: the kill-switch publish rewrites the S3 manifest without names_api ({why}): {len(put)} put(s)")
    # Names live with no map data this run and NAMES_API_CLIENT true: S3 keeps the last good copy untouched (with the
    # variable unset the switch is removed: check_na6).
    put = []
    with contextlib.redirect_stdout(io.StringIO()):
        ms.publish(str(ROOT / "nonexistent-map-data"), "error", True, "b", "d", api_client=True,
                   run=fake(["site/map/data/manifest.json"], {"version": 2, "names_api": API, "counties": [], "files": {}}, put))
    check(put == [], "NA6 prep: names live and no map data: the live manifest is left alone")
    # The manifest rewrite fails with names off: the switch left on counts as left (named_left), the publish goes red.
    with _tf.TemporaryDirectory() as gt:
        os.environ["GITHUB_OUTPUT"] = str(Path(gt) / "out")
        man = {"version": 2, "names_api": API, "counties": [dict(base, names=None, own=None)],
               "files": {n: {} for n in ["base-053.pmtiles", "overlays-053.pmtiles", "ids-053.json"]}}
        red = False
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ms.publish(str(ROOT / "nonexistent-map-data"), "error", False, "b", "d", pause=lambda x: None,
                           run=fake(["site/map/data/manifest.json"], man, [], putfail=True))
        except ms.Fail:
            red = True
        out = (Path(gt) / "out").read_text(encoding="utf-8") if (Path(gt) / "out").exists() else ""
        os.environ.pop("GITHUB_OUTPUT", None)
    check(red and "named_left=1" in out, f"NA6 prep: a failed manifest rewrite that leaves names_api on is red and counted in named_left: {out!r}")
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v

    # guard() (and so mapdata_s3.check_local): names_api only while names may be published and a county has names.
    def folder(top, county_api=False, names=True):
        d = Path(_tf.mkdtemp())
        fl = {"base-053.pmtiles": b"B", "overlays-053.pmtiles": b"O", "ids-053.json": b'["053A","053B"]'}
        c = {"fips": "053", "name": "Jackson", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles",
             "ids": "ids-053.json", "ids_kind": "all", "names": None, "own": None, "status": "ok"}   # S46: its all index
        if names:   # NA7bc: names via the names API marker, never a names file
            c["api"], c["api_run"] = 1, "100-1"
        if county_api:
            c["names_api"] = API
        m = {"version": 2, "base": None, "overlays": None, "own": None, "counties": [c],
             "files": {k: {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()} for k, v in fl.items()}}
        if top:
            m["names_api"] = API
        for k, v in fl.items():
            (d / k).write_bytes(v)
        (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        return d

    def gok(d, ok):
        try:
            map_data.guard(d, names_ok=ok, names_fips={"053"})
            return True
        except map_data.Fail:
            return False
    for top, capi, names, ok, want, why in ((True, False, True, True, True, "names live and published"),
                                            (True, False, True, False, False, "names not allowed"),
                                            (True, False, False, True, False, "no county has names"),
                                            (True, False, False, False, False, "names off, no names"),
                                            (False, True, False, True, False, "a county without names carries it"),
                                            (True, True, True, True, False, "a county carries it (never written)"),
                                            (False, False, False, False, True, "no switch, names off")):
        got = gok(folder(top, capi, names), ok)
        check(got == want, f"NA6 prep: guard() with names_api: {why} -> allowed {want}, got {got}")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ms.check_local(str(folder(True, names=False)), False)
        check(False, "NA6 prep: mapdata_s3.check_local must refuse a folder whose manifest has names_api while names are off")
    except ms.Fail:
        pass

    # restore(): the switch goes with the names (names off / another list version), and with a deployed copy that has
    # it but no names; it stays only next to names restored for the same list version.
    def site(key, api=True):
        s = _fake_site(key)
        m = json.loads(s["L/manifest.json"])
        if api:
            m["names_api"] = API
        s["L/manifest.json"] = json.dumps(m).encode()
        return s
    for key, use, want_api, why in (("K1", "", False, "names off"), ("K1", "K2", False, "another list version"),
                                    (None, "K1", False, "the deployed copy has no names"),
                                    ("K1", "K1", True, "names kept for the same list version")):
        with contextlib.redirect_stdout(io.StringIO()):
            r = _restore(site(key), use)
        m = json.loads(r[2]) if r[2] else {}
        check(bool(r[2]) and ("names_api" in m) == want_api,
              f"NA6 prep: restore() keeps names_api only next to restored names ({why}): status {r[0]}")
    # restore_county(): a county entry never keeps a names API marker without its names.
    s5 = site("K1")
    m5 = json.loads(s5["L/manifest.json"])
    m5["counties"][0]["names_api"] = API
    cfg = {"fips": "053", "name": "Jackson", "bbox": [0, 0, 1, 1]}
    e, st = map_data.restore_county(m5, "L/", Path(_tf.mkdtemp()), cfg, "", fetch=lambda u: (s5[u], {}))
    check(st == "restored-no-names" and "names_api" not in e, f"NA6 prep: restore_county() drops names_api with the names: {st}")
    e, st = map_data.restore_county(m5, "L/", Path(_tf.mkdtemp()), cfg, "K1", fetch=lambda u: (s5[u], {}))
    check(st == "restored-no-names" and not e.get("names") and "names_api" not in e and "api" not in e,
          f"NA6 prep: restore_county() drops it and the names API marker even under the same list version (a restored "
          f"county isn't in the API staging): {st}")


timed(check_na6_prep)


def check_na6():
    """NA6: the manifest's names API switch (names_api) writer. Only while the repo variable NAMES_API_CLIENT is exactly
    true AND NAMES_LIVE is true AND a county keeps its names file AND (for this run's tag) this run staged a plan with
    counties. publish() carries the live switch over; --point-names-api sets it after the stage (If-Match, this run's
    manifest only). Truth tables, the kill switch, restore paths, the workflow wiring, then NA6_MUTANTS: each condition
    removed once must fail the tests."""
    import contextlib, inspect, io, types
    sys.path.insert(0, str(ROOT / "tools"))
    import mapdata_s3 as ms
    RID = "9000000002"
    TAG, OLD = RID + "-1", {"v": 1, "run": "9000000001-1"}
    named_c = {"fips": "053", "names": None, "api": 1, "api_run": "100-1"}   # NA7bc: names via the names API marker only
    bare_c = {"fips": "053", "names": None}

    def man(names=True, api=None):
        m = {"version": 2, "counties": [dict(named_c if names else bare_c)], "files": {}}
        if api is not None:
            m["names_api"] = api
        return m

    def tables(ns):
        bad = []
        nav, carry = ns["names_api_value"], ns["carry_api"]
        for client in (True, False, "true", None):
            for live in (True, False):
                for names in (True, False):
                    std = client is True and live is True and names
                    for stage, has, want in ((("%s" % TAG, ["053"]), None, {"v": 1, "run": TAG}),
                                             ((TAG, ["053"]), OLD, {"v": 1, "run": TAG}),
                                             ((TAG, []), OLD, None), (("x", ["053"]), None, None),
                                             (None, OLD, OLD), (None, None, None), (None, {"v": 2, "run": TAG}, None)):
                        got = nav(client, live, man(names, has), stage)
                        exp = want if std else None
                        if got != exp:
                            bad.append(f"names_api_value(client={client!r}, live={live}, names={names}, stage={stage}, "
                                       f"has={has}) = {got}, want {exp}")
                    for lm, want in ((man(True, OLD), OLD), (man(True), None), (man(True, {"v": 1, "run": "1"}), None),
                                     (None, None)):
                        got = carry(client, live, man(names), lm)
                        exp = want if std else None
                        if got != exp:
                            bad.append(f"carry_api(client={client!r}, live={live}, names={names}) = {got}, want {exp}")
        # Every county with names must be served by the switch's run: a county with names but not staged (e.g. restored
        # from its last good copy) would read "Private" on the API path, so no switch then.
        # NA7bc: per county. A marked county the plan doesn't hold loses its marker (point_names_api / strip_unstaged);
        # the switch is on when the plan holds at least one marked county, off when it holds none.
        two = {"version": 2, "counties": [dict(named_c), {"fips": "025", "names": None, "api": 1, "api_run": "100-1"}],
               "files": {}, "names_api": OLD}
        for stage, want in (((TAG, ["053"]), {"v": 1, "run": TAG}), ((TAG, ["025", "053"]), {"v": 1, "run": TAG}),
                            ((TAG, ["025", "053", "079"]), {"v": 1, "run": TAG}), ((TAG, ["079"]), None), ((TAG, []), None)):
            got = nav(True, True, two, stage)
            if got != want:
                bad.append(f"names_api_value: staged {stage[1]} with names in 025 + 053 -> {want}, got {got}")
        for mk, want in ((1, True), (True, False), (2, False), ("1", False), (None, False)):
            got = ns["named_fips"]({"counties": [{"fips": "053", "api": mk}]}) == {"053"}
            if got != want:
                bad.append(f"named_fips: county api {mk!r} -> marked {want}, got {got}")
        if ns["named_fips"]({"counties": [{"fips": "053", "names": "names-053-0123456789ab.json"}]}):
            bad.append("named_fips: a names file alone (no names API marker) is never a county with names")
        for lm, want in ((dict(two), OLD), (man(True, OLD), OLD), (dict(two, counties=[dict(named_c), bare_c]), OLD),
                         (man(True), None)):
            got = carry(True, True, two, lm)
            if got != want:
                bad.append(f"carry_api: names in 025 + 053, live manifest marked {[c['fips'] for c in lm['counties'] if c.get('api')]}"
                           f" -> {want}, got {got}")
        sm = json.loads(json.dumps(two))
        sm["counties"][1].update(own="own-025.pmtiles", removals="k")
        sm["files"] = {"own-025.pmtiles": {}}
        n = ns["strip_unstaged"](sm, ["053"])
        if not (n == 1 and [c.get("api") for c in sm["counties"]] == [1, None] and not sm["counties"][1]["own"]
                and "removals" not in sm["counties"][1] and not sm["files"]):
            bad.append(f"strip_unstaged: 025 not staged -> its marker dropped, 053 kept: {n}, {sm['counties']}")
        return bad

    def fake(state):
        """A fake aws CLI over one bucket: state = {"objs": {key: bytes}, "meta": run=, "etag", "puts": [...],
        "inval": [...], "putfail": code or None}."""
        def run(cmd):
            op = cmd[2]
            key = cmd[cmd.index("--key") + 1] if "--key" in cmd else ""
            ok = types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
            if op == "list-objects-v2":
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                    {"Contents": [{"Key": k, "ETag": '"e"', "Size": len(v)} for k, v in state["objs"].items()]}))
            if op == "head-object":
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"Metadata": {"run": state["meta"]}}))
            if op == "get-object":
                state["gets"] = state.get("gets", 0) + 1
                if state.get("getfail") or state.get("getfails", 0) >= state["gets"]:
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (SlowDown)")
                if key not in state["objs"]:
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (NoSuchKey)")
                Path(cmd[-3] if cmd[-2] == "--output" else cmd[-1]).write_bytes(state["objs"][key])
                return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                    {"Metadata": {"run": state["meta"]}, "ETag": state["etag"]}))
            if op == "put-object":
                if state.get("putfail") and key.endswith("manifest.json"):
                    return types.SimpleNamespace(returncode=254, stdout="", stderr=f"An error occurred ({state['putfail']})")
                body = Path(cmd[cmd.index("--body") + 1]).read_bytes()
                state["objs"][key] = body
                if key.endswith("manifest.json"):
                    state["puts"].append((json.loads(body), cmd))
                return ok
            if op == "delete-object":
                if state.get("delfail"):
                    return types.SimpleNamespace(returncode=254, stdout="", stderr="An error occurred (AccessDenied)")
                state["objs"].pop(key, None)
                return ok
            if op == "create-invalidation":
                state["inval"].append(json.loads(cmd[cmd.index("--invalidation-batch") + 1])["Paths"]["Items"])
                return ok
            return ok
        return run

    def st(live_m, meta=RID, **kw):
        return dict({"objs": {ms.PREFIX + "manifest.json": json.dumps(live_m).encode()}, "meta": meta, "etag": '"abc"',
                     "puts": [], "inval": []}, **kw)

    def flag(cmd, f):
        return cmd[cmd.index(f) + 1] if f in cmd else None

    NA6_FNS = ("names_on", "names_api_value", "carry_api", "point_names_api", "set_carry", "read_live_retry", "unstaged",
               "named_fips", "strip_unstaged",
               "drop_live_api", "_drop_live_api", "control_gate", "read_names_control", "publish", "emit_out")

    def outs(fn, keep=None):
        """(fn(), the $GITHUB_OUTPUT lines it wrote as a dict); also put into keep, even when fn raises."""
        f = Path(_tf.mkdtemp()) / "out"
        f.write_text("", encoding="utf-8")
        os.environ["GITHUB_OUTPUT"] = str(f)
        got = {} if keep is None else keep
        try:
            r = fn()
        finally:
            os.environ.pop("GITHUB_OUTPUT", None)
            got.update(l.split("=", 1) for l in f.read_text(encoding="utf-8").splitlines() if "=" in l)
        return r, got

    def points(ns):
        bad = []
        pna = ns["point_names_api"]

        def go(live_m, client=True, live=True, staged=True, tag=TAG, counties=("053",), control=("live", OLD["run"]), **kw):
            s = st(live_m, **kw)
            s["out"] = {}
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    r, _ = outs(lambda: pna("b", "d", client, live, staged, tag, list(counties), run=fake(s),
                                            control=control), s["out"])
            except ms.Fail:
                r = "fail"
            s["marked"] = s["out"].pop("marked", None)   # PR 85: the published markers for names-served (tested apart)
            s["list_stale"] = s["out"].pop("list_stale", None)
            return r, s
        r, s = go(man(True, OLD))
        if not (r == "on" and len(s["puts"]) == 1 and s["puts"][0][0].get("names_api") == {"v": 1, "run": TAG}
                and flag(s["puts"][0][1], "--if-match") == '"abc"' and flag(s["puts"][0][1], "--metadata") == f"run={RID}"
                and s["inval"] == [[ms.URL + "manifest.json"]]):
            bad.append(f"point: all conditions -> this run's switch, If-Match, run= kept, manifest invalidated: {r}")
        for why, kw, want in (("NAMES_API_CLIENT off", {"client": False}, "off"),
                              ("NAMES_API_CLIENT 'true' string, not exact", {"client": "true"}, "off"),
                              ("NAMES_LIVE off (kill switch)", {"live": False}, "off"),
                              ("staged plan without counties", {"counties": ()}, "off")):
            r, s = go(man(True, OLD), **kw)
            if not (r == want and len(s["puts"]) == 1 and "names_api" not in s["puts"][0][0]):
                bad.append(f"point: {why} -> switch removed: {r}, {len(s['puts'])} put(s)")
        r, s = go(man(False, OLD))
        if not (r == "off" and s["puts"] and "names_api" not in s["puts"][0][0]):
            bad.append(f"point: no county keeps its names file -> switch removed: {r}")
        r, s = go(man(True, OLD), staged=False)
        if not (r == "unchanged" and not s["puts"]):
            bad.append(f"point: nothing staged -> the carried switch stays as it is: {r}")
        # PR 85 review, fail closed: a failed names stage strips every marker and the switch (no control gate needed).
        for cl in (True, False):
            s = st(man(True, OLD))
            s["out"] = {}
            with contextlib.redirect_stdout(io.StringIO()):
                r, _ = outs(lambda: pna("b", "d", cl, True, False, "", [], run=fake(s), control=("", ""), failed=True),
                            s["out"])
            pm = s["puts"][0][0] if s["puts"] else {}
            if not (r == "off" and "names_api" not in pm and not ms.named_fips(pm)
                    and not any("api_run" in c for c in pm.get("counties") or [])
                    and s["out"].get("api_failclosed") == "1" and s["out"].get("marked") == "none"
                    and s["out"].get("list_stale") == "0"):
                bad.append(f"point (fail closed, client {cl}): a failed stage strips every marker and the switch: {r} "
                           f"{s['out']}")
        # ... and the county's own file goes with its marker (deleted and invalidated), counts only.
        om = man(True, OLD)
        om["counties"][0].update(own="own-053.pmtiles", removals="K1")
        om["files"] = {"own-053.pmtiles": {}}
        s = st(om)
        s["objs"][ms.PREFIX + "own-053.pmtiles"] = b"x"
        s["out"] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            r, _ = outs(lambda: pna("b", "d", True, True, False, "", [], run=fake(s), control=("", ""), failed=True),
                        s["out"])
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "off" and ms.PREFIX + "own-053.pmtiles" not in s["objs"] and pm.get("files") == {}
                and not pm["counties"][0].get("own") and "removals" not in pm["counties"][0]
                and any(ms.URL + "own-053.pmtiles" in i for i in s["inval"])):
            bad.append(f"point (fail closed): the own file goes with the marker (deleted, invalidated): {r} {pm}")
        # ... but never over a later run's manifest (left: nothing written; that run decides).
        s = st(man(True, OLD), meta="9000000003")
        s["out"] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            r, _ = outs(lambda: pna("b", "d", True, True, False, "", [], run=fake(s), control=("", ""), failed=True),
                        s["out"])
        if not (r == "left" and not s["puts"] and "api_failclosed" not in s["out"]):
            bad.append(f"point (fail closed): a later run's manifest is left to it: {r} {s['out']}")
        # PR 85 review: the pointer's list_stale covers the manifest it wrote, with this run's list version.
        lm2 = man(True, OLD)
        lm2["counties"][0]["removals"] = "K1"
        s = st(lm2)
        s["out"] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            r, _ = outs(lambda: pna("b", "d", True, True, True, TAG, ["053"], run=fake(s), control=("live", OLD["run"]),
                                    list_key="K1"), s["out"])
        if not (r == "on" and s["out"].get("list_stale") == "0" and s["out"].get("marked") == "053:100-1"):
            bad.append(f"point: list_stale from the written manifest and this run's list version: {r} {s['out']}")
        r, s = go(man(True), staged=False)
        if not (r == "unchanged" and not s["puts"]):
            bad.append(f"point: nothing staged, no switch -> none written: {r}")
        r, s = go(man(True, OLD), meta="9000000003")
        if not (r == "left" and not s["puts"]):
            bad.append(f"point: a later run's manifest is live -> left to it: {r}")
        r, s = go(man(True, OLD), meta="")
        if not (r == "left" and not s["puts"]):
            bad.append(f"point: a manifest without run= -> left: {r}")
        r, s = go(man(True, OLD), putfail="PreconditionFailed")
        if not (r == "left" and not s["inval"]):
            bad.append(f"point: the manifest changed meanwhile (If-Match failed) -> left, nothing invalidated: {r}")
        r, s = go(man(True, OLD), putfail="AccessDenied")
        if r != "fail":
            bad.append(f"point: a failed write is red: {r}")
        r, s = go(man(True, OLD), tag="9000000001-1")
        if not (r == "fail" and not s["puts"]):
            bad.append(f"point: a staged run tag of another run is refused: {r}")
        r, s = go(man(True, OLD), etag="")
        if not (r == "fail" and not s["puts"]):
            bad.append(f"point: no ETag -> no unconditional write: {r}")
        # Fix 1: a county with names that isn't staged turns the switch off loudly (api_off), never silently.
        two = {"version": 2, "counties": [dict(named_c), {"fips": "025", "names": "names-025-0123456789ab.json"}],
               "files": {}, "names_api": OLD}
        two = {"version": 2, "counties": [dict(named_c), {"fips": "025", "names": None, "api": 1, "api_run": "100-1"}],
               "files": {}, "names_api": OLD}
        r, s = go(two, counties=("053",))
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "on" and pm.get("names_api") == {"v": 1, "run": TAG}
                and [c.get("api") for c in pm.get("counties", [])] == [1, None] and s.get("out", {}).get("api_off") == "1"):
            bad.append(f"point (NA7bc): 025 marked but not staged -> its marker dropped (api_off=1), the switch on for "
                       f"053: {r}, {s.get('out')}")
        two_own = json.loads(json.dumps(two))
        two_own["counties"][1].update(own="own-025.pmtiles", removals="k")
        two_own["files"] = {"own-025.pmtiles": {}}
        r, s = go(two_own, counties=("053",), objs={ms.PREFIX + "manifest.json": json.dumps(two_own).encode(),
                                                    ms.PREFIX + "own-025.pmtiles": b"OWN"})
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "on" and ms.PREFIX + "own-025.pmtiles" not in s["objs"] and pm.get("counties", [{}, {}])[1].get("own") is None
                and "own-025.pmtiles" not in pm.get("files", {}) and any(ms.URL + "own-025.pmtiles" in i for i in s["inval"])):
            bad.append(f"point (NA7bc): an unstaged county's ownership file is unlisted, deleted and invalidated: {r}, {s['inval']}")
        r, s = go(two, counties=("079",))
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "off" and "names_api" not in pm and not any(c.get("api") for c in pm.get("counties", []))
                and s.get("out", {}).get("api_off") == "2"):
            bad.append(f"point (NA7bc): no marked county staged -> every marker dropped and the switch off: {r}, {s.get('out')}")
        r, s = go(two, counties=("053",), control=("off", OLD["run"]))
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "off" and "names_api" not in pm and [c.get("api") for c in pm.get("counties", [])] == [1, None]):
            bad.append(f"point (NA7bc): control off -> switch off, the unstaged county's marker still dropped: {r}")
        r, s = go(two, counties=("053",), live=False)
        pm = s["puts"][0][0] if s["puts"] else {}
        if not (r == "off" and "names_api" not in pm):
            bad.append(f"point (NA7bc): NAMES_LIVE off -> the switch goes off: {r}")
        r, s = go(two, counties=("053",), putfail="PreconditionFailed")
        if not (r == "left" and not s["out"]):
            bad.append(f"point: unstaged county but a later run's write won -> no api_off (nothing turned off): {r}, {s['out']}")
        r, s = go(man(True, OLD))
        if s["out"] != {"api_on": "1"}:
            bad.append(f"point: switch on for this run -> api_on=1 only: {s['out']}")
        r, s = go(man(True, {"v": 1, "run": TAG}))
        if not (r == "unchanged" and s["out"] == {"api_on": "1"}):
            bad.append(f"point: already on for this run -> api_on=1: {r}, {s['out']}")
        r, s = go(man(True, OLD), control=("off", OLD["run"]))
        if s["out"] != {"api_off_control": "1"}:
            bad.append(f"point: control off removes a live switch -> api_off_control=1: {s['out']}")
        r, s = go(man(True), control=("missing", ""))
        if s["out"]:
            bad.append(f"point: control missing, no switch before -> no alert output: {s['out']}")
        r, s = go(man(True, OLD), client=False)
        if "api_off" in s.get("out", {}):
            bad.append("point: NAMES_API_CLIENT off removes the switch without an unstaged-county alert")
        # Fix 4: control.json gates turning the switch on.
        for why, ctl, want, put in (("control live, an older run", ("live", OLD["run"]), "on", "on"),
                                    ("control live, this run (re-run after flip)", ("live", TAG), "on", "on"),
                                    ("control off (names-off)", ("off", OLD["run"]), "off", "off"),
                                    ("control off by a newer run's names-off", ("off", "9000000003-1"), "left", None),
                                    ("control missing", ("missing", ""), "off", "off"),
                                    ("control names a newer run", ("live", "9000000003-1"), "left", None),
                                    ("control names a later attempt", ("live", RID + "-2"), "left", None),
                                    ("control unreadable", ("unreadable", ""), "fail", None),
                                    ("no control read (step skipped / crashed)", ("", ""), "fail", None),
                                    ("control state without a run", ("live", ""), "fail", None)):
            r, s = go(man(True, OLD), control=ctl)
            got = None if not s["puts"] else ("on" if s["puts"][0][0].get("names_api") == {"v": 1, "run": TAG} else
                                              "off" if "names_api" not in s["puts"][0][0] else "other")
            if r != want or got != put:
                bad.append(f"point: {why} -> {want} / write {put}, got {r} / {got}")
        r, s = go(man(True), control=("off", OLD["run"]))
        if not (r == "unchanged" and not s["puts"]):
            bad.append(f"point: control off and no switch -> nothing written: {r}")
        r, s = go(man(True, OLD), live=False, control=("live", OLD["run"]))
        if not (r == "off" and s["puts"] and "names_api" not in s["puts"][0][0]):
            bad.append(f"point: NAMES_LIVE off with control still live -> off: {r}")
        return bad

    def gates(ns):
        """control_gate() table and read_names_control() on a fake control.json (fix 4)."""
        bad = []
        cg = ns["control_gate"]
        for ctl, tag, want in ((("live", "9000000001-1"), TAG, "ok"), (("live", TAG), TAG, "ok"),
                               (("live", RID + "-2"), TAG, "newer"), (("live", "9000000003-1"), TAG, "newer"),
                               (("off", "9000000001-1"), TAG, "off"), (("off", TAG), TAG, "off"),
                               (("off", "9000000003-1"), TAG, "newer"), (("missing", ""), TAG, "off"),
                               (("unreadable", ""), TAG, "unknown"), (("", ""), TAG, "unknown"),
                               (("live", "x"), TAG, "unknown"), (("on", TAG), TAG, "unknown"), (None, TAG, "unknown"),
                               (("live", "9000000001-1"), "x", "unknown"), (("live", "900000001-1"), TAG, "ok")):
            if cg(ctl, tag) != want:
                bad.append(f"control_gate({ctl}, {tag}) = {cg(ctl, tag)}, want {want}")
        rnc = ns["read_names_control"]
        for why, body, kw, want in (("live", {"live": True, "run": OLD["run"], "built": "x", "counties": []}, {},
                                     ("live", OLD["run"])),
                                    ("off", {"live": False, "run": TAG, "built": "x", "counties": []}, {}, ("off", TAG)),
                                    ("missing", None, {}, ("missing", "")),
                                    ("read error", {"live": True, "run": TAG}, {"getfail": True}, ("unreadable", "")),
                                    ("live not a bool", {"live": "yes", "run": TAG}, {}, ("unreadable", "")),
                                    ("bad run", {"live": True, "run": "abc"}, {}, ("unreadable", "")),
                                    ("not an object", ["x"], {}, ("unreadable", ""))):
            s = dict({"objs": {} if body is None else {"control.json": json.dumps(body).encode()}, "meta": "", "etag": '"c"',
                      "puts": [], "inval": []}, **kw)
            got = rnc("nb", run=fake(s))
            if got != want:
                bad.append(f"read_names_control ({why}) = {got}, want {want}")
        return bad

    saved = {k: os.environ.pop(k, None) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")}
    os.environ["GITHUB_RUN_ID"] = RID
    try:
        real = dict(vars(ms))
        for b in tables(real) + points(real):
            check(False, "NA6: " + b)

        # publish(): the carry-over, through the real folder check (guard) and upload.
        def folder(api=None, names=True):
            d = Path(_tf.mkdtemp())
            fl = {"base-053.pmtiles": b"B", "overlays-053.pmtiles": b"O", "ids-053.json": b'["053A","053B"]'}
            c = {"fips": "053", "name": "Jackson", "base": "base-053.pmtiles", "overlays": "overlays-053.pmtiles",
                 "ids": "ids-053.json", "ids_kind": "all", "names": None, "own": None, "status": "ok"}   # S46: its all index
            if names:   # NA7bc: the names API marker, never a names file
                c["api"], c["api_run"] = 1, "100-1"
            m = {"version": 2, "base": None, "overlays": None, "own": None, "counties": [c],
                 "files": {k: {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()} for k, v in fl.items()}}
            if api is not None:
                m["names_api"] = api
            for k, v in fl.items():
                (d / k).write_bytes(v)
            (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
            return d

        def pubs(ns):
          bad = []

          def pub(d, status, live, client, live_m, lk="", **kw):
            s = st(live_m, meta="9000000001", **kw)
            s["pauses"], s["out"] = [], {}
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    outs(lambda: ns["publish"](str(d) if d else None, status, live, "b", "d", run=fake(s),
                                               pause=s["pauses"].append, api_client=client, list_key=lk), s["out"])
            except ms.Fail:
                return "fail", s
            return "ok", s
          for why, d, status, live, client, live_m, want in (
                ("all hold: the live switch carried over", folder(), "ok", True, True, man(True, OLD), OLD),
                ("NAMES_API_CLIENT off", folder(), "ok", True, False, man(True, OLD), None),
                ("NAMES_API_CLIENT the string 'true' isn't the parsed flag", folder(), "ok", True, "true", man(True, OLD), None),
                ("live manifest has none", folder(), "ok", True, True, man(True), None),
                ("live manifest's switch malformed", folder(), "ok", True, True, man(True, {"v": 1, "run": "x"}), None),
                ("restored copy with a switch, client off", folder(OLD), "restored", True, False, man(True, OLD), None),
                ("restored copy, client on: the live one", folder({"v": 1, "run": "9000000000-1"}), "restored", True, True,
                 man(True, OLD), OLD),
                ("names off: no switch, the old one gone", folder(names=False), "ok", False, True, man(True, OLD), None)):
            r, s = pub(d, status, live, client, live_m)
            m = s["puts"][-1][0] if s["puts"] else None
            if not (r == "ok" and m is not None and m.get("names_api") == want if want else r == "ok" and m is not None and "names_api" not in m):
                bad.append(f"publish() ({why}): {r}, switch {m.get('names_api') if m else 'no manifest put'}")
          # Fix 2: the live manifest is read up to 3 times; then this run publishes without the switch (loud), never stops.
          r, s = pub(folder(), "ok", True, True, man(True, OLD), getfails=2)
          if not (r == "ok" and s["puts"] and s["puts"][-1][0].get("names_api") == OLD and s.get("gets", 0) == 3
                  and s["pauses"] == [2, 4] and "api_carry" not in s["out"]):
              bad.append(f"publish(): live manifest unreadable twice, read the 3rd time -> carried: {r}, {s.get('gets')} gets, "
                         f"pauses {s.get('pauses')}")
          r, s = pub(folder(), "ok", True, True, man(True, OLD), getfail=True)
          if not (r == "ok" and s["puts"] and "names_api" not in s["puts"][-1][0] and s.get("gets", 0) == 3
                  and s["out"].get("api_carry") == "failed"
                  and (s["puts"][-1][0]["counties"][0].get("api") == 1)):
              bad.append(f"publish(): live manifest unreadable 3 times -> published without the switch, api_carry=failed: "
                         f"{r}, {s.get('gets')} gets, {s.get('out')}")
          r, s = pub(folder(), "ok", True, True, man(True, OLD), getfail=True, putfail="AccessDenied")
          if not (r == "fail" and "api_carry" not in s["out"]):
              bad.append(f"publish(): carry failed but the publish stopped -> no api_carry alert (nothing changed): {s['out']}")
          r, s = pub(folder(), "ok", True, False, man(True, OLD), getfail=True)
          if not (r == "ok" and s["puts"] and "names_api" not in s["puts"][-1][0] and not s.get("gets")):
              bad.append(f"publish(): NAMES_API_CLIENT off never reads the live manifest: {r}, {s.get('gets')} gets")
          # Fix 1 (carry): a county with names here that the live manifest didn't name drops the switch loudly.
          d2 = folder()
          m2 = json.loads((d2 / "manifest.json").read_text(encoding="utf-8"))
          c2 = dict(m2["counties"][0], fips="025", name="Dane", base="base-025.pmtiles", overlays="overlays-025.pmtiles",
                    api=1, api_run="100-1", ids="ids-025.json")
          m2["counties"].append(c2)
          for k, v in (("base-025.pmtiles", b"B"), ("overlays-025.pmtiles", b"O"), ("ids-025.json", b'["025A","025B"]')):
              (d2 / k).write_bytes(v)
              m2["files"][k] = {"bytes": len(v), "sha256": _hl.sha256(v).hexdigest()}
          (d2 / "manifest.json").write_text(json.dumps(m2), encoding="utf-8")
          r, s = pub(d2, "ok", True, True, man(True, OLD))
          if not (r == "ok" and s["puts"] and s["puts"][-1][0].get("names_api") == OLD and "api_carry_off" not in s["out"]):
              bad.append(f"publish() (NA7bc): 025 newly marked -> the live switch is still carried (025 reads Private until "
                         f"control serves this run): {r}, {s.get('out')}")
          r, s = pub(folder(), "ok", True, True, man(True))
          if "api_carry_off" in s["out"] or "api_carry" in s["out"]:
              bad.append("publish(): no live switch -> nothing turned off, no alert output")
          r, s = pub(folder(OLD, names=False), "ok", False, True, man(True, OLD))
          if not (r == "fail" and all("names_api" not in p[0] for p in s["puts"])):
              bad.append(f"kill switch: a names-off folder with a switch is refused and the S3 manifest is scrubbed: {r}")
          r, s = pub(None, "error", False, True, man(True, OLD))
          if not (r == "ok" and s["puts"] and "names_api" not in s["puts"][-1][0]):
              bad.append(f"kill switch with no map data: the S3 manifest rewritten without the switch: {r}")
          # Fix 3: names live, NAMES_API_CLIENT unset, no map data: the live switch is removed (one read, If-Match, run=
          # kept, manifest invalidated); with the variable true it stays; without a switch nothing is written.
          for status in ("error", "none", "no-proof"):
              lm = man(True, OLD)
              lm["counties"][0]["names_api"] = OLD
              r, s = pub(None, status, True, False, lm)
              put = s["puts"][-1] if s["puts"] else None
              if not (r == "ok" and put and not ms.has_api(put[0]) and put[0]["counties"][0].get("api") == 1
                      and flag(put[1], "--if-match") == '"abc"' and flag(put[1], "--metadata") == "run=9000000001"
                      and [ms.URL + "manifest.json"] in s["inval"] and s.get("gets", 0) == 2):   # + the served check's read
                  bad.append(f"publish() names live, client unset, status {status}: live switch removed: {r}, "
                             f"{put[0] if put else 'no put'}")
          r, s = pub(None, "error", True, True, man(True, OLD))
          if not (r == "ok" and not s["puts"] and s.get("gets", 0) == 1 and s["out"].get("marked") == "053:100-1"
                  and s["out"].get("list_stale") == "1"):
              bad.append(f"publish() names live, client on, no map data: the live switch stays; one S3 read for the served "
                         f"check (marked from S3, never the CDN): {r} {s.get('gets')} {s['out']}")
          r, s = pub(None, "error", True, False, man(True))
          if not (r == "ok" and not s["puts"] and s.get("gets", 0) == 2):
              bad.append(f"publish() client unset, no map data, no switch: one read, nothing written: {r}")
          r, s = pub(None, "error", True, False, man(True, OLD), putfail="PreconditionFailed")
          if r != "ok":
              bad.append(f"publish() client unset, no map data: a later run's write in between wins: {r}")
          r, s = pub(None, "error", True, False, man(True, OLD), putfail="AccessDenied")
          if not (r == "ok" and s["out"].get("api_drop") == "failed"):
              bad.append(f"publish() client unset, no map data: a failed removal is loud, never stops the publish: {r}, {s['out']}")
          r, s = pub(None, "error", True, False, man(True, OLD), getfail=True)
          if not (r == "ok" and s["out"].get("api_drop") == "failed" and s.get("gets", 0) == 4 and s["pauses"] == [2, 4]
                  and "marked" not in s["out"]):
              bad.append(f"publish() client unset, no map data: the live read is retried 3 times, then loud: {r}, {s['out']}, "
                         f"{s.get('gets')} gets")
          r, s = pub(None, "error", True, False, man(True, OLD), getfails=2)
          if not (r == "ok" and s["puts"] and not ms.has_api(s["puts"][-1][0]) and "api_drop" not in s["out"]):
              bad.append(f"publish() client unset, no map data: read on the 3rd try -> removed: {r}, {s['out']}")
          # PR 85 review SF HIGH 2 / S66: marked + list_stale go out as soon as the manifest upload lands, so a delete
          # or invalidation that fails afterwards still leaves the served check its proof.
          dk = folder()
          mk = json.loads((dk / "manifest.json").read_text(encoding="utf-8"))
          mk["counties"][0]["removals"] = "K1"
          (dk / "manifest.json").write_text(json.dumps(mk), encoding="utf-8")
          r, s = pub(dk, "ok", True, True, man(True, OLD), lk="K1")
          if not (r == "ok" and s["out"].get("marked") == "053:100-1" and s["out"].get("list_stale") == "0"):
              bad.append(f"publish(): marked + list_stale (this run's removal list) after the upload: {r} {s['out']}")
          r, s = pub(dk, "ok", True, True, man(True, OLD), lk="K2")
          if s["out"].get("list_stale") != "1":
              bad.append(f"publish() (S66): a marker from another removal list counts as stale: {s['out']}")
          r, s = pub(dk, "ok", True, True, man(True, OLD))
          if s["out"].get("list_stale") != "1":
              bad.append(f"publish() (S66): an unknown removal list (no list key) counts every marker as stale: {s['out']}")
          lm = man(True, OLD)
          s0 = st(lm)
          r, s = pub(dk, "ok", True, True, lm, lk="K1", delfail=True,
                     objs={**s0["objs"], ms.PREFIX + "base-099.pmtiles": b"x"})
          if not (r == "fail" and s["out"].get("marked") == "053:100-1" and s["out"].get("list_stale") == "0"):
              bad.append(f"publish(): a delete that fails after the manifest upload still leaves marked: {r} {s['out']}")
          r, s = pub(folder(), "ok", False, True, man(True, OLD))
          if "marked" in s["out"]:
              bad.append(f"publish(): names off -> no marked output (the served check skips): {s['out']}")
          return bad
        for b in pubs(real) + gates(real):
            check(False, "NA6: " + b)

        # guard(): only the exact {v: 1, run} shape.
        for v, ok in ((OLD, True), ({"v": 2, "run": TAG}, False), ({"v": 1, "run": "abc"}, False),
                      ({"v": 1, "run": TAG, "x": 1}, False), ({"v": True, "run": TAG}, False), ("on", False)):
            try:
                map_data.guard(folder(v), names_ok=True, names_fips={"053"})
                got = True
            except map_data.Fail:
                got = False
            check(got == ok, f"NA6: guard() names_api shape {v!r} -> allowed {ok}, got {got}")

        # Mutants: each condition removed once must fail the tables or the point tests.
        mutants = (
            ("names_on", "client is True and ", ""), ("names_on", "names_live is True and ", ""),
            ("names_on", "isinstance(m, dict) and bool(named_fips(m))", "isinstance(m, dict)"),
            ("names_on", "client is True", "bool(client)"),
            ("names_api_value", "    if not names_on(client, names_live, m):\n        return None\n", ""),
            ("names_api_value", "named_fips(m) & set(counties) and ", ""),
            ("named_fips", "map_data.county_api(c)", 'c.get("api")'),
            ("named_fips", "map_data.county_api(c)", 'c.get("names") or c.get("api")'),
            ("strip_unstaged", 'c.get("fips") not in keep', "False"),
            ("strip_unstaged", "                c[\"own\"] = None", "                pass"),
            ("point_names_api", "            n = strip_unstaged(new, counties, gone)", "            n = 0"),
            ("point_names_api", "left = delete_keys(bucket, gone, run) if gone else []", "left = []"),
            ("point_names_api", '[URL + "manifest.json"] + [URL + g for g in sorted(set(gone))]', '[URL + "manifest.json"]'),
            ("names_api_value", "map_data.names_api_ok(val)", "True"),
            ("names_api_value", "return dict(cur) if map_data.names_api_ok(cur) else None", "return dict(cur) if cur else None"),
            ("carry_api", "if not names_on(client, names_live, local_m) or ", "if "),
            ("carry_api", "return dict(cur) if map_data.names_api_ok(cur) else None", "return dict(cur) if cur else None"),
            ("point_names_api", "or mrun != rid", ""),
            ("point_names_api", '"--if-match", etag, ', ""),
            ("point_names_api", 'or str(tag).split("-")[0] != str(rid)', ""),
            ("point_names_api", "if code and code.group(1) in", "if code and code.group(1) not in"),
            ("point_names_api", "        if not etag:\n            raise Fail", "        if False:\n            raise Fail"),
            # follow-ups (fixes 1-4)
            ("point_names_api", '                outs["api_off"] = n', "                pass"),
            ("point_names_api", 'if gate == "newer":', "if False:"),
            ("point_names_api", 'if gate == "unknown":', "if False:"),
            ("point_names_api", 'if gate == "off":', "if False:"),
            ("control_gate", "if k > mine:", "if False:"),
            ("control_gate", 'return "ok" if state == "live" else "off"', 'return "ok"'),
            ("control_gate", 'if state == "missing":\n        return "off"', 'if state == "missing":\n        return "ok"'),
            ("read_names_control", 'return ("live" if ctl["live"] else "off"), crun', 'return "live", crun'),
            ("set_carry", "live = read_live_retry(bucket, run, tmp, pause)[0]", "live = read_live(bucket, run, tmp)[0]"),
            ("set_carry", "            except Fail:\n", "            except ZeroDivisionError:\n"),
            ("set_carry", 'outs["api_carry"] = "failed"', "pass"),
            ("read_live_retry", "pause(2 * (i + 1))", "pass"),
            ("_drop_live_api", '"--if-match", etag,', ""),
            ("_drop_live_api", "*run_meta(mrun)", ""),
            ("_drop_live_api", '                c.pop("names_api", None)', "                pass"),
            ("_drop_live_api", 'invalidate({"invalidate": [URL + "manifest.json"]}, dist_id, run)', "pass"),
            ("publish", "and api_client is not True ", ""),
            ("publish", 'if drop_live_api(bucket, dist_id, run, pause) == "failed":', "if False:"),
            ("publish", "    emit_out(**outs)\n    return p", "    return p"),
            # PR 85 review: marked right after the manifest lands; a run with no map data reads S3 for it
            ("publish", "landed if local else None", "None"),
            ("publish", "emit_out(**marked_outs(read_live(bucket, run, tmp)[0], list_key))", "pass"),
            ("publish", ")), list_key))", ")), \"\"))"),
            ("drop_live_api", '        return "failed"', "        raise"),
            ("_drop_live_api", "read_live_retry(bucket, run, tmp, pause)", "read_live(bucket, run, tmp)"),
            ("point_names_api", '                    outs["api_off_control"] = 1', "                    pass"),
            ("point_names_api", 'emit_out(**marked_outs(new, list_key), **({"api_on": 1} if val else {}))\n            return "unchanged"',
             'emit_out(**marked_outs(new, list_key))\n            return "unchanged"'),
            ("point_names_api", 'emit_out(**outs, **marked_outs(new, list_key), **({"api_on": 1} if val else {}))',
             "emit_out(**outs, **marked_outs(new, list_key))"),
            # PR 85 review: the pointer's list_stale is this run's list version over the manifest it wrote
            ("point_names_api", 'emit_out(**outs, **marked_outs(new, list_key), **', 'emit_out(**outs, **marked_outs(new, ""), **'))
        # Verdicts as for NA5: killed only when the tests ran to the end and named a failure; a mutant that doesn't
        # compile or makes a test raise (anything but the Fail the tests expect) proves nothing: crashed, and red.
        killed, alive, drift, crashed = 0, [], [], []
        for fn, a, b in mutants:
            src = textwrap_dedent(inspect.getsource(getattr(ms, fn)))
            if a not in src:
                drift.append(f"{fn}: {a!r}")
                continue
            ns = dict(vars(ms))
            for g in NA6_FNS:   # callers see the mutant
                f0 = getattr(ms, g)
                ns[g] = types.FunctionType(f0.__code__, ns, g, f0.__defaults__, f0.__closure__)
            try:
                exec(compile(src.replace(a, b, 1), f"<NA6 mutant {fn}>", "exec"), ns)
                failed = tables(ns) + points(ns) + pubs(ns) + gates(ns)
            except Exception as e:   # noqa: BLE001  (a crash is reported, never counted as killed)
                crashed.append(f"{fn}: {a!r} -> {b!r} ({type(e).__name__})")
                continue
            if failed:
                killed += 1
            else:
                alive.append(f"{fn}: {a!r} -> {b!r}")
        check(not alive and not drift and not crashed,
              f"NA6 mutants: survived {alive}, crashed {crashed}, didn't apply (code drift) {drift}")
        print(f"NA6 mutants: {killed} killed, {len(alive)} survived, {len(crashed)} crashed, {len(drift)} didn't apply")
    finally:
        os.environ.pop("GITHUB_RUN_ID", None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v

    # Workflow wiring: a variable (never a secret), only in map-data.yml's assemble job, into both writers; the pointer
    # step only after the stage, with the map-data role back, and gated on both variables, the publish and the stage.
    wfs = {f.name: f.read_text(encoding="utf-8") for f in (ROOT / ".github" / "workflows").glob("*.yml")}
    mj = jobs_of(wfs["map-data.yml"])
    asm = mj["assemble"]
    steps = re.split(r"\n      - ", asm.split("steps:", 1)[1])
    pcr = next((s for s in steps if "id: pcreds" in s), "")
    ptr = next((s for s in steps if "id: pointer" in s), "")
    s3s = next((s for s in steps if "id: s3" in s), "")
    check("NAMES_API_CLIENT: ${{ vars.NAMES_API_CLIENT }}" in asm.split("steps:", 1)[0]
          and all("secrets.NAMES_API_CLIENT" not in y for y in wfs.values())
          and sorted(w for w, y in wfs.items() if "NAMES_API_CLIENT" in y) == ["map-data.yml", "pages.yml"]
          # e48: pages.yml's changes job reads it only to decide whether a push builds the map
          and [j for j, t in pj.items() if "NAMES_API_CLIENT" in t] == ["changes"]
          and all("NAMES_API_CLIENT" not in t for j, t in mj.items() if j != "assemble")
          and '--names-api-client "${NAMES_API_CLIENT:-false}"' in s3s
          and '--point-names-api' in ptr and '--names-api-client "${NAMES_API_CLIENT:-false}"' in ptr
          and "vars.NAMES_API_CLIENT ==" not in wfs["map-data.yml"]   # GitHub's == ignores case: Python decides "exactly true"
          and "value: ${{ jobs.assemble.outputs.names_pointer }}" in wfs["map-data.yml"]
          and "NPOINT: ${{ needs.map.outputs.names_pointer }}" in wfs["pages.yml"]
          and 'if [ "$NPOINT" = "failure" ]; then names="$names Names API pointer failed' in wfs["pages.yml"]
          and "names_pointer: ${{ steps.pcreds.outcome == 'failure' && 'failure' || steps.pointer.outcome }}" in asm
          and all(x in pcr for x in ("vars.NAMES_LIVE == 'true'", "vars.NAMES_API_CLIENT != ''", "steps.s3.outcome == 'success'",
                                     "steps.nstage.outputs.staged == 'true'",
                                     "role-to-assume: ${{ secrets.MAPDATA_ROLE_ARN }}", "unset-current-credentials: true",
                                     "continue-on-error: true"))
          and "steps.pcreds.outcome == 'success'" in ptr and "continue-on-error: true" in ptr
          and "API_RUN: ${{ steps.nstage.outputs.run }}" in ptr and "API_COUNTIES: ${{ steps.nstage.outputs.counties }}" in ptr
          and asm.index("id: nstage") < asm.index("id: pcreds") < asm.index("id: pointer"),
          "NA6: NAMES_API_CLIENT is a variable read only by map-data.yml's assemble job; the S3 publish carries the switch, "
          "the pointer step (after the names stage, map-data role back, both variables, publish ok, staged) sets it")
    # Follow-ups: control.json is read (names role, words only) right before the pointer and passed to it; the turned-off
    # counts and the carry failure reach map-alert, which says so.
    nct = next((s for s in steps if "id: nctl" in s), "")
    check("--names-control" in nct and "continue-on-error: true" in nct
          and all(x in nct for x in ("vars.NAMES_LIVE == 'true'", "vars.NAMES_API_CLIENT != ''", "steps.s3.outcome == 'success'",
                                     "steps.nstage.outputs.staged == 'true'"))
          and asm.index("id: nstage") < asm.index("id: nctl") < asm.index("id: pcreds")
          and "CONTROL: ${{ steps.nctl.outputs.control }}" in ptr and "CONTROL_RUN: ${{ steps.nctl.outputs.control_run }}" in ptr
          and "names_api_off: ${{ steps.pointer.outputs.api_off }}" in asm
          and "names_carry: ${{ steps.s3.outputs.api_carry }}" in asm
          and "carry_off" not in wfs["map-data.yml"] and "NCARRYOFF" not in wfs["pages.yml"]   # NA7bc: never set any more
          and all(f"value: ${{{{ jobs.assemble.outputs.{o} }}}}" in wfs["map-data.yml"]
                  for o in ("names_api_off", "names_carry"))
          and all(f"{v}: ${{{{ needs.map.outputs.{o} }}}}" in wfs["pages.yml"]
                  for v, o in (("NAPIOFF", "names_api_off"), ("NCARRY", "names_carry"))),
          "NA6 follow-ups: names control read before the pointer (names role) and passed to it; the switch-off counts and "
          "the carry failure are outputs map-alert reads")
    bash = shutil.which("bash")
    if bash:
        script = run_blocks(wfs["pages.yml"][wfs["pages.yml"].index("\n  map-alert:"):])[0]
        stub = 'gh() { echo "GH $*" >> "$LOG"; if [ "$1 $2" = "issue list" ]; then echo ""; fi; return 0; }\n'
        with tempfile.TemporaryDirectory() as td:
            for env, want in (({"NAPIOFF": "2"}, "Names API: 2 county(ies) marked for the names API weren't staged"),
                              ({"NCARRY": "failed"}, "published without names_api"),
                              ({"NAPIOFFCTL": "1"}, "names control.json was off or missing"),
                              ({"NDROP": "failed"}, "Names API switch not removed"),
                              ({"NCARRY": "failed", "NAPION": "1"}, None),
                              ({"NAPIOFF": "0", "NCARRY": ""}, None)):
                log = Path(td) / f"gh-{len(env)}-{abs(hash(str(env)))}.log"
                e = {**os.environ, "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r",
                     "GITHUB_RUN_ID": "1", "GH_TOKEN": "x", "SIMULATED": "", "MAPJOB": "success", "SWEEP": "success",
                     "S3": "success", "PULL": "success", "LIFECYCLE": "ok", "REFUSED": "", "STATUS": "ok", "LOG": str(log), **env}
                r = run_bash(bash, stub + script, e)
                got = log.read_text(encoding="utf-8") if log.exists() else ""
                ok = r.returncode == 0 and (want in got and "GH issue create" in got if want else "map data: ok" in r.stdout)
                check(ok, f"NA6 follow-ups: map-alert with {env} -> {want or 'ok'} (exit {r.returncode}) {r.stderr[-200:]}")


def textwrap_dedent(s):
    import textwrap
    return textwrap.dedent(s)


timed(check_na6)

timed(check_na5)


def check_dx17():
    """dx17: CI keeps its old par_map width (16-wide cap from the CPU count) and never takes the local lock; CHECK_JOBS
    wins; locally 4 by default."""
    import os
    saved = {k: os.environ.get(k) for k in ("GITHUB_ACTIONS", "CHECK_JOBS", "CHECK_LOCK")}
    try:
        def env(**kw):
            for k in saved:
                os.environ.pop(k, None)
            os.environ.update(kw)
        env(GITHUB_ACTIONS="true")
        check(check_jobs() == min(16, max(2, (os.cpu_count() or 2) * 2)), "dx17: GitHub runners keep the old par_map width")
        check(one_check_at_a_time() is None, "dx17: GitHub runners never take the local check.py lock")
        env(GITHUB_ACTIONS="true", CHECK_JOBS="3")
        check(check_jobs() == 3, "dx17: CHECK_JOBS sets the par_map width")
        env()
        check(check_jobs() == 4, "dx17: local default is 4 jobs")
        env(CHECK_JOBS="1")
        check(check_jobs() == 1 and par_map(lambda x: x * 2, [1, 2, 3]) == [2, 4, 6], "dx17: CHECK_JOBS=1 runs in order")
        env(CHECK_LOCK="off")
        check(one_check_at_a_time() is None, "dx17: CHECK_LOCK=off skips the lock")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


timed(check_dx17)


def check_nn1():
    """NN1 (privacy, Dec 5 2026): owner values starting with XXX are a masked name (Private), in owner() and REDACTED;
    removal-list entries match parcel IDs on norm_id (the removals service's NormalizeID: upper case, spaces collapsed;
    RID1), in plan(), verify_names() and hidden_ids(), so a hand-entered ID with collapsed spaces hides its parcel
    instead of failing the names layer in every county. Synthetic IDs and names only."""
    for v in ("XXX SMITH", "XXX", "XXXX", "xxx jones", "XXXXX  DOE", "XXX-SMITH", "XXX,JANE", "XXXX/DOE", "XXX.", "XXX1"):
        n = " ".join(v.split())
        check(map_data.owner(v, "") is None and map_data.owner(v, "SMITH JANE") is None and map_data.REDACTED.search(n)
              and map_data.owner("SMITH JANE", v) == ["SMITH JANE"],
              f"NN1: map_data.owner / verify_names: {v!r} is a masked name (Private), dropped as a second name")
    for v in ("XXL FARMS LLC", "XXXL LLC", "MAXXX JOHN", "XX SMITH", "SMITH XXX"):
        check(map_data.owner(v, "") == [v] and not map_data.REDACTED.search(v),
              f"NN1: map_data.owner / verify_names: {v!r} stays a name (only a value starting with XXX not followed by a letter)")
    try:
        map_data.verify_names(map_data.names_bytes({"135Q1": ["XXX SMITH"]}), [("135Q1", ["XXX SMITH"])], "WAUPACA",
                              _s([]))
        check(False, "NN1: map_data.verify_names must refuse an XXX-masked name (independent of owner())")
    except map_data.Fail as e:
        check("redacted" in str(e) and "SMITH" not in str(e), "NN1: verify_names refuses XXX values without quoting them")

    check(map_data.norm_id("  135q1  01 02  3. ") == "135Q1 01 02 3" and map_data.norm_id(None) == "",
          "NN1: map_data.norm_id = the removals service's NormalizeID (trim, upper case, trailing .,;) dropped, spaces collapsed)")
    raw, other = "135Q1  01 02  3", "135Q2"
    rows = [(raw, ["ALPHA A"]), (raw, ["ALPHA A"]), (other, ["BRAVO B"])]

    def run(entries, rws=rows, county="WAUPACA"):
        supp = _s(entries)
        try:
            names, st = map_data.plan(rws, county, supp, True)
            map_data.verify_names(map_data.names_bytes(names), rws, county, supp)
            return sorted(names), st["matched"]
        except map_data.Fail as e:
            check(not re.search(r"135Q|ALPHA|BRAVO", str(e)), "NN1: map_data.Fail messages must not quote IDs or names")
            return ("ListFail" if isinstance(e, map_data.ListFail) else "Fail"), str(e)
    for typed in (raw, "135Q1 01 02 3", "135q1 01  02 3"):
        got = run([(typed, "WAUPACA")])
        check(got == ([other], 1), f"NN1: plan + verify_names: removal entry {typed!r} hides the parcel {raw!r}: {got}")
        hid = map_data.hidden_ids(_s([(typed, "WAUPACA")]), "WAUPACA")
        check(raw in hid and other not in hid and "135Q1 01 02" not in hid,
              f"NN1: hidden_ids({typed!r}) matches the raw ID on norm_id (ownership / names API checks), nothing else")
    check(run([("135Q9", "WAUPACA")])[0] == "ListFail", "NN1: an entry matching no parcel (even on norm_id) still fails")
    check(run([("135Q1 01 02 3", "ADAMS")])[0] == "ListFail",
          "NN1: a collapsed entry naming another county for a built county's parcel still fails")
    twin = [("135Q3  1", ["ALPHA A"]), ("135Q3 1", ["CHARLIE C"]), (other, ["BRAVO B"])]
    check(run([("135Q3 1", "WAUPACA")], twin) == ([other], 2),
          "NN1: two parcel IDs that differ only in spacing are both hidden by an entry of that form (Private is the safe error)")
    # verify_names on its own: a names file that still names a parcel listed in collapsed form is refused.
    try:
        map_data.verify_names(map_data.names_bytes({raw: ["ALPHA A"], other: ["BRAVO B"]}), rows, "WAUPACA",
                              _s([("135Q1 01 02 3", "WAUPACA")]))
        check(False, "NN1: verify_names must refuse a name on a parcel the list holds in collapsed form")
    except map_data.Fail as e:
        check("removed" in str(e), f"NN1: verify_names refuses a collapsed-listed parcel's name: {e}")


timed(check_nn1)


def check_s77():
    """LY1 + S77: the map layers workflow (layers.yml) and tools/layers_s3.py. Manual dispatch only; id-token only on the
    publish job (wi-site-layers role, fails closed); no environment:; no ${{ }} in run:; the build job has no secrets;
    only layers.yml uses LAYERS_ROLE_ARN; the site deploy never touches map/layers/; dist/map/layers/ is gitignored and
    untracked; CLAUDE.md's id-token list names layers.yml. Then layers_s3.py on a fake aws CLI: stub build, publish
    (archives first, index.json last, never overwrite, the other kind kept, fail closed on a bad folder or an unreadable
    live index), off, dry runs, and nothing but /map/layers/ keys and no bucket / distribution in the log."""
    import contextlib as _cl, io as _io, zlib as _zl
    import layers_s3 as L
    import site_deploy as _sd
    wfd = ROOT / ".github" / "workflows"
    ly = (wfd / "layers.yml").read_text(encoding="utf-8")
    on = re.search(r"^on:\n((?:(?:  .*)?\n)*)", ly, re.M)
    check(on and re.findall(r"^  ([\w-]+):", on.group(1), re.M) == ["workflow_dispatch"] and "schedule:" not in ly
          and "workflow_call" not in ly and "pull_request" not in ly and "push:" not in ly,
          "S77: layers.yml runs on workflow_dispatch only")
    lj = jobs_of(ly)
    check(set(lj) == {"build", "publish"}, f"S77: layers.yml jobs are build + publish, got {sorted(lj)}")
    b, p = lj.get("build", ""), lj.get("publish", "")
    check("id-token" not in b and "secrets." not in b and "aws-actions/" not in b and "permissions:" in b
          and not re.search(r"^\s+[\w-]+: write", b, re.M),
          "S77: layers.yml build has no id-token, no secrets, no AWS and no write permission")
    check("id-token: write" in p and not re.search(r"^\s+[\w-]+: write", p.replace("id-token: write", ""), re.M)
          and len(re.findall(r"^\s+id-token:", ly, re.M)) == 1,
          "S77: id-token: write only on layers.yml publish (and no other write right)")
    check(not re.search(r"^\s*id-token:", ly.split("\njobs:", 1)[0], re.M) and not re.search(r"^\s+environment:", ly, re.M),
          "S77: layers.yml: no environment: (the layers role trusts the plain main subject), no top-level id-token")
    check(all("${{" not in r for r in run_blocks(ly)) and "WHAT: ${{ inputs.what }}" in b and "AREA: ${{ inputs.area }}" in b
          and "WHAT: ${{ inputs.what }}" in p,
          "S77: layers.yml inputs reach scripts only through env: (no ${{ }} in run:)")
    check("role-to-assume: ${{ secrets.LAYERS_ROLE_ARN }}" in p and "mask-aws-account-id: true" in p
          and "continue-on-error" not in ly and "ROLE: ${{ secrets.LAYERS_ROLE_ARN }}" in p
          and p.index("Secrets present?") < p.index("configure-aws-credentials") < p.index("tools/layers_s3.py")
          and '[ -z "$AWS_ACCESS_KEY_ID" ]' in p and "exit 1" in p,
          "S77: layers.yml publish fails closed: secrets gate red, role assumed with no continue-on-error, no creds = red")
    check("python3 tools/layers_s3.py --off" in p and "python3 tools/layers_s3.py --publish" in p
          and "python3 tools/layers_s3.py --build" in b and re.search(r"^concurrency:\n  group: \$\{\{ inputs\.what == 'off' && 'layers-off' \|\| 'layers' \}\}\n  cancel-in-progress: false\n", ly, re.M)
          and not re.search(r"aws s3 (sync|rm|cp|mv)|--recursive", ly),
          "S77: layers.yml publishes only through tools/layers_s3.py, in its own concurrency group (off in its own: never replaced)")
    check(re.search(r"^    needs: build$", p, re.M)
          and re.findall(r"^    if: (.*)$", p, re.M) == ["${{ !cancelled() && (needs.build.result == 'success' || "
                                                         "(inputs.what == 'off' && needs.build.result == 'skipped')) }}"]
          and re.findall(r"^    if: (.*)$", b, re.M) == ["inputs.what != 'off'"],
          "S77 review: publish needs build and runs after a good build or alone for off (dropping it skips off green)")
    check(ly.count("uses: actions/checkout@") == 2 and len(re.findall(
              r"uses: actions/checkout@\S+ # v[\d.]+\n        with:\n          persist-credentials: false\n", ly)) == 2,
          "S77 review: both layers.yml checkouts set persist-credentials: false")
    for r in run_blocks(ly):
        check(not re.search(r"token", r, re.I) or "::add-mask::" in r or "layers_s3.py" in r,
              "S77: a layers.yml step that handles a token masks it (::add-mask::) first")
    for wf in wfd.glob("*.yml"):
        if wf.name != "layers.yml":
            t = wf.read_text(encoding="utf-8")
            check("LAYERS_ROLE_ARN" not in t and "layers_s3" not in t,
                  f"S77: {wf.name}: only layers.yml uses the layers role / layers_s3.py")
    check("map/layers/" in _sd.EXCLUDE and "map/data/" in _sd.EXCLUDE and _sd.excluded("map/layers/index.json")
          and _sd.excluded("map/layers") and _sd.excluded("map/data/manifest.json") and not _sd.excluded("map/index.html")
          and _sd.plan({"map/layers/index.json": "a", "map/index.html": "b"}, {"map/layers/x.pmtiles": "c"}) == (["map/index.html"], [])
          and _sd.invalidation_paths(["map/layers/index.json"]) == [],
          "S77: site_deploy.py EXCLUDE has map/layers/ (the site deploy never puts, deletes or invalidates there)")
    check(re.search(r"^dist/map/layers/$", (ROOT / ".gitignore").read_text(encoding="utf-8"), re.M),
          "S77: .gitignore lists dist/map/layers/ (layers are built in CI only)")
    try:
        tr = subprocess.run(["git", "ls-files", "--", "dist/map/layers"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout
        check(tr.strip() == "", "S77: nothing under dist/map/layers/ is tracked")
    except (OSError, subprocess.CalledProcessError):
        pass
    sec = next((ln for ln in (ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines() if ln.startswith("- Workflow security")), "")
    idt = sec.split("`id-token: write` only in", 1)[-1].split(";", 1)[0] if "`id-token: write` only in" in sec else ""
    check("`layers.yml` `publish`" in idt, "S77: CLAUDE.md's id-token list names layers.yml publish")

    # layers_s3.py on a fake aws CLI (an in-memory bucket) that answers like the wi-site-layers role (S82): it may list
    # only under site/map/layers/, so head-object / get-object on a missing key answer 403 AccessDenied, never 404.
    class R:
        def __init__(self, rc=0, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def obj(body, meta=True):
        return (body, "", "", {"sha256": hashlib.sha256(body).hexdigest()} if meta else {})

    class Fake:
        def __init__(self, objs=None, deny=(), bad_json=(), slow=None):
            self.objs, self.calls, self.deny, self.bad_json = dict(objs or {}), [], set(deny), set(bad_json)
            self.slow = dict(slow or {})   # op -> how many SlowDown answers before it works

        def __call__(self, cmd, timeout=None):
            self.calls.append(cmd)
            a = cmd[1:]
            arg = lambda k: a[a.index(k) + 1] if k in a else None
            key = arg("--key") or arg("--prefix")
            if key is not None:
                check(key.startswith(L.PREFIX), f"S77: layers_s3 only touches keys under {L.PREFIX}: {key}")
            op = a[1]
            if op in self.deny:
                return R(254, err=f"An error occurred (AccessDenied) when calling the {op} operation: Access Denied")
            if self.slow.get(op, 0) > 0:
                self.slow[op] -= 1
                return R(254, err=f"An error occurred (SlowDown) when calling the {op} operation: Please reduce")
            if op in self.bad_json:
                return R(out="<html>")
            if op == "list-objects-v2":
                return R(out=json.dumps({"Contents": [{"Key": k, "Size": len(v[0])} for k, v in sorted(self.objs.items())
                                                      if k.startswith(key)]}))
            if op == "head-object":
                if key not in self.objs:
                    return R(254, err="An error occurred (403) when calling the HeadObject operation: Forbidden")
                return R(out=json.dumps({"ContentLength": len(self.objs[key][0]), "Metadata": self.objs[key][3]}))
            if op == "get-object":
                if key not in self.objs:
                    return R(254, err="An error occurred (AccessDenied) when calling the GetObject operation: Access Denied")
                Path(a[-1]).write_bytes(self.objs[key][0])
                return R(out="{}")
            if op == "put-object":
                body = Path(arg("--body")).read_bytes()
                import base64 as _b64
                if arg("--checksum-sha256") != _b64.b64encode(hashlib.sha256(body).digest()).decode():
                    return R(254, err="An error occurred (BadDigest) when calling the PutObject operation: x")
                m = arg("--metadata") or ""
                self.objs[key] = (body, arg("--content-type"), arg("--cache-control"),
                                  dict([m.split("=", 1)]) if "=" in m else {})
                return R(out="{}")
            if op == "delete-object":
                self.objs.pop(key, None)
                return R(out="{}")
            if op == "create-invalidation":
                return R(out="{}")
            return R(255, err="unknown")

        def puts(self):
            return [c[c.index("--key") + 1][len(L.PREFIX):] for c in self.calls if c[2] == "put-object"]

        def inval(self):
            return [json.loads(c[c.index("--invalidation-batch") + 1])["Paths"]["Items"] for c in self.calls
                    if c[2] == "create-invalidation"]

    def quiet(fn, *a, **k):
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            try:
                return fn(*a, **k), buf.getvalue()
            except L.Fail as e:
                return e, buf.getvalue()

    B, D = "secret-bucket-name", "EDISTSECRET"
    IX = L.PREFIX + "index.json"
    pauses = []
    _saved_pause, L.PAUSE = L.PAUSE, pauses.append   # retries without sleeping; restored after the fake-aws tests
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        lay, _ = quiet(L.build, "dem", "test", td / "dem", env={})
        name = lay["files"][0]["name"]
        arc = td / "dem" / name
        info = L.pmtiles_info(arc.read_bytes())
        data = arc.read_bytes()
        to, tl = info["tile_data"]
        tile = data[to:to + tl]
        idat = tile[tile.index(b"IDAT") + 4:tile.index(b"IEND") - 8]
        px = _zl.decompress(idat)[1:4]
        check(info["tile_type"] == 2 and info["entries"] == [(0, 1, 0, tl)] and info["metadata"].get("stub") is True
              and px[0] * 256 + px[1] + px[2] / 256 - 32768 == 0 and lay["stub"] and lay["entry"]["stub"]
              and lay["entry"]["set"].startswith("dem-stub-") and lay["entry"]["tile"] == 512
              and lay["entry"]["credit"] == L.CREDIT["dem"],
              "S77: layers_s3 --build (LY1 stub): a valid one-tile PMTiles v3 archive, Terrarium sea level, marked stub")
        for bad in ("", "A", "../x", "/x", "a b", "a" * 65, "test;rm"):
            check(isinstance(quiet(L.build, "dem", bad, td / "bad", env={})[0], L.Fail), f"S77: build refuses area {bad!r}")
        check(isinstance(quiet(L.build, "dem", "test", td / "pin", env={"DEM_SET": "x"})[0], L.Fail)
              and isinstance(quiet(L.build, "sat", "test", td / "k", env={})[0], L.Fail)
              and isinstance(quiet(L.build, "dem", "test", td / "dem", env={})[0], L.Fail),
              "S77: build refuses a DEM_SET that isn't the pin's set (LY3), an unknown kind and a non-empty folder")
        nl, _ = quiet(L.build, "naip", "pilot", td / "naip", env={})
        # pmtiles_info never leaks a raw error (S82 review 5)
        for junk in (b"PMTiles\x03" + b"\xff" * 200, b"PMTiles\x03" + b"\x00" * 119, data[:127] + b"\xff" * 40, b"x"):
            try:
                L.pmtiles_info(junk)
                ok = False
            except L.Fail:
                ok = True
            except Exception:
                ok = False
            check(ok, "S77: pmtiles_info turns any malformed archive into Fail (no raw traceback)")

        # S83: index entries are allowlisted (keys, types, credit from CREDIT)
        def entry_bad(mut, kind="dem", src=None):
            e = json.loads(json.dumps((src or lay)["entry"]))
            mut(e)
            try:
                L.check_entry(kind, e)
                return False
            except L.Fail:
                return True
        check(entry_bad(lambda e: e.update(credit="Imagery: <img src=x>")) and entry_bad(lambda e: e.update(extra=1))
              and entry_bad(lambda e: e.pop("packs")) and entry_bad(lambda e: e.update(tile="512"))
              and entry_bad(lambda e: e.update(encoding="mapbox")) and entry_bad(lambda e: e.update(stub="yes"))
              and entry_bad(lambda e: e.update(max=99)) and entry_bad(lambda e: e.update(size=-1))
              and entry_bad(lambda e: e["packs"].update({"53": {"file": e["file"], "size": e["size"], "sha256": e["sha256"]}}))
              and entry_bad(lambda e: e["low"].update(extra=1), "naip", nl)
              and entry_bad(lambda e: e["chunks"].update({"8/1/2": dict(e["low"])}), "naip", nl)
              and not entry_bad(lambda e: e["chunks"].update({"9/130/186": dict(e["low"])}), "naip", nl),
              "S83: index entries: allowlisted keys and types, credit from CREDIT, chunk / pack keys checked")
        for c, ok in (({"unit": "ft", "thresholds": {"11": [100, 500], "14": [10, 50]}}, True),
                      ({"unit": "m", "thresholds": {}}, False), ({"unit": "ft", "thresholds": {"11": [500, 100]}}, False),
                      ({"unit": "ft", "thresholds": {"x": [1, 2]}}, False), ({"unit": "ft", "thresholds": {}, "y": 1}, False)):
            try:
                L.check_index({"v": 1, "contours": c})
                got_ok = True
            except L.Fail:
                got_ok = False
            check(got_ok == ok, f"S77: index contours validated: {c}")

        f = Fake()
        got, log = quiet(L.publish, td / "dem", "dem", B, D, f)
        puts = f.puts()
        idx = json.loads(f.objs.get(IX, (b"{}",))[0])
        check(got == "published" and puts[0] == name and puts[-1] == "index.json"
              and re.fullmatch(r"index-[0-9a-f]{12}\.json", puts[-2]) and f.inval() == [["/map/layers/index.json"]]
              and f.objs[L.PREFIX + puts[0]][1:3] == ("application/octet-stream", L.IMMUTABLE)
              and f.objs[L.PREFIX + puts[0]][3] == {"sha256": lay["files"][0]["sha256"]}
              and f.objs[IX][1:3] == ("application/json", "no-cache")
              and f.objs[L.PREFIX + puts[-2]][0] == f.objs[IX][0]
              and idx.get("v") == 1 and idx.get("dem") == lay["entry"] and "naip" not in idx,
              f"S77/S82: publish into an empty prefix (missing keys answer 403): archive (immutable, sha256), then "
              f"index-<sha12>.json, then index.json (no-cache) last, one invalidation: {got} {puts}")
        check(not any(c[2] == "head-object" for c in f.calls[:3]) and f.calls[0][2] == "list-objects-v2",
              "S82: existence is decided by list-objects-v2, never by a head / get of a missing key")
        check(B not in log and D not in log, "S77: the publish log never names the bucket or distribution")
        f.calls = []
        got, _ = quiet(L.publish, td / "naip", "naip", B, D, f)
        idx = json.loads(f.objs[IX][0])
        check(got == "published" and idx.get("dem") == lay["entry"] and idx.get("naip") == nl["entry"],
              "S77: publishing one kind keeps the other kind's entry in the live index")
        f.calls = []
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f)
        check(got == "published" and name not in f.puts() and f.puts()[-1] == "index.json",
              "S77: an archive already there with the same size and sha256 is skipped (never re-uploaded)")
        # off, then publish again (S82: the index is missing after off; that must not fail)
        got_off, _ = quiet(L.off, B, D, f)
        got, _ = quiet(L.publish, td / "naip", "naip", B, D, f)
        idx = json.loads(f.objs[IX][0])
        check(got_off == "off" and got == "published" and set(k for k in idx if idx[k] is not None) == {"v", "built", "naip"},
              "S82: off, then a publish starts a new index (index.json not listed = missing, not a 403 failure)")

        arc_b = arc.read_bytes()
        f2 = Fake({L.PREFIX + name: obj(b"x")})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f2)
        check(isinstance(got, L.Fail) and f2.puts() == [] and not f2.inval(),
              "S77: an archive key already there with another size stops the publish (never overwritten, no index)")
        f2b = Fake({L.PREFIX + name: (arc_b[:-1] + bytes([arc_b[-1] ^ 1]), "", "", {"sha256": "0" * 64})})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f2b)
        check(isinstance(got, L.Fail) and f2b.puts() == [] and "other content" in str(got),
              "S77: an archive key there with the same size but another sha256 stops the publish")
        f2c = Fake({L.PREFIX + name: obj(arc_b)}, bad_json=("head-object",))
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f2c)
        check(isinstance(got, L.Fail) and f2c.puts() == [] and "unreadable" in str(got),
              "S77: an unreadable head answer for a listed archive is its own Fail")
        f2d = Fake({L.PREFIX + name + "x": obj(b"near miss")})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f2d)
        check(got == "published" and name in f2d.puts(), "S82: only the exact key counts as listed (not a longer one)")
        f3 = Fake({IX: obj(b'{"v":1,"naip":null}')}, deny=("get-object",))
        got, log = quiet(L.publish, td / "dem", "dem", B, D, f3)
        check(isinstance(got, L.Fail) and "index.json" not in f3.puts() and not f3.inval() and "AccessDenied" in str(got),
              "S82: a listed live index it can't read stops the publish before any index is written")
        f3b = Fake(deny=("list-objects-v2",))
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f3b)
        check(isinstance(got, L.Fail) and f3b.puts() == [], "S82: a listing that fails stops the publish (never 'missing')")
        for bad_ix in (b"not json", b'{"v":2}', json.dumps({"v": 1, "naip": dict(nl["entry"], credit="x")}).encode()):
            f4 = Fake({IX: obj(bad_ix)})
            got, log = quiet(L.publish, td / "dem", "dem", B, D, f4)
            check(isinstance(got, L.Fail) and f4.objs[IX][0] == bad_ix and "index.json" not in f4.puts()
                  and "what=off" in str(got),
                  "S77 review: a live index that isn't a valid v1 index stops the publish (fail closed, says what=off)")
        f6 = Fake({IX: obj(json.dumps({"v": 1, "naip": nl["entry"]}).encode())})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f6)
        check(isinstance(got, L.Fail) and "index.json" not in f6.puts() and "naip" in str(got),
              "S77 review: a carried entry whose archives aren't there stops the publish")
        f7 = Fake(deny=("create-invalidation",))
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, f7)
        check(isinstance(got, L.Fail) and IX in f7.objs and "already in S3" in str(got),
              "S77 review: a failed invalidation after the index write is red and says the index is already in S3")
        f5 = Fake()
        got, log = quiet(L.publish, td / "dem", "dem", B, D, f5, dry=True)
        check(got == "dry-run" and f5.calls == [], "S77: publish --dry-run makes no AWS call")
        fx = lambda cmd, timeout=None: (_ for _ in ()).throw(FileNotFoundError("aws"))
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, fx)
        check(isinstance(got, L.AwsFail) and got.code == "cli", "S77 review: an aws CLI that can't run is a Fail (code cli)")

        # (b) more invalid live indexes: an unknown top-level key; a naip entry with a bad chunk name
        bad_chunk = json.loads(json.dumps(nl["entry"]))
        bad_chunk["chunks"] = {"9/1/2": dict(bad_chunk["low"], file=bad_chunk["set"] + "/BAD.pmtiles")}
        for bad_ix in ({"v": 1, "dem": None, "extra": 1}, {"v": 1, "naip": bad_chunk}):
            f4 = Fake({IX: obj(json.dumps(bad_ix).encode())})
            got, _ = quiet(L.publish, td / "dem", "dem", B, D, f4)
            check(isinstance(got, L.Fail) and "index.json" not in f4.puts() and not f4.inval(),
                  f"S77 review: an invalid live index stops the publish: {sorted(bad_ix)}")
        # (e) chunks given as a list: Fail, not a traceback
        lst = dict(nl["entry"], chunks=[])
        try:
            L.check_entry("naip", lst)
            ok = False
        except L.Fail:
            ok = True
        except Exception:
            ok = False
        check(ok, "S77 review: naip chunks given as a list is a Fail, not a traceback")
        # (c) retries: 2x SlowDown then success publishes; 3 failures -> AwsFail and no index; AccessDenied / NoSuchKey
        # are not retried
        del pauses[:]
        fr = Fake(slow={"put-object": 2})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, fr)
        check(got == "published" and IX in fr.objs and pauses == [1, 2],
              f"S77 review: two SlowDown answers then success publish (paused {pauses})")
        del pauses[:]
        fr2 = Fake(slow={"put-object": 3})
        got, _ = quiet(L.publish, td / "dem", "dem", B, D, fr2)
        check(isinstance(got, L.AwsFail) and got.code == "SlowDown" and IX not in fr2.objs and not fr2.inval()
              and len([c for c in fr2.calls if c[2] == "put-object"]) == 3,
              "S77 review: three failures of one call stop the publish (AwsFail, no index)")
        for code in ("AccessDenied", "NoSuchKey"):
            del pauses[:]
            n = []

            def once(cmd, timeout=None, code=code):
                n.append(cmd)
                return R(254, err=f"An error occurred ({code}) when calling the X operation: x")
            try:
                L.aws_retry(["s3api", "get-object", "--bucket", B, "--key", IX, "x"], once)
                ok = False
            except L.AwsFail as e:
                ok = e.code == code
            check(ok and len(n) == 1 and pauses == [], f"S77 review: {code} isn't retried")
        # (d) a hand-made two-archive build: every archive before index-<sha12>.json, index.json last, then invalidation
        two = td / "two"
        import shutil as _sh
        _sh.copytree(td / "naip", two)
        j = json.loads((two / "layer.json").read_text(encoding="utf-8"))
        body = L.pmtiles_one(L.png(4, 4, (1, 2, 3)), 2, {"pack": "053"})
        h = hashlib.sha256(body).hexdigest()
        pn = f"{j['entry']['set']}/pack-053-{h[:12]}.pmtiles"
        (two / pn).write_bytes(body)
        j["entry"]["packs"] = {"053": {"file": pn, "size": len(body), "sha256": h, "max": 14}}
        j["files"].append({"name": pn, "size": len(body), "sha256": h})
        (two / "layer.json").write_text(json.dumps(j), encoding="utf-8")
        ft = Fake()
        got, _ = quiet(L.publish, two, "naip", B, D, ft)
        order = [(c[2], c[c.index("--key") + 1][len(L.PREFIX):] if "--key" in c else "") for c in ft.calls
                 if c[2] in ("put-object", "create-invalidation")]
        check(got == "published" and len(order) == 5 and {k for _, k in order[:2]} == {j["files"][0]["name"], pn}
              and re.fullmatch(r"index-[0-9a-f]{12}\.json", order[2][1]) and order[3] == ("put-object", "index.json")
              and order[4][0] == "create-invalidation",
              f"S77 review: two archives first, then index-<sha12>.json, index.json last, then the invalidation: {order}")

        # Fail closed on a bad build folder: nothing uploaded.

        def tampered(fn):
            d = td / "t"
            _sh.rmtree(d, ignore_errors=True)
            _sh.copytree(td / "dem", d)
            fn(d)
            fk = Fake()
            got, _ = quiet(L.publish, d, "dem", B, D, fk)
            return isinstance(got, L.Fail) and fk.calls == []

        def flip(d):
            b_ = bytearray((d / name).read_bytes())
            b_[-1] ^= 1
            (d / name).write_bytes(bytes(b_))

        def relayer(mut):
            def go(d):
                j = json.loads((d / "layer.json").read_text(encoding="utf-8"))
                mut(j)
                (d / "layer.json").write_text(json.dumps(j), encoding="utf-8")
            return go
        check(tampered(flip), "S77: publish refuses an archive whose sha256 doesn't match")
        check(tampered(lambda d: (d / lay["entry"]["set"] / "extra.pmtiles").write_bytes(b"x")),
              "S77: publish refuses a folder with a file layer.json doesn't list")
        check(tampered(lambda d: (d / name).unlink()), "S77: publish refuses a folder missing a listed file")
        check(tampered(relayer(lambda j: j.update(kind="naip"))), "S77: publish refuses a build of the other kind")
        check(tampered(relayer(lambda j: j["entry"].update(file="../x-0123456789ab.pmtiles"))),
              "S77: publish refuses an entry file outside its set folder")
        check(tampered(relayer(lambda j: j.update(area="../x"))), "S77: publish refuses a malformed area")
        check(tampered(relayer(lambda j: j["entry"].update(size=1))), "S77: publish refuses an entry size that differs")
        check(tampered(relayer(lambda j: j.update(files="x"))), "S77: publish refuses malformed layer.json files")
        check(tampered(lambda d: (d / "layer.json").write_text("{", encoding="utf-8")), "S77: publish refuses a bad layer.json")

        def not_pm(d, body=b"not a pmtiles archive"):
            j = json.loads((d / "layer.json").read_text(encoding="utf-8"))
            h = hashlib.sha256(body).hexdigest()
            n = f"{j['entry']['set']}/dem-{h[:12]}.pmtiles"
            (d / name).unlink()
            (d / n).write_bytes(body)
            j["entry"].update(file=n, size=len(body), sha256=h)
            j["files"] = [{"name": n, "size": len(body), "sha256": h}]
            (d / "layer.json").write_text(json.dumps(j), encoding="utf-8")
        check(tampered(not_pm), "S77: publish refuses a file that isn't a PMTiles v3 archive")
        check(tampered(lambda d: not_pm(d, b"PMTiles\x03" + b"\xff" * 300)),
              "S77 review: publish refuses a corrupt PMTiles header with a Fail (no traceback)")

        fo = Fake({IX: obj(b"{}"), L.PREFIX + name: obj(b"a")})
        got, log = quiet(L.off, B, D, fo)
        check(got == "off" and IX not in fo.objs and L.PREFIX + name in fo.objs
              and fo.inval() == [["/map/layers/index.json"]] and B not in log and D not in log,
              "S77: off deletes only index.json (archives stay for a rollback) and invalidates it")
        fo2 = Fake()
        check(quiet(L.off, B, D, fo2, dry=True)[0] == "dry-run" and fo2.calls == [], "S77: off --dry-run makes no AWS call")
        check(quiet(L.off, B, D, Fake(deny=("delete-object",)))[0].__class__ is L.AwsFail,
              "S77: off fails (red) when the delete is denied")
        fo3 = Fake({IX: obj(b"{}")}, deny=("create-invalidation",))
        got, _ = quiet(L.off, B, D, fo3)
        check(isinstance(got, L.Fail) and IX not in fo3.objs and "already in S3" in str(got),
              "S77 review: off with a failed invalidation is red and says the delete is already done")
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            L.mask("sv=2026&sig=abc")
        check(buf.getvalue() == "::add-mask::sv=2026&sig=abc\n", "S77: layers_s3.mask() masks a token in the Actions log")
        with _cl.redirect_stdout(_io.StringIO()):
            check(L.main(["--off"]) == 1 if not (os.environ.get("SITE_BUCKET") and os.environ.get("SITE_DISTRIBUTION_ID"))
                  else True, "S77: layers_s3 --off without SITE_BUCKET / SITE_DISTRIBUTION_ID exits 1")
    L.PAUSE = _saved_pause
    bash = shutil.which("bash")
    if bash:
        gate = next((r for r in run_blocks(ly) if "Nothing published" in r and "SITE_BUCKET" in r), "")
        env = {k: v for k, v in os.environ.items() if k not in ("ROLE", "SITE_BUCKET", "SITE_DISTRIBUTION_ID")}
        r = run_bash(bash, gate, env={**env, "ROLE": "", "SITE_BUCKET": "b", "SITE_DISTRIBUTION_ID": "d"})
        r2 = run_bash(bash, gate, env={**env, "ROLE": "r", "SITE_BUCKET": "b", "SITE_DISTRIBUTION_ID": "d"})
        check(gate and r.returncode == 1 and "::error::" in r.stdout and r2.returncode == 0,
              "S77: layers.yml publish's secrets gate is red without the role secret, green with all three")


timed(check_s77)


def check_ly3():
    """LY3: the real DEM build (tools/layers_dem.py, data/layers-dem.json, layers.yml). Pins: DEM_SET = the pin file's
    set, GDAL image by digest, pmtiles by sha256 before use; build 90 min, publish 30. Pure parts: PMTiles tile ids,
    nested hole-free rectangles, every county pack inside the statewide rectangle, every source cell pinned or known
    absent, Terrarium quantizing, the PMTiles writer (leaf directories, dedupe, run lengths, gzip metadata that
    layers_s3.pmtiles_info reads), holes found, the real-build path in layers_s3 (a fake dem build -> a valid layer.json
    that check_local accepts, packs and all), refusals (area, recipe, image, set). PR 109 review: our own archive walk
    (entries inside the tile data; go-pmtiles verify's "Invalid" output fails even at exit 0), the fill / range report
    (lake fill only where 3DEP is no-data; 50-800 m), the VRT source count, GDAL warning lines, download HTTP errors,
    make_pin's listing guards and lake-only absent cells."""
    import contextlib as _cl, io as _io, struct
    import layers_dem as LD, layers_s3 as L, map_data as _md
    ly = (ROOT / ".github" / "workflows" / "layers.yml").read_text(encoding="utf-8")
    pin = LD.load_pin()
    m = re.search(r'^  DEM_SET: "([0-9a-f]{12})"', ly, re.M)
    check(m and m.group(1) == LD.set_hash(pin) and pin["recipe"] == LD.RECIPE,
          "LY3: layers.yml DEM_SET is python3 tools/layers_dem.py --set and the pin's recipe is RECIPE (re-pin together)")
    g = re.search(r'^  GDAL_IMAGE: "([^"]+)"', ly, re.M)
    check(g and LD.IMAGE_RE.fullmatch(g.group(1)), "LY3: layers.yml pins GDAL_IMAGE by digest (name:tag@sha256:...)")
    lj = jobs_of(ly)
    b, p = lj.get("build", ""), lj.get("publish", "")
    check(re.search(r"^    timeout-minutes: 90\b", b, re.M) and re.search(r"^    timeout-minutes: 30\b", p, re.M),
          "LY3: layers.yml build has timeout-minutes 90, publish 30")
    tools = next((r for r in run_blocks(ly) if "go-pmtiles" in r), "")
    check(tools and tools.index("sha256sum -c") < tools.index("tar -xzf") and 'docker pull -q "$GDAL_IMAGE"' in tools
          and "compression-level: 0" in b,
          "LY3: layers.yml checks the pmtiles download's sha256 before unpacking, pulls GDAL by its pinned digest, "
          "uploads the artifact uncompressed")
    src = (ROOT / "tools" / "layers_dem.py").read_text(encoding="utf-8")
    check('"--network", "none"' in src and "secrets" not in src and "boto" not in src
          and all(t["id"] and LD.url_of(t).startswith("https://prd-tnm.s3.amazonaws.com/") for t in pin["tiles"]),
          "LY3: layers_dem runs GDAL with --network none and fetches only the public USGS bucket over HTTPS")
    check([LD.tile_id(*t) for t in [(0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0), (2, 0, 0), (3, 0, 0)]]
          == [0, 1, 2, 3, 4, 5, 21], "LY3: PMTiles v3 tile ids (Hilbert) match the spec's vectors")
    cos = _md.load_counties()[0]
    for area in ("test", "all"):
        pl = LD.plan(area, cos, pin)
        r12 = pl["rect12"]
        nest = all(pl["rects"][z] == tuple(v >> (12 - z) for v in r12) for z in range(LD.ZMIN, LD.ZMAX + 1))
        inside = all(r12[0] <= pr[0] and r12[1] <= pr[1] and pr[2] <= r12[2] and pr[3] <= r12[3]
                     and all(pl["rects"][z][0] <= x <= pl["rects"][z][2] and pl["rects"][z][1] <= y <= pl["rects"][z][3]
                             for z, x, y in LD.pack_tiles(pr))
                     for pr in pl["packs"].values())
        check(nest and inside and pl["sources"] and set(pl["counties"]) == (set(cos) if area == "all" else {"091"}),
              f"LY3: plan({area}): zoom rectangles nest, every pack's tiles z8-12 sit inside the build rectangle")
    allp = LD.plan("all", cos, pin)
    w, s, e, n = allp["bounds"]
    check(w < -92.9 and e > -86.8 and s < 42.49 and n > 47.1 and len(allp["sources"]) + len(allp["absent"]) == len(
              LD.cells_for(allp["bounds"])),
          "LY3: the statewide rectangle covers Wisconsin and every 1-degree cell it touches is pinned or known absent")
    try:
        LD.plan("pilot", cos, pin)
        check(False, "LY3: a real dem build refuses areas other than test / all")
    except LD.Fail:
        pass
    try:
        LD.plan("all", cos, {**pin, "tiles": pin["tiles"][1:]})
        check(False, "LY3: plan stops when a touched source cell isn't pinned")
    except LD.Fail:
        pass
    q = [LD.unterrarium(LD.terrarium(v, z)) for v, z in ((300.13, 12), (300.13, 11), (300.6, 10), (-0.1, 12))]
    sup = LD.fill_for(12, int(LD.lat2y(47.0, 12)))   # Apostle Islands latitude: Lake Superior
    mich = LD.fill_for(12, int(LD.lat2y(44.5, 12)))   # Door County latitude: Lake Michigan
    check(q == [300.25, 300.25, 301.0, 0.0] and LD.terrarium(None, 12) == LD.terrarium(LD.FILL_M, 12)
          and LD.unterrarium(LD.terrarium(-99999.0, 5, sup)) == 183.0 and sup == LD.FILL_SUPERIOR
          and mich == LD.FILL_M == 176.0 and LD.RECIPE["fill_m"]["superior"] == 183.0,
          "LY3: Terrarium quantizes to 0.25 m at z11-12, 1 m below, and fills no-data with the nearest Great Lake's "
          "surface (183 m Superior north of SPLIT_LAT, 176 m Michigan)")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        tiles = {}
        for z in range(0, 9):
            for x in range(1 << z):
                for y in range(1 << z):
                    tiles[(z, x, y)] = b"same" if (x + y) % 3 == 0 else f"{z}/{x}/{y}".encode()
        h = LD.write_pmtiles(td / "a.pmtiles", tiles, {"attribution": LD.CREDIT}, (-93, 42, -86, 47))
        raw = (td / "a.pmtiles").read_bytes()
        hdr, meta, got = LD.read_pmtiles(td / "a.pmtiles")
        info = L.pmtiles_info(raw)
        h2 = LD.write_pmtiles(td / "b.pmtiles", dict(reversed(list(tiles.items()))), {"attribution": LD.CREDIT},
                              (-93, 42, -86, 47))
        check(len(got) == len(tiles) and all(got[LD.tile_id(*k)] == v for k, v in tiles.items())
              and hdr["addressed"] == len(tiles) and hdr["contents"] == len(set(tiles.values()))
              and hdr["entries"] < len(tiles) and struct.unpack("<Q", raw[48:56])[0] > 0 and hdr["type"] == 4
              and hdr["clustered"] == 1 and meta == {"attribution": LD.CREDIT} and info["metadata"] == meta
              and h == hashlib.sha256(raw).hexdigest() and h2 == h,
              "LY3: the PMTiles writer round-trips (leaf directories, deduped + run-length tiles, gzip metadata that "
              "layers_s3 reads) and is deterministic")
        tdir = td / "t"
        rects = {11: (1, 1, 2, 1), 12: (2, 2, 5, 3)}
        for z, r in rects.items():
            for x, y in LD.tiles_in(r):
                LD.tile_path(tdir, z, x, y).parent.mkdir(parents=True, exist_ok=True)
                LD.tile_path(tdir, z, x, y).write_bytes(b"w")
        LD.tile_path(tdir, 12, 3, 3).unlink()
        check(LD.holes(tdir, rects) == [(12, 3, 3)], "LY3: a missing tile inside the rectangle is found (no holes)")

        # PR 109 review: our own archive walk (go-pmtiles 1.31.2 verify can print "Invalid" and exit 0)
        ok_n = LD.verify_archive(td / "a.pmtiles")
        dlen = struct.unpack("<Q", raw[64:72])[0]   # header: tile data length
        bad_arc = bytearray(raw[:len(raw) - (dlen - dlen // 2)])   # the tile data cut in half, header to match
        struct.pack_into("<Q", bad_arc, 64, dlen // 2)
        (td / "bad.pmtiles").write_bytes(bytes(bad_arc))
        try:
            LD.verify_archive(td / "bad.pmtiles")
            walk_bad = False
        except LD.Fail as e:
            walk_bad = "outside the tile data" in str(e)

        class _R:
            def __init__(self, rc, out="", err=""):
                self.returncode, self.stdout, self.stderr = rc, out, err
        _real_run = LD.subprocess.run
        verdicts = []
        for rc, out in ((0, "Completed verify"), (0, "Invalid: entry 3 outside of tile data section"), (1, "boom")):
            LD.subprocess.run = lambda *a, _rc=rc, _out=out, **k: _R(_rc, err=_out)
            try:
                LD.pmtiles_cli_verify("pmtiles", td / "a.pmtiles")
                verdicts.append("ok")
            except LD.Fail:
                verdicts.append("fail")
            finally:
                LD.subprocess.run = _real_run
        check(ok_n == len(tiles) and walk_bad and verdicts == ["ok", "fail", "fail"],
              "LY3 review: verify_archive walks every directory and stops on an entry past the tile data; "
              "pmtiles verify output with 'Invalid' fails even when it exits 0")

        # HIGH 1 / M4 + LY3b: the tile job's fill + range report, and check_fill's verdicts
        tp = LD.plan("test", cos, pin)
        e_exp = LD.edge_expected(tp)

        def rep(gap_tiles=(), oor=0, drop=None, src_tiles=(), fix=None):
            zs = {str(z): {"tiles": len(LD.tiles_in(r)), "fill_src": 0, "fill_gap": 0, "edge": e_exp[z], "oor": 0}
                  for z, r in tp["rects"].items() if z != drop}
            zs["12"]["oor"] = oor
            zs["12"]["fill_gap"] = sum(g[2] for g in gap_tiles)
            zs["12"]["fill_src"] = sum(g[2] for g in src_tiles)
            body = {"zooms": zs, "gap_tiles": [list(g) for g in gap_tiles], "src_tiles": [list(g) for g in src_tiles]}
            if fix:
                fix(body)
            return LD.STATS + json.dumps(body)
        x0, y0 = tp["packs"]["091"][:2]
        outside = (tp["rect12"][0] - 1, tp["rect12"][1])   # a z12 tile outside every county box
        verdict = []
        for out in (rep(), rep([(x0, y0, 300)]), rep([(outside[0], outside[1], 100000)]),
                    rep([(x0, y0, LD.FILL_GAP_MAX_PX + 1)]), rep(oor=1), rep(drop=7), "no stats", rep() + "\n" + rep()):
            try:
                LD.check_fill(LD.parse_stats("12 tiles\n" + out), tp)
                verdict.append("ok")
            except LD.Fail:
                verdict.append("fail")
        check(outside not in set(LD.tiles_in(tp["packs"]["091"]))
              and verdict == ["ok", "ok", "fail", "fail", "fail", "fail", "fail", "fail"]
              and "fill (no-data" in LD.stats_line(LD.parse_stats(rep())),
              "LY3 review HIGH 1 / M4: source no-data fill is allowed; fill with no source in the county boxes over "
              "FILL_GAP_MAX_PX, a listed tile outside the z12 rectangle, any elevation outside 50-800 m, a missing zoom "
              "or an unreadable report stops the build")

        # LY3b items 2, 4, 5: per-zoom tile count, the z12 lists against their totals, edge counts, inland source holes
        def _set(path, v):
            def f(body):
                d = body
                for k in path[:-1]:
                    d = d[k]
                d[path[-1]] = v
            return f

        def _del(k):
            return lambda body: body.pop(k)
        allp_ = LD.plan("all", cos, pin)
        door = next((x, y) for x, y in LD.tiles_in(allp_["packs"]["029"]) if LD.near_lake(x, y))
        inland_t = (x0, y0)
        cases = {
            "ok": rep(),
            "src near cap": rep(src_tiles=[(x0, y0, LD.FILL_SRC_TILE_MAX_PX)]),
            "tiles +1": rep(fix=_set(["zooms", "11", "tiles"], len(LD.tiles_in(tp["rects"][11])) + 1)),
            "tiles -1 z12": rep(fix=_set(["zooms", "12", "tiles"], len(LD.tiles_in(tp["rects"][12])) - 1)),
            "no gap_tiles": rep(fix=_del("gap_tiles")),
            "no src_tiles": rep(fix=_del("src_tiles")),
            "gap sum off": rep(fix=_set(["zooms", "12", "fill_gap"], 5)),
            "src sum off": rep(src_tiles=[(x0, y0, 10)], fix=_set(["zooms", "12", "fill_src"], 11)),
            "no edge key": rep(fix=lambda b: b["zooms"]["9"].pop("edge")),
            "edge short": rep(fix=_set(["zooms", "9", "edge"], e_exp[9] - 1)),
            "src inland": rep(src_tiles=[(inland_t[0], inland_t[1], LD.FILL_SRC_TILE_MAX_PX + 1)]),
            "extra zoom": rep(fix=lambda b: b["zooms"].update({"4": dict(b["zooms"]["5"])})),
            "zero px entry": rep(fix=lambda b: b["src_tiles"].append([x0, y0, 0])),
            "dict list": rep(fix=_set(["gap_tiles"], {})),
        }
        got = {}
        for k, out in cases.items():
            try:
                LD.check_fill(LD.parse_stats(out), tp)
                got[k] = "ok"
            except LD.Fail:
                got[k] = "fail"
        rep_door = {"zooms": {str(z): {"tiles": len(LD.tiles_in(r)), "fill_src": 0, "fill_gap": 0,
                                       "edge": LD.edge_expected(allp_)[z], "oor": 0} for z, r in allp_["rects"].items()},
                    "gap_tiles": [], "src_tiles": [[door[0], door[1], 200000]]}
        rep_door["zooms"]["12"]["fill_src"] = 200000
        try:
            LD.check_fill(rep_door | {"zooms": {int(z): v for z, v in rep_door["zooms"].items()}}, allp_)
            got["src lake"] = "ok"
        except LD.Fail:
            got["src lake"] = "fail"
        want = {k: ("ok" if k in ("ok", "src near cap", "src lake") else "fail") for k in got}
        check(got == want and not LD.near_lake(*inland_t),
              "LY3b: check_fill stops on a wrong per-zoom tile count, a missing gap_tiles / src_tiles list or one that "
              "doesn't add up to its z12 total, a wrong or missing edge count, an extra zoom, and an inland z12 tile "
              f"with more than FILL_SRC_TILE_MAX_PX source no-data pixels (lake shore tiles may hold any): {got}")

        # LY3b items 1 + 5: the tile job's split and edge extension (pure helpers _encode_rows uses)
        sp = []
        for args in ((40, 0, 0, 0, [[0, 0, 6, 10], [4, 0, 8, 5]], None), (20, 0, 0, 0, [[0, 0, 6, 10], [4, 0, 8, 5]], None),
                     (12, 10, 0, 0, None, [5, 0, 20, 10]), (70, 10, 0, 0, None, [5, 0, 20, 10]),
                     (3, 3, 30, 0, None, [5, 0, 20, 10])):
            nb, bi, c, r_, cov, inn = args
            try:
                sp.append(LD.split_fill(nb, bi, c, r_, cov, inn or [0, 0, 100, 100], n=10))
            except ValueError:
                sp.append("err")
        enc = src[src.index("def _encode_rows"):src.index("def tiles_main")]
        r12t = tp["rect12"]
        inner12 = LD.inner_px(12, tp["rects"][12], r12t)
        inner11 = LD.inner_px(11, tp["rects"][11], r12t)
        # a synthetic z11 raster: land at 350 m inside the z12 footprint, no-data outside (the averaged raster)
        W, H = (tp["rects"][11][2] - tp["rects"][11][0] + 1) * 512, (tp["rects"][11][3] - tp["rects"][11][1] + 1) * 512
        val = lambda c, r: 350.0 if inner11[0] <= c < inner11[2] and inner11[1] <= r < inner11[3] else None
        steps = {}
        lake_v = LD.fill_for(11, tp["rects"][11][1])
        r_mid, c_mid = (inner11[1] + inner11[3]) // 2, (inner11[0] + inner11[2]) // 2
        for mode in ("lake", "edge"):
            lines = []
            for line in ([(c, r_mid) for c in range(W)], [(c_mid, r) for r in range(H)]):   # middle row and column
                px_ = []
                for c, r in line:
                    if mode == "edge":
                        c = LD.clamp_index(c, 1, inner11[0], inner11[2])[0]
                        r = LD.clamp_index(r, 1, inner11[1], inner11[3])[0]
                    v = val(c, r)
                    px_.append(lake_v if v is None else v)
                lines.append(max(abs(a2 - b2) for a2, b2 in zip(px_, px_[1:])))
            steps[mode] = max(lines)
        check(sp == [(10, 30, 0), "err", (10, 2, 50), "err", "err"]
              and LD.clamp_index(-3, 6, 0, 2) == [0, 0, 0, 0, 1, 1] and LD.union_px(0, 0, [[0, 0, 6, 10], [4, 0, 8, 5]], 10) == 70
              and inner12 == [0, 0, (r12t[2] - r12t[0] + 1) * 512, (r12t[3] - r12t[1] + 1) * 512]
              and LD.local_box(0, 0, [5, 0, 20, 10], 10) == [5, 0, 10, 10] and LD.local_box(30, 0, [5, 0, 20, 10], 10) is None
              and steps["lake"] > 150 and steps["edge"] == 0
              and "clamp_index(col" in enc and "split_fill(" in enc and '"src_tiles"' in enc
              and '"inner": inner_px(z' in src and LD.RECIPE.get("edge") == "nearest",
              "LY3b: the tile job splits fill into source no-data / no source / edge (z12 no source = pixels no piece "
              "covers; impossible counts raise), and z5-11 pixels outside the z12 rectangle repeat its nearest edge "
              f"pixel: the step at the rectangle's edge is {steps['edge']} m, not {steps.get('lake')} m (lake level)")

        # LY3b item 3: GDAL ERROR lines fail at exit 0; Warning lines only log
        gr = []
        for rc, err in ((0, "ok"), (0, "Warning 1: x"), (0, "ERROR 1: TIFFReadEncodedTile() failed"), (1, "boom")):
            try:
                with _cl.redirect_stdout(_io.StringIO()):
                    gr.append(LD.gdal_result("gdalwarp", _R(rc, out="out", err=err)))
            except LD.Fail:
                gr.append("fail")
        dk = src[src.index("def _docker"):src.index("def gdal_result")]
        check(gr == ["out", "out", "fail", "fail"] and "gdal_result(" in dk,
              "LY3b: a GDAL call that prints an ERROR line fails even at exit 0 (Warning lines are logged)")

        # LY3b item 6: verify_archive checks the distinct contents count and the metadata section's place
        va = []
        for off, delta in ((88, 1), (32, 5), (88, 0)):
            t = bytearray(raw)
            struct.pack_into("<Q", t, off, struct.unpack("<Q", raw[off:off + 8])[0] + delta)
            (td / "t.pmtiles").write_bytes(bytes(t))
            try:
                LD.verify_archive(td / "t.pmtiles")
                va.append("ok")
            except LD.Fail:
                va.append("fail")
        check(va == ["fail", "fail", "ok"],
              "LY3b: verify_archive stops on a header whose contents count (nc) isn't the directories' distinct tiles, "
              "or whose metadata runs into the leaf section (mo + ml > lo)")
        check(LD.px_rect(LD.rect_merc((10, 20, 11, 21), 12), LD.rect_merc((10, 20, 13, 23), 12)) == [0, 0, 1024, 1024]
              and LD.vrt_sources('<VRTDataset><ComplexSource>a</ComplexSource><SimpleSource>b</SimpleSource>'
                                 '</VRTDataset>') == 2
              and LD.gdal_noise("ok\nWarning 1: x\nERROR 4: y\nWarnings fine") == ["Warning 1: x", "ERROR 4: y"]
              and '"-srcnodata", str(SRC_NODATA)' in src and "vrt_sources(" in src and "check_fill(stats, p)" in src,
              "LY3 review M2-M4: piece pixel boxes, the VRT source count, GDAL warning lines; the first warp names "
              "3DEP's no-data, the build counts the mosaic's sources and checks the fill report")

        # M6: download errors
        class _Resp:
            def __init__(self, body, etag, size):
                self.headers, self._b = {"ETag": f'"{etag}"', "Content-Length": str(size)}, _io.BytesIO(body)

            def read(self, n=-1):
                return self._b.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        t1 = {"id": "n45w092", "date": "20260210", "size": 4, "etag": "0" * 32}

        def dl(seq):
            calls = []

            def opener(req):
                calls.append(1)
                v = seq[min(len(calls), len(seq)) - 1]
                if isinstance(v, BaseException):
                    raise v
                return v
            try:
                LD.download(t1, td / "src.tif", opener=opener, pause=lambda s: None)
                return "ok", len(calls)
            except LD.Fail as e:
                return str(e), len(calls)
        import urllib.error as _ue, http.client as _hc
        h404 = _ue.HTTPError("u", 404, "nf", {}, None)
        h503 = _ue.HTTPError("u", 503, "busy", {}, None)
        r404, r503 = dl([h404]), dl([h503])
        r_ok = dl([_hc.IncompleteRead(b""), _Resp(b"abcd", "0" * 32, 4)])
        r_tag = dl([_Resp(b"abcd", "1" * 32, 4)])
        check(r404[1] == 1 and "HTTP 404" in r404[0] and "re-pin" in r404[0] and r503[1] == 4 and "HTTP 503" in r503[0]
              and r_ok == ("ok", 2) and r_tag[1] == 1 and "re-pin" in r_tag[0],
              "LY3 review M6: a download names the HTTP status, never retries 403/404 (re-pin), retries 5xx and "
              "broken reads (http.client errors too), stops on an ETag that isn't the pin's")


        # the real-build path in layers_s3 with a fake dem build: layer.json + check_local accept it, packs and all
        def fake(area, out, env):
            set_name = "dem-" + env["DEM_SET"]
            (out / set_name).mkdir(parents=True)
            files, refs = [], {}
            for stem in ("dem", "pack-091"):
                tmp = out / set_name / "x.tmp"
                hh = LD.write_pmtiles(tmp, {(12, 1, 1): b"a", (12, 1, 2): b"b"}, {"attribution": LD.CREDIT},
                                      (-92.4, 44.3, -91.5, 44.8))
                nm = f"{set_name}/{stem}-{hh[:12]}.pmtiles"
                tmp.rename(out / nm)
                files.append((nm, (out / nm).stat().st_size, hh))
                refs[stem] = {"file": nm, "size": files[-1][1], "sha256": hh}
            return ({"set": set_name, "credit": LD.CREDIT, "encoding": "terrarium", "tile": 512, "min": 5, "max": 12,
                     **refs["dem"], "packs": {"091": refs["pack-091"]}}, files)
        with _cl.redirect_stdout(_io.StringIO()):
            lay = L.build("dem", "test", td / "real", env={"DEM_SET": LD.set_hash(pin)}, dem=fake)
            ok_local = L.check_local(td / "real", "dem")
            bad = []
            for env in ({"DEM_SET": "000000000000"}, {"DEM_SET": LD.set_hash(pin), "GDAL_IMAGE": "osgeo/gdal:latest"}):
                try:
                    L.build("dem", "test", td / f"r{len(bad)}", env=env)
                    bad.append(False)
                except L.Fail:
                    bad.append(True)
        check(lay["stub"] is False and lay["entry"]["stub"] is False and lay["entry"]["area"] == "test"
              and list(lay["entry"]["packs"]) == ["091"] and len(ok_local[1]) == 2 and bad == [True, True],
              "LY3: layers_s3 --build with DEM_SET pinned runs the real build (layer.json passes check_local, with the "
              "pack); a wrong set or an image not pinned by digest stops it")


    # M7: make_pin refuses a truncated listing or files that don't match; absent cells are all open lake
    lst = lambda body, trunc="false": (f"<ListBucketResult><IsTruncated>{trunc}</IsTruncated>{body}"
                                       f"</ListBucketResult>")
    tif = lambda c: (f"<Contents><Key>StagedProducts/Elevation/13/TIFF/historical/{c}/USGS_13_{c}_20260210.tif</Key>"
                     f"<ETag>&quot;{'a' * 32}&quot;</ETag><Size>5</Size></Contents>")
    other = "<Contents><Key>StagedProducts/Elevation/13/TIFF/historical/x/readme.txt</Key><Size>1</Size></Contents>"
    box = LD.cell_bbox("n48w087")
    pin_box = (box[0] + 0.1, box[1] + 0.1, box[2] - 0.1, box[3] - 0.1)   # exactly one cell: n48w087 (all lake)
    pv = []
    _rev = LD.REVIEWED_ABSENT
    with tempfile.TemporaryDirectory() as td2:
        for fetch, reviewed in ((lambda u: lst(tif("n48w087")), _rev), (lambda u: lst(tif("n48w087"), "true"), _rev),
                                (lambda u: lst(other), _rev), (lambda u: lst(""), frozenset({"n48w087"})),
                                (lambda u: lst(""), frozenset())):
            LD.REVIEWED_ABSENT = reviewed
            try:
                pp = LD.make_pin(Path(td2) / "p.json", pin_box, fetch=fetch)
                pv.append(("ok", len(pp["tiles"]), pp["absent"]))
            except LD.Fail:
                pv.append("fail")
            finally:
                LD.REVIEWED_ABSENT = _rev
        pf = Path(td2) / "absent.json"
        pf.write_text(json.dumps({**pin, "tiles": [t for t in pin["tiles"] if t["id"] != "n48w087"],
                                  "absent": ["n48w087"]}), encoding="utf-8")
        try:
            LD.load_pin(pf)
            unreviewed_load = "ok"
        except LD.Fail:
            unreviewed_load = "fail"
        try:
            LD.make_pin(Path(td2) / "q.json", LD.cell_bbox("n47w090"), fetch=lambda u: lst(""))
            land_absent = "ok"
        except LD.Fail:
            land_absent = "fail"
    in_lake = [pt for pt in LD.LAND_POINTS if any(LD.in_poly(pt[0], pt[1], poly) for poly in LD.LAKES.values())]
    check(not in_lake and (-85.96, 47.73) in LD.LAND_POINTS and unreviewed_load == "fail" and pv[4] == "fail"
          and set(pin["absent"]) <= LD.REVIEWED_ABSENT,
          "LY3b: no island or shore point in LAND_POINTS (Michipicoten, Manitou, Keweenaw, Apostles, Door ...) lies in an "
          "open-lake polygon (superior-east stops at -85.99), and a cell is pinned absent only once it is in "
          f"REVIEWED_ABSENT (checked by hand, docs/layers.md): {len(in_lake)} land point(s) in a lake polygon")
    check(pv[:4] == [("ok", 1, []), "fail", "fail", ("ok", 0, ["n48w087"])] and land_absent == "fail"
          and all(LD.lake_only(a) for a in pin["absent"]) and LD.lake_only("n48w087")
          and not any(LD.lake_only(c) for c in ("n47w090", "n44w087", "n45w088", "n48w088")),
          "LY3 review M7: make_pin stops on a truncated listing or files with no dated tile; a cell may be absent only "
          "if it is all open lake (LAKES), and every absent cell in data/layers-dem.json is")

timed(check_ly3)


YAML11_BOOLS = {"y", "n", "yes", "no", "on", "off", "true", "false"}


def wf_scalar_issues(text):
    """Problems with YAML 1.1 booleans in one workflow's text (LY1 follow-up: a bare `off` in layers.yml's choice options
    became false, so `gh workflow run layers.yml -f what=off` got HTTP 422). Returns a list of short messages:
    - workflow_dispatch inputs: every choice option and default is a quoted string, and the default is one of the
      options; a boolean input's default is a bare true / false; any other input's bare default is no bool word;
    - anywhere outside block scalars (run: | ...): no bare y / n / yes / no / on / off value (any case), as `key: off`,
      `- off` or in a flow list `[a, off]` (true / false stay allowed: `required: true`, `cancel-in-progress: false`)."""
    out = []
    unq = lambda s: s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else None
    def split_q(s, sep):
        """Split s on sep outside single / double quotes (sep "#" = cut the comment: return [before])."""
        parts, cur, q = [], "", None
        for i, ch in enumerate(s):
            if q:
                q = None if ch == q else q
            elif ch in "\"'":
                q = ch
            elif ch == sep and (sep != "#" or i == 0 or s[i - 1] in " \t"):
                parts.append(cur)
                cur = ""
                if sep == "#":
                    return parts
                continue
            cur += ch
        return parts + [cur]

    strip_c = lambda s: split_q(s, "#")[0].strip()
    lines = text.split("\n")
    # 1. Bare yes/no/on/off values anywhere but inside block scalars.
    skip = None
    for ln in lines:
        ind = len(ln) - len(ln.lstrip(" "))
        if skip is not None:
            if not ln.strip() or ind > skip:
                continue
            skip = None
        body = strip_c(ln)
        if re.search(r"(?:^|:|-)\s*[|>](?:[+-]?\d?|\d[+-])$", body) and not body.lstrip().startswith("#"):
            skip = ind + len(re.match(r"(?:-\s+)*", ln.lstrip(" ")).group(0))  # the key's column ("- run: |")
        m = re.match(r"^\s*(?:-\s+)?(?:[\w.-]+:\s+)?(.+)$", body)
        if not m or body.lstrip().startswith("#"):
            continue
        val = m.group(1)
        vals = [v.strip() for v in split_q(val[1:-1], ",")] if val.startswith("[") and val.endswith("]") else [val]
        for v in vals:
            if v.lower() in YAML11_BOOLS - {"true", "false"}:
                out.append(f"bare YAML 1.1 boolean {v!r} (quote it): {body.strip()}")
    # 2. workflow_dispatch inputs.
    wd = re.search(r"^  workflow_dispatch:[ \t]*(?:#.*)?\n(?:\s*\n)*    inputs:[ \t]*(?:#.*)?\n((?:(?:      .*)?\n)*)",
                   text + "\n", re.M)
    if not wd:
        return out
    for name, blk in re.findall(r"^      ([\w-]+):[ \t]*(?:#.*)?\n((?:(?:        .*)?\n)*)", wd.group(1), re.M):
        typ = re.search(r"^        type: (.*)$", blk, re.M)
        typ = strip_c(typ.group(1)) if typ else "string"
        typ = unq(typ) if unq(typ) is not None else typ
        dm = re.search(r"^        default: (.*)$", blk, re.M)
        dflt = strip_c(dm.group(1)) if dm else None
        if typ == "choice":
            fl = re.search(r"^        options: \[(.*)\]$", "\n".join("        " + strip_c(x) if x.startswith("        options:") else x
                                                              for x in blk.split("\n")), re.M)
            opts = ([o.strip() for o in split_q(fl.group(1), ",")] if fl
                    else [strip_c(o) for o in re.findall(r"^          - (.*)$", blk, re.M)])
            if not opts:
                out.append(f"input {name}: choice with no options")
            for o in opts:
                if unq(o) is None or not unq(o):
                    out.append(f"input {name}: choice option {o} is not a quoted string")
            if dflt is not None:
                if unq(dflt) is None:
                    out.append(f"input {name}: choice default {dflt} is not a quoted string")
                elif unq(dflt) not in [unq(o) for o in opts]:
                    out.append(f"input {name}: choice default {dflt} is not one of the options")
        elif typ == "boolean":
            if dflt is not None and dflt not in ("true", "false"):
                out.append(f"input {name}: boolean default {dflt} should be bare true / false")
        elif dflt is not None and dflt.lower() in YAML11_BOOLS:
            out.append(f"input {name}: default {dflt} is a YAML 1.1 boolean (quote it)")
    return out


def check_dispatch_quotes():
    """LY1 follow-up: workflow_dispatch choice options / defaults are quoted strings, and no workflow has a bare YAML 1.1
    boolean word as a value (wf_scalar_issues). Fixtures first (the old layers.yml line must fail), then every workflow."""
    bad = ('on:\n  workflow_dispatch:\n    inputs:\n      what:\n        type: choice\n        options: [dem, naip, off]\n'
           '        default: dem\n      x:\n        type: string\n        default: off\n      b:\n        type: boolean\n'
           '        default: "false"\n      r:\n        type: choice\n        default: "c"\n        options:\n'
           '          - "a"\n          - On\njobs:\n  j:\n    steps:\n      - run: |\n          echo off\n          x=no\n'
           '        if: yes\n')
    got = wf_scalar_issues(bad)
    want = ["option dem is not", "option off is not", "default dem is not", "input x: default off",
            "boolean default \"false\"", "option On is not", "default \"c\" is not one", "'off' (quote it): options",
            "'On' (quote it)", "'yes' (quote it): if: yes"]
    check(all(any(w in g for g in got) for w in want) and not any("echo off" in g or "x=no" in g for g in got),
          f"LY1: wf_scalar_issues catches bare/unquoted choice options, defaults and bool words (run: blocks skipped), got {got}")
    good = ('on:\n  workflow_dispatch:\n    inputs:\n      what:\n        type: choice\n'
            '        options: ["dem", "naip", "off"]   # note: off\n        default: "dem"\n      b:\n        type: boolean\n'
            '        default: false\n      r:\n        type: choice\n        default: \'a\'\n        options:\n'
            '          - \'a\'\n          - "on"\njobs:\n  j:\n    steps:\n      - run: >-\n          echo off\n'
            '      - with:\n          persist-credentials: false\n      - run: |2-\n          no\n')
    check(wf_scalar_issues(good) == [], f"LY1: wf_scalar_issues passes quoted options, got {wf_scalar_issues(good)}")
    # Layout variants: a comment after workflow_dispatch:, a quoted type, a comment with ] after a flow list, quoted
    # options with a comma or " #" inside.
    odd = ('on:\n  workflow_dispatch:   # manual\n    inputs:\n      a:\n        type: "choice"\n        options: [x, "y"]\n'
           '      b:\n        type: choice\n        options: ["p,q", "r #1"]  # see [docs]\n        default: "r #1"\n')
    got = wf_scalar_issues(odd)
    check(len(got) == 1 and "input a: choice option x is not" in got[0],
          f"LY1: wf_scalar_issues reads comments, a quoted type and quoted commas / hashes right, got {got}")
    ly = (ROOT / ".github" / "workflows" / "layers.yml").read_text(encoding="utf-8")
    check(re.search(r'^        options: \["dem", "naip", "off"\]', ly, re.M),
          "LY1: layers.yml offers what=off as the string \"off\" (a bare off is false: gh workflow run -f what=off got 422)")
    for f in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        iss = wf_scalar_issues(f.read_text(encoding="utf-8"))
        check(not iss, f"{f.name}: quote workflow_dispatch choice options / defaults and YAML 1.1 bool words: {iss}")


timed(check_dispatch_quotes)


def check_in2():
    """IN2 (card; privacy review 2026-12-05 + PR 100 re-check, binding): the CWD sampling / carcass-disposal station
    layer. Only the allowlisted DNR fields are requested (never outFields=*, never contact, phone, street or ZIP), PUBLIC
    only; phone numbers (any separators, split groups, +country, fullwidth digits) and emails (also fullwidth @, "[at]",
    "at .. dot") are scrubbed, dates and times kept; the guard (cwd_left / cwd_bad, independent of the scrub) refuses
    what's left; by-appointment stations have no name or hours and a ~1 km point; the DNR station number never reaches
    the output or the log; dropped stations are counted by reason; an empty PUBLIC list is off season only if the layer
    is empty; the layer is at most 7 days old (build, restore, S3 scrub, page) and never stops the run. Behavioural
    tests of guard(), restore(), finish(), scrub_manifest() / check_local() and the page. Synthetic stations only."""
    import inspect, urllib.parse
    allow = {"REGISTRATION_STATION_NO", "STATION_NAME", "STATION_CITY", "HOURS_DESC", "STATION_TYPE_CODE",
             "CWD_REG_TYPE_CODE", "STATION_STATUS_CODE", "DEER_DONATE_FLAG", "LAST_UPDATE_DATE"}
    md = (ROOT / "tools" / "map_data.py").read_text(encoding="utf-8")
    check(set(map_data.CWD_FIELDS) <= allow and not re.search(r"CONTACT|PHONE|STREET|ZIP", " ".join(map_data.CWD_FIELDS))
          and map_data.CWD_WHERE == "STATION_STATUS_CODE='PUBLIC'" and "outFields=*" not in md
          and not re.search(r"""["']outFields["']\s*:\s*["']\*""", md),
          "IN2: map_data.py requests only the allowlisted CWD fields (never contact, phone, street, ZIP or outFields=*), PUBLIC only")
    # The real query string, with the network faked.
    urls, saved = [], map_data.cwd_get

    def fake_get(u, deadline):
        urls.append(u)
        if u.endswith("?f=json"):
            return b'{"objectIdField":"OBJECTID","maxRecordCount":1000}'
        return json.dumps({"type": "FeatureCollection", "features": feats}).encode()
    P = lambda **k: dict({"STATION_STATUS_CODE": "PUBLIC", "CWD_REG_TYPE_CODE": "CWD_TEST_ONLY",
                          "STATION_TYPE_CODE": "SELF_SERVICE", "REGISTRATION_STATION_NO": "ST9001"}, **k)
    pt = lambda x=-89.5, y=44.5: {"type": "Point", "coordinates": [x, y]}
    feats = [
        {"properties": P(STATION_NAME="Zulu Kiosk", STATION_CITY="Alphaville",
                         HOURS_DESC="24/7. Questions: call (715) 555-0142 or 715.555.0143, 1-800-555-0199, 5550144, "
                                    "zulu.q@example.com"), "geometry": pt()},
        {"properties": P(STATION_TYPE_CODE="BY_APPT", STATION_NAME="Yankee Taxidermy", HOURS_DESC="Call Yankee 555 0145",
                         REGISTRATION_STATION_NO="ST9002", STATION_CITY="Bravotown"), "geometry": pt(-90.123456, 45.987654)},
        {"properties": P(STATION_TYPE_CODE="DUMPSTER", CWD_REG_TYPE_CODE="NON_DEER", STATION_NAME="Xray Dumpster",
                         HOURS_DESC="Nov 21-29, 8:00am-4:30pm", DEER_DONATE_FLAG="N", REGISTRATION_STATION_NO="ST9003"),
         "geometry": pt(-88, 43)},
        {"properties": P(STATION_TYPE_CODE="STAFFED", DEER_DONATE_FLAG="Y", REGISTRATION_STATION_NO="ST9004",
                         STATION_NAME="Whiskey Meats"), "geometry": pt(-91, 46)},
        {"properties": P(STATION_STATUS_CODE="PRIVATE", STATION_NAME="Victor Hidden"), "geometry": pt()},
        {"properties": P(STATION_TYPE_CODE="HOME", STATION_NAME="Uniform Unknown"), "geometry": pt()},
        {"properties": P(CWD_REG_TYPE_CODE="OTHER", STATION_NAME="Tango Unknown"), "geometry": pt()},
        {"properties": P(STATION_NAME="Sierra Outside"), "geometry": pt(-80, 40)},
        {"properties": P(STATION_NAME="Romeo Hidden", REGISTRATION_STATION_NO="ST9009"), "geometry": pt()},
        {"properties": P(STATION_NAME="Papa Hidden", REGISTRATION_STATION_NO=9010.0), "geometry": pt()},
        {"properties": P(STATION_NAME="Quebec NoPoint"), "geometry": None},
    ]
    today = dt.date(2026, 12, 5)
    log = io.StringIO()
    st0 = {}
    try:
        map_data.cwd_get = fake_get
        with contextlib.redirect_stdout(log):
            e = _CWD_LAYER(live=lambda: None, today=today, env={"CWD_HIDE": "ST9009, 9010 ST0000"}, st=st0)
    finally:
        map_data.cwd_get = saved
    qs = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query) for u in urls if "/query?" in u]
    check(len(qs) == 1 and qs[0].get("outFields") == [",".join(map_data.CWD_FIELDS)]
          and qs[0].get("where") == ["STATION_STATUS_CODE='PUBLIC'"] and all(u.startswith(map_data.CWD_URL) for u in urls)
          and not re.search(r"CONTACT|PHONE|STREET|ZIP|outFields=%2A|outFields=\*", " ".join(urls)),
          f"IN2: the CWD query asks only for the allowlisted fields, PUBLIC only: {[u[-200:] for u in urls]}")
    sts = (e or {}).get("s") or []
    blob = json.dumps(e)
    check(e is not None and e["asof"] == "2026-12-05" and len(sts) == 4 and set(e) == {"v", "asof", "s"}
          and all(set(x) <= map_data.CWD_KEYS for x in sts) and st0.get("status") == "fresh-drops",   # 2 of 11 unknown codes
          f"IN2: cwd_build keeps PUBLIC stations of known types in Wisconsin, off the hide list, with only t/x/y/n/c/h/don: {e}")
    check(not re.search(r"\d{7}|@|555|ST90|9010|Victor|Uniform|Tango|Sierra|Romeo|Papa|Quebec|Yankee|PRIVATE|BY_APPT|SELF_SERVICE", blob)
          and "(contact: see DNR list)" in blob,
          f"IN2: no phone, email, station number, hidden / refused station or raw code in the published list: {blob[:400]}")
    ap = [x for x in sts if x["t"] == "a"]
    check(len(ap) == 1 and "n" not in ap[0] and "h" not in ap[0] and ap[0].get("c") == "Bravotown"
          and (ap[0]["x"], ap[0]["y"]) == (-90.12, 45.99),
          f"IN2: a by-appointment station has no name and no hours (city only) and a point rounded to 2 decimals: {ap}")
    check([x.get("don") for x in sts] == [1 if x["t"] == "s" else None for x in sts],
          "IN2: venison donation only as don: 1 (Y), never a 'no'")
    check(any(x.get("h") == "Nov 21-29, 8:00am-4:30pm" for x in sts) and any(x.get("h", "").startswith("24/7.") for x in sts),
          "IN2: hours text without phone numbers stays as it is (dates and times aren't scrubbed)")
    out = log.getvalue()
    check("CWD stations: 4 published (3 sampling, 1 carcass disposal)" in out and "2 withheld" in out and "hidden" not in out
          and "::warning::map data: CWD stations dropped: 1 not PUBLIC, 1 unknown type, 1 unknown registration type, "
              "2 no point in Wisconsin" in out
          and not re.search(r"ST90|ST0000|9010|Zulu|Yankee|Xray|Whiskey|Romeo|Papa|Alphaville|Bravotown|555", out),
          f"IN2: the CWD log prints counts only, dropped stations by reason as a warning (no number, name, place or phone): {out[:600]}")
    # (g) the hide list matches station numbers however they're typed / stored.
    check(map_data.cwd_hide({"CWD_HIDE": " 9001 ,9002.0;ST9 "}) == {"9001", "9002", "ST9"}
          and map_data.cwd_station(P(REGISTRATION_STATION_NO=9001.0), pt(), map_data.cwd_hide({"CWD_HIDE": "9001"})) is None
          and map_data.cwd_station(P(REGISTRATION_STATION_NO="09001"), pt(), map_data.cwd_hide({"CWD_HIDE": "9001.0"})) is None
          and map_data.cwd_station(P(REGISTRATION_STATION_NO=9002), pt(), map_data.cwd_hide({"CWD_HIDE": "9001"})) is not None,
          "IN2: CWD_HIDE matches station numbers as text or numbers (9001, 9001.0, 09001)")
    # (a) / (b) the scrub: every phone / email shape goes, dates and times stay.
    C = map_data.CWD_CONTACT
    for t in ("715-555-0142", "(715)555-0142", "715 555 0142", "+1 715 555 0142", "555-0142", "7155550142",
              "715.555.0142 x12", "1-800-555-0199", "715\u2013555\u20130142", "715\u2011555\u20110142", "715\u2212555\u22120142",
              "715/555/0142", "715_555_0142", "715,555,0142", "715-555-01-42", "715 555 01 42", "+44 20 7946 0958",
              "011 44 20 7946 0958", "+52 55 1234 5678", "\uff17\uff11\uff15-\uff15\uff15\uff15-\uff10\uff11\uff14\uff12",
              "555 0145", "a@b.co", "Email: Some.One@Example.org.", "x @ y", "bob\uff20mail.com", "bob [at] mail dot com",
              "bob (at) mail.com", "bob at mail dot com"):
        r = map_data.cwd_text("Call " + t + " please")
        check(C in r and not map_data.cwd_left(r) and not re.search(r"\d{3}|@|\bat\b|\bdot\b", r),
              f"IN2: cwd_text scrubs {ascii(t)}: {ascii(r)}")
    check(map_data.cwd_text("Call 715-555-0142 for hours.") == "Call (contact: see DNR list) for hours.",
          "IN2: cwd_text keeps the sentence around a scrubbed number")
    for t in ("Nov 21-29 2026", "Nov 21-29 2026, 8am-4pm", "0800-1700 daily", "800-1700", "900-1600", "1100-1500",
              "1300-1600 Sa", "Nov 21 2026 1100-1500", "Nov 21 2026 - Jan 5 2027", "Dec 1 - Jan 31, 2027", "24/7",
              "11/21/2026-11/29/2026", "8:00am-4:30pm", "Mon-Fri 8-5, Sat 9-12"):
        check(map_data.cwd_text(t) == t and not map_data.cwd_left(t),
              f"IN2: cwd_text / cwd_left leave dates and times alone: {t!r} -> {map_data.cwd_text(t)!r}")
    check(len(map_data.cwd_text("word " * 200)) <= map_data.CWD_MAX_TEXT + 1, "IN2: long hours text is cut")
    ok = {"v": 1, "asof": "2026-12-05", "s": [{"t": "k", "x": -89.5, "y": 44.5, "n": "A", "c": "B", "h": "8-5"}]}
    check(map_data.cwd_bad(ok) == "", "IN2: cwd_bad passes a clean list")
    for why, s in (("7 digits", {"h": "call 7155550142"}), ("@", {"n": "a@b"}), ("fullwidth @", {"h": "a\uff20b"}),
                   ("[at]", {"h": "bob [at] x"}), ("at .. dot", {"h": "bob at x dot com"}),
                   ("en dash phone", {"h": "715\u2013555\u20130142"}), ("split groups", {"h": "715 555 01 42"}),
                   ("slashes", {"h": "715/555/0142"}), ("international", {"h": "+44 20 7946 0958"}),
                   ("extra field", {"phone": "x"}), ("address", {"addr": "1 Main"}), ("appt name", {"t": "a", "x": -89.5}),
                   ("appt exact point", {"t": "a", "n": None, "h": None, "x": -89.512}), ("bad type", {"t": "z"}),
                   ("outside", {"x": -70.0}), ("don no", {"don": 0}), ("empty text", {"c": ""})):
        bad = json.loads(json.dumps(ok))
        bad["s"][0].update(s)
        bad["s"][0] = {k: v for k, v in bad["s"][0].items() if v is not None}
        check(map_data.cwd_bad(bad) != "", f"IN2: cwd_bad refuses a station with {why}")
    appt = {"v": 1, "asof": "2026-12-05", "s": [{"t": "a", "x": -89.51, "y": 44.5, "c": "B"}]}
    check(map_data.cwd_bad(appt) == "" and map_data.cwd_bad(dict(ok, extra=1)) and map_data.cwd_bad(dict(ok, s=[]))
          and map_data.cwd_bad(dict(ok, asof="x")),
          "IN2: cwd_bad passes a rounded by-appointment point; refuses extra top-level keys, an empty list, a bad as-of date")
    # Fail closed: a scrub miss is withheld (the guard is independent of the scrub); the last good list is kept only
    # while it's at most 7 days old; the status word tells a source failure from an unexpected error; never raises.
    def lay(fetch, live_e, day=today, total=None, live=None, env=None):
        s_ = {}
        with contextlib.redirect_stdout(io.StringIO()):
            r_ = _CWD_LAYER(live=live or (lambda: {"cwd": live_e} if live_e else None), fetch=lambda d: fetch(),
                            today=day, env=env or {}, total=total and (lambda d: total()), st=s_)
        return r_, s_.get("status")
    boom = lambda: (_ for _ in ()).throw(OSError("down"))
    bug = lambda: (_ for _ in ()).throw(KeyError("x"))
    old = lambda d: dict(ok, asof=d)
    check(lay(boom, old("2026-12-04")) == (old("2026-12-04"), "kept")
          and lay(boom, old("2026-11-30")) == (old("2026-11-30"), "kept-stale")
          and lay(boom, old("2026-11-28")) == (old("2026-11-28"), "kept-stale") and lay(boom, old("2026-11-27")) == (None, "none-failed")
          and lay(boom, old("2026-12-07"))[0] is None and lay(boom, None) == (None, "none-failed")
          and lay(boom, dict(old("2026-12-04"), s=[{"t": "k", "x": -89.5, "y": 44.5, "h": "5550142xx 1234567"}]))[0] is None
          and lay(bug, old("2026-12-04")) == (old("2026-12-04"), "kept-error") and lay(bug, None) == (None, "none-error"),
          "IN2: a failed refresh keeps the last good list only while it's at most 7 days old (and passes the rules), else "
          "no layer; source failures and unexpected errors get their own status words")
    # (f) live() raising or holding a bad list: no layer, never an exception.
    try:
        r1 = lay(boom, None, live=lambda: (_ for _ in ()).throw(RuntimeError("x")))
        r2 = lay(boom, None, live=lambda: {"cwd": {"v": 1, "asof": "2026-12-04", "s": [{"t": "k", "x": 0, "y": 0}]}})
        r3 = lay(boom, None, live=lambda: "not a manifest")
        check(r1 == r3 == (None, "none-failed") and r2 == (None, "none-error"),
              f"IN2: a broken last good list gives no layer (one our rules refuse is none-error, M3): {r1} {r2} {r3}")
    except Exception as ex:
        check(False, f"IN2: cwd_layer must never raise ({type(ex).__name__})")
    leak = [{"properties": P(STATION_NAME="Shop", HOURS_DESC="call 715\u2013555\u20130142 or 715 555 01 42"), "geometry": pt()}]
    sv = map_data._CWD_DIGITS
    try:
        map_data._CWD_DIGITS = re.compile(r"(?!x)x")   # a scrub that misses everything
        got = lay(lambda: leak, None)[0]
    finally:
        map_data._CWD_DIGITS = sv
    check(got and got["s"][0].get("h") == map_data.CWD_WITHHELD and not re.search(r"\d", json.dumps(got["s"][0].get("h"))),
          f"IN2: with the scrub off, the guard still withholds hours holding a phone number: {got}")
    check(lay(lambda: [], None, day=dt.date(2026, 6, 1), total=lambda: 0) == (None, "none-offseason")
          and lay(lambda: [], None, day=dt.date(2026, 9, 1), total=lambda: 0) == (None, "none-failed")
          and lay(lambda: [], None, day=dt.date(2027, 1, 31), total=lambda: 0) == (None, "none-failed")
          and lay(lambda: [], None, day=dt.date(2027, 2, 1), total=lambda: 0) == (None, "none-offseason")
          and lay(lambda: [], old("2026-12-04"), total=lambda: 0) == (old("2026-12-04"), "kept")
          and lay(lambda: [], old("2026-12-04"), total=lambda: 12) == (old("2026-12-04"), "kept")
          and lay(lambda: [], None, total=lambda: 12) == (None, "none-failed"),
          "IN2: an empty PUBLIC list is off season (no layer) only outside Sep 1 - Jan 31 with a PUBLIC count of 0; otherwise a failure")
    # Round 3: S80 hide list + failure -> no layer; M3 our rules refusing the list / a code ValueError / a bound -> -error;
    # over 10% unknown codes -> fresh-drops; H1 zero-width / spaced digits and "name at domain" emails.
    good = lambda n: [{"properties": P(STATION_NAME=f"S{i}"), "geometry": pt(-89.5, 44 + i / 1000)} for i in range(n)]
    check(lay(boom, old("2026-12-04"), env={"CWD_HIDE": "1"}) == (None, "none-failed")
          and lay(bug, old("2026-12-04"), env={"CWD_HIDE": "1"}) == (None, "none-error"),
          "IN2 S80: while CWD_HIDE is set, a failed DNR read drops the layer (a hide applies only to a fresh read)")
    check(lay(lambda: good(map_data.CWD_MAX_N + 1), old("2026-12-04")) == (old("2026-12-04"), "kept-error")
          and lay(lambda: (_ for _ in ()).throw(ValueError("x")), None) == (None, "none-error")
          and lay(lambda: (_ for _ in ()).throw(map_data.CwdError("bound")), old("2026-12-04")) == (old("2026-12-04"), "kept-error")
          and lay(lambda: (_ for _ in ()).throw(map_data.CwdSource("down")), None) == (None, "none-failed"),
          "IN2 M3: our rules refusing the whole list, a ValueError in our code and a hit bound count as -error, "
          "a DNR / network failure as -failed")
    unk = good(8) + [{"properties": P(STATION_TYPE_CODE="NEWCODE"), "geometry": pt()}] * 2
    far = good(8) + [{"properties": P(), "geometry": pt(-80, 40)}] * 2
    shut = good(8) + [{"properties": P(STATION_STATUS_CODE="CLOSED"), "geometry": pt()}] * 2
    check(lay(lambda: unk, None)[1] == "fresh-drops" and lay(lambda: good(9) + unk[-1:], None)[1] == "fresh"
          and lay(lambda: far, None)[1] == "fresh-drops" and lay(lambda: shut, None)[1] == "fresh-drops",
          "IN2 M3/M4: more than 10% of stations dropped (unknown code, no point, not PUBLIC) -> fresh-drops (published, alert)")
    zw = "\u200b\u200b\u200b"
    for t in (zw.join("6085551234"), "608\u00ad555\u20601234", "6 - 0 - 8 - 5 - 5 - 5 - 1 - 2 - 3 - 4",
              "6 / 0 / 8 / 5 / 5 / 5 / 1 / 2 / 3 / 4", "6 . 0 . 8 . 5 . 5 . 5 . 1 . 2 . 3 . 4", "email bob at gmail.com",
              "jsmith at wi.rr.com", "jsmith at charter.net"):
        sta = map_data.cwd_station(P(HOURS_DESC="Call " + t), pt(), frozenset(), {})
        h = (sta or {}).get("h", "")
        check(not re.search(r"\d|gmail|rr\.com|charter|jsmith|bob", h) and map_data.cwd_bad({"v": 1, "asof": "2026-12-05", "s": [sta]}) == ""
              and map_data.cwd_left(t), f"IN2 H1: {ascii(t)} is scrubbed or withheld, and the guard flags it raw: {ascii(h)}")
    # S79 + round 3: the CWD read is bounded (tries, per-try timeout, total budget even mid-body, pages, bytes); only
    # network / HTTP errors are a source failure; a redirect off dnrmaps.wi.gov is refused (S87).
    import urllib.error
    calls, so = [], (map_data.cwd_get, map_data._cwd_clock, map_data._cwd_open, map_data._sleep)
    clk = [0.0]

    class _R:   # a response body: endless (byte cap) or a 1-byte-per-second drip (fake clock)
        def __init__(self, drip=False): self.drip = drip
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read1(self, k):
            if self.drip:
                clk[0] += 1.0
                return b"x"
            return b"x" * k
    def got(url, deadline):
        try:
            map_data.cwd_get(url, deadline)
            return "read"
        except map_data.CwdError:
            return "error"
        except map_data.CwdSource:
            return "source"
    try:
        map_data._sleep = lambda s_: None
        full = json.dumps({"features": [{"properties": {}}] * 1000, "exceededTransferLimit": True}).encode()
        map_data.cwd_get = lambda u, d: calls.append(u) or (b'{"maxRecordCount":1000}' if u.endswith("?f=json") else full)
        try:
            map_data.cwd_fetch(1e18)
            pg = "no stop"
        except map_data.CwdError:
            pg = len(calls)
        map_data.cwd_get = so[0]
        map_data._cwd_clock = lambda: clk[0]
        tos = []
        map_data._cwd_open = lambda req, timeout: tos.append(timeout) or (_ for _ in ()).throw(urllib.error.URLError("down"))
        tr = tos if got("https://x.test/q", 1000.0) == "source" else "no fail"
        late = got("https://x.test/q", 0.5)
        map_data._cwd_open = lambda req, timeout: _R()
        big = got("https://x.test/q", 1000.0)
        map_data._cwd_open = lambda req, timeout: _R(drip=True)
        clk[0] = 0.0
        drip = (got("https://x.test/q", 5.0), clk[0])
        clk[0] = 0.0
        kinds = []
        for ex in (TimeoutError("t"), OSError("o"), urllib.error.HTTPError("u", 503, "x", {}, None), KeyError("k"), ValueError("v")):
            map_data._cwd_open = lambda req, timeout, ex=ex: (_ for _ in ()).throw(ex)
            kinds.append(got("https://x.test/q", 1000.0))
        try:
            map_data._CwdRedirect().redirect_request(None, None, 302, "", {}, "https://evil.test/x")
            redir = "followed"
        except map_data.CwdError:
            redir = "refused"
    finally:
        map_data.cwd_get, map_data._cwd_clock, map_data._cwd_open, map_data._sleep = so
    check(pg == 1 + math.ceil(map_data.CWD_MAX_N / 1000) + 1 and tr == [30, 30] and late == "error" and big == "error"
          and drip[0] == "error" and drip[1] <= 6 and kinds == ["source", "source", "source", "error", "error"]
          and redir == "refused" and map_data.CWD_TRIES == 2 and map_data.CWD_TIMEOUT == 30 and map_data.CWD_BUDGET <= 180,
          f"IN2 S79: the CWD read stops at the page cap ({pg}), 2 tries of 30 s ({tr}), the budget before ({late}) and "
          f"during a slow body ({drip}), the byte cap ({big}); network errors are source, others error ({kinds}); "
          f"an off-host redirect is refused ({redir})")
    # Round 3 H2: fail closed on domain endings and at-forms; ordinary "at <place>.<word>" stays.
    for t in ("Drop-off at Mt.Horeb", "Kiosk at Ft.McCoy", "at St.Croix Falls", "at Kwik.Trip"):
        check(map_data.cwd_text(t) == t and not map_data.cwd_left(t), f"IN2: {t!r} stays as it is")
    for t in ("Call us", "bob (a) mail", "bob 'at' mail", "jsmith wi rr com", "info at the desk", "bob at mail.biz",
              "x at y dot org"):
        sta = map_data.cwd_station(P(HOURS_DESC=t), pt(), frozenset(), {})
        check(map_data.cwd_left(t) and (sta or {}).get("h") in (map_data.CWD_WITHHELD, map_data.CWD_CONTACT),
              f"IN2: {t!r} is withheld (fail closed): {(sta or {}).get('h')!r}")
    # IN2c: hours that name a contact person are withheld (fail closed, the same path as a phone number or email);
    # ordinary "call ahead" hours stay; the guard refuses a list that still has one.
    for t in ("Text/call Jim", "Text / Call JIM", "contact Sue", "Contact: Sue Smith", "ask for Bob", "Ask for Bob at the desk",
              "Open 24/7. Call Jim's cell", "CALL JIM FOR HOURS", "reach Tom", "Phone Al after 5", "Call 715-555-0142 (Jim)",
              "Text 715.555.0142 - Jim", "Call (Jim)", 'Call "Jim"', "call; Jim", "Call \u00c9mile", "Call (Jim) 715-555-0142",
              "Call J. Smith 608-555-0142", "Contact J Smith", "Ask Jim", "see Jim", "talk to Jim", "Jim 715-555-0142",
              "Call 715-555-0142 or Jim", "Jim at 715-555-0142", "Call the owner Jim", "Call ahead, Jim", "Mgr: Jim",
              "Owner Jim Smith 24/7", "Questions: Jim or Sue", "Call\u200bJim", "call jim", "ask for bob",
              "Notify Jim Smith at 715-555-0142", "please notify Jim Smith (call/text 715-555-0142)", "Sponsored by Jim Smith"):
        sta = map_data.cwd_station(P(HOURS_DESC=t), pt(), frozenset(), {})
        check(map_data.cwd_person(t) and (sta or {}).get("h") == map_data.CWD_WITHHELD,
              f"IN2c: {t!r} names a contact person and is withheld: {(sta or {}).get('h')!r}")
    for t in ("Call ahead", "Mon-Fri 8-5, call ahead", "Call (contact: see DNR list) for hours.", "Contact the station first",
              "Text or call (contact: see DNR list)", "Recall: open daily", "24/7", "Call Mon-Fri 8-4", "Call M-F",
              "Call between 8 and 5", "Call upon arrival", "Contact county office", "Call 608-555-0142 for hours",
              "Questions? 608-555-0142", "See sign at gate", "Call: 608-555-0142", "Mon-Fri 8-4:30", "Self-serve kiosk 24/7",
              "Staffed Saturdays 8-noon", "Notify DNR staff", "Please notify the station", "Open daily. Call ahead.",
              "Nov 21-29, 8:00am-4:30pm", "see the DNR's station list", "(contact: see DNR list)"):
        check(not map_data.cwd_person(t), f"IN2c: {t!r} stays (allowlist)")
    check(map_data.cwd_bad({"v": 1, "asof": "2026-12-05", "s": [{"t": "k", "x": -89.5, "y": 44.5, "h": "Text/call Jim"}]})
          == "a contact person is named in a station's hours", "IN2c: cwd_bad refuses hours that name a contact person")
    # IN2c: city names in title case when the DNR sends them all in capitals; the as-of date is Wisconsin's.
    for raw, want in (("ST. CROIX FALLS", "St. Croix Falls"), ("MCFARLAND", "McFarland"), ("LAC DU FLAMBEAU", "Lac du Flambeau"),
                      ("FOND DU LAC", "Fond du Lac"), ("eau claire", "Eau Claire"), ("De Pere", "De Pere"),
                      ("LAND O'LAKES", "Land O'Lakes"), ("ST.CROIX FALLS", "St.Croix Falls")):
        sta = map_data.cwd_station(P(STATION_CITY=raw), pt(), frozenset(), {})
        check((sta or {}).get("c") == want, f"IN2c: city {raw!r} reads {want!r}: {(sta or {}).get('c')!r}")
    _d0, _d1 = dt.date(2026, 12, 10), dt.date(2026, 12, 14)
    check(map_data.cwd_fresh(old("2026-12-11"), _d0) and not map_data.cwd_fresh(old("2026-12-12"), _d0)
          and not map_data.cwd_fresh(old("2026-12-15"), _d1) and map_data.cwd_fresh(old("2026-12-14"), _d1)
          and map_data.cwd_why(old("2026-11-01"), _d1) == "too old" and map_data.cwd_why(old("2026-12-15"), _d1) == "dated in the future"
          and map_data.cwd_why({"v": 1, "asof": "2026-12-14", "s": [{"t": "k", "x": -89.5, "y": 44.5, "h": "Call Jim"}]}, _d1)
          == "refused by our rules (a contact person is named in a station's hours; 1 stations)",
          "IN2c M2/M3: a day-ahead as-of is kept only up to 2026-12-13; cwd_why tells too old, future and refused-by-rules apart")
    # M3: a kept list our rules refuse is an error (none-error), not a DNR failure.
    _st3 = {}
    def _boom(deadline):
        raise map_data.CwdSource("x")
    with contextlib.redirect_stdout(io.StringIO()):
        _r3 = map_data.cwd_layer(live=lambda: {"cwd": {"v": 1, "asof": "2026-12-14", "s": [{"t": "k", "x": -89.5, "y": 44.5, "h": "Call Jim"}]}},
                                 fetch=_boom, today=_d1, env={}, st=_st3)
    check(_r3 is None and _st3.get("status") == "none-error", f"IN2c M3: a kept list our rules refuse -> none-error: {_st3}")
    # The station's own name / city words are allowed in its hours.
    _own = map_data.cwd_station(P(STATION_NAME="Hendricks Hardware", STATION_CITY="MARSHALL", HOURS_DESC="Hendricks Hardware hours, Marshall"),
                                pt(), frozenset(), {})
    check((_own or {}).get("h") == "Hendricks Hardware hours, Marshall", f"IN2c: a station's own name / city words stay in its hours: {_own}")
    _ct = inspect.getsource(map_data.cwd_today)
    check('ZoneInfo("America/Chicago")' in _ct and "date.today()" not in _ct,
          "IN2c: the CWD as-of date is the run's date in America/Chicago, not the runner's UTC date")
    # (c) behavioural: guard() on a manifest with a clean / a leaking list.
    def man_dir(cwd):
        d = Path(_tf.mkdtemp())
        m = {"version": 2, "built": "x", "base": None, "overlays": None, "own": None, "low": None, "counties": [], "files": {}}
        if cwd is not None:
            m["cwd"] = cwd
        (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        return d
    leaky = {"v": 1, "asof": "2026-12-05", "s": [{"t": "k", "x": -89.5, "y": 44.5, "h": "7155550142"}]}
    try:
        map_data.guard(man_dir(ok), False)
        g_ok = True
    except map_data.Fail:
        g_ok = False
    try:
        map_data.guard(man_dir(leaky), False)
        g_bad = False
    except map_data.Fail as ex:
        g_bad = "CWD" in str(ex) and "715" not in str(ex)
    check(g_ok and g_bad, "IN2: guard() passes a clean CWD list and refuses one with a phone number (without quoting it)")
    # (e) the S3 side: check_local() runs the same guard; scrub_manifest() keeps a fresh list, drops a stale one.
    import mapdata_s3
    try:
        mapdata_s3.check_local(man_dir(ok), False)
        s3_ok = True
    except Exception:
        s3_ok = False
    try:
        mapdata_s3.check_local(man_dir(leaky), False)
        s3_bad = False
    except mapdata_s3.Fail:
        s3_bad = True
    td = map_data.cwd_today
    try:
        map_data.cwd_today = lambda: today
        keep_m = mapdata_s3.scrub_manifest({"counties": [], "files": {}, "cwd": old("2026-12-01")})[0]
        drop_m = mapdata_s3.scrub_manifest({"counties": [], "files": {}, "cwd": old("2026-11-20")})[0]
        bad_m = mapdata_s3.scrub_manifest({"counties": [], "files": {}, "cwd": leaky})[0]
    finally:
        map_data.cwd_today = td
    check(s3_ok and s3_bad and keep_m.get("cwd") == old("2026-12-01") and "cwd" not in drop_m and "cwd" not in bad_m,
          "IN2: the S3 publish checks the CWD list (check_local -> guard); the names-off scrub drops a stale or refused list")
    # (c) restore(): a fresh DNR read fails; the deployed list stays at 3 days old, goes at 8 (today controlled).
    site = _fake_site()
    lm = json.loads(site["L/manifest.json"])
    saved_s = (map_data.cwd_once, map_data.cwd_get, map_data.cwd_today, os.environ.pop("GITHUB_OUTPUT", None))
    res = {}
    try:
        map_data.cwd_once = _CWD_ONCE
        map_data.cwd_get = lambda u, d: (_ for _ in ()).throw(map_data.CwdSource("no network in checks"))
        map_data.cwd_today = lambda: today
        for age, asof in (("3", "2026-12-02"), ("8", "2026-11-27")):
            map_data._CWD_RUN.clear()
            s2 = dict(site)
            s2["L/manifest.json"] = json.dumps(dict(lm, cwd=old(asof))).encode()
            d = Path(_tf.mkdtemp()) / "data"
            with contextlib.redirect_stdout(io.StringIO()):
                map_data.restore("L/", d, "", fetch=lambda u, s2=s2: (s2[u], {}))
            res[age] = json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("cwd")
    finally:
        map_data.cwd_once, map_data.cwd_get, map_data.cwd_today = saved_s[:3]
        if saved_s[3] is not None:
            os.environ["GITHUB_OUTPUT"] = saved_s[3]
        map_data._CWD_RUN.clear()
    check(res.get("3") == old("2026-12-02") and res.get("8") is None,
          f"IN2: a whole restore keeps the deployed CWD list while it's at most 7 days old and drops an older one: {res}")
    # (c) finish() writes the run's list into the manifest (through cwd_once).
    saved_f = (map_data.cwd_once, map_data.cwd_layer)
    try:
        map_data.cwd_once, map_data.cwd_layer = _CWD_ONCE, (lambda **k: dict(ok))
        map_data._CWD_RUN.clear()
        fb = _fake_build(_s([]), False, _fake_site())
    finally:
        map_data.cwd_once, map_data.cwd_layer = saved_f
        map_data._CWD_RUN.clear()
    check(fb[2].get("cwd") == ok and "cwd_status=" in fb[0], f"IN2: finish() writes the CWD list and cwd_status: {fb[0]} {fb[2].get('cwd')}")
    # The workflows: CWD_HIDE only as a secret into the assemble step; cwd_status reaches map-alert.
    mj_a = mj["assemble"]
    check("CWD_HIDE: ${{ secrets.CWD_HIDE }}" in mj_a and "vars.CWD_HIDE" not in map_yml + pages_yml
          and "cwd_status: ${{ steps.map.outputs.cwd_status }}" in mj_a and "CWD_HIDE" not in mj["county"]
          and "CWD: ${{ needs.map.outputs.cwd_status }}" in pj["map-alert"] and "none-failed)" in pj["map-alert"],
          "IN2: CWD_HIDE only as a secret in the assemble step; cwd_status goes to map-alert, which reports none-failed / errors")
    # The page: wording, links, the 7-day limit, no 'official' / 'open now', nearest worked out on the device.
    end = "CWD sampling info</a></p>`}"
    a, b = mp_src.index("const CWD_DAYS=7"), mp_src.index(end)
    blk = mp_src[a:b + len(end)]
    check("From the DNR’s list as of ${cwdAsof()}. Sites open, close and move during the season: check before you go." in blk
          and '<a href="https://apps.dnr.wi.gov/cwd/RegStation/Search" target="_blank" rel="noopener">DNR station list</a>' in blk
          and '<a href="https://dnr.wisconsin.gov/topic/WildlifeHabitat/registersample.html" target="_blank" rel="noopener">CWD sampling info</a>' in blk
          and not re.search(r"official|open now|fetch\(|countEv|sendBeacon|XMLHttpRequest", blk, re.I)
          and "Contact details are on the DNR’s station list." in blk and "CWD=cwdOf(MAN)" in mp_src
          and "LAYERS.filter(l=>l.key!=='cwd'||CWD)" in mp_src,
          "IN2: the CWD card's as-of line and DNR links, no 'official' / 'open now', nothing sent from the CWD code; "
          "the toggle only with a list")
    # IN2c: "Show it on the map" attaches its moveend handler before easeTo (Reduce Motion jumps and fires moveend inside
    # easeTo); the CWD toggle redraws an open panel's CWD section; at night the sampling dots read apart from MFL dots.
    _sh = re.search(r"if\(cq&&map\)\{(.*?)\}\n", mp_src, re.S)
    check(bool(_sh) and "countEv('cwd-show'" in _sh.group(1) and "if(map.isMoving())map.once('moveend',go);else go()" in _sh.group(1)
          and _sh.group(1).index("map.easeTo(") < _sh.group(1).index("map.isMoving()")
          and '<div id="cwdbox">`+cwdHtml(lat,lng)+\'</div>\'' in mp_src
          and "if(k==='cwd'&&lastShow&&$('cwdbox'))$('cwdbox').innerHTML=cwdHtml(lastShow[0],lastShow[1]);" in mp_src,
          "IN2c: Show it on the map shows at once when easeTo jumped (Reduce Motion), else on its own moveend; the CWD toggle redraws an open panel")
    if _co:
        _nc = dict(re.findall(r"(\w+):'(#[0-9a-fA-F]{6})'", _co.group(2)))
        _d = lambda a, b: sum(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) for i in (1, 3, 5))
        check("cwd" in _nc and "mfl" in _nc and _d(_nc["cwd"], _nc["mfl"]) >= 150,
              f"IN2c: at night the CWD dot color ({_nc.get('cwd')}) is clearly apart from the MFL dots ({_nc.get('mfl')})")
    if not node:
        return
    js = ("const off=new Set();let map=null,MAN=null,toggles=0;const drawToggles=()=>{toggles++};const ev={};"
          "const document={hidden:false,addEventListener:(k,f)=>{ev[k]=f}},window={addEventListener:(k,f)=>{ev[k]=f}};"
          "const esc=s=>String(s).replace(/[&<>\"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'})[c]);\n"
          "const card=(t,l)=>`<div class=\"lc\"><p><b>${t}</b></p>${l.filter(Boolean).map(x=>`<p class=\"sub\">${x}</p>`).join('')}</div>`;\n"
          + blk + r"""
const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};
const iso=d=>{const x=new Date();x.setDate(x.getDate()-d);return x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0')};
const S=[{t:'k',x:-89.5,y:44.5,n:'<b>Kiosk</b>',c:'Town',h:'8-5'},{t:'a',x:-89.4,y:44.5,n:'Leak',h:'Leak',c:'Appt'},{t:'d',x:-89.0,y:44.0,n:'Dump'},{t:'q',x:-89,y:44}];
t('7 days ok',cwdOf({cwd:{v:1,asof:iso(7),s:S}}));t('8 days no',cwdOf({cwd:{v:1,asof:iso(8),s:S}})===null);
t('future no',cwdOf({cwd:{v:1,asof:iso(-3),s:S}})===null);t('bad',cwdOf({cwd:{v:2,asof:iso(0),s:S}})===null&&cwdOf({})===null&&cwdOf(null)===null);
MAN={cwd:{v:1,asof:iso(0),s:S}};CWD=cwdOf(MAN);
t('unknown type dropped, appt has no name or hours',CWD.s.length===3&&CWD.s[1].n===''&&CWD.s[1].h==='');
const h=cwdHtml(44.6,-89.5);
t('nearest sampling + disposal',h.includes('Nearest CWD sampling station')&&h.includes('Nearest deer carcass disposal')&&h.includes('data-cwd="0"')&&h.includes('data-cwd="2"'));
t('escaped',!h.includes('<b>Kiosk</b>')&&h.includes('&lt;b&gt;Kiosk&lt;/b&gt;, Town'));
t('distance and direction',/about 6\.9 mi south/.test(h));
t('appt label: near the city, approximate',cwdLabel(CWD.s[1])==='by appointment, near Appt'&&!cwdCard(CWD.s[1]).includes('Leak')
  &&cwdCard(CWD.s[1]).includes('Near Appt (location approximate)')&&cwdCard(CWD.s[1]).includes('Contact details'));
t('kiosk card',cwdCard(CWD.s[0]).includes('CWD sampling: self-service kiosk')&&cwdCard(CWD.s[0]).includes('Hours: 8-5'));
off.add('cwd');t('off: nothing',cwdHtml(44.6,-89.5)==='');off.delete('cwd');
// (d) a list that expires in an open tab: layer and source removed and the toggles redrawn (from focus / tab back).
const gone=[];map={project:()=>({x:0,y:0}),getLayer:id=>id==='cwd-pt',removeLayer:id=>gone.push('L:'+id),getSource:id=>id==='cwd',removeSource:id=>gone.push('S:'+id)};
const tg=toggles;ev.focus();t('fresh: focus keeps it',CWD&&!gone.length&&toggles===tg);
MAN={cwd:{v:1,asof:iso(9),s:S}};ev.visibilitychange();
t('stale: layer + source removed, toggles redrawn',CWD===null&&gone.join()==='L:cwd-pt,S:cwd'&&toggles===tg+1);
t('stale: the panel shows nothing',cwdHtml(44.6,-89.5)==='');
console.log(JSON.stringify(r));""")
    (rc, so, se), = node_many(node, [js])
    check(rc == 0 and so == "[]", f"IN2: map page CWD tests failed: {so[:500]} {se[:300]}")

timed(check_in2)


# W1 + W2 + W5 + IN6 (UX spec 2026-12-05 "Here and map link"): the Here / land map strip on the Your spot row, one locate
# for both location buttons (60 s fix reuse), the zone-line warning at max(4.7 km, GPS accuracy), landHref() and the
# land map's #lat,lon[,zoom] reader (validated, inside Wisconsin, its county never counted).
def check_w1w2():
    tp = (ROOT / "src" / "template.html").read_text(encoding="utf-8")
    check('<div class="spotacts" id="spotacts" hidden><button type="button" class="here" id="here">' in tp
          and '<a class="webonly land" id="landrow" href="map/">' in tp and '<p class="herenote" id="herenote" role="status"></p>' in tp
          and "function stripShow(){$('spotacts').hidden=first||!$('settings').hidden}" in tp
          and "$('loc').addEventListener('click',()=>locate('panel'));" in tp and "$('here').addEventListener('click',()=>locate('here'));" in tp
          and "if(fix&&Date.now()-fix.t<60000){got(fix);return}" in tp and "maximumAge:60000}" in tp and "maximumAge:600000" not in tp
          and "acc?zd*78.8<Math.max(4.7,acc/1000)" in tp and "if(near){setOpen(true);" in tp
          and "$('landrow').addEventListener('click',()=>countEv('map-link-row','Land map link row'));" in tp
          and "countEv('here-row','Here row')" in tp,
          "W2/W1/W5: the Here / land map strip (returning visitors, panel closed), one locate() with a 60 s fix, the panel "
          "opening only near a line, the zone-line warning at max(4.7 km, accuracy), and the here-row / map-link-row counts")
    _pvw = (ROOT / "src" / "privacy.html").read_text(encoding="utf-8")
    check('It is never sent anywhere. The shooting-hours page doesn’t save it (it keeps it in memory for a minute, so a second tap doesn’t ask again); only the nearest town’s name is saved with your settings. On the website, the “Land map here” link passes that spot to the land map after the “#” in its address, a part browsers never send to any server or to our visit counter. The land map clears it from the address bar, but your browser’s history may still list that address, like any page you open, and the land map remembers its last view on your device, as described under “The land map” below.' in _pvw,
          "W1/W2: privacy.html says Here / Use my location are never sent or saved and how the # link to the land map works (privacy review 2026-12-06, exact wording)")
    _wh = re.search(r"\nfunction hashView\(\)\{.*?\n  return \[lng,lat,z\]\}\n", mp_src, re.S)
    _st = mp_src[mp_src.index("async function start(){"):mp_src.index("const CSEEN=new Set();")]
    check(bool(_wh) and "{if(HASHV===undefined)HASHV=hashView();if(HASHV)view=HASHV;" in _st and "\nlet HASHV;\n" in mp_src
          and _st.index("HASHV=hashView()") < _st.index("if(view){const n=countyAt(view[1],view[0])")
          and "function picked(){locate.tok=(locate.tok||0)+1;" in tp and "if(o){hereNote('');locate.tok=(locate.tok||0)+1}" in tp
          and "if(!stale())got(fix)" in tp and "if(stale())return;" in tp,
          "IN6: map.html reads #lat,lon[,zoom] once (hashView, kept for Retry) before the opening view's county is marked as never "
          "counted; W2: a late fix is dropped after a hand pick or opening the panel")
    _lh = re.search(r"\nfunction landHref\(\)\{.*?\n  return p\?.*?\n", tp, re.S)
    check(bool(_lh), "W1: landHref() not found")
    if not node or not _wh or not _lh:
        return
    js = (r"""const r=[];const t=(c,ok)=>{if(!ok)r.push(c)};let location={hash:''};
const inLand=(lat,lon)=>lat>42.5&&lat<47&&lon>87&&lon<92.8,countyAt=()=>'';""" + _wh.group(0) + r"""
const H=h=>{location.hash=h;return JSON.stringify(hashView())};
t('lat,lon,zoom',H('#44.5,-89.5,14')==='[-89.5,44.5,14]');t('default zoom 13',H('#44.5,-89.5')==='[-89.5,44.5,13]');
t('outside WI',H('#41.9,-89.5')==='null'&&H('#44.5,-95,14')==='null'&&H('#44.5,-86.9,14')==='null');
t('zoom range',H('#44.5,-89.5,3')==='null'&&H('#44.5,-89.5,18')==='null');t('junk',H('#abc')==='null'&&H('')==='null'&&H('#44.5,-89.5,14,1')==='null');
t('east-positive lon',H('#44.5,89.5,14')==='null');
const ZONES=[{z:'A'},{z:'B'},{z:'C'},{z:'D'},{z:'E'},{z:'F'}],zoneFor=lon=>lon<88?'A':lon<89?'B':lon<90?'C':lon<91?'D':lon<92?'E':'F',
  NORTH=new Set(['Sawyer']),PLACES=[['Hayward','Sawyer',46.0130,91.4846],['Wausau','Marathon',44.9591,89.6301]];
let spotPt=null,spotExact=false,place='',zone='E',region='N';""" + _lh.group(0) + r"""
t('none',JSON.stringify(landHref())==='["map/","Open land map"]');
place='Hayward';t('town z12',JSON.stringify(landHref())==='["map/#46.0130,-91.4846,12","Land map at Hayward"]');
place='Near Hayward';t('near town',landHref()[1]==='Land map at Hayward');
spotPt=[46.1,91.5];t('town spot not exact',landHref()[1]==='Land map at Hayward');
spotExact=true;t('session spot z14',JSON.stringify(landHref())==='["map/#46.1000,-91.5000,14","Land map here"]');
spotPt=null;place='Somewhere';t('unknown place',landHref()[0]==='map/');
place='44.5000, -89.5000';t('saved coordinates',JSON.stringify(landHref())==='["map/#44.5000,-89.5000,14","Land map here"]');
console.log(JSON.stringify(r));""")
    (rc, so, se), = node_many(node, [js])
    check(rc == 0 and so == "[]", f"W1/IN6: landHref / hashView tests failed: {so[:400]} {se[:300]}")


timed(check_w1w2)


_tot = time.perf_counter() - T_START
print("check times (s): " + ", ".join(f"{k} {v:.1f}" for k, v in sorted(TIMES, key=lambda x: -x[1]))
      + f", other checks {_tot - sum(v for _, v in TIMES):.1f}; total {_tot:.1f}")
if fails:
    print(f"{len(fails)} problem(s):")
    for f in fails[:50]:
        print(" -", f)
    sys.exit(1)
print(f"all checks passed ({', '.join(years)}; estimated {', '.join(EST)}; {len(PLACES)} towns)")
