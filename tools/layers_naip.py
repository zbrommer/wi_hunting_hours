#!/usr/bin/env python3
"""The Satellite / Hybrid layer's aerial photos (card LY5; docs/layers.md, "Photo build"): USDA NAIP 2024 (0.6 m, public
domain) -> 256 px WebP tiles z5-16 -> PMTiles archives. Called by layers.yml (what=naip), never by hand in CI.

Archives (all in the set folder naip2024-<NAIP_SET>/, names end in the first 12 hex of their sha256):
  low    z5-14 for the build area, from the photos' 4.8 m overview; plus one Save pack z8-14 per county of the area.
  chunk  z15-16 for one whole z9 tile (about 55 km square), from the 1.2 m overview. A chunk is the same whatever the
         area, so the ones the Jackson pilot made are kept by the statewide run.
  close  z17 for one z9 tile (LY5c), from the full 0.6 m photos: z17-9-<x>-<y>, its own file beside the chunk. Built
         only on request (area pilot-z17 or all-z17), onto photos of the same set that are already published; low, packs
         and chunks are never rebuilt or renamed for it, and a plain pilot / all run never builds it.
A chunk that failed is simply not in the index's "chunks": its key is listed in "missing" (a recorded gap) and the page
draws z14 there. Steps, one per CI job:
  --plan    reads the live public index.json: which chunks (and low) of this area the set still lacks -> job outputs.
  --low / --chunk 9-X-Y (z17-9-X-Y = its close-up file)   builds one part folder: the archives + part.json. No AWS
            rights, no secrets.
  --join    checks the parts and writes layer.json for tools/layers_s3.py --publish (which merges it into the live index).

Source: data/layers-naip.json pins every photo of the state (name, size, ETag: one per 3.75-minute quarter quad).
NAIP_SET (layers.yml env) must equal set_hash() of that file: ids + sizes + RECIPE. The ETag isn't hashed, so a host that
re-uploads the same photos needs a new pin but keeps the set (and every chunk already published).
Each photo is a cloud-optimized GeoTIFF with its overviews stored in one piece each, so a job reads only the header and
the one overview it needs (two HTTPS range reads, If-Match the pinned ETag) into a sparse file of the original size: the
rest stays a hole, and a read that strays into it fails to decompress. A close-up job reads the full-size picture the
same way, and of a photo that only partly lies in its z9 tile just the rows it needs. GDAL (GDAL_IMAGE, by digest) runs on those files
with --network none. Reads are anonymous; if the host ever wants a token, the public anonymous SAS token is fetched and
masked in the log first.
Checks: every tile the photos should cover is written, no pixel inside the covered area is empty (HOLE_MAX_PX), our own
directory walk and `pmtiles verify` pass. Logs: counts, sizes, timings, chunk keys and public photo names only.

    python3 tools/layers_naip.py --pin data/layers-naip.json   # refresh the pin from the public listing (maintainers)
    python3 tools/layers_naip.py --set                         # print NAIP_SET for the current pin
    (inside the container) python3 -I /tools/layers_naip.py --tiles JOB.json
"""
import argparse, concurrent.futures, hashlib, json, math, os, re, shutil, struct, subprocess, sys, threading, time
import http.client, urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layers_dem as LD   # tile ids, the PMTiles writer and checks, the GDAL container call
import layers_s3 as L   # the index schema, the publish guard, mask

ROOT = Path(__file__).resolve().parent.parent
PIN_FILE = ROOT / "data" / "layers-naip.json"
HOST = "https://naipeuwest.blob.core.windows.net/naip"
PREFIX = "v002/wi/2024/wi_060cm_2024/"
BASE = f"{HOST}/{PREFIX}"
TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/naip"
INDEX_URL = "https://wishootinghours.com/map/layers/index.json"
CREDIT = "Imagery: USDA NAIP 2024"
UA = "wi-layers-build/1"
TILE, ZMIN, LOW_MAX, ZMAX, CHUNK_Z, PACK_ZMIN = 256, 5, 14, 16, 9, 8
CLOSE_Z, FULL = 17, -1       # LY5c: the close-up files' one zoom; the full-size picture as an "overview" index
CLOSE_PAD, ROW_MARGIN = 0.003, 500   # degrees around a z9 tile to take photos from; metres kept around it in each photo
RECIPE = {"v": 1, "format": "webp", "quality": 75, "method": 6, "tile": TILE, "min": ZMIN, "low_max": LOW_MAX,
          "max": ZMAX, "chunk_z": CHUNK_Z, "pack_min": PACK_ZMIN,
          "overview": {"low": 2, "chunk": 0},   # COG overview index: 2 = 8x (4.8 m), 0 = 2x (1.2 m)
          "resampling": {"base": "lanczos", "down": "average"}}
AREAS = {"pilot": ["053"]}   # pilot: Jackson; all: every county in data/map-counties.json
DRY_CHUNKS = 6               # a dry run builds at most this many chunks, spread over the area (a size / time sample)
STREAMS = {0: 6, 2: 12, FULL: 6}      # photo downloads at once in one job, by overview (the 8x reads are small: ~5 MB each)
HOLE_MAX_PX = 256            # empty pixels allowed inside the covered area, per archive (the first builds: see the docs)
NAME_RE = re.compile(r"m_(\d{2})(\d{3})(\d{2})_(ne|nw|se|sw)_(1[56])_060_(2024\d{4})")
ETAG_RE = re.compile(r"0x[0-9A-F]{8,20}")
KEY_RE = re.compile(r"9/(\d{1,3})/(\d{1,3})")
STATS = "NAIPSTATS "         # the --tiles job's one machine-readable line
Fail = LD.Fail
log = LD.log


# ---------- the pin ----------

