#!/usr/bin/env python3
"""The Topo layer's elevation (card LY3; docs/layers.md, "DEM build"): USGS 3DEP 1/3 arc-second -> Terrarium lossless
WebP, 512 px tiles z5-12 -> one PMTiles archive for the build area plus per-county packs (z8-12, for Save).

Called by tools/layers_s3.py --build --kind dem when DEM_SET (layers.yml env) is pinned; never by hand in CI. Steps:
  1. data/layers-dem.json pins the sources: every USGS 1-degree tile (id, publication date, size, ETag) under the public
     bucket prefix BASE, the 1-degree cells that have no tile (open lake), and the recipe. DEM_SET must equal
     set_hash() of that file, and RECIPE below must equal its recipe, or the build stops (a new pin = a new set folder).
  2. The build rectangle: the z12 tiles covering the area's county boxes (data/map-counties.json) plus one tile on
     every side; every lower zoom is exactly their parent tiles. Every tile in it is written (no holes: maplibre-contour
     fails a contour tile when a neighbour DEM tile is missing, and a 404 may not survive MapLibre's worker hand-off,
     LY2). At z5-11, pixels outside the z12 rectangle repeat its nearest edge pixel (LY3b: no false cliff); other pixels
     with no data (open lake) get the nearest Great Lake's surface (fill_for).
  3. Each source is downloaded over plain HTTPS (no AWS rights; size and ETag checked against the pin), warped to Web
     Mercator on the z12 pixel grid (bilinear) and deleted; z11..z5 are averaged from the zoom above. GDAL runs in the
     pinned container (GDAL_IMAGE, by digest) with --network none.
  4. Tiles: quantized (0.25 m at z11-12, 1 m below), Terrarium RGB, lossless WebP (the first tile is decoded back and
     must match exactly).
  5. PMTiles v3 (written here, stdlib: Hilbert tile ids, run-length + deduplicated tiles, gzip directories with leaf
     directories when the root is too big), then our own directory walk (verify_archive: every entry inside the tile
     data) and the pinned `pmtiles verify`, whose output is read too (it can print "Invalid" and exit 0).
  The tile job reports fill, edge and range counts (DEMSTATS); check_fill stops on a report that doesn't add up,
  out-of-range elevations, lake-level fill where no source covers a county box, or inland source no-data holes (fill
  is fine only where 3DEP itself is no-data near the Great Lakes: lake water). A GDAL ERROR line fails even at exit 0.
Logs: counts, sizes, timings and public USGS tile ids only.

    python3 tools/layers_dem.py --pin data/layers-dem.json      # refresh the pin from the bucket listing (maintainers)
    python3 tools/layers_dem.py --set                           # print DEM_SET for the current pin
    (inside the container) python3 /tools/layers_dem.py --tiles PLAN.json
"""
import argparse, concurrent.futures, gzip, hashlib, json, math, os, re, shutil, struct, subprocess, sys, time
import http.client, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIN_FILE = ROOT / "data" / "layers-dem.json"
BASE = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/historical/"
LIST_URL = "https://prd-tnm.s3.amazonaws.com/?list-type=2&prefix="
TILE, ZMIN, ZMAX, PACK_ZMIN = 512, 5, 12, 8
FILL_M = 176.0           # Lake Michigan's surface (m): no-data pixels (open lake) south of SPLIT_LAT; they sit under water
FILL_SUPERIOR = 183.0    # Lake Superior's surface (m): no-data north of SPLIT_LAT (no ~7 m step against USGS lake values)
SPLIT_LAT = 46.3         # between Lake Michigan's north end (~46.1) and Superior's south shore (~46.4)
NODATA = -99999.0
RECIPE = {"v": 2, "encoding": "terrarium", "format": "webp-lossless", "tile": TILE, "min": ZMIN, "max": ZMAX,
          "pack_min": PACK_ZMIN, "quantum_m": {"5-10": 1.0, "11-12": 0.25},
          "fill_m": {"michigan": FILL_M, "superior": FILL_SUPERIOR, "split_lat": SPLIT_LAT},
          "resampling": {"12": "bilinear", "5-11": "average"}, "margin_z12_tiles": 1,
          "edge": "nearest"}   # z5-11 pixels outside the z12 rectangle repeat its nearest edge pixel (LY3b)
AREAS = {"test": ["091"]}  # test: Pepin (small, Driftless bluffs on the Mississippi); all: every county in the list
IMAGE_RE = re.compile(r"[a-z0-9.-]+(?:/[a-z0-9._-]+)+:[\w.-]+@sha256:[0-9a-f]{64}")
CELL_RE = re.compile(r"n(\d{2})w(\d{3})")
HALF = 20037508.342789244   # Web Mercator half extent (m)
CREDIT = "Elevation: USGS 3DEP"
UA = "wi-layers-build/1"


class Fail(Exception):
    pass


def log(msg):
    print(msg, flush=True)


# ---------- pure: tile math ----------

def lon2x(lon, z):
    return (lon + 180.0) / 360.0 * (1 << z)


def lat2y(lat, z):
    r = math.radians(lat)
    return (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * (1 << z)


def x2lon(x, z):
    return x / (1 << z) * 360.0 - 180.0


def y2lat(y, z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << z)))))


def res(z):
    """Web Mercator metres per pixel of a 512 px tile at zoom z."""
    return 2 * HALF / ((1 << z) * TILE)


def rect12(bbox, margin=1):
    """(x0, y0, x1, y1) inclusive: the z12 tiles covering bbox (w, s, e, n) plus `margin` tiles on every side."""
    w, s, e, n = bbox
    return (int(math.floor(lon2x(w, ZMAX))) - margin, int(math.floor(lat2y(n, ZMAX))) - margin,
            int(math.floor(lon2x(e, ZMAX))) + margin, int(math.floor(lat2y(s, ZMAX))) + margin)


def rect_at(r12, z):
    """The rectangle at zoom z (<= 12): exactly the parent tiles of the z12 rectangle (so zooms nest)."""
    d = ZMAX - z
    return (r12[0] >> d, r12[1] >> d, r12[2] >> d, r12[3] >> d)


def rect_lonlat(r, z):
    """(w, s, e, n) of a tile rectangle."""
    return (x2lon(r[0], z), y2lat(r[3] + 1, z), x2lon(r[2] + 1, z), y2lat(r[1], z))


def rect_merc(r, z):
    """(xmin, ymin, xmax, ymax) in Web Mercator metres of a tile rectangle."""
    t = 2 * HALF / (1 << z)
    return (-HALF + r[0] * t, HALF - (r[3] + 1) * t, -HALF + (r[2] + 1) * t, HALF - r[1] * t)


def tiles_in(r):
    return [(x, y) for y in range(r[1], r[3] + 1) for x in range(r[0], r[2] + 1)]


def cells_for(bbox):
    """USGS 1-degree cell ids (nLATwLON: named by the north-west corner) touching a lon/lat box."""
    w, s, e, n = bbox
    out = []
    for top in range(int(math.floor(s)) + 1, int(math.ceil(n)) + 1):
        for west in range(int(math.ceil(-w)), int(math.ceil(-e)) - 1, -1):   # west longitude, as a positive number
            if -west < e and -west + 1 > w:
                out.append(f"n{top:02d}w{west:03d}")
    return sorted(out)


# Coarse open-water polygons (lon, lat), drawn inside the shorelines and clear of islands (Apostles, Manitou, Door,
# Washington Island): a 1-degree cell may be pinned "absent" (no USGS tile) only if all of it is in one of them. Too
# small is safe: a real lake cell left out just has to be checked by hand and added.
LAKES = {
    "superior-west": [(-91.8, 46.8), (-91.3, 47.0), (-91.0, 47.15), (-90.3, 47.15), (-90.0, 46.8), (-89.4, 47.0),
                      (-88.9, 47.25), (-89.0, 47.6), (-89.8, 47.6), (-90.6, 47.4), (-91.3, 47.1), (-91.8, 46.85)],
    # east edge -85.99: just past n48w087's -86.0 edge, clear of Michipicoten Island (west tip ~-85.96, LY3b)
    "superior-east": [(-87.4, 46.9), (-85.99, 46.9), (-85.99, 48.3), (-87.4, 48.3)],
    "michigan": [(-87.5, 42.3), (-86.8, 42.3), (-86.5, 43.0), (-86.55, 44.2), (-86.4, 44.9), (-86.75, 45.25),
                 (-86.95, 45.2), (-87.0, 44.9), (-87.35, 44.4), (-87.6, 43.5), (-87.7, 42.9)],
}


