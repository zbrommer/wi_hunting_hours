#!/usr/bin/env python3
"""Publish the validated map data to s3://$SITE_BUCKET/site/map/data/ (card H4; design in the private Engineering notes
wi-aws-hosting.md §1-2.3 and wi-map-statewide.md §1.5). S3 + CloudFront is the only map data host (mbC1b; GitHub Pages
was retired in card H7): map-data.yml's assemble job publishes the full set (every county) from here. It also moves the
county jobs' fragments through the private build/runs/ prefix (--push-fragment, --pull-fragments, --sweep-build; below).

Run with the wi-site-mapdata role already assumed (Put/Get/Delete on site/map/data/* and build/*, ListBucket on those
prefixes, CreateInvalidation):
    SITE_BUCKET=… SITE_DISTRIBUTION_ID=… python tools/mapdata_s3.py --data <dir> --status <map_status> --names-live <bool>
Stdlib + the aws CLI. The plan is the pure function plan(); tools/check.py tests it, including the kill switch.

Fail closed, in this order:
1. Map data built (status ok / names-withheld / restored / restored-no-names / partial and a manifest.json): map_data.guard() is run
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
3. Any AWS failure while names aren't live still attempts the kill-switch deletes before stopping. Every delete is
   retried (DELETE_TRIES); a delete that still fails stops the publish red (after the kill-switch fallback while names
   are off, and the invalidation of what was deleted), and its owner-derived count goes to $GITHUB_OUTPUT as named_left
   for map-alert (mbC2k: a failed delete in the publish loop used to skip the fallback and the rest of the deletes).
4. Never older over newer (mbC1b-2): every manifest put carries the publishing run's id as object metadata (run=); a run
   whose id is lower than the live manifest's (an old run re-run: GitHub re-runs keep the old commit and county list)
   publishes nothing and fails, after the kill-switch deletes while names are off.
5. The names API switch (manifest names_api, NA6) is written only while NAMES_API_CLIENT and NAMES_LIVE are true: carried
   over from the live manifest by the publish, set to this run by --point-names-api after the names stage (see below).
   Since NA7bc owner names reach maps only through the names API: no names file is published, and a county's names API
   marker (api: 1) is the client's per-county gate; every names-off path removes it with the switch.
Logs: counts by file kind only (never the bucket, distribution, account, a file hash or AWS error text beyond its code).
"""
import argparse, concurrent.futures, errno, hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import map_data  # noqa: E402  (guard(), FILE_RE, load_counties(); stdlib only at import)

PREFIX = "site/map/data/"     # served as /map/data/ (CloudFront OriginPath /site)
URL = "/map/data/"
# map_status values that come with map data ("partial", MAP-UNBLOCK: some counties have no data (status none, no last good
# copy) and the others publish; a county with status none has no files, so nothing of it is uploaded or deleted)
BUILT = ("ok", "names-withheld", "restored", "restored-no-names", "partial")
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
        scrub = "manifest.json" in remote   # execute() also drops every names index it lists (scrub_manifest)
        inv = wild(gone) + ([URL + "manifest.json"] if scrub and gone else [])   # execute() adds it if it rewrites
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
    """Pure: (the manifest with every county's names / own set to null, its removals key and names API marker (api,
    NA7bc) dropped, the names API switch names_api removed (top level and per county) and every ids file that
    isn't an all-parcels index (ids_kind "all") set to null, those files removed from files; the set of dropped file
    names). Used only while names aren't live. A names index (ids_kind "named", or a manifest from before ids_kind,
    which only ever had names indexes) left public without its names file would list who's hidden (mbC1b-2 review)."""
    m = json.loads(json.dumps(m))
    drop = set()
    for c in m.get("counties") or []:
        for k in ("names", "own"):
            if c.get(k):
                drop.add(c[k])
                c[k] = None
        c.pop("ownv", None)   # S126A (C4): the own file's mode number goes with it
        c.pop("removals", None)
        c.pop("api", None)   # NA7bc: the client's per-county names gate goes with the names
        c.pop("api_run", None)
        if c.get("ids") and c.get("ids_kind") != "all":
            drop.add(c["ids"])
            c["ids"] = None
            c.pop("ids_kind", None)
    if m.get("own"):
        drop.add(m["own"])
        m["own"] = None
    m.pop("names_api", None)   # the names API switch (NA6) goes with the names: the kill switch leaves it off
    if "cwd" in m and not map_data.cwd_fresh(m["cwd"], map_data.cwd_today()):
        m.pop("cwd")   # IN2: a CWD station list older than 7 days (or one the rules refuse) is never kept live
    for c in m.get("counties") or []:
        if isinstance(c, dict):
            c.pop("names_api", None)
    files = m.get("files") or {}
    for n in list(files):
        if n in drop or named(n):
            files.pop(n)
    return m, drop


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


def _run(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


class AwsFail(Fail):
    """A failed aws CLI call; .code is the AWS error code (or a word: timeout, no error code), never the error text."""
    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


def aws(args, run, timeout=None):
    """Runs aws <args>; raises AwsFail (code only) on a non-zero exit or, with timeout (seconds), when it takes longer."""
    try:
        r = run(["aws", *args], timeout=timeout) if timeout else run(["aws", *args])
    except subprocess.TimeoutExpired:
        raise AwsFail(f"aws {args[0]} {args[1]} timed out", "timeout") from None
    if r.returncode != 0:
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        code = code.group(1) if code else "no error code"
        raise AwsFail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code})", code)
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


def this_run():
    """This workflow run's id (GITHUB_RUN_ID) as an int, or None outside Actions."""
    v = os.environ.get("GITHUB_RUN_ID", "")
    return int(v) if v.isdigit() else None


def live_run(bucket, run):
    """The run id recorded on the live manifest (object metadata run=), or None (no manifest yet, none recorded, or
    unreadable)."""
    r = run(["aws", "s3api", "head-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", "--output", "json"])
    if r.returncode:   # it's in the listing, so a failed read is an error (throttled, 5xx, 403): never fail open
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        raise Fail(f"couldn't read which run published the live manifest ({code.group(1) if code else 'no error code'})")
    return meta_run(r.stdout)   # None only for a manifest without run= (published before the guard)


def meta_run(out):
    """The run= metadata from an s3api head-object / get-object JSON answer, or None."""
    try:
        v = str(((json.loads(out or "{}") or {}).get("Metadata") or {}).get("run") or "")
    except (ValueError, AttributeError):
        return None
    return int(v) if v.isdigit() else None


def run_meta(rid):
    return ["--metadata", f"run={rid}"] if rid else []


def scrub_live(bucket, run, tmp, force, seen=None):
    """Names off: rewrite the live manifest without names / own / names indexes (keeping its run= metadata, so the
    older-run guard still holds) when that changes anything (or force). Returns the file names it dropped."""
    f = Path(tmp) / "m.json"
    g = aws(["s3api", "get-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", str(f)], run)
    keep = meta_run(g.stdout)
    old = json.loads(f.read_text(encoding="utf-8"))
    new, drop = scrub_manifest(old)
    if new == old and not force:
        return set()
    if seen is not None:
        seen |= drop   # what to delete even if the rewrite below fails (kill_fallback)
        if has_marker(old):
            seen.add(API_LEFT)   # the switch stays on if the rewrite below fails (kill_fallback reports it)
    f.write_text(json.dumps(new, indent=1), encoding="utf-8")
    aws(["s3api", "put-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", "--body", str(f),
         "--content-type", "application/json", "--cache-control", "no-store", *run_meta(keep)], run)
    print(f"rewrote the S3 manifest without owner names / ownership files ({sum(n.startswith('ids-') for n in drop)} "
          f"names indexes dropped)")
    return drop | {"manifest.json"}


DELETE_TRIES = 3


def delete_keys(bucket, names, run, pause=time.sleep):
    """Deletes site/map/data/<name> for each name, owner-derived files first, each tried up to DELETE_TRIES times (a
    missing key counts as deleted: S3 answers 204). Never stops on an error (an exception starting the CLI counts as a
    failed try). Returns the names still not deleted; prints only the AWS error codes seen (e.g. AccessDenied vs SlowDown)."""
    left, codes = [], set()
    for n in sorted(set(names), key=lambda n: (not named(n), n)):
        for i in range(DELETE_TRIES):
            try:
                r = run(["aws", "s3api", "delete-object", "--bucket", bucket, "--key", PREFIX + n])
            except Exception as e:
                codes.add(type(e).__name__)
                r = None
            if r is not None and r.returncode == 0:
                break
            if r is not None:
                m = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
                codes.add(m.group(1) if m else "no error code")
            if i + 1 < DELETE_TRIES:
                pause(2 * (i + 1))
        else:
            left.append(n)
    if left:
        print(f"::warning::map data to S3: {len(left)} delete(s) failed after {DELETE_TRIES} tries ({', '.join(sorted(codes))})")
    return left


API_LEFT = "manifest.json:names_api"   # not a file: "the live manifest still has the names API switch" (kill_fallback)


