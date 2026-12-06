# Map layers: imagery and terrain (`layers.yml`)

Read this when you touch `.github/workflows/layers.yml`, `tools/layers_s3.py`, or the `/map/layers/` files and their `index.json`. (Map data under `/map/data/`: `docs/map-data.md`; the site deploy: `docs/site-deploy.md`.)

The land map's Topo / Satellite / Hybrid styles (card IN23) read public-domain layers we host ourselves: USGS 3DEP elevation (Topo: client hillshade + contours) and USDA NAIP 2024 aerial photos. They live under their own S3 prefix `site/map/layers/` (served as `https://wishootinghours.com/map/layers/`), built and published by their own manual workflow with their own role. Third parties (Planetary Computer, USGS) are contacted only at build time in CI, never from the page.

## Status (LY1)

LY1 is the skeleton: the workflow, the publish / off tool, the index contract and the checks. Every build is a **stub**: one tiny, valid PMTiles v3 archive (one z0 PNG tile: Terrarium sea level for `dem`, flat gray for `naip`) marked `"stub": true`. The real recipes land in LY3 (DEM) and LY5 (NAIP); the page reads the index from LY4.

## Workflow `layers.yml` ("Map layers")

- Trigger: `workflow_dispatch` only (no push, schedule or call). Inputs `what` (`dem` | `naip` | `off`) and `area` (`test`, `pilot`, `north`, `all` or a list; `a-z 0-9 , / -`, max 64; checked by `layers_s3.py`). Inputs reach scripts only through `env:` (`WHAT`, `AREA`).
- Pins in the workflow `env:`: `DEM_SET` (LY3: 3DEP product ids + publication dates), `NAIP_SET` (LY5: sha256 of the sorted STAC item ids), `GDAL_IMAGE` (LY3: by digest), `PMTILES_VERSION` / `PMTILES_SHA256` (same as map-data). An empty set pin means "not pinned yet" and the build makes a stub; a non-empty one makes the LY1 build stop (the real build isn't there yet).
- `concurrency: layers` (never shared with `pages.yml` or `site.yml`; nothing else waits for this workflow).
- Job `build` (`if: what != off`, 15 min, `contents: read`, no secrets, no AWS): `layers_s3.py --build` into `$RUNNER_TEMP/layer`, uploaded as artifact `layer` (public data, 1 day).
- Job `publish` (15 min, `contents: read` + `id-token: write`, no `environment:`): runs after a successful build, or alone for `what=off`. Fails closed: the secrets gate is red unless `LAYERS_ROLE_ARN`, `SITE_BUCKET` and `SITE_DISTRIBUTION_ID` are set; it assumes `wi-site-layers` (`mask-aws-account-id`, no `continue-on-error`) and the publish step is red without credentials. Then `layers_s3.py --publish --kind $WHAT` or `--off`.
- Any SAS token (NAIP, LY5) goes through `layers_s3.mask()` (`::add-mask::`) before anything can print it; check.py requires a mask in any `run:` that handles a token.

Role `wi-site-layers` (LY0, wi-hours-removals `site.yaml`, owner-deployed): trusts GitHub OIDC for `main` with `job_workflow_ref` = this repo's `.github/workflows/layers.yml@refs/heads/main`; `s3:Get/Put/DeleteObject` on `site/map/layers/*`, `ListBucket` on that prefix, one CloudFront invalidation right. Nothing on `site/map/data/`, `build/`, names or removals buckets. Only `layers.yml` uses `LAYERS_ROLE_ARN` (check.py).

## `tools/layers_s3.py`

- `--build --kind dem|naip --area A --out DIR`: writes the archive(s) under `DIR/<set>/` and `DIR/layer.json` (v1: `kind`, `area`, `stub`, `built`, `entry` = the index entry, `files` = name / size / sha256 of each archive).
- `--publish --kind K --dir DIR [--dry-run]`, fail closed in this order: `layer.json` parses and is a v1 build of kind K; every archive name is `<set>/<name>-<sha12>.pmtiles` inside the entry's own set folder; the folder holds exactly the listed files; each file's size + sha256 match `layer.json`, the entry and its name's hash; each is a PMTiles v3 archive. Then each archive is uploaded with `application/octet-stream`, `public, max-age=31536000, immutable` (a key already there with the same size is skipped; another size stops the run: names are content hashes, never overwritten). The live `index.json` is read (missing = new index; unreadable for another reason = stop, so the other kind's entry is never dropped; not a valid v1 index = warning + new index), the kind's entry replaced, and written as `index-<sha12>.json` (immutable, the rollback copy) and then `index.json` (`no-cache`) last; one invalidation of `/map/layers/index.json`.
- `--off [--dry-run]`: the kill switch. Deletes `index.json` (the page then shows only "Map") and invalidates it. Archives and `index-<sha12>.json` copies stay, so a rollback is re-putting a copy (a later card adds `rollback`). Deleting a missing index succeeds.
- Logs: counts, `/map/layers/` paths and AWS error codes only (never the bucket, distribution or account). AWS calls are retried 3 times (not AccessDenied / not-found).

