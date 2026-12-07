"""TEMPORARY (PL4g): trim_land with real ogr2ogr on synthetic shapes. Removed before review."""
import json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, "tools")
import map_data as m

C, X, Y = 0.001, -91.53, 44.79


def rect(i0, j0, i1, j1):
    x0, y0, x1, y1 = X + i0 * C, Y + j0 * C, X + i1 * C, Y + j1 * C
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


def area(g):
    return m.area_m2(m.polygons(g))


tmp = Path(tempfile.mkdtemp())
fails = []
# 1. The fixture of check_pl4g plus an invalid (bow-tie) private parcel and an invalid unit.
units = [("A", {"name": "A", "tt": 1}, rect(0, 0, 10, 10)), ("B", {"name": "B", "tt": 2}, rect(20, 0, 30, 10)),
         ("C", {"name": "C", "tt": 1}, rect(40, 0, 50, 10)), ("D", {"name": "D", "tt": 1}, rect(60, 0, 70, 10)),
         ("W", {"name": "W", "tt": 1}, {"type": "Polygon", "coordinates": [[[X + .14, Y], [X + .15, Y + .01], [X + .15, Y],
                                                                             [X + .14, Y + .01], [X + .14, Y]]]})]
parcels = [("035000000001", None, rect(0, 0, 2, 10)), ("035000000002", "state", rect(2, 0, 6, 10)),
           ("035000000003", None, rect(20, 0, 30, 10)), ("035000000004", "exempt", rect(40, 0, 41, 10)),
           ("035000000006", None, rect(60, 0, 68, 10)), ("035000000007", None, rect(45, 0, 47, 10)),
           # a bow-tie parcel under C (self-crossing): needs the repair
           ("035000000008", None, {"type": "Polygon", "coordinates": [[[X + .048, Y], [X + .049, Y + .001], [X + .049, Y],
                                                                        [X + .048, Y + .001], [X + .048, Y]]]}),
           ("035000000009", None, rect(140, 0, 142, 10))]
src, par = tmp / "dnr-clipped.geojson", tmp / "parcel.geojson"
src.write_text("".join(json.dumps(m.feature("dnr", p, g)) + "\n" for _, p, g in units))
par.write_text("".join(json.dumps(m.feature("parcel", {"pid": i, **({"cls": c} if c else {})}, g)) + "\n" for i, c, g in parcels))
t0 = time.monotonic()
f, st = m.trim_land("dnr", src, tmp, par)
print("fixture stats", st, f"{time.monotonic() - t0:.1f} s")
print("line:", m.trim_line("dnr", st))
got = {json.loads(x)["properties"]["name"]: json.loads(x)["geometry"] for x in f.read_text().splitlines() if x.strip()}
cell = area(rect(0, 0, 1, 1))
for k, want in (("A", 80), ("B", 100), ("C", 100 - 10 - 20 - 0.5), ("D", 100)):
    a = area(got[k]) / cell if k in got else None
    print(k, a)
    if a is None or abs(a - want) > 0.6:
        fails.append(f"{k}: {a} != {want}")
print("W", area(got["W"]) / cell if "W" in got else None, got.get("W", {}).get("type"))
# 2. A unit fully on private land: EMPTY -> capped, as drawn.
src2 = tmp / "cfl-clipped.geojson"
src2.write_text(json.dumps(m.feature("cfl", {"name": "Z"}, rect(0, 0, 2, 10))) + "\n")
f2, st2 = m.trim_land("cfl", src2, tmp, par)
print("empty stats", st2)
if st2["capped"] != 1:
    fails.append("EMPTY not capped")
# 3. Scale: one 300 x 300-cell unit (~30 x 30 km) with ~90,000 parcels of 1 x 1 cells: a third private, the rest state.
big = tmp / "big"
big.mkdir()
src3, par3 = big / "dnr-clipped.geojson", big / "parcel.geojson"
src3.write_text(json.dumps(m.feature("dnr", {"name": "BIG", "tt": 1}, rect(0, 0, 300, 300))) + "\n")
with open(par3, "w") as o:
    for i in range(300):
        for j in range(300):
            o.write(json.dumps(m.feature("parcel", {"pid": f"035{i:04d}{j:05d}", **({} if (i * 7 + j) % 3 == 0 else {"cls": "state"})},
                                         rect(i, j, i + 1, j + 1))) + "\n")
t0 = time.monotonic()
f3, st3 = m.trim_land("dnr", src3, big, par3)
print("scale stats", st3, f"{time.monotonic() - t0:.1f} s", "file MB", round(f3.stat().st_size / 1e6, 1))
if st3["trimmed"] != 1:
    fails.append("scale: not trimmed")
print("FAILS", fails)
sys.exit(1 if fails else 0)
