#!/usr/bin/env python3
"""Writes data/wi-tribal.json: the reservations and off-reservation trust land inside Wisconsin, for the land map's tribal
land card (card TL1) and the map build (tools/map_data.py keeps federal / exempt parcels inside them out of the merged
"United States" public land shapes and labels).

    python -I tools/make_tribal.py path/to/tl_2024_us_aiannh.zip

Source: Census TIGER/Line 2024 American Indian / Alaska Native / Native Hawaiian Areas (national file, public domain):
SOURCE_URL, checked against SOURCE_SHA256 (Census publishes no checksum; pinned when this file was first made, Dec 2026).
Stdlib only. Download it outside the repo (it isn't committed). The boundaries are statistical (as tribes reported them in
the Boundary and Annexation Survey); they don't settle jurisdiction or ownership, so the page and the build use them only
together with the parcel's tax-roll class (federal / exempt, or a TRIBAL placeholder ID).

Format:
  areas: [nation, kind, [ring, ...]] per TIGER row with land in Wisconsin; nation = the short name in NATIONS, kind = "r"
         (reservation) or "t" (off-reservation trust land); a ring is a flat list of integers in 1e-5 degrees,
         [lon0, lat0, dlon1, dlat1, ...] (first point absolute, then deltas), closed (last point = first). Holes are
         rings too: point-in-polygon is even-odd over all of an area's rings (FILL_HOLES reservations: outer rings
         only). Only rings whose inside point is in a
         Wisconsin county (data/wi-counties.json) are kept, so Minnesota / Michigan parts of a nation's land are left out.
"""
import hashlib, json, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_area_line import ROOT, read_dbf, read_polygon, simplify  # noqa: E402
from make_counties import label_point  # noqa: E402

SOURCE_URL = "https://www2.census.gov/geo/tiger/TIGER2024/AIANNH/tl_2024_us_aiannh.zip"
SOURCE_SHA256 = "75e7bc8ccc1799f4813492f180d641ae2f8e3c98c7c2c137dbd0aa0845ee70cb"
TOL = 0.00005     # ~5 m: trust parcels are often 40 acres (~400 m), and the page reads it at the tap point
Q = 1e5           # stored in 1e-5 degrees (~1 m)
# TIGER NAME -> the short nation name the card shows (R&D 2026-12-05 §6). A name not listed stops the script, so a new
# Wisconsin area gets a reviewed name rather than a guess.
NATIONS = {
    "Bad River": "Bad River", "Forest County Potawatomi": "Forest County Potawatomi", "Ho-Chunk Nation": "Ho-Chunk Nation",
    "Lac Courte Oreilles": "Lac Courte Oreilles", "Lac du Flambeau": "Lac du Flambeau", "Menominee": "Menominee",
    "Oneida (WI)": "Oneida Nation", "Red Cliff": "Red Cliff", "St. Croix": "St. Croix Chippewa",
    "Sokaogon Chippewa": "Sokaogon Chippewa (Mole Lake)", "Stockbridge Munsee": "Stockbridge-Munsee",
    "Lac Vieux Desert": "Lac Vieux Desert", "Fond du Lac": "Fond du Lac Band", "Mille Lacs": "Mille Lacs Band",
}
WI_BOX = (-92.95, 42.45, -86.7, 47.15)
# Reservations whose whole outer boundary is tribal (card TL2, QA 2026-12-05 M2): Menominee County is the Menominee
# Reservation, but TIGER cuts 335 holes (~10 km2, fee land around Keshena and the lakes) out of it, where a tap on a
# federal trust parcel read "Federal land (tax roll)" / "United States". For these the holes are dropped (outer rings
# only), so every spot inside the county-wide boundary is "inside the reservation"; the tax-roll class still decides
# what is tribal land. Other reservations keep their holes (the page and the build ignore holes only for parcels whose
# class already says trust land: federal, a TRIBAL placeholder or an ID without a county code).
FILL_HOLES = {"Menominee"}


