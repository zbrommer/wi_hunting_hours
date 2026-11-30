#!/usr/bin/env python3
"""Writes data/area-line.json: the Northern/Southern Area line (the county lines between the 30 Northern
counties and the Southern ones), traced from the Census Bureau's TIGER/Line county boundaries.

    python -I tools/make_area_line.py path/to/tl_2024_us_county.zip

Source: https://www2.census.gov/geo/tiger/TIGER2024/COUNTY/tl_2024_us_county.zip (public domain).
Stdlib only; reads the shapefile straight out of the zip. Only needs rerunning if the Northern county
list changes. build.py puts the line into the page, where "Use my location" and typed coordinates use
it to pick the area instead of the nearest town's county.
"""
import json, re, struct, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WI = "55"
TOL = 0.0002  # simplification tolerance in degrees of latitude (~20 m)


def north_counties():
    t = (ROOT / "src" / "template.html").read_text(encoding="utf-8")
    return set(re.findall(r"'([^']+)'", re.search(r"const NORTH=new Set\(\[(.*?)\]\)", t).group(1)))


def read_dbf(b):
    n, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, off = [], 32
    while b[off] != 0x0D:
        fields.append((b[off:off + 11].split(b"\0")[0].decode(), b[off + 16]))
        off += 32
    rows = []
    for i in range(n):
        r, pos, row = b[hlen + i * rlen:hlen + (i + 1) * rlen], 1, {}
        for name, size in fields:
            row[name] = r[pos:pos + size].decode("utf-8", "replace").strip()
            pos += size
        rows.append(row)
    return rows


def read_polygon(shp, shx, i):
    off = struct.unpack(">I", shx[100 + i * 8:104 + i * 8])[0] * 2 + 8
    typ, = struct.unpack("<i", shp[off:off + 4])
    assert typ == 5, f"record {i} is shape type {typ}, expected polygon"
    nparts, npts = struct.unpack("<ii", shp[off + 36:off + 44])
    parts = list(struct.unpack(f"<{nparts}i", shp[off + 44:off + 44 + 4 * nparts])) + [npts]
    p0 = off + 44 + 4 * nparts
    pts = [struct.unpack("<dd", shp[p0 + 16 * k:p0 + 16 * k + 16]) for k in range(npts)]
    return [pts[parts[j]:parts[j + 1]] for j in range(nparts)]


def segments(rings):
    out = set()
    for ring in rings:
        for a, b in zip(ring, ring[1:]):
            a, b = (round(a[0], 7), round(a[1], 7)), (round(b[0], 7), round(b[1], 7))
            if a != b:
                out.add((a, b) if a < b else (b, a))
    return out


def chains(segs):
    """Joins shared segments into polylines."""
    adj = {}
    for a, b in segs:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    bad = [p for p, n in adj.items() if len(n) > 2]
    assert not bad, f"line branches at {bad[:3]}"
    seen, out = set(), []
    for start in sorted(p for p, n in adj.items() if len(n) == 1):
        if start in seen:
            continue
        line, prev, cur = [start], None, start
        while True:
            seen.add(cur)
            nxt = [p for p in adj[cur] if p != prev]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            line.append(cur)
        out.append(line)
    return out


def simplify(pts, tol):
    """Douglas-Peucker, with longitude scaled for Wisconsin's latitude."""
    k = 0.71
    def d(p, a, b):
        ax, ay, bx, by, px, py = a[0] * k, a[1], b[0] * k, b[1], p[0] * k, p[1]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L))
        return ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5
    keep, stack = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        best, bi = 0, None
        for m in range(i + 1, j):
            v = d(pts[m], pts[i], pts[j])
            if v > best:
                best, bi = v, m
        if bi is not None and best > tol:
            keep.add(bi)
            stack += [(i, bi), (bi, j)]
    return [pts[i] for i in sorted(keep)]


def main(zpath):
    z = zipfile.ZipFile(zpath)
    name = next(n for n in z.namelist() if n.endswith(".shp"))[:-4]
    rows = read_dbf(z.read(name + ".dbf"))
    shp, shx = z.read(name + ".shp"), z.read(name + ".shx")
    north = north_counties()
    wi = {r["NAME"]: i for i, r in enumerate(rows) if r["STATEFP"] == WI}
    assert len(wi) == 72, f"{len(wi)} Wisconsin counties in {zpath}"
    missing = north - set(wi)
    assert not missing, f"Northern counties not in the Census file: {missing}"
    nseg, sseg = set(), set()
    for county, i in wi.items():
        (nseg if county in north else sseg).update(segments(read_polygon(shp, shx, i)))
    lines = chains(nseg & sseg)
    assert len(lines) == 1, f"expected one continuous line, got {len(lines)} pieces"
    line = lines[0]
    if line[0][0] > line[-1][0]:
        line.reverse()  # west to east
    simple = simplify(line, TOL)
    out = {"source": f"US Census Bureau TIGER/Line {name}, county lines between the 30 Northern Area counties and the rest",
           "line": [[round(x, 4), round(y, 4)] for x, y in simple]}
    (ROOT / "data" / "area-line.json").write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"area line: {len(line)} points -> {len(simple)} after simplifying; "
          f"{line[0][1]:.4f},{line[0][0]:.4f} to {line[-1][1]:.4f},{line[-1][0]:.4f}")


if __name__ == "__main__":
    main(sys.argv[1])
