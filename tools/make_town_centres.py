#!/usr/bin/env python3
"""Writes data/town-centres.json: where the towns of the town list really are. build_places() (build.py) has the middle of a town's ZIP
area, which can be far from the town (Hayward: 17 km), so the land map's search and "Near <town>" use these points instead.

    python tools/make_town_centres.py path/to/DomesticNames_WI_Text.zip

Source: the U.S. Geological Survey's place names (GNIS), https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/
DomesticNames_WI_Text.zip, 0.8 MB; public domain. Download it outside the repo (it isn't committed; only the points used here are).
The file is pinned by its SHA-256: with another one the script stops, so a newer file is a choice (put its hash and date below).
Rerun it when the town list changes (requirements.txt: zipcodes); tools/check.py says when a town has no row.

A town is the "Populated Place" of its name (or one of its USPS short names) in its county, else the nearest one of that name within 40 km:
some ZIP areas have their middle in the next county. A place off our simplified shore (data/wi-counties.json) is moved to the nearest
point on land, or the land map would refuse it. Format:
  towns: [name, county in our list, lat, lon west, the county it is really in when that is another one], one a line
  none:  [name, county] without a match: they keep the ZIP point
"""
import csv, hashlib, io, json, math, re, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHA256, DATED = "88117035e37d632a157c23595551f7e871f061c86539ec848051563d42b092e4", "2026-11-02"
FAR = 40   # km


def norm(s):
    for a, b in ((r"\bst\.?\s", "saint "), (r"\bmt\.?\s", "mount "), (r"\bft\.?\s", "fort ")):
        s = re.sub(a, b, s.lower())
    return re.sub(r"[^a-z]", "", s)


def km(a, b, c, d):
    return math.hypot(a - c, (b - d) * .71) * 111.2


def land():
    """Whether lat, lon west is in one of the county shapes the pages have."""
    d = json.loads((ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))
    arcs, rings = [], []
    for a in d["arcs"]:
        x, y, pts = a[0], a[1], [(a[0], a[1])]
        for dx, dy in zip(a[2::2], a[3::2]):
            x, y = x + dx, y + dy
            pts.append((x, y))
        arcs.append(pts)
    for _, county, _ in d["counties"]:
        rings.append([[p for i in r for p in (arcs[i] if i >= 0 else arcs[~i][::-1])] for r in county])

    def on(lat, lon):
        x, y = -lon * 1000, lat * 1000
        return any(sum((b > y) != (d > y) and x < (c - a) * (y - b) / (d - b) + a for r in county for (a, b), (c, d) in zip(r, r[1:] + r[:1])) % 2 for county in rings)
    return on


def ashore(lat, lon, on):
    near = sorted(((i, j) for i in range(-20, 21) for j in range(-20, 21)), key=lambda q: math.hypot(q[0], q[1] * .71))
    return next((round(lat + i / 1000, 3), round(lon + j / 1000, 3)) for i, j in near if on(lat + i / 1000, lon + j / 1000))


def match(places, rows):
    """places: build_places()'s; rows: the file's. -> (towns, none)"""
    by, towns, none, on = {}, [], [], land()
    for r in rows:
        if r["feature_class"] == "Populated Place" and "(historical)" not in r["feature_name"] and float(r["prim_lat_dec"]):
            by.setdefault(norm(r["feature_name"]), []).append((float(r["prim_lat_dec"]), -float(r["prim_long_dec"]), r["county_name"].replace("Saint", "St.")))
    for name, county, lat, lon, _, *alias in places:
        found = [g for n in [name, *(alias[0].split("|") if alias else [])] for g in by.get(norm(n), [])]
        near = sorted(found, key=lambda g: (g[2] != county, km(lat, lon, g[0], g[1])))
        near = [g for g in near if g[2] == county or km(lat, lon, g[0], g[1]) < FAR]
        if near:
            a, o, c = near[0]
            towns.append([name, county, *ashore(round(a, 3), round(o, 3), on)] + ([c] if c != county else []))
        else:
            none.append([name, county])
    return towns, none


def main():
    sys.path.insert(0, str(ROOT))
    import build
    data = Path(sys.argv[1]).read_bytes()
    if (sha := hashlib.sha256(data).hexdigest()) != SHA256:
        sys.exit(f"not the pinned file: SHA-256 {sha}. For a newer one, put its hash and date in SHA256 and DATED, and look at what moves.")
    text = zipfile.ZipFile(io.BytesIO(data)).read("Text/DomesticNames_WI.txt").decode("utf-8-sig")
    towns, none = match(build.build_places(centres=None), csv.DictReader(io.StringIO(text), delimiter="|"))
    head = {"source": "USGS Geographic Names Information System, DomesticNames_WI_Text.zip (public domain)", "dated": DATED, "sha256": SHA256, "none": none}
    row = lambda x: json.dumps(x, ensure_ascii=False)
    out = "{" + "".join(f"{row(k)}: {row(v)},\n" for k, v in head.items()) + '"towns": [\n' + ",\n".join(map(row, towns)) + "\n]}\n"
    (ROOT / "data" / "town-centres.json").write_text(out, encoding="utf-8", newline="\n")
    print(f"wrote data/town-centres.json: {len(towns)} towns, {len(none)} without a match, {sum(len(t) > 4 for t in towns)} in another county")


if __name__ == "__main__":
    main()
