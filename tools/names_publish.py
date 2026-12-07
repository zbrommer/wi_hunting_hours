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
Logs: counts only. Never a bucket, account, key, tile, parcel ID, name, county list or AWS error text beyond its code.
"""
import argparse, datetime as dt, json, os, re, subprocess, sys, tempfile, time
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
    return ctl, etag


def stand_down(ctl, run):
    """Why this run may not go live over the current control (None = it may): a newer run's control, or a names-off of
    this run or a newer one. Malformed control (no run) is overwritten only by a flip that saw it (If-Match)."""
    if not ctl:
        return None
    k, mine = run_key(ctl.get("run")), run_key(run)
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
        pre = f"{NAMES}{p['run']}/"
        r = run(["aws", "s3", "cp", str(Path(d) / p["run"]), f"s3://{bucket}/{pre}", "--recursive", "--only-show-errors",
                 "--no-progress", "--content-type", "application/json", "--cache-control", "no-store"])
        mark = f"_staged-{len(files)}"   # S92b: the flip's object count, kept in the bucket (see MARK_RE)
        if r.returncode == 0:
            mf = Path(tmp) / "mark"
            mf.write_bytes(b"")
            r = run(["aws", "s3api", "put-object", "--bucket", bucket, "--key", pre + mark, "--body", str(mf),
                     "--cache-control", "no-store"])
        files = sorted(files + [mark])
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


def flip(bucket, run_tag, built, counties, files=None, run=_run, pause=time.sleep):
    """Make the staged run the live one, then delete older runs. Raises Refused when a newer run / names-off owns control.
    files: the staged object count; None (main) reads it from the stage's marker object (S92b, MARK_RE)."""
    body = control_bytes(True, run_tag, built, counties)
    pre = f"{NAMES}{run_tag}/"
    with tempfile.TemporaryDirectory() as tmp:
        denied = False
        try:
            ctl, etag = read_control(bucket, run, tmp)
        except Denied:
            ctl, etag, denied = None, None, True   # first publish (no control yet), or an IAM fault: If-None-Match decides
        why = stand_down(ctl, run_tag)
        if why:
            left = delete_keys(bucket, list_keys(bucket, pre, run), run, tmp)
            if left:
                raise Fail(f"{why}; this run's staged objects {left_word(left)}")
            raise Refused(f"{why}; this run's staged objects removed")
        got = list_keys(bucket, pre, run)
        marks = [k for k in got if MARK_RE.fullmatch(k[len(pre):])]
        if files is None:
            if len(marks) != 1:
                raise Fail("the staged objects are missing or incomplete (no single stage marker; a names-off may have "
                           "deleted them)")
            files = int(MARK_RE.fullmatch(marks[0][len(pre):]).group(1))
        if len(got) - len(marks) != files or pre + "sections.json" not in got:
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
            old = [k for k in list_keys(bucket, NAMES, run) if older(k, run_tag)]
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
    seen = [str(ctl.get("run"))] if ctl else []
    if not ctl:
        try:
            seen += [k[len(NAMES):].split("/", 1)[0] for k in list_keys(bucket, NAMES, run)]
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
        return [k for k in keys if not (keep_newer and newer(k, run_tag))]
    with tempfile.TemporaryDirectory() as tmp:
        wrote = None
        for attempt in range(OFF_TRIES):
            try:
                ctl, etag = read_control(bucket, run, tmp)
            except Fail as e:
                ctl = etag = None   # unreadable: still switch off; the tag comes from the newest run folder (below)
                print(f"::warning::names API: control unreadable before the kill switch ({e}); using the newest run seen")
            if keep_newer and ctl and RUN_RE.fullmatch(str(ctl.get("run"))) and run_key(ctl["run"]) > run_key(run_tag):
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
            if run_key(run_tag) is None or run_tag.split("-")[0] != this_run().split("-")[0]:
                raise Fail("API_RUN must be this run's staged run")
            flip(bucket, run_tag, os.environ.get("API_BUILT", ""), counties, run=run)   # count: the stage marker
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
