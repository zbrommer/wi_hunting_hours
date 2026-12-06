#!/usr/bin/env python3
"""Map layers (imagery, terrain): build and publish to s3://$SITE_BUCKET/site/map/layers/ (cards LY1 + S77; design in
the private Architect notes, 2026-12-05-basemaps-terrain.md; docs/layers.md).

Run by .github/workflows/layers.yml (workflow_dispatch only):
    python3 tools/layers_s3.py --build --kind dem|naip --area test --out DIR     # job build: no AWS rights
    python3 tools/layers_s3.py --publish --kind dem|naip --dir DIR [--dry-run]   # job publish: wi-site-layers role
    python3 tools/layers_s3.py --off [--dry-run]                                 # job publish: delete index.json
Stdlib + the aws CLI. These layers are public-domain USDA / USGS data: no owner data, no removal list, nothing under
site/map/data/ (the layers role can't reach it, and this script only ever names keys under PREFIX).

--build (LY1): until the real recipes land (DEM in LY3, NAIP in LY5) every build is a stub: one tiny, valid PMTiles v3
  archive (one z0 PNG tile: Terrarium sea level for dem, flat gray for naip) plus layer.json, the build's own manifest
  (kind, set, area, the index entry, every file's name / size / sha256). A set pin (DEM_SET / NAIP_SET in layers.yml's
  env:) that isn't empty means a real build was asked for, which LY1 can't do: it stops.
--publish: fail closed, in this order: layer.json must parse, name only content-hashed files under its set's folder,
  match the folder exactly (no extra or missing file), every file's size + sha256 must match and every archive must be a
  PMTiles v3 file. Then each archive is uploaded (immutable; a key that already exists with the same size is skipped,
  one with another size stops the run: names are content hashes, so it's never overwritten); the live index.json is
  read (missing = a new index; unreadable for another reason = stop, so the other kind's entry is never dropped; not
  valid JSON / not v1 = a warning and a new index), this kind's entry replaced, and the new index written twice:
  index-<sha12>.json (immutable, kept for rollback) then index.json (no-cache) last; one CloudFront invalidation of
  /map/layers/index.json.
--off: deletes index.json (the page then shows only "Map"; archives and index-<sha12>.json copies stay for a rollback)
  and invalidates it. Deleting a missing key succeeds, so off can be run any time.
Logs: counts, public paths under /map/layers/ and AWS error codes only (never the bucket, distribution or account).
"""
import argparse, datetime, hashlib, json, os, re, struct, subprocess, sys, tempfile, time, zlib
from pathlib import Path

PREFIX = "site/map/layers/"   # served as /map/layers/ (CloudFront OriginPath /site)
URL = "/map/layers/"
KINDS = ("dem", "naip")
PIN = {"dem": "DEM_SET", "naip": "NAIP_SET"}   # layers.yml env pins; empty = not pinned yet (stub build)
AREA_RE = re.compile(r"[a-z0-9][a-z0-9,/-]{0,63}")
SET_RE = {k: re.compile(k + r"(?:\d{4})?-(?:stub-)?[0-9a-f]{12}") for k in KINDS}
FILE_RE = re.compile(r"(?P<set>[a-z]+(?:\d{4})?-(?:stub-)?[0-9a-f]{12})/[a-z0-9]+(?:-[a-z0-9]+)*-(?P<h>[0-9a-f]{12})\.pmtiles")
INDEX_KEYS = {"v", "built", "dem", "naip", "contours"}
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
    if r.returncode != 0:
        code = re.search(r"\(([A-Za-z0-9]+)\)", r.stderr or "")   # head-object's not-found code is "404"
        code = code.group(1) if code else "no error code"
        raise AwsFail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code})", code)
    return r


def aws_retry(args, run, pause=time.sleep):
    for i in range(TRIES):
        try:
            return aws(args, run)
        except AwsFail as e:
            if i == TRIES - 1 or e.code in ("AccessDenied", "NoSuchKey", "404", "NotFound", "PreconditionFailed"):
                raise
            pause(2 ** i)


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
    if not AREA_RE.fullmatch(area or ""):
        raise Fail("area must be 1-64 characters of a-z, 0-9, ',', '/', '-' (e.g. test, pilot, north, all)")
    return area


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
        if i >= len(b):
            raise Fail("not a PMTiles v3 archive (truncated directory)")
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
    """Header fields + root directory entries of a PMTiles v3 archive (bytes); Fail if it isn't one."""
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
            "tile_data": (to, tl), "metadata": json.loads(data[mo:mo + ml] or b"{}"), "addressed": na}


# ---------- build ----------

STUB = {
    # Terrarium: elevation = R*256 + G + B/256 - 32768, so (128, 0, 0) is 0 m; 512 px tiles as the real DEM will be.
    "dem": {"px": 512, "rgb": (128, 0, 0), "credit": "Elevation: USGS 3DEP"},
    "naip": {"px": 256, "rgb": (128, 128, 128), "credit": "Imagery: USDA NAIP 2024"},
}


