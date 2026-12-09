#!/usr/bin/env python3
"""Publishes the owner-names API data to the private names bucket (card NA4; design names-api-design.md §2.1 and §2.5 in
the private Engineering notes). The lookup Lambda (wi-hours-removals, internal/names) reads only:
    control.json                          {live, run, built, counties}: which run it serves, written LAST
    names/<run>/sections.json             tile index + named counts per fixed-grid section
    names/<run>/<fips>/<x>-<y>.json       one z13 tile of one county's names
tools/map_data.py --names-api writes the folder these come from (shards checked twice against the published names file).
The format is pinned by data/api-contract-names-v1.json (sha256 pinned here in tools/check.py and in the Lambda's
contract_test.go: change both repos together).

Run with the wi-names-publish role assumed (ListBucket on names/, Put/Delete names/*, Get/Put control.json; nothing
else) and NAMES_BUCKET set. Stdlib + the aws CLI. Three steps:
  --stage DIR   map-data.yml assemble job, names live: refuses if control already names a newer run (or this run's
                names-off; output refused=true, NS1b: names_stage "refused"); uploads DIR/<run>/ to names/<run>/ (not
                served yet: the Lambda reads only control's run), checks
                the object count, writes the count only into the bucket (the empty marker names/<run>/_staged-<n>,
                S92b: never into a step output or env, which public logs show) and run / built / counties to
                $GITHUB_OUTPUT for the flip. Any failure
                after the upload (a failed listing included) still deletes every key the upload may have written.
                S3CH: when the live run's objects are proven identical to this run's folder (adoptable(): the live
                run's content marker names/<live>/_sha256-<hex> equals this folder's sha256, and one listing shows
                the same keys, sizes and MD5 ETags, none older than ADOPT_MAX_AGE), nothing is uploaded: the stage
                puts names/<live>/_adopt-<this run>, renews control for the same run (this run's built, If-Match)
                and outputs the LIVE run's tag; the flip confirms control and clears older runs. Any doubt (no marker, a malformed one, a failed listing,
                any difference) is a full upload.
  --flip        map-data.yml names-publish job (concurrency group names-publish): re-reads control, refuses a newer run
                or a newer names-off, re-checks the object count against the stage's marker, writes control {live: true, ...} with If-Match on the
                ETag it read (If-None-Match when there's none), then after FLIP_PAUSE (the Lambda re-reads control every
                30 s) deletes every OLDER run's objects. A newer run's staging is never touched. Once control is
                written it outputs switched=true, so a later failure (re-reading control, listing or deleting older
                runs) is reported as cleanup only (map-data.yml names_switch flip-cleanup), not as a failed switch. A flip that
                certainly didn't write control (refused, failed before the write, or its conditional write refused)
                outputs switched=false (round 4); a write that failed some other way outputs neither (unknown).
  --off         the kill switch (pages.yml names-off job, and names-publish while NAMES_LIVE isn't true): writes control
                {live: false, run: this run, built: now, counties: []} unconditionally, then deletes every names/ object and
                lists again (red if any remain). The Lambda answers off within ~30 s of the control write.
Never older over newer: a publish whose run is older than control's (or the same run's names-off) refuses; the If-Match
on the control write means a names-off written between the read and the write makes the flip fail, never win.
S3CH: a live control's place in that order is the newest of its run and the runs that adopted it (the _adopt-<run>
markers in its folder, read with control: read_control() "order"), so an adopted run is never overtaken by a run older
than its adopter, and the folder control serves is never deleted by a stand-down.
Logs: counts only. Never a bucket, account, key, tile, parcel ID, name, county list or AWS error text beyond its code.
"""
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path

CONTROL = "control.json"
NAMES = "names/"
FLIP_PAUSE = 60          # seconds between the control flip and deleting older runs (Lambda control TTL 30 s)
OFF_TRIES = 3            # names-off: conditional control writes before an unconditional one
OFF_PASSES = 3           # names-off: delete + list again this many times before going red
RUN_RE = re.compile(r"[0-9]{1,20}-[0-9]{1,3}")
BUILT_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
FILE_RE = re.compile(r"\d{3}/(0|[1-9]\d{0,3})-(0|[1-9]\d{0,3})\.json|sections\.json")
# S92b: the staged object count travels from --stage to --flip only inside the private bucket, as the name of an empty
# object in the run's folder (the Lambda never reads it: not a FILE_RE name). A count in a step output / env would show in
# the public Actions log, and the count over this run's counties follows the removal list (subtracting two runs).
MARK_RE = re.compile(r"_staged-(0|[1-9]\d{0,8})")
# S3CH: two more empty marker objects in a run's folder (the role can list names/ but not read it, so both carry their
# value in the key name; neither is ever printed or put in a step output). _sha256-<hex>: content_sha() of the folder
# as staged. _adopt-<run>: a later run whose folder was identical adopted this one instead of uploading its own.
SHA_RE = re.compile(r"_sha256-([0-9a-f]{64})")
ADOPT_RE = re.compile(r"_adopt-([0-9]{1,20}-[0-9]{1,3})")
META_RE = re.compile(f"{MARK_RE.pattern}|{SHA_RE.pattern}|{ADOPT_RE.pattern}")
# A live run is adopted only while every object in it is younger than this. The bucket expires names/ objects after 14
# days and the Lambda stops answering 8 days after control's built, so an adopted folder must outlive built + 8 days:
# 14 - 8 = 6 days, less a day of margin. Older than that: a full upload under this run's own prefix.
ADOPT_MAX_AGE = 5 * 86400
ADOPT_SKEW = 300          # s: an object dated further in the future than this is not trusted (full upload)
LIST_RE = re.compile(r"[0-9a-f]{32}")   # map_data.list_version_key()'s shape
ORDER_TRIES = 3           # listings of a live control's adoption markers before control counts as unreadable