def has_api(m):
    """Does a manifest carry the names API switch (top level or on a county)?"""
    return isinstance(m, dict) and ("names_api" in m or any(isinstance(c, dict) and "names_api" in c
                                                            for c in m.get("counties") or []))


def has_marker(m):
    """Does a manifest carry the switch or any county's names API marker (api, NA7bc)? Either left on S3 after a failed
    kill-switch rewrite keeps names on for maps (kill_fallback reports it)."""
    return has_api(m) or (isinstance(m, dict) and any(isinstance(c, dict) and "api" in c for c in m.get("counties") or []))


def sensitive(n, names_live):
    """Would this file, left on S3 after a failed delete, keep owner-derived data public? names-* / own-* always; with
    names off also any ids-* being deleted (a names index, from before NA7a, lists who's hidden; the plan and the
    fallback only delete an ids file that's no longer listed, or a names index; counting a stale all-parcels one too
    errs on the loud side)."""
    return n == API_LEFT or named(n) or (not names_live and n.startswith("ids-"))


def emit_left(n):
    """How many owner-derived files (names / own, and with names off names indexes, see sensitive()) a failed delete
    left on S3 (map-alert says so; never their names)."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"named_left={n}\n")


def kill_fallback(remote, bucket, run, pause=time.sleep, all_ids=True, emit=True):
    """Names off and a step failed: best effort, delete every owner-derived file and every names index the live manifest
    lists (no stop on the first error, each delete retried; the caller still fails). Returns the names still not
    deleted and the names it tried (for the invalidation). all_ids=False (the new manifest is already live): an unreadable manifest doesn't delete every ids file,
    since the fresh manifest lists all-parcels ones the map and the removals service read."""
    gone, seen, failed = {n for n in remote if named(n)}, set(), False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            scrub_live(bucket, run, tmp, False, seen)
    except Exception:
        failed = True
        if not seen and not all_ids:
            print("::warning::map data to S3: couldn't read the live manifest; deleting the owner-derived files only")
        elif not seen:   # couldn't even read it: no way to tell names indexes from all-parcels ones, so every ids file goes
            seen = {n for n in remote if n.startswith("ids-")}
            print("::warning::map data to S3: couldn't read the live manifest; deleting every ids file too (the next "
                  "build writes them again)")
        else:
            print("::warning::map data to S3: couldn't rewrite the live manifest; deleting what it lists anyway")
    gone |= {n for n in seen if n in remote and n != "manifest.json"}
    left = delete_keys(bucket, gone, run, pause)
    if failed and API_LEFT in seen:   # read fine, rewrite failed: clients still see the names API switched on
        print("::error::map data to S3: the live manifest still switches the names API on (its rewrite failed)")
        left = sorted(set(left) | {API_LEFT})
    if left:
        print(f"::error::map data to S3: the kill-switch fallback couldn't delete {len(left)} file(s) "
              f"({sum(sensitive(n, False) for n in left)} owner-names / ownership / names indexes)")
    if emit:   # else the caller writes one count over everything still left
        emit_left(sum(sensitive(n, False) for n in left))
    return left, gone


def execute(p, data, names_live, remote, bucket, dist_id, run, rid=None, pause=time.sleep, landed=None):
    """Carry out a plan: uploads (manifest last, tagged with run id rid) or the manifest scrub, then deletes, then one
    invalidation. landed(): called right after the manifest upload (PR 85 review SF HIGH 2: the marked output is out
    before a delete or the invalidation can fail). A delete that fails after its retries (mbC2k): with names off the kill-switch fallback runs too; the
    invalidation still goes out (so what was deleted leaves the edge); then it stops (Fail, the job goes red)."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            for n in p["upload"]:
                ct, cc = rule_for(n)
                aws(["s3api", "put-object", "--bucket", bucket, "--key", PREFIX + n, "--body", str(Path(data) / n),
                     "--content-type", ct, "--cache-control", cc, *(run_meta(rid) if n == "manifest.json" else [])], run)
                if n == "manifest.json" and landed:
                    landed()
            if p["scrub"]:
                extra = scrub_live(bucket, run, tmp, bool(p["delete"]))
                if extra:
                    inv = sorted(set(p["invalidate"]) | {URL + "manifest.json"} | {URL + n for n in extra})
                    p = dict(p, delete=sorted(set(p["delete"]) | {n for n in extra if n in remote and n != "manifest.json"}),
                             invalidate=inv if len(inv) <= 15 else [URL + "*"])
        except Exception as e:   # any failure (also an unreadable / malformed live manifest) still runs the kill switch
            if not names_live:   # privacy first: the kill switch still removes owner-derived files
                _, gone = kill_fallback(remote, bucket, run, pause)
                try:   # best effort: what the fallback deleted leaves the edge too
                    invalidate({"invalidate": wild(gone)}, dist_id, run)
                except Exception:
                    print("::warning::map data to S3: couldn't invalidate the files the fallback deleted")
                print("::warning::map data to S3: a step failed (upload, or reading / rewriting the live manifest); "
                      "removed the owner-names / ownership files and names indexes anyway")
            if isinstance(e, Fail):
                raise
            raise Fail(f"the live manifest couldn't be read or a step failed ({type(e).__name__})") from None
    left = delete_keys(bucket, p["delete"], run, pause)
    print(f"uploaded: {counts(p['upload'])}; deleted: {counts([n for n in p['delete'] if n not in left])} "
          f"(owner-names / ownership: {sum(named(n) for n in p['delete'] if n not in left)})")
    if left:
        print(f"::error::map data to S3: {len(left)} file(s) couldn't be deleted after {DELETE_TRIES} tries "
              f"({sum(sensitive(n, names_live) for n in left)} owner-names / ownership / names indexes)")
        if not names_live:   # the kill switch: try every owner-derived file and names index once more
            kl, gone = kill_fallback(remote, bucket, run, pause, all_ids=False, emit=False)
            # Everything still there stays in left: the fallback's failures, and the plan's own failed deletes it didn't
            # retry (e.g. an ids file of a county no longer built). Any of them keeps the job red.
            left = sorted(set(kl) | (set(left) - set(gone)))
            emit_left(sum(sensitive(n, False) for n in left))
            extra = sorted(set(gone) - set(p["delete"]))   # deleted beyond the plan: invalidate them too
            if extra:
                inv = sorted(set(p["invalidate"]) | set(wild(extra)))
                p = dict(p, invalidate=inv if len(inv) <= 15 else [URL + "*"])
        else:
            emit_left(sum(sensitive(n, True) for n in left))
    else:
        emit_left(0)
    try:
        invalidate(p, dist_id, run)
    except Fail:
        if not left:
            raise
        print("::error::map data to S3: the invalidation failed too")
    if left:
        raise Fail(f"{len(left)} file(s) couldn't be deleted from the map data on S3 "
                   f"({sum(sensitive(n, names_live) for n in left)} owner-names / ownership / names indexes)")


def invalidate(p, dist_id, run, purpose=""):
    """One CloudFront invalidation of p["invalidate"]. Its CallerReference is run + attempt (+ purpose) + a hash of the
    plan: CloudFront answers a repeated reference with the earlier batch and invalidates nothing, so a second writer in
    the same run attempt with the same paths (NS1c: the pointer after the flip, after the assemble pointer) passes its
    own purpose."""
    if p["invalidate"]:
        ref = "mapdata-{}-{}-{}{}".format(os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
                                          f"{purpose}-" if purpose else "",
                                          hashlib.sha256(json.dumps(p).encode()).hexdigest()[:12])
        batch = json.dumps({"Paths": {"Quantity": len(p["invalidate"]), "Items": p["invalidate"]}, "CallerReference": ref})
        aws(["cloudfront", "create-invalidation", "--distribution-id", dist_id, "--invalidation-batch", batch], run)
        print(f"invalidated {len(p['invalidate'])} path(s)")
    else:
        print("nothing to invalidate")


def kill_now(remote, data, bucket, dist_id, run, pause):
    """Names off and the publish is stopping for another reason: run the kill-switch plan, but let the caller's reason
    stand (a failed delete here is printed, not raised over it)."""
    try:
        execute(plan(None, remote, False), data, False, remote, bucket, dist_id, run, pause=pause)
    except Fail as e:
        print(f"::error::map data to S3: the kill-switch deletes failed too: {e}")


