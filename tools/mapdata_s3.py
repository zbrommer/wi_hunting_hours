#!/usr/bin/env python3
"""Publish the validated map data (dist/map/data/) to s3://$SITE_BUCKET/site/map/data/ (card H4; design in the private
Engineering notes wi-aws-hosting.md §1-2.3 and wi-map-statewide.md §1.5). Until the DNS cutover this runs next to the
GitHub Pages deploy (dual publish): pages.yml job map-s3 unpacks map/data/ from the same github-pages artifact.

Run with the wi-site-mapdata role already assumed (Put/Get/Delete on site/map/data/*, ListBucket, CreateInvalidation):
    SITE_BUCKET=… SITE_DISTRIBUTION_ID=… python tools/mapdata_s3.py --data <dir> --status <map_status> --names-live <bool>
Stdlib + the aws CLI. The plan is the pure function plan(); tools/check.py tests it, including the kill switch.

Fail closed, in this order:
1. Map data built (status ok / names-withheld / restored / restored-no-names and a manifest.json): map_data.guard() is run
   again on the folder (only expected, listed file names; names-* / own-* only while NAMES_LIVE is true and only for
   NAMES_COUNTIES) and every file's size + sha256 must match the manifest. Then:
   - data files whose bytes changed (MD5 vs the S3 ETag, plus size) are uploaded, each with its Content-Type and
     Cache-Control from RULES (one table; an unknown name stops the run);
   - manifest.json last, Cache-Control no-store, so no client sees a manifest before its files;
   - then every object under site/map/data/ the new manifest doesn't list is deleted: the kill switch (NAMES_LIVE=false
     -> the manifest lists no names-* / own-* -> every one on S3 is deleted; the bucket expires their noncurrent
     versions after 1 day) and garbage collection of anything else that's no longer listed;
   - one CloudFront invalidation: the manifest, changed un-hashed files, deleted paths (names-* / own-* as wildcards).
2. No map data this run (status error / none, or no manifest): S3 keeps the last good copy, untouched, unless NAMES_LIVE
   isn't true: then the kill switch still runs (every names-* / own-* object deleted, the S3 manifest rewritten with
   names and own null, the paths invalidated), so turning names off never waits for a good build.
3. Any AWS failure while names aren't live still attempts the kill-switch deletes before stopping.
Logs: counts by file kind only (never the bucket, distribution, account, a file hash or AWS error text beyond its code).
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import map_data  # noqa: E402  (guard(), FILE_RE, load_counties(); stdlib only at import)

PREFIX = "site/map/data/"     # served as /map/data/ (CloudFront OriginPath /site)
URL = "/map/data/"
BUILT = ("ok", "names-withheld", "restored", "restored-no-names")   # map_status values that come with map data
NAMED = ("names-", "own-", "pack-own-")   # owner-derived files: deleted (kill switch) whenever not listed / not live
HASHED = re.compile(r".+-[0-9a-f]{12}\.(pmtiles|json)")   # content-hashed names (immutable), except NAMED ones

# (pattern on the file name, Content-Type, Cache-Control). First match wins; no match stops the run.
# The map page fetches with cache: 'no-store', so these mostly steer CloudFront (s-maxage). names / own get the same
# 10-minute edge window as Pages had, so a deleted file can't outlive the kill switch at the edge (and it's invalidated).
RULES = [
    (re.compile(r"manifest\.json"), "application/json", "no-store"),
    (re.compile(r"names-\d{3}-[0-9a-f]{12}\.json"), "application/json", "public, max-age=0, s-maxage=600"),
    (re.compile(r"own-[\w-]+\.pmtiles|pack-own-[\w-]+\.pmtiles"), "application/octet-stream", "public, max-age=0, s-maxage=600"),
    (re.compile(r"ids-\d{3}\.json"), "application/json", "public, max-age=0, s-maxage=300"),
    (re.compile(r"[\w-]+-[0-9a-f]{12}\.pmtiles"), "application/octet-stream", "public, max-age=31536000, immutable"),
    (re.compile(r"(base|overlays)-\d{3}\.pmtiles"), "application/octet-stream",
     "public, max-age=0, s-maxage=86400, must-revalidate"),   # un-hashed: invalidated whenever it changes
]


class Fail(Exception):
    pass


def rule_for(name):
    for pat, ct, cc in RULES:
        if pat.fullmatch(name):
            return ct, cc
    raise Fail("a map data file has no content-type rule (add it to RULES in tools/mapdata_s3.py)")


def named(name):
    return name.startswith(NAMED)


def kind(name):
    return "manifest" if name == "manifest.json" else name.split("-")[0] if not name.startswith("pack-") else "pack"


def plan(local, remote, names_live):
    """Pure. local: {name: (md5, bytes)} of this run's validated files incl. manifest.json, or None when this run has no
    map data. remote: {name: (etag md5, bytes)} under site/map/data/ now. Returns
    {"upload": [names, manifest.json last], "delete": [...], "scrub": bool (rewrite the S3 manifest without names),
     "invalidate": [CloudFront paths]}."""
    if local is None:
        if names_live:   # keep the last good copy exactly as it is
            return {"upload": [], "delete": [], "scrub": False, "invalidate": []}
        gone = sorted(n for n in remote if named(n))
        scrub = bool(gone) and "manifest.json" in remote
        inv = wild(gone) + ([URL + "manifest.json"] if scrub else [])
        return {"upload": [], "delete": gone, "scrub": scrub, "invalidate": sorted(set(inv))}
    if "manifest.json" not in local:
        raise Fail("no manifest.json in the map data")
    if not names_live and any(named(n) for n in local):
        raise Fail("an owner-names file is in the map data while NAMES_LIVE is not true")
    up = sorted(n for n in local if n != "manifest.json" and remote.get(n) != local[n])
    up.append("manifest.json")
    gone = sorted(n for n in remote if n not in local)
    inv = [URL + "manifest.json"] + [URL + n for n in up if n in remote and not HASHED.fullmatch(n) and not named(n)]
    inv += wild(n for n in gone if named(n)) + [URL + n for n in gone if not named(n)]
    if any(n in remote for n in up if named(n)):   # an un-hashed own file changed in place
        inv += wild(n for n in up if named(n) and n in remote)
    inv = sorted(set(inv))
    if len(inv) > 15:
        inv = [URL + "*"]
    return {"upload": up, "delete": gone, "scrub": False, "invalidate": inv}


def wild(names):
    """Wildcard invalidation paths for owner-derived files (one path each kind; also covers old hashed names)."""
    out = set()
    for n in names:
        out.add(URL + ("pack-own-*" if n.startswith("pack-own-") else n.split("-")[0] + "-*"))
    return sorted(out)


def scrub_manifest(m):
    """Pure: the manifest with every county's names / own set to null (and its removals key dropped) and those files
    removed from files. Used only when this run has no map data and names aren't live."""
    m = json.loads(json.dumps(m))
    drop = set()
    for c in m.get("counties") or []:
        for k in ("names", "own"):
            if c.get(k):
                drop.add(c[k])
                c[k] = None
        c.pop("removals", None)
    if m.get("own"):
        drop.add(m["own"])
        m["own"] = None
    files = m.get("files") or {}
    for n in list(files):
        if n in drop or named(n):
            files.pop(n)
    return m


