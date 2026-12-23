#!/usr/bin/env python3
"""Writes data/season-zones.json: the lines between the DNR's hunting zones (duck and goose, grouse, rabbit, and the deer
units with a longer season), so the hours page can tell which seasons apply at the hunter's spot (IN5).

    python -I tools/make_season_zones.py --fetch FOLDER     read the DNR's shapes once into FOLDER, then write the file
    python -I tools/make_season_zones.py FOLDER             write the file from what FOLDER holds

Source: the DNR's public GIS services (SRC). Stdlib only. Run it by hand when the DNR changes a zone, and each summer for the
deer units (HOLIDAY, EXTENDED: the counties colored on the DNR's yearly map); no build or workflow reads the services.
The zones share their edges exactly, so a set is kept as the lines between two different zones, each with the zone on its left and
on its right. A spot's zone is the side it is on of the nearest line. Past the end of a line at the state's border that goes wrong, so
the deer set has the border too, with the same zone on both sides (border(); it only tells the side: no spot is "near" it). With it a
spot's nearest edge is always one of its own zone's. It fails when any spot in the state farther than 200 m from a line is in the
wrong zone (verify()).
"""
import datetime, json, math, random, sys, time, urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZONES = "https://dnrmaps.wi.gov/arcgis2/rest/services/WM_SPECIES_MGMT_ZONES/WM_%s_MGMT_ZONES_WTM_Ext/MapServer/0"
SRC = {"goose": ZONES % "GOOSE", "duck": ZONES % "DUCK_COOT", "grouse": ZONES % "RUFFED_GROUSE", "rabbit": ZONES % "COTTONTAIL_RABBIT",
       "deer": "https://dnrmaps.wi.gov/arcgis/rest/services/WM_CWD/WM_DMU_MSU_DMZ_Ext/MapServer/2"}
QUERY = "/query?where=1%3D1&outFields=*&outSR=4326&geometryPrecision=6&f=geojson"
TOL = 0.00045   # simplification, in degrees of latitude (50 m)
ROUGH = .0015, .012   # the border's, within 6 km of a line and farther
GAP = 6         # km
KX = 0.71       # longitude degrees are this much shorter here
# The DNR's 2026 map "Participating Counties For The Holiday Hunt and Extended Archery Seasons" (https://dnr.wisconsin.gov/node/120196).
# Only the farmland part of a county; metro sub-units run longer everywhere, and have the holiday hunt where their county does.
SEASON = "2026-27"
EXTENDED = """Adams Brown Burnett Chippewa Crawford Dane Dodge Door Eau_Claire Fond_du_Lac Grant Green Green_Lake Jackson Jefferson Juneau
 Kewaunee La_Crosse Lafayette Manitowoc Marquette Milwaukee Monroe Oconto Outagamie Ozaukee Pierce Polk Portage Richland Sauk Shawano
 Sheboygan St_Croix Vernon Walworth Washburn Washington Waukesha Waushara Winnebago Wood""".replace("_", "\0").split()
EXTENDED = {n.replace("\0", " ") for n in EXTENDED}
HOLIDAY = EXTENDED | {"Barron", "Columbia", "Dunn", "Rock", "Trempealeau", "Waupaca"}


# Spots check_in5 always tries, with their deer unit's code, each once in the wrong zone while a line was followed past its end at the state's border: Hudson's river
# front, Peshtigo Point, west of the Superior metro, Green Island.
SPOTS = {(-92.757, 44.975): "hxm:Hudson", (-87.65, 44.976): "", (-92.27, 46.64): "", (-87.4975, 45.06): "hx"}


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in SRC.items():
        with urllib.request.urlopen(url + QUERY, timeout=180) as r:
            body = r.read()
        assert json.loads(body).get("features"), f"{name}: no shapes in the answer"
        (folder / f"{name}.geojson").write_bytes(body)
        time.sleep(1.5)


def label(name, p):
    """The zone's code on the page. Deer: h = holiday hunt, x = longer archery season, m:<name> = metro sub-unit."""
    if name == "deer":
        unit, metro = p["DEER_MGMT_UNIT_ID"].strip(), (p["METRO_SUBUNIT_NAME"] or "").strip()
        farm = "Farmland" in p["DEER_MANAGEMENT_ZONE"]
        return ("h" if farm and unit in HOLIDAY else "") + ("x" if metro or farm and unit in EXTENDED else "") + (f"m:{metro}" if metro else "")
    return {"Northern Zone": "N", "Southern Zone": "S", "South Zone": "S", "Mississippi River Zone": "M", "Zone A": "A", "Zone B": "B"}.get(p["ZONE"], "O")