# ---------- The names API switch in the manifest (card NA6) ----------
# The map page shows owner names (from the names API, /api/names/v1/) only while the manifest has the top-level switch
# names_api = {"v": 1, "run": "<run tag>"}, and only for counties with the names API marker (api: 1; NA7bc: no names
# files any more, so without the switch maps show no names at all). Two writers, both only while the repo variable
# NAMES_API_CLIENT is exactly "true" (unset = off) AND NAMES_LIVE is true AND a county in that manifest has the marker
# (finish() sets it only for a county whose checked shards it handed to this run's staging):
#   1. publish() carries the live manifest's switch over, unchanged, into this run's manifest (carry_api). This run's
#      names aren't staged yet, and control still serves the run the live switch names. Without it every weekly publish
#      would turn the switch off for the minutes until step 2, and a map opened then deletes its saved areas.
#   2. point_names_api() (assemble job, after the names stage): sets {"v": 1, "run": <the staged run>} once this run
#      staged a plan holding a marked county, and drops the marker of every marked county the plan doesn't hold (it then
#      reads "Private"); removes the switch when the plan holds none; leaves both after no stage.
# Order: the switch names this run a minute or two BEFORE names-publish flips control to it. The page tolerates that
# gap: lookups name no run (the Lambda answers from control's run, or off: true), and a saved area refreshed meanwhile
# carries control's run and counts as confirmed for that open (NAPI.ok). Every names-off path drops the switch
# (scrub_manifest, restore()'s names_api_strip, restore_county, guard()); with NAMES_LIVE off neither writer writes.
def named_fips(m):
    """The counties of manifest m with the names API marker (county api: 1, NA7bc; written by map_data.finish() only for a
    county whose checked shards went to this run's staging). Names files are no longer published."""
    if not isinstance(m, dict):
        return set()
    return {c.get("fips") for c in m.get("counties") or [] if map_data.county_api(c)}


def names_on(client, names_live, m):
    """The switch's standing conditions: NAMES_API_CLIENT and NAMES_LIVE true, and a county with the names API marker."""
    return client is True and names_live is True and isinstance(m, dict) and bool(named_fips(m))


def names_api_value(client, names_live, m, stage):
    """Pure: the top-level names_api manifest m should have after this run's names API stage. stage is None when this
    run staged nothing (then a valid switch m already has is kept: control still serves that run), else (run tag,
    counties) of the staged plan. {"v": 1, "run": run tag} only when names_on() holds and the staged plan has at least
    one county with the marker in m (NA7bc: per county; a marked county the plan doesn't hold loses its marker in
    point_names_api(), see strip_unstaged(), instead of turning the switch off for every county); otherwise None."""
    if not names_on(client, names_live, m):
        return None
    if stage is None:
        cur = m.get("names_api")
        return dict(cur) if map_data.names_api_ok(cur) else None
    tag, counties = stage
    val = {"v": 1, "run": tag}
    return val if named_fips(m) & set(counties) and map_data.names_api_ok(val) else None


def strip_unstaged(m, counties, gone=None):
    """In place (NA7bc): drop the names API marker (api) of every county of m that the staged plan (counties) doesn't
    hold; on the API path it would read "Private" anyway once control serves this run, and its marker would be a claim
    the run doesn't back. Returns how many were dropped."""
    n, keep = 0, set(counties or ())
    for c in (m.get("counties") or []) if isinstance(m, dict) else []:
        if isinstance(c, dict) and "api" in c and c.get("fips") not in keep:
            c.pop("api")
            c.pop("api_run", None)
            c.pop("removals", None)
            if c.get("own"):   # ownership lines only next to the marker (guard); point_names_api deletes the object
                (m.get("files") or {}).pop(c["own"], None)
                if gone is not None:
                    gone.append(c["own"])
                c["own"] = None
            c.pop("ownv", None)   # S126A (C4): never a mode number without its own file
            n += 1
    return n


def carry_api(client, names_live, local_m, live_m):
    """Pure: the switch publish() puts in this run's manifest (step 1 above): the live manifest's, when names_on()
    holds for this run's manifest; else None. NA7bc: a county newly marked here (not in the run the live switch's control
    serves) is carried too: until names-publish flips control to this run the names API answers null there ("Private"),
    which fails closed, while dropping the switch would take every county's names off and delete saved areas."""
    if not names_on(client, names_live, local_m) or not isinstance(live_m, dict):
        return None
    cur = live_m.get("names_api")
    return dict(cur) if map_data.names_api_ok(cur) else None


def read_live(bucket, run, tmp):
    """(live manifest dict, its run= metadata, its ETag). Raises Fail if it can't be read."""
    f = Path(tmp) / "live.json"
    g = aws(["s3api", "get-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", str(f), "--output", "json"], run)
    try:
        m = json.loads(f.read_text(encoding="utf-8"))
        etag = (json.loads(g.stdout or "{}") or {}).get("ETag")
    except (ValueError, OSError, AttributeError):
        raise Fail("the live manifest is unreadable") from None
    if not isinstance(m, dict):
        raise Fail("the live manifest is unreadable")
    return m, meta_run(g.stdout), etag


LIVE_TRIES = 3   # reads of the live manifest before set_carry gives up on carrying the switch


def emit_out(**kv):
    """Step outputs for map-alert (words and counts only)."""
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def read_live_retry(bucket, run, tmp, pause, tries=LIVE_TRIES):
    """read_live(), tried up to `tries` times with a growing pause (2 s, 4 s, ...). Raises the last Fail."""
    for i in range(tries):
        try:
            return read_live(bucket, run, tmp)
        except Fail:
            if i + 1 == tries:
                raise
            pause(2 * (i + 1))


def check_live_ids(bucket, run=_run, pause=time.sleep):
    """S46 (SecOps 2026-12-05, G4): after the S3 publish, re-read the live manifest (S3, the map-data role) and run
    map_data.ids_gate() on it (C1 kind, C2 coverage, C3 build list; no file contents). Prints the gate's messages (counts
    only) and writes ids_gate=ok|failed|unread to $GITHUB_OUTPUT for map-alert. Returns the word; the caller exits 1
    unless it's ok (a missing or unreadable live manifest is "unread": the map is live, so there must be one)."""
    _, build_list, names_list = map_data.load_counties()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            m = read_live_retry(bucket, run, tmp, pause)[0]
        except Fail:
            print(f"::error::live ids gate: the live manifest couldn't be read after {LIVE_TRIES} tries")
            emit_out(ids_gate="unread")
            return "unread"
    msgs = map_data.ids_gate(m, names_fips=set(names_list), build=list(build_list))
    for msg in msgs:
        print(f"::error::live {msg}")
    word = "failed" if msgs else "ok"
    emit_out(ids_gate=word)
    if not msgs:
        n = sum(1 for c in m.get("counties") or [] if isinstance(c, dict) and c.get("ids"))
        print(f"live ids gate: ok ({n} all-parcels ids file(s) listed)")
    return word


def unstaged(m, counties):
    """How many counties have the names API marker in manifest m but aren't in `counties` (a names API run's or the live
    manifest's named counties). On the API path such a county would read "Private" for parcels that have names."""
    return len(named_fips(m) - set(counties or ()))


def set_carry(data, names_live, api_client, remote, bucket, run, pause=time.sleep):
    """publish(), names live and map data this run: put carry_api()'s switch into data/manifest.json (or take a restored
    copy's out) before the folder is checked. The live manifest is read up to LIVE_TRIES times; if it still can't be
    read, this run's manifest goes out WITHOUT the switch (api_carry=failed, map-alert says so) instead of stopping
    the publish (which would hold back removals). Dropping the switch never shows a name that shouldn't be: maps then
    show no owner names at all (NA7bc: there are no names files to fall back to) and delete their saved owner-name
    areas, until the pointer step sets the switch again once this run's names are staged. A county newly marked here
    (not in the live manifest) is carried too and reads "Private" until names-publish flips control to this run.
    Returns those outputs; publish() writes them only after the manifest is on S3 (a publish that stops changed nothing
    on the live switch)."""
    f = Path(data) / "manifest.json"
    m = json.loads(f.read_text(encoding="utf-8"))
    live, outs = None, {}
    if names_on(api_client, names_live, m) and "manifest.json" in remote:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                live = read_live_retry(bucket, run, tmp, pause)[0]
            except Fail:
                print(f"::warning::names API switch: the live manifest couldn't be read after {LIVE_TRIES} tries, so "
                      "this run's manifest is published without it (maps show no owner names and delete their saved "
                      "owner-name areas; the pointer step sets it again once this run's names are staged)")
                outs["api_carry"] = "failed"
    val = carry_api(api_client, names_live, m, live)
    if val is not None:
        n = unstaged(m, named_fips(live))
        if n:   # NA7bc: carried anyway (they read "Private" until names-publish flips control to this run)
            print(f"names API switch: {n} county(ies) newly have names; they read Private until this run's names are live")
    if m.get("names_api") != val:
        m.pop("names_api", None)
        if val:
            m["names_api"] = val
        f.write_text(json.dumps(m, indent=1), encoding="utf-8")
    print(f"names API switch: {'carried over from the live manifest' if val else 'none'} in this run's manifest")
    return outs


def drop_live_api(bucket, dist_id, run, pause=time.sleep):
    """publish() with names live, NAMES_API_CLIENT not true and no map data this run (status error / none / no-proof):
    the S3 manifest keeps its last good copy, but not a names API switch, which only the variable may keep on. Reads
    the live manifest (up to LIVE_TRIES times; the only read with the variable unset); rewritten without names_api (top
    level and per county, run= kept, If-Match) only if it has one. Never stops the publish: a failure is a warning and
    returns "failed" (output api_drop=failed, a map-alert line). A switch left on with names live exposes nothing the
    names API marker and staging don't already allow. Returns "dropped", "none", "left" or "failed"."""
    try:
        return _drop_live_api(bucket, dist_id, run, pause)
    except Fail as e:
        print(f"::warning::names API switch: NAMES_API_CLIENT isn't true but the switch couldn't be removed from the live "
              f"manifest ({e})")
        return "failed"


