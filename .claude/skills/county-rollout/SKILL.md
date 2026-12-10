---
name: county-rollout
description: Add Wisconsin counties to the land map (data/map-counties.json "counties" → "build" → "names") through readiness, tiles, QA and names gates, with the names dry run and the kill switch as the safety net. Use when planning or running a statewide phase, adding any county to the map build, or turning on owner names for a county.
---

# County rollout

Design: `store/company/eng/wi-map-statewide.md` §4 (phases: pilot 7, Northern 30, statewide 72). Config: `data/map-counties.json`. `counties` is the phase list, `build` the counties the live build makes, and `names` (`NAMES_COUNTIES`) the counties whose owner names may be published. `NAMES_LIVE` (repo variable) stays the global kill switch.

## Rules
- Two steps per county, never one: **tiles first** (`build`), **names later** (`names`), in separate commits and separate deploys.
- Owner names never appear in notes, cards, logs or reports. Use counts and patterns only ("7 rows read 'OWNER UNKNOWN'").
- A whole phase needs the owner's go-ahead. Single counties inside an approved phase need only these gates.
- Batch counties per phase: up to ~30 per PR (owner Dec 5: statewide as fast as possible; per-county caches make cold runs cheap; plan in store/company/arch/2026-12-05-statewide-fast.md), never all 72 in one jump. A batch that fails a gate drops that county, not the batch. A whole-phase go-ahead was given Dec 5 for all 72 counties (tiles; names via the names API only).

## Gate 1: readiness (Engineering or the chief; earlier county notes are in `store/company/mapdata/`)
For each county, a row in `store/company/mapdata/counties.md`:
- parcel count vs the SCO release; share of blank / redacted owners; any new whole-value redaction word (it must read "Private": add it to `map_data.py` first, Engineering);
- duplicate STATEIDs, placeholder IDs (`<fips>` + letters), AUXCLASS coverage;
- DNR / county forest / federal coverage, closed-area layer present;
- expected tile sizes (design §3 table).
Verdict per county: `go` or `fix first: <what>`.

## Gate 2: tiles (Engineering, then the merger)
1. Add the FIPS codes to `build` (and to `counties` if new). `python build.py && python tools/check.py`, then a PR.
2. After the merge: watch the map build in pages.yml / map-data.yml. The log must show `map data status: ok`, `land merge:` and `county clip:` lines for each new county, and the `parcel_count()` probe passing. A `restored` / `none` status means the county didn't ship: read the log.
3. Note bytes per county from the manifest (`/map/data/manifest.json`) (CloudFront transfer budget 800 GB).

## Gate 3: QA spot check (tiles)
Per county, on the live `/map/`:
- 3 taps: a DNR parcel, a private parcel and a county-forest or federal parcel (where present); then a tap 200 m across each new county line;
- the county picker lists it; Save offline works; night mode;
- nothing reads "public" on private land.
Write it in the QA report with coordinates only.

## Gate 4: names (reviewer + Engineering)
1. `reviewer` (`review-gate` skill, sensitive): the county's redaction words are handled; the disclosure and removal wording still hold; the removals service parses this county name (wi-hours-removals guard and county list).
2. Names dry run **on main**, after Gate 2: `gh workflow run pages.yml -f names_dry_run=true`, then `gh run watch <id> --exit-status`. It covers every county in `build`, whether or not it's in `names`. The removal list can only be read from main (the OIDC role trusts `refs/heads/main` only), so a branch run fails closed. Each county's line must say pass, and the job prints `names_dry_run=pass`. Record only what the log prints: each county's pass/fail word (`names dry run by county: …`), whether it's on the thin-roll line (`names dry run: thin raw roll (…): …`, S92c: the public roll names no parcel or under 50% of its parcel IDs; removal-free, from the roll alone), and the totals for list entries, pending decoy sets and duplicate IDs. A county on the thin-roll line doesn't go to step 3 until map-data has looked at its V12 owner fields (a blanked or renamed field would make nearly every parcel read Private). Named, Private and byte totals are not printed on purpose (S92: they could reveal a county's removal count); never ask for them back.
3. Add the FIPS code to `names`, PR, merge. On the live build, check: `names file: published`, the county's `own` file present, labels at z13+, and no `::warning::names health` naming its FIPS (map-alert reports `names_thin`).
4. QA: one named private parcel shows a name plus "Request name removal"; one redacted parcel reads "Private" with the link; a public-class parcel shows the public owner.

## Stop / roll back
- Names problem in one county: remove it from `names` and deploy (its names file disappears in that build).
- Names problem anywhere, or unsure: the **kill switch** (owner): `gh variable set NAMES_LIVE --body false`, then `gh workflow run pages.yml`. Every client shows "Private" on next open.
- Tile problem: remove the county from `build`. The county falls back to "No land data for <County> County yet".

## Report
A table per county: `fips | name | gate 1 | gate 2 (run id, bytes) | gate 3 | gate 4 (dry-run run id, pass/fail, thin roll y/n, counts) | status`.
