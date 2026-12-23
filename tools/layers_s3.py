#!/usr/bin/env python3
"""Map layers (imagery, terrain): build and publish to s3://$SITE_BUCKET/site/map/layers/ (cards LY1 + S77; design in
the private Architect notes, 2026-12-05-basemaps-terrain.md; docs/layers.md).

Run by .github/workflows/layers.yml (workflow_dispatch only):
    python3 tools/layers_s3.py --build --kind dem|naip --area test --out DIR     # job build: no AWS rights
    python3 tools/layers_s3.py --publish --kind dem|naip --dir DIR [--area A] [--replace-statewide] [--switch-on]
                               [--revoke SETS]
                               [--dry-run]
                                                                                 # job publish: wi-site-layers role
    python3 tools/layers_s3.py --off [--dry-run]                                 # job publish: write the off index
    python3 tools/layers_s3.py --off --kind naip [--revoke z17|z17-on]           # job publish: hide the photos, or only
                                                                                 # the close-up ones (z17-on: show them)
Stdlib + the aws CLI. These layers are public-domain USDA / USGS data: no owner data, no removal list, nothing under
site/map/data/ (the layers role can't reach it, and this script only ever names keys under PREFIX).

The wi-site-layers role may list only under site/map/layers/, so S3 answers HeadObject / GetObject on a missing key with
403 AccessDenied, not 404 (PR 101 review, S82). So whether a key exists (and its size) is decided only by
list-objects-v2 with the exact key as prefix; a key is read (head / get) only once it is listed, and any failure then is
fatal. AccessDenied never means "missing".

--build: writes the archive(s) plus layer.json, the build's own manifest (kind, set, area, the index entry, every
  file's name / size / sha256). With DEM_SET pinned (layers.yml env:), a dem build is the real one (LY3,
  tools/layers_dem.py: USGS 3DEP -> Terrarium WebP PMTiles + county packs; area test or all). An empty set pin makes a
  stub: one tiny, valid PMTiles v3 archive (one z0 PNG tile: Terrarium sea level for dem, flat gray for naip). With
  NAIP_SET pinned a naip build stops here: tools/layers_naip.py builds the photos in parts and joins them (LY5).
--publish: fail closed, in this order: layer.json must parse, its entry must pass the index schema (allowlisted keys and
  types, the credit from CREDIT), name only content-hashed files under its set's folder, match the folder exactly (no
  extra or missing file), every file's size + sha256 must match and every archive must be a PMTiles v3 file. Then each
  archive is uploaded (immutable, with a SHA256 checksum S3 verifies and its sha256 as metadata). A key already there is
  skipped only if its size and sha256 metadata match; otherwise the run stops (names are content hashes: never
  overwritten). The live index.json is read if listed (not listed = a new index; listed but unreadable or not a valid v1
  index = stop: fix it or run what=off, so the other kind's entry is never dropped). LY3c guard (may_replace), checked
  on that live index before any upload and again just before the index write: a build whose area isn't "all" never
  replaces a live area "all" entry of its kind, and a stub never replaces a real one, unless --replace-statewide
  (layers.yml input replace_statewide) is given; the refusal's advice follows its reason (LY3d), and a refusal at the
  second check says the live index changed mid-run and how many archives this run left in S3 unindexed (harmless), and
  a what=off that lands during the uploads wins (the second read lists the kind off, the first didn't: stop); --area, when given, must equal layer.json's area. Every carried
  entry's files must still be listed; this kind's entry is replaced and the index written as index-<sha12>.json
  (immutable, kept for rollback) then index.json (no-cache) last; one CloudFront invalidation of /map/layers/index.json.
  LY5: a naip build may hold only part of its area: the live entry's archives of the same set are kept (merge_live), so
  a re-run adds what was missing; the entry's "missing" lists the chunks the area still lacks (a ::warning::), and a
  build that would drop chunks the live entry has is refused like a narrower area.
  LY5c: --area pilot-z17 / all-z17 publishes a build of close-up files only (the entry's optional "close"): everything
  else is the live entry's, which must be of the same set; a later photo build of that set keeps them.
--off --kind K (LY5, what=naip-off): hides one kind and leaves the others as they are (off_one; needs a readable index).
  LY5c: with --revoke z17 it hides only the close-up photos: the entry's "close" becomes "close_off", which pages ignore
  and every later photo publish of the set keeps; --revoke z17-on names it "close" again (close_switch). Any other value
  that isn't a list of set names is refused before anything is read or written: a typo never hides all the photos.
--off: replaces index.json with the off index {"v": 1, "built": ..., "off": ["dem", "naip"]} (+ the live "revoked"
  list when the live index reads, LY4b; never a failure when it doesn't) (LY3d: no entries, so the
  page shows only "Map"; the off list tells it the switch-off is deliberate, unlike a 404, so it can drop saved packs at
  once) and invalidates it. Off reads the live index for its ETag (and revoked list) but never fails on it: a missing
  or broken index still goes off.
  Archives and index-<sha12>.json copies stay for a rollback. A later publish of a kind listed off stops red before
  any upload unless --switch-on (layers.yml input switch_on), which takes that kind off the list; a switch_on publish
  still stops if a new off (another built) lands during its uploads. Off writes conditionally (If-Match the ETag it
  read), re-reads once and retries if the index changed; if it can't read the index, it keeps changing, or the
  conditional write fails otherwise (an old CLI, NotImplemented, an unreadable answer while checking it), it writes
  unconditionally (the kill switch always lands), invalidates and ends red ("off is in place, but ...").
index.json writes are conditional (R2): a publish writes it only If-Match the ETag of its second read (If-None-Match *
  when none was listed); PreconditionFailed = the index changed in between, unless index.json's sha256 metadata equals
  this write (an earlier try landed and only its answer was lost: written): red, nothing published. If that check
  itself can't be read, the run is red and says index.json may or may not hold this run's index (how to check).
A failed invalidation after the index changed stops red and says the change is already in S3 (the edge may serve the
old index until it expires; re-run to invalidate).
--revoke SET[,SET...] (publish, LY4b; layers.yml input revoke): adds set names to the index's "revoked" list (kept by
  every later publish), so pages delete saved packs of a bad set on their next fresh read instead of drawing them as
  an "older set". A revoked set can't be a live entry: publishing it again needs --replace-statewide (which takes it
  off the list, with a warning); revoking the set being published, or the other kind's live set, stops. With --off
  (what=off + revoke): valid names are merged into the off index's revoked list with the live one; off never refuses,
  but bad names or sets the 100 cap dropped end it red after the write (LY4c: "off is in place, but N revoke name(s)
  weren't set names / M set(s) were dropped ..."; a dry run with bad names is red too). Off that can't read the live
  index still goes off, then exits 1 (list not carried).
Logs: counts, public paths under /map/layers/ and AWS error codes only (never the bucket, distribution or account).
"""
import argparse, base64, datetime, hashlib, json, os, re, struct, subprocess, sys, tempfile, time, traceback, zlib
from pathlib import Path

PREFIX = "site/map/layers/"   # served as /map/layers/ (CloudFront OriginPath /site)
URL = "/map/layers/"
KINDS = ("dem", "naip")
PIN = {"dem": "DEM_SET", "naip": "NAIP_SET"}   # layers.yml env pins; empty = not pinned yet (stub build)
CREDIT = {"dem": "Elevation: USGS 3DEP", "naip": "Imagery: USDA NAIP 2024"}   # the only credits an index may carry
AREA_RE = re.compile(r"[a-z0-9][a-z0-9,/-]{0,63}")
SET_RE = {k: re.compile(k + r"(?:\d{4})?-(?:stub-)?[0-9a-f]{12}") for k in KINDS}
FILE_RE = re.compile(r"(?P<set>[a-z]+(?:\d{4})?-(?:stub-)?[0-9a-f]{12})/[a-z0-9]+(?:-[a-z0-9]+)*-(?P<h>[0-9a-f]{12})\.pmtiles")
SHA_RE = re.compile(r"[0-9a-f]{64}")
BUILT_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
INDEX_KEYS = {"v", "built", "dem", "naip", "contours", "off", "revoked"}
IMMUTABLE = "public, max-age=31536000, immutable"
INDEX_CC = "no-cache"
TRIES = 3