def set_hash(pin):
    """NAIP_SET: first 12 hex of the sha256 of base, recipe and the photos' names + sizes (not the ETags, see above)."""
    core = {"base": pin.get("base"), "recipe": pin.get("recipe"),
            "items": [it.split(" ")[:2] for it in pin.get("items") or []]}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def load_pin(path=PIN_FILE):
    """The pin, checked: its items parsed into pin["photos"] = [{name, size, etag, cell}] in file order."""
    try:
        pin = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Fail("data/layers-naip.json missing or not JSON") from None
    items = pin.get("items") if isinstance(pin, dict) else None
    if not isinstance(items, list) or not items or pin.get("base") != BASE:
        raise Fail("data/layers-naip.json: base / items malformed")
    photos, cells = [], set()
    for it in items:
        p = it.split(" ") if isinstance(it, str) else []
        if len(p) != 3 or not NAME_RE.fullmatch(p[0]) or not re.fullmatch(r"[1-9]\d{6,9}", p[1]) or not ETAG_RE.fullmatch(p[2]):
            raise Fail("data/layers-naip.json: an item isn't '<name> <size> <etag>'")
        c = cell_of(p[0])
        if c in cells:
            raise Fail("data/layers-naip.json: two photos of one quarter quad")
        cells.add(c)
        photos.append({"name": p[0], "size": int(p[1]), "etag": p[2], "cell": c})
    if items != sorted(items):
        raise Fail("data/layers-naip.json: items must be sorted")
    return {**pin, "photos": photos}


def url_of(ph):
    m = NAME_RE.fullmatch(ph["name"])
    return f"{BASE}{m.group(1)}{m.group(2)}/{ph['name']}.tif"


def make_pin(dest, fetch=None):
    """Lists the public container for every Wisconsin 2024 photo and writes the pin (maintainers). A quarter quad flown
    twice keeps its newest photo."""
    fetch = fetch or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}),
                                                       timeout=60).read().decode("utf-8-sig"))
    best, marker = {}, ""
    while True:
        xml = fetch(f"{HOST}?restype=container&comp=list&prefix={PREFIX}&maxresults=5000"
                    + (f"&marker={marker}" if marker else ""))
        for b in re.findall(r"<Blob>(.*?)</Blob>", xml, re.S):
            g = {k: (re.search(f"<{k}>(.*?)</{k}>", b) or [None, ""])[1] for k in ("Name", "Content-Length", "Etag")}
            if not g["Name"].endswith(".tif"):
                continue
            m = re.fullmatch(re.escape(PREFIX) + r"(\d{5})/(" + NAME_RE.pattern + r")\.tif", g["Name"])
            if not m or not ETAG_RE.fullmatch(g["Etag"]):
                raise Fail(f"the listing has a photo with an unexpected name or ETag ({g['Name'][-60:]}); check the naming")
            name, c = m.group(2), cell_of(m.group(2))
            if c not in best or name[-8:] > best[c][0][-8:]:
                best[c] = (name, int(g["Content-Length"]), g["Etag"])
        m = re.search(r"<NextMarker>([^<]+)</NextMarker>", xml)
        if not m:
            break
        marker = m.group(1)
    if not best:
        raise Fail("the listing has no photos")
    old = json.loads(Path(dest).read_text(encoding="utf-8")) if Path(dest).exists() else {}
    pin = {"_doc": old.get("_doc", ""), "base": BASE, "recipe": RECIPE,
           "items": sorted(f"{n} {s} {e}" for n, s, e in best.values())}
    Path(dest).write_text(json.dumps(pin, indent=0) + "\n", encoding="utf-8", newline="\n")
    return pin


# ---------- pure: cells, chunks, tiles ----------

