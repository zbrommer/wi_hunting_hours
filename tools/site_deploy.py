#!/usr/bin/env python3
"""Deploy dist/ to the wi-site S3 bucket behind CloudFront (card H2; design: store/company/eng/wi-aws-hosting.md §2, §4).

Run by .github/workflows/site.yml (job deploy) with the wi-site-deploy role already assumed:
    SITE_BUCKET=… SITE_DISTRIBUTION_ID=… python tools/site_deploy.py [--dist dist] [--dry-run]
Stdlib + the aws CLI (preinstalled on GitHub's Ubuntu runners).

1. reads s3://$SITE_BUCKET/state/site-deploy.json (path -> sha256 of the last deploy; missing = first deploy);
2. hashes dist/ (never map/data/, map/layers/ or map/wx/: the map, layers and wind jobs own those prefixes);
3. uploads only new or changed files to site/<path>, each with the Content-Type and Cache-Control from RULES (one table;
   a file no rule matches stops the deploy, nothing is guessed); pages last, so new assets are there first;
4. deletes files that were in the last deploy's state but are gone from dist/ (only paths it deployed itself, never
   map/data/; it never lists the bucket, so it can't remove anything it didn't put there);
5. creates one CloudFront invalidation for the changed / deleted paths (none when nothing changed);
6. writes the new state last (a failed run leaves the old state, so the next run redoes its uploads and invalidation);
7. logs counts and site paths only (never the bucket, distribution, account or AWS error text beyond its error code).

Comparing sha256 (not mtime) means a rebuild that changes nothing uploads nothing (CI checkouts always have new mtimes).
SECURITY_HEADERS / CSP are the exact header values the wi-site-headers response headers policy (wi-site stack, private
wi-hours-removals repo) must send; `python tools/site_deploy.py --print-headers` prints them. Keep both in sync.
"""
import argparse, fnmatch, hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "site/"                     # served prefix (CloudFront OriginPath /site)
STATE_KEY = "state/site-deploy.json"  # never served
# map data (pages.yml), map layers (layers.yml, LY1) and the wind file (an AWS job, WX1) have their own jobs and roles; the
# site deploy never puts or deletes under them
EXCLUDE = ("map/data/", "map/layers/", "map/wx/")

HTML_CC = "public, max-age=0, s-maxage=86400, must-revalidate"
# (glob on the dist-relative path, Content-Type, Cache-Control). First match wins. One table for every file the site
# deploys; tools/check.py checks every dist/ file has a rule and the critical ones (assetlinks, HTML, sw.js).
RULES = [
    ("sw.js", "text/javascript; charset=utf-8", "no-cache"),
    (".well-known/assetlinks.json", "application/json", "public, max-age=300"),  # TWA verification: exactly this type
    ("manifest.webmanifest", "application/manifest+json", "public, max-age=300"),
    ("robots.txt", "text/plain; charset=utf-8", "public, max-age=300"),
    ("sitemap.xml", "application/xml", "public, max-age=300"),
    ("zones/towns.json", "application/json", "public, max-age=300"),  # the town list of /zones/' search
    ("*.html", "text/html; charset=utf-8", HTML_CC),
    ("icons/*.png", "image/png", "public, max-age=86400"),
    ("map/vendor/*.js", "text/javascript; charset=utf-8", "public, max-age=86400"),
    ("map/vendor/*.css", "text/css; charset=utf-8", "public, max-age=86400"),
    ("map/vendor/*.pbf", "application/x-protobuf", "public, max-age=86400"),
    ("map/vendor/*.woff2", "font/woff2", "public, max-age=86400"),
    ("map/vendor/*.txt", "text/plain; charset=utf-8", "public, max-age=86400"),
]

# Response headers for every path (wi-site-headers; /map/data/* adds CORS in wi-mapdata-headers). The CSP is static, so
# it can't carry per-build inline-script hashes: inline scripts are allowed by 'unsafe-inline', while every script,
# style, font, fetch, beacon and image host is pinned to our own origin, Google Fonts and GoatCounter (the only third
# parties, web only). connect-src names the Google Fonts hosts because sw.js fetches fonts (a service worker's fetches
# follow sw.js's own CSP); font-src 'self' is the land map's own Barlow files (map/vendor/fonts/, MP1); img-src names GoatCounter for count.js's image fallback. frame-ancestors works only as a header.
CSP = ("default-src 'self'; "
       "script-src 'self' 'unsafe-inline' https://gc.zgo.at; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; "
       "img-src 'self' data: blob: https://wishootinghours.goatcounter.com; "
       "connect-src 'self' https://wishootinghours.com https://wishootinghours.goatcounter.com "
       "https://fonts.googleapis.com https://fonts.gstatic.com; "
       "worker-src 'self' blob:; child-src blob:; manifest-src 'self'; base-uri 'self'; form-action 'none'; "
       "frame-ancestors 'none'; object-src 'none'")
SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": CSP,
}
# The only third-party hosts the CSP may name (tools/check.py): Google Fonts and GoatCounter, both web only.
THIRD_PARTY = {"fonts.googleapis.com", "fonts.gstatic.com", "gc.zgo.at", "wishootinghours.goatcounter.com"}


class Fail(Exception):
    pass


def rule_for(path):
    """(Content-Type, Cache-Control) for a dist-relative path; Fail if no rule matches (never guess a type)."""
    for pat, ct, cc in RULES:
        if fnmatch.fnmatchcase(path, pat):  # fnmatch's * also matches "/", so *.html covers map/index.html
            return ct, cc
    raise Fail(f"no content-type rule for {path} (add it to RULES in tools/site_deploy.py)")