def check_local(data, names_live):
    """Re-run map_data.guard() on the folder and check every file against the manifest; {name: (md5, bytes)}."""
    _, _, names_list = map_data.load_counties()
    try:
        map_data.guard(Path(data), names_ok=names_live, names_fips=set(names_list))
    except map_data.Fail as e:
        raise Fail(str(e))
    m = json.loads((Path(data) / "manifest.json").read_text(encoding="utf-8"))
    out = {}
    for p in sorted(Path(data).iterdir()):
        b = p.read_bytes()
        if p.name != "manifest.json":
            meta = m["files"][p.name]
            if meta.get("bytes") != len(b) or meta.get("sha256") != hashlib.sha256(b).hexdigest():
                raise Fail("a map data file doesn't match its manifest entry")
        rule_for(p.name)
        out[p.name] = (hashlib.md5(b).hexdigest(), len(b))
    return out


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def aws(args, run):
    r = run(["aws", *args])
    if r.returncode != 0:
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        raise Fail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code.group(1) if code else 'no error code'})")
    return r


def remote_files(bucket, run):
    r = aws(["s3api", "list-objects-v2", "--bucket", bucket, "--prefix", PREFIX, "--output", "json"], run)
    out = {}
    for o in (json.loads(r.stdout or "{}") or {}).get("Contents") or []:
        out[o["Key"][len(PREFIX):]] = (str(o.get("ETag", "")).strip('"'), int(o.get("Size", -1)))
    return out


