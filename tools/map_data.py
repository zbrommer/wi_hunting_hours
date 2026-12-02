#!/usr/bin/env python3
"""Builds the hunting-map data (Map Step B, card B3) into dist/map/data/. Runs in CI only (.github/workflows/map-data.yml).
Needs ogr2ogr (gdal-bin), tippecanoe and pmtiles on PATH; the planning logic (plan(), owner()) is stdlib-only so
tools/check.py can test it with fake parcels.

The logs of this public repo are public: this script prints COUNTS ONLY. It never prints a parcel ID, an owner name,
a removal-list entry or the county of a removal, and on an unexpected error it prints only the exception type and line.

Outputs (dist/map/data/, gitignored, never committed, never in the iOS bundle):
  base-<fips>.pmtiles        Protomaps basemap extract (pinned build date), county bbox + ~3 km, z0-15
  overlays-<fips>.pmtiles    layers parcel (pid = STATEID, cls = land class from AUXCLASS), dnr, cfl, bcpl, fed, vpa,
                             dmu, mfl (open MFL/FCL points; never OWNER_TEXT)
  ids-<fips>.json            STATEIDs that show an owner name after removals (public; the removals service picks decoys
                             from it), always published
  names-<fips>-<hash>.json   {STATEID: [owner name, second owner?]} after removals, ONLY when NAMES_LIVE is true
  manifest.json              file names, sizes, sha256, as-of dates
Removals fail closed: an entry for a built county that matches no parcel, an entry whose parcel is in a built county
under another county name, a malformed list, or pending decoys for a county whose names are live all stop the build.
"""
import argparse, datetime as dt, email.utils, hashlib, json, re, shutil, subprocess, sys, time, traceback
import urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "wishootinghours-map-build"}

# One county for the pilot. bbox = county extent + ~3 km (lon/lat, WGS84), measured in B1.
COUNTIES = {"JACKSON": {"fips": "053", "name": "Jackson", "bbox": (-91.204, 44.0439, -90.2747, 44.624)}}

V12_LINKS = "https://www.sco.wisc.edu/parcels/data-county/links_v1200.csv"   # next release: links_v1300.csv
V12_HOST = "https://web.s3.wisc.edu/parcels/"
V12_FIELDS = ("STATEID", "OWNERNME1", "OWNERNME2", "AUXCLASS")   # never the mailing or site address fields

DNR = "https://dnrmaps.wi.gov/arcgis/rest/services/"
PUB = DNR + "LF_DML/LF_DNR_PUBLIC_LAND_WTM_Ext/MapServer/"
# (layer, service URL, where, {tile property: source field}, extra constant properties). Only these fields are requested.
LAYERS = [
    ("dnr", DNR + "LF_DML/LF_AGOL_STAGING_WTM_Ext/MapServer/1", "1=1",
     {"name": "PROP_NAME_LABEL", "ease": "EASE_USE_CODE", "code": "PROP_CODE"}, {}),
    ("cfl", PUB + "0", "1=1", {"name": "FR_PROP_NAME"}, {}),
    ("bcpl", PUB + "1", "1=1", {}, {}),
    ("fed", PUB + "2", "1=1", {"name": "ORGNAME"}, {"agency": "USFWS"}),
    ("fed", PUB + "4", "1=1", {"name": "NAME1"}, {"agency": "USFS"}),
    ("vpa", DNR + "WM_VPA/WM_VPA_HUNT_LEASE_LAND_WTM/MapServer/0", "1=1", {"prog": "PROGRAM"}, {}),
    ("dmu", DNR + "WM_CWD/WM_DMU_MSU_DMZ_Ext/MapServer/2", "1=1",
     {"name": "DEER_MGMT_UNIT_NAME", "zone": "DEER_MANAGEMENT_ZONE", "metro": "METRO_SUBUNIT_NAME"}, {}),
    # MFL/FCL points: open (O) and partly open (B) only. The service also has OWNER_TEXT: never requested.
    ("mfl", "https://services5.arcgis.com/Ul9AyFFeFTjf08DW/arcgis/rest/services/X13661_FR_GIS_TAXLAW_PT_SV/FeatureServer/0",
     "ACCESS IN ('O','B')", {"access": "ACCESS", "tax": "TAX_TYPE", "exp": "ORDER_EXP", "acres": "AC_OP_PLS"}, {}),
]
DNR_CACHE_VERSION = 1   # bump when LAYERS changes, so a cached copy isn't reused
DNR_MAX_AGE_DAYS = 30
MIN_ZOOM = {"parcel": 12, "mfl": 12}

# AUXCLASS (V12 schema): first match in this order wins when a parcel lists several codes.
CLASSES = [("W5", "mfl-open"), ("W7", "mfl-open"), ("W6", "mfl-closed"), ("W8", "mfl-closed"), ("W4", "cfl"),
           ("X1", "fed"), ("X2", "state"), ("X3", "county"), ("X4", "exempt")]