# Island and shore points (lon, lat; approximate, from public maps) that must lie outside every LAKES polygon (check.py).
# An open-lake polygon that swallows one of them could let a cell with land be pinned "absent" (filled at lake level).
LAND_POINTS = [(-85.96, 47.73), (-85.82, 47.36), (-87.58, 47.42), (-87.88, 47.46), (-88.45, 47.90), (-89.20, 47.85),
               (-90.42, 47.07), (-90.73, 47.08), (-90.43, 46.88), (-86.90, 45.37), (-86.83, 45.42), (-86.00, 45.12),
               (-86.12, 45.02), (-87.39, 46.55), (-85.98, 46.67), (-87.90, 43.04), (-87.82, 42.58)]
# Cells a maintainer has checked by hand (docs/layers.md, "Absent cells") before they may be pinned "absent": all
# open lake on a basemap, and the USGS listing really empty. lake_only alone isn't enough (LAKES is hand-drawn).
REVIEWED_ABSENT = frozenset()
# Source no-data (3DEP's own no-data) in the county boxes' z12 tiles: the Dec 6 statewide build had 0. Lake water near
# shore has 3DEP values, so any fill there is a hole in a source (or a new USGS edition): fail closed, look, re-pin.
FILL_SRC_TILE_MAX_PX = 2048   # per z12 tile
FILL_SRC_MAX_PX = 4096        # all the county boxes' z12 tiles together