def cell_of(name):
    """A photo's quarter quad as (col, row) on the 1/16-degree grid from 180 W, 90 N (3.75 minutes = 1/16 degree). The
    name holds the 1-degree block (latitude, west longitude), the 7.5-minute quad 01-64 in it (rows from the north,
    columns from the west) and the quarter."""
    m = NAME_RE.fullmatch(name)
    lat, lon, q, k = int(m.group(1)), int(m.group(2)), int(m.group(3)) - 1, m.group(4)
    if not 0 <= q < 64:
        raise Fail(f"photo {name}: quad number out of 1-64")
    return ((180 - lon - 1) * 16 + (q % 8) * 2 + (k[1] == "e"), (90 - lat - 1) * 16 + (q // 8) * 2 + (k[0] == "s"))


def cell_bbox(c):
    return (c[0] / 16 - 180, 90 - (c[1] + 1) / 16, (c[0] + 1) / 16 - 180, 90 - c[1] / 16)


EPS = 1e-6   # in tiles: a cell that only touches a tile's edge doesn't cover it


def cell_tiles(c, z):
    """Tile rectangle (x0, y0, x1, y1), inclusive, that a cell overlaps at zoom z."""
    w, s, e, n = cell_bbox(c)
    return (math.floor(LD.lon2x(w, z) + EPS), math.floor(LD.lat2y(n, z) + EPS),
            math.floor(LD.lon2x(e, z) - EPS), math.floor(LD.lat2y(s, z) - EPS))


def covered(cells, z, within=None):
    """{(x, y)} at zoom z that the cells overlap; within = a (z, x, y) tile: only its descendants."""
    out = set()
    if within:
        d = z - within[0]
        bx0, by0, bx1, by1 = within[1] << d, within[2] << d, ((within[1] + 1) << d) - 1, ((within[2] + 1) << d) - 1
    for c in cells:
        x0, y0, x1, y1 = cell_tiles(c, z)
        if within:
            x0, y0, x1, y1 = max(x0, bx0), max(y0, by0), min(x1, bx1), min(y1, by1)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                out.add((x, y))
    return out


def tile_cells(z, x, y):
    """The 1/16-degree cells a tile overlaps."""
    w, n, e, s = LD.x2lon(x, z), LD.y2lat(y, z), LD.x2lon(x + 1, z), LD.y2lat(y + 1, z)
    e9 = 1e-9
    return [(c, r) for c in range(math.floor((w + 180) * 16 + e9), math.floor((e + 180) * 16 - e9) + 1)
            for r in range(math.floor((90 - n) * 16 + e9), math.floor((90 - s) * 16 - e9) + 1)]


def interior(cells, z, x, y):
    """True if the cells cover all of the tile (then none of its pixels may be empty)."""
    return all(c in cells for c in tile_cells(z, x, y))


def chunk_key(x, y):
    return f"{CHUNK_Z}/{x}/{y}"


def key_xy(key):
    m = KEY_RE.fullmatch(key)
    if not m:
        raise Fail("a chunk key must look like 9/130/186")
    return int(m.group(1)), int(m.group(2))


def area_counties(area, counties):
    if area == "all":
        return sorted(counties)
    if area in AREAS:
        return list(AREAS[area])
    raise Fail("a photo build takes area pilot (Jackson) or all")


def area_chunks(area, counties, photos):
    """Sorted chunk keys of an area: all = every z9 tile a photo covers; pilot = the ones its county's box touches."""
    cells = {p["cell"] for p in photos}
    have = covered(cells, CHUNK_Z)
    if area != "all":
        keep = set()
        for f in area_counties(area, counties):
            w, s, e, n = counties[f]["bbox"]
            keep |= {(x, y) for x in range(int(LD.lon2x(w, CHUNK_Z)), int(LD.lon2x(e, CHUNK_Z)) + 1)
                     for y in range(int(LD.lat2y(n, CHUNK_Z)), int(LD.lat2y(s, CHUNK_Z)) + 1)}
        have &= keep
    if not have:
        raise Fail("no photo covers the build area")
    return sorted((chunk_key(x, y) for x, y in have), key=key_xy)


def photos_for(photos, box, pad=0.01):
    """The photos whose cell (+ pad degrees: photos reach ~300 m past their quarter quad) meets a lon / lat box."""
    w, s, e, n = box
    out = []
    for p in photos:
        cw, cs, ce, cn = cell_bbox(p["cell"])
        if cw - pad < e and ce + pad > w and cs - pad < n and cn + pad > s:
            out.append(p)
    return out


def pack_tiles(bbox, have):
    """A county pack's tiles: every low tile z8-14 its box touches (the DEM packs' rule). have: {z: {(x, y)}}."""
    w, s, e, n = bbox
    out = []
    for z in range(PACK_ZMIN, LOW_MAX + 1):
        x0, x1, y0, y1 = int(LD.lon2x(w, z)), int(LD.lon2x(e, z)), int(LD.lat2y(n, z)), int(LD.lat2y(s, z))
        out += [(z, x, y) for x, y in sorted(have[z]) if x0 <= x <= x1 and y0 <= y <= y1]
    return out


def sample(keys, n=DRY_CHUNKS):
    """n keys spread evenly over the list (a dry run's chunks)."""
    if len(keys) <= n:
        return list(keys)
    return [keys[(2 * i + 1) * len(keys) // (2 * n)] for i in range(n)]


# ---------- reading one overview of a cloud-optimized GeoTIFF ----------

HEAD = 1 << 16


def photo_rows(ph, box, height):
    """The pixel rows [top, bottom) of a photo's full-size picture that a lon / lat box needs, with ROW_MARGIN to spare: the
    picture is centred on its quarter quad (measured), 0.6 m a pixel, north up. Too few rows can't pass unseen: what
    wasn't read doesn't decompress."""
    _, s, _, n = cell_bbox(ph["cell"])
    row = lambda lat: height / 2 - (lat - (s + n) / 2) * 111130 / 0.6
    return max(0, int(row(box[3]) - ROW_MARGIN / 0.6)), min(height, int(row(box[1]) + ROW_MARGIN / 0.6) + 1)


def overview_range(head, level, rows=None):
    """(first byte, end) of one overview's tile data (FULL: the full-size picture's), from a little-endian BigTIFF's first
    64 KB. The photos are standard GDAL COGs: the image directories sit at the front, full size first, then each overview
    half as big. Fail if this one isn't laid out like that. rows(height) -> (top, bottom): only the tile rows holding
    those pixel rows (tiles are stored row by row)."""
    try:
        if head[:4] != b"II+\0" or struct.unpack_from("<HH", head, 4) != (8, 0):
            raise Fail("a photo isn't a little-endian BigTIFF")
        off, widths, idx = struct.unpack_from("<Q", head, 8)[0], [], 0
        while off:
            n = struct.unpack_from("<Q", head, off)[0]
            if n > 64:
                raise Fail("a photo's image directory is malformed")
            tags = {}
            for i in range(n):
                t, ty, cnt = struct.unpack_from("<HHQ", head, off + 8 + 20 * i)
                tags[t] = (ty, cnt, off + 8 + 20 * i + 12)

            def values(tag):
                ty, cnt, at = tags[tag]
                fmt, size = {3: ("H", 2), 4: ("I", 4), 16: ("Q", 8)}[ty]
                if cnt > 4096:
                    raise Fail("a photo's image directory is malformed")
                if cnt * size > 8:
                    at = struct.unpack_from("<Q", head, at)[0]
                return struct.unpack_from(f"<{cnt}{fmt}", head, at)
            widths.append(values(256)[0])
            if idx and widths[idx] != widths[0] >> idx:
                raise Fail("a photo's overviews aren't each half the size of the one before")
            if idx == level + 1:
                offs, sizes = values(324), values(325)
                if len(offs) != len(sizes) or not all(sizes):
                    raise Fail("a photo's overview has empty tiles")
                if rows:
                    (w,), (h,), (tw,), (th,) = values(256), values(257), values(322), values(323)
                    across, down = -(-w // tw), -(-h // th)
                    top, bottom = rows(h)
                    if len(offs) != across * down or not 0 <= top < bottom <= h:
                        raise Fail("a photo's tile rows don't add up")
                    part = slice(top // th * across, -(-bottom // th) * across)
                    offs, sizes = offs[part], sizes[part]
                a, b = min(offs), max(o + s for o, s in zip(offs, sizes))
                if b - a > sum(sizes) + 64 * len(offs) + 4096:
                    raise Fail("a photo's overview isn't stored in one piece")
                return a, b
            off = struct.unpack_from("<Q", head, off + 8 + 20 * n)[0]
            idx += 1
        raise Fail("a photo has no such overview")
    except (struct.error, KeyError):
        raise Fail("a photo's image directory is unreadable (not in its first 64 KB?)") from None


class Source:
    """HTTPS range reads of pinned photos. Anonymous; a 401 / 403 / 409 fetches Planetary Computer's public anonymous
    token once (masked in the log before use) and goes on with it."""
    def __init__(self, opener=None, pause=time.sleep, mask=None, tries=5):
        self.open = opener or (lambda req: urllib.request.urlopen(req, timeout=120))
        self.pause, self.tries, self.token, self.lock = pause, tries, "", threading.Lock()
        self.mask = mask or L.mask
        self.asked, self.failed = 0, {}   # requests made; failed tries by reason (logged: the host's error rate)

    def _token(self, had):
        with self.lock:
            if self.token != had:
                return   # another thread already got a newer one
            with self.open(urllib.request.Request(TOKEN_URL, headers={"User-Agent": UA})) as r:
                t = json.loads(r.read().decode()).get("token")
            if not isinstance(t, str) or not re.fullmatch(r"[\w%=&:.+/~-]{20,2000}", t):
                raise Fail("the photo host's public token is unreadable")
            self.mask(t)
            for part in t.split("&"):
                if part.startswith("sig="):
                    self.mask(part[4:])
            self.token = t

    def range(self, ph, a, b, sink):
        """Bytes [a, b) of a photo into sink(bytes), after checking the ETag and full size against the pin."""
        last = ""
        for i in range(self.tries):
            tok = self.token
            with self.lock:
                self.asked += 1
            try:
                req = urllib.request.Request(url_of(ph) + ("?" + tok if tok else ""), headers={
                    "User-Agent": UA, "Range": f"bytes={a}-{b - 1}", "If-Match": f'"{ph["etag"]}"'})
                with self.open(req) as r:
                    if r.status != 206 or r.headers.get("Content-Range") != f"bytes {a}-{b - 1}/{ph['size']}" \
                            or (r.headers.get("ETag") or "").strip('"') != ph["etag"]:
                        raise Fail(f"photo {ph['name']}: the host's answer isn't the pinned file's range (size or ETag "
                                   f"changed): re-pin (python3 tools/layers_naip.py --pin data/layers-naip.json)")
                    got = 0
                    for buf in iter(lambda: r.read(1 << 20), b""):
                        sink(got, buf)
                        got += len(buf)
                if got != b - a:
                    raise OSError("short read")
                return
            except Fail:
                raise
            except urllib.error.HTTPError as e:
                if e.code in (404, 412):
                    raise Fail(f"photo {ph['name']}: HTTP {e.code}: the pinned file is gone or changed: re-pin "
                               f"(python3 tools/layers_naip.py --pin data/layers-naip.json)") from None
                last = f"HTTP {e.code}"
                if e.code in (401, 403, 409) and i < self.tries - 1:
                    try:
                        self._token(tok)
                    except (OSError, ValueError, http.client.HTTPException) as e2:
                        last += f", then no token ({type(e2).__name__})"
            except (OSError, ValueError, http.client.HTTPException) as e:
                last = type(e).__name__
            with self.lock:
                self.failed[last] = self.failed.get(last, 0) + 1
            if i < self.tries - 1:
                self.pause(3 * 2 ** i)
        raise Fail(f"photo {ph['name']}: read failed after {self.tries} tries ({last})")

    def fetch(self, ph, level, dest, box=None):
        """The photo's header + one overview into a sparse file of the original size (box: only the rows that lon / lat
        box needs). Returns the bytes read."""
        head = bytearray()

        def to_head(at, buf):
            del head[at:]
            head.extend(buf)
        self.range(ph, 0, min(HEAD, ph["size"]), to_head)
        a, b = overview_range(bytes(head), level, box and (lambda height: photo_rows(ph, box, height)))
        if b > ph["size"]:
            raise Fail(f"photo {ph['name']}: its overview reaches past the end of the file")
        a = max(0, a - 16)   # a COG keeps each tile's length just before it
        with open(dest, "wb") as f:
            f.truncate(ph["size"])

            def to_file(at, buf):
                f.seek(a + at)
                f.write(buf)
            self.range(ph, a, b, to_file)
            f.seek(0)
            f.write(head)   # last: the overview may start inside the first 64 KB
        return len(head) + b - a


def fetch_all(photos, level, folder, src=None, box=None):
    """Every photo's overview into folder/<name>.tif, STREAMS[level] at a time (box: see Source.fetch). Any failure stops
    the job."""
    src = src or Source()
    folder.mkdir(parents=True)
    t0, total = time.time(), 0
    with concurrent.futures.ThreadPoolExecutor(STREAMS[level]) as pool:
        futs = [pool.submit(src.fetch, p, level, folder / f"{p['name']}.tif", box) for p in photos]
        try:
            for i, f in enumerate(concurrent.futures.as_completed(futs), 1):
                total += f.result()
                if i % 500 == 0:
                    log(f"  {i}/{len(photos)} photos, {total / 1e9:.1f} GB, {time.time() - t0:.0f} s")
        except BaseException:
            for f in futs:
                f.cancel()
            raise
    s = max(time.time() - t0, 0.1)
    log(f"read {len(photos)} photo(s), {'full size' if level == FULL else f'overview {level}'}: {total / 1e9:.2f} GB in {s:.0f} s ({total / 1e6 / s:.0f} MB/s); "
        f"{src.asked} request(s), {sum(src.failed.values())} failed and retried"
        + (f" ({', '.join(f'{k} x{v}' for k, v in sorted(src.failed.items()))})" if src.failed else ""))
    return total


# ---------- the build (CI: host Python + docker GDAL) ----------

def tools_ready(env):
    """The pins and tools a build needs: (pin, set name, GDAL image, pmtiles path)."""
    pin = load_pin()
    set12 = set_hash(pin)
    if env.get("NAIP_SET", "").strip() != set12:
        raise Fail(f"NAIP_SET in layers.yml doesn't match data/layers-naip.json (set {set12}); update the pin together")
    if pin["recipe"] != RECIPE:
        raise Fail("data/layers-naip.json's recipe isn't this build's RECIPE; re-pin")
    image = env.get("GDAL_IMAGE", "").strip()
    if not LD.IMAGE_RE.fullmatch(image):
        raise Fail("GDAL_IMAGE must be pinned by digest (name:tag@sha256:<64 hex>)")
    pm = shutil.which("pmtiles") or ""
    if not pm:
        raise Fail("the pinned pmtiles CLI isn't on PATH (layers.yml installs it)")
    return pin, f"naip2024-{set12}", image, pm


def counties_now():
    import map_data
    return map_data.load_counties()[0]


def tile_job(photos, blocks, base_z, top_z, down_to, cells):
    """The --tiles job: blocks (z, x, y) of tiles down to base_z, warped at base_z and averaged down to down_to. Every
    block carries its photos and, per zoom, its covered tiles with 1 = all of it covered."""
    out = []
    for bz, bx, by in blocks:
        box = (LD.x2lon(bx, bz), LD.y2lat(by + 1, bz), LD.x2lon(bx + 1, bz), LD.y2lat(by, bz))
        src = [p["name"] for p in photos_for(photos, box)]
        tiles = {}
        for z in range(max(bz, down_to), base_z + 1):
            tiles[str(z)] = [[x, y, int(interior(cells, z, x, y))] for x, y in sorted(covered(cells, z, (bz, bx, by)))]
        if tiles[str(base_z)]:
            out.append({"block": [bz, bx, by], "photos": src, "tiles": tiles})
    return {"src": "/work/src", "out": "/work/tiles", "base": base_z, "top": top_z, "blocks": out}


def expected(job):
    """{z: {(x, y)}} the --tiles job must write."""
    want = {}
    for b in job["blocks"]:
        for z, ts in b["tiles"].items():
            want.setdefault(int(z), set()).update((x, y) for x, y, _ in ts)
    for z in range(min(want) - 1, job["top"] - 1, -1):
        want[z] = {(x >> 1, y >> 1) for x, y in want[z + 1]}
    return want


def check_stats(stdout, want, base_z):
    """The --tiles report against the plan: every tile written, none of them empty, no hole in the covered area."""
    lines = [ln[len(STATS):] for ln in stdout.splitlines() if ln.startswith(STATS)]
    try:
        s = json.loads(lines[0]) if len(lines) == 1 else None
        zs = {int(z): v for z, v in s["zooms"].items()}
        holes, worst = int(s["hole_px"]), s["hole_tiles"]
        for v in zs.values():
            int(v["tiles"]), int(v["bytes"])
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Fail("the tile job didn't report its tile / hole counts") from None
    for z, ts in sorted(want.items()):
        if zs.get(z, {}).get("tiles") != len(ts):
            raise Fail(f"z{z}: {zs.get(z, {}).get('tiles', 0)} of {len(ts)} tile(s) written: the photos don't fill the "
                       f"area their names say")
    log("tiles: " + ", ".join(f"z{z} {v['tiles']} ({v['bytes'] / max(1, v['tiles']) / 1000:.1f} KB each)"
                              for z, v in sorted(zs.items())) + f"; empty pixels inside the covered area: {holes}")
    if holes > HOLE_MAX_PX:
        raise Fail(f"{holes} empty z{base_z} pixel(s) inside the covered area (at most {HOLE_MAX_PX}), in {len(worst)} "
                   f"tile(s), first {worst[:3]}: a photo is short or broken")
    return zs


def run_tiles(image, work, job):
    (work / "job.json").write_text(json.dumps(job, separators=(",", ":")), encoding="utf-8")
    want = expected(job)
    out = LD._docker(image, work, ["python3", "-I", "/tools/layers_naip.py", "--tiles", "/work/job.json"])
    zs = check_stats(out, want, job["base"])
    gone = [(z, x, y) for z, ts in want.items() for x, y in ts if not LD.tile_path(work / "tiles", z, x, y).is_file()]
    if gone:
        raise Fail(f"{len(gone)} tile(s) weren't written (holes)")
    return want, zs


def archive(out, set_name, stem, keys, tdir, what, pm):
    """One PMTiles archive of the given tiles, checked: {file, size, sha256, max}."""
    keys = sorted(keys)
    zs = [k[0] for k in keys]
    lo = [k for k in keys if k[0] == max(zs)]
    b = (LD.x2lon(min(k[1] for k in lo), max(zs)), LD.y2lat(max(k[2] for k in lo) + 1, max(zs)),
         LD.x2lon(max(k[1] for k in lo) + 1, max(zs)), LD.y2lat(min(k[2] for k in lo), max(zs)))
    (out / set_name).mkdir(parents=True, exist_ok=True)
    tmp = out / set_name / f"{stem}.tmp"
    meta = {"name": f"WI Shooting Hours aerial photos ({what})", "attribution": CREDIT, "format": "webp",
            "type": "baselayer", "tileSize": TILE, "set": set_name, "description": "USDA NAIP 2024; public domain",
            "bounds": [round(v, 6) for v in b], "minzoom": min(zs), "maxzoom": max(zs)}
    h = LD.write_pmtiles(tmp, {k: LD.tile_path(tdir, *k) for k in keys}, meta, b)
    name = f"{set_name}/{stem}-{h[:12]}.pmtiles"
    tmp.rename(out / name)
    if LD.verify_archive(out / name, {LD.tile_id(*k) for k in keys}) != len(keys):
        raise Fail(f"{name}: the archive doesn't address every tile it was given")
    LD.pmtiles_cli_verify(pm, out / name)
    return {"file": name, "size": (out / name).stat().st_size, "sha256": h, "max": max(zs)}


def workdir(out, need_bytes):
    """A clean out folder and its scratch folder, once the disk has room for the photos twice over + 5 GB."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Fail("the build folder isn't empty")
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free
    if free < 1.2 * need_bytes + 5e9:
        raise Fail(f"not enough disk: {free / 1e9:.0f} GB free, about {1.2 * need_bytes / 1e9 + 5:.0f} GB needed")
    work = out.parent / (out.name + "-work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    return out, work


SHARE = {0: 0.215, 2: 0.0145, FULL: 0.76}   # an overview's share of a photo's bytes (measured: 2x 20-21%, 8x 1.4%, full 73-76%)


def finish(out, work, part, t0):
    shutil.rmtree(work, ignore_errors=True)
    (out / "part.json").write_text(json.dumps({"v": 1, **part}, indent=1, sort_keys=True), encoding="utf-8")
    refs = part_refs(part)
    log(f"{part['part']} {part.get('key') or part.get('area')}: {len(refs)} archive(s), "
        f"{sum(r['size'] for r in refs) / 1e6:.1f} MB in {time.time() - t0:.0f} s")
    return part


def build_chunk(key, out, env=os.environ, src=None, close=False):
    """One chunk: z15-16 of a z9 tile, or (close) its close-up file: z17 only. Warped in blocks of 4096 px, so memory stays
    small."""
    t0 = time.time()
    x, y = key_xy(key)
    pin, set_name, image, pm = tools_ready(env)
    box = (LD.x2lon(x, CHUNK_Z), LD.y2lat(y + 1, CHUNK_Z), LD.x2lon(x + 1, CHUNK_Z), LD.y2lat(y, CHUNK_Z))
    photos = photos_for(pin["photos"], box, CLOSE_PAD) if close else photos_for(pin["photos"], box)
    cells = {p["cell"] for p in pin["photos"]}
    if not covered(cells, CHUNK_Z, (CHUNK_Z, x, y)):
        raise Fail(f"no photo covers chunk {key}")
    level, top, base, kind = (FULL, CLOSE_Z, CLOSE_Z, "close") if close else (RECIPE["overview"]["chunk"], LOW_MAX + 1, ZMAX, "chunk")
    out, work = workdir(out, SHARE[level] * sum(p["size"] for p in photos))
    log(f"{kind} {key}: {len(photos)} photo(s)")
    fetch_all(photos, level, work / "src", src, box if close else None)
    bz = base - 4
    d = bz - CHUNK_Z
    blocks = [(bz, bx, by) for bx in range(x << d, (x + 1) << d) for by in range(y << d, (y + 1) << d)]
    want, _ = run_tiles(image, work, tile_job(photos, blocks, base, top, top, cells))
    log(f"tiles written ({time.time() - t0:.0f} s)")
    keys = [(z, a, b) for z, ts in want.items() for a, b in ts]
    ref = archive(out, set_name, f"{'z17-9' if close else 'c9'}-{x}-{y}", keys, work / "tiles", f"{kind} {key}", pm)
    return finish(out, work, {"part": kind, "set": set_name, "key": key, kind: ref}, t0)


def build_low(area, out, env=os.environ, counties=None, src=None):
    """z5-14 for the area's chunks, plus the Save pack of every county in the area."""
    t0 = time.time()
    pin, set_name, image, pm = tools_ready(env)
    counties = counties or counties_now()
    keys9 = [key_xy(k) for k in area_chunks(area, counties, pin["photos"])]
    cells = {p["cell"] for p in pin["photos"]}
    names = set()
    for x, y in keys9:
        box = (LD.x2lon(x, CHUNK_Z), LD.y2lat(y + 1, CHUNK_Z), LD.x2lon(x + 1, CHUNK_Z), LD.y2lat(y, CHUNK_Z))
        names |= {p["name"] for p in photos_for(pin["photos"], box)}
    photos = [p for p in pin["photos"] if p["name"] in names]
    level = RECIPE["overview"]["low"]
    out, work = workdir(out, SHARE[level] * sum(p["size"] for p in photos))
    log(f"low, area {area}: {len(keys9)} chunk(s), {len(photos)} photo(s)")
    fetch_all(photos, level, work / "src", src)
    # z10 blocks (4096 px at z14); the container joins them for z9 and below
    blocks = [(10, bx, by) for x, y in keys9 for bx in (2 * x, 2 * x + 1) for by in (2 * y, 2 * y + 1)]
    want, _ = run_tiles(image, work, tile_job(photos, blocks, LOW_MAX, ZMIN, 10, cells))
    log(f"tiles written ({time.time() - t0:.0f} s)")
    low = archive(out, set_name, "low", [(z, a, b) for z, ts in want.items() for a, b in ts], work / "tiles", area, pm)
    packs = {}
    for f in area_counties(area, counties):
        packs[f] = archive(out, set_name, f"pack-{f}", pack_tiles(counties[f]["bbox"], want), work / "tiles",
                           f"county {f}", pm)
    log(f"low {low['size'] / 1e6:.1f} MB, {len(packs)} pack(s) {sum(p['size'] for p in packs.values()) / 1e6:.1f} MB "
        f"(largest {max(p['size'] for p in packs.values()) / 1e6:.1f} MB)")
    return finish(out, work, {"part": "low", "set": set_name, "area": area, "low": low, "packs": packs}, t0)


# ---------- plan and join (the jobs around the builds) ----------

def live_index(url=INDEX_URL, opener=None, pause=time.sleep, tries=4):
    """The live public index.json, {} if there is none (404). Any other trouble stops the run: guessing "nothing is
    published" would rebuild everything."""
    opener = opener or (lambda req: urllib.request.urlopen(req, timeout=30))
    last = ""
    for i in range(tries):
        try:
            with opener(urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            last = f"HTTP {e.code}"
        except (OSError, ValueError, http.client.HTTPException) as e:
            last = type(e).__name__
        if i < tries - 1:
            pause(3 * 2 ** i)
    raise Fail(f"couldn't read the live layers index ({last}); nothing built")


def plan(area, live, counties, pin, override=False, dry=False, switch_on=False, revoke=(), close=False):
    """{"low": bool, "chunks": [keys], "have": n, "all": n}: what this area still needs, given the live index. The same
    refusals as the publish (a narrower area, photos switched off, a revoked set, a bad revoke name), made before hours
    of building; and one more: with nothing to build no publish runs, so a run that asks for something only a publish
    does (revoke, narrowing the area) stops instead of ending green without it. close (LY5c, area pilot-z17 / all-z17):
    only the close-up files the live set lacks, keys "z17-9/x/y"; stops when that set isn't published for the area."""
    keys = area_chunks(area, counties, pin["photos"])
    set_name = f"naip2024-{set_hash(pin)}"
    try:
        L.check_index(live or {"v": 1})
        cur = (live or {}).get("naip")
        if cur is not None and not (dry or close):   # a close-up publish leaves the live entry's area as it is
            L.may_replace("naip", cur, {"area": area, "stub": False}, override)
        if L.is_off(live or {}, "naip") and not (switch_on or dry):
            raise L.off_refusal("naip", live, None)
        if any(not L.valid_set(x) for x in revoke):
            raise L.Fail("revoke: each item must be a set name like dem-<12 hex> (comma-separated)")
        if set_name in revoke:
            raise L.Fail(f"revoke: this run builds set {set_name}; it can't revoke it too")
        if not dry:
            L.merge_revoked(live or {}, "naip", {"set": set_name}, override, revoke, False)
    except L.Fail as e:
        raise Fail(str(e)) from None
    same = cur is not None and not cur["stub"] and cur["set"] == set_name
    if close:
        if not dry and not (same and cur["area"] in (area, "all")):
            raise Fail(f"close-up photos go onto published photos of the same set ({set_name}), and the live index has none "
                       f"for area {area}: run what=naip area={area} first")
        have = set(L.close_chunks(cur)) if same else set()
        if have and "close_off" in cur:
            log(f"::warning::map layers: the close-up photos are hidden, and what this run adds stays hidden too. To show "
                f"them: {L.SHOW_CLOSE}")
        todo = [k for k in keys if k not in have]
        if not (todo or dry) and revoke:
            raise Fail("every close-up file of this area is already published, so this run would publish nothing. To revoke "
                       "a photo set, give revoke to a what=dem run (area=all) or to what=off")
        return {"low": False, "chunks": [f"z17-{k}" for k in (sample(todo) if dry else todo)],
                "have": len(keys) - len(todo), "all": len(keys)}
    have = set(cur["chunks"]) if same else set()
    todo = [k for k in keys if k not in have]
    low = not (same and cur["area"] in (area, "all"))
    if not (low or todo or dry) and (revoke or cur["area"] != area):
        raise Fail("every photo archive of this area is already published, so this run would publish nothing and leave "
                   "the index as it is. To revoke a photo set, give revoke to a what=dem run (area=all) or to what=off")
    return {"low": low, "chunks": sample(todo) if dry else todo,
            "have": len(keys) - len(todo), "all": len(keys)}


def part_refs(part):
    return [r for r in [part.get("low"), part.get("chunk"), part.get("close"), *(part.get("packs") or {}).values()] if r]


def join(area, parts_dir, out, env=os.environ, counties=None, now=None, close=False):
    """parts_dir/<artifact>/part.json + archives -> out/layer.json + archives for layers_s3 --publish. The entry's low is
    None when no low part was built (the publish takes the live one); "missing" lists every chunk of the area this run
    didn't build (the publish takes off the ones the live index already has). close (LY5c): the parts are close-up files
    only, and the entry holds nothing else: the publish takes the rest from the live entry."""
    import datetime
    pin = load_pin()
    set_name = f"naip2024-{set_hash(pin)}"
    keys = area_chunks(area, counties or counties_now(), pin["photos"])
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Fail("the join folder isn't empty")
    (out / set_name).mkdir(parents=True, exist_ok=True)
    low, packs, chunks, files = None, {}, {}, []
    dirs = sorted(p for p in Path(parts_dir).iterdir() if p.is_dir()) if Path(parts_dir).is_dir() else []
    for d in dirs:
        try:
            part = json.loads((d / "part.json").read_text(encoding="utf-8"))
            ok = part["v"] == 1 and part["set"] == set_name and part["part"] in (("close",) if close else ("low", "chunk"))
        except (OSError, ValueError, KeyError, TypeError):
            raise Fail(f"a downloaded part has no readable part.json ({d.name[:40]})") from None
        if not ok:
            raise Fail(f"part {d.name[:40]} isn't from this set ({set_name}) or this kind of run")
        if part["part"] == "low":
            if low or part.get("area") != area:
                raise Fail(f"two low parts, or one built for another area than {area}")
            low, packs = part["low"], part["packs"]
        else:
            if part.get("key") not in keys or part["key"] in chunks:
                raise Fail("a chunk part isn't one of the area's chunks, or came twice")
            chunks[part["key"]] = part[part["part"]]
        for r in part_refs(part):
            name = Path(r["file"]).name
            (d / set_name / name).rename(out / set_name / name)   # same disk: no copy
            files.append({"name": f"{set_name}/{name}", "size": r["size"], "sha256": r["sha256"]})
    if not files:
        raise Fail("no part was built")
    entry = {"set": set_name, "credit": CREDIT, "tile": TILE, "min": ZMIN, "max": ZMAX, "low": low, "chunk_z": CHUNK_Z,
             "chunks": chunks, "missing": sorted(k for k in keys if k not in chunks), "packs": packs, "area": area,
             "stub": False}
    if close:
        entry.update(chunks={}, missing=[], close={"max": CLOSE_Z, "chunk_z": CHUNK_Z, "chunks": chunks})
    layer = {"v": 1, "kind": "naip", "area": area, "stub": False, "entry": entry, "files": files,
             "built": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (out / "layer.json").write_text(json.dumps(layer, indent=1, sort_keys=True), encoding="utf-8")
    log(f"joined {len(dirs)} part(s): {len(chunks)} of the area's {len(keys)} {'close-up file' if close else 'chunk'}(s) "
        f"built in this run, low {'built' if low else 'taken from the live index'}, {len(files)} archive(s), "
        f"{sum(f['size'] for f in files) / 1e6:.1f} MB")
    return layer


# ---------- inside the container: photos -> WebP tiles ----------

def _webp(a, vp):
    """(3 or 4, 256, 256) uint8 -> WebP bytes (alpha only when some pixel is empty)."""
    from osgeo import gdal
    if a[3].min() == 255:
        a = a[:3]
    m = gdal.GetDriverByName("MEM").Create("", TILE, TILE, a.shape[0], gdal.GDT_Byte)
    m.WriteArray(a)
    if a.shape[0] == 4:
        m.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
    w = gdal.GetDriverByName("WEBP").CreateCopy(vp, m, options=[f"QUALITY={RECIPE['quality']}",
                                                                f"METHOD={RECIPE['method']}"])
    w = m = None   # close both: the WebP bytes are complete only once closed
    f = gdal.VSIFOpenL(vp, "rb")
    data = gdal.VSIFReadL(1, gdal.VSIStatL(vp).size, f)
    gdal.VSIFCloseL(f)
    gdal.Unlink(vp)
    return bytes(data)


def _half(a):
    """A (4, 2n, 2n) RGBA raster averaged to (4, n, n); empty pixels don't darken their neighbours."""
    import numpy as np
    n = a.shape[1] // 2
    p = a.astype(np.uint32).reshape(4, n, 2, n, 2)
    w = p[3]
    s = w.sum(axis=(1, 3))
    d = np.maximum(s, 1)
    out = np.empty((4, n, n), np.uint8)
    for i in range(3):
        out[i] = ((p[i] * w).sum(axis=(1, 3)) + d // 2) // d
    out[3] = (s + 2) // 4
    return out


def _write(out, z, x, y, data):
    d = Path(out) / str(z) / str(x)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{y}.webp").write_bytes(data)


def _block(args):
    """One block: warp its photos at the base zoom, write its tiles, average down to the block's lowest zoom. Returns the
    stats and, for low builds (top below the block's own zoom), the block's own 256 px raster."""
    from osgeo import gdal, osr
    gdal.UseExceptions()
    osr.UseExceptions()
    b, src, out, base, keep = args
    bz, bx, by = b["block"]
    n = TILE << (base - bz)
    x0, y0, x1, y1 = LD.rect_merc((bx, by, bx, by), bz)
    st = {"zooms": {}, "hole_px": 0, "hole_tiles": []}
    opts = [] if b["level"] == FULL else [f"OVERVIEW_LEVEL={b['level']}"]
    dss = [gdal.OpenEx(f"{src}/{p}.tif", open_options=opts) for p in b["photos"]]
    a = gdal.Warp("", dss, format="MEM", outputBounds=(x0, y0, x1, y1), width=n, height=n, dstSRS="EPSG:3857",
                  srcBands=[1, 2, 3], dstBands=[1, 2, 3], dstAlpha=True, resampleAlg="lanczos", overviewLevel="NONE",
                  outputType=gdal.GDT_Byte, warpMemoryLimit=512).ReadAsArray()
    dss = None
    for z in range(base, min(int(k) for k in b["tiles"]) - 1, -1):
        if z != base:
            a = _half(a)
        zs = st["zooms"].setdefault(z, {"tiles": 0, "bytes": 0})
        for x, y, inside in b["tiles"][str(z)]:
            c, r = (x - (bx << (z - bz))) * TILE, (y - (by << (z - bz))) * TILE
            t = a[:, r:r + TILE, c:c + TILE]
            empty = int((t[3] == 0).sum())
            if empty == TILE * TILE:
                continue   # not written: the count comes up short and the build stops
            if z == base and inside and empty:
                st["hole_px"] += empty
                st["hole_tiles"].append([z, x, y, empty])
            data = _webp(t, f"/vsimem/{z}_{x}_{y}.webp")
            _write(out, z, x, y, data)
            zs["tiles"] += 1
            zs["bytes"] += len(data)
    return st, ((bx, by, a.tobytes()) if keep else None)


def tiles_main(path):
    """The container side: every block's tiles, then (low) z9 and below from the z10 rasters, then one STATS line."""
    import multiprocessing
    import numpy as np
    job = json.loads(Path(path).read_text(encoding="utf-8"))
    level = FULL if job["base"] == CLOSE_Z else RECIPE["overview"]["low" if job["base"] == LOW_MAX else "chunk"]
    bz = job["blocks"][0]["block"][0]
    keep = job["top"] < bz
    zooms, holes, hole_tiles, ras = {}, 0, [], {}
    todo = [({**b, "level": level}, job["src"], job["out"], job["base"], keep) for b in job["blocks"]]
    with multiprocessing.Pool(os.cpu_count() or 2, maxtasksperchild=8) as pool:
        for st, r in pool.imap_unordered(_block, todo):
            for z, v in st["zooms"].items():
                t = zooms.setdefault(z, {"tiles": 0, "bytes": 0})
                t["tiles"] += v["tiles"]
                t["bytes"] += v["bytes"]
            holes += st["hole_px"]
            hole_tiles += st["hole_tiles"]
            if r:
                ras[(r[0], r[1])] = np.frombuffer(r[2], np.uint8).reshape(4, TILE, TILE)
    z = bz
    while z > job["top"]:   # four rasters of zoom z -> one of z - 1
        up = {}
        for (x, y), a in ras.items():
            q = up.setdefault((x >> 1, y >> 1), np.zeros((4, 2 * TILE, 2 * TILE), np.uint8))
            q[:, (y & 1) * TILE:(y & 1) * TILE + TILE, (x & 1) * TILE:(x & 1) * TILE + TILE] = a
        z -= 1
        ras = {k: _half(q) for k, q in up.items()}
        t = zooms[z] = {"tiles": 0, "bytes": 0}
        for (x, y), a in sorted(ras.items()):
            if a[3].any():
                data = _webp(a, f"/vsimem/{z}_{x}_{y}.webp")
                _write(job["out"], z, x, y, data)
                t["tiles"] += 1
                t["bytes"] += len(data)
    print(STATS + json.dumps({"zooms": zooms, "hole_px": holes, "hole_tiles": sorted(hole_tiles, key=lambda t: -t[3])[:20]},
                             separators=(",", ":")))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pin", metavar="FILE")
    g.add_argument("--set", action="store_true")
    g.add_argument("--plan", action="store_true")
    g.add_argument("--low", action="store_true")
    g.add_argument("--chunk", metavar="KEY")
    g.add_argument("--join", metavar="PARTS")
    g.add_argument("--tiles", metavar="JOB")
    ap.add_argument("--area", default="", help="pilot or all; pilot-z17 or all-z17: only the close-up files (LY5c)")
    ap.add_argument("--out", default="")
    ap.add_argument("--dry-run", action="store_true", help="plan: at most DRY_CHUNKS chunks, spread over the area")
    ap.add_argument("--replace-statewide", action="store_true", help="plan: as layers_s3.py --publish")
    ap.add_argument("--switch-on", action="store_true", help="plan: as layers_s3.py --publish")
    ap.add_argument("--revoke", default="", help="plan: as layers_s3.py --publish")
    a = ap.parse_args(argv)
    a.area, close = L.photo_area(a.area)
    try:
        if a.tiles:
            tiles_main(a.tiles)
        elif a.set:
            print(set_hash(load_pin()))
        elif a.pin:
            p = make_pin(a.pin)
            print(f"pinned {len(p['items'])} photo(s); NAIP_SET {set_hash(p)}")
        elif a.plan:
            pin = load_pin()
            if os.environ.get("NAIP_SET", "").strip() != set_hash(pin) or pin["recipe"] != RECIPE:
                raise Fail("NAIP_SET, data/layers-naip.json and RECIPE don't match; re-pin and update NAIP_SET together")
            p = plan(a.area, live_index(), counties_now(), pin, a.replace_statewide, a.dry_run, a.switch_on,
                     [x.strip() for x in a.revoke.split(",") if x.strip()], close)
            log(f"area {a.area}: {p['all']} {'close-up file' if close else 'chunk'}(s), {p['have']} already published; building {len(p['chunks'])}"
                f"{' (dry run: a sample)' if a.dry_run else ''} and low: {'yes' if p['low'] else 'no, already published' if not close else 'no'}")
            work = bool(p["low"] or p["chunks"])
            if not work:
                log("::notice::map layers: every photo archive of this area is already published; nothing to do")
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                    f.write(f"low={'true' if p['low'] else 'false'}\nwork={'true' if work else 'false'}\n"
                            f"chunks={json.dumps([k.replace('/', '-') for k in p['chunks']], separators=(',', ':'))}\n")
        elif not a.out:
            raise Fail("--out is required")
        elif a.join:
            join(a.area, a.join, a.out, close=close)
        elif a.low:
            if close:
                raise Fail("a close-up run (area ...-z17) builds no low part")
            build_low(a.area, a.out)
        else:
            c = a.chunk.removeprefix("z17-")   # the matrix writes 9-x-y, or z17-9-x-y for its close-up file
            build_chunk(c.replace("-", "/"), a.out, close=c != a.chunk)
        return 0
    except Fail as e:
        print(f"::error::map layers photos: {e}")
        return 1
    except (OSError, subprocess.SubprocessError) as e:
        print(f"::error::map layers photos: local file or tool error ({type(e).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