def _drop_live_api(bucket, dist_id, run, pause):
    with tempfile.TemporaryDirectory() as tmp:
        m, mrun, etag = read_live_retry(bucket, run, tmp, pause)
        if not has_api(m):
            return "none"
        new = json.loads(json.dumps(m))
        new.pop("names_api", None)
        for c in new.get("counties") or []:
            if isinstance(c, dict):
                c.pop("names_api", None)
        if not etag:
            raise Fail("the live manifest has no ETag; the switch can't be removed conditionally")
        f = Path(tmp) / "m.json"
        f.write_text(json.dumps(new, indent=1), encoding="utf-8")
        r = run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", "--body", str(f),
                 "--content-type", "application/json", "--cache-control", "no-store", "--if-match", etag,
                 *run_meta(mrun)])
        if r.returncode:
            code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
            if code and code.group(1) in ("PreconditionFailed", "ConditionalRequestConflict"):
                print("names API switch: the live manifest changed meanwhile (a later run): left to it")
                return "left"
            raise Fail(f"couldn't remove the names API switch from the live manifest "
                       f"({code.group(1) if code else 'no error code'})")
    invalidate({"invalidate": [URL + "manifest.json"]}, dist_id, run)
    print("names API switch: removed from the live manifest (NAMES_API_CLIENT isn't true; no map data this run)")
    return "dropped"


CONTROL_STATES = ("live", "off", "missing", "unreadable")


def tag_key(tag):
    """(run id, attempt) of a run tag "<id>-<attempt>" for ordering, None if it isn't one (names_publish.run_key)."""
    m = re.fullmatch(r"([0-9]{1,20})-([0-9]{1,3})", str(tag or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def control_gate(control, tag):
    """Pure: may the pointer turn the switch on, given names control.json as read just before (state, run tag) by
    --names-control? "ok" = control is live and serves this run or an older one; "off" = control is switched off
    (names-off) or missing: the switch goes off, never on; "newer" = control names a newer run (or its names-off): left
    to that run; "unknown" = control couldn't be read: never on."""
    state, crun = control if isinstance(control, (tuple, list)) and len(control) == 2 else (None, None)
    k, mine = tag_key(crun), tag_key(tag)
    if state not in CONTROL_STATES or state == "unreadable" or mine is None:
        return "unknown"
    if state == "missing":
        return "off"
    if k is None:
        return "unknown"
    if k > mine:
        return "newer"
    return "ok" if state == "live" else "off"


def read_names_control(bucket, run=_run):
    """--names-control (assemble job, names role, right before the pointer): (state, run tag) of control.json, state in
    CONTROL_STATES. Words only; any S3 error is "unreadable" (AccessDenied too: the pointer then never turns on)."""
    import names_publish   # stdlib only
    with tempfile.TemporaryDirectory() as tmp:
        try:
            ctl, _ = names_publish.read_control(bucket, run, tmp)
        except names_publish.Fail:
            return "unreadable", ""
    if ctl is None:
        return "missing", ""
    crun = ctl.get("run") if isinstance(ctl.get("run"), str) and tag_key(ctl.get("run")) else ""
    if not crun or not isinstance(ctl.get("live"), bool):
        return "unreadable", ""
    return ("live" if ctl["live"] else "off"), crun


def point_names_api(bucket, dist_id, client, names_live, staged, tag, counties, run=_run, control=None, failed=False,
                    list_key="", after_flip=False):
    """Step 2 above, after the names stage: rewrite the live manifest's switch to names_api_value() for this run's stage,
    only while that manifest is this run's (run= metadata) and with If-Match on the ETag read (a later run's or a
    kill-switch rewrite in between wins). Before turning it on, control.json as read just before (control, see
    control_gate()) must be live and serve this run or an older one: off or missing -> the switch goes off; a newer
    run -> left; unreadable -> red, nothing written. NAMES_LIVE (names_live) is re-checked in names_on(); a names-off
    that switched control before the nctl step shows up here as control off (one landing between that read and this
    write isn't seen: the Lambda then answers off and that names-off run's publish scrubs the switch). NA7bc: a county
    with the names API marker that isn't in the staged plan loses its marker (api_off=N, loud; it reads "Private" until
    a run stages it) while the switch stays on for the others; a switch removed because control is off or missing is
    reported (api_off_control=1); api_gate=off whenever control turned it off (switch there before or not), so
    names-publish knows to set it after its flip (NS1c). Outputs are written only after the manifest
    write went through; api_on=1 when the switch is on for this run (map-alert then skips the publish's carry lines).
    failed (PR 85 review, fail closed): this run's names stage failed (or its role couldn't be assumed) while names are
    live, so the names API still serves an older run, built with an older removal list: every county's marker (and own
    file) and the switch are removed from this run's manifest, so its counties read Private (output api_failclosed=N;
    pages.yml names-served then withdraws the names API itself, see served_verdict()). No control gate: turning off needs none.
    after_flip (NS1c, names-publish job, right after its flip landed, control re-read just before): the same pointer
    for a run whose assemble pointer turned the switch off only because control was off or missing (a restore after a
    withdrawal). Stricter: only for a staged plan, and on only while control is live and names exactly this run's tag
    (control_gate() "ok" also allows an older run; after this run's flip anything else means a names-off or another
    run since, so the switch stays off and map-alert says so).
    Returns "on", "off", "unchanged" or "left"."""
    rid = this_run()
    if failed:
        staged = False
    if after_flip and (failed or not staged):
        raise Fail("the pointer after the flip needs this run's staged plan")
    # S3CH: the staged run is this run's own, or an OLDER live run this run's stage adopted (identical content, nothing
    # uploaded: names_publish.adoptable()); never a newer one.
    if staged and (not map_data.names_api_ok({"v": 1, "run": str(tag)}) or tag_key(tag) is None or rid is None
                   or tag_key(tag)[0] > rid):
        raise Fail("the staged names API run isn't this run's")
    with tempfile.TemporaryDirectory() as tmp:
        m, mrun, etag = read_live(bucket, run, tmp)
        if not rid or mrun != rid:
            print("names API switch: the live manifest isn't this run's (a later run published since): left to it")
            return "left"
        val = None if failed else names_api_value(client, names_live, m, (str(tag), list(counties)) if staged else None)
        had, outs = map_data.names_api_ok(m.get("names_api")), {}
        new, gone = json.loads(json.dumps(m)), []
        if failed:
            n = strip_unstaged(new, [], gone)
            print(f"::warning::names API: this run's names stage failed; fail closed: {n} county marker(s) and the "
                  "switch removed, so every parcel reads Private until a run stages names again")
            outs["api_failclosed"] = n
        elif staged:   # NA7bc: per county, a marked county this run didn't stage loses its marker (reads "Private")
            n = strip_unstaged(new, counties, gone)
            if n:
                print(f"::warning::names API: {n} county(ies) marked for the names API weren't staged this run; their "
                      "marker was removed, so their parcels read Private until a run stages them")
                outs["api_off"] = n
        if val:
            gate = control_gate(control, str(tag) if staged else f"{rid}-999")
            if gate == "newer":
                print("names API switch: control names a newer run: left to it")
                return "left"
            if gate == "unknown":
                raise Fail("names control couldn't be read, so the switch isn't turned on (left as it is)")
            if gate == "ok" and after_flip and (control[1] != str(tag) or control[0] != "live"):
                gate = "off"   # NS1c: after this run's flip only control serving exactly this run turns it on
                print("names API switch: names control no longer serves this run's flip: the switch stays off")
            if gate == "off":
                print("names API switch: names control is off (or missing): the switch goes off, never on")
                val = None
                outs["api_gate"] = "off"
                if had:
                    outs["api_off_control"] = 1
        new.pop("names_api", None)
        if val:
            new["names_api"] = val
        if new == m:
            print(f"names API switch: unchanged ({'on' if val else 'off'})")
            emit_out(**outs, **marked_outs(new, list_key), **({"api_on": 1} if val else {}))
            return "unchanged"
        if not etag:
            raise Fail("the live manifest has no ETag; the switch can't be written conditionally")
        f = Path(tmp) / "m.json"
        f.write_text(json.dumps(new, indent=1), encoding="utf-8")
        r = run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", PREFIX + "manifest.json", "--body", str(f),
                 "--content-type", "application/json", "--cache-control", "no-store", "--if-match", etag, *run_meta(rid)])
        if r.returncode:
            code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
            if code and code.group(1) in ("PreconditionFailed", "ConditionalRequestConflict"):
                print("names API switch: the live manifest changed meanwhile (a later run or the kill switch): left to it")
                return "left"
            raise Fail(f"couldn't write the manifest ({code.group(1) if code else 'no error code'})")
    emit_out(**outs, **marked_outs(new, list_key), **({"api_on": 1} if val else {}))
    # NA7bc: an unmarked county's ownership file (owner-derived) never outlives its marker: deleted once the manifest
    # no longer lists it, and invalidated with it. A failed delete is red (the next publish deletes it too).
    left = delete_keys(bucket, gone, run) if gone else []
    try:
        invalidate({"invalidate": [URL + "manifest.json"] + [URL + g for g in sorted(set(gone))]}, dist_id, run,
                   "repoint" if after_flip else "")
    except Fail:
        if after_flip:   # NS1c: the switch is written; only the edge copy may lag (map-alert says so)
            emit_out(cdn="failed")
        raise
    if left:
        raise Fail(f"{len(left)} ownership file(s) of unstaged counties couldn't be deleted")
    print(f"names API switch: {'on, for this run' if val else 'off'} ({len(counties) if staged else 0} counties staged)")
    return "on" if val else "off"