class Fail(Exception):
    pass


class Denied(Fail):
    """S3 refused to read control.json (AccessDenied / 403). For a missing key that's what S3 answers when the role
    can't list it, so a first publish may treat it as "no control yet" (its write is If-None-Match); anywhere else it's
    an IAM fault and fails."""


IAM = ("the wi-names-publish role can't read control.json (AccessDenied): an IAM fault, not a race; check the role's "
       "s3:GetObject on control.json")


class Refused(Fail):
    """A newer run (or this run's names-off) owns control: this publish stands down (not an error: the kill switch or a
    later run won)."""


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def code_of(r):
    m = re.search(r"\(([A-Za-z0-9]+)\)", getattr(r, "stderr", "") or "")
    return m.group(1) if m else "no error code"


def aws(args, run):
    r = run(["aws", *args])
    if r.returncode != 0:
        raise Fail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code_of(r)})")
    return r


def run_key(tag):
    """(run id, attempt) of a run tag for ordering; None if it isn't one."""
    m = re.fullmatch(r"([0-9]{1,20})(?:-([0-9]{1,3}))?", str(tag or ""))
    return (int(m.group(1)), int(m.group(2) or 1)) if m else None


def this_run():
    tag = f"{os.environ.get('GITHUB_RUN_ID', '')}-{os.environ.get('GITHUB_RUN_ATTEMPT', '')}"
    if not RUN_RE.fullmatch(tag):
        raise Fail("GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT must be set (digits)")
    return tag


def now_z():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def control_bytes(live, run, built, counties):
    """control.json exactly as the Lambda parses it (strict: only these four fields)."""
    if not RUN_RE.fullmatch(run) or not BUILT_RE.fullmatch(built) \
            or not all(re.fullmatch(r"\d{3}", f) for f in counties) or len(set(counties)) != len(counties):
        raise Fail("control: run, built or counties malformed")
    return json.dumps({"live": bool(live), "run": run, "built": built, "counties": sorted(counties)},
                      separators=(",", ":")).encode("utf-8")


def read_control(bucket, run, tmp):
    """(control dict or None, ETag or None). Missing = (None, None). AccessDenied raises Denied (callers decide: a first
    publish may write with If-None-Match, see flip()); any other failure raises Fail (never fail open)."""
    f = Path(tmp) / "control-read.json"
    r = run(["aws", "s3api", "get-object", "--bucket", bucket, "--key", CONTROL, str(f), "--output", "json"])
    if r.returncode != 0:
        if code_of(r) in ("NoSuchKey", "404"):
            return None, None
        if code_of(r) in ("AccessDenied", "403"):
            raise Denied(IAM)
        raise Fail(f"couldn't read control ({code_of(r)})")
    try:
        etag = (json.loads(r.stdout or "{}") or {}).get("ETag")
        ctl = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise Fail("control is unreadable") from None
    finally:
        f.unlink(missing_ok=True)
    if not isinstance(ctl, dict) or not etag:
        raise Fail("control is unreadable")
    # S3CH: a live control's place in the run order is the newest of its run and the runs that adopted it. Not being
    # able to list the markers is not being able to read control (never "no adopter": that would let an older run in).
    ctl.pop("adopters", None)   # never taken from the object itself
    ctl.pop("order", None)
    if ctl.get("live") is True and isinstance(ctl.get("run"), str) and RUN_RE.fullmatch(ctl["run"]):
        keys, last = None, None
        for _ in range(ORDER_TRIES):   # (the aws CLI retries with backoff inside each try)
            try:
                keys = list_keys(bucket, f"{NAMES}{ctl['run']}/_adopt-", run)
                break
            except Fail as e:
                last = e   # aws(): the command and its error code only, never a key
        if keys is None:
            raise Fail(f"control's run order couldn't be read: its adoption markers didn't list in {ORDER_TRIES} tries "
                       f"({last})")
        tags = sorted({m.group(1) for m in (ADOPT_RE.fullmatch(k.rsplit("/", 1)[-1]) for k in keys) if m}, key=run_key)
        ctl["adopters"] = tags
        ctl["order"] = max([ctl["run"], *tags], key=run_key)
    return ctl, etag


def order_of(ctl):
    """The run tag that places control in the run order: its newest adopter (read_control), else its run."""
    return (ctl.get("order") or ctl.get("run")) if isinstance(ctl, dict) else None