def wi_counties():
    """[(rings [[(lon, lat)]], bbox)] of the 72 county outlines in data/wi-counties.json."""
    co = json.loads((ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))
    arcs = []
    for a in co["arcs"]:
        x, y, p = a[0], a[1], [(a[0] / 1e3, a[1] / 1e3)]
        for i in range(2, len(a), 2):
            x, y = x + a[i], y + a[i + 1]
            p.append((x / 1e3, y / 1e3))
        arcs.append(p)
    out = []
    for _, rings, _ in co["counties"]:
        R = []
        for r in rings:
            pts = []
            for j, i in enumerate(r):
                s = list(reversed(arcs[~i])) if i < 0 else arcs[i]
                pts += s[1:] if j else s
            R.append(pts)
        P = [q for r in R for q in r]
        out.append((R, (min(q[0] for q in P), min(q[1] for q in P), max(q[0] for q in P), max(q[1] for q in P))))
    return out


def in_rings(x, y, rings):
    c = False
    for r in rings:
        for (xi, yi), (xj, yj) in zip(r, r[1:] + r[:1]):
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                c = not c
    return c


def in_wi(x, y, counties):
    return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] and in_rings(x, y, R) for R, b in counties)


def outer_rings(rings):
    """Pure: the rings of an area that no other ring of it holds (its outer boundaries: holes and islands in holes go)."""
    pts = [label_point([q]) for q in rings]
    return [q for i, q in enumerate(rings) if not any(j != i and in_rings(*pts[i], [r]) for j, r in enumerate(rings))]


def encode(ring):
    q = [(round(x * Q), round(y * Q)) for x, y in ring]
    q = [p for k, p in enumerate(q) if k == 0 or p != q[k - 1]]
    if q[0] != q[-1]:
        q.append(q[0])
    flat = list(q[0])
    for (ax, ay), (bx, by) in zip(q, q[1:]):
        flat += [bx - ax, by - ay]
    return flat


def main(zpath):
    raw = Path(zpath).read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    assert got == SOURCE_SHA256, f"{zpath} isn't the pinned TIGER file (sha256 {got})"
    z = zipfile.ZipFile(zpath)
    name = next(n for n in z.namelist() if n.endswith(".shp"))[:-4]
    rows = read_dbf(z.read(name + ".dbf"))
    shp, shx = z.read(name + ".shp"), z.read(name + ".shx")
    counties = wi_counties()
    areas, pts_in, pts_out = [], 0, 0
    for i, r in enumerate(rows):
        rings = read_polygon(shp, shx, i)
        xs = [p[0] for q in rings for p in q]
        ys = [p[1] for q in rings for p in q]
        if max(xs) < WI_BOX[0] or min(xs) > WI_BOX[2] or max(ys) < WI_BOX[1] or min(ys) > WI_BOX[3]:
            continue
        keep = [q for q in rings if len(q) >= 4 and in_wi(*label_point([q]), counties)]
        if not keep:
            continue
        nm = r["NAME"].strip()
        assert nm in NATIONS, f"no short name for {nm!r} ({r['NAMELSAD']}): add it to NATIONS"
        assert r["COMPTYP"] in ("R", "T"), f"{r['NAMELSAD']}: unexpected COMPTYP {r['COMPTYP']!r}"
        if NATIONS[nm] in FILL_HOLES and r["COMPTYP"] == "R":
            keep = outer_rings(keep)
        enc = []
        for q in keep:
            s = simplify(list(q), TOL)
            if len(s) < 4:
                s = list(q)
            enc.append(encode(s))
            pts_in += len(q)
            pts_out += len(enc[-1]) // 2
        areas.append([NATIONS[nm], "r" if r["COMPTYP"] == "R" else "t", enc])
    areas.sort(key=lambda a: (a[0], a[1]))
    data = {"source": f"US Census Bureau TIGER/Line 2024 AIANNH ({SOURCE_URL}, sha256 {SOURCE_SHA256}), Wisconsin parts",
            "areas": areas}
    (ROOT / "data" / "wi-tribal.json").write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    size = len(json.dumps(areas, separators=(",", ":")))
    print(f"tribal land: {len(areas)} areas, {sum(len(a[2]) for a in areas)} rings, {pts_in} points -> {pts_out}; "
          f"inline ~{size / 1024:.1f} KB")
    for a in areas:
        print(f"  {a[0]} ({'reservation' if a[1] == 'r' else 'trust land'}): {len(a[2])} rings")


if __name__ == "__main__":
    main(sys.argv[1])