# ---------- Fail closed: the names API serves this run's removal list (PR 85 review) ----------
# pages.yml names-served, after the map job (always(), names role; the markers come only from this run's own outputs,
# never the CDN). The names API must never keep serving shards built with an older removal list than this run's: if
# this run's names stage failed, its flip didn't land, there's no proof of the live manifest, a marker carries another
# removal-list version (S66), or a county marked in the live manifest isn't served from the run that staged it
# (api_run != control's run, or not in control's counties), the names API is withdrawn (names_publish.off(): control
# off, names objects deleted except a newer run's staging) and every parcel reads Private until a run stages and
# switches names again.
def marked_runs(m):
    """{fips: api_run} of the counties with the names API marker in manifest m ({} for none); None if m isn't a
    manifest (unreadable)."""
    if not isinstance(m, dict) or not isinstance(m.get("counties"), list):
        return None
    return {c.get("fips"): c.get("api_run") for c in m["counties"] if map_data.county_api(c)}


def marked_word(m):
    """marked_runs(m) as one output word: "fips:run,..." sorted, "none" for no marker ("" if m isn't a manifest). The
    names-served job reads it (output names_marked) instead of the public manifest."""
    mr = marked_runs(m)
    if mr is None:
        return ""
    return ",".join(f"{f}:{r}" for f, r in sorted(mr.items(), key=lambda x: str(x[0]))) or "none"


def parse_marked(word):
    """marked_word() back to {fips: run}; None for "" or a malformed word (no proof: the served check withdraws)."""
    if word == "none":
        return {}
    out = {}
    for part in (word or "").split(","):
        mm = re.fullmatch(r"(\d{3}):([A-Za-z0-9-]{1,40})", part)
        if not mm:
            return None
        out[mm.group(1)] = mm.group(2)
    return out or None


def list_stale(m, key):
    """S66: how many marked counties of manifest m carry a removal-list version ("removals") other than this run's
    (key; "" = unknown, so every marked county counts). None if m isn't a manifest."""
    if not isinstance(m, dict) or not isinstance(m.get("counties"), list):
        return None
    return sum(1 for c in m["counties"] if map_data.county_api(c) and (not key or c.get("removals") != key))


def marked_outs(m, key):
    """The marked / list_stale outputs for manifest m (the one live after this step)."""
    st = list_stale(m, key)
    return {"marked": marked_word(m), "list_stale": "" if st is None else st}


# The switch job's results (names_switch) where this run's flip didn't land: control isn't this run's.
FLIP_FAILED = ("flip-failure", "flip-cancelled", "flip-skipped", "error")


def served_verdict(names_live, control, tag, marked, stage="", failclosed="", switch="", stale=""):
    """Pure: (verdict, count). control: control.json as read (dict), None = missing, "unreadable"; tag: this run's tag;
    marked: marked_runs() of the live manifest from this run's own outputs (None = no proof: no output, a cancelled or
    crashed step; never a CDN read); stage: the assemble job's names_stage word; failclosed: map_data's names_failclosed;
    switch: the names-publish result word (names_switch); stale: the S3 step's list_stale (S66: marked counties whose
    removal-list version isn't this run's; "" = unknown). Verdicts: "skip" (names not live), "ok", "left" (a newer run
    owns control), "withdraw". count: the counties not proven, or 0."""
    if not names_live:
        return "skip", 0
    if control is None or (isinstance(control, dict) and control.get("live") is False):
        return "ok", 0   # nothing is served
    served = set(control.get("counties") or []) if isinstance(control, dict) and isinstance(control.get("counties"), list) else set()
    n = max(len(marked) if isinstance(marked, dict) else 0, len(served))
    if not isinstance(control, dict) or not isinstance(control.get("run"), str) or tag_key(control["run"]) is None:
        return "withdraw", n   # can't prove what's served
    # S3CH: a live control's place in the run order is its newest adopter (names_publish.read_control "order": a later
    # run whose staged folder was identical adopted control's run instead of uploading), and a county marked by a run
    # that adopted control's run is served from the run that marked it (the marker _adopt-<run> in control's folder is
    # that run's proof of identical content). Both come only from read_control's listing, never from control.json.
    order = control.get("order") if tag_key(control.get("order")) is not None else control["run"]
    adopters = {a for a in control.get("adopters") or [] if isinstance(a, str)} if isinstance(control.get("adopters"), list) else set()
    if tag_key(tag) is not None and tag_key(order) > tag_key(tag):
        return "left", 0
    if stage == "failure" or str(failclosed) == "1":
        return "withdraw", n
    if switch in FLIP_FAILED:
        return "withdraw", n
    if marked is None:
        return "withdraw", n   # SF HIGH 2: no proof of which manifest is live
    if str(stale) != "0":
        return "withdraw", n   # S66: a marked county isn't on this run's removal list (or that's unknown)
    bad = sum(1 for f, r in marked.items() if (r != control["run"] and r not in adopters) or f not in served)
    if control["run"] != tag:   # served names are an older run's: every served county must be marked by that run
        bad += len(served - set(marked))
    return ("withdraw", bad) if bad else ("ok", 0)


def check_served(names_bucket, names_live, tag, env, run=_run, off=None):
    """--check-served: read control (names role) and this run's marked / list_stale outputs, decide (served_verdict()) and,
    on withdraw, switch the names API off (names_publish.off). Outputs served (ok, left, skip, withdrawn, failed),
    served_n (a count) and served_live (round 5: "true" only for ok with control live, i.e. names served and proven;
    "false" for ok with nothing served (control off / missing) and every other verdict). Returns the served word."""
    import names_publish   # stdlib only
    if not names_live:
        emit_out(served="skip", served_live="false")
        return "skip"
    with tempfile.TemporaryDirectory() as tmp:
        try:
            control = names_publish.read_control(names_bucket, run, tmp)[0]
        except Exception:
            control = "unreadable"
    marked = parse_marked(env.get("MARKED", ""))   # this run's own view of the live manifest (never a CDN read)
    v, n = served_verdict(names_live, control, tag, marked, env.get("STAGE_RESULT", ""),
                          env.get("FAILCLOSED", ""), env.get("SWITCH", ""), env.get("LIST_STALE", ""))
    if v != "withdraw":
        # Round 5: "ok" also means "nothing is served" (control off or missing); only a live control is names proven.
        live = v == "ok" and isinstance(control, dict) and control.get("live") is True
        print(f"names API served check: {v}" + ("" if v != "ok" else " (names live)" if live else " (nothing served)"))
        emit_out(served=v, served_n=0, served_live="true" if live else "false")
        return v
    print(f"::warning::names API served check: the names API can't be shown to serve this run's removal list "
          f"({n} marked county(ies) not proven); withdrawing it (fail closed: every parcel reads Private)")
    try:
        if off:
            got = off(names_bucket, tag, run)
        else:   # S68: a newer run's staging and control stay (a newer flip between the read and the write wins)
            got = names_publish.off(names_bucket, tag, run, keep_newer=True)
    except Exception as e:
        print(f"::error::names API served check: the withdraw failed ({type(e).__name__})")
        emit_out(served="failed", served_n=n, served_live="false")
        return "failed"
    if got == "left":
        print("names API served check: a newer run switched control meanwhile: left to it")
        emit_out(served="left", served_n=0, served_live="false")
        return "left"
    emit_out(served="withdrawn", served_n=n, served_live="false")
    return "withdrawn"