def stand_down(ctl, run):
    """Why this run may not go live over the current control (None = it may): a newer run's control, or a names-off of
    this run or a newer one. Malformed control (no run) is overwritten only by a flip that saw it (If-Match)."""
    if not ctl:
        return None
    k, mine = run_key(order_of(ctl)), run_key(run)
    if k is None:
        return None
    if k > mine:
        return "a newer run's names (or names-off) own control"
    if k == mine and not ctl.get("live"):
        return "names were switched off in this run"
    return None


def list_keys(bucket, prefix, run):
    r = aws(["s3api", "list-objects-v2", "--bucket", bucket, "--prefix", prefix, "--output", "json"], run)
    try:
        return [o["Key"] for o in (json.loads(r.stdout or "{}") or {}).get("Contents") or [] if o.get("Key", "").startswith(prefix)]
    except (ValueError, TypeError, KeyError):
        raise Fail("the names bucket listing is unreadable") from None


def list_objs(bucket, prefix, run):
    """{key: (size, ETag without quotes, LastModified)} under prefix, from one (paginated) listing."""
    r = aws(["s3api", "list-objects-v2", "--bucket", bucket, "--prefix", prefix, "--output", "json"], run)
    try:
        return {o["Key"]: (o.get("Size"), str(o.get("ETag") or "").strip('"'), o.get("LastModified"))
                for o in (json.loads(r.stdout or "{}") or {}).get("Contents") or [] if o.get("Key", "").startswith(prefix)}
    except (ValueError, TypeError, KeyError, AttributeError):
        raise Fail("the names bucket listing is unreadable") from None


def content_sha(root, files, counties, list_key=""):
    """(sha256 hex of a staged run folder, {file: (size, md5 hex)}; sections.json also carries its bytes). The sha
    covers the removal-list version the run built with (list_key, SecOps S125: a changed list is another sha even when
    no shard changed), the county list and every file's name, length and sha256; sections.json is hashed without its
    "run" field (the only run-dependent bytes in the folder). Never printed (S92b: it follows the removal list)."""
    h = hashlib.sha256(("wi-names-v2\0" + str(list_key or "") + "\0" + ",".join(sorted(counties))).encode("utf-8"))
    local = {}
    for name in sorted(files):
        b = (Path(root) / name).read_bytes()
        local[name] = (len(b), hashlib.md5(b, usedforsecurity=False).hexdigest())
        if name == "sections.json":
            local[name] += (b,)
            try:
                o = json.loads(b)
            except ValueError:
                o = None
            if isinstance(o, dict) and "run" in o:
                o.pop("run")
                b = json.dumps(o, sort_keys=True, separators=(",", ":")).encode("utf-8")
        h.update(f"\0{name}\0{len(b)}\0".encode("utf-8"))
        h.update(hashlib.sha256(b).digest())
    return h.hexdigest(), local


def age_of(stamp, now):
    """Seconds since an S3 LastModified ("2026-12-08T03:04:05+00:00" from the aws CLI); None if it can't be read."""
    try:
        t = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if t.tzinfo is None:
            return None
        return now - t.timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def adoptable(bucket, ctl, p, files, sha, local, run, now=None):
    """S3CH: (live run tag, "") when the live run's objects are proven to be this run's folder, so nothing needs
    uploading; else (None, why: fixed words, never logged). Proof, all of it: this run knows its removal-list version
    (plan "list"); control is live on an OLDER run with the same county list and a well-formed built other than this
    run's; that run's folder holds exactly one content marker and it is this folder's sha256 (which covers the list
    version, so a changed list never adopts, and every shard changed, added or dropped); one listing shows exactly this
    folder's file names (no missing, no extra), its one stage marker with this file count, and for every file its size
    and MD5 (the ETag; sections.json as rebuilt with the live run's tag, sections_as()); and every object is dated, no
    older than ADOPT_MAX_AGE (bucket expiry) and not dated more than ADOPT_SKEW ahead. Anything missing, malformed or
    unreadable is "no" (a full upload), never a skip."""
    now = time.time() if now is None else now
    if not (isinstance(ctl, dict) and ctl.get("live") is True and isinstance(ctl.get("run"), str)
            and RUN_RE.fullmatch(ctl["run"])):
        return None, "no live run"
    live = ctl["run"]
    if run_key(live) >= run_key(p["run"]):
        return None, "no older live run"
    if not p.get("list"):
        return None, "this run's removal-list version is unknown"
    if not BUILT_RE.fullmatch(str(ctl.get("built"))) or ctl["built"] == p["built"]:
        return None, "control's built is malformed, or renewing it wouldn't change control"
    if not p["counties"] or not isinstance(ctl.get("counties"), list) or sorted(ctl["counties"]) != sorted(p["counties"]):
        return None, "the county list differs"
    pre = f"{NAMES}{live}/"
    try:
        objs = {k[len(pre):]: v for k, v in list_objs(bucket, pre, run).items()}
    except Fail:
        return None, "the live run couldn't be listed"
    meta = {n for n in objs if META_RE.fullmatch(n)}
    shas, marks = [n for n in meta if SHA_RE.fullmatch(n)], [n for n in meta if MARK_RE.fullmatch(n)]
    if set(objs) - meta - set(files) or len(shas) != 1 or len(marks) != 1:
        return None, "the live run has no usable content marker, or objects this run doesn't have"
    if shas[0] != f"_sha256-{sha}" or set(files) - set(objs) or int(MARK_RE.fullmatch(marks[0]).group(1)) != len(files):
        return None, "the content differs"
    for f in files:
        size, etag, _ = objs[f]
        if f == "sections.json":   # the live one is this run's with the live run's tag: rebuilt here, then size + MD5
            want = sections_as(local[f][2], p["run"], live)
            if want is None or (size, etag) != want:
                return None, "the content differs"
        elif (size, etag) != local[f]:
            return None, "the content differs"
    for n_, (_, _, stamp) in objs.items():
        if ADOPT_RE.fullmatch(n_):
            continue   # written by later runs: not what expires first
        age = age_of(stamp, now)
        if age is None:
            return None, "a live object is undated"
        if age > ADOPT_MAX_AGE:
            return None, "the live run's objects are too old"
        if age < -ADOPT_SKEW:
            return None, "a live object is dated in the future"
    return live, ""


