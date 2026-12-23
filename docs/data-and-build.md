# Data files and the build

Read this when you change `build.py`, the DNR charts or season dates in `data/`, the estimated years, the town list, or the area line / outline / county outline data.

## `data/`: DNR charts and season dates

`data/` — the official DNR 2026 and 2027 Northern and Southern Area PDFs (source of truth; the DNR posts next year's in December at https://dnr.wisconsin.gov/node/119961 (deer etc.) and /node/119966 (waterfowl, spring turkey), as links that download the PDF): `{year}-{northern|southern}-shooting-hours.pdf` (deer, bear, small game, fall turkey) and `{year}-{northern|southern}-waterfowl-shooting-hours.pdf` (waterfowl, spring turkey). Also `season-dates.json`: season openers (from R&D, public DNR info) as `{season, area, label, zone?, region?, kind: big|bird, mode?: turkey, open, close, opens_9am?, note, status: published|expected, source_url}`; `label` is the short subtitle the page shows ("" exactly for statewide rows; no "see …"/links, ≤ 42 chars) and `region` (`N`/`S`) is set only when a row clearly applies to just that area (today only grouse Zone B = S); DNR goose/duck/rabbit zones, deer units and metro sub-units don't follow our area line, so those rows show in both areas with their zone name in `label` (QA B22). A Northern or Southern zone of the DNR's says so ("DNR’s Southern Goose Zone only"), so it isn't read as the page's own area; keep `WHOLE` in the template in step with the rabbit labels (OU1b). **Each summer, once the DNR publishes the fall dates, turn that fall's `expected` rows into `published`** (check each date and label against the DNR's page, add the openers the table lacks): the times card never calls an `expected` season open, so the fall 2027 rows must be published here before Sep 18, 2027, or archery goes missing from the card on the day it opens. `mode` is `"turkey"` on every spring turkey row and on nothing else (S1a): spring turkey closes at sunset (NR 10.06(7)), so the row stays `kind: "bird"` (the waterfowl hours), and `mode` is what tells it from waterfowl; fall turkey uses the deer hours, so it is `kind: "big"` with no `mode` (`turkey_rows()` in `tools/check.py`). `build.py` injects `season, area, label, region, kind, mode, open, close, status, opens_9am` sorted by date as `SEASONS` (`__SEASONS__`).

## `build.py`

`build.py` — parses the PDFs (via `pypdf`) and a Wisconsin town list (from the `zipcodes` pip package) into the template → `dist/index.html`. Needs `pip install pypdf zipcodes`. Page data is `D[year][kind][region][month][day] = [open_min, close_min]`, where kind is `big` or `bird` (see `KINDS` in build.py and the template). Every year with all four PDFs in `data/` is used as-is; the `EXTRA_YEARS` (2) years after the newest chart are computed from NOAA sunrise/sunset at one fitted reference point per area (`SUN_FIT`, fitted to 2026: all times within 1 min, ~97% exact; the 2027 charts came out the same, 104 of 2,920 times off by 1 min). The page marks those dates "Estimated" (`EST`, `#est` note, "est." in the 14-day table) and the date picker spans all years. Each build prints how far the formula is from the newest chart and warns if it's over 2 min (then refit `SUN_FIT`).

## `data/season-zones.json` (IN5)

The lines between the DNR's hunting zones, so the hours page shows the seasons of the hunter's own spot (`docs/home-page.md`, In season and Opens next). `tools/make_season_zones.py --fetch FOLDER` reads them once from the DNR's public GIS services (stdlib; the shapes, about 12 MB, are not committed) and writes: `sets`, per set the lines as `[zone on the left, zone on the right, points, 1 = only tells sides]` (the last kind is the state's border) with points in steps of 0.0001°; `spots`, 400 spots with the zone the full shapes give them, which `check_in5` holds the page to; `read`, the day they were read; `deer_season`. No build and no workflow reads the services.

- A `zone` on a row of `season-dates.json` ties it to a set: `duck:S`, `duck:O` (Open Water, told in words), `goose:N|S|M`, `grouse:A|B`, `rabbit:N|S`, `deer:x` (longer archery season), `deer:h` (holiday hunt), `deer:m` (metro sub-units). A zone row without it is shown to everyone with its label, as before IN5. Ducks use the goose set: the duck line is the same line (the script stops if it no longer is).
- The deer units with a longer archery season or the holiday hunt are picked each year, and the DNR names them only by color on a map (https://dnr.wisconsin.gov/node/120196): `EXTENDED` and `HOLIDAY` in the script. **Each summer** read the new map, update both and `SEASON`, and run it again. Until then leave `zone` off the new season's extended and holiday rows (`check_in5` refuses it); the metro rows can keep theirs.
- A spot's zone is the side of the nearest line, so the lines have to be the nearest edges. Where a deer line ends at the state's border they aren't: followed past its end, a line put Hudson's river front, Peshtigo Point and the land west of the Superior metro in the wrong unit. So the deer set also has the state's border, each stretch with its zone on both sides (`border()`: closely within 6 km of a line, roughly elsewhere). A spot near the border isn't "near a line".
- Lines are simplified by 50 m. The script checks every cell of a grid over the whole state (about 118,000, 1.1 km apart) and 4,000 spots close to a line against the full shapes, per set, and stops if one farther than 200 m from a line (the border doesn't count) is in the wrong zone. Dec 2026: the worst was 32 m. The page shows both sides within 300 m at least. 10 KB of the page, gzipped. It takes a few minutes.
- Left out: spring turkey zones (every period runs in all of them, so no row depends on the zone; 4.6 KB) and bear zones (no bear rows in the table).

## `data/area-line.json`

`data/area-line.json` — the Northern/Southern Area line (county lines between the 30 Northern counties and the rest), 84 points west→east, traced by `tools/make_area_line.py` (stdlib) from the Census TIGER/Line 2024 county file (`tl_2024_us_county.zip`, 84 MB, not committed; rerun only if `NORTH` changes). `build.py` fills `__AREALINE__` with it.

## `data/wi-outline.json`

`data/wi-outline.json` — Wisconsin shoreline outline (3 rings, ~1 km detail) for the mini map, from the Census cartographic boundary file `cb_2024_us_state_500k.zip` via `tools/make_outline.py`. `build.py` fills `__OUTLINE__`.

## `data/wi-counties.json`

`data/wi-counties.json` — the 72 county outlines for the mini map (m41), from the Census cartographic boundary file `cb_2024_us_county_500k.zip` (https://www2.census.gov/geo/tiger/GENZ2024/shp/, 11 MB, not committed; download it outside the repo and run `python -I tools/make_counties.py <zip>`, stdlib). Shared borders are stored once as arcs (cut wherever the set of counties using an edge changes), simplified to ~100 m (0.001°, ends fixed so neighbors still meet), delta-encoded integers in thousandths of a degree; each county is `[name, rings of arc numbers (~n = backwards), label point]` (label = the point farthest from its border). ~21 KB; `build.py` fills `__COUNTIES__` (`const COUNTIES={a,c}`). Display and county naming only: the area answer still comes from `AREALINE`.

## Data quirks

The deer charts show a junk Feb 29 cell (`#### 12:20`) even though 2026 and 2027 aren't leap years; the waterfowl charts leave it blank. The parser handles both and exits if a row has an unexpected cell count. `build.py` sets Feb to 29 automatically for leap years.

The parser sanity-checks that only the two DST days jump more than 3 minutes (it prints those two expected jumps per chart).