def in_poly(lon, lat, poly):
    inside = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > lat) != (y1 > lat) and lon < x0 + (lat - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def lake_only(cid, step=0.05):
    """True if every point of a 0.05-degree grid over the cell (edges included) is inside one LAKES polygon."""
    w, s, e, n = cell_bbox(cid)
    k = int(round(1 / step))
    pts = [(w + i * step, s + j * step) for i in range(k + 1) for j in range(k + 1)]
    return any(all(in_poly(x, y, poly) for x, y in pts) for poly in LAKES.values())


def cell_bbox(cid):
    m = CELL_RE.fullmatch(cid)
    top, west = int(m.group(1)), int(m.group(2))
    return (-west, top - 1, -west + 1, top)


# ---------- pure: Terrarium ----------

def quantum(z):
    return 0.25 if z >= 11 else 1.0


def fill_for(z, y):
    """The no-data fill of tile row y at zoom z: Lake Superior's surface north of SPLIT_LAT (tile centre), else Lake
    Michigan's."""
    return FILL_SUPERIOR if y2lat(y + 0.5, z) > SPLIT_LAT else FILL_M


def terrarium(elev, z, fill=FILL_M):
    """(r, g, b) of one elevation in metres, quantized for zoom z (the numpy path in --tiles does the same)."""
    if elev is None or elev != elev or elev <= -9999:
        elev = fill
    q = quantum(z)
    v = round(elev / q) * q + 32768.0
    v = min(max(v, 0.0), 65535.99)
    r = int(v // 256)
    g = int(math.floor(v)) - r * 256
    b = int(math.floor((v - math.floor(v)) * 256))
    return r, g, b


def unterrarium(rgb):
    r, g, b = rgb
    return r * 256 + g + b / 256 - 32768


# ---------- pure: PMTiles v3 writer / reader ----------

def tile_id(z, x, y):
    """PMTiles v3 tile id (Hilbert order within a zoom, zooms in order)."""
    acc = ((1 << (2 * z)) - 1) // 3
    d, s = 0, (1 << z) >> 1
    while s:
        rx, ry = 1 if x & s else 0, 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        x, y = x & (s - 1), y & (s - 1)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        s >>= 1
    return acc + d


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _gz(b):
    return gzip.compress(b, compresslevel=9, mtime=0)   # mtime 0: the same input gives the same bytes (content hashes)


def serialize_dir(entries):
    """entries: [(tile_id, offset, length, run_length)] sorted by tile id. Returns the gzipped directory."""
    out = bytearray(_varint(len(entries)))
    last = 0
    for e in entries:
        out += _varint(e[0] - last)
        last = e[0]
    for e in entries:
        out += _varint(e[3])
    for e in entries:
        out += _varint(e[2])
    for i, e in enumerate(entries):
        prev = entries[i - 1] if i else None
        out += _varint(0 if prev and e[1] == prev[1] + prev[2] else e[1] + 1)
    return _gz(bytes(out))


def build_dirs(entries, root_max=16384 - 127):
    """(root, leaves) bytes: the root alone if it fits, else leaf directories of n entries (n grows until the root
    fits), the root pointing at them (run length 0)."""
    root = serialize_dir(entries)
    if len(root) <= root_max:
        return root, b""
    n = 4096
    while True:
        leaves, rents = bytearray(), []
        for i in range(0, len(entries), n):
            chunk = entries[i:i + n]
            ld = serialize_dir(chunk)
            rents.append((chunk[0][0], len(leaves), len(ld), 0))
            leaves += ld
        root = serialize_dir(rents)
        if len(root) <= root_max:
            return root, bytes(leaves)
        n = int(n * 1.2)


def write_pmtiles(dest, tiles, meta, bounds, tile_type=4):
    """Writes a PMTiles v3 archive. tiles: {(z, x, y): Path or bytes}. Identical tiles are stored once (run-length when
    consecutive). Directory and metadata gzip, tile data as is (WebP). Returns the archive's sha256."""
    if not tiles:
        raise Fail("no tiles to write")
    order = sorted(tiles, key=lambda t: tile_id(*t))
    dest = Path(dest)
    data_tmp = dest.with_name(dest.name + ".data")
    seen, entries, off = {}, [], 0
    with open(data_tmp, "wb") as f:
        for t in order:
            src = tiles[t]
            b = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
            h = hashlib.sha256(b).digest()
            tid = tile_id(*t)
            if h in seen:
                o, ln = seen[h]
                last = entries[-1]
                if last[1] == o and last[0] + last[3] == tid:   # the same bytes as the previous run: extend it
                    entries[-1] = (last[0], last[1], last[2], last[3] + 1)
                    continue
                entries.append((tid, o, ln, 1))
                continue
            f.write(b)
            seen[h] = (off, len(b))
            entries.append((tid, off, len(b), 1))
            off += len(b)
    root, leaves = build_dirs(entries)
    md = _gz(json.dumps(meta, sort_keys=True, separators=(",", ":")).encode())
    zs = [t[0] for t in order]
    ro = 127
    mo = ro + len(root)
    lo = mo + len(md)
    do = lo + len(leaves)
    e7 = [int(round(v * 1e7)) for v in bounds]
    hdr = (b"PMTiles" + bytes([3])
           + struct.pack("<QQQQQQQQQQQ", ro, len(root), mo, len(md), lo, len(leaves), do, off, len(order),
                         len(entries), len(seen))
           + bytes([1, 2, 1, tile_type, min(zs), max(zs)]) + struct.pack("<iiii", *e7)
           + bytes([min(max(zs), max(min(zs), 8))]) + struct.pack("<ii", (e7[0] + e7[2]) // 2, (e7[1] + e7[3]) // 2))
    assert len(hdr) == 127
    hs = hashlib.sha256()
    with open(dest, "wb") as out, open(data_tmp, "rb") as f:
        for part in (hdr, root, md, leaves):
            out.write(part)
            hs.update(part)
        for b in iter(lambda: f.read(1 << 22), b""):
            out.write(b)
            hs.update(b)
    data_tmp.unlink()
    return hs.hexdigest()


def _read_varint(b, i):
    n = s = 0
    while True:
        c = b[i]
        n |= (c & 0x7F) << s
        i += 1
        s += 7
        if not c & 0x80:
            return n, i


def _parse_dir(raw):
    d = gzip.decompress(raw)
    n, i = _read_varint(d, 0)
    cols = []
    for _ in range(4):
        col = []
        for _ in range(n):
            v, i = _read_varint(d, i)
            col.append(v)
        cols.append(col)
    ids, runs, lens, offs = cols
    out, tid = [], 0
    for k in range(n):
        tid += ids[k]
        off = out[-1][1] + out[-1][2] if offs[k] == 0 and k else offs[k] - 1
        out.append((tid, off, lens[k], runs[k]))
    return out


def read_pmtiles(path):
    """(header dict, metadata, {tile_id: bytes}) of a whole archive (tests and small checks; follows leaf dirs)."""
    data = Path(path).read_bytes()
    if data[:7] != b"PMTiles" or data[7] != 3:
        raise Fail("not a PMTiles v3 archive")
    ro, rl, mo, ml, lo, ll, do, dl, na, ne, nc = struct.unpack("<QQQQQQQQQQQ", data[8:96])
    hdr = {"addressed": na, "entries": ne, "contents": nc, "clustered": data[96], "icomp": data[97],
           "tcomp": data[98], "type": data[99], "minzoom": data[100], "maxzoom": data[101]}
    tiles = {}

    def walk(raw):
        for tid, off, ln, run in _parse_dir(raw):
            if run == 0:
                walk(data[lo + off:lo + off + ln])
            else:
                for k in range(run):
                    tiles[tid + k] = data[do + off:do + off + ln]
    walk(data[ro:ro + rl])
    return hdr, json.loads(gzip.decompress(data[mo:mo + ml])), tiles


# ---------- the pin ----------

def set_hash(pin):
    """DEM_SET: the first 12 hex of the sha256 of the pin's base, recipe, tiles and absent cells (canonical JSON)."""
    core = {k: pin.get(k) for k in ("base", "recipe", "tiles", "absent")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def load_pin(path=PIN_FILE):
    try:
        pin = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Fail("data/layers-dem.json missing or not JSON") from None
    tiles, absent = pin.get("tiles"), pin.get("absent")
    if pin.get("base") != BASE or not isinstance(tiles, list) or not isinstance(absent, list) or not tiles:
        raise Fail("data/layers-dem.json: base / tiles / absent malformed")
    ids = set()
    for t in tiles:
        if not (isinstance(t, dict) and set(t) == {"id", "date", "size", "etag"} and CELL_RE.fullmatch(str(t["id"]))
                and re.fullmatch(r"\d{8}", str(t["date"])) and isinstance(t["size"], int) and t["size"] > 0
                and re.fullmatch(r"[0-9a-f]{32}(?:-\d+)?", str(t["etag"])) and t["id"] not in ids):
            raise Fail("data/layers-dem.json: a tile entry is malformed")
        ids.add(t["id"])
    if any(not CELL_RE.fullmatch(str(a)) or a in ids for a in absent):
        raise Fail("data/layers-dem.json: absent cells malformed or also listed as tiles")
    if any(not lake_only(a) for a in absent):
        raise Fail("data/layers-dem.json: an absent cell isn't all open lake (LAKES); only lake cells may lack a tile")
    if any(a not in REVIEWED_ABSENT for a in absent):
        raise Fail("data/layers-dem.json: an absent cell isn't in REVIEWED_ABSENT (docs/layers.md, Absent cells: "
                   "check it by hand first)")
    return pin


def url_of(t):
    return f"{BASE}{t['id']}/USGS_13_{t['id']}_{t['date']}.tif"


def make_pin(dest, bbox, fetch=None):
    """Lists the bucket for every 1-degree cell touching bbox and pins each cell's newest dated tile (maintainers run
    this to refresh the pin; it only reads public listings)."""
    fetch = fetch or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}),
                                                       timeout=60).read().decode())
    tiles, absent = [], []
    for cid in cells_for(bbox):
        xml = fetch(f"{LIST_URL}StagedProducts/Elevation/13/TIFF/historical/{cid}/")
        found = []
        if re.search(r"<IsTruncated>\s*true\s*</IsTruncated>", xml, re.I):
            raise Fail(f"{cid}: the bucket listing is truncated (more than one page); can't pin from it")
        blocks = re.findall(r"<Contents>(.*?)</Contents>", xml, re.S)
        for blk in blocks:
            k = re.search(r"<Key>([^<]+)</Key>", blk).group(1)
            m = re.fullmatch(rf"StagedProducts/Elevation/13/TIFF/historical/{cid}/USGS_13_{cid}_(\d{{8}})\.tif", k)
            if m:
                found.append((m.group(1), int(re.search(r"<Size>(\d+)</Size>", blk).group(1)),
                              re.search(r"<ETag>(?:&quot;|\")?([0-9a-f-]+)", blk).group(1)))
        if found:
            date, size, etag = max(found)
            tiles.append({"id": cid, "date": date, "size": size, "etag": etag})
        elif blocks:   # files there, but none named like a dated tile: the naming changed, never "absent"
            raise Fail(f"{cid}: the listing has {len(blocks)} file(s) but no USGS_13_{cid}_<date>.tif; check the naming")
        else:
            if not lake_only(cid):
                raise Fail(f"{cid}: no USGS tile, but the cell isn't all open lake (LAKES); can't pin it as absent")
            if cid not in REVIEWED_ABSENT:
                raise Fail(f"{cid}: no USGS tile; before pinning it absent, check it by hand and add it to "
                           f"REVIEWED_ABSENT (docs/layers.md, Absent cells)")
            absent.append(cid)
    old = json.loads(Path(dest).read_text(encoding="utf-8")) if Path(dest).exists() else {}
    pin = {"_doc": old.get("_doc", ""), "base": BASE, "recipe": RECIPE, "tiles": tiles, "absent": absent}
    Path(dest).write_text(json.dumps(pin, indent=1) + "\n", encoding="utf-8")
    return pin


# ---------- the build plan (pure) ----------

def area_counties(area, counties):
    if area == "all":
        return sorted(counties)
    if area in AREAS:
        return list(AREAS[area])
    raise Fail("a real dem build takes area test or all")


def plan(area, counties, pin):
    """{counties, rect12, rects{z}, sources[], absent[], packs{fips: rect12}}; Fail if a cell the rectangle touches is
    neither pinned nor known absent."""
    fips = area_counties(area, counties)
    boxes = [counties[f]["bbox"] for f in fips]
    union = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    r12 = rect12(union)
    ll = rect_lonlat(r12, ZMAX)
    by_id = {t["id"]: t for t in pin["tiles"]}
    cells = cells_for(ll)
    missing = [c for c in cells if c not in by_id and c not in pin["absent"]]
    if missing:
        raise Fail(f"{len(missing)} source cell(s) the build area touches aren't in data/layers-dem.json "
                   f"(re-pin: python3 tools/layers_dem.py --pin data/layers-dem.json)")
    packs = {f: rect12(counties[f]["bbox"]) for f in fips}
    for f, pr in packs.items():
        if not (r12[0] <= pr[0] and r12[1] <= pr[1] and pr[2] <= r12[2] and pr[3] <= r12[3]):
            raise Fail(f"pack {f} isn't inside the build rectangle")
    return {"counties": fips, "rect12": r12, "rects": {z: rect_at(r12, z) for z in range(ZMIN, ZMAX + 1)},
            "bounds": ll, "sources": [by_id[c] for c in cells if c in by_id],
            "absent": [c for c in cells if c in pin["absent"]], "packs": packs}


def pack_tiles(pr12, z_lo=PACK_ZMIN, z_hi=ZMAX):
    return [(z, x, y) for z in range(z_lo, z_hi + 1) for x, y in tiles_in(rect_at(pr12, z))]


def tile_path(tdir, z, x, y):
    return Path(tdir) / str(z) / str(x) / f"{y}.webp"


def holes(tdir, rects):
    """Tiles of the rectangle with no file (must be none)."""
    return [(z, x, y) for z, r in rects.items() for x, y in tiles_in(r) if not tile_path(tdir, z, x, y).is_file()]


# ---------- fill / range accounting (pure; the --tiles job reports, build() decides) ----------

SRC_NODATA = -999999.0   # USGS 3DEP's own no-data value (given to the first warp explicitly)
ELEV_MIN, ELEV_MAX = 50.0, 800.0   # metres: anything outside in the build area is a broken source, not terrain
FILL_GAP_MAX_PX = 512    # fill where no source covers the pixel, summed over the county boxes' z12 tiles
STATS = "DEMSTATS "      # the --tiles job's one machine-readable line


def px_rect(ext, m12):
    """A piece's metre box -> [col0, row0, col1, row1) in the z12 mosaic's pixels (origin = the rectangle's top left)."""
    rx = res(ZMAX)
    return [int(round((ext[0] - m12[0]) / rx)), int(round((m12[3] - ext[3]) / rx)),
            int(round((ext[2] - m12[0]) / rx)), int(round((m12[3] - ext[1]) / rx))]


def vrt_sources(xml):
    return len(re.findall(r"<(?:Simple|Complex)Source\b", xml))


def parse_stats(stdout):
    """The --tiles job's STATS line -> {"zooms": {z: {tiles, fill_src, fill_gap, edge, oor}}, "gap_tiles": [[x, y, px]],
    "src_tiles": [[x, y, px]]} (the two lists: z12 tiles only)."""
    lines = [ln[len(STATS):] for ln in stdout.splitlines() if ln.startswith(STATS)]
    if len(lines) != 1:
        raise Fail("the tile job didn't report its fill / range counts")
    try:
        s = json.loads(lines[0])
        s["zooms"] = {int(z): v for z, v in s["zooms"].items()}
        return s
    except (ValueError, KeyError, AttributeError, TypeError):
        raise Fail("the tile job's fill / range report is unreadable") from None


def box_src(s, p):
    """Source no-data pixels in the county boxes' z12 tiles (from the per-tile src_tiles list)."""
    in_boxes = {(x, y) for pr in p["packs"].values() for x, y in tiles_in(pr)}
    lst = s.get("src_tiles")
    return sum(t[2] for t in (lst if isinstance(lst, list) else [])   # tolerant: check_fill judges the shape
               if isinstance(t, list) and len(t) == 3 and all(isinstance(c, int) for c in t)
               and (t[0], t[1]) in in_boxes)


def stats_line(s, p=None):
    z = s["zooms"]
    return ("fill (no-data pixels set to lake level): " + ", ".join(
        f"z{k} {v['fill_src']} source no-data + {v['fill_gap']} no source"
        + (f" ({v['edge']} edge-extended, edge step {v.get('edge_step', 0):g} m over {v.get('edge_seen', 0)} px)"
           if v.get("edge") else "") for k, v in sorted(z.items()))
        + f"; out of {ELEV_MIN:.0f}-{ELEV_MAX:.0f} m: {sum(v['oor'] for v in z.values())} pixel(s)"
        + (f"; county boxes: {box_src(s, p)} source no-data px (max {FILL_SRC_MAX_PX}, {FILL_SRC_TILE_MAX_PX} per tile)"
           if p else ""))


# ---------- pure: the tile job's pixel geometry (the --tiles job uses these; check.py tests them) ----------

def inner_px(z, rect, r12):
    """The z12 rectangle's footprint in zoom z's raster pixels [c0, r0, c1, r1) (origin = rect's top-left). The zooms
    nest, so it falls on whole pixels (TILE >> (12 - z) pixels per z12 tile)."""
    k = TILE >> (ZMAX - z)
    return [r12[0] * k - rect[0] * TILE, r12[1] * k - rect[1] * TILE,
            (r12[2] + 1) * k - rect[0] * TILE, (r12[3] + 1) * k - rect[1] * TILE]


def clamp_index(start, n, lo, hi):
    """Pixel indices start..start+n-1 clamped into [lo, hi): outside the footprint, the nearest edge pixel (edge fill)."""
    return [min(max(i, lo), hi - 1) for i in range(start, start + n)]


def local_box(col, row, box, n=TILE):
    """box [c0, r0, c1, r1) as [a0, b0, a1, b1) inside the n x n tile at (col, row), or None if they don't meet."""
    a0, a1 = max(box[0] - col, 0), min(box[2] - col, n)
    b0, b1 = max(box[1] - row, 0), min(box[3] - row, n)
    return [a0, b0, a1, b1] if a0 < a1 and b0 < b1 else None


def union_px(col, row, boxes, n=TILE):
    """Pixels of the n x n tile at (col, row) covered by the union of boxes (coordinate compression; exact)."""
    loc = [b for b in (local_box(col, row, bx, n) for bx in boxes) if b]
    if not loc:
        return 0
    xs = sorted({v for b in loc for v in (b[0], b[2])})
    area = 0
    for xa, xb in zip(xs, xs[1:]):
        ys = sorted((b[1], b[3]) for b in loc if b[0] <= xa and b[2] >= xb)
        cov, cur = 0, None
        for y0, y1 in ys:
            if cur is None or y0 > cur[1]:
                cov += (cur[1] - cur[0]) if cur else 0
                cur = [y0, y1]
            else:
                cur[1] = max(cur[1], y1)
        cov += (cur[1] - cur[0]) if cur else 0
        area += (xb - xa) * cov
    return area


def split_fill(nbad, bad_inside, col, row, covered, inner, n=TILE):
    """One tile's fill split -> (fill_src, fill_gap, edge). nbad: no-data pixels after edge extension; bad_inside: those
    inside the footprint `inner`. z12 (covered = the warped pieces' pixel boxes): no source = pixels no piece covers
    (the VRT is no-data there, so they are always no-data). z5-11 (covered None): edge = pixels outside the footprint
    (they repeat its nearest edge pixel); no source = those still no-data (the edge pixel itself was), set to lake
    level. Raises if the counts can't be (a broken split must not pass quietly)."""
    ib = local_box(col, row, inner, n)
    inside = (ib[2] - ib[0]) * (ib[3] - ib[1]) if ib else 0
    edge = n * n - inside
    if covered is not None:
        gap = n * n - union_px(col, row, covered, n)
        if gap > nbad or edge:
            raise ValueError(f"fill split: {gap} uncovered pixel(s) but {nbad} no-data, edge {edge}")
        return nbad - gap, gap, 0
    if not 0 <= bad_inside <= nbad or bad_inside > inside or nbad - bad_inside > edge:
        raise ValueError(f"fill split: {nbad} no-data, {bad_inside} inside {inside}, edge {edge}")
    return bad_inside, nbad - bad_inside, edge


def edge_segments(col, row, inner, n=TILE):
    """The footprint's boundary as seen from one tile: for every pixel of this tile that lies just outside the footprint
    `inner` [c0, r0, c1, r1) and next to it, the pixel just inside. [(out_r, out_c, ref_r, ref_c, dr, dc, length)]: the
    out pixels start at (out_r, out_c) in the tile, their inside neighbours at (ref_r, ref_c) in the raster, both
    stepping (dr, dc). Every such raster pixel belongs to exactly one tile, so the tiles together see the whole
    boundary once (edge_seen_expected)."""
    c0, r0, c1, r1 = inner
    segs = []
    for oc, rc in ((c0 - 1, c0), (c1, c1 - 1)):          # columns just left / right of the footprint
        a, b = max(r0, row), min(r1, row + n)
        if col <= oc < col + n and a < b:
            segs.append((a - row, oc - col, a, rc, 1, 0, b - a))
    for orr, rr in ((r0 - 1, r0), (r1, r1 - 1)):          # rows just above / below
        a, b = max(c0, col), min(c1, col + n)
        if row <= orr < row + n and a < b:
            segs.append((orr - row, a - col, rr, a, 0, 1, b - a))
    return segs


def edge_step(segs, out_px, ref_px):
    """(largest |out - inside| in metres, pixels compared) over edge_segments: out_px(r, c) reads the finished tile (after
    the edge copy and the lake fill), ref_px(r, c) the raster just inside the footprint (lake-filled the same way). The
    edge copy makes every pair equal, so the step is exactly 0; lake level beyond the edge shows as a step."""
    worst, seen = 0.0, 0
    for orr, oc, rr, rc, dr, dc, ln in segs:
        for k in range(ln):
            worst = max(worst, abs(out_px(orr + k * dr, oc + k * dc) - ref_px(rr + k * dr, rc + k * dc)))
            seen += 1
    return worst, seen


def edge_seen_expected(p):
    """{z: boundary pixels the tile job must compare} = the footprint's sides that have raster beyond them (0 at z12)."""
    out = {}
    for z, r in p["rects"].items():
        c0, r0, c1, r1 = inner_px(z, r, p["rect12"])
        w, h = (r[2] - r[0] + 1) * TILE, (r[3] - r[1] + 1) * TILE
        out[z] = ((r1 - r0) * ((c0 > 0) + (c1 < w))) + ((c1 - c0) * ((r0 > 0) + (r1 < h)))
    return out


def edge_expected(p):
    """{z: pixels outside the z12 footprint} for a plan: what the tile job must report as edge-extended."""
    r12 = p["rect12"]
    out = {}
    for z, r in p["rects"].items():
        k = TILE >> (ZMAX - z)
        out[z] = len(tiles_in(r)) * TILE * TILE - (r12[2] - r12[0] + 1) * k * (r12[3] - r12[1] + 1) * k
    return out


def check_fill(s, p):
    """Fail closed on what the tiles say. Every zoom reported with every tile and every count; the per-tile z12 lists
    add up to the z12 totals and sit in the z12 rectangle; no elevation outside ELEV_MIN..ELEV_MAX (never clipped
    quietly). z12, in the county boxes: lake-level fill where no source covers the pixel at most FILL_GAP_MAX_PX in all;
    3DEP's own no-data at most FILL_SRC_TILE_MAX_PX per tile and FILL_SRC_MAX_PX in all (baseline 0; no lake-shore
    exemption). z5-11: edge-extended exactly the pixels outside the z12 rectangle, the measured step across its edge
    exactly 0 over every boundary pixel, no lake fill beyond it (fill_gap 0: an absent cell on the edge would need this
    rule changed), and no more no-data inside it than z12's no-data of both kinds allows (an averaged pixel is no-data
    only if all 4^(12-z) z12 pixels under it are)."""
    z = s.get("zooms")
    keys = {"tiles", "fill_src", "fill_gap", "edge", "oor", "edge_seen"}
    if not isinstance(z, dict):
        raise Fail("the tile job's report has no zooms")
    if set(z) != set(p["rects"]):
        raise Fail("the tile job's report doesn't have exactly the plan's zooms")
    want_edge, want_seen = edge_expected(p), edge_seen_expected(p)
    for k, r in p["rects"].items():
        v = z[k]
        if (not isinstance(v, dict) or not keys <= set(v) or not all(isinstance(v[c], int) for c in keys)
                or not isinstance(v.get("edge_step"), (int, float))):
            raise Fail(f"the tile job's report is missing z{k} or one of its counts")
        if v["tiles"] != len(tiles_in(r)):
            raise Fail(f"the tile job's report doesn't cover every z{k} tile ({v['tiles']} of {len(tiles_in(r))})")
        if v["edge"] != want_edge[k]:
            raise Fail(f"z{k}: {v['edge']} edge-extended pixel(s), not the {want_edge[k]} outside the z12 rectangle")
        if v["edge_seen"] != want_seen[k] or v["edge_step"] != 0:
            raise Fail(f"z{k}: the step across the z12 rectangle's edge is {v['edge_step']} m over {v['edge_seen']} "
                       f"pixel(s) (must be 0 over {want_seen[k]}): the edge copy didn't happen")
    lists, r12 = {}, p["rect12"]
    for name, total in (("gap_tiles", "fill_gap"), ("src_tiles", "fill_src")):
        lst = s.get(name)
        if not isinstance(lst, list) or not all(isinstance(t, list) and len(t) == 3 and all(isinstance(c, int) for c in t)
                                                and t[2] > 0 for t in lst):
            raise Fail(f"the tile job's report has no readable {name}")
        if sum(t[2] for t in lst) != z[ZMAX][total] or len({(t[0], t[1]) for t in lst}) != len(lst):
            raise Fail(f"the tile job's {name} don't add up to its z12 {total}")
        if not all(r12[0] <= t[0] <= r12[2] and r12[1] <= t[1] <= r12[3] for t in lst):
            raise Fail(f"the tile job's {name} name a tile outside the z12 rectangle")
        lists[name] = lst
    oor = sum(v["oor"] for v in z.values())
    if oor:
        raise Fail(f"{oor} pixel(s) outside {ELEV_MIN:.0f}-{ELEV_MAX:.0f} m: a broken or misread source (not clipped)")
    for k in range(ZMIN, ZMAX):
        if z[k]["fill_gap"]:
            raise Fail(f"z{k}: {z[k]['fill_gap']} pixel(s) beyond the z12 rectangle set to lake level: the edge pixel "
                       f"they copy is no-data. Likely an absent (open-lake) cell on the rectangle's edge, which this "
                       f"check doesn't allow yet (docs/layers.md, Absent cells), or a broken edge copy / inner_px")
        # an averaged pixel is no-data only if every z12 pixel under it is, of either kind (3DEP no-data or no source)
        cap = (z[ZMAX]["fill_src"] + z[ZMAX]["fill_gap"]) // 4 ** (ZMAX - k)
        if z[k]["fill_src"] > cap:
            raise Fail(f"z{k}: {z[k]['fill_src']} no-data pixel(s) inside the z12 rectangle, more than z12's no-data "
                       f"allows ({cap}): the average from z{k + 1} lost data (a GDAL or nodata-setting problem)")
    in_boxes = {(x, y) for pr in p["packs"].values() for x, y in tiles_in(pr)}
    gap = sum(n for x, y, n in lists["gap_tiles"] if (x, y) in in_boxes)
    if gap > FILL_GAP_MAX_PX:
        raise Fail(f"{gap} pixel(s) in the county boxes have no source tile at all (filled at lake level); "
                   f"only 3DEP's own no-data (lake water) may be filled there")
    big = [n for x, y, n in lists["src_tiles"] if (x, y) in in_boxes and n > FILL_SRC_TILE_MAX_PX]
    if big:
        raise Fail(f"{len(big)} z12 tile(s) in the county boxes have more than {FILL_SRC_TILE_MAX_PX} source no-data "
                   f"pixel(s) each (most {max(big)}): a hole in a 3DEP source")
    total = box_src(s, p)
    if total > FILL_SRC_MAX_PX:
        raise Fail(f"{total} source no-data pixel(s) in the county boxes (more than {FILL_SRC_MAX_PX}; the Dec 6 "
                   f"statewide build had 0): a hole or a new edition in a 3DEP source")


# ---------- the build (CI: host Python + docker GDAL) ----------

def _docker(image, work, args, check_out=False):
    cmd = ["docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "-e", "GDAL_PAM_ENABLED=NO", "-e", "GDAL_NUM_THREADS=ALL_CPUS", "-e", "GDAL_CACHEMAX=2048",
           "-v", f"{work}:/work", "-v", f"{Path(__file__).resolve().parent}:/tools:ro", image, *args]
    return gdal_result(args[0], subprocess.run(cmd, capture_output=True, text=True))


def gdal_result(name, r):
    """A finished GDAL call: red on a non-zero exit, and on any ERROR line even at exit 0 (GDAL can print an error and
    still exit 0, e.g. a failed block read in a warp); Warning lines are logged (count + first three). Returns stdout."""
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-5:]
        raise Fail(f"{name} failed (exit {r.returncode}): " + " | ".join(t[:200] for t in tail))
    noisy = gdal_noise((r.stderr or "") + "\n" + (r.stdout or ""))
    errors = [t for t in noisy if re.search(r"\bERROR\b", t)]
    if errors:
        raise Fail(f"{name} printed {len(errors)} ERROR line(s) (exit 0): " + " | ".join(t[:200] for t in errors[:3]))
    if noisy:
        log(f"{name}: {len(noisy)} Warning line(s), first: " + " | ".join(t[:200] for t in noisy[:3]))
    return r.stdout