def sections_as(raw, run_tag, live):
    """(size, md5 hex) of this run's sections.json as the live run wrote it: the same bytes with the run tag swapped.
    None when that can't be shown (no "run" field, or the swapped text doesn't parse back to the same index)."""
    try:
        o = json.loads(raw)
        alt = raw.replace(f'"{run_tag}"'.encode("utf-8"), f'"{live}"'.encode("utf-8"), 1)
        if not isinstance(o, dict) or o.get("run") != run_tag or json.loads(alt) != {**o, "run": live}:
            return None
    except (ValueError, UnicodeError):
        return None
    return len(alt), hashlib.md5(alt, usedforsecurity=False).hexdigest()


def delete_keys(bucket, keys, run, tmp):
    """Deletes keys in batches of 1000 (s3api delete-objects). Returns how many failed (never raises on a batch error)."""
    left = 0
    for i in range(0, len(keys), 1000):
        batch = keys[i:i + 1000]
        f = Path(tmp) / "delete.json"
        f.write_text(json.dumps({"Objects": [{"Key": k} for k in batch], "Quiet": True}), encoding="utf-8")
        try:
            r = run(["aws", "s3api", "delete-objects", "--bucket", bucket, "--delete", f"file://{f}", "--output", "json"])
        except Exception:
            r = None
        f.unlink(missing_ok=True)
        if r is None or r.returncode != 0:
            left += len(batch)
            continue
        try:
            left += len((json.loads(r.stdout or "{}") or {}).get("Errors") or [])
        except ValueError:
            left += len(batch)
    return left


def staged_files(d, run):
    root = Path(d) / run
    out = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
    if "sections.json" not in out or not all(FILE_RE.fullmatch(n) for n in out):
        raise Fail("the names API folder has unexpected or missing files")
    return out


def read_plan(d):
    try:
        p = json.loads((Path(d) / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Fail("the names API folder has no readable plan") from None
    if not isinstance(p, dict) or p.get("v") != 1 or not RUN_RE.fullmatch(str(p.get("run"))) \
            or not BUILT_RE.fullmatch(str(p.get("built"))) or not isinstance(p.get("counties"), list) \
            or not isinstance(p.get("files"), int) or isinstance(p.get("files"), bool):
        raise Fail("the names API plan is malformed")
    control_bytes(True, p["run"], p["built"], p["counties"])   # validates run, built and counties
    # S3CH: the removal-list version key (map_data.write_names_api); anything but its shape is "unknown" (no adoption).
    p["list"] = p["list"] if isinstance(p.get("list"), str) and LIST_RE.fullmatch(p["list"]) else ""
    return p


def emit(**kv):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def left_word(left):
    """S93: how a cleanup's outcome is logged: never the number. A wholly failed delete batch leaves every key it held,
    so the number would be the staged run's object count (its shard total, S92b): only "none left" / "some left"."""
    if left == 0:
        return "all removed (none left)"
    if isinstance(left, int) and left > 0:
        return "not all removed (some left)"
    return "removal not confirmed (how many are left is unknown)"


def take_back(bucket, pre, files, run, tmp, listed=None):
    """Deletes this run's staged objects: every key the upload was meant to write plus whatever is listed under its
    prefix. A listing that fails still deletes the expected keys (never skips the cleanup). Returns how many are left,
    or "unknown" when its own listing failed and every expected key was deleted (M4: objects the listing would have
    shown may remain, so the log says "removal not confirmed", never "all removed")."""
    keys, unlisted = set(listed or ()), False
    if listed is None:
        try:
            keys |= set(list_keys(bucket, pre, run))
        except Fail:
            unlisted = True
    keys |= {pre + f for f in files}
    left = delete_keys(bucket, sorted(keys), run, tmp)
    return "unknown" if unlisted and not left else left


def put_empty(bucket, key, run, tmp):
    mf = Path(tmp) / "mark"
    mf.write_bytes(b"")
    return run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", key, "--body", str(mf),
                "--cache-control", "no-store"])


