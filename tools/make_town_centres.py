#!/usr/bin/env python3
"""Writes data/town-centres.json: where the towns of the town list really are. build_places() (build.py) has the middle of a town's ZIP
area, which can be far from the town (Hayward: 17 km), so the land map's search and "Near <town>" use these points instead.

    python tools/make_town_centres.py path/to/DomesticNames_WI_Text.zip

Source: the U.S. Geological Survey's place names (GNIS), https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/
DomesticNames_WI_Text.zip, 0.8 MB; public domain. Download it outside the repo (it isn't committed; only the points used here are).
The file is pinned by its SHA-256: with another one the script stops, so a newer file is a choice (put its hash and date below).
Rerun it when the town list changes (requirements.txt: zipcodes); tools/check.py says when a town has no row.

A town is the "Populated Place" of its name (or one of its USPS short names) in its county, else the nearest one of that name within 40 km:
some ZIP areas have their middle in the next county. Format:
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


def match(places, rows):
    """places: build_places()'s; rows: the file's. -> (towns, none)"""
    by, towns, none = {}, [], []
    for r in rows:
        if r["feature_class"] == "Populated Place" and "(historical)" not in r["feature_name"] and float(r["prim_lat_dec"]):
            by.setdefault(norm(r["feature_name"]), []).append((float(r["prim_lat_dec"]), -float(r["prim_long_dec"]), r["county_name"].replace("Saint", "St.")))
    for name, county, lat, lon, _, *alias in places:
        found = [g for n in [name, *(alias[0].split("|") if alias else [])] for g in by.get(norm(n), [])]
        near = sorted(found, key=lambda g: (g[2] != county, km(lat, lon, g[0], g[1])))
        near = [g for g in near if g[2] == county or km(lat, lon, g[0], g[1]) < FAR]
        if near:
            a, o, c = near[0]
            towns.append([name, county, round(a, 3), round(o, 3)] + ([c] if c != county else []))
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