def publish(data, status, names_live, bucket, dist_id, run=_run, pause=time.sleep, api_client=False, list_key=""):
    remote = remote_files(bucket, run)
    have = status in BUILT and bool(data) and (Path(data) / "manifest.json").is_file()
    rid = this_run()
    try:
        lrid = live_run(bucket, run) if have and rid and "manifest.json" in remote else None
    except Fail:
        if not names_live:   # the kill switch never waits
            kill_now(remote, data, bucket, dist_id, run, pause)
        raise
    if have and rid and "manifest.json" in remote and lrid is None:
        print("::warning::map data to S3: the live manifest has no run= metadata (published before the older-run "
              "check); publishing without that check this once")
    if have and rid and lrid and lrid > rid:
        print("::error::map data to S3: the live map data was published by a later run; this (older) run publishes "
              "nothing. Re-run only the latest failing run.")
        if not names_live:   # the kill switch never waits: still remove every owner-derived file
            kill_now(remote, data, bucket, dist_id, run, pause)
        raise Fail("a later run's map data is live (not replaced by an older run)")
    outs = {}
    try:
        if have and names_live:   # names off: never a switch (guard() refuses one, so the kill switch below runs)
            try:
                outs = set_carry(data, names_live, api_client, remote, bucket, run, pause)
            except (OSError, ValueError, AttributeError):
                raise Fail("this run's manifest is unreadable") from None
        local = check_local(data, names_live) if have else None
    except Fail:
        if not names_live:   # the folder failed its checks: still remove every owner-derived file from S3
            kill_now(remote, data, bucket, dist_id, run, pause)
        raise
    p = plan(local, remote, names_live)
    print(f"map data to S3: status {status or 'none'}, names {'live' if names_live else 'off'}; "
          f"{len(local) if local else 0} local files ({len(p['upload']) - 1 if local else 0} new or changed), {len(remote)} on S3")
    if local is None:
        print("no map data this run: S3 keeps the last good copy" + ("" if names_live else
              "; NAMES_LIVE is not true, so every owner-names / ownership file is still removed (kill switch)"))
    def landed():   # SF HIGH 2 / S66: this run's manifest is live now
        if names_live:
            try:
                emit_out(**marked_outs(json.loads((Path(data) / "manifest.json").read_text(encoding="utf-8")), list_key))
            except (OSError, ValueError):
                pass   # no output: names-served withdraws (no proof)
    if local is None and names_live:   # nothing new: what stays live is the S3 manifest (read there, never the CDN)
        if "manifest.json" not in remote:
            emit_out(marked="none", list_stale=0)
        else:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    emit_out(**marked_outs(read_live(bucket, run, tmp)[0], list_key))
            except Fail:
                print("::warning::map data to S3: couldn't read the live manifest for the names served check (it "
                      "withdraws the names API)")
    execute(p, data, names_live, remote, bucket, dist_id, run, rid if local else None, pause, landed if local else None)
    if local is None and names_live and api_client is not True and "manifest.json" in remote:
        if drop_live_api(bucket, dist_id, run, pause) == "failed":   # names off: the scrub above already dropped it
            outs["api_drop"] = "failed"
    emit_out(**outs)
    return p


# ---------- County fragments between the matrix jobs (card mbC1b; bulk layout IN1) ----------
# Each county job uploads its fragment (map_data.write_fragment) to the private prefix build/runs/<run id>-<attempt>/
# (never served: CloudFront reads only site/) as ONE uncompressed tar, build/runs/<tag>/<fips>.tar, or <fips>.n.tar when
# it holds an owner-derived file (NAMES_FRAG; so sweep_names can delete it whole without reading it). One put is atomic,
# so the tar's presence is the completion marker. The assemble job downloads the complete ones in parallel (PULL_WORKERS)
# and, after a successful publish only (so a re-run can still use them), deletes this run's and older runs' fragments in
# batches (delete-objects, DELETE_BATCH keys a call). A fragment can hold that county's owner-names file (only while
# names are live for it), which is why it goes through our own bucket and role instead of a (public-repo) GitHub artifact.
# IN1 transition: the reader still accepts the old layout (build/runs/<tag>/<fips>/<file>, fragment.json = complete) so a
# re-run or a sweep of a run started before IN1 works; drop it after 2026-12-19 (the lifecycle rule expires fragments
# after 2 days, so none of the old layout can be left by then).
RUNS = "build/runs/"
PULL_WORKERS = 16
DELETE_BATCH = 1000   # S3 DeleteObjects maximum
GET_TRIES = 3         # tries per fragment tar download (a failed check of a downloaded tar is never retried)
PUT_TIMEOUT = 1800    # s, one county's fragment tar upload
GET_TIMEOUT = 1200    # s, one county's fragment tar download
MAX_FRAG_BYTES = 8 << 30   # a county fragment unpacks to at most this (Milwaukee's is well under 1 GB)
TAR_KEY = re.compile(r"(\d{3})(\.n)?\.tar")


def run_tag():
    """This run attempt: "<GITHUB_RUN_ID>-<GITHUB_RUN_ATTEMPT>" (map_data.run_tag(), also written into fragment.json)."""
    return map_data.run_tag()


def run_prefix(tag):
    """build/runs/<run id>-<attempt>/: every attempt has its own folder. A re-run may pull an earlier attempt's fragment
    for a county whose job wasn't re-run (pull_fragments); map_data.reuse_ok() decides whether the assemble job may use
    it (its names may predate the current removal list)."""
    if not re.fullmatch(r"\d{1,20}-\d{1,4}", str(tag or "")):
        raise Fail("GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT must be set (digits) to name the fragment folder")
    return f"{RUNS}{tag}/"


def list_keys(bucket, prefix, run):
    """Every key under prefix (the CLI follows list-objects-v2 pages itself)."""
    r = aws(["s3api", "list-objects-v2", "--bucket", bucket, "--prefix", prefix, "--output", "json"], run)
    return [o["Key"] for o in (json.loads(r.stdout or "{}") or {}).get("Contents") or [] if o["Key"].startswith(prefix)]


def delete_batch(bucket, keys, run, pause=time.sleep):
    """IN1: deletes keys with s3api delete-objects, DELETE_BATCH a call (a missing key counts as deleted); keys a call
    reports as errors, or every key of a call that failed outright (non-zero exit, an exception, an unreadable answer,
    an error entry without a key), are tried again, DELETE_TRIES passes in all. Never stops on an error. Returns
    (keys still not deleted, in input order; the sorted AWS error codes / exception type names seen); never a key."""
    left, codes = list(dict.fromkeys(keys)), set()
    for i in range(DELETE_TRIES):
        if not left:
            break
        if i:
            pause(2 * i)
        failed = set()
        with tempfile.TemporaryDirectory() as td:
            for j in range(0, len(left), DELETE_BATCH):
                chunk = left[j:j + DELETE_BATCH]
                f = Path(td) / f"d{j}.json"
                f.write_text(json.dumps({"Objects": [{"Key": k} for k in chunk], "Quiet": True}), encoding="utf-8")
                try:
                    r = run(["aws", "s3api", "delete-objects", "--bucket", bucket, "--delete", f"file://{f.as_posix()}",
                             "--output", "json"])
                except Exception as e:
                    codes.add(type(e).__name__)
                    failed.update(chunk)
                    continue
                if r.returncode:
                    m = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
                    codes.add(m.group(1) if m else "no error code")
                    failed.update(chunk)
                    continue
                try:
                    errs = (json.loads(r.stdout or "{}") or {}).get("Errors") or []
                    if not isinstance(errs, list) or not all(isinstance(e, dict) for e in errs):
                        raise ValueError
                except (ValueError, AttributeError):
                    codes.add("unreadable answer")
                    failed.update(chunk)   # try them again
                    continue
                for e in errs:
                    codes.add(str(e.get("Code") or "no error code"))
                    if e.get("Key") in chunk:
                        failed.add(e["Key"])
                    else:   # an error we can't place: none of this call's keys counts as deleted
                        failed.update(chunk)
        left = [k for k in left if k in failed]
    return left, sorted(codes)


def push_fragment(frag, fips, run_id, bucket, run=_run):
    """Upload one county's fragment folder as one tar (IN1). Only the expected file names (map_data.FRAG_RE)."""
    if not re.fullmatch(r"\d{3}", fips or ""):
        raise Fail("--fips must be a 3-digit county FIPS code")
    names = sorted(p.name for p in Path(frag).iterdir()) if Path(frag).is_dir() else []
    if "fragment.json" not in names or not all(map_data.FRAG_RE.fullmatch(n) for n in names) \
            or any(re.fullmatch(r"(base|overlays)-\d{3}\.pmtiles", n) and n[-11:-8] != fips for n in names) \
            or not all((Path(frag) / n).is_file() and not (Path(frag) / n).is_symlink() for n in names):
        raise Fail("the county fragment folder has unexpected or missing files")
    pre = run_prefix(run_id)
    key = f"{pre}{fips}{'.n' if any(n in NAMES_FRAG for n in names) else ''}.tar"
    # A retried upload in this attempt must not leave another copy beside the new one (e.g. a names-bearing .n.tar when
    # this one has no names, or an old-layout folder): this county's keys of this attempt go first.
    old = [k for k in list_keys(bucket, pre + fips, run) if re.fullmatch(re.escape(pre + fips) + r"(/[\w.-]+|(\.n)?\.tar)", k)]
    if old:
        gone, codes = delete_batch(bucket, old, run)
        if gone:
            raise Fail(f"couldn't clear this county's earlier upload of this run attempt ({', '.join(codes)})")
    with tempfile.TemporaryDirectory(dir=Path(frag).resolve().parent) as td:
        t = Path(td) / "f.tar"
        with tarfile.open(t, "w", format=tarfile.PAX_FORMAT) as tf:
            for n in [x for x in names if x != "fragment.json"] + ["fragment.json"]:
                ti = tf.gettarinfo(str(Path(frag) / n), arcname=n)
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = ""
                ti.mtime = 0
                with open(Path(frag) / n, "rb") as fh:
                    tf.addfile(ti, fh)
        aws(["s3api", "put-object", "--bucket", bucket, "--key", key, "--body", str(t),
             "--content-type", "application/x-tar"], run, timeout=PUT_TIMEOUT)
    # No file count or size: a county whose names were withheld has fewer files, and its public log must read like the others.
    print("county fragment uploaded to the private build prefix")