def gdal_noise(text):
    """The Warning / ERROR lines a GDAL call printed (it can print them and still exit 0)."""
    return [ln.strip() for ln in text.splitlines() if re.search(r"\bWarning\b|\bERROR\b", ln)]


def download(t, dest, tries=4, opener=None, pause=time.sleep):
    """One pinned source tile; size and ETag must match the pin. 403 / 404 aren't retried (the pinned dated file is
    gone or moved: re-pin); other HTTP errors, broken connections and short reads are, up to `tries` times."""
    u = url_of(t)
    opener = opener or (lambda req: urllib.request.urlopen(req, timeout=120))
    last = ""
    for i in range(tries):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": UA})
            with opener(req) as r, open(dest, "wb") as f:
                etag = (r.headers.get("ETag") or "").strip('"')
                if etag != t["etag"] or int(r.headers.get("Content-Length") or -1) != t["size"]:
                    raise Fail(f"source {t['id']} ({t['date']}) changed upstream (ETag / size differ from the pin); "
                               f"re-pin")
                shutil.copyfileobj(r, f, 1 << 22)
            if os.path.getsize(dest) != t["size"]:
                raise OSError("short read")
            return
        except Fail:
            raise
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise Fail(f"source {t['id']} ({t['date']}): HTTP {e.code} from the USGS bucket; the pinned file is "
                           f"gone or moved: re-pin (python3 tools/layers_dem.py --pin data/layers-dem.json)") from None
            last = f"HTTP {e.code}"
        except (OSError, ValueError, http.client.HTTPException) as e:
            last = type(e).__name__
        if i < tries - 1:
            pause(5 * 2 ** i)
    raise Fail(f"source {t['id']}: download failed after {tries} tries ({last})")