def put_control(bucket, body, cond, run, tmp):
    f = Path(tmp) / "control.json"
    f.write_bytes(body)
    return run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", CONTROL, "--body", str(f),
                "--content-type", "application/json", "--cache-control", "no-store", *cond])


def adopt(bucket, live, p, ctl, etag, run, tmp):
    """S3CH: this run adopts the live run's folder (adoptable() said yes): puts names/<live>/_adopt-<this run>, which
    raises control's place in the run order to this run, then rewrites control for the same run with this run's built,
    If-Match on the ETag the stage read. The rewrite is what makes the adoption visible to every other writer: a marker
    alone leaves control's ETag as it was, so a flip or names-off that read control before the marker would still pass
    its own If-Match; with control's bytes changed it can't, and one that reads control afterwards sees the marker.
    The same folder and the same answers are served before and after (only built moves). False = nothing was adopted
    and the caller uploads in full: the marker couldn't be written, the rewrite wouldn't change control's bytes, or
    the rewrite failed while control is still live and not a newer run's (a throttle, a 5xx, an If-Match lost to a
    writer this run may still follow); the marker is taken back first, and a marker that can't be deleted fails the
    stage. A control that now belongs to a newer run or a names-off stands the stage down (Refused), as before the
    upload; one that is off under an older tag, missing or unreadable fails it (a full upload would only be taken
    back by its own check)."""
    key = f"{NAMES}{live}/_adopt-{p['run']}"
    if not etag or ctl.get("built") == p["built"]:
        return False   # the same built: the write wouldn't change control's ETag
    def back():
        # A marker left behind would put this run in control's order and among its adopters although it adopted
        # nothing, so one that can't be deleted fails the stage (fixed words; the full upload isn't tried).
        if delete_keys(bucket, [key], run, tmp):
            raise Fail("this run's adoption marker couldn't be taken back (some left): not staged; re-run the latest run")

    try:
        r = put_empty(bucket, key, run, tmp)
        if r.returncode != 0:
            back()   # the put may have landed
            return False
        r = put_control(bucket, control_bytes(True, live, p["built"], p["counties"]), ["--if-match", etag], run, tmp)
    except Fail:
        raise
    except BaseException as e:   # anything unexpected between the marker and the renewal (a cancel included)
        try:
            left = delete_keys(bucket, [key], run, tmp)
        except BaseException:   # the take-back itself broke (e.g. the temp folder): the marker may be there
            left = 1
        if left and isinstance(e, Exception):
            raise Fail(f"the adoption stopped ({type(e).__name__}) and this run's adoption marker couldn't be taken "
                       "back (some left): not staged; re-run the latest run") from None
        raise
    if r.returncode == 0:
        return True
    back()
    try:
        ctl2 = read_control(bucket, run, tmp)[0]
    except Fail as e:
        raise Fail(f"names control couldn't be renewed and then couldn't be read ({e}): not staged") from None
    why = stand_down(ctl2, p["run"])
    if why:
        raise Refused(why)
    if not ctl2 or ctl2.get("live") is not True:   # a full upload would be taken back by its own check: fail now
        raise Fail("names were switched off while staging: not staged")
    return False


def stage(d, bucket, run=_run):
    """Upload the staged run (not served until --flip). Returns the plan."""
    p = read_plan(d)
    if p["run"] != this_run():
        raise Fail("the names API folder is from another run")
    files = staged_files(d, p["run"])
    if len(files) != p["files"]:
        raise Fail("the names API folder doesn't match its plan")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            ctl, etag = read_control(bucket, run, tmp)
        except Denied:
            ctl = etag = None   # maybe no control yet: the flip writes it with If-None-Match, which fails over one
        why = stand_down(ctl, p["run"])
        if why:
            raise Refused(why)
        sha, local = content_sha(Path(d) / p["run"], files, p["counties"], p["list"])
        live, _ = adoptable(bucket, ctl, p, files, sha, local, run)
        if live and adopt(bucket, live, p, ctl, etag, run, tmp):
            # The same output names and the same log line as a full upload, and no count. (The run output is the
            # adopted run's tag, as it must be: the Lambda gives control's run to every client, and the manifest's
            # names_api.run has to be that run. So that a run adopted is public; what changed, or how much, is not.)
            emit(staged="true", run=live, built=p["built"], counties=",".join(p["counties"]))   # the LIVE run's tag
            print(f"names API: staged {len(p['counties'])} counties (not live until the flip)")
            return p
        pre = f"{NAMES}{p['run']}/"
        r = run(["aws", "s3", "cp", str(Path(d) / p["run"]), f"s3://{bucket}/{pre}", "--recursive", "--only-show-errors",
                 "--no-progress", "--content-type", "application/json", "--cache-control", "no-store"])
        mark = f"_staged-{len(files)}"   # S92b: the flip's object count, kept in the bucket (see MARK_RE)
        shamark = f"_sha256-{sha}"       # S3CH: what a later run compares its own folder with (adoptable())
        for m_ in (mark, shamark):
            if r.returncode == 0:
                r = put_empty(bucket, pre + m_, run, tmp)
        files = sorted(files + [mark, shamark])
        try:
            got = list_keys(bucket, pre, run)
        except Fail as e:   # can't tell what landed: take back every key this upload may have written, then fail
            left = take_back(bucket, pre, files, run, tmp)
            raise Fail(f"the staged objects couldn't be listed after the upload ({e}); this run's uploaded objects "
                       f"{left_word(left)}") from None
        if r.returncode != 0 or sorted(k[len(pre):] for k in got) != files:
            left = take_back(bucket, pre, files, run, tmp, got)
            raise Fail(f"the upload didn't complete ({code_of(r) if r.returncode else 'object count differs'}); "
                       f"staged objects {left_word(left)}")
        # A names-off (or a newer run) that switched control while the upload ran has already listed and deleted
        # names/, so this upload would outlive the kill switch: re-read control and take the upload back.
        try:
            ctl2, etag2 = read_control(bucket, run, tmp)
        except Fail as e:
            ctl2, etag2 = None, ("denied" if isinstance(e, Denied) and etag is None else "unreadable")
        why = stand_down(ctl2, p["run"]) if etag2 not in ("denied", "unreadable") else None
        if etag2 == "unreadable":
            why = "control couldn't be read after the upload"
        elif not why and etag2 != "denied" and etag2 != etag and not (ctl2 or {}).get("live"):
            why = "names were switched off during the upload"
        if why:
            left = take_back(bucket, pre, files, run, tmp)
            raise Fail(f"{why}: not staged, this run's uploaded objects {left_word(left)}")
    emit(staged="true", run=p["run"], built=p["built"], counties=",".join(p["counties"]))   # S92b: never the count
    print(f"names API: staged {len(p['counties'])} counties (not live until the flip)")   # S92: county counts only
    return p