def build(kind, area, out, env=os.environ, now=None):
    """LY1: a stub build (see the module doc). Returns layer.json's dict."""
    valid_area(area)
    if kind not in KINDS:
        raise Fail(f"kind must be one of {', '.join(KINDS)}")
    if env.get(PIN[kind], "").strip():
        raise Fail(f"{PIN[kind]} is pinned, but the real {kind} build isn't here yet (LY3 dem, LY5 naip); "
                   f"clear the pin to publish a stub")
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Fail("the build folder isn't empty")
    st = STUB[kind]
    set_name = f"{kind}-stub-" + hashlib.sha256(f"stub:{kind}:{area}".encode()).hexdigest()[:12]
    tile = png(st["px"], st["px"], st["rgb"])
    meta = {"name": f"{kind} stub ({area})", "attribution": st["credit"], "stub": True,
            "description": "LY1 test archive: one z0 tile, not real data"}
    arc = pmtiles_one(tile, 2, meta)
    h = hashlib.sha256(arc).hexdigest()
    name = f"{set_name}/{kind}-{h[:12]}.pmtiles"
    (out / set_name).mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(arc)
    f = {"file": name, "size": len(arc), "sha256": h}
    if kind == "dem":
        entry = {"set": set_name, "credit": st["credit"], "encoding": "terrarium", "tile": st["px"], "min": 0, "max": 0,
                 **f, "packs": {}}
    else:
        entry = {"set": set_name, "credit": st["credit"], "min": 0, "max": 0, "low": {**f, "max": 0}, "chunk_z": 9,
                 "chunks": {}, "packs": {}}
    entry.update(area=area, stub=True)
    layer = {"v": 1, "kind": kind, "area": area, "stub": True,
             "built": (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "entry": entry, "files": [{"name": name, "size": len(arc), "sha256": h}]}
    (out / "layer.json").write_text(json.dumps(layer, indent=1, sort_keys=True), encoding="utf-8")
    print(f"built a {kind} stub for area {area}: 1 archive, {len(arc)} bytes ({URL}{name})")
    return layer


# ---------- publish ----------

def entry_files(kind, entry):
    """Every archive name an index entry points at."""
    out = []
    if kind == "dem" and entry.get("file"):
        out.append(entry["file"])
    if kind == "naip" and isinstance(entry.get("low"), dict):
        out.append(entry["low"].get("file"))
    for group in ("chunks", "packs"):
        for v in (entry.get(group) or {}).values():
            out.append(v.get("file") if isinstance(v, dict) else None)
    return out


def check_entry(kind, entry):
    if not isinstance(entry, dict) or not SET_RE[kind].fullmatch(str(entry.get("set", ""))):
        raise Fail(f"index entry {kind}: missing or malformed set")
    files = entry_files(kind, entry)
    if not files:
        raise Fail(f"index entry {kind}: names no archive")
    for n in files:
        m = FILE_RE.fullmatch(str(n or ""))
        if not m or m.group("set") != entry["set"]:
            raise Fail(f"index entry {kind}: an archive name isn't <set>/<name>-<sha12>.pmtiles in its own set")
    return files


def check_index(idx):
    if not isinstance(idx, dict) or idx.get("v") != 1 or not set(idx) <= INDEX_KEYS:
        raise Fail("index: not a v1 layers index")
    for k in KINDS:
        if idx.get(k) is not None:
            check_entry(k, idx[k])
    return idx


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
    named = check_entry(kind, entry)
    if entry.get("area") != layer["area"] or bool(entry.get("stub")) != bool(layer.get("stub")):
        raise Fail("layer.json: entry area / stub don't match the build")
    listed = {f.get("name"): f for f in layer.get("files") or [] if isinstance(f, dict)}
    on_disk = {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()} - {"layer.json"}
    if set(named) != set(listed) or set(listed) != on_disk or len(listed) != len(layer.get("files") or []):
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
    for v in [entry] + [entry.get("low")] + list((entry.get("chunks") or {}).values()) + list((entry.get("packs") or {}).values()):
        if isinstance(v, dict) and v.get("file"):
            f = listed[v["file"]]
            if v.get("size") != f["size"] or v.get("sha256") != f["sha256"]:
                raise Fail(f"{URL}{v['file']}: the index entry's size / sha256 differ from layer.json")
    return layer, out


def head_size(bucket, key, run):
    """Size of an existing object, or None if it isn't there."""
    try:
        r = aws_retry(["s3api", "head-object", "--bucket", bucket, "--key", key, "--output", "json"], run)
    except AwsFail as e:
        if e.code in ("404", "NoSuchKey", "NotFound"):
            return None
        raise
    return int(json.loads(r.stdout or "{}").get("ContentLength", -1))


def read_live_index(bucket, run, tmp):
    """The live index (dict) or {} when there's none / it isn't a valid v1 index (warning). Other read errors: Fail."""
    dest = Path(tmp) / "live-index.json"
    try:
        aws_retry(["s3api", "get-object", "--bucket", bucket, "--key", PREFIX + "index.json", str(dest)], run)
    except AwsFail as e:
        if e.code == "NoSuchKey":
            print("no live index yet: starting a new one")
            return {}
        raise Fail(f"couldn't read the live index ({e.code}); nothing published over it") from None
    try:
        return check_index(json.loads(dest.read_text(encoding="utf-8")))
    except (ValueError, Fail):
        print("::warning::the live layers index isn't a valid v1 index: starting a new one")
        return {}


def invalidate(paths, dist_id, run):
    ref = "layers-{}-{}-{}".format(os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
                                   hashlib.sha256(json.dumps(paths).encode()).hexdigest()[:12])
    batch = json.dumps({"Paths": {"Quantity": len(paths), "Items": paths}, "CallerReference": ref})
    aws_retry(["cloudfront", "create-invalidation", "--distribution-id", dist_id, "--invalidation-batch", batch], run)
    print(f"invalidated {len(paths)} path(s): {', '.join(paths)}")


def put(bucket, key, path, ctype, cc, run):
    aws_retry(["s3api", "put-object", "--bucket", bucket, "--key", key, "--body", str(path), "--content-type", ctype,
               "--cache-control", cc], run)


def publish(d, kind, bucket, dist_id, run=_run, dry=False, now=None):
    layer, files = check_local(d, kind)
    print(f"{kind} build for area {layer['area']}{' (stub)' if layer.get('stub') else ''}: {len(files)} archive(s), "
          f"{sum(s for _, s, _ in files)} bytes")
    if dry:
        for n, s, _ in files:
            print(f"would upload {URL}{n} ({s} bytes) unless it's already there")
        print(f"would write {URL}index-<sha12>.json and {URL}index.json with this {kind} entry, then invalidate "
              f"{URL}index.json")
        return "dry-run"
    up = skip = 0
    for n, s, _ in files:
        have = head_size(bucket, PREFIX + n, run)
        if have is None:
            put(bucket, PREFIX + n, Path(d) / n, "application/octet-stream", IMMUTABLE, run)
            up += 1
        elif have == s:
            skip += 1
        else:
            raise Fail(f"{URL}{n} is already there with another size; content-hashed files are never overwritten")
    print(f"archives: {up} uploaded, {skip} already there")
    with tempfile.TemporaryDirectory() as tmp:
        idx = read_live_index(bucket, run, tmp)
        idx = {"v": 1, **{k: v for k, v in idx.items() if k in INDEX_KEYS and k != "v"}}
        idx[kind] = layer["entry"]
        idx["built"] = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        check_index(idx)
        body = json.dumps(idx, sort_keys=True, separators=(",", ":")).encode()
        h12 = hashlib.sha256(body).hexdigest()[:12]
        p = Path(tmp) / "index.json"
        p.write_bytes(body)
        if head_size(bucket, PREFIX + f"index-{h12}.json", run) is None:
            put(bucket, PREFIX + f"index-{h12}.json", p, "application/json", IMMUTABLE, run)
        put(bucket, PREFIX + "index.json", p, "application/json", INDEX_CC, run)   # last: archives first
    print(f"index: {URL}index.json now lists {', '.join(k for k in KINDS if idx.get(k)) or 'nothing'} "
          f"(rollback copy {URL}index-{h12}.json)")
    invalidate([URL + "index.json"], dist_id, run)
    return "published"


def off(bucket, dist_id, run=_run, dry=False):
    if dry:
        print(f"would delete {URL}index.json and invalidate it (archives and rollback copies stay)")
        return "dry-run"
    aws_retry(["s3api", "delete-object", "--bucket", bucket, "--key", PREFIX + "index.json"], run)
    print(f"deleted {URL}index.json: the map shows only the Map style (archives and rollback copies stay)")
    invalidate([URL + "index.json"], dist_id, run)
    return "off"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--publish", action="store_true")
    g.add_argument("--off", action="store_true")
    ap.add_argument("--kind", default="")
    ap.add_argument("--area", default="test")
    ap.add_argument("--out", default="")
    ap.add_argument("--dir", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.build:
            if not a.out:
                raise Fail("--out is required")
            build(a.kind, a.area, a.out)
            return 0
        if a.publish and a.kind not in KINDS:
            raise Fail(f"--kind must be one of {', '.join(KINDS)}")
        bucket, dist_id = os.environ.get("SITE_BUCKET", ""), os.environ.get("SITE_DISTRIBUTION_ID", "")
        if not a.dry_run and not (bucket and dist_id):
            raise Fail("SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
        if a.publish:
            if not a.dir:
                raise Fail("--dir is required")
            publish(a.dir, a.kind, bucket, dist_id, dry=a.dry_run)
        else:
            off(bucket, dist_id, dry=a.dry_run)
        return 0
    except Fail as e:
        print(f"::error::map layers: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