class Fail(Exception):
    pass


class AwsFail(Fail):
    """A failed aws CLI call; .code is the AWS error code (or a word), never the error text."""
    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


def _run(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def aws(args, run, timeout=300):
    try:
        r = run(["aws", *args], timeout=timeout)
    except subprocess.TimeoutExpired:
        raise AwsFail(f"aws {args[0]} {args[1]} timed out", "timeout") from None
    except OSError as e:   # the CLI itself couldn't run (missing binary, exec error)
        raise AwsFail(f"aws {args[0]} {args[1]} couldn't run ({type(e).__name__})", "cli") from None
    if r.returncode != 0:
        code = re.search(r"\(([A-Za-z0-9]+)\)", r.stderr or "")
        code = code.group(1) if code else "no error code"
        raise AwsFail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code})", code)
    return r


PAUSE = time.sleep   # between retries (check.py swaps in a no-op)


def aws_retry(args, run, pause=None, timeout=300):
    pause = pause or PAUSE
    for i in range(TRIES):
        try:
            return aws(args, run, timeout)
        except AwsFail as e:
            if i == TRIES - 1 or e.code in ("AccessDenied", "403", "NoSuchKey", "404", "PreconditionFailed",
                                            "ConditionalRequestConflict", "cli"):
                raise
            pause(2 ** i)


def aws_json(args, run):
    r = aws_retry(args, run)
    try:
        out = json.loads(r.stdout or "{}")
    except ValueError:
        raise Fail(f"aws {args[0]} {args[1]}: unreadable answer") from None
    if not isinstance(out, dict):
        raise Fail(f"aws {args[0]} {args[1]}: unreadable answer")
    return out