# Round 4 (NS1c review): whether this run's flip wrote control. False = certainly not (refused, failed before the write,
# or the conditional write was refused); None = unknown (the write was tried and failed some other way); True = written.
# main() outputs switched=false only for False, so an unknown write never reads as "not switched" (names-served-alert
# holds on anything but false: fail closed).
FLIP_WROTE = {"v": False}


def flip(bucket, run_tag, built, counties, files=None, run=_run, pause=time.sleep, me=None):
    """Make the staged run the live one, then delete older runs. Raises Refused when a newer run / names-off owns control.
    files: the staged object count; None (main) reads it from the stage's marker object (S92b, MARK_RE).
    me (main): this workflow run's tag. S3CH: when control already serves run_tag live and its folder holds this run's
    _adopt- marker, this run adopted it (stage()): its place in the run order is the marker's tag, control is rewritten
    for the same run (this run's built: the Lambda's 8-day cutoff), nothing under run_tag's folder is ever deleted, and
    the cleanup removes every other run older than this one. A run_tag of another workflow run without that marker is
    refused (a newer run / names-off owns control) or fails; it never deletes anything."""
    body = control_bytes(True, run_tag, built, counties)
    pre = f"{NAMES}{run_tag}/"
    with tempfile.TemporaryDirectory() as tmp:
        denied = False
        try:
            ctl, etag = read_control(bucket, run, tmp)
        except Denied:
            ctl, etag, denied = None, None, True   # first publish (no control yet), or an IAM fault: If-None-Match decides
        serves = bool(ctl) and ctl.get("live") is True and ctl.get("run") == run_tag   # control serves this folder
        mine = run_tag
        if me and serves:
            own = [t for t in ctl.get("adopters") or []
                   if t.split("-")[0] == me.split("-")[0] and run_key(run_tag) < run_key(t) <= run_key(me)]
            mine = max(own, key=run_key) if own else run_tag
        adopted = mine != run_tag
        why = stand_down(ctl, mine)
        if me and not adopted and run_tag.split("-")[0] != me.split("-")[0]:
            # Another workflow run's folder that this run didn't adopt (or no longer the live one): nothing to switch
            # and nothing of this run's to delete.
            if stand_down(ctl, me):
                raise Refused(f"{stand_down(ctl, me)}; this run uploaded nothing")
            raise Fail("the adopted run is no longer the live one (or this run's adoption marker is gone): not "
                       "switched; re-run the latest run")
        if why:
            if serves:   # S3CH: the folder control serves (adopted by a newer run) is never deleted by a stand-down
                raise Refused(f"{why}; the live run's objects are left to it")
            left = delete_keys(bucket, list_keys(bucket, pre, run), run, tmp)
            if left:
                raise Fail(f"{why}; this run's staged objects {left_word(left)}")
            raise Refused(f"{why}; this run's staged objects removed")
        got = list_keys(bucket, pre, run)
        marks = [k for k in got if MARK_RE.fullmatch(k[len(pre):])]
        meta = [k for k in got if META_RE.fullmatch(k[len(pre):])]
        if files is None:
            if len(marks) != 1:
                raise Fail("the staged objects are missing or incomplete (no single stage marker; a names-off may have "
                           "deleted them)")
            files = int(MARK_RE.fullmatch(marks[0][len(pre):]).group(1))
        if len(got) - len(meta) != files or pre + "sections.json" not in got:
            raise Fail("the staged objects are missing or incomplete (a names-off may have deleted them)")
        f = Path(tmp) / "control.json"
        f.write_bytes(body)
        cond = ["--if-match", etag] if etag else ["--if-none-match", "*"]
        FLIP_WROTE["v"] = None   # from here the write may land even if the call fails
        r = run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", CONTROL, "--body", str(f),
                 "--content-type", "application/json", "--cache-control", "no-store", *cond])
        if r.returncode != 0:
            if code_of(r) in ("PreconditionFailed", "ConditionalRequestConflict"):
                FLIP_WROTE["v"] = False   # the condition refused the write: control unchanged
            if code_of(r) in ("PreconditionFailed", "ConditionalRequestConflict") and denied:
                left = delete_keys(bucket, list_keys(bucket, pre, run), run, tmp)
                raise Fail("control.json exists but couldn't be read (AccessDenied): an IAM fault (check the role's "
                           "s3:GetObject on control.json), or control was created meanwhile by a names-off or another "
                           f"run; not switched, this run's staged objects {left_word(left)}")
            if code_of(r) in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise Fail("control changed while publishing (a names-off or another run): not switched; re-run the latest run")
            raise Fail(f"couldn't write control ({code_of(r)})")
        FLIP_WROTE["v"] = True
        print(f"names API: live run switched ({len(counties)} counties)")   # S92: no object total
        emit(switched="true")   # from here on a failure is cleanup only: the switch itself landed (map-alert words)
        pause(FLIP_PAUSE)
        try:
            ctl2, _ = read_control(bucket, run, tmp)   # Denied here (it was just written) is an IAM fault: fails
        except Fail as e:
            raise Fail(f"SWITCHED, but control couldn't be re-read after the pause ({e}), so older runs weren't deleted "
                       f"(the bucket's 14-day expiry is the backstop)") from None
        if not ctl2 or ctl2.get("run") != run_tag or not ctl2.get("live"):
            print("names API: control changed after the switch (names-off or a newer run); older runs left to it")
            return
        try:
            # S3CH: an adopting run clears every run older than itself except the folder it adopted (the live one). That
            # folder's earlier adoption markers stay: each is the proof that a county marked by that run is served
            # from identical content (mapdata_s3.served_verdict); they go with the folder.
            old = [k for k in list_keys(bucket, NAMES, run) if older(k, mine) and not (adopted and k.startswith(pre))]
        except Fail as e:
            raise Fail(f"SWITCHED, but older runs couldn't be listed ({e}) and weren't deleted (the bucket's 14-day "
                       f"expiry is the backstop)") from None
        left = delete_keys(bucket, old, run, tmp)
        print(f"names API: older runs' objects {left_word(left)}")   # S92 / S93: no object count
        if left:
            raise Fail("SWITCHED, but some objects of older runs couldn't be deleted (the bucket's 14-day expiry is "
                       "the backstop)")