class TarReject(Fail):
    """A county fragment tar that doesn't pass untar_fragment's checks."""


def untar_fragment(t, fips, d, named):
    """IN1: unpack one county's fragment tar into the new folder d, or raise TarReject (or tarfile.TarError for a tar it
    can't read): the county then has no fragment and keeps its last good map data. Only plain regular files (REGTYPE /
    AREGTYPE, not sparse) with FRAG_RE names (no paths, no links), each once, this county's tiles only, MAX_FRAG_BYTES in
    all, fragment.json present, and owner-derived files only in a names-marked (.n) tar."""
    seen, total = set(), 0
    with tarfile.open(t, "r:") as tf:
        for m in tf:
            if m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or m.issparse() \
                    or not map_data.FRAG_RE.fullmatch(m.name) or m.name in seen \
                    or (re.fullmatch(r"(base|overlays)-\d{3}\.pmtiles", m.name) and m.name[-11:-8] != fips) \
                    or (m.name in NAMES_FRAG and not named):
                raise TarReject("a county fragment tar has unexpected files")
            total += m.size
            if total > MAX_FRAG_BYTES:
                raise TarReject("a county fragment tar is too large")
            seen.add(m.name)
            d.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            with open(d / m.name, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
    if "fragment.json" not in seen:
        raise TarReject("a county fragment tar has no fragment.json")


def fail_kind(e):
    """A pull failure's category for the log: words and codes only, never the exception text (it could quote a key)."""
    if isinstance(e, TarReject):
        return "rejected tar"
    if isinstance(e, tarfile.TarError):
        return "unreadable tar"
    if isinstance(e, AwsFail):
        return f"download {e.code}"
    if isinstance(e, OSError):
        return f"disk {errno.errorcode.get(e.errno, type(e).__name__)}"
    return type(e).__name__


def pull_fragments(dest, fipss, run_id, bucket, run=_run, workers=PULL_WORKERS, pause=time.sleep):
    """Download, for each county in fipss, its newest complete fragment (a tar, or an old-layout folder with
    fragment.json) of this run at this attempt or an earlier one (mbC1b-2: on a re-run the county jobs that weren't
    re-run keep their earlier attempt's fragment; map_data.reuse_ok() decides whether the assemble job may use it).
    Never a later attempt's or another run's; one attempt's files per county, never files mixed from two attempts.
    Counties download in parallel (workers); each is unpacked into a scratch folder and moved into dest/<fips> only when
    complete, so a failed county leaves nothing behind. A tar download is tried GET_TRIES times (its checks never
    again). Raises (after every other county) if any county failed; the log counts failures by kind only."""
    rid, att = run_prefix(run_id)[len(RUNS):-1].split("-")
    pre = f"{RUNS}{rid}-"
    by = {}   # fips -> attempt -> {"tar": key} or {"files": [names]}
    for k in list_keys(bucket, pre, run):
        m = re.fullmatch(re.escape(pre) + r"(\d{1,4})/(\d{3})/([\w.-]+)", k)
        t = re.fullmatch(re.escape(pre) + r"(\d{1,4})/([\w.-]+)", k)
        t = t if t and TAR_KEY.fullmatch(t.group(2)) else None
        if m and int(m.group(1)) <= int(att) and m.group(2) in fipss and map_data.FRAG_RE.fullmatch(m.group(3)):
            by.setdefault(m.group(2), {}).setdefault(int(m.group(1)), {}).setdefault("files", []).append(m.group(3))
        elif t and int(t.group(1)) <= int(att) and t.group(2)[:3] in fipss:
            by.setdefault(t.group(2)[:3], {}).setdefault(int(t.group(1)), {}).setdefault("tars", []).append(k)
    jobs = []
    for fips, atts in sorted(by.items()):
        done = [k for k, v in atts.items() if v.get("tars") or "fragment.json" in v.get("files", [])]
        if done:
            k = max(done)
            jobs.append((fips, k, atts[k]))
    scratch = Path(dest) / ".pull"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True, exist_ok=True)

    def one(job):
        fips, k, v = job
        d = scratch / fips
        try:
            if v.get("tars"):
                # Two tars of one county in one attempt (a plain and a names-marked one) can't come from push_fragment:
                # either could be the stale copy (e.g. names a later build withheld), so the county gets neither and
                # keeps its last good map data (fail closed; never falls back to an earlier attempt either).
                if len(v["tars"]) != 1:
                    raise TarReject("two fragment tars for one county in one attempt")
                t = scratch / f"{fips}.tar"
                for i in range(GET_TRIES):
                    try:
                        aws(["s3api", "get-object", "--bucket", bucket, "--key", v["tars"][0], str(t)], run,
                            timeout=GET_TIMEOUT)
                        break
                    except AwsFail:
                        if i + 1 == GET_TRIES:
                            raise
                        pause(2 * (i + 1))
                try:
                    untar_fragment(t, fips, d, v["tars"][0].endswith(".n.tar"))
                finally:
                    t.unlink(missing_ok=True)
            else:
                d.mkdir(parents=True, exist_ok=True)
                for n in sorted(v["files"]):
                    aws(["s3api", "get-object", "--bucket", bucket, "--key", f"{pre}{k}/{fips}/{n}", str(d / n)], run)
            fin = Path(dest) / fips
            shutil.rmtree(fin, ignore_errors=True)
            d.rename(fin)
            return "ok"
        except Exception as e:   # counted by kind only, never the message (it could quote a key)
            shutil.rmtree(d, ignore_errors=True)
            return fail_kind(e)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        res = list(ex.map(one, jobs))
    shutil.rmtree(scratch, ignore_errors=True)
    got = sum(r == "ok" for r in res)
    old = sum(r == "ok" and k < int(att) for r, (_, k, _) in zip(res, jobs))
    bad = len(res) - got
    kinds = {}
    for r in res:
        if r != "ok":
            kinds[r] = kinds.get(r, 0) + 1
    why = ", ".join(f"{k} {n}" for k, n in sorted(kinds.items()))
    print(f"county fragments downloaded: {got} of {len(fipss)} counties ({old} from an earlier run attempt"
          f"{f'; {bad} failed: {why}' if bad else ''})")
    if bad:
        raise Fail(f"{bad} county fragment(s) couldn't be downloaded or unpacked ({why}; those counties keep their last "
                   f"good map data)")
    return got


def sweep_build(bucket, tag, run=_run, pause=time.sleep):
    """Delete every attempt's fragments of this run and any an earlier (cancelled) run left behind: every object under
    build/runs/<id>-<attempt>/ with id <= this run's id (and anything else malformed under build/runs/), both layouts, in
    batches. A later run's fragments are never touched. Prints counts only; raises if anything it should delete is left."""
    run_id = int(run_prefix(tag)[len(RUNS):].split("-")[0])
    keys, later = [], 0
    for k in list_keys(bucket, RUNS, run):
        m = re.fullmatch(r"(\d+)-\d+", k[len(RUNS):].split("/")[0])
        if m and int(m.group(1)) > run_id:
            later += 1
        else:
            keys.append(k)
    gone, codes = delete_batch(bucket, keys, run, pause)
    left = len(gone)
    print(f"build prefix: {len(keys) - left} fragment files deleted, {left} left; {later} of later runs not touched")
    if left:
        raise Fail(f"{left} fragment files could not be deleted from the build prefix ({', '.join(codes)})")


def sweep_names(bucket, tag, run=_run, pause=time.sleep):
    """mbC1b-2 review: whenever the full sweep doesn't run (a run that isn't fully built, or names off), delete every
    owner-derived fragment of this run's attempts and older runs, so names never outlive the kill switch or a failed run
    in the build prefix: a names-marked tar (<fips>.n.tar) whole; in an old-layout folder its owner-derived files
    (names.json, own.pmtiles, shards.json, and then its ids.json), its fragment.json first (a batch of its own), so it's
    never reused half (that county restores its last good copy on a re-run). Fragments without names stay for re-runs.
    A later run's fragments are never touched. Counts only; raises if any owner-derived file is left."""
    run_id = int(run_prefix(tag)[len(RUNS):].split("-")[0])
    folders, tars = {}, []
    for k in list_keys(bucket, RUNS, run):
        m = re.fullmatch(r"(\d+)-\d+", k[len(RUNS):].split("/")[0])
        if not (m and int(m.group(1)) <= run_id):
            continue
        rest = k[len(RUNS):].split("/", 1)[1] if "/" in k[len(RUNS):] else ""
        if "/" not in rest:
            if rest.endswith(".n.tar"):
                tars.append(k)
            continue
        folders.setdefault(k.rsplit("/", 1)[0], set()).add(k.rsplit("/", 1)[1])
    first, rest_keys = [], []
    for f, names in sorted(folders.items()):
        own = sorted(n for n in names if n in NAMES_FRAG)
        if own:   # a names county's fragment: its ids.json goes too (a names index before NA7a; the county is unusable anyway)
            own += ["ids.json"] if "ids.json" in names else []
            first += [f"{f}/fragment.json"] if "fragment.json" in names else []
            rest_keys += [f"{f}/{n}" for n in own]
    left, codes = delete_batch(bucket, first, run, pause)
    # The owner-derived files go even where a fragment.json delete failed (names never outlive the run); such a
    # fragment then lists files that are gone, fails the assemble's checks and restores.
    more, codes2 = delete_batch(bucket, sorted(tars) + rest_keys, run, pause)
    left += more
    total = len(first) + len(tars) + len(rest_keys)
    print(f"build prefix: {total - len(left)} owner-derived fragment files deleted, {len(left)} left")
    if left:
        raise Fail(f"{len(left)} owner-derived fragment files could not be deleted from the build prefix "
                   f"({', '.join(sorted(set(codes) | set(codes2)))})")