def mask(value):
    """Hide a secret (e.g. a Planetary Computer SAS token, LY5) from the Actions log before anything can print it."""
    if value:
        print(f"::add-mask::{value}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def valid_area(area):
    if not isinstance(area, str) or not AREA_RE.fullmatch(area):
        raise Fail("area must be 1-64 characters of a-z, 0-9, ',', '/', '-' (e.g. test, pilot, north, all)")
    return area


def photo_area(area):
    """layers.yml's area input for photos -> (area, close): "all-z17" = only the close-up (z17) files of area all (LY5c)."""
    return (area[:-4], True) if area.endswith("-z17") else (area, False)


# ---------- tiny PMTiles v3 / PNG writer + reader (stub builds, and the publish's format check) ----------

def png(w, h, rgb):
    """A w x h RGB PNG of one color."""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = (b"\x00" + bytes(rgb) * w) * h
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _read_varint(b, i):
    n = s = 0
    while True:
        if i >= len(b) or s > 63:
            raise Fail("not a PMTiles v3 archive (bad directory)")
        c = b[i]
        n |= (c & 0x7F) << s
        i += 1
        s += 7
        if not c & 0x80:
            return n, i


def pmtiles_one(tile, tile_type, meta, bounds=(-92.9, 42.4, -86.7, 47.1)):
    """A PMTiles v3 archive holding one tile at z0/0/0 (internal compression none, tile compression none)."""
    root = _varint(1) + _varint(0) + _varint(1) + _varint(len(tile)) + _varint(1)   # 1 entry: id 0, run 1, len, offset 0
    md = json.dumps(meta, sort_keys=True).encode()
    ro, mo = 127, 127 + len(root)
    to = mo + len(md)
    e7 = [int(round(v * 1e7)) for v in bounds]
    hdr = (b"PMTiles" + bytes([3]) + struct.pack("<QQQQQQQQQQQ", ro, len(root), mo, len(md), to, 0, to, len(tile), 1, 1, 1)
           + bytes([1, 1, 1, tile_type, 0, 0]) + struct.pack("<iiii", *e7) + bytes([0])
           + struct.pack("<ii", (e7[0] + e7[2]) // 2, (e7[1] + e7[3]) // 2))
    assert len(hdr) == 127
    return hdr + root + md + tile


def pmtiles_info(data):
    """Header fields + root directory entries of a PMTiles v3 archive (bytes); Fail (never a raw error) if it isn't one."""
    try:
        return _pmtiles_info(data)
    except Fail:
        raise
    except (zlib.error, struct.error, ValueError, IndexError, TypeError, UnicodeDecodeError, OverflowError):
        raise Fail("not a PMTiles v3 archive (unreadable header or directory)") from None


def _pmtiles_info(data):
    if len(data) < 127 or data[:7] != b"PMTiles" or data[7] != 3:
        raise Fail("not a PMTiles v3 archive")
    (ro, rl, mo, ml, lo, ll, to, tl, na, ne, nc) = struct.unpack("<QQQQQQQQQQQ", data[8:96])
    clustered, icomp, tcomp, ttype, minz, maxz = data[96:102]
    if ro + rl > len(data) or mo + ml > len(data) or to + tl > len(data) or not rl:
        raise Fail("not a PMTiles v3 archive (offsets past the end)")
    d = data[ro:ro + rl]
    if icomp == 2:
        d = zlib.decompress(d, 31)
    elif icomp != 1:
        raise Fail("PMTiles directory compression not supported here")
    n, i = _read_varint(d, 0)
    if n > len(d):
        raise Fail("not a PMTiles v3 archive (bad directory)")
    cols = []
    for _ in range(4):
        col = []
        for _ in range(n):
            v, i = _read_varint(d, i)
            col.append(v)
        cols.append(col)
    ids, runs, lens, offs = cols
    entries, tid, prev_end = [], 0, 0
    for k in range(n):
        tid += ids[k]
        off = prev_end if offs[k] == 0 and k else offs[k] - 1
        entries.append((tid, runs[k], off, lens[k]))
        prev_end = off + lens[k]
    return {"tile_type": ttype, "tile_compression": tcomp, "minzoom": minz, "maxzoom": maxz, "entries": entries,
            "tile_data": (to, tl), "addressed": na,
            "metadata": json.loads((zlib.decompress(data[mo:mo + ml], 31) if icomp == 2 and ml else data[mo:mo + ml])
                                   or b"{}")}


# ---------- index schema (S83: allowlisted keys and types) ----------

def _int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _file_ref(v, set_name, extra=()):
    """{file, size, sha256} (+ extra keys) pointing at a content-hashed archive in its own set folder."""
    if not isinstance(v, dict) or set(v) != {"file", "size", "sha256", *extra}:
        raise Fail("index entry: a file reference has missing or unknown keys")
    m = FILE_RE.fullmatch(v["file"]) if isinstance(v["file"], str) else None
    if not m or m.group("set") != set_name:
        raise Fail("index entry: an archive name isn't <set>/<name>-<sha12>.pmtiles in its own set")
    if not _int(v["size"], 0, 1 << 40) or not isinstance(v["sha256"], str) or not SHA_RE.fullmatch(v["sha256"]) \
            or v["sha256"][:12] != m.group("h"):
        raise Fail("index entry: a file's size / sha256 is malformed or doesn't match its name")
    if "max" in extra and not _int(v["max"], 0, 22):
        raise Fail("index entry: a file's max zoom is malformed")
    return v["file"]


ENTRY_KEYS = {
    "dem": {"set", "credit", "encoding", "tile", "min", "max", "file", "size", "sha256", "packs", "area", "stub"},
    "naip": {"set", "credit", "tile", "min", "max", "low", "chunk_z", "chunks", "missing", "packs", "area", "stub"},
}


def check_entry(kind, entry, partial=False):
    """Validates one index entry; returns every archive name it points at. partial (a naip build's own entry, never the
    index's): low may be None = keep the live one (LY5, merge_live)."""
    if not isinstance(entry, dict) or set(entry) - (set(CLOSE_KEYS) if kind == "naip" else set()) != ENTRY_KEYS[kind]:
        raise Fail(f"index entry {kind}: missing or unknown keys")
    s = entry["set"]
    if not isinstance(s, str) or not SET_RE[kind].fullmatch(s):
        raise Fail(f"index entry {kind}: malformed set")
    if entry["credit"] != CREDIT[kind]:
        raise Fail(f"index entry {kind}: credit isn't {CREDIT[kind]!r}")
    if not _int(entry["min"], 0, 22) or not _int(entry["max"], entry["min"] if _int(entry["min"], 0, 22) else 0, 22):
        raise Fail(f"index entry {kind}: min / max zoom malformed")
    valid_area(entry["area"])
    if not isinstance(entry["stub"], bool):
        raise Fail(f"index entry {kind}: stub must be true or false")
    files = []
    if kind == "dem":
        if entry["encoding"] != "terrarium" or entry["tile"] not in (256, 512):
            raise Fail("index entry dem: encoding must be terrarium and tile 256 or 512")
        files.append(_file_ref({k: entry[k] for k in ("file", "size", "sha256")}, s))
    else:
        if entry["tile"] not in (256, 512):
            raise Fail("index entry naip: tile must be 256 or 512")
        if not (partial and entry["low"] is None):
            files.append(_file_ref(entry["low"], s, ("max",)))
        if not _int(entry["chunk_z"], 0, 22) or not isinstance(entry["chunks"], dict) \
                or not isinstance(entry["missing"], list):
            raise Fail("index entry naip: chunk_z / chunks / missing malformed")
        for k in [*entry["chunks"], *entry["missing"]]:
            if not isinstance(k, str) or not re.fullmatch(r"\d{1,2}/\d{1,7}/\d{1,7}", k) \
                    or int(k.split("/")[0]) != entry["chunk_z"]:
                raise Fail("index entry naip: a chunk key isn't <chunk_z>/<x>/<y>")
        if entry["missing"] != sorted(set(entry["missing"]) - set(entry["chunks"])):
            raise Fail("index entry naip: missing must be a sorted list of chunk keys that aren't in chunks")
        files += [_file_ref(v, s, ("max",)) for v in entry["chunks"].values()]
        if "close_off" in entry and ("close" in entry or partial):   # hidden is a state of the live index, never of a build
            raise Fail("index entry naip: close_off (hidden close-up photos) can't be in a build or beside close")
        if close_key(entry) in entry:
            files += check_close(entry, s)
    if not isinstance(entry["packs"], dict):
        raise Fail(f"index entry {kind}: packs malformed")
    for k, v in entry["packs"].items():
        if not re.fullmatch(r"\d{3}", k):
            raise Fail(f"index entry {kind}: a pack key isn't a 3-digit county FIPS")
        files.append(_file_ref(v, s, ("max",) if kind == "naip" else ()))
    return files


CLOSE_KEYS = ("close", "close_off")   # LY5c: the close-up files; close_off = hidden (what=naip-off revoke=z17)


def close_key(entry):
    return "close_off" if "close_off" in (entry or {}) else "close"


def check_close(entry, set_name):
    """LY5c: the entry's optional close-up files (shown or hidden), exactly as src/map/photos.js (satOf) takes them: z17 beside photos to z16,
    one file per chunk square, named after it. The entry's own max stays 16 (older pages turn down more)."""
    c = entry[close_key(entry)]
    if not isinstance(c, dict) or set(c) != {"max", "chunk_z", "chunks"} or entry["max"] != 16 or not _int(c["max"], 17, 17) \
            or not _int(c["chunk_z"], 0, 17) or c["chunk_z"] != entry["chunk_z"] or not isinstance(c["chunks"], dict) or not c["chunks"]:
        raise Fail("index entry naip: close must be {max: 17, chunk_z, chunks} beside photos to z16")
    files = []
    for k, v in c["chunks"].items():
        f = _file_ref(v, set_name, ("max",))
        if not re.fullmatch(r"\d{1,2}/\d{1,7}/\d{1,7}", k) or int(k.split("/")[0]) != c["chunk_z"] or v["max"] != c["max"] \
                or not f.startswith(f"{set_name}/z17-{k.replace('/', '-')}-"):
            raise Fail("index entry naip: a close-up file isn't <chunk_z>/<x>/<y>: <set>/z17-<chunk_z>-<x>-<y>-<sha12>.pmtiles")
        files.append(f)
    return files


def close_chunks(entry):
    """{chunk key: file ref} of an entry's close-up files, hidden ones too ({} without any)."""
    return ((entry or {}).get(close_key(entry)) or {}).get("chunks") or {}


def check_contours(c):
    if not isinstance(c, dict) or set(c) != {"unit", "thresholds"} or c["unit"] != "ft" or not isinstance(c["thresholds"], dict):
        raise Fail("index: contours must be {unit: ft, thresholds: {zoom: [minor, major]}}")
    for z, t in c["thresholds"].items():
        if not re.fullmatch(r"\d{1,2}", z) or not isinstance(t, list) or len(t) != 2 \
                or not all(_int(x, 1, 10000) for x in t) or t[0] >= t[1]:
            raise Fail("index: contours thresholds must be {zoom: [minor, major]} in whole feet")


def check_index(idx):
    if not isinstance(idx, dict) or idx.get("v") != 1 or not set(idx) <= INDEX_KEYS:
        raise Fail("index: not a v1 layers index")
    if "built" in idx and not (isinstance(idx["built"], str) and BUILT_RE.fullmatch(idx["built"])):
        raise Fail("index: built isn't a UTC timestamp")
    for k in KINDS:
        if idx.get(k) is not None:
            check_entry(k, idx[k])
    if idx.get("contours") is not None:
        check_contours(idx["contours"])
    if idx.get("off") is not None:   # LY3d: kinds switched off on purpose (what=off); such a kind has no entry
        o = idx["off"]
        if not isinstance(o, list) or not o or not all(k in KINDS for k in o) or len(set(o)) != len(o) \
                or o != sorted(o) or any(idx.get(k) is not None for k in o):
            raise Fail("index: off must be a sorted list of kinds that have no entry")
    if idx.get("revoked") is not None:   # LY4b: bad sets pages drop on a fresh read; never a live entry's set
        r = idx["revoked"]
        if not isinstance(r, list) or not r or not all(isinstance(x, str) and valid_set(x) for x in r) \
                or len(set(r)) != len(r) or r != sorted(r) or len(r) > 100 \
                or any(isinstance(idx.get(k), dict) and idx[k].get("set") in r for k in KINDS):
            raise Fail("index: revoked must be a sorted list of up to 100 set names, none of them live")
    return idx


def valid_set(name):
    return any(SET_RE[k].fullmatch(name) for k in KINDS)


# ---------- build ----------

STUB = {
    # Terrarium: elevation = R*256 + G + B/256 - 32768, so (128, 0, 0) is 0 m; 512 px tiles as the real DEM will be.
    "dem": {"px": 512, "rgb": (128, 0, 0)},
    "naip": {"px": 256, "rgb": (128, 128, 128)},
}


def build(kind, area, out, env=os.environ, now=None, dem=None):
    """A real dem build (DEM_SET pinned, LY3) or a stub (see the module doc). Returns layer.json's dict. dem: the
    real-build function (check.py passes a fake; default tools/layers_dem.py's build)."""
    valid_area(area)
    if kind not in KINDS:
        raise Fail(f"kind must be one of {', '.join(KINDS)}")
    if kind == "naip" and env.get(PIN[kind], "").strip():
        raise Fail(f"{PIN[kind]} is pinned: tools/layers_naip.py builds the photos (layers.yml what=naip)")
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Fail("the build folder isn't empty")
    if kind == "dem" and env.get(PIN[kind], "").strip():
        if dem is None:
            import layers_dem
            dem = layers_dem.build
        try:
            entry, files = dem(area, out, env)
        except Exception as e:   # layers_dem.Fail: its one line. Anything else is a bug: the traceback goes to the log
            if type(e).__name__ == "Fail":   # (public elevation data and paths only), then one ::error:: line
                raise Fail(str(e)) from None
            traceback.print_exc()
            raise Fail(f"dem build failed ({type(e).__name__}: {str(e)[:300]}); traceback above") from None
        entry = {**entry, "area": area, "stub": False}
        check_entry(kind, entry)
        layer = {"v": 1, "kind": kind, "area": area, "stub": False,
                 "built": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "entry": entry, "files": [{"name": n, "size": s, "sha256": h} for n, s, h in files]}
        (out / "layer.json").write_text(json.dumps(layer, indent=1, sort_keys=True), encoding="utf-8")
        print(f"built dem set {entry['set']} for area {area}: {len(files)} archive(s), "
              f"{sum(s for _, s, _ in files)} bytes")
        return layer
    st = STUB[kind]
    set_name = f"{kind}-stub-" + hashlib.sha256(f"stub:{kind}:{area}".encode()).hexdigest()[:12]
    tile = png(st["px"], st["px"], st["rgb"])
    meta = {"name": f"{kind} stub ({area})", "attribution": CREDIT[kind], "stub": True,
            "description": "LY1 test archive: one z0 tile, not real data"}
    arc = pmtiles_one(tile, 2, meta)
    h = hashlib.sha256(arc).hexdigest()
    name = f"{set_name}/{kind}-{h[:12]}.pmtiles"
    (out / set_name).mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(arc)
    f = {"file": name, "size": len(arc), "sha256": h}
    if kind == "dem":
        entry = {"set": set_name, "credit": CREDIT[kind], "encoding": "terrarium", "tile": st["px"], "min": 0, "max": 0,
                 **f, "packs": {}}
    else:
        entry = {"set": set_name, "credit": CREDIT[kind], "tile": st["px"], "min": 0, "max": 0, "low": {**f, "max": 0},
                 "chunk_z": 9, "chunks": {}, "missing": [], "packs": {}}
    entry.update(area=area, stub=True)
    check_entry(kind, entry)
    layer = {"v": 1, "kind": kind, "area": area, "stub": True,
             "built": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "entry": entry, "files": [{"name": name, "size": len(arc), "sha256": h}]}
    (out / "layer.json").write_text(json.dumps(layer, indent=1, sort_keys=True), encoding="utf-8")
    print(f"built a {kind} stub for area {area}: 1 archive, {len(arc)} bytes ({URL}{name})")
    return layer


# ---------- publish ----------

def entry_refs(kind, entry):
    """Every {file, size, sha256} dict in an (already checked) entry."""
    refs = [entry] if kind == "dem" else [*([entry["low"]] if entry["low"] else []), *entry["chunks"].values(),
                                                *close_chunks(entry).values()]
    return refs + list(entry["packs"].values())


def check_local(d, kind):
    """layer.json + the folder, fail closed. Returns (layer, [(name, size, sha256)])."""
    d = Path(d)
    try:
        layer = json.loads((d / "layer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Fail("layer.json missing or not JSON") from None
    if not isinstance(layer, dict) or layer.get("v") != 1 or layer.get("kind") != kind:
        raise Fail(f"layer.json isn't a v1 {kind} build")
    valid_area(layer.get("area"))
    entry = layer.get("entry")
    named = check_entry(kind, entry, partial=True)
    if entry["area"] != layer["area"] or entry["stub"] != bool(layer.get("stub")):
        raise Fail("layer.json: entry area / stub don't match the build")
    files = layer.get("files")
    if not isinstance(files, list) or not all(isinstance(f, dict) for f in files):
        raise Fail("layer.json: files malformed")
    listed = {f.get("name"): f for f in files}
    on_disk = {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()} - {"layer.json"}
    if set(named) != set(listed) or set(listed) != on_disk or len(listed) != len(files):
        raise Fail(f"layer.json lists {len(listed)} file(s), the index entry {len(set(named))}, the folder has "
                   f"{len(on_disk)}: they must be the same files")
    out = []
    for n, f in sorted(listed.items()):
        p = d / n
        size, h = p.stat().st_size, sha256(p)
        if f.get("size") != size or f.get("sha256") != h or FILE_RE.fullmatch(n).group("h") != h[:12]:
            raise Fail(f"{URL}{n}: size or sha256 doesn't match layer.json / its name")
        with open(p, "rb") as fh:
            head = fh.read(min(size, 1 << 20))
        if size <= 1 << 20:
            pmtiles_info(head)
        elif head[:7] != b"PMTiles" or head[7] != 3:
            raise Fail(f"{URL}{n}: not a PMTiles v3 archive")
        out.append((n, size, h))
    # every size / sha256 the entry carries must agree too (the page checks Save downloads against them)
    for v in entry_refs(kind, entry):
        f = listed.get(v["file"])
        if f is None or v["size"] != f["size"] or v["sha256"] != f["sha256"]:
            raise Fail(f"{URL}{v['file']}: the index entry's size / sha256 differ from layer.json")
    return layer, out


def listed_size(bucket, key, run):
    """Size of the object at exactly this key, or None if it isn't listed. Existence is decided only here (the role
    lists site/map/layers/; head / get on a missing key answer 403, which must never read as missing)."""
    out = aws_json(["s3api", "list-objects-v2", "--bucket", bucket, "--prefix", key, "--output", "json"], run)
    for o in out.get("Contents") or []:
        if isinstance(o, dict) and o.get("Key") == key:
            size = o.get("Size")
            if not _int(size, 0, 1 << 42):
                raise Fail(f"{URL}{key[len(PREFIX):]}: unreadable listing")
            return size
    return None


def head_sha256(bucket, key, run):
    """The sha256 metadata of a listed object (any read failure is fatal: the key is there)."""
    out = aws_json(["s3api", "head-object", "--bucket", bucket, "--key", key, "--output", "json"], run)
    return str((out.get("Metadata") or {}).get("sha256", ""))


def read_live(bucket, run, tmp):
    """(live index dict, its ETag), or ({}, None) when none is listed. Listed but unreadable / not a valid v1 index /
    no ETag: Fail (never start empty and drop the other kind). The ETag makes the index write conditional (R2)."""
    key = PREFIX + "index.json"
    if listed_size(bucket, key, run) is None:
        print("no live index yet: starting a new one")
        return {}, None
    dest = Path(tmp) / "live-index.json"
    try:
        r = aws_retry(["s3api", "get-object", "--bucket", bucket, "--key", key, "--output", "json", str(dest)], run)
    except AwsFail as e:
        raise Fail(f"couldn't read the live index ({e.code}); nothing published over it") from None
    try:
        etag = json.loads(r.stdout or "{}").get("ETag")
    except (ValueError, AttributeError):
        etag = None
    if not isinstance(etag, str) or not etag:
        raise Fail("couldn't read the live index's ETag; nothing published over it")
    try:
        return check_index(json.loads(dest.read_text(encoding="utf-8"))), etag
    except (ValueError, OSError, Fail):
        raise Fail("the live layers index isn't a valid v1 index; fix it or run what=off, then publish again") from None


def read_live_index(bucket, run, tmp):
    return read_live(bucket, run, tmp)[0]


class IndexUnsure(Fail):
    """A conditional index.json write got PreconditionFailed and the sha256 check that follows couldn't be read."""


def put_index(bucket, path, run, h, etag):
    """index.json, written only if it is still what was read (If-Match its ETag; If-None-Match * when none was listed).
    True if written; False when S3 says it changed since (PreconditionFailed / ConditionalRequestConflict) and
    index.json's sha256 metadata isn't this write's (if it is, an earlier try landed: True). IndexUnsure when that sha256
    check can't be read; other put failures raise as they are."""
    cond = ["--if-match", etag] if etag else ["--if-none-match", "*"]
    try:
        put(bucket, PREFIX + "index.json", path, "application/json", INDEX_CC, run, h, cond)
    except AwsFail as e:
        if e.code not in ("PreconditionFailed", "ConditionalRequestConflict", "412", "409"):
            raise
        # A retry after a lost answer (e.g. a 500 after S3 stored it) sees its own write as "changed": if index.json now
        # holds exactly these bytes (sha256 metadata), the write landed.
        try:
            same = listed_size(bucket, PREFIX + "index.json", run) is not None                 and head_sha256(bucket, PREFIX + "index.json", run) == h
        except Fail as e2:
            raise IndexUnsure(f"the {URL}index.json write got {e.code} and checking whether it landed failed ({e2})")                 from None
        if same:
            print("index.json already holds this write (an earlier try landed)")
            return True
        return False
    return True


def invalidate(paths, dist_id, run, done):
    ref = "layers-{}-{}-{}".format(os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
                                   hashlib.sha256(json.dumps(paths).encode()).hexdigest()[:12])
    batch = json.dumps({"Paths": {"Quantity": len(paths), "Items": paths}, "CallerReference": ref})
    try:
        aws_retry(["cloudfront", "create-invalidation", "--distribution-id", dist_id, "--invalidation-batch", batch], run)
    except AwsFail as e:
        raise Fail(f"{done} is already in S3, but the CloudFront invalidation failed ({e.code}): the edge can serve the "
                   f"old {URL}index.json until it expires; re-run to invalidate") from None
    print(f"invalidated {len(paths)} path(s): {', '.join(paths)}")


MAX_PUT = 5 * 10**9   # one S3 PUT; bigger needs a multipart upload (not built: the DEM is ~1-2 GB, a pack far less)


def put(bucket, key, path, ctype, cc, run, h=None, cond=()):
    h = h or sha256(path)
    size = Path(path).stat().st_size
    if size > MAX_PUT:
        raise Fail(f"{URL}{key[len(PREFIX):]} is over 5 GB: one PUT can't take it (multipart isn't built yet)")
    aws_retry(["s3api", "put-object", "--bucket", bucket, "--key", key, "--body", str(path), "--content-type", ctype,
               "--cache-control", cc,   # S3 checks the bytes against this SHA256 on upload
               "--checksum-sha256", base64.b64encode(bytes.fromhex(h)).decode(), "--metadata", f"sha256={h}", *cond], run,
              timeout=min(300 + size // (2 << 20), 480))   # 300 s + 1 s per 2 MB, max 8 min: 3 tries fit the 30 min job


def put_once(bucket, key, path, size, h, ctype, cc, run):
    """Upload an immutable, content-named object unless the same bytes are already there. True if uploaded."""
    have = listed_size(bucket, key, run)
    if have is None:
        put(bucket, key, path, ctype, cc, run, h)
        return True
    if have != size or head_sha256(bucket, key, run) != h:
        raise Fail(f"{URL}{key[len(PREFIX):]} is already there with other content (size / sha256); content-hashed "
                   f"files are never overwritten")
    return False


STATEWIDE = "all"   # the area of a statewide entry (LY3c: a narrower run never replaces it without the override)


class Refused(Fail):
    """may_replace said no (LY3c); .why is the reason(s), .live the live entry."""
    def __init__(self, msg, why, live):
        super().__init__(msg)
        self.why, self.live = why, live


def merge_live(kind, new, live):
    """LY5: a naip build's entry completed from the live entry of the same set (content-hashed archives of the same photos
    and recipe): the live chunks it didn't build stay, and a build without low takes the live low + packs, if those cover
    its area. "missing" is what the area still lacks. Any other build is returned as it is. Fail when low is nowhere.
    LY5c: a build of close-up files only is the live entry (which must be that set, for that area) with them added; any
    other build of the same set keeps the live close-up files. Hidden ones (close_off) stay hidden in both cases, so a
    run that was already building when they were hidden doesn't bring them back."""
    if kind != "naip" or new["stub"]:
        return new
    same = isinstance(live, dict) and not live["stub"] and live["set"] == new["set"]
    if new.get("close"):   # tools/layers_naip.py --join: such a build holds nothing else
        if new["low"] is not None or new["chunks"] or not same or live["area"] not in (new["area"], STATEWIDE):
            raise Fail(f"close-up photos go onto live photos of the same set ({new['set']}) for area {new['area']}, and the live "
                       f"index has none; nothing published. Run what=naip area={new['area']} first")
        return {**live, close_key(live): {**new["close"], "chunks": {**close_chunks(live), **new["close"]["chunks"]}}}
    out = dict(new)
    if same:
        out["chunks"] = {**live["chunks"], **new["chunks"]}
        if close_chunks(live):
            out[close_key(live)] = live[close_key(live)]
    out["missing"] = sorted(set(new["missing"]) - set(out["chunks"]))
    if out["low"] is None:
        if not same or live["area"] not in (new["area"], STATEWIDE):
            raise Fail(f"this naip build has no low archive and the live index has none of its set ({new['set']}) for "
                       f"area {new['area']}; nothing published. Re-run the failed low job, or start a new run")
        out["low"], out["packs"] = live["low"], live["packs"]
    return out


def may_replace(kind, live, new, override=False):
    """LY3c: may this build's entry (new) replace the live index's entry of the same kind (live: a checked entry or
    None)? Returns "new" (no live entry), "ok" or "override"; Refused when it would shrink coverage: a non-statewide
    area over a statewide one (e.g. area=test over area=all leaves Topo on Pepin only), or a stub over a real build. The
    override (layers.yml input replace_statewide) lets it through on purpose, with a ::warning:: line. The advice
    follows each reason (LY3d): a narrower area -> run area=all; a stub -> its set pin is empty, restore it. LY5: nor may
    a naip build drop chunks the live entry has (a new set with failed chunks over a complete one)."""
    if live is None:
        return "new"
    why, fix = [], []
    if live["area"] == STATEWIDE and new["area"] != STATEWIDE:
        why.append(f"area {new['area']} would replace the statewide (area {STATEWIDE}) entry")
        fix.append(f"run area={STATEWIDE}")
    if not live["stub"] and new["stub"]:
        why.append("a stub would replace a real build")
        fix.append(f"restore the {PIN[kind]} pin in layers.yml (an empty pin builds a stub"
                   + ("; its value: python3 tools/layers_dem.py --set" if kind == "dem" else "") + ") and run again")
    lost = set(live.get("chunks") or ()) - set(new.get("chunks") or ()) if "chunks" in new else ()
    if lost and not why:
        why.append(f"{len(lost)} photo chunk(s) the live entry has would be gone")
        fix.append("re-run this run's failed jobs (gh run rerun <id> --failed), which publishes again")
    if not why:
        return "ok"
    if override:
        print(f"::warning::map layers: replacing the live {kind} entry (set {live['set']}, area {live['area']}) on "
              f"purpose (replace_statewide): {'; '.join(why)}")
        return "override"
    raise Refused(f"refused: this {kind} build ({'; '.join(why)}); the live entry is set {live['set']}, area "
                  f"{live['area']}. Nothing published over it. To fix: {'; and '.join(fix)}. Only if you mean to "
                  f"replace it with this build, re-run with -f replace_statewide=true", why, live)


def is_off(idx, kind):
    return kind in (idx.get("off") or [])


def off_refusal(kind, idx, uploaded):
    extra = (f" {uploaded} archive(s) this run uploaded are in S3 but not in the index (harmless: content-hashed, "
             f"nothing points at them).") if uploaded is not None else ""
    return Fail(f"refused: {kind} was switched off (what=off, built {idx.get('built', 'unknown')}); nothing published."
                f"{extra} Re-run with -f switch_on=true to turn it back on")


def guarded_index(bucket, kind, layer, override, run, tmp, uploaded=None, switch_on=False, first_built=None,
                  first_off=False):
    """The live index (read from S3 here, never the build's view; unreadable = Fail), once may_replace allows this
    build's entry over it. uploaded (the second check, after the uploads): how many archives this run put; any Fail
    then says they are in S3 but not indexed, and a refusal says the live index changed during the run (the first
    check, on the same build and override, allowed it). Returns (idx, ETag, this build's entry completed by merge_live).
    R2: a kind listed off in the live index is never switched back on quietly: refused unless switch_on (layers.yml
    input switch_on); and at the second read (first_built = the first read's built) a switch_on publish still stops
    if a new off landed during the uploads (the kind is off and built changed)."""
    try:
        idx, etag = read_live(bucket, run, tmp)
        entry = merge_live(kind, layer["entry"], idx.get(kind))
        may_replace(kind, idx.get(kind), entry, override)
    except Refused as e:
        if uploaded is None:
            raise
        raise Fail(f"refused: the live {URL}index.json changed during this run: its {kind} entry is now set "
                   f"{e.live['set']}, area {e.live['area']} ({'; '.join(e.why)}). Nothing published over it. "
                   f"{uploaded} archive(s) this run uploaded are in S3 but not in the index (harmless: content-hashed, "
                   f"nothing points at them). Check who published, then run again if this build should win") from None
    except Fail as e:
        if uploaded is None:
            raise
        e.args = (f"{e} ({uploaded} archive(s) this run uploaded are in S3 but not in the index; harmless)",)
        raise   # same class (an AwsFail keeps its .code)
    if is_off(idx, kind):
        if not switch_on and uploaded is not None and not first_off:
            raise Fail(f"refused: what=off landed during this run (built {idx.get('built', 'unknown')}); the off index "
                       f"stays. {uploaded} archive(s) this run uploaded are in S3 but not in the index (harmless). Only "
                       f"if {kind} should come back on: re-run with -f switch_on=true")
        if not switch_on:
            raise off_refusal(kind, idx, uploaded)
        if uploaded is not None and idx.get("built") != first_built:
            raise Fail(f"refused: a new what=off (built {idx.get('built', 'unknown')}) landed during this run; nothing "
                       f"published. {uploaded} archive(s) this run uploaded are in S3 but not in the index (harmless). "
                       f"Re-run with -f switch_on=true if {kind} should come back on")
        if uploaded is None:
            print(f"::warning::map layers: {kind} is switched off (built {idx.get('built', 'unknown')}); switch_on: "
                  f"this publish turns it back on")
    return idx, etag, entry


def merge_revoked(idx, kind, entry, override, revoke, say):
    """LY4b: the revoked list after this publish (the live list + revoke). The set being published is taken off it
    only with the override (a ::warning:: when say); the other kind's live set may never be on it."""
    rv = sorted(set(idx.get("revoked") or []) | set(revoke))
    if len(rv) > 100:
        raise Fail(f"revoke: the revoked list would hold {len(rv)} sets (max 100); nothing published")
    if entry["set"] in rv:
        if not override:
            raise Fail(f"set {entry['set']} is revoked in the live index; nothing published over it. Re-run with "
                       f"-f replace_statewide=true to publish it again (and take it off the revoked list)")
        if say:
            print(f"::warning::map layers: set {entry['set']} was revoked; publishing it again takes it off the list "
                  f"(replace_statewide)")
        rv.remove(entry["set"])
    for k in KINDS:
        if k != kind and isinstance(idx.get(k), dict) and idx[k].get("set") in rv:
            raise Fail(f"revoke: set {idx[k]['set']} is the live {k} entry; nothing published")
    return rv


def publish(d, kind, bucket, dist_id, run=_run, dry=False, now=None, area=None, override=False, switch_on=False, revoke=()):
    layer, files = check_local(d, kind)
    if area is not None and valid_area(area) != layer["area"]:
        raise Fail(f"the build is for area {layer['area']}, but this run asked for area {area}; nothing published")
    revoke = sorted(set(revoke))
    if any(not isinstance(x, str) or not valid_set(x) for x in revoke):
        raise Fail("revoke: each item must be a set name like dem-<12 hex> (comma-separated); nothing published")
    if layer["entry"]["set"] in revoke:
        raise Fail(f"revoke: this run publishes set {layer['entry']['set']}; it can't revoke it too; nothing published")
    print(f"{kind} build for area {layer['area']}{' (stub)' if layer['stub'] else ''}: {len(files)} archive(s), "
          f"{sum(s for _, s, _ in files)} bytes")
    if dry:
        for n, s, _ in files:
            print(f"would upload {URL}{n} ({s} bytes) unless it's already there")
        if kind == "naip":
            print(f"photos: {len(layer['entry']['chunks'])} chunk(s) in this build, {len(layer['entry']['missing'])} of "
                  f"the area's not (a publish takes off the ones the live index has, and lists the rest as missing); "
                  f"{len(close_chunks(layer['entry']))} close-up (z17) file(s)")
        if revoke:
            print(f"would add {len(revoke)} set(s) to the index's revoked list: {', '.join(revoke)}")
        print(f"would check the live {URL}index.json may take this entry (area {layer['area']}), write "
              f"{URL}index-<sha12>.json and {URL}index.json with it, then invalidate {URL}index.json")
        return "dry-run"
    with tempfile.TemporaryDirectory() as tmp:   # LY3c: refuse before uploading anything
        first = guarded_index(bucket, kind, layer, override, run, tmp, switch_on=switch_on)[0]
        first_built, first_off = first.get("built"), is_off(first, kind)
        merge_revoked(first, kind, layer["entry"], override, revoke, False)   # LY4b: refuse before uploading too
    up = skip = 0
    for n, s, h in files:
        if put_once(bucket, PREFIX + n, Path(d) / n, s, h, "application/octet-stream", IMMUTABLE, run):
            up += 1
        else:
            skip += 1
    print(f"archives: {up} uploaded, {skip} already there")
    with tempfile.TemporaryDirectory() as tmp:
        live, etag, entry = guarded_index(bucket, kind, layer, override, run, tmp, up, switch_on, first_built, first_off)
        idx = dict(live)
        idx["v"] = 1
        idx[kind] = entry
        rv = merge_revoked(idx, kind, layer["entry"], override, revoke, True)
        idx.pop("revoked", None)
        if rv:
            idx["revoked"] = rv
        rest = [k for k in (idx.pop("off", None) or []) if k != kind]   # only with switch_on (guarded_index)
        if rest:
            idx["off"] = rest
        idx["built"] = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        check_index(idx)
        mine = {n for n, _, _ in files}
        for k in KINDS:   # carried entries (and, LY5, archives merge_live kept): every file they name must still be there
            if idx.get(k) is not None:
                gone = [r["file"] for r in entry_refs(k, idx[k])
                        if not (k == kind and r["file"] in mine) and listed_size(bucket, PREFIX + r["file"], run) is None]
                if gone:
                    raise Fail(f"the live index's {k} entry names {len(gone)} archive(s) that aren't there; "
                               f"fix it or run what=off, then publish again")
        body = json.dumps(idx, sort_keys=True, separators=(",", ":")).encode()
        h = hashlib.sha256(body).hexdigest()
        p = Path(tmp) / "index.json"
        p.write_bytes(body)
        put_once(bucket, PREFIX + f"index-{h[:12]}.json", p, len(body), h, "application/json", IMMUTABLE, run)
        try:
            done = put_index(bucket, p, run, h, etag)   # last: archives first; only over the index just read
        except IndexUnsure as e:
            raise Fail(f"{e}: {URL}index.json may or may not hold this run's index (sha256 {h[:12]}); check with "
                       f"curl -s https://wishootinghours.com{URL}index.json | sha256sum. {up} archive(s) this run "
                       f"uploaded are in S3. Run again if it doesn't match") from None
        if not done:
            raise Fail(f"the live {URL}index.json changed between this run's last read and its write; nothing "
                       f"published. {up} archive(s) this run uploaded are in S3 but not in the index (harmless). "
                       f"Run again")
    print(f"index: {URL}index.json now lists {', '.join(k for k in KINDS if idx.get(k)) or 'nothing'}"
          f"{f', {len(rv)} revoked set(s)' if rv else ''} (rollback copy {URL}index-{h[:12]}.json)")
    if kind == "naip":
        print(f"photos: {len(entry['chunks'])} chunk(s) of area {entry['area']} listed, {len(entry['missing'])} missing")
        if entry["missing"]:
            print(f"::warning::map layers: {len(entry['missing'])} photo chunk(s) of area {entry['area']} aren't published "
                  f"(listed as missing in {URL}index.json; the map keeps the coarser z{entry['low']['max']} photos there): "
                  f"{', '.join(entry['missing'][:20])}. Run what=naip area={entry['area']} again: it builds only those")
        # A new set starts without close-up files, and an index that went off no longer knows them. Said, not refused: the
        # one override (replace_statewide) would let failed chunks through too.
        was = len(close_chunks(live.get(kind)))
        if not close_chunks(entry) and (was or first_off):
            print(f"::warning::map layers: these photos have no close-up (z17) files"
                  f"{f'; the replaced ones had {was}' if was else ' (any from before the switch-off are not listed)'}. The map "
                  f"shows the z16 photos up close until what=naip area={entry['area']}-z17 has run")
        far = sorted(set(entry["chunks"]) - set(close_chunks(entry)))
        if close_chunks(entry):
            print(f"close-up photos (z17): {len(close_chunks(entry))} square(s) listed, {len(far)} without")
        if "close_off" in entry:
            print(f"::warning::map layers: the close-up photos are hidden and stay hidden ({len(close_chunks(entry))} square(s); "
                  f"the map shows the z16 ones). To show them: {SHOW_CLOSE}")
        if close_chunks(entry) and far:
            print(f"::warning::map layers: {len(far)} square(s) have no close-up photos (the map keeps the z16 ones there): "
                  f"{', '.join(far[:20])}. Run what=naip area={entry['area']}-z17: it builds only those")
    invalidate([URL + "index.json"], dist_id, run, f"the new {URL}index.json")
    return "published"


def off_index(now=None, revoked=()):
    """LY3d: the index what=off writes: v1, no entries (today's page: Map only, nothing removed), every kind listed off
    (the page can tell this deliberate switch-off from a 404 or an access fault); LY4b: the live revoked list carried."""
    idx = {"v": 1, "built": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "off": sorted(KINDS)}
    if revoked:
        idx["revoked"] = sorted(revoked)
    return check_index(idx)


def off(bucket, dist_id, run=_run, dry=False, now=None, revoke=()):
    """revoke (LY4b / R2: layers.yml input revoke with what=off): set names merged into the off index's revoked list.
    Off never refuses over them (the kill switch always lands), but LY4c: invalid names, or sets the 100 cap dropped,
    make the run red after the write and invalidation (the revoke didn't fully land; the names are never echoed)."""
    good = sorted({x for x in revoke if isinstance(x, str) and valid_set(x)})
    bad = len(set(revoke)) - len(good)
    if bad:
        print(f"::warning::map layers: off: {bad} revoke item(s) aren't set names (dem-<12 hex>); ignored. "
              f"Going off anyway")
    if dry:
        print(f"would write the off index to {URL}index.json (off: {', '.join(sorted(KINDS))}) and invalidate it "
              f"(archives and rollback copies stay)")
        if bad:
            raise Fail(f"off (dry run): {bad} revoke name(s) aren't set names (dem-<12 hex>); a real run would go off, "
                       f"then end red")
        return "dry-run"
    dropped = []
    problem = off_write(bucket, run, now, good, dropped)
    print(f"wrote the off index to {URL}index.json: the map shows only the Map style (archives and rollback copies "
          f"stay)")
    lost = [f"{bad} revoke name(s) weren't set names"] if bad else []
    if dropped:
        lost.append(f"{dropped[0]} set(s) were dropped (the revoked list holds at most 100)")
    if lost:   # LY4c: re-running off keeps Topo off (it merges into the live list); a switch_on publish turns it back on
        problem = "; ".join(x for x in (problem, f"off is in place, but {' / '.join(lost)}: to stay off, run off again "
                                       f"with the corrected names (gh workflow run layers.yml -f what=off -f "
                                       f"revoke=<the set(s)>); only when turning Topo back on, publish with "
                                       f"revoke=<the set(s)> -f switch_on=true") if x)
    try:
        invalidate([URL + "index.json"], dist_id, run, f"the off index at {URL}index.json")
    except Fail as e:   # the revoke problem must not be lost behind a failed invalidation
        raise Fail("; ".join(x for x in (str(e), problem) if x)) from None
    if problem:
        raise Fail(problem)
    return "off"


def off_revoked(live, revoke, dropped=None):
    """The off index's revoked list: the live list + revoke, capped at 100 (newest input first kept; a ::warning::).
    LY4c: how many sets the cap dropped goes into dropped (a list, replaced each call) so off can end red."""
    want = set(revoke) | set((live or {}).get("revoked") or [])
    inp = sorted(set(revoke))[:100]
    rest = sorted(set((live or {}).get("revoked") or []) - set(inp))
    if len(want) > 100:
        print(f"::warning::map layers: off: the revoked list would hold {len(want)} sets; keeping 100")
    out = sorted(inp + rest[:100 - len(inp)])
    if dropped is not None:
        dropped[:] = [len(want) - len(out)] if len(want) > len(out) else []
    return out


def off_write(bucket, run, now, revoke=(), dropped=None):
    """Writes the off index. The kill switch always lands: read the live index (for its ETag and its revoked list, LY4b),
    write conditionally, re-read once and retry if it changed in between; if the read fails, it changes again, or the
    conditional write fails any other way (an AwsFail, or a Fail while checking a lost answer), write it
    unconditionally. Returns "" or the problem to report after the invalidation (exit 1); dropped: see off_revoked."""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "index.json"
        for attempt in (1, 2):
            try:
                live, etag = read_live(bucket, run, tmp)
            except Fail as e:
                print(f"::warning::map layers: off: the live index couldn't be read ({e}); writing the off index anyway")
                p.write_bytes(json.dumps(off_index(now, off_revoked(None, revoke, dropped)), sort_keys=True,
                                         separators=(",", ":")).encode())
                put(bucket, PREFIX + "index.json", p, "application/json", INDEX_CC, run)
                return (f"off is in place, but the revoked list couldn't be carried (the live index couldn't be read): "
                        f"to stay off, run off again once the index reads (gh workflow run layers.yml -f what=off -f "
                        f"revoke=<the bad set(s)>); only when turning Topo back on, publish with revoke=<the bad set(s)> "
                        f"-f switch_on=true")
            body = json.dumps(off_index(now, off_revoked(live, revoke, dropped)), sort_keys=True, separators=(",", ":")).encode()
            p.write_bytes(body)
            try:
                done = put_index(bucket, p, run, hashlib.sha256(body).hexdigest(), etag)
            except Fail as e:   # a CLI without --if-match, NotImplemented, OperationAborted, an unreadable check: still lands
                why = getattr(e, "code", "") or "unreadable answer"
                print(f"::warning::map layers: off: the conditional write failed ({why}); writing the off index "
                      f"unconditionally")
                put(bucket, PREFIX + "index.json", p, "application/json", INDEX_CC, run)
                return (f"off is in place, but its conditional write failed ({why}) and it was written "
                        f"unconditionally: check that nothing published over it (gh run list --workflow layers.yml)")
            if done:
                return ""
            print(f"::warning::map layers: off: the live index changed while off was writing (attempt {attempt}); "
                  f"reading it again")
        put(bucket, PREFIX + "index.json", p, "application/json", INDEX_CC, run)   # the kill switch lands regardless
        return (f"off is in place, but the live {URL}index.json kept changing while off wrote it: check that nothing "
                f"published over it (gh run list --workflow layers.yml)")


HIDE_CLOSE = "gh workflow run layers.yml -f what=naip-off -f revoke=z17"
SHOW_CLOSE = HIDE_CLOSE + "-on"


def edit_live(bucket, run, now, change, state, hint):
    """Writes change(live index) (None = leave it) over exactly the index it read; read again up to twice if it changed.
    Red with nothing written when it can't be read or keeps changing (state: what then isn't done)."""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "index.json"
        for attempt in (1, 2, 3):
            try:
                live, etag = read_live(bucket, run, tmp)
            except Fail as e:
                raise Fail(f"{state}: {e}. To hide every layer whatever the live index holds, run what=off") from None
            idx = change(live)
            if idx is None:
                return
            idx.update(v=1, built=(now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            body = json.dumps(check_index(idx), sort_keys=True, separators=(",", ":")).encode()
            p.write_bytes(body)
            if put_index(bucket, p, run, hashlib.sha256(body).hexdigest(), etag):
                return
            print(f"::warning::map layers: {state} yet: the live index changed while it was written (attempt {attempt})")
    raise Fail(f"{state}: the live {URL}index.json kept changing. Wait for the running publish, then run this again{hint}")


def close_switch(show, bucket, dist_id, run=_run, dry=False, now=None):
    """LY5c: hides only the close-up photos (the live entry's close becomes close_off, which pages ignore), or shows them
    again. Everything else in the index stays, and so does every file, so showing them needs no build. Already so = only
    the invalidation (a re-run after a failed one)."""
    old, new = CLOSE_KEYS[::-1] if show else CLOSE_KEYS
    word = "shown" if show else "hidden"
    if dry:
        print(f"would name the live photo entry's {old} {new} in {URL}index.json (close-up photos {word}) and invalidate it")
        return "dry-run"
    n = 0

    def change(live):
        nonlocal n
        e, n = live.get("naip"), len(close_chunks(live.get("naip")))
        if not n:
            raise Fail(f"there are no close-up photos in the live index, so none can be {word}; nothing changed. A close-up "
                       f"run that is still going will list its files: stop it, or run this again after it")
        if new in e:
            return None
        gone = [r for r in close_chunks(e).values() if show and listed_size(bucket, PREFIX + r["file"], run) is None]
        if gone:
            raise Fail(f"{len(gone)} of the {n} close-up file(s) aren't in the bucket any more; nothing changed")
        return {**live, "naip": {**{k: v for k, v in e.items() if k != old}, new: e[old]}}
    edit_live(bucket, run, now, change, f"the close-up photos are NOT {word}",
              "" if show else " (or without revoke, which hides all the photos)")
    print(f"close-up photos (z17): {n} square(s) {word} in {URL}index.json; everything else in it untouched (files stay)")
    if not show:
        print(f"to show them again: {SHOW_CLOSE}")
    invalidate([URL + "index.json"], dist_id, run, f"the index with the close-up photos {word}")
    return word


def off_one(kind, bucket, dist_id, run=_run, dry=False, now=None, revoke=()):
    """LY5: hides one kind (layers.yml what=naip-off: the photos) and leaves the rest of the live index exactly as it is:
    its entry goes, the kind joins the off list. Archives stay. Unlike off() it needs the live index (an unreadable one,
    or one that keeps changing, is red with nothing hidden: what=off always lands). It revokes nothing: set names in the
    revoke input are red after the write. LY5c: revoke z17 / z17-on is close_switch, and anything else that isn't a set
    name is refused first, so a mistyped z17 never hides every photo."""
    if kind == "naip" and list(revoke) in (["z17"], ["z17-on"]):
        return close_switch(revoke[0] == "z17-on", bucket, dist_id, run, dry, now)
    if any(not isinstance(x, str) or not valid_set(x) for x in revoke):
        raise Fail(f"{kind} is NOT off, nothing changed: with what=naip-off, revoke can only be z17 (hide just the close-up "
                   f"photos) or z17-on (show them again). To hide all the photos, leave revoke empty")
    others = ", ".join(k for k in KINDS if k != kind)
    if dry:
        print(f"would take {kind} out of the live {URL}index.json, list it off and invalidate it ({others} untouched)")
        return "dry-run"
    edit_live(bucket, run, now, lambda live: {**{k: v for k, v in live.items() if k != kind},
                                              "off": sorted({*(live.get("off") or []), kind})},
              f"{kind} is NOT off", " (or what=off, which hides every layer and always lands)")
    print(f"{kind} is off in {URL}index.json; {others} untouched (archives stay)")
    invalidate([URL + "index.json"], dist_id, run, f"the index without {kind}")
    if revoke:
        raise Fail(f"{kind} is off, but the revoke input was not applied: only what=off or a publish revokes sets")
    return "off"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--publish", action="store_true")
    g.add_argument("--off", action="store_true")
    ap.add_argument("--kind", default="")
    ap.add_argument("--area", default=None)   # build: default test; publish: when given, must match layer.json
    ap.add_argument("--out", default="")
    ap.add_argument("--dir", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--revoke", default="", help="publish: comma-separated set names to add to the revoked list (LY4b); "
                                                 "--off --kind naip: z17 / z17-on hides / shows only the close-up photos")
    ap.add_argument("--switch-on", action="store_true",
                    help="publish: turn a kind the live index lists off (what=off) back on (layers.yml input switch_on)")
    ap.add_argument("--replace-statewide", action="store_true",
                    help="publish: let a narrower area or a stub replace the live statewide / real entry (LY3c)")
    a = ap.parse_args(argv)
    a.area_given = a.area is not None
    a.area = a.area if a.area_given else "test"
    try:
        if a.build:
            if not a.out:
                raise Fail("--out is required")
            build(a.kind, a.area, a.out)
            return 0
        if a.publish and a.kind not in KINDS:
            raise Fail(f"--kind must be one of {', '.join(KINDS)}")
        if a.publish and a.kind == "naip" and a.area_given:   # LY5c: "all-z17" is a build for area all (close-up files only)
            a.area = photo_area(a.area)[0]
        bucket, dist_id = os.environ.get("SITE_BUCKET", ""), os.environ.get("SITE_DISTRIBUTION_ID", "")
        if not a.dry_run and not (bucket and dist_id):
            raise Fail("SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
        if a.publish:
            if not a.dir:
                raise Fail("--dir is required")
            publish(a.dir, a.kind, bucket, dist_id, dry=a.dry_run, area=a.area if a.area_given else None,
                            override=a.replace_statewide, switch_on=a.switch_on,
                    revoke=[x.strip() for x in a.revoke.split(",") if x.strip()])
        else:
            if a.kind and a.kind not in KINDS:
                raise Fail(f"--kind must be one of {', '.join(KINDS)}")
            how = (lambda *x, **k: off_one(a.kind, *x, **k)) if a.kind else off
            rv = [x.strip() for x in a.revoke.split(",") if x.strip()]
            if a.kind and a.revoke and not rv:   # LY5c: only blanks or commas is a typo too: off_one refuses it
                rv = [a.revoke]
            how(bucket, dist_id, dry=a.dry_run, revoke=rv)
        return 0
    except Fail as e:
        print(f"::error::map layers: {e}")
        return 1
    except OSError as e:   # a local file problem: its type only (no raw traceback)
        print(f"::error::map layers: local file error ({type(e).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