def older(key, run_tag):
    """A names/ key of a run older than run_tag, or one that isn't under any run folder (garbage)."""
    seg = key[len(NAMES):].split("/", 1)[0] if key.startswith(NAMES) else ""
    k = run_key(seg) if RUN_RE.fullmatch(seg) else None
    return k is None or k < run_key(run_tag)


def off_tag(bucket, run_tag, ctl, run):
    """The off control's run tag: the newest of this run, control's run and (control unreadable or missing) every run
    folder under names/, so run order never goes backwards."""
    tag = run_tag
    seen = [str(ctl.get("run")), str(order_of(ctl))] if ctl else []   # S3CH: an adopted control's newest adopter too
    if not ctl:
        try:
            keys = list_keys(bucket, NAMES, run)
            seen += [k[len(NAMES):].split("/", 1)[0] for k in keys]
            seen += [m.group(1) for m in (ADOPT_RE.fullmatch(k.rsplit("/", 1)[-1]) for k in keys) if m]
        except Fail:
            pass
    for cand in seen:
        if RUN_RE.fullmatch(cand) and run_key(cand) > run_key(tag):
            tag = cand
    return tag


def newer(key, run_tag):
    """A names/ key under a run folder newer than run_tag (S68: a served-check withdraw leaves a newer run's staging)."""
    seg = key[len(NAMES):].split("/", 1)[0] if key.startswith(NAMES) else ""
    return bool(RUN_RE.fullmatch(seg)) and run_key(seg) > run_key(run_tag)