def verify_archive(path, expected=None):
    """Our own check of a written archive (go-pmtiles verify can log "Invalid" and still exit 0): walks every directory
    and leaf, and every tile entry must lie inside the tile data section, ids must increase, the header's sections must
    be in order (root, metadata, leaves, data) and its counts (tiles, entries, distinct contents) must match, and (given `expected`, a set of tile ids) the addressed tile ids must be exactly that set. Contents
    are counted by (offset, length); one offset with two lengths is an error. Reads only the header and directories.
    Returns the number of addressed tiles."""
    with open(path, "rb") as f:
        hdr = f.read(127)
        if len(hdr) < 127 or hdr[:7] != b"PMTiles" or hdr[7] != 3:
            raise Fail(f"{Path(path).name}: not a PMTiles v3 archive")
        ro, rl, mo, ml, lo, ll, do, dl, na, ne, nc = struct.unpack("<QQQQQQQQQQQ", hdr[8:96])
        size = os.fstat(f.fileno()).st_size
        if do + dl != size or ro < 127 or ro + rl > mo or mo + ml > lo or lo + ll > do:
            raise Fail(f"{Path(path).name}: header sections don't add up to the file")
        f.seek(ro)
        root = f.read(rl)
        f.seek(lo)
        leaves = f.read(ll)
    addressed = entries = 0
    last_id = -1
    bad, contents, ids = [], {}, set()

    def walk(raw, depth):
        nonlocal addressed, entries, last_id
        for tid, off, ln, run in _parse_dir(raw):
            if run == 0:
                if depth or off + ln > len(leaves):
                    bad.append("leaf pointer outside the leaf section")
                    continue
                walk(leaves[off:off + ln], depth + 1)
                continue
            if tid <= last_id or ln == 0 or off + ln > dl:
                bad.append(f"tile {tid} at {off}+{ln} outside the tile data ({dl}) or out of order")
            last_id = tid + run - 1
            addressed += run
            entries += 1
            if contents.setdefault(off, ln) != ln:
                bad.append(f"tile data at {off} addressed with two lengths ({contents[off]}, {ln})")
            if expected is not None:
                ids.update(range(tid, tid + run))
    walk(root, 0)
    if bad:
        raise Fail(f"{Path(path).name}: {len(bad)} bad directory entr(y/ies), first: {bad[0]}")
    if addressed != na or entries != ne or len(contents) != nc:
        raise Fail(f"{Path(path).name}: the header counts ({na} tiles, {ne} entries, {nc} contents) don't match the "
                   f"directories ({addressed}, {entries}, {len(contents)})")
    if expected is not None and ids != set(expected):
        raise Fail(f"{Path(path).name}: the archive addresses {len(ids - set(expected))} tile(s) it wasn't given and "
                   f"misses {len(set(expected) - ids)}")
    return addressed