def shapes(folder, name):
    out = defaultdict(list)
    for f in json.loads((folder / f"{name}.geojson").read_text(encoding="utf-8"))["features"]:
        g = f["geometry"]
        for poly in [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]:
            out[label(name, f["properties"])].append([[(round(x, 6), round(y, 6)) for x, y, *_ in ring] for ring in poly])
    return out


def lines(zones):
    """[(left, right, points)]: the edges two different zones share, joined into lines that end where three meet or at the border."""
    side = {}                                       # directed edge -> the zone on its left
    for z, polys in zones.items():
        for poly in polys:
            for n, ring in enumerate(poly):
                area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))
                for a, b in zip(ring, ring[1:]) if (area > 0) == (n == 0) else zip(ring[::-1], ring[-2::-1]):
                    if a != b:
                        side[a, b] = z
    edges = {(a, b): (z, side[b, a]) for (a, b), z in side.items() if (b, a) in side and side[b, a] != z}
    nxt, ends = defaultdict(list), defaultdict(int)
    for (a, b) in edges:
        nxt[a].append(b)
    node = lambda p: len(nxt[p]) != 2
    out, seen = [], set()
    def walk(a, b):
        line = [a, b]; lr = edges[a, b]; seen.update({(a, b), (b, a)})
        while not node(line[-1]) and line[-1] != line[0]:
            c = [q for q in nxt[line[-1]] if q != line[-2]]
            if not c or (line[-1], c[0]) in seen:
                break
            assert edges[line[-1], c[0]] == lr
            seen.update({(line[-1], c[0]), (c[0], line[-1])}); line.append(c[0])
        out.append((*lr, line))
    for first in (True, False):                     # from the ends, then the closed rings
        for (a, b) in sorted(edges):
            if (a, b) not in seen and (node(a) or not first):
                walk(a, b)
    # Here and there one zone has a corner on the shared line that the other hasn't, so a stretch has no shared edge. It is
    # filled with the left zone's own edge, at most GAP km of it, up to where a line between the same two zones goes on or this one began.
    onward = {(z, a): b for (a, b), z in side.items()}
    joined = True
    while joined:
        joined = False
        starts = {(l, r, p[0]): i for i, (l, r, p) in enumerate(out) if p[0] != p[-1]}
        for i, (l, r, p) in enumerate(out):
            path, km = [p[-1]], 0
            while p[0] != p[-1] and km < GAP and (l, path[-1]) in onward:
                q = onward[l, path[-1]]; km += math.hypot((q[0] - path[-1][0]) * KX, q[1] - path[-1][1]) * 111.2; path.append(q)
                j = starts.get((l, r, q))
                if j == i:                          # its own start: a ring closes (the north side of the La Crosse metro)
                    out[i] = (l, r, p + path[1:]); joined = True
                    break
                if j is not None:
                    out[i] = (l, r, p + path[1:] + out[j][2][1:]); del out[j]; joined = True
                    break
            if joined:
                break
    return out


def border(zones):
    """[(zone, points)]: the edges no other zone shares, the state's border and shores."""
    side, rings, out = set(), [], []
    for z, polys in zones.items():
        for poly in polys:
            for n, ring in enumerate(poly):
                area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))
                e = [(a, b) for a, b in zip(ring, ring[1:]) if a != b] if (area > 0) == (n == 0) else [(a, b) for a, b in zip(ring[::-1], ring[-2::-1]) if a != b]
                rings.append((z, e)); side.update(e)
    for z, e in rings:
        k = next((i for i, (a, b) in enumerate(e) if (b, a) in side), 0)
        line = []
        for a, b in e[k:] + e[:k]:
            if (b, a) not in side:
                line = line or [a]; line.append(b)
            elif line:
                out.append((z, line)); line = []
        if line:
            out.append((z, line))
    return out


def seg(p, a, b):
    """Squared distance to a segment (degrees of latitude) and how far along it."""
    ax, ay, dx, dy = a[0] * KX, a[1], (b[0] - a[0]) * KX, b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0 if not L else max(0, min(1, ((p[0] * KX - ax) * dx + (p[1] - ay) * dy) / L))
    return (p[0] * KX - ax - t * dx) ** 2 + (p[1] - ay - t * dy) ** 2, t


