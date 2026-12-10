# WI Shooting Hours

A single-page, mobile-first lookup of legal shooting hours for Wisconsin deer, bear, small game and fall turkey, plus waterfowl and spring turkey.
The DNR publishes these as tiny PDF charts that are hard to read; this page makes them easy to read. Goal: host it publicly for other hunters.

This file is the index: what each part of the repo is, the rules every change keeps, and where the detail lives. The detail is in `docs/`. Before changing an area, read its doc; when you change behaviour, update that doc in the same branch (and this file only if a rule or the map below changes).

## Docs: read the one that matches your change

| Doc | Read it when you… |
|---|---|
| `docs/data-and-build.md` | change `build.py`, the DNR PDFs, `season-dates.json`, the estimated years (`SUN_FIT`), the town list, area line, outline or county outlines, or hit a chart-parsing quirk |
| `docs/home-page.md` | change `src/template.html`, `shared.js`, `seo.json`, `privacy.html`, `sw.js`, the manifest / icons, 404 / robots / sitemap, the `wiApp` app-privacy gate, or any home-page feature (top bar, Notify, spot panel, times card, install banner, footer) |
| `docs/mini-map.md` | change the home page's inline SVG map (`#mapsvg`): taps, zoom, gestures, keys, labels |
| `docs/site-deploy.md` | touch `site.yml`, `tools/site_deploy.py`, cache / content-type rules, CSP / security headers, CloudFront, S3, DNS or `assetlinks.json` |
| `docs/ios-app.md` | touch `app/`, `ios.yml`, `widget-preview.yml`, the widget, the Live Activity, or the template's `NATIVE` / `liveSync` code |
| `docs/map-data.md` | touch `tools/map_data.py`, `tools/mapdata_s3.py`, `map-data.yml`, `data/map-counties.json`, the removal list, names files, kill switch, restores, manifest, or add a county |
| `docs/land-map.md` | change `src/map.html`: loading, streaming, Save, style and layers, the tap panel and land cards, tribal land, the removal link |
| `docs/ownership.md` | change ownership lines, public-land merging, label points / grid, `own-*.pmtiles`, or the page's property lines, highlight and owner labels |
| `docs/names-api.md` | touch the names API: shards, `tools/names_publish.py` (stage / flip / off), its alerts, the manifest `names_api` switch, or the page's `napi*` / saved-area code |
| `docs/workflows.md` | change `pages.yml` (the "Map data" workflow): the push gate, jobs, S3 publish report, `map-alert`, re-runs |
| `docs/layers.md` | touch `layers.yml`, `tools/layers_s3.py`, `tools/layers_dem.py` + `data/layers-dem.json` (LY3 DEM build + source pin), `tools/contour_spike/` (LY2 contour harness) or the `/map/layers/` imagery / terrain files and their `index.json` |
| `docs/checks.md` | add or change a `tools/check.py` check, or need to know what a failing check covers |

## Repo map