def pmtiles_cli_verify(pm, path):
    """The pinned go-pmtiles verify. v1.31.2 can print "Invalid: ..." and still exit 0, so its output is read too."""
    r = subprocess.run([pm, "verify", str(path)], capture_output=True, text=True)
    text = (r.stderr or "") + "\n" + (r.stdout or "")
    if r.returncode != 0 or re.search(r"invalid", text, re.I):
        tail = [t for t in text.strip().splitlines() if t.strip()][-5:]
        raise Fail(f"pmtiles verify rejected {Path(path).name}: " + " | ".join(t[:200] for t in tail))


def piece_extent(cid, r12):
    """The source cell (plus one pixel) on the z12 pixel grid, cut to the build rectangle: (xmin, ymin, xmax, ymax) m."""
    w, s, e, n = cell_bbox(cid)
    rx = res(ZMAX)
    to_px = lambda m: (m + HALF) / rx
    gx0, gy0, gx1, gy1 = rect_merc(r12, ZMAX)
    mx0 = lon2x(w, 0) * 2 * HALF - HALF
    mx1 = lon2x(e, 0) * 2 * HALF - HALF
    my1 = HALF - lat2y(n, 0) * 2 * HALF
    my0 = HALF - lat2y(s, 0) * 2 * HALF
    px0 = max(math.floor(to_px(mx0)) - 1, round(to_px(gx0)))
    px1 = min(math.ceil(to_px(mx1)) + 1, round(to_px(gx1)))
    py0 = max(math.floor(to_px(my0)) - 1, round(to_px(gy0)))
    py1 = min(math.ceil(to_px(my1)) + 1, round(to_px(gy1)))
    if px0 >= px1 or py0 >= py1:
        return None
    return tuple(-HALF + p * rx for p in (px0, py0, px1, py1))