class Fail(Exception):
    """A fail-closed stop. The message is printed, so it must never contain an ID, a name or a county of a removal."""


def land_class(aux):
    codes = set(re.findall(r"[A-Z]+\d*", (aux or "").upper()))
    return next((c for k, c in CLASSES if k in codes), None)


def owner(n1, n2):
    """Owner name(s) to show, or None ("Private"): blank, county-redacted (NOT AVAILABLE in either field) or UNKNOWN."""
    a, b = " ".join((n1 or "").split()), " ".join((n2 or "").split())
    if not a or a.upper().startswith("UNKNOWN") or "NOT AVAILABLE" in a.upper() or "NOT AVAILABLE" in b.upper():
        return None
    return [a] + ([b] if b and not b.upper().startswith("UNKNOWN") else [])


def plan(rows, county, supp, names_live):
    """rows: (STATEID, owner list or None) per V12 row of one county. supp: the parsed removal list or None.
    Returns (names {STATEID: owner}, stats). Raises Fail (fail closed). Pure: no I/O, no printing."""
    county = county.upper()
    if names_live and supp is None:
        raise Fail("NAMES_LIVE is true but the removal list couldn't be read: not publishing owner names")
    by_id, rows_n, no_id, dups = {}, 0, 0, set()
    for sid, own in rows:
        rows_n += 1
        if not sid:
            no_id += 1   # no ID: no name (and no removal link) for that row
            continue
        if sid in by_id:
            dups.add(sid)
            if by_id[sid] != own:
                by_id[sid] = None   # rows of one ID disagree: show neither
        else:
            by_id[sid] = own
    named = {k: v for k, v in by_id.items() if v}
    entries, pending = [], []
    if supp is not None:
        if not isinstance(supp, dict) or supp.get("version") != 1 or not isinstance(supp.get("parcels"), list) \
                or not isinstance(supp.get("pending_noise", []), list):
            raise Fail("removal list: unexpected format")
        for e in supp["parcels"]:
            if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"].strip() \
                    or not isinstance(e.get("county"), str):
                raise Fail("removal list: an entry is malformed")
            entries.append((e["id"].strip(), e["county"].strip().upper()))
        for p in supp.get("pending_noise", []):
            if not isinstance(p, dict) or not isinstance(p.get("county"), str):
                raise Fail("removal list: a pending decoy set is malformed")
            pending.append(p["county"].strip().upper())
    hidden = set()
    for sid, c in entries:
        if c == county:
            if sid not in by_id:
                raise Fail("removal list: an entry matches no parcel in the current V-series release "
                           "(fail closed; re-map it by hand, see the removals README)")
            hidden.add(sid)   # keyed by STATEID, so every row with that ID is hidden
        elif sid in by_id:
            raise Fail("removal list: an entry names another county for a parcel of a built county")
    if names_live and county in pending:
        raise Fail("removal list: decoys not picked yet (pending_noise) for a county whose names are live")
    names = {k: v for k, v in named.items() if k not in hidden}
    stats = {"rows": rows_n, "no_id": no_id, "ids": len(by_id), "dup_ids": len(dups), "named": len(named), "entries": len(entries),
             "matched": len(hidden), "pending_sets": len(pending), "shown": len(names)}
    return names, stats


# ---------- I/O (CI) ----------

def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read(), r.headers
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))


def run(cmd, quiet=False):
    """quiet=True for anything that reads owner names: only the exit code is printed, never the tool's output."""
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        if quiet:
            raise Fail(f"{Path(cmd[0]).name} failed (exit {r.returncode}); output hidden because its input has owner names")
        print("\n".join((r.stdout + r.stderr).splitlines()[-25:]))
        raise Fail(f"{Path(cmd[0]).name} failed (exit {r.returncode})")


def arcgis(url, where, fields, bbox):
    meta = json.loads(get(url + "?f=json")[0])
    oid, page = meta.get("objectIdField") or "OBJECTID", min(int(meta.get("maxRecordCount") or 1000), 1000)
    out, off = [], 0
    while True:
        q = {"where": where, "geometry": ",".join(map(str, bbox)), "geometryType": "esriGeometryEnvelope", "inSR": 4326,
             "spatialRel": "esriSpatialRelIntersects", "outFields": ",".join(fields) or oid, "outSR": 4326,
             "geometryPrecision": 6, "orderByFields": oid, "resultOffset": off, "resultRecordCount": page, "f": "geojson"}
        d = json.loads(get(url + "/query?" + urllib.parse.urlencode(q))[0])
        if "error" in d:
            raise Fail(f"DNR service error from {url.split('/services/')[-1]}")
        feats = d.get("features") or []
        out += feats
        if len(feats) < page and not d.get("exceededTransferLimit") and not d.get("properties", {}).get("exceededTransferLimit"):
            return out
        if not feats:
            return out
        off += len(feats)


