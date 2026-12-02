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
Hours are never blocked by the map: this script exits 0 whenever it can and writes map_status to $GITHUB_OUTPUT
(pages.yml opens / updates / closes the "Map data build failing" issue from it).
Removals fail closed for the NAMES LAYER ONLY: an entry for a built county that matches no parcel, an entry whose parcel
is in a built county under another county name, a malformed list, pending decoys for a county whose names are live, or no
readable list while NAMES_LIVE is true -> no names file at all (every parcel "Private"), the last good ids file, the rest
fresh; status "names-withheld". Never a stale names file after such a failure.
A source / network / tool failure (V12, DNR, Protomaps, tippecanoe, ...) -> the last good map data is fetched back from
the live site (LIVE; every file checked against the deployed manifest's sha256) and republished: status "restored", or
"restored-no-names" when its names file can't be proven to match the current removal list, or "none" with no last good copy.
"""
import argparse, datetime as dt, email.utils, hashlib, json, os, re, shutil, subprocess, sys, time, traceback
import urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "wishootinghours-map-build"}

# One county for the pilot. bbox = county extent + ~3 km (lon/lat, WGS84), measured in B1.
COUNTIES = {"JACKSON": {"fips": "053", "name": "Jackson", "bbox": (-91.204, 44.0439, -90.2747, 44.624)}}

# The deployed site: the last good map data is fetched back from here after a source failure (public files anyway).
LIVE = "https://wishootinghours.com/map/data/"
FILE_RE = re.compile(r"(base|overlays)-\d{3}\.pmtiles|ids-\d{3}\.json|names-\d{3}-[0-9a-f]{12}\.json")
SIMULATE = ("", "source", "privacy")   # workflow_dispatch dry runs (pages.yml input simulate_map_failure)

V12_LINKS = "https://www.sco.wisc.edu/parcels/data-county/links_v1200.csv"   # next release: links_v1300.csv
V12_HOST = "https://web.s3.wisc.edu/parcels/"
V12_FIELDS = ("STATEID", "OWNERNME1", "OWNERNME2", "AUXCLASS")   # never the mailing or site address fields

DNR = "https://dnrmaps.wi.gov/arcgis/rest/services/"
PUB = DNR + "LF_DML/LF_DNR_PUBLIC_LAND_WTM_Ext/MapServer/"
# (layer, service URL, where, {tile property: source field}, extra constant properties). Only these fields are requested,
# and only descriptive public attributes (shown when a spot is tapped, card B5): never owner names / OWNER_TEXT, never addresses.
LAYERS = [
    ("dnr", DNR + "LF_DML/LF_AGOL_STAGING_WTM_Ext/MapServer/1", "1=1",
     {"name": "PROP_NAME_LABEL", "ease": "EASE_USE_CODE", "code": "PROP_CODE", "adm": "ADMIN_CODE", "tt": "TRANS_TYPE_CODE"}, {}),
    # Closed and restricted areas / refuges (NR 10, 11, 23, 29, 45): PUBLIC_ENTRY N = no public entry, L = limited, Y = restricted.
    # Shown above the DNR land card when tapped (R&D dnr-land-codes.md section 5).
    ("closed", "https://dnrmaps.wi.gov/arcgis2/rest/services/WM_PROP_MGMT/WM_CLOSED_RESTRICTED_AREAS_WTM_Ext/MapServer/0", "1=1",
     {"name": "PROP_NAME_LABEL", "entry": "PUBLIC_ENTRY", "rest": "RESTRICTIONS", "closed": "CLOSED", "url": "PROP_URL",
      "auth": "AUTHORITY_URL"}, {}),
    ("cfl", PUB + "0", "1=1", {"name": "FR_PROP_NAME"}, {}),
    ("bcpl", PUB + "1", "1=1", {}, {}),
    ("fed", PUB + "2", "1=1", {"name": "ORGNAME", "unit": "UNITNAME"}, {"agency": "USFWS"}),
    ("fed", PUB + "4", "1=1", {"name": "NAME1", "unit": "NAME2"}, {"agency": "USFS"}),
    ("vpa", DNR + "WM_VPA/WM_VPA_HUNT_LEASE_LAND_WTM/MapServer/0", "1=1",
     {"prog": "PROGRAM", "rec": "REC_NO", "map": "PDF_MAP", "acres": "PROPERTY_ACRE_AMT"}, {}),
    ("dmu", DNR + "WM_CWD/WM_DMU_MSU_DMZ_Ext/MapServer/2", "1=1",
     {"name": "DEER_MGMT_UNIT_NAME", "unit": "DEER_MGMT_UNIT_ID", "zone": "DEER_MANAGEMENT_ZONE", "metro": "METRO_SUBUNIT_NAME"}, {}),
    # MFL/FCL points: open (O) and partly open (B) only. The service also has OWNER_TEXT: never requested.
    ("mfl", "https://services5.arcgis.com/Ul9AyFFeFTjf08DW/arcgis/rest/services/X13661_FR_GIS_TAXLAW_PT_SV/FeatureServer/0",
     "ACCESS IN ('O','B')", {"access": "ACCESS", "tax": "TAX_TYPE", "exp": "ORDER_EXP", "acres": "AC_OP_PLS"}, {}),
]
DNR_CACHE_VERSION = 3   # bump when LAYERS changes, so a cached copy isn't reused
DNR_MAX_AGE_DAYS = 30
# Zoom ranges of the overlay tiles. Land layers from z8 (the whole-county view on a phone, QA M1); parcel outlines
# ("property lines") from z11. Two tippecanoe runs joined with tile-join, NOT a per-feature "tippecanoe": {"minzoom"}:
# with that key tippecanoe 2.49 kept ~1 parcel per tile (QA M2; probe Dec 2: 1 vs 545 features in a z15 tile).
LAND_ZOOMS = (8, 15)
PARCEL_ZOOMS = (11, 15)
# Sanity check after tiling (count-only log): the z15 tile over downtown Black River Falls must hold at least this many parcels.
PARCEL_PROBE = (15, 44.295, -90.852, 200)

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
    return {"type": "Feature", "properties": props, "geometry": geom}


def tile_xy(z, lat, lon):
    import math
    return int((lon + 180) / 360 * 2 ** z), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** z)


def parcel_count(mbtiles):
    """Parcel features in the PARCEL_PROBE tile, or None when tippecanoe-decode isn't installed (local checks).
    The decoded tile has only public pid/cls values; it's counted, never printed."""
    if not shutil.which("tippecanoe-decode"):
        return None
    z, lat, lon, _ = PARCEL_PROBE
    x, y = tile_xy(z, lat, lon)
    r = subprocess.run(["tippecanoe-decode", "-l", "parcel", str(mbtiles), str(z), str(x), str(y)], capture_output=True, text=True)
    if r.returncode:
        return 0
    d = json.loads(r.stdout or "{}")
    return sum(len(L.get("features") or []) for L in d.get("features") or [] if L.get("type") == "FeatureCollection")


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


def where(e):
    """A printable description of an exception: a Fail's message (written to be safe), else only type and line."""
    if isinstance(e, Fail):
        return str(e)
    tb = traceback.extract_tb(e.__traceback__)[-1] if e.__traceback__ else None
    return f"{type(e).__name__}" + (f" at {Path(tb.filename).name}:{tb.lineno}" if tb else "")


def last_good(url, fetch=None):
    """The deployed manifest (dict, raw bytes), checked: version 1, only expected file names, every file it points at listed."""
    raw = (fetch or get)(url + "manifest.json")[0]
    m = json.loads(raw)
    files = m.get("files") if isinstance(m, dict) else None
    if not isinstance(files, dict) or m.get("version") != 1 or not isinstance(m.get("counties"), list) or not m["counties"]:
        raise Fail("last good map data: unexpected manifest format")
    used = set()
    for c in m["counties"]:
        if not isinstance(c, dict) or not c.get("base") or not c.get("overlays"):
            raise Fail("last good map data: a county has no base or overlays file")
        used |= {c.get(k) for k in ("base", "overlays", "ids", "names") if c.get(k)}
    for name, meta in files.items():
        if not FILE_RE.fullmatch(name) or not isinstance(meta, dict) or not isinstance(meta.get("bytes"), int) \
                or not re.fullmatch(r"[0-9a-f]{64}", str(meta.get("sha256"))):
            raise Fail("last good map data: unexpected file entry in the manifest")
    if used != set(files):
        raise Fail("last good map data: manifest files and county entries disagree")
    return m, raw


def pull(url, name, meta, fetch=None):
    b = (fetch or get)(url + name)[0]
    if len(b) != meta["bytes"] or hashlib.sha256(b).hexdigest() != meta["sha256"]:
        raise Fail("last good map data: a file doesn't match the deployed manifest")
    return b


def restore(url, out, names_key, fetch=None):
    """Source failure: put the deployed (last good) map data back into out/. Its names file is kept only if names_key (the
    removal list version read this run; passed only while NAMES_LIVE is true and the list parsed) equals the version that
    names file was built with (county "removals"); otherwise it's dropped and the manifest rewritten with names null.
    Returns the status."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    m, raw = last_good(url, fetch)
    drop = set()
    for c in m["counties"]:
        if c.get("names") and (not names_key or c.get("removals") != names_key):
            drop.add(c["names"])
            c["names"] = None
            c.pop("removals", None)
    for name, meta in sorted(m["files"].items()):
        if name not in drop:
            (out / name).write_bytes(pull(url, name, meta, fetch))
    if drop:
        for n in drop:
            m["files"].pop(n)
        write_json(out / "manifest.json", m)
        return "restored-no-names"
    (out / "manifest.json").write_bytes(raw)   # byte-identical to the deployed one
    return "restored"


def last_ids(url, fips, fetch=None):
    """(name, bytes) of the deployed ids file for this county, or None. Used when the names layer is withheld: the old
    public list says nothing new, while a fresh one could reveal a removal before its decoys exist."""
    try:
        m, _ = last_good(url, fetch)
        c = next((c for c in m["counties"] if c.get("fips") == fips and c.get("ids")), None)
        return (c["ids"], pull(url, c["ids"], m["files"][c["ids"]], fetch)) if c else None
    except Exception as e:
        print(f"::warning::map data: couldn't fetch the last good ids file ({where(e)}); publishing none")
        return None


def guard(out, names_ok):
    """Last line of defence: only expected files, every one listed in the manifest, a names file only when allowed."""
    got = sorted(p.name for p in out.iterdir())
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    listed = sorted(list(m["files"]) + ["manifest.json"])
    if got != listed or not all(FILE_RE.fullmatch(n) for n in got if n != "manifest.json") \
            or (not names_ok and any(n.startswith("names-") for n in got)):
        raise Fail("dist/map/data has unexpected files")


def build(a, county, cfg, out, work, supp, names_err, names_live):
    """The normal build. Source problems raise; removal-list problems only withhold the names layer (returns the status)."""
    if a.simulate == "source":
        raise Fail("simulated source failure (dry run)")
    rows, parcel, v12_asof = v12(county, work)
    if a.simulate == "privacy":
        names_err = names_err or "simulated removal-list failure (dry run)"
    names, st = None, None
    if not names_err:
        try:
            names, st = plan(rows, county, supp, names_live)
        except Fail as e:
            names_err = str(e)
    del rows
    if st:
        print(f"parcel IDs: {st['ids']} ({st['dup_ids']} on more than one row; {st['no_id']} rows without one), "
              f"{st['named']} with an owner name")
        if supp is None:
            print("removal list: not available (owner names are not live, so continuing without names)")
        else:
            print(f"removal list: {st['entries']} parcels, {st['pending_sets']} pending decoy sets; "
                  f"matched {st['matched']} in this county")
    if names_err:
        print(f"::error::map data: {names_err}. Names layer withheld: no names file (every parcel shows Private), "
              f"last good ids file; the rest of the map data is fresh and the hours site still deploys.")

    fips = cfg["fips"]
    cache = Path(a.cache)
    dnr_asof, layers = dnr_layers(cfg, cache)
    base = f"base-{fips}.pmtiles"
    basemap(cfg, cache, a.protomaps_build, out / base)
    ov = f"overlays-{fips}.pmtiles"
    keep = ["--force", "--quiet", "-P", "--no-feature-limit", "--no-tile-size-limit", "--no-tiny-polygon-reduction",
            "--detect-shared-borders", "--no-simplification-of-shared-nodes"]
    land_mb, parcel_mb = work / "land.mbtiles", work / "parcel.mbtiles"
    parts = [parcel_mb]
    cmd = ["tippecanoe", "-o", str(parcel_mb), *keep, f"-Z{PARCEL_ZOOMS[0]}", f"-z{PARCEL_ZOOMS[1]}", "-L", f"parcel:{parcel}"]
    run(cmd)
    n = parcel_count(parcel_mb)
    if n is not None:
        print(f"parcel tiles: {n} parcels in the check tile (need {PARCEL_PROBE[3]})")
        if n < PARCEL_PROBE[3]:
            raise Fail("parcel tiles look nearly empty (tippecanoe dropped parcels)")
    land = [x for name, f in sorted(layers.items()) if f.stat().st_size for x in ("-L", f"{name}:{f}")]
    if land:
        # -r1: keep every MFL point at every zoom (the default drop rate kept 1 of 321 at z8).
        run(["tippecanoe", "-o", str(land_mb), *keep, "-r1", f"-Z{LAND_ZOOMS[0]}", f"-z{LAND_ZOOMS[1]}", *land])
        parts.append(land_mb)
    run(["tile-join", "-o", str(out / ov), "--force", "--quiet", "--no-tile-size-limit",
         "-n", "WI Shooting Hours land overlays", "-A", "Wisconsin DNR; Wisconsin Statewide Parcel Map Initiative V12",
         *map(str, parts)])

    names_name, ids_name, removals = None, f"ids-{fips}.json", None
    if names_err:
        old = last_ids(a.last_good, fips)
        ids_name = old[0] if old else None
        if old:
            (out / ids_name).write_bytes(old[1])
    else:
        write_json(out / ids_name, sorted(names))
        if names_live:
            b = json.dumps(names, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            names_name = f"names-{fips}-{hashlib.sha256(b).hexdigest()[:12]}.json"
            (out / names_name).write_bytes(b)
            removals = a.removals_key or None
            print(f"names file: published, {st['shown']} parcels")
        else:
            print(f"names file: not published (NAMES_LIVE is not true); {st['shown']} parcels would show a name")
    del names

    files = {}
    for p in sorted(out.iterdir()):
        b = p.read_bytes()
        files[p.name] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    entry = {"fips": fips, "name": cfg["name"], "bbox": list(cfg["bbox"]), "base": base, "overlays": ov,
             "ids": ids_name, "names": names_name,
             "asof": {"parcels": v12_asof, "parcels_release": "V12", "dnr": dnr_asof, "basemap": a.protomaps_build}}
    if removals:
        entry["removals"] = removals   # the removal-list version these names were built with (restore() matches it)
    manifest = {"version": 1, "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "counties": [entry], "files": files}
    write_json(out / "manifest.json", manifest)
    guard(out, names_ok=names_live and not names_err)
    print("sizes: " + ", ".join(f"{k} {v['bytes'] / 1e6:.2f} MB" for k, v in files.items()))
    return "names-withheld" if names_err else "ok"


def emit(status):
    print(f"map data status: {status}")
    for var, line in (("GITHUB_OUTPUT", f"map_status={status}\n"), ("GITHUB_STEP_SUMMARY", f"Map data: **{status}**\n")):
        if os.environ.get(var):
            with open(os.environ[var], "a", encoding="utf-8") as f:
                f.write(line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--county", default="JACKSON")
    ap.add_argument("--out", default=str(ROOT / "dist" / "map" / "data"))
    ap.add_argument("--cache", required=True)      # Actions-cached: basemap + DNR layers only
    ap.add_argument("--work", required=True)       # scratch: raw V12 (has names); never cached, deleted after
    ap.add_argument("--suppressions", default="")  # $RUNNER_TEMP/suppressions.json, or missing
    ap.add_argument("--removals-key", default="")  # version hash of that list ("" if not read)
    ap.add_argument("--names-live", default="false")
    ap.add_argument("--protomaps-build", required=True)
    ap.add_argument("--last-good", default=LIVE)   # the deployed map data, restored after a source failure
    ap.add_argument("--simulate", default="")      # dry run (workflow_dispatch): source | privacy | none
    a = ap.parse_args()
    a.simulate = a.simulate.strip().lower()
    if a.simulate == "none":
        a.simulate = ""
    if a.simulate not in SIMULATE:
        raise Fail("--simulate must be source, privacy or none")
    if a.simulate:
        print(f"::warning::map data: DRY RUN, simulating a {a.simulate} failure")
    county = a.county.upper()
    cfg = COUNTIES[county]
    names_live = a.names_live.strip().lower() == "true"
    if not re.fullmatch(r"\d{8}", a.protomaps_build):
        raise Fail("PROTOMAPS_BUILD must look like 20261201")
    out, work = Path(a.out), Path(a.work)
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True)
    work.mkdir(parents=True)

    supp, names_err = None, None
    if a.suppressions and Path(a.suppressions).is_file():
        try:
            supp = json.loads(Path(a.suppressions).read_text(encoding="utf-8"))
        except ValueError:
            names_err = "removal list: not valid JSON"
    try:
        status = build(a, county, cfg, out, work, supp, names_err, names_live)
    except Exception as e:
        print(f"::warning::map data: the build failed ({where(e)}). The hours site still deploys; "
              f"restoring the last good map data from the live site.")
        shutil.rmtree(work, ignore_errors=True)
        key = a.removals_key if names_live and supp is not None and not names_err else ""
        try:
            status = restore(a.last_good, out, key)
            guard(out, names_ok=names_live and bool(key))
            m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            print(f"restored the map data built {m.get('built')} ({len(m['files'])} files, each checked by sha256)")
        except Exception as e2:
            print(f"::warning::map data: couldn't restore the last good map data ({where(e2)}); publishing none")
            shutil.rmtree(out, ignore_errors=True)
            status = "none"
    shutil.rmtree(work, ignore_errors=True)
    emit(status)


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
