#!/usr/bin/env python3
"""Writes data/wi-counties.json: Wisconsin's 72 county outlines for the page's mini map (county lines from 4x zoom,
names from 8x, and the county a map tap falls in) and for the land map build's county cut, simplified to ~100 m with shared borders stored once.

    python -I tools/make_counties.py path/to/cb_2024_us_county_500k.zip

Source: https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip (Census cartographic boundary
file, 1:500,000, clipped to the shoreline; public domain). Stdlib only. Download it outside the repo (it isn't
committed). Rerun it only when an outline should change: that starts a map build.

Format (small enough to inline in the page, ~25 KB):
  arcs: each arc is a flat list of integers in thousandths of a degree, [lon0, lat0, dlon1, dlat1, ...]: the first
        point absolute, the rest as deltas from the point before. A border between two counties is one arc, used by
        both, so the two counties can't disagree and the line is drawn once. Simplified with the ends fixed.
  counties: [name, [ring, ...], [label lon, label lat]], sorted by name; a ring is a list of arc numbers, ~n meaning
        arc n walked backwards. The label point is the spot inside the county farthest from its border.
"""
import json, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_area_line import ROOT, WI, read_dbf, read_polygon, simplify  # noqa: E402

TOL = 0.001       # ~100 m: the mini map stops at 16x (~100 m per screen pixel)
MIN_AREA = 0      # keep every island in the file (ISL1): the map build cuts its public land and closed areas with these outlines
K = 0.71          # km per degree of longitude / km per degree of latitude at Wisconsin's latitude


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2 * K


def key(p):
    return (round(p[0], 7), round(p[1], 7))


def label_point(rings):
    """Pole of inaccessibility on a grid search (refined three times) over the county's rings (even-odd)."""
    pts = [p for r in rings for p in r]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)

    def inside(x, y):
        c = False
        for r in rings:
            for (xi, yi), (xj, yj) in zip(r, r[1:]):
                if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                    c = not c
        return c

    def edge(x, y):
        best = 1e9
        for r in rings:
            for (ax, ay), (bx, by) in zip(r, r[1:]):
                ax, bx, px = ax * K, bx * K, x * K
                dx, dy = bx - ax, by - ay
                L = dx * dx + dy * dy
                t = 0 if L == 0 else max(0, min(1, ((px - ax) * dx + (y - ay) * dy) / L))
                best = min(best, (px - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2)
        return best

    cx, cy, w, h, best = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, None
    for _ in range(4):
        n = 12
        for i in range(n + 1):
            for j in range(n + 1):
                x, y = cx - w / 2 + w * i / n, cy - h / 2 + h * j / n
                if inside(x, y):
                    d = edge(x, y)
                    if best is None or d > best[0]:
                        best = (d, x, y)
        _, cx, cy = best
        w, h = w / 4, h / 4
    return [round(best[1], 3), round(best[2], 3)]


def main(zpath):
    z = zipfile.ZipFile(zpath)
    name = next(n for n in z.namelist() if n.endswith(".shp"))[:-4]
    rows = read_dbf(z.read(name + ".dbf"))
    shp, shx = z.read(name + ".shp"), z.read(name + ".shx")
    wi = sorted((r["NAME"], i) for i, r in enumerate(rows) if r["STATEFP"] == WI)
    assert len(wi) == 72, f"{len(wi)} Wisconsin counties in {zpath}"
    shapes = {}
    for cname, i in wi:
        rings = [[key(p) for p in r] for r in read_polygon(shp, shx, i) if area(r) >= MIN_AREA]
        shapes[cname] = [[p for k, p in enumerate(r) if k == 0 or p != r[k - 1]] for r in rings]
    # Who uses each edge: an arc ends wherever that set changes along a ring (where three counties meet, or a border
    # meets the shore / state line), so each shared stretch is cut at the same two points from both sides.
    owners = {}
    for cname, rings in shapes.items():
        for r in rings:
            for a, b in zip(r, r[1:]):
                owners.setdefault(frozenset((a, b)), set()).add(cname)
    bad = [e for e, o in owners.items() if len(o) > 2]
    assert not bad, f"edges used by 3+ counties: {len(bad)}"
    arcs, index, counties = [], {}, []

    def arc_ref(pts):
        fwd, rev = tuple(pts), tuple(reversed(pts))
        if fwd in index:
            return index[fwd]
        if rev in index:
            return ~index[rev]
        s = simplify(list(pts), TOL)
        q = [(round(x * 1000), round(y * 1000)) for x, y in s]
        q = [p for k, p in enumerate(q) if k == 0 or p != q[k - 1]]
        if len(q) < 2:
            q = q * 2
        flat = list(q[0])
        for (ax, ay), (bx, by) in zip(q, q[1:]):
            flat += [bx - ax, by - ay]
        arcs.append(flat)
        index[fwd] = len(arcs) - 1
        return len(arcs) - 1

    for cname, rings in shapes.items():
        out = []
        for r in rings:
            ring = r[:-1]  # closed ring without the repeated first point
            n = len(ring)
            own = [frozenset(owners[frozenset((ring[k], ring[(k + 1) % n]))]) for k in range(n)]
            cuts = [k for k in range(n) if own[k] != own[k - 1]]
            if not cuts:
                # One owner set all the way round (an island, or the whole ring shared with one neighbor): start at the
                # smallest point and go the same way round from both sides, so a shared ring is one arc.
                k0 = min(range(n), key=lambda k: ring[k])
                pts = ring[k0:] + ring[:k0] + [ring[k0]]
                out.append([arc_ref(pts)])
                continue
            refs = []
            for a, b in zip(cuts, cuts[1:] + [cuts[0] + n]):
                refs.append(arc_ref([ring[k % n] for k in range(a, b + 1)]))
            out.append(refs)
        counties.append([cname, out, label_point(rings)])
    shared = sum(1 for e, o in owners.items() if len(o) == 2)
    data = {"source": f"US Census Bureau cartographic boundary file {name}, Wisconsin counties", "arcs": arcs, "counties": counties}
    (ROOT / "data" / "wi-counties.json").write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    raw = len(json.dumps({"a": arcs, "c": counties}, separators=(",", ":")))
    print(f"counties: {len(counties)} counties, {len(arcs)} arcs, {sum(len(a) // 2 for a in arcs)} points "
          f"({shared} shared source edges); inline ~{raw / 1024:.1f} KB")


if __name__ == "__main__":
    main(sys.argv[1])