def simplify(pts, tol):
    """tol: one for all points, or one for each."""
    tol = tol if isinstance(tol, list) else [tol] * len(pts)
    keep, stack = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    if pts[0] == pts[-1] and len(pts) > 3:          # a ring: split at its farthest point
        m = max(range(len(pts)), key=lambda i: math.dist(pts[i], pts[0])); keep.add(m); stack = [(0, m), (m, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        d, m = max(((seg(pts[m], pts[i], pts[j])[0] / tol[m] ** 2, m) for m in range(i + 1, j)), default=(0, 0))
        if d > 1:
            keep.add(m); stack += [(i, m), (m, j)]
    return [pts[i] for i in sorted(keep)]


def zone_at(x, y, L):
    """The page's own rule (zoneOf in src/template.html): the side of the nearest line; at a corner, of the line that points closest to the spot."""
    best = (81, 0); z = None                        # squared: the page starts at 9 degrees
    for l, r, pts, *_ in L:
        for a, b in zip(pts, pts[1:]):
            d, t = seg((x, y), a, b)
            if d > best[0] + 1e-13:
                continue
            c, o = (a, b) if t < .5 else (b, a)
            ux, uy, vx, vy = (o[0] - c[0]) * KX, o[1] - c[1], (x - c[0]) * KX, y - c[1]
            k = -(ux * vx + uy * vy) / (math.hypot(ux, uy) or 1) if t in (0, 1) else 0
            if d < best[0] - 1e-13 or k < best[1]:
                best = (d, k); z = l if (b[0] - a[0]) * (y - a[1]) > (b[1] - a[1]) * (x - a[0]) else r
    return z, math.sqrt(best[0]) * 111.2


def inside(x, y, rings):
    c = False
    for x0, y0, x1, y1, ring in rings:
        if x0 <= x <= x1 and y0 <= y <= y1:
            for a, b in zip(ring, ring[1:]):
                if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
                    c = not c
    return c


def boxed(zones):
    return {z: [(min(p[0] for p in r), min(p[1] for p in r), max(p[0] for p in r), max(p[1] for p in r), r) for poly in polys for r in poly] for z, polys in zones.items() if z != "O"}


class Near:
    """zone_at() over the lines near a spot only (kept by squares of B degrees), so the whole state can be walked."""
    B = .05

    def __init__(self, L):
        self.squares, self.rows = defaultdict(set), []
        for l, r, pts, *side in L:
            for a, b in zip(pts, pts[1:]):
                n = int(max(abs(a[0] - b[0]), abs(a[1] - b[1])) / self.B * 2) + 1
                for t in range(n + 1):
                    self.squares[int((a[0] + (b[0] - a[0]) * t / n) // self.B), int((a[1] + (b[1] - a[1]) * t / n) // self.B)].add(len(self.rows))
                self.rows.append((l, r, [a, b]))

    def at(self, x, y):
        i, j, n = int(x // self.B), int(y // self.B), 1
        while True:
            here = (((u, v) for u in range(i - n, i + n + 1) for v in range(j - n, j + n + 1)) if (2 * n + 1) ** 2 < len(self.squares)
                    else [q for q in self.squares if abs(q[0] - i) <= n and abs(q[1] - j) <= n])
            near = sorted({k for q in here for k in self.squares.get(q, ())})
            z, km = zone_at(x, y, [self.rows[k] for k in near])
            if near and km < (n - 1) * self.B * KX * 111.2 or n > 200:
                return z, km
            n = n * 2 if not near else max(n + 1, int(km / 111.2 / KX / self.B) + 2)


def cells(zones, step=.01):
    """{(x, y): zones} for a grid over the whole state, 1.1 km apart, from the full shapes."""
    cross, out = defaultdict(list), defaultdict(list)
    for z, polys in zones.items():
        for a, b in (e for poly in polys for ring in poly for e in zip(ring, ring[1:]) if z != "O"):
            for j in range(math.ceil(min(a[1], b[1]) / step), math.floor(max(a[1], b[1]) / step) + 1):
                if (a[1] > j * step) != (b[1] > j * step):
                    cross[j, z].append((b[0] - a[0]) * (j * step - a[1]) / (b[1] - a[1]) + a[0])
    for (j, z), xs in cross.items():
        xs.sort()
        for a, b in zip(xs[::2], xs[1::2]):
            for i in range(math.ceil(a / step / 1.4), math.floor(b / step / 1.4) + 1):
                out[i * step * 1.4, j * step].append(z)
    return out


def verify(zones, L, n):
    """Every cell of the state, and n random spots within about 1 km of a line: how many are in the wrong zone, and how far from a real
    line the farthest of them is, in km (the state's border, side only, isn't one)."""
    rnd, box, real = random.Random(5), boxed(zones), [q for q in L if len(q) < 4]
    pts, spots, whole, lines_ = [p for _, _, l in real for p in l], cells(zones), Near(L), Near(real)
    grid = len(spots)
    while len(spots) < grid + n:
        p = rnd.choice(pts); x, y = p[0] + rnd.uniform(-.012, .012), p[1] + rnd.uniform(-.009, .009)
        true = [z for z, rings in box.items() if inside(x, y, rings)]     # two where the DNR's own shapes overlap a little
        if true:
            spots[x, y] = true
    wrong = [lines_.at(x, y)[1] for (x, y), true in spots.items() if whole.at(x, y)[0] not in true]
    return len(spots), len(wrong), max(wrong, default=0)


def pack(L):
    """Points as whole numbers of 0.0001 degree, each after the first as the step from the one before."""
    out = []
    for l, r, pts, *side in L:
        q = [(round(x * 1e4), round(y * 1e4)) for x, y in pts]
        q = [p for i, p in enumerate(q) if not i or p != q[i - 1]]
        out.append([l, r, [v for i, p in enumerate(q) for v in (p if not i else (p[0] - q[i - 1][0], p[1] - q[i - 1][1]))], *side])
    return out


def unpack(rows):
    out = []
    for l, r, v, *side in rows:
        x = y = 0; pts = []
        for i in range(0, len(v), 2):
            x += v[i]; y += v[i + 1]; pts.append((x / 1e4, y / 1e4))
        out.append((l, r, pts, *side))
    return out


def answers(full, sets, n=400):
    """Spots with their zone in each full DNR shape, half of them within about 1 km of a line: what check_in5 holds the page to."""
    rnd, out, names = random.Random(11), [], ("goose", "duck", "grouse", "rabbit", "deer")
    pts = [p for rows in sets.values() for _, _, l, *side in unpack(rows) if not side for p in l]
    while len(out) < n:
        p = rnd.choice(pts); near = len(out) % 2
        x, y = round(p[0] + rnd.uniform(-.012, .012) if near else rnd.uniform(-92.9, -86.8), 4), round(p[1] + rnd.uniform(-.009, .009) if near else rnd.uniform(42.49, 47.1), 4)
        z = [[k for k, rings in full[s].items() if inside(x, y, rings)] for s in names]
        if all(len(q) == 1 for q in z):
            out.append([x, y, *(q[0] for q in z)])
    return out


def main(folder, tol=TOL, n=4000):
    sets, whole = {}, {}
    for name in ("goose", "duck", "grouse", "rabbit", "deer"):
        zones = shapes(folder, name)
        if name == "deer":
            units = {f["properties"]["DEER_MGMT_UNIT_ID"].strip() for f in json.loads((folder / "deer.geojson").read_text(encoding="utf-8"))["features"]}
            assert HOLIDAY <= units, f"not deer units: {HOLIDAY - units}"
        whole[name] = boxed(zones)
        full = lines(zones)
        rows = [(l, r, simplify(p, tol)) for l, r, p in full]
        if name == "deer":                          # the border: closely near a line, roughly elsewhere, without islets and the slivers along a line
            near = Near(rows)
            for z, p in border(zones):
                km = [near.at(*q)[1] for q in p]
                if max(math.hypot((q[0] - p[0][0]) * KX, q[1] - p[0][1]) for q in p) * 111.2 > .5 and max(km) > .15:
                    rows.append((z, z, simplify(p, [ROUGH[k > 6] for k in km]), 1))
        rows = pack(rows)
        tried, wrong, worst = verify(zones, unpack(rows), n)
        print(f"{name}: {len(zones)} zones, {len(rows)} lines, {sum(len(p) for *_, p in full)} -> {sum(len(r[2]) for r in rows) // 2} points; {wrong} of {tried} spots wrong, all within {worst * 1000:.0f} m of a line")
        # The page shows both sides within 300 m of a line at least. (The two rabbit shapes themselves are up to 135 m apart near New London.)
        assert worst < 0.2, f"{name}: a spot {worst:.2f} km from a line is in the wrong zone"
        sets[name] = rows
        if name == "deer":                          # (Peshtigo Point's is a little off the shape's shore)
            assert all([z for z, rings in whole[name].items() if inside(*q, rings)] in ([], [d]) and zone_at(*q, unpack(rows))[0] == d for q, d in SPOTS.items()), "SPOTS: not the deer unit it says"
    # One set for ducks and geese: the duck line is the goose line, and the Mississippi River goose zone is in the southern duck zone.
    north = lambda rows: sorted(v for l, r, v in rows if {l, r} == {"N", "S"})
    assert north(sets["goose"]) == north(sets["duck"]), "the duck and goose lines differ now: keep both sets"
    del sets["duck"]
    return sets, answers(whole, sets)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--fetch"]
    folder = Path(args[0])
    if "--fetch" in sys.argv:
        fetch(folder)
    sets, spots = main(folder)
    read = datetime.date.fromtimestamp((folder / "goose.geojson").stat().st_mtime).isoformat()
    (ROOT / "data" / "season-zones.json").write_text(json.dumps({"source": "Wisconsin DNR public GIS services (dnrmaps.wi.gov: WM_SPECIES_MGMT_ZONES, WM_CWD/WM_DMU_MSU_DMZ_Ext) and the DNR's 2026 Farmland Zone Season Structure map", "read": read,
        "deer_season": SEASON, "sets": sets, "spots": spots}, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