## `index.json` (v1)

```json
{"v":1,"built":"2026-12-10T00:00:00Z",
 "dem":{"set":"dem-<12hex>","credit":"Elevation: USGS 3DEP","encoding":"terrarium","tile":512,"min":5,"max":12,
        "file":"dem-<12hex>/dem-<12hex>.pmtiles","size":0,"sha256":"…","packs":{},"area":"all"},
 "naip":{"set":"naip2024-<12hex>","credit":"Imagery: USDA NAIP 2024","min":5,"max":16,
         "low":{"file":"…","size":0,"sha256":"…","max":13},"chunk_z":9,"chunks":{},"packs":{},"area":"pilot"}}
```

Keys allowed: `v`, `built`, `dem`, `naip`, `contours`. A missing or null kind hides that style. A **stub** entry (`"stub": true`, set `<kind>-stub-<12hex>`) is test data: the page (LY4+) must treat it as missing. No index, or one the page can't parse, means only "Map" (fail soft).

Cache: archives and `index-<sha12>.json` immutable; `index.json` `no-cache` and invalidated on every publish / off. CloudFront serves `/map/layers/*` with its own cache behavior (LY0).

## Isolation

- The site deploy never puts, deletes or invalidates under `map/layers/` (`tools/site_deploy.py` `EXCLUDE`), and `dist/map/layers/` is gitignored (built in CI only, never committed).
- `mapdata_s3.py` only works under `site/map/data/`; the layers role can't reach it, and `layers_s3.py` only names keys under `site/map/layers/`.
- The layers hold no owner data: the names kill switch doesn't need to touch them.

## Running it

- First test publish (after merge, anyone with workflow rights): `gh workflow run layers.yml -f what=dem -f area=test`, then `gh run list --workflow layers.yml -L1` and `gh run watch <id> --exit-status`. Expect `archives: 1 uploaded`, `index: /map/layers/index.json now lists dem`, `invalidated 1 path(s)`. Read it back: `curl -s https://wishootinghours.com/map/layers/index.json` (once LY0's `/map/layers/*` behavior is live).
- Clean up: `gh workflow run layers.yml -f what=off` (deletes the index; the stub archive stays, a few KB).
- Locally: `python tools/layers_s3.py --build --kind dem --area test --out <empty dir>`, then `--publish --kind dem --dir <dir> --dry-run` and `--off --dry-run` (no AWS calls).

## Checks (`check_s77`)

layers.yml: `workflow_dispatch` only; jobs `build` + `publish`; `id-token` only on `publish`, no other write right; no `environment:`; no `${{ }}` in `run:` and inputs through `env:`; the build has no secrets / AWS; publish fails closed (secrets gate red, no `continue-on-error`, no creds = red); publishes only through `layers_s3.py`; concurrency group `layers`; a `run:` handling a token masks it. Only layers.yml uses `LAYERS_ROLE_ARN` / `layers_s3`. `site_deploy.EXCLUDE` has `map/layers/`; `.gitignore` has `dist/map/layers/` and nothing there is tracked; CLAUDE.md's id-token list names `layers.yml` `publish`. On a fake aws CLI: the stub is a valid one-tile PMTiles (Terrarium 0 m); bad area / pinned set / unknown kind / non-empty folder refused; publish order (archive, `index-<sha12>.json`, `index.json` last, one invalidation), the other kind kept, same-size skip, other-size stop, unreadable live index stops, invalid live index replaced with a warning, tampered folders refused with no AWS call (sha256, extra / missing file, wrong kind, file outside its set, bad area, entry size, bad `layer.json`, not PMTiles); off deletes only the index; dry runs make no call; only `site/map/layers/` keys; no bucket / distribution in the log; the secrets gate script (bash).
