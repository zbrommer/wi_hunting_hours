---
name: site-cutover
description: Move wishootinghours.com between hosts (GitHub Pages → S3 + CloudFront now; later Pages removal and going private) with a host-parity checklist, a smoke test on the new host, the DNS switch, verification and a timed rollback. Use when planning, testing, switching or rolling back hosting, or when removing the old host.
---

# Site cutover and rollback

Design: `store/company/eng/wi-aws-hosting.md` §5. Stack: `wi-site` (wi-hours-removals `site.yaml`). Deploys: `site.yml` (S3) and `pages.yml` (Pages) both run on every push until Pages is removed.

## Rules
- DNS edits, pipeline approvals, repo settings (Pages off) and secrets are **owner-only**. The chief sequences them; agents test and verify. Use the `dns-change` and `aws-pipeline` skills for those steps.
- **Held PRs** that must land at the switch (PR #24: privacy.html says CloudFront, `sw.js` `CACHE` wi-v5) are merged by the merger **right after** the DNS switch verifies, not before. Before the switch, the privacy text would be wrong for visitors still on Pages.
- Keep the old host serving identical files until the rollback window ends (7 days).

## 1. Host-parity checklist (do this before the design is "done")
Every miss on Dec 3 was something the old host did implicitly: www → `github.io` CAA (H1), the map data path on S3 (H4, found at the smoke test), extensionless `/privacy` (q12 H-a). For each row, write how the new host does it and the test that proves it.

| Old host behaviour | Test on the new host |
|---|---|
| Every file in `dist/`, including dot-folders (`.well-known/`) | byte compare each path vs the live site (`curl -s URL \| sha256sum`) |
| `/map/data/*` (map data, written by a separate job) | `manifest.json` 200 and every listed file's size + sha256 match; Range → 206 |
| Extensionless URLs (`/privacy` → privacy.html), `/dir` → `/dir/` | `/privacy` 200, `/map` 301 → `/map/` |
| Custom 404 page | `/nope` → 404 with our page |
| http → https, www → apex | `http://…` 301 keeps the path and query; `www` 301 to the apex |
| Content types (assetlinks `application/json`, webmanifest, pbf, pmtiles) | `curl -sI` each |
| Cache headers (HTML revalidates, `sw.js` no-cache) | `curl -sI` each |
| Certificate for apex + www, renewals | CAA of every CNAME target (`dns-change` §2) |
| Mail, Search Console TXT, DKIM untouched | `dns-change` §1 snapshot before = after |
| Anything that names the host (privacy.html "Hosting", CLAUDE.md, `docs/`, store listing text) | grep for "GitHub Pages" in `src/`, `CLAUDE.md`, `docs/`, `store/` |
| Analytics still counting | GoatCounter shows the visit (QA) |

## 2. Smoke test on the new host (before DNS)
QA, on `https://<DistributionDomain>/` (now `dlg8edefzrpf7.cloudfront.net`): the q12 list in `store/company/qa/2026-11-30-test-report.md`, plus §1, plus the CORS and Range checks in the design §2.4. Gate: every row passes, or a named exception the owner accepts.

## 3. Switch (owner, Dynadot), then verify
1. A day before: lower the TTLs (`dns-change` §2).
2. The owner replaces the apex A ×4 with ANAME → `<DistributionDomain>` and points www at it. Write down the save time.
3. Within 15 min: `dns-change` §4 checks. `curl -sI https://wishootinghours.com/` shows CloudFront. assetlinks returns 200 `application/json`. Then the Digital Asset Links API (read-only): `https://digitalassetlinks.googleapis.com/v1/statements:list?source.web.site=https://wishootinghours.com&relation=delegate_permission/common.handle_all_urls`.
4. Merger lands the held PR (#24). Watch `site.yml`. Then QA: the TWA opens with no browser bar, the iOS land map loads, the service worker moves to the new `CACHE`, and GoatCounter counts.
5. the chief adds "Pages removal: <date + 7 days>" to `store/company/ops/calendar.md`.

## 4. Rollback (any time in the 7 days)
- Trigger: the site, assetlinks or the map is broken on the new host and the fix isn't a quick push.
- Owner at Dynadot: put back the apex A ×4 `185.199.108.153`, `.109`, `.110`, `.111` and www (A ×4 or CNAME `zbrommer.github.io`), and remove the ANAME. About 5 min with TTL 300.
- If PR #24 already landed, Pages also serves the CloudFront privacy text. Engineering reverts that commit, or accepts it for a short rollback.
- GitHub may need the custom domain re-saved to re-issue its certificate. That's why the Pages custom domain stays configured until day 7.

## 5. After 7 stable days
The owner turns Pages off (Settings → Pages). Engineering removes the Pages deploy job, `pages: write` and `environment: github-pages`, and turns check.py's Pages rules into S3 rules. pages.yml also runs the weekly map + removals build (`upload` → map-data.yml, `map-alert`). Remove only its deploy job, never the weekly run: that would break the 10-business-day removal promise. Then the merger skill watches `site.yml` only.
