#!/usr/bin/env python3
"""Writes data/wi-outline.json: Wisconsin's shoreline outline for the page's mini map, simplified to ~1 km.

    python -I tools/make_outline.py path/to/cb_2024_us_state_500k.zip

Source: https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_500k.zip (Census cartographic
boundary file, clipped to the shoreline; public domain). Stdlib only. Only needs rerunning if the map
should look different.
"""
import json, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_area_line import ROOT, WI, read_dbf, read_polygon, simplify  # noqa: E402

TOL = 0.01        # ~1 km: plenty for a 160 px map
MIN_AREA = 0.004  # drop islands smaller than ~30 km² (keeps Washington and Madeline Islands)


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2 * 0.71


def main(zpath):
    z = zipfile.ZipFile(zpath)
    name = next(n for n in z.namelist() if n.endswith(".shp"))[:-4]
    rows = read_dbf(z.read(name + ".dbf"))
    i = next(i for i, r in enumerate(rows) if r["STATEFP"] == WI)
    rings = [r for r in read_polygon(z.read(name + ".shp"), z.read(name + ".shx"), i) if area(r) >= MIN_AREA]
    rings.sort(key=area, reverse=True)
    out = [[[round(x, 3), round(y, 3)] for x, y in simplify(r, TOL)] for r in rings]
    (ROOT / "data" / "wi-outline.json").write_text(json.dumps(
        {"source": f"US Census Bureau cartographic boundary file {name}, Wisconsin", "rings": out},
        separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"outline: {len(out)} rings, {sum(map(len, out))} points")


if __name__ == "__main__":
    main(sys.argv[1])