NAMES_FRAG = ("names.json", "own.pmtiles", "shards.json")   # owner-derived fragment files (shards: names API, NA4)


def check_lifecycle(bucket, run=_run):
    """mbC1b-2: fragments (which can hold owner names) are swept only after a fully built publish, so their cleanup
    otherwise relies on the bucket's lifecycle rule for build/runs/ (build-runs-2-days). Returns ok (enabled rules on
    build/runs/ expiring its objects and their noncurrent versions within 7 days each), missing, or unverified (the read was refused or failed). Prints words only."""
    r = run(["aws", "s3api", "get-bucket-lifecycle-configuration", "--bucket", bucket, "--output", "json"])
    if r.returncode:
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        code = code.group(1) if code else "no error code"
        if code == "NoSuchLifecycleConfiguration":
            return "missing"
        print(f"bucket lifecycle: couldn't read it ({code})")
        return "unverified"
    try:
        rules = (json.loads(r.stdout or "{}") or {}).get("Rules") or []
    except ValueError:
        return "unverified"
    cur = old = False
    for x in rules:
        f = x.get("Filter") or {}
        a = f.get("And") or {}
        if "Tag" in f or a.get("Tags") or any(k in f or k in a for k in ("ObjectSizeGreaterThan", "ObjectSizeLessThan")):
            continue   # applies only to tagged objects or some object sizes: can't be relied on for every fragment
        pre = f.get("Prefix", (f.get("And") or {}).get("Prefix", x.get("Prefix", "")))   # no prefix = every key
        if x.get("Status") != "Enabled" or not isinstance(pre, str) or not RUNS.startswith(pre):
            continue
        days = (x.get("Expiration") or {}).get("Days")
        nc = (x.get("NoncurrentVersionExpiration") or {}).get("NoncurrentDays")
        cur = cur or (isinstance(days, int) and 0 < days <= 7)
        old = old or (isinstance(nc, int) and 0 < nc <= 7)   # deleted fragments' old versions (versioned bucket)
    return "ok" if cur and old else "missing"


def list_key_env():
    """S66: this run's removal-list version from the file LIST_KEY_FILE names (map_data.py --list-key-file; never
    printed); "" when unset or unreadable (unknown: every marker counts as stale)."""
    try:
        return Path(os.environ["LIST_KEY_FILE"]).read_text(encoding="utf-8").strip() if os.environ.get("LIST_KEY_FILE") else ""
    except OSError:
        return ""


def main(argv=None, run=_run):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default=str(ROOT / "dist" / "map" / "data"))
    ap.add_argument("--status", default="")
    ap.add_argument("--names-live", default="false")
    ap.add_argument("--push-fragment", default="")    # county job: the fragment folder (with --fips)
    ap.add_argument("--fips", default="")
    ap.add_argument("--pull-fragments", default="")   # assemble job: download this run's fragments here
    ap.add_argument("--sweep-build", action="store_true")   # assemble job, at the end: delete build/runs/
    ap.add_argument("--sweep-names", action="store_true")   # assemble job: delete owner-derived fragment files only
    ap.add_argument("--check-lifecycle", action="store_true")   # assemble job: is build/runs/ expired by a bucket rule?
    # NA6: the repo variable NAMES_API_CLIENT; on only when exactly "true" (unset / anything else = off).
    ap.add_argument("--names-api-client", default="false")
    # NA6, assemble job after the names stage: set the manifest's names API switch (env STAGED, API_RUN, API_COUNTIES).
    ap.add_argument("--point-names-api", action="store_true")
    # NS1c, names-publish job after a flip that landed: the pointer again, on only while control serves exactly this run.
    ap.add_argument("--after-flip", action="store_true")
    # NA6, assemble job, names role, right before the pointer: read names control.json -> outputs control / control_run.
    ap.add_argument("--names-control", action="store_true")
    # S46, assemble job after the S3 publish (map-data role): run map_data.ids_gate() on the live manifest.
    ap.add_argument("--check-live-ids", action="store_true")
    # PR 85 review, pages.yml names-served job (names role): fail closed unless the names API serves this run's removal list.
    ap.add_argument("--check-served", action="store_true")
    a = ap.parse_args(argv)
    bucket, dist_id = os.environ.get("SITE_BUCKET", ""), os.environ.get("SITE_DISTRIBUTION_ID", "")
    names_live, api_client = a.names_live.strip().lower() == "true", a.names_api_client == "true"
    if a.check_served:
        nb = os.environ.get("NAMES_BUCKET", "")
        if not nb:
            print("::error::NAMES_BUCKET must be set")
            emit_out(served="failed", served_n=0)
            return 1
        got = check_served(nb, names_live, run_tag(), os.environ)
        return 1 if got in ("withdrawn", "failed") else 0
    if a.names_control:
        nb = os.environ.get("NAMES_BUCKET", "")
        state, crun = read_names_control(nb, run=run) if nb else ("unreadable", "")
        emit_out(control=state, control_run=crun)
        print(f"names control: {state}")
        return 0
    if a.point_names_api:
        if not (bucket and dist_id):
            print("::error::SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
            return 1
        try:
            got = point_names_api(bucket, dist_id, api_client, names_live, os.environ.get("STAGED", "") == "true",
                                  os.environ.get("API_RUN", ""), [c for c in os.environ.get("API_COUNTIES", "").split(",") if c],
                                  control=(os.environ.get("CONTROL", ""), os.environ.get("CONTROL_RUN", "")),
                                  failed=names_live and os.environ.get("STAGE_FAILED", "") == "true", list_key=list_key_env(),
                                  after_flip=a.after_flip, run=run)
        except Fail as e:
            print(f"::error::names API switch: {e}")
            return 1
        emit_out(pointer=got)   # NS1c: on / off / unchanged / left, for map-alert (after the write it reports)
        return 0
    if a.check_live_ids:
        if not bucket:
            print("::error::SITE_BUCKET must be set")
            return 1
        try:
            return 0 if check_live_ids(bucket) == "ok" else 1
        except (Fail, map_data.Fail) as e:   # our own texts (an aws error code, a malformed county list)
            print(f"::error::live ids gate: {e}")
            emit_out(ids_gate="unread")
            return 1
        except Exception as e:   # never the message (it could quote data): the type only
            print(f"::error::live ids gate: {type(e).__name__}")
            emit_out(ids_gate="unread")
            return 1
    if a.check_lifecycle:
        if not bucket:
            print("::error::SITE_BUCKET must be set")
            return 1
        res = check_lifecycle(bucket)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write(f"lifecycle={res}\n")
        if res == "missing":
            print("::error::the map bucket has no enabled lifecycle rule expiring build/runs/ (build-runs-2-days): county "
                  "fragments, which can hold owner names, are only removed by a later fully built run's sweep")
            return 1
        if res == "unverified":
            print("::warning::couldn't verify the bucket's build/runs/ lifecycle rule (the map-data role may lack "
                  "s3:GetLifecycleConfiguration)")
        else:
            print("bucket lifecycle: build/runs/ expires by rule")
        return 0
    run_id = run_tag()
    try:
        if a.push_fragment or a.pull_fragments or a.sweep_build or a.sweep_names:
            if not bucket:
                print("::error::SITE_BUCKET must be set")
                return 1
            if a.push_fragment:
                push_fragment(a.push_fragment, a.fips.strip(), run_id, bucket)
            elif a.pull_fragments:
                _, build_list, _ = map_data.load_counties()
                pull_fragments(a.pull_fragments, set(build_list), run_id, bucket)
            elif a.sweep_names:
                sweep_names(bucket, run_id)
            else:
                sweep_build(bucket, run_id)
            return 0
    except Fail as e:
        print(f"::error::map data fragments: {e}")
        return 1
    if not (bucket and dist_id):
        print("::error::SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
        return 1
    try:
        publish(a.data, a.status.strip(), names_live, bucket, dist_id, api_client=api_client, list_key=list_key_env())
    except Fail as e:
        print(f"::error::map data to S3 stopped: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