def dnr_layers(cfg, cache):
    """Non-name public layers; cached (Actions cache) for up to 30 days."""
    d = cache / "dnr" / cfg["fips"]
    meta = d / "meta.json"
    today = dt.date.today()
    if meta.exists():
        m = json.loads(meta.read_text())
        if m.get("v") == DNR_CACHE_VERSION and (today - dt.date.fromisoformat(m["fetched"])).days <= DNR_MAX_AGE_DAYS:
            print(f"DNR layers: cached copy from {m['fetched']}")
            return m["fetched"], {n: d / f"{n}.geojson" for n in m["layers"]}
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    files, counts = {}, {}
    for name, url, where, fields, const in LAYERS:
        feats = arcgis(url, where, list(fields.values()), cfg["bbox"])
        with open(d / f"{name}.geojson", "a", encoding="utf-8") as f:
            for ft in feats:
                if not ft.get("geometry"):
                    continue
                src = ft.get("properties") or {}
                props = {k: src.get(v) for k, v in fields.items() if src.get(v) not in (None, "")}
                props.update(const)
                f.write(json.dumps(feature(name, props, ft["geometry"]), separators=(",", ":")) + "\n")
                counts[name] = counts.get(name, 0) + 1
        files[name] = d / f"{name}.geojson"
    meta.write_text(json.dumps({"v": DNR_CACHE_VERSION, "fetched": today.isoformat(), "layers": sorted(files)}))
    print("DNR layers fetched: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return today.isoformat(), files


def feature(layer, props, geom):
    f = {"type": "Feature", "properties": props, "geometry": geom}
    if layer in MIN_ZOOM:
        f["tippecanoe"] = {"minzoom": MIN_ZOOM[layer]}
    return f


def v12(county, work):
    """Downloads the county's V12 parcels (never cached: the raw file has owner names) and returns
    (rows for plan(), parcel tile file, as-of date). Owner names stay in memory and in the work dir only."""
    links = get(V12_LINKS)[0].decode("utf-8", "replace").splitlines()
    row = next((r.split(",") for r in links if r.split(",")[0].strip().upper() == county), None)
    url = next((c.strip() for c in (row or []) if c.strip().endswith("_GDB.zip")), None)
    if not url or not url.startswith(V12_HOST):
        raise Fail("V12 links file: no GDB zip for the county on the expected host")
    body, headers = get(url)
    lm = headers.get("Last-Modified")
    asof = email.utils.parsedate_to_datetime(lm).date().isoformat() if lm else dt.date.today().isoformat()
    z = work / "v12.zip"
    z.write_bytes(body)
    gdb_dir = work / "v12"
    with zipfile.ZipFile(z) as zf:
        for n in zf.namelist():
            if ".." in n or n.startswith("/"):
                raise Fail("V12 zip: unexpected path")
        zf.extractall(gdb_dir)
    gdb = next((p for p in gdb_dir.rglob("*.gdb") if p.is_dir()), None)
    if not gdb:
        raise Fail("V12 zip: no .gdb folder")
    raw = work / "v12.geojsonl"
    run(["ogr2ogr", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-lco", "COORDINATE_PRECISION=6", "-nlt", "CONVERT_TO_LINEAR",
         "-dim", "XY", "-select", ",".join(V12_FIELDS), str(raw), str(gdb)], quiet=True)
    rows, n, classes = [], 0, {}
    parcel = work / "parcel.geojson"
    with open(raw, encoding="utf-8") as src, open(parcel, "w", encoding="utf-8") as out:
        for line in src:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            ft = json.loads(line)
            p = ft.get("properties") or {}
            sid = str(p.get("STATEID") or "").strip()
            rows.append((sid, owner(p.get("OWNERNME1"), p.get("OWNERNME2"))))
            if not ft.get("geometry"):
                continue
            props = {"pid": sid} if sid else {}
            cls = land_class(p.get("AUXCLASS"))
            if cls:
                props["cls"] = cls
                classes[cls] = classes.get(cls, 0) + 1
            out.write(json.dumps(feature("parcel", props, ft["geometry"]), separators=(",", ":")) + "\n")
            n += 1
    raw.unlink()
    print(f"V12 parcels: {len(rows)} rows, {n} with geometry; land classes: "
          + ", ".join(f"{k} {v}" for k, v in sorted(classes.items())))
    return rows, parcel, asof


def basemap(cfg, cache, build, dest):
    c = cache / "base" / f"{build}-{cfg['fips']}.pmtiles"
    if c.exists():
        print(f"basemap: cached extract of build {build}")
    else:
        c.parent.mkdir(parents=True, exist_ok=True)
        run(["pmtiles", "extract", f"https://build.protomaps.com/{build}.pmtiles", str(c),
             "--bbox=" + ",".join(map(str, cfg["bbox"])), "--maxzoom=15"])
    shutil.copyfile(c, dest)


def write_json(path, obj):
    b = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    path.write_bytes(b)
    return b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--county", default="JACKSON")
    ap.add_argument("--out", default=str(ROOT / "dist" / "map" / "data"))
    ap.add_argument("--cache", required=True)      # Actions-cached: basemap + DNR layers only
    ap.add_argument("--work", required=True)       # scratch: raw V12 (has names); never cached, deleted after
    ap.add_argument("--suppressions", default="")  # $RUNNER_TEMP/suppressions.json, or missing
    ap.add_argument("--names-live", default="false")
    ap.add_argument("--protomaps-build", required=True)
    a = ap.parse_args()
    county = a.county.upper()
    cfg = COUNTIES[county]
    names_live = a.names_live.strip().lower() == "true"
    if not re.fullmatch(r"\d{8}", a.protomaps_build):
        raise Fail("PROTOMAPS_BUILD must look like 20261201")
    out, cache, work = Path(a.out), Path(a.cache), Path(a.work)
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True)
    work.mkdir(parents=True)

    supp = None
    if a.suppressions and Path(a.suppressions).is_file():
        try:
            supp = json.loads(Path(a.suppressions).read_text(encoding="utf-8"))
        except ValueError:
            raise Fail("removal list: not valid JSON") from None
    rows, parcel, v12_asof = v12(county, work)
    names, st = plan(rows, county, supp, names_live)
    del rows
    print(f"parcel IDs: {st['ids']} ({st['dup_ids']} on more than one row; {st['no_id']} rows without one), "
          f"{st['named']} with an owner name")
    if supp is None:
        print("removal list: not available (owner names are not live, so continuing without names)")
    else:
        print(f"removal list: {st['entries']} parcels, {st['pending_sets']} pending decoy sets; "
              f"matched {st['matched']} in this county")

    fips = cfg["fips"]
    dnr_asof, layers = dnr_layers(cfg, cache)
    base = f"base-{fips}.pmtiles"
    basemap(cfg, cache, a.protomaps_build, out / base)
    ov = f"overlays-{fips}.pmtiles"
    cmd = ["tippecanoe", "-o", str(out / ov), "--force", "--quiet", "-Z10", "-z15", "-P",
           "--no-feature-limit", "--no-tile-size-limit", "--no-tiny-polygon-reduction", "--detect-shared-borders",
           "-n", "WI Shooting Hours land overlays", "-A", "Wisconsin DNR; Wisconsin Statewide Parcel Map Initiative V12",
           "-L", f"parcel:{parcel}"]
    for name, f in sorted(layers.items()):
        if f.stat().st_size:
            cmd += ["-L", f"{name}:{f}"]
    run(cmd)

    ids_name = f"ids-{fips}.json"
    write_json(out / ids_name, sorted(names))
    names_name = None
    if names_live:
        b = json.dumps(names, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        names_name = f"names-{fips}-{hashlib.sha256(b).hexdigest()[:12]}.json"
        (out / names_name).write_bytes(b)
        print(f"names file: published, {st['shown']} parcels")
    else:
        print(f"names file: not published (NAMES_LIVE is not true); {st['shown']} parcels would show a name")
    del names

    files = {}
    for p in sorted(out.iterdir()):
        b = p.read_bytes()
        files[p.name] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    manifest = {"version": 1, "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "counties": [{"fips": fips, "name": cfg["name"], "bbox": list(cfg["bbox"]), "base": base, "overlays": ov,
                              "ids": ids_name, "names": names_name,
                              "asof": {"parcels": v12_asof, "parcels_release": "V12", "dnr": dnr_asof,
                                       "basemap": a.protomaps_build}}],
                "files": files}
    write_json(out / "manifest.json", manifest)

    # Last line of defence: exactly the expected files, and no names file unless names are live.
    got = sorted(p.name for p in out.iterdir())
    want = sorted([base, ov, ids_name, "manifest.json"] + ([names_name] if names_name else []))
    if got != want or (not names_live and any(n.startswith("names-") for n in got)):
        raise Fail("dist/map/data has unexpected files")
    shutil.rmtree(work, ignore_errors=True)
    print("sizes: " + ", ".join(f"{k} {v['bytes'] / 1e6:.2f} MB" for k, v in files.items()))


if __name__ == "__main__":
    try:
        main()
    except Fail as e:
        print(f"::error::map data: {e}")
        sys.exit(1)
    except Exception as e:   # never print the message: it could quote data
        tb = traceback.extract_tb(e.__traceback__)[-1]
        print(f"::error::map data failed: {type(e).__name__} at {Path(tb.filename).name}:{tb.lineno}")
        sys.exit(1)
