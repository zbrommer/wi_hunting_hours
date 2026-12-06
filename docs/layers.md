# Map layers: imagery and terrain (`layers.yml`)

Read this when you touch `.github/workflows/layers.yml`, `tools/layers_s3.py`, or the `/map/layers/` files and their `index.json`. (Map data under `/map/data/`: `docs/map-data.md`; the site deploy: `docs/site-deploy.md`.)

The land map's Topo / Satellite / Hybrid styles (card IN23) read public-domain layers we host ourselves: USGS 3DEP elevation (Topo: client hillshade + contours) and USDA NAIP 2024 aerial photos. They live under their own S3 prefix `site/map/layers/` (served as `https://wishootinghours.com/map/layers/`), built and published by their own manual workflow with their own role. Third parties (Planetary Computer, USGS) are contacted only at build time in CI, never from the page.

## Status (LY1)

LY1 is the skeleton: the workflow, the publish / off tool, the index contract and the checks. Every build is a **stub**: one tiny, valid PMTiles v3 archive (one z0 PNG tile: Terrarium sea level for `dem`, flat gray for `naip`) marked `"stub": true`. The real recipes land in LY3 (DEM) and LY5 (NAIP); the page reads the index from LY4.

## Workflow `layers.yml` ("Map layers")

- Trigger: `workflow_dispatch` only (no push, schedule or call). Inputs `what` (`dem` | `naip` | `off`, written quoted: a bare `off` is the YAML 1.1 boolean false, and GitHub then refused `-f what=off` with HTTP 422; `check_dispatch_quotes`) and `area` (`test`, `pilot`, `north`, `all` or a list; `a-z 0-9 , / -`, max 64; checked by `layers_s3.py`). Inputs reach scripts only through `env:` (`WHAT`, `AREA`).
- Pins in the workflow `env:`: `DEM_SET` (LY3: 3DEP product ids + publication dates), `NAIP_SET` (LY5: sha256 of the sorted STAC item ids), `GDAL_IMAGE` (LY3: by digest), `PMTILES_VERSION` / `PMTILES_SHA256` (same as map-data). An empty set pin means "not pinned yet" and the build makes a stub; a non-empty one makes the LY1 build stop (the real build isn't there yet).
- Concurrency: group `layers` for `dem` / `naip` (never shared with `pages.yml` or `site.yml`; nothing else waits for this workflow), and `layers-off` for `what=off`, so a later dem / naip dispatch can never replace a pending off (GitHub keeps one pending run per group). **Confirm every off run**: `gh run watch <id> --exit-status` must be green; if a publish finished after it (they can overlap), run off again.
- Job `build` (`if: what != off`, 15 min, `contents: read`, no secrets, no AWS): `layers_s3.py --build` into `$RUNNER_TEMP/layer`, uploaded as artifact `layer` (public data, 1 day).
- Job `publish` (15 min, `contents: read` + `id-token: write`, no `environment:`): runs after a successful build, or alone for `what=off`. Fails closed: the secrets gate is red unless `LAYERS_ROLE_ARN`, `SITE_BUCKET` and `SITE_DISTRIBUTION_ID` are set; it assumes `wi-site-layers` (`mask-aws-account-id`, no `continue-on-error`) and the publish step is red without credentials. Then `layers_s3.py --publish --kind $WHAT` or `--off`.
- Any SAS token (NAIP, LY5) goes through `layers_s3.mask()` (`::add-mask::`) before anything can print it; check.py requires a mask in any `run:` that handles a token.

Role `wi-site-layers` (LY0, wi-hours-removals `site.yaml`, owner-deployed): trusts GitHub OIDC for `main` with `job_workflow_ref` = this repo's `.github/workflows/layers.yml@refs/heads/main`; `s3:Get/Put/DeleteObject` on `site/map/layers/*`, `ListBucket` only with `s3:prefix` `site/map/layers/*`, one CloudFront invalidation right. Because of that prefix condition, S3 answers HeadObject / GetObject on a **missing** key with 403 AccessDenied, not 404 (S82): `layers_s3.py` decides existence and size only from `list-objects-v2 --prefix <exact key>` (exact key match), reads a key only once it is listed, and treats any failure then as fatal. AccessDenied never means missing. Nothing on `site/map/data/`, `build/`, names or removals buckets. Only `layers.yml` uses `LAYERS_ROLE_ARN` (check.py).

## `tools/layers_s3.py`

- `--build --kind dem|naip --area A --out DIR`: writes the archive(s) under `DIR/<set>/` and `DIR/layer.json` (v1: `kind`, `area`, `stub`, `built`, `entry` = the index entry, `files` = name / size / sha256 of each archive).
- `--publish --kind K --dir DIR [--dry-run]`, fail closed in this order: `layer.json` parses and is a v1 build of kind K; its entry passes the index schema (below); every archive name is `<set>/<name>-<sha12>.pmtiles` inside the entry's own set folder; the folder holds exactly the listed files; each file's size + sha256 match `layer.json`, the entry and its name's hash; each is a PMTiles v3 archive. Then each archive is uploaded with `application/octet-stream`, `public, max-age=31536000, immutable`, `--checksum-sha256` (S3 rejects bytes that don't match) and metadata `sha256=<hex>`. A key already listed is skipped only if its size and its `sha256` metadata (head-object) match; otherwise the run stops (names are content hashes, never overwritten; an unreadable head answer is its own Fail). The live `index.json` is read only if listed (not listed = new index; listed but unreadable, or not a valid v1 index = stop: "fix it or run what=off", so the other kind's entry is never dropped). Every file a carried entry (the other kind) names must still be listed, or the run stops. Then this kind's entry is replaced and the index written as `index-<sha12>.json` (immutable, the rollback copy) and then `index.json` (`no-cache`) last; one invalidation of `/map/layers/index.json`. A failed invalidation is red and says the new index is already in S3 (re-run to invalidate).
- `--off [--dry-run]`: the kill switch. Deletes `index.json` (the page then shows only "Map") and invalidates it (a failed invalidation is red and says the delete is already done). Archives and `index-<sha12>.json` copies stay, so a rollback is re-putting a copy (a later card adds `rollback`). Deleting a missing index succeeds.
- Logs: counts, `/map/layers/` paths and AWS error codes only (never the bucket, distribution or account). AWS calls are retried 3 times (not AccessDenied / not-found); an aws CLI that can't run, a malformed archive or a local file error is a one-line `::error::`, never a traceback.
- For LY3 / LY5: size the put timeout to the file and use multipart uploads for big archives (a single PUT is capped at 5 GB).

## `index.json` (v1)

```json
{"v":1,"built":"2026-12-10T00:00:00Z",
 "dem":{"set":"dem-<12hex>","credit":"Elevation: USGS 3DEP","encoding":"terrarium","tile":512,"min":5,"max":12,
        "file":"dem-<12hex>/dem-<12hex>.pmtiles","size":0,"sha256":"…","packs":{},"area":"all"},
 "naip":{"set":"naip2024-<12hex>","credit":"Imagery: USDA NAIP 2024","min":5,"max":16,
         "low":{"file":"…","size":0,"sha256":"…","max":13},"chunk_z":9,"chunks":{},"packs":{},"area":"pilot"}}
```

Keys allowed: `v`, `built`, `dem`, `naip`, `contours`. Entries are allowlisted (S83, `check_entry`): exactly the keys above per kind, ints for zooms / sizes / `tile` (256 or 512), `encoding` `terrarium`, `stub` a bool, `area` like the input, `credit` exactly `CREDIT[kind]` ("Elevation: USGS 3DEP" / "Imagery: USDA NAIP 2024"), file references exactly `{file, size, sha256}` (+ `max` for NAIP low / chunks / packs) with the name's hash = the sha256's first 12, chunk keys `<chunk_z>/<x>/<y>`, pack keys 3-digit FIPS. `contours` is `{unit: "ft", thresholds: {zoom: [minor, major]}}`. A missing or null kind hides that style. A **stub** entry (`"stub": true`, set `<kind>-stub-<12hex>`) is test data: the page (LY4+) must treat it as missing. No index, or one the page can't parse, means only "Map" (fail soft).

Cache: archives and `index-<sha12>.json` immutable; `index.json` `no-cache` and invalidated on every publish / off. CloudFront serves `/map/layers/*` with its own cache behavior (LY0).

## Isolation

- The site deploy never puts, deletes or invalidates under `map/layers/` (`tools/site_deploy.py` `EXCLUDE`), and `dist/map/layers/` is gitignored (built in CI only, never committed).
- `mapdata_s3.py` only works under `site/map/data/`; the layers role can't reach it, and `layers_s3.py` only names keys under `site/map/layers/`.
- The layers hold no owner data: the names kill switch doesn't need to touch them.

## Running it

- First test publish (after merge, anyone with workflow rights): `gh workflow run layers.yml -f what=dem -f area=test`, then `gh run list --workflow layers.yml -L1` and `gh run watch <id> --exit-status`. Expect `archives: 1 uploaded`, `index: /map/layers/index.json now lists dem`, `invalidated 1 path(s)`. Read it back: `curl -s https://wishootinghours.com/map/layers/index.json` (once LY0's `/map/layers/*` behavior is live).
- Clean up: `gh workflow run layers.yml -f what=off`, then confirm that run is green (deletes the index; the stub archive stays, a few KB).
- Locally: `python tools/layers_s3.py --build --kind dem --area test --out <empty dir>`, then `--publish --kind dem --dir <dir> --dry-run` and `--off --dry-run` (no AWS calls).

## Checks (`check_s77`)

layers.yml: `workflow_dispatch` only; jobs `build` (`if: what != off`) + `publish` (`needs: build`, runs after a good build or alone for off); both checkouts `persist-credentials: false`; `id-token` only on `publish`, no other write right; no `environment:`; no `${{ }}` in `run:` and inputs through `env:`; the build has no secrets / AWS; publish fails closed (secrets gate red, no `continue-on-error`, no creds = red); publishes only through `layers_s3.py`; concurrency groups `layers` / `layers-off` (off never replaced by a later dispatch); a `run:` handling a token masks it. Only layers.yml uses `LAYERS_ROLE_ARN` / `layers_s3`. `site_deploy.EXCLUDE` has `map/layers/`; `.gitignore` has `dist/map/layers/` and nothing there is tracked; CLAUDE.md's id-token list names `layers.yml` `publish`. On a fake aws CLI that answers like the role (missing keys: head 403, get AccessDenied; list-objects-v2): the stub is a valid one-tile PMTiles (Terrarium 0 m); bad area / pinned set / unknown kind / non-empty folder refused; publish into an empty prefix and after off (existence only from the listing, exact key), publish order (archive with sha256, `index-<sha12>.json`, `index.json` last, one invalidation), the other kind kept, same size + sha256 skip, other size / other sha256 / unreadable head stop, a failed listing or unreadable listed index stops, an invalid live index stops (says what=off), a carried entry with missing archives stops, a failed invalidation is red and says the change is in S3, an aws CLI that can't run is a Fail, `pmtiles_info` never raises a raw error, the S83 entry allowlist and contours, an invalid live index (unknown top-level key, a naip chunk with a bad name) stops, naip chunks as a list is a Fail, retries (2 SlowDown then success publishes; 3 failures = AwsFail and no index; AccessDenied / NoSuchKey not retried; `PAUSE` swapped for a no-op), a two-archive build puts both archives before `index-<sha12>.json`, `index.json` last, then the invalidation, tampered folders refused with no AWS call (sha256, extra / missing file, wrong kind, file outside its set, bad area, entry size, bad `layer.json`, not PMTiles); off deletes only the index; dry runs make no call; only `site/map/layers/` keys; no bucket / distribution in the log; the secrets gate script (bash).