def off(bucket, run_tag, run=_run, pause=time.sleep, keep_newer=False):
    """The kill switch: control off first (the Lambda answers off within ~30 s), then delete every names/ object. The
    off control carries the newer of this run and control's run, so run order never goes backwards (a late names-off
    must not let an older run flip live over a newer one). The write is conditional on the control it read (a flip in
    between makes it re-read and keep the newer tag); the last try is unconditional, so off always lands.
    keep_newer (the served-check withdraw, S68): objects under a run folder newer than run_tag stay (a newer run may be
    staging; it isn't served while control is off, and its own flip or served check decides), and control naming a newer
    run is left alone: every write is conditional (no unconditional last try), and a newer control read before or after
    a conflict returns "left" with nothing written or deleted."""
    def mine(keys):
        # S3CH: a folder holding a newer run's adoption marker is that newer run's names (control may serve it), so the
        # served-check withdraw keeps it like a newer run's staging, even when control itself couldn't be read.
        held = {k.rsplit("/", 1)[0] + "/" for k in keys
                if ADOPT_RE.fullmatch(k.rsplit("/", 1)[-1])
                and run_key(ADOPT_RE.fullmatch(k.rsplit("/", 1)[-1]).group(1)) > run_key(run_tag)}
        return [k for k in keys if not (keep_newer and (newer(k, run_tag) or k.startswith(tuple(held))))]
    with tempfile.TemporaryDirectory() as tmp:
        wrote = None
        for attempt in range(OFF_TRIES):
            try:
                ctl, etag = read_control(bucket, run, tmp)
            except Fail as e:
                ctl = etag = None   # unreadable: still switch off; the tag comes from the newest run folder (below)
                print(f"::warning::names API: control unreadable before the kill switch ({e}); using the newest run seen")
            if keep_newer and ctl and RUN_RE.fullmatch(str(order_of(ctl))) and run_key(order_of(ctl)) > run_key(run_tag):
                print("names API: control names a newer run: left to it (nothing switched off or deleted)")
                return "left"
            tag = off_tag(bucket, run_tag, ctl, run)
            f = Path(tmp) / "control.json"
            f.write_bytes(control_bytes(False, tag, now_z(), []))
            # Conditional (If-Match the control just read, or If-None-Match when there was none) so a flip landing in
            # between can't be overwritten with an older tag; the last try is unconditional: off always wins.
            last = attempt == OFF_TRIES - 1 and not keep_newer
            cond = [] if last else (["--if-match", etag] if etag else ["--if-none-match", "*"])
            r = run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", CONTROL, "--body", str(f),
                     "--content-type", "application/json", "--cache-control", "no-store", *cond])
            if r.returncode == 0:
                wrote = None
                print("names API: control switched off")
                break
            wrote = Fail(f"aws s3api put-object failed (exit {r.returncode}, {code_of(r)})")
            if code_of(r) not in ("PreconditionFailed", "ConditionalRequestConflict"):
                break
        if wrote is not None:   # still delete every names object below, then fail
            print(f"::error::names API: couldn't write control off ({wrote}); deleting the names objects anyway")
        left = "unknown"
        try:
            for i in range(OFF_PASSES):
                keys = mine(list_keys(bucket, NAMES, run))
                if not keys:
                    left = 0
                    break
                left = delete_keys(bucket, keys, run, tmp)
                if i < OFF_PASSES - 1:
                    pause(2)
            else:
                left = len(mine(list_keys(bucket, NAMES, run)))
        except Fail as e:
            if wrote is None:
                raise
            print(f"::error::names API: the deletes stopped too ({e})")
        print(f"names API: names objects {left_word(left)}")   # S92 / S93: no object count
        if wrote is not None:
            raise Fail(f"KILL SWITCH INCOMPLETE: control.json was not switched off ({wrote}); names objects: "
                       f"{left_word(left)}")
        if left:
            raise Fail("some names objects are still in the bucket after the kill switch (control is off, so the "
                       "Lambda serves none of them); re-run, or the owner deletes names/ by hand")


def main(argv=None, run=_run):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--stage", default="")
    g.add_argument("--flip", action="store_true")
    g.add_argument("--off", action="store_true")
    a = ap.parse_args(argv)
    bucket = os.environ.get("NAMES_BUCKET", "")
    FLIP_WROTE["v"] = False
    try:
        return _main(a, bucket, run)
    finally:
        # Round 4: a flip that certainly didn't write control (refused by a newer run / names-off, or failed before the
        # write) says so; names-served-alert closes the withdrawn issue only on this explicit false.
        if a.flip and FLIP_WROTE["v"] is False:
            emit(switched="false")


def _main(a, bucket, run):
    if not bucket:
        print("::error::NAMES_BUCKET must be set")
        return 1
    try:
        if a.off:
            off(bucket, this_run(), run=run)
        elif a.stage:
            stage(a.stage, bucket, run=run)
        else:
            counties = [c for c in os.environ.get("API_COUNTIES", "").split(",") if c]
            run_tag = os.environ.get("API_RUN", "")
            me = this_run()
            if not RUN_RE.fullmatch(run_tag) or run_key(run_tag) > run_key(me):   # S3CH: or an older run it adopted
                raise Fail("API_RUN must be this run's staged run")
            flip(bucket, run_tag, os.environ.get("API_BUILT", ""), counties, run=run, me=me)   # count: the stage marker
    except Refused as e:
        print(f"::warning::names API: not published: {e}")
        if a.stage:   # NS1b: the assemble step nresult reports names_stage=refused (never "nothing"), map-alert says so
            emit(refused="true")
        return 0
    except Fail as e:
        print(f"::error::names API: {e}")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:   # never print the message: it could quote a key
        print(f"::error::names API failed: {type(e).__name__}")
        sys.exit(1)