def counts(names):
    c = {}
    for n in names:
        c[kind(n)] = c.get(kind(n), 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(c.items())) or "none"


def execute(p, data, names_live, remote, bucket, dist_id, run):
    """Carry out a plan: uploads (manifest last) or the manifest scrub, then deletes, then one invalidation."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            for n in p["upload"]:
                ct, cc = rule_for(n)
                aws(["s3api", "put-object", "--bucket", bucket, "--key", PREFIX + n, "--body", str(Path(data) / n),
                     "--content-type", ct, "--cache-control", cc], run)
            if p["scrub"]:
                f = Path(tmp) / "m.json"
                aws(["s3api", "get-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", str(f)], run)
                f.write_text(json.dumps(scrub_manifest(json.loads(f.read_text(encoding="utf-8"))), indent=1), encoding="utf-8")
                aws(["s3api", "put-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", "--body", str(f),
                     "--content-type", "application/json", "--cache-control", "no-store"], run)
                print("rewrote the S3 manifest without owner names / ownership files")
        except Fail:
            if not names_live:   # privacy first: the kill switch still removes owner-derived files
                for n in sorted(n for n in remote if named(n)):
                    run(["aws", "s3api", "delete-object", "--bucket", bucket, "--key", PREFIX + n])
                print("::warning::map data to S3: an upload failed; removed the owner-names / ownership files anyway")
            raise
    for n in p["delete"]:
        aws(["s3api", "delete-object", "--bucket", bucket, "--key", PREFIX + n], run)
    print(f"uploaded: {counts(p['upload'])}; deleted: {counts(p['delete'])} "
          f"(owner-names / ownership: {sum(named(n) for n in p['delete'])})")
    if p["invalidate"]:
        ref = "mapdata-{}-{}-{}".format(os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
                                        hashlib.sha256(json.dumps(p).encode()).hexdigest()[:12])
        batch = json.dumps({"Paths": {"Quantity": len(p["invalidate"]), "Items": p["invalidate"]}, "CallerReference": ref})
        aws(["cloudfront", "create-invalidation", "--distribution-id", dist_id, "--invalidation-batch", batch], run)
        print(f"invalidated {len(p['invalidate'])} path(s)")
    else:
        print("nothing to invalidate")


def publish(data, status, names_live, bucket, dist_id, run=_run):
    remote = remote_files(bucket, run)
    have = status in BUILT and bool(data) and (Path(data) / "manifest.json").is_file()
    try:
        local = check_local(data, names_live) if have else None
    except Fail:
        if not names_live:   # the folder failed its checks: still remove every owner-derived file from S3
            execute(plan(None, remote, False), data, False, remote, bucket, dist_id, run)
        raise
    p = plan(local, remote, names_live)
    print(f"map data to S3: status {status or 'none'}, names {'live' if names_live else 'off'}; "
          f"{len(local) if local else 0} local files ({len(p['upload']) - 1 if local else 0} new or changed), {len(remote)} on S3")
    if local is None:
        print("no map data this run: S3 keeps the last good copy" + ("" if names_live else
              "; NAMES_LIVE is not true, so every owner-names / ownership file is still removed (kill switch)"))
    execute(p, data, names_live, remote, bucket, dist_id, run)
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=str(ROOT / "dist" / "map" / "data"))
    ap.add_argument("--status", default="")
    ap.add_argument("--names-live", default="false")
    a = ap.parse_args(argv)
    bucket, dist_id = os.environ.get("SITE_BUCKET", ""), os.environ.get("SITE_DISTRIBUTION_ID", "")
    if not (bucket and dist_id):
        print("::error::SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
        return 1
    try:
        publish(a.data, a.status.strip(), a.names_live.strip().lower() == "true", bucket, dist_id)
    except Fail as e:
        print(f"::error::map data to S3 stopped: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