def build(area, out, env=os.environ, counties=None, now=None):
    """The real DEM build into out/ (empty). Returns (entry without area/stub, files [(name, size, sha256)])."""
    pin = load_pin()
    set12 = set_hash(pin)
    if env.get("DEM_SET", "").strip() != set12:
        raise Fail(f"DEM_SET in layers.yml doesn't match data/layers-dem.json (set {set12}); update the pin together")
    if pin["recipe"] != RECIPE:
        raise Fail("data/layers-dem.json's recipe isn't this build's RECIPE; re-pin")
    image = env.get("GDAL_IMAGE", "").strip()
    if not IMAGE_RE.fullmatch(image):
        raise Fail("GDAL_IMAGE must be pinned by digest (name:tag@sha256:<64 hex>)")
    if counties is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import map_data
        counties = map_data.load_counties()[0]
    p = plan(area, counties, pin)
    pm = shutil.which("pmtiles") or ""
    if not pm:
        raise Fail("the pinned pmtiles CLI isn't on PATH (layers.yml installs it)")
    out = Path(out)
    work = out.parent / (out.name + "-work")
    if work.exists():
        shutil.rmtree(work)
    (work / "src").mkdir(parents=True)
    (work / "z12").mkdir()
    t0 = time.time()
    n12 = len(tiles_in(p["rect12"]))
    log(f"dem build, area {area}: {len(p['counties'])} county pack(s), {len(p['sources'])} source tile(s), "
        f"{len(p['absent'])} open-lake cell(s), {n12} z12 tiles, "
        f"{sum(len(tiles_in(r)) for r in p['rects'].values())} tiles z{ZMIN}-{ZMAX}")
    _docker(image, work, ["gdalinfo", "--version"])
    fmts = _docker(image, work, ["gdalinfo", "--formats"])
    if not re.search(r"^\s*WEBP\s.*rw", fmts, re.M):
        raise Fail("the GDAL image has no WEBP driver with write support")

    # 1. sources -> z12 pieces on the tile pixel grid (download the next one while warping this one)
    srcs = p["sources"]
    pieces, covered = [], []   # covered: each piece's pixel box in the z12 mosaic (for the fill accounting)
    m12 = rect_merc(p["rect12"], ZMAX)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(download, srcs[0], work / "src" / "0.tif") if srcs else None
        for i, t in enumerate(srcs):
            fut.result()
            nxt = pool.submit(download, srcs[i + 1], work / "src" / f"{i + 1}.tif") if i + 1 < len(srcs) else None
            ext = piece_extent(t["id"], p["rect12"])
            if ext:
                ts = time.time()
                _docker(image, work, [
                    "gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", "-te", *[repr(v) for v in ext],
                    "-tr", repr(res(ZMAX)), repr(res(ZMAX)), "-r", "bilinear", "-ot", "Float32",
                    "-srcnodata", str(SRC_NODATA), "-dstnodata", str(NODATA), "-multi", "-wo", "NUM_THREADS=ALL_CPUS", "-wm", "1024",
                    "-co", "TILED=YES", "-co", "BLOCKXSIZE=512", "-co", "BLOCKYSIZE=512", "-co", "COMPRESS=DEFLATE",
                    "-co", "PREDICTOR=3", "-co", "ZLEVEL=1", "-co", "BIGTIFF=YES",
                    f"/work/src/{i}.tif", f"/work/z12/{t['id']}.tif"])
                pieces.append(f"/work/z12/{t['id']}.tif")
                covered.append(px_rect(ext, m12))
                log(f"source {i + 1}/{len(srcs)} {t['id']} ({t['size'] >> 20} MB) warped in {time.time() - ts:.0f} s")
            (work / "src" / f"{i}.tif").unlink()
            fut = nxt
    if not pieces:
        raise Fail("no source tile covers the build area")
    _docker(image, work, ["gdalbuildvrt", "-q", "-te", *[repr(v) for v in m12], "-tr", repr(res(ZMAX)),
                          repr(res(ZMAX)), "-srcnodata", str(NODATA), "-vrtnodata", str(NODATA), "/work/z12.vrt",
                          *pieces])
    n_vrt = vrt_sources((work / "z12.vrt").read_text(encoding="utf-8"))
    if n_vrt != len(pieces):
        raise Fail(f"the z12 mosaic holds {n_vrt} source(s), not the {len(pieces)} warped piece(s)")
    rasters = {ZMAX: "/work/z12.vrt"}
    log(f"z12 mosaic ready ({time.time() - t0:.0f} s)")
    # 2. z11..z5: averaged from the zoom above, on each zoom's own rectangle
    for z in range(ZMAX - 1, ZMIN - 1, -1):
        mz = rect_merc(p["rects"][z], z)
        _docker(image, work, [
            "gdalwarp", "-q", "-overwrite", "-te", *[repr(v) for v in mz], "-tr", repr(res(z)), repr(res(z)),
            "-r", "average", "-srcnodata", str(NODATA), "-dstnodata", str(NODATA), "-multi", "-wo",
            "NUM_THREADS=ALL_CPUS", "-wm", "1024", "-co", "TILED=YES", "-co", "BLOCKXSIZE=512", "-co",
            "BLOCKYSIZE=512", "-co", "COMPRESS=DEFLATE", "-co", "PREDICTOR=3", "-co", "ZLEVEL=1", "-co", "BIGTIFF=YES",
            rasters[z + 1], f"/work/z{z}.tif"])
        rasters[z] = f"/work/z{z}.tif"
    log(f"z{ZMIN}-z{ZMAX - 1} averaged ({time.time() - t0:.0f} s)")
    # 3. tiles (in the container: numpy + GDAL's WEBP driver)
    tplan = {"out": "/work/tiles", "covered": covered,
             "zooms": {str(z): {"raster": rasters[z], "rect": list(p["rects"][z]),
                                "origin": list(rect_merc(p["rects"][z], z)[::3]),
                                "inner": inner_px(z, p["rects"][z], p["rect12"])} for z in p["rects"]}}
    (work / "plan.json").write_text(json.dumps(tplan), encoding="utf-8")
    tout = _docker(image, work, ["python3", "/tools/layers_dem.py", "--tiles", "/work/plan.json"])
    log("\n".join(ln for ln in tout.strip().splitlines() if not ln.startswith(STATS)))
    tdir = work / "tiles"
    gone = holes(tdir, p["rects"])
    if gone:
        raise Fail(f"{len(gone)} tile(s) of the rectangle weren't written (holes)")
    stats = parse_stats(tout)
    try:
        check_fill(stats, p)
    finally:   # the counts are logged either way (stats_line can't raise on a malformed report)
        log(stats_line(stats, p))
    for z in range(ZMIN, ZMAX + 1):
        if z != ZMAX:
            Path(work / f"z{z}.tif").unlink(missing_ok=True)
    shutil.rmtree(work / "z12", ignore_errors=True)
    log(f"tiles written ({time.time() - t0:.0f} s)")
    # 4. archives
    set_name = f"dem-{set12}"
    (out / set_name).mkdir(parents=True, exist_ok=True)
    files = []

    def archive(stem, keys, bounds, what):
        tmp = out / set_name / f"{stem}.tmp"
        meta = {"name": f"WI Shooting Hours elevation ({what})", "attribution": CREDIT, "encoding": "terrarium",
                "format": "webp", "type": "baselayer", "tileSize": TILE, "set": set_name,
                "description": "USGS 3DEP 1/3 arc-second, Terrarium RGB, lossless WebP; public domain",
                "bounds": [round(v, 6) for v in bounds], "minzoom": min(k[0] for k in keys),
                "maxzoom": max(k[0] for k in keys)}
        h = write_pmtiles(tmp, {k: tile_path(tdir, *k) for k in keys}, meta, bounds)
        name = f"{set_name}/{stem}-{h[:12]}.pmtiles"
        tmp.rename(out / name)
        if verify_archive(out / name, {tile_id(*k) for k in keys}) != len(keys):
            raise Fail(f"{name}: the archive doesn't address every tile it was given")
        pmtiles_cli_verify(pm, out / name)
        files.append((name, (out / name).stat().st_size, h))
        return {"file": name, "size": files[-1][1], "sha256": h}

    all_keys = [(z, x, y) for z, r in p["rects"].items() for x, y in tiles_in(r)]
    main = archive("dem", all_keys, p["bounds"], area)
    packs = {}
    for f in p["counties"]:
        pr = p["packs"][f]
        packs[f] = archive(f"pack-{f}", pack_tiles(pr), rect_lonlat(pr, ZMAX), f"county {f}")
    shutil.rmtree(work, ignore_errors=True)
    total = sum(s for _, s, _ in files)
    log(f"dem archives: 1 + {len(packs)} pack(s), {total / 1e6:.0f} MB (statewide file {main['size'] / 1e6:.0f} MB, "
        f"largest pack {max((v['size'] for v in packs.values()), default=0) / 1e6:.1f} MB) in {time.time() - t0:.0f} s")
    entry = {"set": set_name, "credit": CREDIT, "encoding": "terrarium", "tile": TILE, "min": ZMIN, "max": ZMAX,
             **main, "packs": packs}
    return entry, files