- `data/`: the DNR 2026 Northern / Southern Area PDFs (source of truth): `{year}-{northern|southern}-shooting-hours.pdf` (deer, bear, small game, fall turkey) and `{year}-{northern|southern}-waterfowl-shooting-hours.pdf` (waterfowl, spring turkey); `season-dates.json` (openers); geometry (`area-line.json`, `wi-outline.json`, `wi-counties.json`, `wi-tribal.json`); `map-counties.json` (land map counties); `layers-dem.json` (USGS 3DEP sources pinned for the Topo DEM, LY3); `api-contract-names-v1.json` (names API contract, pinned).
- `build.py`: PDFs + town list (`pip install pypdf zipcodes`) → `dist/index.html`, `dist/map/index.html`, `app/widget/hours.json`; adds 2 computed (estimated) years after the newest chart.
- `src/`: `template.html` (home page; CSS/JS inline), `shared.js` (code shared by home page and land map), `seo.json`, `privacy.html`, `sw.js`, `manifest.webmanifest`, `icons/`, `robots.txt`, `sitemap.xml`, `404.html`, `.well-known/assetlinks.json`, `map.html` + `map/vendor/` (land map `/map/`).
- `dist/`: the built site, committed; deploy the whole folder. `dist/map/data/` is gitignored and built in CI only.
- `app/`: iOS app (Capacitor, `com.wishootinghours.app`), widget and Live Activity.
- `tools/`: `check.py` (all checks), `map_data.py` + `mapdata_s3.py` (land map data), `names_publish.py` (names API), `layers_s3.py` + `layers_dem.py` (map layers, `docs/layers.md`), `site_deploy.py`, `make_*.py` generators (icons, outline, area line, counties, tribal; stdlib), `contour_spike/` (LY2 local contour harness, `docs/layers.md`).
- `.github/workflows/`: `site.yml` (hours site deploy), `pages.yml` ("Map data", calls `map-data.yml`), `map-watch.yml` (daily "Map data watchdog": starts pages.yml when no fresh map build in 5 days; pages.yml's `watch-alert` opens "Map watchdog not firing" when it stops running, CRON1), `pr-check.yml`, `ios.yml`, `widget-preview.yml`, `npm-lock.yml`, `map-vendor.yml`.
- `Makefile`: `make` builds and serves `dist/` at http://localhost:8000.
- `store/` (private notes), `IDEAS.md`, `.claude/settings.local.json`: gitignored, never committed.

## Rules every change keeps

### Owner names (land map)
- Owner names are published only while the repo variable `NAMES_LIVE` is exactly `true`, and only for the counties in `names` (NAMES_COUNTIES) in `data/map-counties.json`; a county joins after its names dry run passes and QA spot-checks it (`county-rollout` skill).
- Kill switch: the owner sets `NAMES_LIVE` to `false` (`gh variable set NAMES_LIVE --body false`), then `gh workflow run pages.yml`; the next map publish deletes every `names-*` / `own-*` object and the names API is switched off. Detail: `docs/map-data.md` (Kill switch), `docs/names-api.md`.
- The removal list (`suppressions.json`), names files, names indexes and raw parcels are never committed, printed, cached, uploaded as artifacts or bundled in the iOS app; map data is built in CI only. Logs print counts only: never an ID, a name, or a per-county removal count.
- The public map files carry no owner label points and no parcel ID on any ownership feature (`own-*.pmtiles`: shapes and public land's label points only, no tilestats); owner labels come only from the names API. Same-owner parcels are merged in the public own file only while the repo variable `OWN_MERGE` is exactly `true` AND the build read the whole removal list empty (0 entries, 0 pending sets); otherwise every county is drawn per tax parcel, and unset means per tax parcel. After the first approved removal the owner runs `gh variable set OWN_MERGE --body false` and it never returns to `true`; this rule is fixed forward only (never revert to a build that merges next to a list entry). Detail: `docs/ownership.md` (The cut).
- Fail closed: any removal-list problem withholds names (never a stale names file, and never a names API run built with an older removal list: `docs/names-api.md`, fail closed). Blank, redacted, removed and decoy parcels all read "Private" through one path. No owner-name search anywhere.
- The map never blocks the hours deploy: `map_data.py` exits 0 and a failed county restores its last good copy (`docs/map-data.md`).
- Jobs that read the removal list or assume AWS roles never have `environment:` (the roles trust only `main`).

### Outside requests and app privacy
- The only outside requests are Google Fonts and GoatCounter, only on the website, injected only `if(!wiApp)`; the land map loads no fonts and, besides GoatCounter on the website, only our own domain's files; every counted tap is a fixed path in `shared.js` `countEv` that matches the privacy.html tap list (`check_an2`), never a spot, parcel, town, typed text or the hunter's own county; the apps send no analytics ("Data Not Collected"). Keep `src/privacy.html` true for anything the pages collect or send (`docs/home-page.md`).

### Brand
- The brand people read is **WI Shooting Hours** (page copy, install prompts and help titles, App Store promo, alert notes, widget/Live Activity strings via `Brand.name`). "WI Hours" stays only as the icon label / the name iPhone Settings shows: `apple-mobile-web-app-title`, manifest `short_name`, capacitor `appName`, `CFBundleDisplayName` (ios_patch.py, widget Info.plist), and help steps that point at that label ("the new **WI Hours** icon", "Settings → WI Hours → …", "Notifications, then WI Hours"). `tools/check.py` flags any other "WI Hours" in the template, privacy page, seo.json, sw.js and widget Swift strings.

### Workflow security
- Workflow security (SecOps S8/S16/S17): every `uses:` is pinned to a full commit SHA with a `# vX.Y.Z` comment (bump SHA and comment together); permissions are `contents: read` at the top and widened per job only (no workflow has `pages: write` or deploys Pages (H7, check.py); `id-token: write` only in `pages.yml` `map` → `map-data.yml` `county` (removals + map-data roles) / `assemble` (map-data role, then the names publish role, then the map-data role again for NA6's pointer step) / `names-publish` (names publish role, then the map-data role for NS1c's pointer after the flip, names role keys dropped first), and `pages.yml` `names-off` (names publish role, NA4) and `names-served` (names publish role, PR 85 served check), and `layers.yml` `publish` (layers role `wi-site-layers`, LY1, whose `build` job has no secrets); the `counties` job has no secrets; `actions: write` only in `map-watch.yml` `check`, to start pages.yml, CRON1); `run:` scripts never interpolate `${{ }}`: workflow inputs go through step `env:` (`RUNNER_INPUT`, `APP_VERSION`, checked to look like 1.2.3) and run numbers come from `GITHUB_RUN_NUMBER`/`GITHUB_RUN_ATTEMPT`. Every job that runs on a runner has `timeout-minutes` (dx2: Mac jobs 60–90, map-data `county` 150 (one county's first run with empty caches; check.py floor 120), `assemble` 90 (statewide; check.py ≥ 90; it logs `df -h` before the fragment download and after the assemble), `layers.yml` `build` 90 (statewide DEM, LY3) and `publish` 30, the rest 5–15; a job that calls a reusable workflow can't set one). The leftover q9 "Widget App Intents metadata" step in widget-preview.yml is `continue-on-error` (diagnostic only). `store/` (private notes), `IDEAS.md` and `.claude/settings.local.json` are in `.gitignore`.

### Annual chart update
- Each year: drop the four new DNR PDFs into `data/` with the names above and run `python build.py` (no arguments; it finds the years). Official times then replace that year's estimates. Old years' PDFs can stay or be removed. `__YEAR__` (chart years) and `__EST_NOTE__` (footer sentence) are filled in by the build. Keep `data/season-dates.json` current too (ask R&D: new DNR dates each summer; turn `expected` rows into `published`, add the next year's openers), or the openers line goes empty. Then commit `dist/` and `app/widget/hours.json` and build an iOS update so the app and widget get the new times (the app bundles its own copy of the page).

### Deadlines
- Bump `PROTOMAPS_BUILD` in `map-data.yml` before late Jan 2027, then every ~6 weeks (daily builds expire after ~60 days; `docs/map-data.md`).
- Ship an iOS app update at least every two years: the widget goes blank after the last year in `app/widget/hours.json` (`docs/ios-app.md`).

## Hunting rules the page implements
- Charts are Zone A times, local clock time, already including DST (Mar 8 and Nov 1, 2026).
  - Deer, bear, small game, fall turkey: 30 min before sunrise to 20 min after sunset.
  - Waterfowl, spring turkey: 30 min before sunrise to sunset (same opens; closes exactly 20 min earlier every day in 2026).
  - Early teal (Sept 1–9 in 2026): sunrise to sunset, i.e. waterfowl open + 30 min, same close (DNR table https://dnr.wisconsin.gov/node/119971 matches exactly). Early goose keeps the normal waterfowl hours. Waterfowl times are NOT changed; in waterfowl mode on teal dates the page shows a `#teal` note in the times card ("starts at sunrise, X"), a "teal X" line under Opens in the 14-day table and "teal at X" under the top-bar time (then "Geese legal · teal in" until teal starts). Dates live in `TEAL` (confirmed per year) in `src/shared.js` (the land map panel says "Geese legal · teal in" too); other years fall back to `TEAL_USUAL` (Sept 1–9) with "check the DNR's regulations" wording. Add each new year's confirmed dates to `TEAL`. `tools/check.py` checks the 2026 DNR teal table against waterfowl + 30.
- Zone offsets are by longitude, added to both open and close, same for both charts: A east of 88°W +0, B 88–89 +4, C 89–90 +8, D 90–91 +12, E 91–92 +16, F west of 92 +20.
- Northern Area = Pierce, Dunn, Eau Claire, Clark, Marathon, Shawano, Oconto, Door and every county north of them (30 counties, listed in `NORTH` in the template). Southern = everything else.
- Town search: county → area, ZIP-centroid longitude → zone. USPS short names in the ZIP data ("Wisc Dells", "Lk Nebagamon", "… Fls", "Mt …") are folded by `build_places()` into the full name's row (same county and spot; else expanded with `USPS_WORDS`) and kept as a 6th `PLACES` field ("|"-joined aliases) that search also matches (QA Q2). It warns within ~0.06° of a zone line, and within 5 km of the area line. It also accepts "lat, lon".
- Exact spots (Use my location, typed coordinates): area from `inNorth` (point-in-polygon on `AREALINE`), not the nearest town's county; warns within the GPS accuracy (min 300 m) of the line (`lineKm`). The county label is dropped if the nearest town's county is in the other area.
- Season dates: only the next openers from `data/season-dates.json` (see `docs/home-page.md`, times card). Never shows a date that isn't in that table. Special opening-day hours are not covered, except the 9:00 AM start of pheasant, quail, Hungarian partridge and Southern-zone cottontail openers (`opens_9am`, labeled "not at legal light").
- The spot panel's mini map (tap, zoom, labels): `docs/mini-map.md`.

## Company, branches and dist/
- Live at https://wishootinghours.com on Amazon CloudFront (moved from GitHub Pages at the H5 DNS cutover; card H7 removed the Pages deploy: `site.yml` deploys the site, `pages.yml` → `map-data.yml` the map data).
- The project is run like a small company: department agents in `.claude/agents/` (engineering, qa, ui-ux, product-marketing, research, competitive-intel, business-strategy, finops, secops, devex, site-ops, privacy-compliance, support, analytics, map-data) are dispatched by the main session acting as chief of staff, using the `company-sprint` skill (`.claude/skills/`). Only engineering edits code. Parallel work: up to 2–3 Engineering agents at once on disjoint file areas, each in a worktree (`.claude/worktrees/`, gitignored) on a branch `eng/<card>-<slug>` that commits source only (never `dist/`) and opens a PR; `.github/workflows/pr-check.yml` (`pr-check / build`: plain `pull_request` to main, `contents: read`, no secrets, no map data) fails a PR that changes `dist/`, then runs `build.py` + `check.py` with Node 22. Agents never merge: an Engineering "merger" rebases each green PR onto main, rebuilds and commits `dist/` on main, fast-forwards and confirms `pages.yml` (see the `company-sprint` skill). Private department notes live in the uncommitted `store/company/`. iOS builds and submissions follow the `ios-release` skill. The Axiom plugin (MIT, github.com/CharlesWiltgen/Axiom, iOS/Swift skills + agents) is enabled for this project in `.claude/settings.json`; Engineering, QA and UI/UX load its `axiom:*` skills for Swift / WidgetKit / Live Activity / App Store work. Its hooks run local Python only (no network). Its Xcode/simulator tools need a Mac, so Swift changes are still verified through `widget-preview.yml` and `ios.yml`. Set `AXIOM_SESSION_CONTEXT=never` to silence its hooks.
- Work is tracked on the kanban board artifact https://claude.ai/artifact/WN7FmqgTNF8rXPXRDB9VqG (state is JSON inside the page; read it before republishing). `IDEAS.md` has the original idea list.
