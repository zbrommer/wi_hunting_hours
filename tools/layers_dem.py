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
     LY2). Pixels with no source (open lake, outside the pinned tiles) get the nearest Great Lake's surface (fill_for).
  3. Each source is downloaded over plain HTTPS (no AWS rights; size and ETag checked against the pin), warped to Web
     Mercator on the z12 pixel grid (bilinear) and deleted; z11..z5 are averaged from the zoom above. GDAL runs in the
     pinned container (GDAL_IMAGE, by digest) with --network none.
  4. Tiles: quantized (0.25 m at z11-12, 1 m below), Terrarium RGB, lossless WebP (the first tile is decoded back and
     must match exactly).
  5. PMTiles v3 (written here, stdlib: Hilbert tile ids, run-length + deduplicated tiles, gzip directories with leaf
     directories when the root is too big), then `pmtiles verify` (pinned go-pmtiles) on every archive.
Logs: counts, sizes, timings and public USGS tile ids only.

    python3 tools/layers_dem.py --pin data/layers-dem.json      # refresh the pin from the bucket listing (maintainers)
    python3 tools/layers_dem.py --set                           # print DEM_SET for the current pin
    (inside the container) python3 /tools/layers_dem.py --tiles PLAN.json
"""
import argparse, concurrent.futures, gzip, hashlib, json, math, os, re, shutil, struct, subprocess, sys, time
import urllib.request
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
RECIPE = {"v": 1, "encoding": "terrarium", "format": "webp-lossless", "tile": TILE, "min": ZMIN, "max": ZMAX,
          "pack_min": PACK_ZMIN, "quantum_m": {"5-10": 1.0, "11-12": 0.25},
          "fill_m": {"michigan": FILL_M, "superior": FILL_SUPERIOR, "split_lat": SPLIT_LAT},
          "resampling": {"12": "bilinear", "5-11": "average"}, "margin_z12_tiles": 1}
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
        for blk in re.findall(r"<Contents>(.*?)</Contents>", xml, re.S):
            k = re.search(r"<Key>([^<]+)</Key>", blk).group(1)
            m = re.fullmatch(rf"StagedProducts/Elevation/13/TIFF/historical/{cid}/USGS_13_{cid}_(\d{{8}})\.tif", k)
            if m:
                found.append((m.group(1), int(re.search(r"<Size>(\d+)</Size>", blk).group(1)),
                              re.search(r"<ETag>(?:&quot;|\")?([0-9a-f-]+)", blk).group(1)))
        if found:
            date, size, etag = max(found)
            tiles.append({"id": cid, "date": date, "size": size, "etag": etag})
        else:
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


# ---------- the build (CI: host Python + docker GDAL) ----------

def _docker(image, work, args, check_out=False):
    cmd = ["docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "-e", "GDAL_PAM_ENABLED=NO", "-e", "GDAL_NUM_THREADS=ALL_CPUS", "-e", "GDAL_CACHEMAX=2048",
           "-v", f"{work}:/work", "-v", f"{Path(__file__).resolve().parent}:/tools:ro", image, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-5:]
        raise Fail(f"{args[0]} failed (exit {r.returncode}): " + " | ".join(t[:200] for t in tail))
    return r.stdout


def download(t, dest, tries=4):
    """One pinned source tile; size and ETag must match the pin."""
    u = url_of(t)
    for i in range(tries):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                etag = (r.headers.get("ETag") or "").strip('"')
                if etag != t["etag"] or int(r.headers.get("Content-Length") or -1) != t["size"]:
                    raise Fail(f"source {t['id']} ({t['date']}) changed upstream (ETag / size differ from the pin)")
                shutil.copyfileobj(r, f, 1 << 22)
            if os.path.getsize(dest) != t["size"]:
                raise OSError("short read")
            return
        except Fail:
            raise
        except (OSError, ValueError) as e:
            if i == tries - 1:
                raise Fail(f"source {t['id']}: download failed after {tries} tries ({type(e).__name__})") from None
            time.sleep(5 * 2 ** i)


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
    pieces = []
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
                    "-dstnodata", str(NODATA), "-multi", "-wo", "NUM_THREADS=ALL_CPUS", "-wm", "1024",
                    "-co", "TILED=YES", "-co", "BLOCKXSIZE=512", "-co", "BLOCKYSIZE=512", "-co", "COMPRESS=DEFLATE",
                    "-co", "PREDICTOR=3", "-co", "ZLEVEL=1", "-co", "BIGTIFF=YES",
                    f"/work/src/{i}.tif", f"/work/z12/{t['id']}.tif"])
                pieces.append(f"/work/z12/{t['id']}.tif")
                log(f"source {i + 1}/{len(srcs)} {t['id']} ({t['size'] >> 20} MB) warped in {time.time() - ts:.0f} s")
            (work / "src" / f"{i}.tif").unlink()
            fut = nxt
    if not pieces:
        raise Fail("no source tile covers the build area")
    m12 = rect_merc(p["rect12"], ZMAX)
    _docker(image, work, ["gdalbuildvrt", "-q", "-te", *[repr(v) for v in m12], "-tr", repr(res(ZMAX)),
                          repr(res(ZMAX)), "-srcnodata", str(NODATA), "-vrtnodata", str(NODATA), "/work/z12.vrt",
                          *pieces])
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
    tplan = {"out": "/work/tiles", "zooms": {str(z): {"raster": rasters[z], "rect": list(p["rects"][z]),
                                                      "origin": list(rect_merc(p["rects"][z], z)[::3])}
                                             for z in p["rects"]}}
    (work / "plan.json").write_text(json.dumps(tplan), encoding="utf-8")
    log(_docker(image, work, ["python3", "/tools/layers_dem.py", "--tiles", "/work/plan.json"]).strip())
    tdir = work / "tiles"
    gone = holes(tdir, p["rects"])
    if gone:
        raise Fail(f"{len(gone)} tile(s) of the rectangle weren't written (holes)")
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
        r = subprocess.run([pm, "verify", str(out / name)], capture_output=True, text=True)
        if r.returncode != 0:
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-5:]
            raise Fail(f"pmtiles verify failed on {name}: " + " | ".join(t[:200] for t in tail))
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
    z, raster, rect, origin, y, out = job
    ds = gdal.Open(raster)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    nd = band.GetNoDataValue()
    q = quantum(z)
    mem = gdal.GetDriverByName("MEM")
    webp = gdal.GetDriverByName("WEBP")
    n, first = 0, None
    for x in range(rect[0], rect[2] + 1):
        tx0 = origin[0] + (x - rect[0]) * TILE * gt[1]
        ty0 = origin[1] - (y - rect[1]) * TILE * abs(gt[5])
        col = int(round((tx0 - gt[0]) / gt[1]))
        row = int(round((gt[3] - ty0) / abs(gt[5])))
        a = band.ReadAsArray(col, row, TILE, TILE).astype(np.float64)
        bad = ~np.isfinite(a) | (a <= -9999)
        if nd is not None:
            bad |= a == nd
        a[bad] = fill_for(z, y)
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
        st = gdal.VSIStatL(vp)
        f = gdal.VSIFOpenL(vp, "rb")
        data = gdal.VSIFReadL(1, st.size, f)
        gdal.VSIFCloseL(f)
        gdal.Unlink(vp)
        d = Path(out) / str(z) / str(x)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{y}.webp").write_bytes(data)
        n += 1
    return n


def tiles_main(plan_path):
    import multiprocessing
    tp = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    jobs = []
    for z, zp in tp["zooms"].items():
        r = zp["rect"]
        for y in range(r[1], r[3] + 1):
            jobs.append((int(z), zp["raster"], r, zp["origin"], y, tp["out"]))
    with multiprocessing.Pool(os.cpu_count() or 2) as pool:
        n = sum(pool.imap_unordered(_encode_rows, jobs))
    print(f"{n} Terrarium WebP tiles written over {len(tp['zooms'])} zooms")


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