def excluded(path):
    return any(path.startswith(e) or path == e.rstrip("/") for e in EXCLUDE)


def local_files(dist):
    """{dist-relative path: sha256} for every file in dist/, except map/data/."""
    out = {}
    for f in sorted(Path(dist).rglob("*")):
        if f.is_file():
            p = f.relative_to(dist).as_posix()
            if not excluded(p):
                out[p] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def plan(local, state):
    """(uploads, deletes): new/changed paths (pages and sw.js last) and paths deployed before but gone now.
    map/data/ is never in either, even if an old state lists it."""
    up = [p for p, h in local.items() if not excluded(p) and state.get(p) != h]
    up.sort(key=lambda p: (p.endswith(".html"), p == "sw.js", p))
    gone = sorted(p for p in state if p not in local and not excluded(p))
    return up, gone


def invalidation_paths(paths):
    """CloudFront paths for the changed / deleted files: pages also under their directory URL; any change under icons/
    or map/vendor/ becomes one wildcard there (bounded count, and never a wildcard that covers /map/data/)."""
    out = set()
    for p in paths:
        if excluded(p):
            continue
        if p.startswith("icons/"):
            out.add("/icons/*")
        elif p.startswith("map/vendor/"):
            out.add("/map/vendor/*")
        else:
            out.add("/" + p)
            if p == "index.html" or p.endswith("/index.html"):
                out.add("/" + p[: -len("index.html")])
    return sorted(out)


def aws(args, run):
    """Run one aws CLI call; on failure raise with only the AWS error code (stderr can name the bucket or account)."""
    r = run(["aws", *args])
    if r.returncode != 0:
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        raise Fail(f"aws {args[0]} {args[1]} failed (exit {r.returncode}, {code.group(1) if code else 'no error code'})")
    return r


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def read_state(bucket, tmp, run):
    """The last deploy's {path: sha256}; {} on the first deploy (no state yet: everything is uploaded, nothing deleted)."""
    f = Path(tmp) / "state.json"
    r = run(["aws", "s3api", "get-object", "--bucket", bucket, "--key", STATE_KEY, str(f)])
    if r.returncode != 0:
        if re.search(r"NoSuchKey|Not Found|\(404\)|\(AccessDenied\)", r.stderr or ""):
            print("no deploy state yet: uploading every file, deleting none")
            return {}
        code = re.search(r"\(([A-Za-z]+)\)", r.stderr or "")
        raise Fail(f"couldn't read the deploy state ({code.group(1) if code else 'exit ' + str(r.returncode)})")
    s = json.loads(f.read_text(encoding="utf-8"))
    if s.get("version") != 1 or not isinstance(s.get("files"), dict):
        raise Fail("deploy state has an unexpected format")
    return s["files"]


def deploy(dist, bucket, dist_id, run=_run, dry=False):
    local = local_files(dist)
    for p in local:
        rule_for(p)  # every file has a type before anything is uploaded
    with tempfile.TemporaryDirectory() as tmp:
        state = {} if dry else read_state(bucket, tmp, run)
        up, gone = plan(local, state)
        print(f"site deploy: {len(local)} files, {len(up)} new or changed, {len(gone)} removed, "
              f"{len(local) - len(up)} unchanged{' (dry run)' if dry else ''}")
        for p in up:
            assert not excluded(p)
            ct, cc = rule_for(p)
            print(f"  put {p}  [{ct}; {cc}]")
            if not dry:
                aws(["s3api", "put-object", "--bucket", bucket, "--key", PREFIX + p, "--body", str(Path(dist) / p),
                     "--content-type", ct, "--cache-control", cc], run)
        for p in gone:
            assert not excluded(p)
            print(f"  delete {p}")
            if not dry:
                aws(["s3api", "delete-object", "--bucket", bucket, "--key", PREFIX + p], run)
        inv = invalidation_paths(up + gone)
        if inv:
            print(f"invalidating {len(inv)} path(s): {' '.join(inv)}")
            if not dry:
                ref = "site-{}-{}-{}".format(os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
                                             hashlib.sha256(json.dumps([up, gone]).encode()).hexdigest()[:12])
                batch = json.dumps({"Paths": {"Quantity": len(inv), "Items": inv}, "CallerReference": ref})
                aws(["cloudfront", "create-invalidation", "--distribution-id", dist_id, "--invalidation-batch", batch], run)
        else:
            print("nothing to invalidate")
        # State last: if an upload, delete or the invalidation failed, the next run sees the same changes and redoes them.
        if not dry and (up or gone or not state):
            f = Path(tmp) / "new-state.json"
            f.write_text(json.dumps({"version": 1, "files": local}, sort_keys=True, indent=0), encoding="utf-8")
            aws(["s3api", "put-object", "--bucket", bucket, "--key", STATE_KEY, "--body", str(f),
                 "--content-type", "application/json", "--cache-control", "no-store"], run)
    return up, gone, inv


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    ap.add_argument("--dry-run", action="store_true", help="plan against an empty state; no AWS calls")
    ap.add_argument("--print-headers", action="store_true", help="print the response headers the CloudFront policy sends")
    a = ap.parse_args(argv)
    if a.print_headers:
        for k, v in SECURITY_HEADERS.items():
            print(f"{k}: {v}")
        return 0
    bucket, dist_id = os.environ.get("SITE_BUCKET", ""), os.environ.get("SITE_DISTRIBUTION_ID", "")
    if not a.dry_run and not (bucket and dist_id):
        print("::error::SITE_BUCKET and SITE_DISTRIBUTION_ID must be set")
        return 1
    try:
        deploy(a.dist, bucket, dist_id, dry=a.dry_run)
    except Fail as e:
        print(f"::error::site deploy stopped: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
