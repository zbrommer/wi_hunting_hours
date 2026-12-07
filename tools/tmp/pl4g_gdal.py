"""TEMPORARY (PL4g round 2): trim_selftest and a scale run against real GDAL. Removed before review."""
import json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, "tools")
import map_data as m

tmp = Path(tempfile.mkdtemp())
t0 = time.monotonic()
r = m.trim_selftest(tmp)
print("selftest:", r, f"{time.monotonic() - t0:.1f} s")
fails = [] if r is True else [f"selftest {r}"]
# Diagnostics: the raw SQL answer on the selftest fixture.
m.TRIM_SELFTEST.clear()
orig = m.run
def spy(cmd, quiet=False, timeout=None):
    orig(cmd, quiet, timeout)
    if "-sql" in cmd:
        print("SQL out:", Path(cmd[-2]).read_text()[:1500])
m.run = spy
print("selftest again:", m.trim_selftest(tmp))
m.run = orig
# Scale: one 300 x 300-cell unit, ~90,000 parcels: a third blank, the rest state.
C, X, Y = 0.001, -91.53, 44.79
def rect(i0, j0, i1, j1):
    x0, y0, x1, y1 = X + i0 * C, Y + j0 * C, X + i1 * C, Y + j1 * C
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}
big = tmp / "big"
big.mkdir()
(big / "dnr.geojson").write_text(json.dumps(m.feature("dnr", {"name": "BIG", "tt": 1}, rect(0, 0, 300, 300))) + "\n")
with open(big / "parcel.geojson", "w") as o:
    for i in range(300):
        for j in range(300):
            o.write(json.dumps(m.feature("parcel", {"pid": f"035{i:04d}{j:05d}", **({} if (i * 7 + j) % 10 == 0 else {"cls": "state"})},
                                         rect(i, j, i + 1, j + 1))) + "\n")
t0 = time.monotonic()
f, st = m.trim_land("dnr", big / "dnr.geojson", big, big / "parcel.geojson")
print("scale:", st, f"{time.monotonic() - t0:.1f} s")
print(m.trim_line("dnr", st))
if st["trimmed"] != 1:
    fails.append("scale not trimmed")
print("FAILS", fails)
sys.exit(1 if fails else 0)