# ---------- inside the container: rasters -> Terrarium lossless WebP tiles ----------

def _encode_rows(job):
    import numpy as np
    from osgeo import gdal
    gdal.UseExceptions()
    z, raster, rect, origin, y, out, covered, inner = job
    ds = gdal.Open(raster)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    nd = band.GetNoDataValue()
    q = quantum(z)
    mem = gdal.GetDriverByName("MEM")
    webp = gdal.GetDriverByName("WEBP")
    first = None
    st = {"tiles": 0, "fill_src": 0, "fill_gap": 0, "edge": 0, "oor": 0, "edge_step": 0.0, "edge_seen": 0,
          "gap_tiles": [], "src_tiles": []}
    for x in range(rect[0], rect[2] + 1):
        tx0 = origin[0] + (x - rect[0]) * TILE * gt[1]
        ty0 = origin[1] - (y - rect[1]) * TILE * abs(gt[5])
        col = int(round((tx0 - gt[0]) / gt[1]))
        row = int(round((gt[3] - ty0) / abs(gt[5])))
        # edge fill (LY3b): pixels outside the z12 rectangle's footprint repeat its nearest edge pixel, never lake level
        # (lake level there drew a 120-240 m false cliff against the land beyond the rectangle at z5-11)
        cols, rows = clamp_index(col, TILE, inner[0], inner[2]), clamp_index(row, TILE, inner[1], inner[3])
        if cols[0] == col and cols[-1] == col + TILE - 1 and rows[0] == row and rows[-1] == row + TILE - 1:
            a = band.ReadAsArray(col, row, TILE, TILE).astype(np.float64)
        else:
            win = band.ReadAsArray(cols[0], rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1)
            a = win.astype(np.float64)[np.ix_(np.array(rows) - rows[0], np.array(cols) - cols[0])]
        bad = ~np.isfinite(a) | (a <= -9999)
        if nd is not None:
            bad |= a == nd
        nbad = int(np.count_nonzero(bad))
        ib = local_box(col, row, inner)
        bad_in = int(np.count_nonzero(bad[ib[1]:ib[3], ib[0]:ib[2]])) if ib else 0
        oor = ~bad & ((a < ELEV_MIN) | (a > ELEV_MAX))
        st["oor"] += int(np.count_nonzero(oor[ib[1]:ib[3], ib[0]:ib[2]])) if ib else 0   # edge pixels are copies
        src, gap, edge = split_fill(nbad, bad_in, col, row, covered, inner)
        st["fill_src"] += src
        st["fill_gap"] += gap
        st["edge"] += edge
        if covered is not None and gap:
            st["gap_tiles"].append([x, y, gap])
        if covered is not None and src:
            st["src_tiles"].append([x, y, src])
        a[bad] = fill_for(z, y)
        # measure the edge copy on the finished pixels: each pixel just outside the footprint against the raster pixel
        # just inside it (read again here, lake-filled the same way); must be exactly 0 (check_fill)
        segs, refs = edge_segments(col, row, inner), {}
        for orr, oc, rr, rc, dr, dc, ln in segs:
            ref = band.ReadAsArray(rc, rr, ln if dc else 1, ln if dr else 1).astype(np.float64).ravel()
            rbad = ~np.isfinite(ref) | (ref <= -9999)
            if nd is not None:
                rbad |= ref == nd
            ref[rbad] = fill_for(z, rect[1] + rr // TILE)
            for k in range(ln):
                refs[(rr + k * dr, rc + k * dc)] = float(ref[k])
        step, seen = edge_step(segs, lambda r_, c_: float(a[r_, c_]), lambda r_, c_: refs[(r_, c_)])
        st["edge_step"] = max(st["edge_step"], step)
        st["edge_seen"] += seen
        v = np.clip(np.round(a / q) * q + 32768.0, 0, 65535.99)
        fl = np.floor(v)
        r = (fl // 256).astype(np.uint8)
        g = (fl - (fl // 256) * 256).astype(np.uint8)
        b = np.floor((v - fl) * 256).astype(np.uint8)
        m = mem.Create("", TILE, TILE, 3, gdal.GDT_Byte)
        for i, c in enumerate((r, g, b)):
            m.GetRasterBand(i + 1).WriteArray(c)
        vp = f"/vsimem/t{z}_{x}_{y}.webp"
        w = webp.CreateCopy(vp, m, options=["LOSSLESS=YES"])
        w = m = None   # close both: the WebP bytes are complete only once closed
        if first is None:   # lossless really is lossless: decode it back
            back = gdal.Open(vp).ReadAsArray()
            if not (np.array_equal(back[0], r) and np.array_equal(back[1], g) and np.array_equal(back[2], b)):
                raise RuntimeError("WebP round trip changed the pixels (not lossless)")   # Exception: the Pool re-raises it
            first = True
        vst = gdal.VSIStatL(vp)
        f = gdal.VSIFOpenL(vp, "rb")
        data = gdal.VSIFReadL(1, vst.size, f)
        gdal.VSIFCloseL(f)
        gdal.Unlink(vp)
        d = Path(out) / str(z) / str(x)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{y}.webp").write_bytes(data)
        st["tiles"] += 1
    return z, st


def tiles_main(plan_path):
    """The container side: every tile of every zoom, then one STATS line (per-zoom tile / fill / edge / range counts and
    the z12 tiles with fill, split by kind) that build() parses and checks."""
    import multiprocessing
    tp = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    jobs = []
    for z, zp in tp["zooms"].items():
        r = zp["rect"]
        for y in range(r[1], r[3] + 1):
            jobs.append((int(z), zp["raster"], r, zp["origin"], y, tp["out"],
                         tp["covered"] if int(z) == ZMAX else None, zp["inner"]))
    zooms, gap_tiles, src_tiles = {}, [], []
    with multiprocessing.Pool(os.cpu_count() or 2) as pool:
        for z, st in pool.imap_unordered(_encode_rows, jobs):
            agg = zooms.setdefault(str(z), {"tiles": 0, "fill_src": 0, "fill_gap": 0, "edge": 0, "oor": 0,
                                            "edge_seen": 0, "edge_step": 0.0})
            for k in agg:
                agg[k] = max(agg[k], st[k]) if k == "edge_step" else agg[k] + st[k]
            gap_tiles += st["gap_tiles"]
            src_tiles += st["src_tiles"]
    print(f"{sum(v['tiles'] for v in zooms.values())} Terrarium WebP tiles written over {len(zooms)} zooms")
    print(STATS + json.dumps({"zooms": zooms, "gap_tiles": sorted(gap_tiles), "src_tiles": sorted(src_tiles)},
                             separators=(",", ":")))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pin", metavar="FILE")
    g.add_argument("--set", action="store_true")
    g.add_argument("--tiles", metavar="PLAN")
    a = ap.parse_args(argv)
    try:
        if a.tiles:
            tiles_main(a.tiles)
        elif a.set:
            print(set_hash(load_pin()))
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import map_data
            cos = map_data.load_counties()[0]
            p = make_pin(a.pin, rect_lonlat(rect12((min(c["bbox"][0] for c in cos.values()),
                                                    min(c["bbox"][1] for c in cos.values()),
                                                    max(c["bbox"][2] for c in cos.values()),
                                                    max(c["bbox"][3] for c in cos.values()))), ZMAX))
            print(f"pinned {len(p['tiles'])} tile(s), {len(p['absent'])} absent cell(s); DEM_SET {set_hash(p)}")
        return 0
    except Fail as e:
        print(f"::error::map layers dem: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
