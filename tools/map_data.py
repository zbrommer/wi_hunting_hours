#!/usr/bin/env python3
"""Builds the hunting-map data (Map Step B, card B3) into dist/map/data/. Runs in CI only (.github/workflows/map-data.yml).
Needs ogr2ogr (gdal-bin), tippecanoe and pmtiles on PATH; the planning logic (plan(), owner()) is stdlib-only so
tools/check.py can test it with fake parcels.

The logs of this public repo are public: this script prints COUNTS ONLY. It never prints a parcel ID, an owner name,
a removal-list entry or the county of a removal, and on an unexpected error it prints only the exception type and line.

Outputs (dist/map/data/, gitignored, never committed, never in the iOS bundle):
  base-<fips>.pmtiles        Protomaps basemap extract (pinned build date), county bbox + ~3 km, z0-15
  overlays-<fips>.pmtiles    layers parcel (pid = STATEID, cls = land class from AUXCLASS), dnr, cfl, bcpl, fed, vpa,
                             dmu, mfl (open MFL/FCL points; never OWNER_TEXT)
  ids-<fips>.json            the removals service's parcel index, always published: EVERY parcel ID in the county
                             (ids_kind "all", the same IDs as the tiles' pid), names county or not, so no county's file
                             can be compared with the V12 roll to find its removals (mbC1b-2, NA7a / SecOps S46a). The
                             removals service only checks that a parcel exists. No "named" index is built or kept.
  names-<fips>-<hash>.json   {STATEID: [owner name, second owner?]} after removals, ONLY when NAMES_LIVE is true
  own-<fips>.pmtiles         ownership lines (layer own, only a shape number o) + public land label points (layer
                             ownpt), ONLY with names live; never an owner label point (S126A: those come only from
                             the names API). Touching parcels of one owner name are merged (mb16) only in merged
                             mode (repo variable OWN_MERGE exactly "true" AND the whole removal list read empty);
                             otherwise every private parcel is its own shape and nothing in the file comes from
                             names or the removal list (own_merged). Manifest county ownv: 2 merged, 3 unmerged
  low-base-<hash>.pmtiles    statewide low-zoom archives (SW-Z, build_low): base z0-9 + land layers z7-9 joined from
  low-ov-<hash>.pmtiles      every county file, no parcel / owner layers; manifest "low" (null if they couldn't be built)
  manifest.json              version 2: file names, sizes, sha256, and per county fips, name, bbox, status, files, as-of dates
                             + cwd: the DNR's CWD sampling / carcass-disposal stations (IN2, cwd_layer; no file of its own)
Counties (card mbC1): data/map-counties.json lists them; each is built on its own (build_all / build_county) and fails on its
own (its last good files are kept), and owner names are published only for counties in its "names" list (NAMES_COUNTIES)
while NAMES_LIVE is true. In CI that's a GitHub matrix (mbC1b): --fragment builds one county per job, --assemble joins
the fragments (the same finish() as build_all) into the full set that tools/mapdata_s3.py publishes to S3 + CloudFront.
Hours are never blocked by the map: this script exits 0 whenever it can and writes map_status to $GITHUB_OUTPUT
(pages.yml opens / updates / closes the "Map data build failing" issue from it).
Removals fail closed for the NAMES LAYER ONLY: an entry for a built county that matches no parcel, an entry whose parcel
is in a built county under another county name, a malformed list, any pending decoy set (decoys are off since mb19, so
there should be none; one appearing means the removals service changed), or no readable list while NAMES_LIVE is true -> no names file at all (every parcel "Private"), the rest
fresh (the ids file lists every parcel, so it needs no list); status "names-withheld". Never a stale names file after such a failure.
A source / network / tool failure (V12, DNR, Protomaps, tippecanoe, ...) -> the last good map data is fetched back from
the live site (LIVE; every file checked against the deployed manifest's sha256) and republished: status "restored", or
"restored-no-names" when its names file can't be proven to match the current removal list, or "none" with no last good copy
(a run where some counties are "none" and others have data is "partial": the others publish).
Every names file is re-checked by verify_names() before it's published. --names-dry-run true (pages.yml manual input
names_dry_run) builds the names file exactly as NAMES_LIVE=true would and runs the same checks, in memory only (never
published), printing counts, size and sha256; the result goes to $GITHUB_OUTPUT as names_dry_run=pass|fail.
"""
import argparse, datetime as dt, email.utils, gzip, hashlib, json, math, os, re, shutil, struct, subprocess, sys, time
import random, traceback
import urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "wishootinghours-map-build"}

# The counties (card mbC1): data/map-counties.json lists the phase's counties (FIPS, name, optional bbox), the ones the
# live build makes ("build") and NAMES_COUNTIES ("names", the counties whose owner names may be published; NAMES_LIVE
# stays the global kill switch). Each county is built on its own and fails on its own (load_counties / build_all).
COUNTY_LIST = ROOT / "data" / "map-counties.json"
BBOX_PAD = (0.039, 0.027)   # ~3 km in degrees of lon / lat at Wisconsin's latitudes, added around a county's outline

# The deployed site: the last good map data is fetched back from here after a source failure (public files anyway).
LIVE = "https://wishootinghours.com/map/data/"
FILE_RE = re.compile(r"(base|overlays|own)-\d{3}\.pmtiles|ids-\d{3}\.json|names-\d{3}-[0-9a-f]{12}\.json"
                     r"|low-(base|ov)-[0-9a-f]{12}\.pmtiles")   # low-*: the statewide low-zoom archives (SW-Z, build_low)
SIMULATE = ("", "source", "privacy")   # workflow_dispatch dry runs (pages.yml input simulate_map_failure)

V12_LINKS = "https://www.sco.wisc.edu/parcels/data-county/links_v1200.csv"   # next release: links_v1300.csv
V12_HOST = "https://web.s3.wisc.edu/parcels/"
V12_FIELDS = ("STATEID", "OWNERNME1", "OWNERNME2", "AUXCLASS")   # never the mailing or site address fields

DNR = "https://dnrmaps.wi.gov/arcgis/rest/services/"
PUB = DNR + "LF_DML/LF_DNR_PUBLIC_LAND_WTM_Ext/MapServer/"
# (layer, service URL, where, {tile property: source field}, extra constant properties). Only these fields are requested,
# and only descriptive public attributes (shown when a spot is tapped, card B5): never owner names / OWNER_TEXT, never addresses.
LAYERS = [
    ("dnr", DNR + "LF_DML/LF_AGOL_STAGING_WTM_Ext/MapServer/1", "1=1",
     {"name": "PROP_NAME_LABEL", "ease": "EASE_USE_CODE", "code": "PROP_CODE", "adm": "ADMIN_CODE", "tt": "TRANS_TYPE_CODE"}, {}),
    # Closed and restricted areas / refuges (NR 10, 11, 23, 29, 45): PUBLIC_ENTRY N = no public entry, L = limited, Y = restricted.
    # Shown above the DNR land card when tapped (R&D dnr-land-codes.md section 5).
    ("closed", "https://dnrmaps.wi.gov/arcgis2/rest/services/WM_PROP_MGMT/WM_CLOSED_RESTRICTED_AREAS_WTM_Ext/MapServer/0", "1=1",
     {"name": "PROP_NAME_LABEL", "entry": "PUBLIC_ENTRY", "rest": "RESTRICTIONS", "closed": "CLOSED", "url": "PROP_URL",
      "auth": "AUTHORITY_URL"}, {}),
    ("cfl", PUB + "0", "1=1", {"name": "FR_PROP_NAME"}, {}),
    ("bcpl", PUB + "1", "1=1", {}, {}),
    ("fed", PUB + "2", "1=1", {"name": "ORGNAME", "unit": "UNITNAME"}, {"agency": "USFWS"}),
    ("fed", PUB + "4", "1=1", {"name": "NAME1", "unit": "NAME2"}, {"agency": "USFS"}),
    # fws (LA2): more closed areas, joined to the layer `closed` by dnr_layers (fws_props makes their properties). U.S. Fish
    # and Wildlife Service hunt units (their public view, the current season), Huntable = "No" only: any other status, or
    # none, is left out, so that land keeps the federal card's own words. Not the DNR's Stewardship grant records ("No
    # Hunting"): they date from the purchase (1984-2025) and disagree with the owners' rules today (LA2 review).
    ("fws", "https://services.arcgis.com/QVENGdaPbd4LUkLV/arcgis/rest/services/FWS_NWRS_HQ_PublicHuntUnits_view/FeatureServer/0",
     "State='WI' AND Huntable='No'", {"org": "Organization_Name", "unit": "Hunt_Unit_Name", "hunt": "Huntable", "web": "Hunting_Website"}, {}),
    ("vpa", DNR + "WM_VPA/WM_VPA_HUNT_LEASE_LAND_WTM/MapServer/0", "1=1",
     {"prog": "PROGRAM", "rec": "REC_NO", "map": "PDF_MAP", "acres": "PROPERTY_ACRE_AMT"}, {}),
    ("dmu", DNR + "WM_CWD/WM_DMU_MSU_DMZ_Ext/MapServer/2", "1=1",
     {"name": "DEER_MGMT_UNIT_NAME", "unit": "DEER_MGMT_UNIT_ID", "zone": "DEER_MANAGEMENT_ZONE", "metro": "METRO_SUBUNIT_NAME"}, {}),
    # MFL/FCL points: open (O) and partly open (B) only. The service also has OWNER_TEXT: never requested.
    ("mfl", "https://services5.arcgis.com/Ul9AyFFeFTjf08DW/arcgis/rest/services/X13661_FR_GIS_TAXLAW_PT_SV/FeatureServer/0",
     "ACCESS IN ('O','B')", {"access": "ACCESS", "tax": "TAX_TYPE", "exp": "ORDER_EXP", "acres": "AC_OP_PLS"}, {}),
    # grant (LA3a): land bought outright with a state (Stewardship) grant whose record lists hunting and has no restriction
    # text (742 shapes on Dec 23 2026). The shapes only: no field is asked for but the object number arcgis() pages by, so
    # neither the tiles nor the cache carry the project title (often the seller's name), the contact columns, the parcel ID
    # or who got the grant. A shape here means "check the rules", never "open" (docs/land-map.md, State grant land).
    ("grant", DNR + "LF_DML/CF_Stewardship_Grant_Acquisitions_WTM_Ext/MapServer/0",
     "TRANS_TYPE_CODE=1 AND PUBLIC_ACCESS_TEXT LIKE '%Hunting%' AND PUBLIC_ACCESS_TEXT NOT LIKE '%No Hunting%' "
     "AND SPECIAL_RESTRICTION_TEXT IS NULL", {}, {}),
]
# DNR1: bumping this makes all 72 counties download every layer at once (the cache key has it), and on Dec 23 2026 eight of
# them got no answer. So bump it only when the copy's own format changes. When one layer's row in LAYERS changes, raise
# that layer's number in LAYER_REV instead (none = 0): only that layer is read again and the rest comes from the copy.
DNR_CACHE_VERSION = 4
LAYER_REV = {}
DNR_MAX_AGE_DAYS = 30
DNR_OLD_DAYS = 62   # last month's copy, used only when a fresh read fails (dnr_base): Dec 1 to Jan 31 is 61 days
# LA2: the layers whose shapes come and go, asked for again on every build (small answers, this county's box only). The
# cached copy above can be 30 days old, and ended leases were still drawn (Dec 2026: Rock V76, parts of four others). A
# layer that fails keeps the cached copy, whose date is the county's as-of date. Each with two statewide shape counts
# (Dec 23 2026: 146, 290, 12, grant 742), so a half-loaded service can't empty the map and a real drop can't stop the counties:
# (refused under this: the service is broken, usual). Under "usual" it always warns, and is used only by a county that has
# no copy it can use: not this month's (the cache key has the month), nor for the closed areas (SHUT) in a new month last
# month's (dnr_base). A drop that turns out to be real: lower "usual"; a layer that ends for good: take it out of LAYERS.
FRESH = {"vpa": (15, 90), "closed": (60, 200), "fws": (1, 8), "grant": (300, 600)}
JOIN = {"fws": "closed"}   # read as its own file, drawn as part of this layer
SHUT = {"closed", "fws"}   # an old copy of these keeps closed land closed; of the other two it shows an ended lease or grant as land to hunt
OPTIONAL = {*JOIN, "grant"}   # a county without a copy builds without it (dnr_layers warns): its land then reads as before
GRANT_LAND = True   # LA3a, the switch: False leaves the grant layer out of every county's tiles (docs/land-map.md, State grant land)
FRESH_NAMES = {"vpa": "hunting leases", "closed": "DNR closed areas", "fws": "FWS units closed to hunting",
               "grant": "state grant land"}
# Zoom ranges of the overlay tiles. Land layers from z7 (the map's minZoom is 7.5, so land shows at every zoom, QA M1/M12);
# parcel outlines ("property lines") from z10, one press of + from the opening view (z9+, QA M9). Two tippecanoe runs
# joined with tile-join, NOT a per-feature "tippecanoe": {"minzoom"}: with that key tippecanoe 2.49 kept ~1 parcel per
# tile (QA M2; probe Dec 2: 1 vs 545 features in a z15 tile).
LAND_ZOOMS = (7, 15)
PARCEL_ZOOMS = (10, 15)
# mbC2t: a parcel or ownership shape is in the tiles of these zooms only from this many hectares of true area; from
# FULL_Z on every one is. A 512 px tile shows 56 m a pixel at z10 and 28 m at z11 (43 N), so a shape under about 3.6 px
# square was a grey smear nobody could read or tap, and a Milwaukee z10 tile held 3.6 MB of them (parcel + own, Dec 23).
# MW1: at z12 the same goes for a quarter hectare (14 m a pixel): city house lots were 70% of its bytes (Milwaukee 1 MB a tile).
# An open MFL parcel stays at any size: its access rule is read from the parcel. Label points (ownpt) start at PT_Z
# (the page reads them from map zoom 12.5). By area and place only, so nothing here follows a name or the removal list.
# The land map page must say "Zoom in closer", not "No parcel here", where a tap below FULL_Z (its LOTZ) meets no parcel.
# How: one filtered input and one tippecanoe run per zoom, tile-joined (zoom_runs), not a per-feature minzoom (above)
# and not --drop-*-as-needed, which thins only dense tiles, so what a tap finds would vary by tile.
LOW_KEEP = ((10, 4.0), (11, 1.0), (12, 0.25))   # (tile zoom, least hectares)
FULL_Z = LOW_KEEP[-1][0] + 1
PT_Z = 12   # the own file's label points start here, whatever LOW_KEEP says
LOW_TILE_MAX = 350_000   # bytes: a county's largest z10 to z12 tile, parcel + own together, stays under this (warned)
# Land layers merged by property before tiling (QA M6/M10): the DNR, county forest and BCPL layers come as 40-acre pieces
# (Black River State Forest = 2,028), which drew a grid and made the tap highlight a grid too. Pieces are merged only when
# EVERY tile property is the same (dnr: name, PROP_CODE, EASE_USE_CODE, TRANS_TYPE_CODE, ADMIN_CODE; fed: unit; vpa:
# REC_NO; cfl: name), so parcels with different hunting access or ownership are never merged. BCPL has no fields: its
# merged shape is split into connected pieces, numbered n (the tap highlight's key).
# mfla (card MFL1, owner Dec 5): the tax roll's open MFL parcels (cls mfl-open, AUXCLASS W5/W7) merged into one shape per
# connected tract (mfl_area_src; no properties at all, never a parcel ID), split into connected pieces like BCPL but not
# numbered. The page fills open MFL from it, so a tract made of several 40-acre parcels draws as one area, not squares.
DISSOLVE = ("dnr", "cfl", "bcpl", "fed", "vpa", "mfla")
SPLIT = ("bcpl", "mfla")   # dissolved into connected pieces, one feature each
# Open-lands points (DNR MFL list, one per legal description, so one per 40 of an order) drawn on the map (MFL1): at most
# one per tract. mfl_marks keeps, per mfla piece, the point nearest its middle and, for points in no piece, one per chain
# of points with the same tile properties (same order) within MFL_NEAR_M of each other; the rest get h=1 (the page hides
# them; the tap card still reads every point).
MFL_NEAR_M = 600
# Time limit (s) for the mfla union: a slow merge (a county with many thousand open MFL parcels) is stopped and the parcels
# are tiled unmerged (dissolve's own fallback), never failing the county.
MFLA_TIMEOUT = 900
# Morphological closing radius (degrees, ~1 m): closes sub-2 m gaps between pieces digitized separately, so the merged
# outline has no slivers inside it. Outer corners are kept.
DISSOLVE_CLOSE = 1e-5
# Owner label placement (MB-L1, owner Dec 2 2026: a label showed twice, once on a neighbor's property line). The tax roll
# has thin sliver parcels (digitizing gaps / overlaps along neighbors and roads); after the union each is its own connected
# piece, and the pole of inaccessibility of a strip a metre wide is on the line. So a piece gets a label only if the
# biggest circle inside it at the label point (its inscribed radius) is at least LABEL_MIN_M metres (a label needs room);
# the deepest piece of every merge group is always labelled, unless even that one is under LABEL_FLOOR_M (a strip that
# draws as a line at every zoom: no label at all). Since OL6 this rule (group_spots) places PUBLIC land's poles only.
LABEL_MIN_M = 15
LABEL_FLOOR_M = 5
# OL6 (owner Dec 11 2026: zoomed in on a subdivision many lots showed no owner name; arch 2026-12-11-ol6 design,
# reviewer's read review/2026-12-11-ol6-design.md, both private). Owner label rows (owner_points(), names API shards
# only) no longer follow the rule above: an owner-name group is one per name text over the whole county, so a house lot
# whose owner's name also sat on a deeper piece anywhere in the county got no row (5-15 m of room, not the deepest),
# and a 30 ft city lot (4.6 m of room) never did. Now every connected piece of an owner group with at least
# OWNER_FLOOR_M of room gets its own row, keyed to the member parcel the point is on (member_at), each ID's deepest row
# floor-marked. 3 m of room is a lot 6 m wide, the narrowest the page can label at its top zoom (10 px text plus
# padding, turned up the lot); narrower pieces are the tax roll's sliver strips (MB-L1): no row, the tap still names the
# owner. The page draws a label only where it fits its own lot (OL1 / OL4), so the build no longer decides that.
# Two rows of one parcel ID (a multi-part parcel whose parts lie in two pieces, or two features with one ID) can be
# closer than the page's same-ID dedupe distance (ownLabels, LBLD ~16 x 22 m): one of them is then dropped on the
# page, which is one label for one parcel. Rows of different IDs are never deduped.
OWNER_FLOOR_M = 3
# A pole can sit on a line between two members of its piece, or in a gap the union closed (DISSOLVE_CLOSE, under ~2 m):
# then it belongs to the nearest member within OWNER_NEAR_M metres. verify_shards checks every row against its own
# parcel's box with ROW_BOX_SLACK_M of slack (the same reach plus coordinate rounding).
OWNER_NEAR_M = 3
ROW_BOX_SLACK_M = OWNER_NEAR_M + 1
# OL1 (owner Dec 6: owner labels should scale like onX; UI/UX 2026-12-06): every label point carries d, its shape's
# inscribed radius at the point in whole metres (room_m, at most ROOM_MAX_M), so the page shows a label only where it
# has room on screen and lets the roomiest shape win. A size of the published shape: no name, no ID, not in the names API.
# Public label grid points (PL2) get their true room too (grid_room: the distance to the shape's nearest edge or basemap
# water, whole metres rounded down; PL3: the old GRID_ROOM_M steps ~1.4x apart put a point with 199 m of room at 140 m,
# 60 px at z13.5 against the 61 px the page needs).
ROOM_MAX_M = 2000
# The page's smallest room (LBLFIT16, px from z16) at the map's top zoom: a point under it can never show, unless it's its
# group's floor point (b = 1: the deepest pole MB-L1 always labels; the page skips the room test for it from z16).
ROOM_FIT_PX, ROOM_TOP_Z = 28, 17
ROOM_CELL_M = 100   # grid_room's edge index cell (metres); public_grid's is ROOM_CELL_M / 2
# Layers clipped to the built county before tiling (QA mb13; every land layer since mbC1): the closed-area hatch drew
# around Meadow Valley and the Buffalo River trail outside Jackson, and with several counties the DNR land fetched for
# the county box + 3 km would be in two counties' tiles (drawn twice, listed twice on a tap). Shared-arc clipping
# (clip_sql): cut to the county outline in data/wi-counties.json (~100 m simplified), plus CLIP_PAD degrees (~300-450 m)
# only where no other county is (lakes, rivers, state lines), so neighbors meet exactly on their shared arc; and, for the
# islands the outline file lacks, the boxes of islet_rings() (ISL1). Not dmu:
# deer units span counties and their outline is drawn as a line, so a clip would draw the county line as a DMU line.
# Not mfla (MFL1 review): it comes only from this county's own parcels (CROSS_PREFIX ones included), so a cut on the
# ~100 m county outline would leave a strip no neighbor draws.
CLIP = ("closed", "dnr", "cfl", "bcpl", "fed", "vpa", "mfl", "grant")
CLIP_PAD = 0.004
ISLET_MAX = 0.03   # ISL1: the widest box islet_rings() takes, in degrees
CLIP_PREC = 6   # decimals of the clipped shapes (~0.1 m), as COORDINATE_PRECISION=6 gave before CF-DUP2
CLIP_ERR = "ERR"   # clip_sql's gj for a shape that meets the county but GEOS couldn't cut: kept whole (counted)
# Sanity check after tiling (count-only log; QA M2: tippecanoe once kept about one parcel per tile): one dense z15 tile per
# built county must hold at least this many parcels, else the county's build fails (its last good map data is kept).
# Jackson's (downtown Black River Falls) holds ~545. The others (mbC1b-2, town centers from the map-data Gate 1 notes) are
# deliberately low, about a quarter of what a town center that size should hold; tune them from the first 7-county run's
# "parcel tiles:" lines. A built county without a probe fails check.py.
PARCEL_PROBES = {
    "053": (15, 44.295, -90.852, 200),     # Jackson: Black River Falls
    "081": (15, 43.944, -90.813, 120),     # Monroe: Sparta
    "079": (15, 43.039, -87.906, 150),     # Milwaukee: downtown
    "025": (15, 43.075, -89.384, 150),     # Dane: Madison, the Capitol / isthmus
    "059": (15, 42.585, -87.821, 150),     # Kenosha: downtown
    "125": (15, 45.917, -89.244, 80),      # Vilas: Eagle River
    "051": (15, 46.450, -90.186, 60),      # Iron: Hurley
    # Northern batch 1 (map-data Gate 1, Dec 4: V12 parcels touching the tile in brackets; minimum ~25% of it, 50 at least)
    "085": (15, 45.637, -89.412, 120),     # Oneida: Rhinelander (~495)
    "041": (15, 45.572, -88.903, 80),      # Forest: Crandon (~346)
    "099": (15, 45.692, -90.401, 50),      # Price: Phillips (~187)
    "003": (15, 46.590, -90.884, 70),      # Ashland: Ashland (~284)
    "007": (15, 46.673, -90.895, 85),      # Bayfield: Washburn (~349)
    "113": (15, 46.012, -91.484, 50),      # Sawyer: Hayward (~186)
    "031": (15, 46.720, -92.104, 125),     # Douglas: Superior (~500)
    # Northern rest + Wood, Juneau, Adams (map-data Gate 1 run 2, Dec 4; same rule)
    "037": (15, 45.924, -88.248, 105),   # Florence: Florence (~429)
    "067": (15, 45.140, -89.152, 105),   # Langlade: Antigo (~426)
    "069": (15, 45.186, -89.687, 120),   # Lincoln: Merrill (~474)
    "075": (15, 45.093, -87.621, 150),   # Marinette: Marinette (~590)
    "083": (15, 44.891, -87.874, 105),   # Oconto: Oconto (~426)
    "119": (15, 45.139, -90.346, 130),   # Taylor: Medford (~522)
    "107": (15, 45.464, -91.104, 110),   # Rusk: Ladysmith (~440)
    "129": (15, 45.825, -91.895, 100),   # Washburn: Spooner (~403)
    "013": (15, 45.787, -92.379, 75),    # Burnett: Siren (~304)
    "095": (15, 45.31, -92.357, 75),    # Polk: Amery (~299)
    "005": (15, 45.502, -91.741, 135),   # Barron: Rice Lake (~541)
    "019": (15, 44.563, -90.599, 105),   # Clark: Neillsville (~426)
    "017": (15, 44.938, -91.401, 145),   # Chippewa: Chippewa Falls (~578)
    "073": (15, 44.969, -89.643, 185),   # Marathon: Wausau (~743)
    "115": (15, 44.774, -88.61, 140),   # Shawano: Shawano (~552)
    "109": (15, 44.976, -92.752, 130),   # St. Croix: Hudson (~520)
    "093": (15, 44.86, -92.62, 115),   # Pierce: River Falls (~468)
    "033": (15, 44.875, -91.917, 120),   # Dunn: Menomonie (~470)
    "035": (15, 44.805, -91.511, 160),   # Eau Claire: Eau Claire (~637)
    "029": (15, 44.829, -87.391, 140),   # Door: Sturgeon Bay (~550)
    "141": (15, 44.391, -89.808, 160),   # Wood: Wisconsin Rapids (~648)
    "057": (15, 43.799, -90.082, 115),   # Juneau: Mauston (~465)
    "001": (15, 43.957, -89.819, 110),   # Adams: Adams (~433)
    # Southern batch (map-data Gate 1 run 2, Dec 4; same rule)
    "011": (15, 44.571, -91.675, 125),     # Buffalo: Mondovi (~492)
    "091": (15, 44.626, -91.961, 85),      # Pepin: Durand (~345)
    "121": (15, 44.249, -91.489, 110),     # Trempealeau: Arcadia (~430)
    "063": (15, 43.807, -91.236, 155),     # La Crosse: La Crosse (~625)
    "123": (15, 43.553, -90.884, 125),     # Vernon: Viroqua (~496)
    "023": (15, 43.049, -91.137, 120),     # Crawford: Prairie du Chien (~479)
    "103": (15, 43.337, -90.39, 120),      # Richland: Richland Center (~490)
    "043": (15, 42.735, -90.478, 175),     # Grant: Platteville (~701)
    "049": (15, 42.96, -90.126, 145),      # Iowa: Dodgeville (~572)
    "065": (15, 42.678, -90.115, 115),     # Lafayette: Darlington (~453)
    "097": (15, 44.516, -89.577, 175),     # Portage: Stevens Point (~701)
    "137": (15, 44.076, -89.291, 90),      # Waushara: Wautoma (~362)
    "077": (15, 43.791, -89.324, 65),      # Marquette: Montello (~263)
    "135": (15, 44.359, -89.083, 100),     # Waupaca: Waupaca (~401)
    "047": (15, 43.973, -88.951, 105),     # Green Lake: Berlin (~426)
    "021": (15, 43.545, -89.456, 150),     # Columbia: Portage (~597)
    "111": (15, 43.473, -89.742, 180),     # Sauk: Baraboo (~720)
    "027": (15, 43.457, -88.841, 180),     # Dodge: Beaver Dam (~725)
    "039": (15, 43.767, -88.445, 215),     # Fond du Lac: Fond du Lac (~868)
    "055": (15, 42.936, -88.841, 150),     # Jefferson: Fort Atkinson (~593)
    "061": (15, 44.61, -87.435, 105),      # Kewaunee: Algoma (~420)
    "071": (15, 44.084, -87.665, 220),     # Manitowoc: Manitowoc (~876)
    "117": (15, 43.759, -87.72, 220),      # Sheboygan: Sheboygan (~877)
    "009": (15, 44.524, -88.028, 225),     # Brown: Green Bay (~894)
    "045": (15, 42.598, -89.632, 155),     # Green: Monroe (~629)
    "105": (15, 42.695, -89.017, 185),     # Rock: Janesville (~741)
    "127": (15, 42.589, -88.434, 190),     # Walworth: Lake Geneva (~755)
    "131": (15, 43.417, -88.182, 150),     # Washington: West Bend (~607)
    "089": (15, 43.289, -87.995, 135),     # Ozaukee: Cedarburg (~531)
    "101": (15, 42.719, -87.797, 215),     # Racine: Racine (~853)
    "133": (15, 43.009, -88.215, 165),     # Waukesha: Waukesha (~663)
    "087": (15, 44.265, -88.412, 230),     # Outagamie: Appleton (~923)
    "078": (15, 44.875, -88.632, 50),      # Menominee: Keshena (~144; mostly one TRIBAL placeholder parcel)
    "015": (15, 44.028, -88.16, 130),      # Calumet: Chilton (~528)
    "139": (15, 44.028, -88.544, 220),     # Winnebago: Oshkosh (~884)
}
PARCEL_PROBE = PARCEL_PROBES["053"]
# NA7a: a county's all-parcels ids file (the removals Lambda's index) must hold at least this many IDs, else the county
# counts as failed and keeps its last good copy (an empty or near-empty index makes the Lambda reject real requests).
# The check tile's minimum is a floor: the whole county has far more parcels than one town-center tile. NA7af: the minimum
# also scales with the county: IDS_PER_KM2 IDs per km2 of its outline (ids_minimums(), set below load_counties), so a
# county without a probe, or a big county whose probe minimum is low (Iron's 60), can't publish a fragment of an index.
# Wisconsin's sparsest counties have several parcels per km2. Checked for Menominee (LAST3, mostly tribal trust land
# under one TRIBAL placeholder ID): ~2,227 distinct IDs (V12, Dec 4 2026) against a minimum of ~941 (its km2), so it
# needs no exception.
IDS_PER_KM2 = 1.0
IDS_MIN = {f: p[3] for f, p in PARCEL_PROBES.items()}

# AUXCLASS (V12 schema): first match in this order wins when a parcel lists several codes.
CLASSES = [("W5", "mfl-open"), ("W7", "mfl-open"), ("W6", "mfl-closed"), ("W8", "mfl-closed"), ("W4", "cfl"),
           ("X1", "fed"), ("X2", "state"), ("X3", "county"), ("X4", "exempt")]


class Fail(Exception):
    """A fail-closed stop. The message is printed, so it must never contain an ID, a name or a county of a removal."""


class ListFail(Fail):
    """A problem with the removal list itself (unreadable, malformed, pending decoys, an entry that matches no parcel or
    names the wrong county). It withholds owner names in EVERY built county, so no county is singled out by a removal."""


def land_class(aux):
    codes = set(re.findall(r"[A-Z]+\d*", (aux or "").upper()))
    return next((c for k, c in CLASSES if k in codes), None)


# Whole owner values some counties use instead of a name (V12 statewide counts, mbC1 design section 3): no name ("Private").
NO_NAME = {"OWNER UNKNOWN", "NO OWNER NAME", "PRIVATE", "PRIVATE OWNERS", "REDACTED"}
# Not a name either (map-data Gate 1, Dec 3 2026, Monroe / Milwaukee / Dane; Jackson has 3): the word UNKNOWN anywhere
# ("SMITH UNKNOWN HEIRS", "OWNER UNKNOWN", "UNKNOWN-POND") and values starting with SEE not followed by a letter
# ("SEE 081-...", "SEE:", "SEE-", "SEE079-...", "SEE_"; not SEELEY). Some of those may be real names ("SEE'S ...");
# they're hidden on purpose anyway (privacy review, Dec 3 2026; "Private" is the safe error). Same rule in REDACTED.
# Values starting with XXX not followed by a letter (3 or more X, then a space, punctuation, a digit or the end: "XXX
# SMITH", "XXX-SMITH"; not "XXL" / "XXXL"; card NN1, privacy review Dec 5 2026) are a county masking a name, the shape
# a shielded person would take: Private. Same rule in REDACTED.
NO_NAME_TEXT = re.compile(r"^UNKNOWN|\bUNKNOWN\b|^SEE(?![A-Z])|^X{3,}(?![A-Z])", re.I)


def no_name(x):
    """Pure: is this (normalized) owner value not a name (it then reads "Private")?"""
    return not x or x.upper() in NO_NAME or bool(NO_NAME_TEXT.search(x))


def owner(n1, n2):
    """Owner name(s) to show, or None ("Private"): blank, county-redacted (NOT AVAILABLE in either field), UNKNOWN as a
    word (or a value starting with it), a value starting with SEE not followed by a letter ("SEE ...", "SEE:", "SEE-"), a value
    starting with XXX not followed by a letter ("XXX SMITH", "XXX-SMITH": a masked name, NN1) or a whole value in NO_NAME (a second name that is one of those is dropped)."""
    a, b = " ".join((n1 or "").split()), " ".join((n2 or "").split())
    if no_name(a) or "NOT AVAILABLE" in a.upper() or "NOT AVAILABLE" in b.upper():
        return None
    return [a] + ([b] if not no_name(b) else [])


# Fox Cities (card LAST3, map-data Gate 1, Dec 4 2026): Calumet's V12 file holds parcels whose STATEID carries Outagamie's
# (087: Appleton, Kaukauna) or Winnebago's (139: Menasha) prefix, and Winnebago's holds Appleton's 087 ones; no other
# county's file has another county's prefix. Everything downstream treats the STATEID prefix as the parcel's county: the
# page (nameOf, the removal mail's county, ownIn / OWNF), the removals Lambda (ids-<prefix>.json index, names shards by
# FIPS, its county / prefix match), plan(), public_key, the names API shards. So those rows are built with their prefix
# county, never the file's: its job also reads the host files (v12, only rows with its prefix), and the host's job leaves
# them out (row_home). Then every prefix rule holds unchanged. Prefix FIPS -> the hosts whose V12 files hold such rows.
# A prefix county's bbox (data/map-counties.json) must reach over those parcels (check.py), or the page never asks its
# tiles there. Any other county's prefix in a file fails that county's build (row_home 'foreign'): handle it here first.
CROSS_PREFIX = {"087": ("015", "139"), "139": ("015",)}
CROSS_NAMES = {"015": "CALUMET", "087": "OUTAGAMIE", "139": "WINNEBAGO"}   # county names (upper case) of those FIPS
WI_FIPS = {f"{i:03d}" for i in range(1, 142, 2)} | {"078"}   # Wisconsin's 72 county FIPS: odd 001-141 + Menominee 078


def row_home(sid, fips):
    """Pure: where a row of county fips's own V12 file is built. 'here' (its prefix, or no county prefix at all),
    'moved' (another county's prefix that CROSS_PREFIX says that county's build picks up from this file) or 'foreign'
    (another Wisconsin county's prefix nobody picks up: the county's build fails rather than mis-file it)."""
    p = (sid or "")[:3]
    if p == fips or p not in WI_FIPS:
        return "here"
    return "moved" if fips in CROSS_PREFIX.get(p, ()) else "foreign"


def entry_county(sid, county):
    """Pure: the county a removal-list entry is matched in (upper case). The entry's own county, except that a
    cross-prefix parcel (CROSS_PREFIX) named under its host county ("087... in Calumet County", the county it's in on the
    map) counts for its prefix county, whose build holds it (LAST3), so such an entry neither misses its parcel nor
    trips "names another county" in every county."""
    county, p = str(county or "").strip().upper(), str(sid or "").strip()[:3]
    return CROSS_NAMES[p] if any(CROSS_NAMES.get(h) == county for h in CROSS_PREFIX.get(p, ())) else county


def norm_id(sid):
    """Pure: a parcel ID as the removals service compares it (its parcel.NormalizeID): trimmed, upper case, trailing
    '.,;)' dropped, inner whitespace collapsed to one space. Removal-list entries match parcels on this form (cards
    RID1/NN1), so an ID entered by hand with collapsed spaces ("A B" for the county's "A  B") still hides its parcel
    instead of matching nothing and withholding names statewide. An entry hides every parcel of its form (two IDs that
    differ only in spacing then both read Private: the safe error). Equal to the Go function for ASCII IDs (V12 IDs are
    ASCII); Python's whitespace and upper case differ from Go's for a few non-ASCII characters."""
    return " ".join(str(sid or "").strip().upper().rstrip(".,;)").split())


class IdSet(set):
    """Removal-list IDs: `x in s` matches on norm_id (the exact IDs are the set, their norm_id forms .forms). Only `in`
    matches on norm_id: set operations (&, -, copy) are exact, so callers test membership, never combine sets."""
    def __init__(self, ids=()):
        super().__init__(ids)
        self.forms = {norm_id(x) for x in self}

    def __contains__(self, x):
        return set.__contains__(self, x) or norm_id(x) in self.forms


def plan(rows, county, supp, names_live):
    """rows: (STATEID, owner list or None) per V12 row of one county. supp: the parsed removal list or None.
    Returns (names {STATEID: owner}, stats). Raises Fail (fail closed). Pure: no I/O, no printing."""
    county = county.upper()
    if names_live and supp is None:
        raise ListFail("NAMES_LIVE is true but the removal list couldn't be read: not publishing owner names")
    by_id, rows_n, no_id, dups = {}, 0, 0, set()
    for sid, own in rows:
        rows_n += 1
        if not sid:
            no_id += 1   # no ID: no name (and no removal link) for that row
            continue
        if sid in by_id:
            dups.add(sid)
            if by_id[sid] != own:
                by_id[sid] = None   # rows of one ID disagree: show neither
        else:
            by_id[sid] = own
    named = {k: v for k, v in by_id.items() if v and not no_fips(k)}   # TL2: no name on an ID without a county code
    entries, pending = [], []
    if supp is not None:
        if not isinstance(supp, dict) or supp.get("version") != 1 or not isinstance(supp.get("parcels"), list) \
                or not isinstance(supp.get("pending_noise", []), list):
            raise ListFail("removal list: unexpected format")
        for e in supp["parcels"]:
            if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"].strip() \
                    or not isinstance(e.get("county"), str):
                raise ListFail("removal list: an entry is malformed")
            entries.append((e["id"].strip(), entry_county(e["id"], e["county"])))
        for p in supp.get("pending_noise", []):
            if not isinstance(p, dict) or not isinstance(p.get("county"), str):
                raise ListFail("removal list: a pending decoy set is malformed")
            pending.append(p["county"].strip().upper())
    hidden, forms = set(), {}
    for k in by_id:
        forms.setdefault(norm_id(k), []).append(k)
    for sid, c in entries:
        match = forms.get(norm_id(sid), [])   # every parcel ID with the entry's norm_id form (RID1/NN1)
        if c == county:
            if not match:
                raise ListFail("removal list: an entry matches no parcel in the current V-series release "
                           "(fail closed; re-map it by hand, see the removals README)")
            hidden.update(match)   # keyed by STATEID, so every row with that ID is hidden
        elif match:
            raise ListFail("removal list: an entry names another county for a parcel of a built county")
    if pending:   # decoys are off (owner, Dec 2 2026; mb19): any pending set means something changed upstream
        raise ListFail("removal list: has pending decoy sets (pending_noise), but decoys are off and there should be none")
    names = {k: v for k, v in named.items() if k not in hidden}
    stats = {"rows": rows_n, "no_id": no_id, "ids": len(by_id), "dup_ids": len(dups), "named": len(named), "entries": len(entries),
             "matched": len(hidden), "pending_sets": len(pending), "shown": len(names)}
    return names, stats


# S92c: a removal-free names health signal. The named counts we publish follow the removal list, so no log may show them
# (S92); a names build that produced too few names would then pass unseen. This flag comes from the raw V12 roll alone
# (plan(rows, county, None, False): no removal list), so it says nothing about removals: a NAMES_COUNTIES county whose
# roll names no parcel, or fewer than NAMES_THIN_SHARE of its parcel IDs, is a ::warning:: naming its FIPS (the roll is
# public) and counts in the names_thin output that map-alert reports. NAMES_THIN_ACK: {FIPS: its own floor} for rolls
# map-data has looked at and accepted as thin (e.g. mostly tribal or exempt parcels): still warned, but not counted in
# names_thin while the roll names at least one parcel and stays at or above that floor, so a known-thin county doesn't
# keep the names health issue open every week, yet a roll that drops to no names
# or below its own floor is counted again (silent-failure M3). S92d / S92e: the share leaves two kinds of placeholder ID
# out of both counts (thin_stats, thin_skip): IDs without a county code (no_fips: never named, plan drops their names)
# and water / right-of-way placeholders (THIN_OPEN_PID, S92f: its own whole-word list, not the page's pidKind; the roll
# rarely names a lake or a road). Every other FIPS + letters ID (a GAP, OVERLAP, UNIDENTIFIED, COMMON or LAKESHORE
# COMMONS parcel) stays in both counts: it can carry an owner name, and a roll whose real parcel IDs turned into such
# placeholders must still read as thin.
# The map-alert names health issue is its own issue ("Map data: names health"), never the "Map data build failing"
# one. S92e: a NAMES_COUNTIES county whose roll names no parcel at all (names_none) is also counted in names_none, which
# map-alert puts in the build issue: a county with no names is a broken names build, not just a thin roll.
NAMES_THIN_SHARE = 0.5
NAMES_THIN_ACK = {
    "059": 0.04,   # Kenosha: its V12 roll redacts most owner fields ("NOT AVAILABLE"); real data (map-data, Dec 6 2026)
}


def names_thin(b, nocode=0, share=None):
    """S92c: b is plan(rows, county, None, False)'s stats (never a removal-list run). True when the raw roll names no
    parcel, or fewer than share (default NAMES_THIN_SHARE) of the parcel IDs with a county code (nocode: IDs without one,
    never named). build_county passes thin_stats (thin_skip IDs already left out) with nocode 0."""
    share = NAMES_THIN_SHARE if share is None else share
    return b["named"] == 0 or b["named"] < share * max(0, b["ids"] - nocode)


# S92f: thin_skip's own list of water / right-of-way words, each a whole word (plus ROADWAY, WATERWAY, LAKEBED,
# RIVERBED), and never an ID naming a COMMON(S) / CONDO area. It is NOT the page's list: open_pid (pidKind) matches
# WATER, LAKE and RIVER inside other words and ROAD / HWY / STREET / RAIL as prefixes (059 LAKESHORE COMMONS), fine for
# drawing but it would leave a real placeholder parcel out of the names health counts. A word missing here only counts
# that placeholder (a thinner share: fail closed); adding one to OPEN_PID doesn't add it here.
THIN_OPEN_PID = re.compile(r"\b(?:R\.?O\.?W|RIGHT[ -]?OF[ -]?WAY|ROAD(?:WAY)?S?|HWYS?|HIGHWAYS?|STREETS?|RAIL(?:ROAD|WAY)?S?|"
                           r"RR|WATER(?:WAYS?)?|HYDRO|LAKES?|LAKEBEDS?|RIVERS?|RIVERBEDS?|CREEKS?|SPRINGS?|FLOWAGES?|PONDS?|"
                           r"CHANNELS?|BOGS?)\b")
THIN_COMMON_PID = re.compile(r"\bCOMMONS?\b|\bCONDO")   # a condo / subdivision commons is land, whatever its name says


def thin_skip(pid):
    """Pure (S92e): an ID names health leaves out of both counts: no county FIPS code (no_fips) or a water / right-of-way
    placeholder (S92f: THIN_OPEN_PID, whole words; not open_pid). Other FIPS + letters placeholders (UNIDENTIFIED,
    COMMON, GAP, LAKESHORE COMMONS, ...) are counted."""
    if no_fips(pid):
        return True
    t = pid[3:].strip().upper() if PLACEHOLDER.fullmatch(pid or "") else ""
    return bool(t) and not PRIVATE_PID.search(t) and not THIN_COMMON_PID.search(t) and bool(THIN_OPEN_PID.search(t))


def thin_stats(rows, county):
    """S92d / S92e: plan(rows, county, None, False)'s stats (the raw roll, never a removal list) over the rows whose ID
    isn't left out by thin_skip, for names_thin / thin_acked / names_none. Rows without an ID stay out of the ID count as
    in plan."""
    return plan(((sid, own) for sid, own in rows if not thin_skip(sid)), county, None, False)[1]


def thin_acked(b, nocode, fips):
    """S92c / M3: a thin roll map-data accepted (NAMES_THIN_ACK) that still names a parcel and is at or above its own
    floor. False for a roll with no names at all, so an acknowledgement never hides a county gone blank."""
    return fips in NAMES_THIN_ACK and b["named"] > 0 and not names_thin(b, nocode, NAMES_THIN_ACK[fips])


# S92c: with several counties a county's failed names check prints a reason code, never verify_names' own words (one of
# them says a removed parcel still has a name). Only removal-free checks get a code. Every check a removal or the list
# can trip (a removed parcel that kept its name, a named set that isn't "agreeing minus removals", no list, pending
# decoys) and anything unknown reads just "the names checks failed" (NAMES_ERR_GENERIC; S95: a shared code was no
# cover, since in practice only the removal check could fail under it). check.py: every verify_names message is in
# exactly one of the two, and every message naming removals, decoys or hidden parcels prints the plain words.
NAMES_ERR_CODES = {
    "names check: a V12 address field is read": "address-field",
    "names check: not valid JSON": "json",
    "names check: not a canonical {parcel ID: [name, name2?]} object": "canonical",
    "names check: an entry isn't a parcel ID of this county": "unknown-id",
    "names check: an entry isn't [name] or [name, name2] (no other fields)": "entry-shape",
    "names check: a blank, redacted or unnormalized name": "unnormalized",
    "names check: a name that doesn't match every row of its parcel ID": "row-mismatch",
}
NAMES_ERR_GENERIC = (
    "names check: no removal list (names need one, even an empty one)",
    "names check: the removal list has pending decoy sets, but decoys are off (mb19)",
    "names check: a removed (or decoy) parcel still has a name",
    "names check: the named parcels aren't exactly the agreeing named parcels minus removals",
)


def names_err_said(msg):
    """S92c: what a several-county log says for a county's failed names check (msg: its Fail message)."""
    code = NAMES_ERR_CODES.get(str(msg or ""))
    return f"the names checks failed (reason: {code})" if code else "the names checks failed"


def gated(s):
    """S92c: a county's carried log line whose presence depends on the removal list (it comes from the ownership / names
    API build, which a removal-list problem skips in just the county the problem is in). print_lines prints it only when
    the numeric totals print too; a plain string (e.g. a basemap warning) always prints."""
    return {"k": "gated", "s": str(s)}


def names_bytes(names):
    """The names file exactly as published: {STATEID: [name, name2?]}, sorted, compact, UTF-8."""
    return json.dumps(names, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


REDACTED = re.compile(r"NOT AVAILABLE|^UNKNOWN|\bUNKNOWN\b|^SEE(?![A-Z])|^X{3,}(?![A-Z])|^(OWNER UNKNOWN|NO OWNER NAME|PRIVATE|PRIVATE OWNERS|REDACTED)$", re.I)


def verify_names(b, rows, county, supp):
    """Independent privacy re-check of a names file before it's published (every live build and the names dry run),
    worked out again from the raw rows and the removal list rather than trusting plan(). Pure; raises Fail (never
    quoting an ID or a name). Returns counts: names, hidden (removal-list entries that hid a parcel here), entries,
    pending (decoy sets), private (parcel IDs without a name), dup_ids (IDs on several rows), dup_hidden (of those, IDs
    whose rows disagree, so no name)."""
    if any("ADRESS" in f or "ADDRESS" in f for f in V12_FIELDS):
        raise Fail("names check: a V12 address field is read")
    if not isinstance(supp, dict):
        raise Fail("names check: no removal list (names need one, even an empty one)")
    county = county.upper()
    try:
        o = json.loads(b.decode("utf-8"))
    except ValueError:
        raise Fail("names check: not valid JSON") from None
    if not isinstance(o, dict) or names_bytes(o) != b:
        raise Fail("names check: not a canonical {parcel ID: [name, name2?]} object")
    by_id = {}
    for sid, own in rows:
        if sid:
            by_id.setdefault(sid, []).append(own)
    # Every listed ID that is a parcel of this county is hidden here, whatever county the entry names (its own match,
    # not plan()'s host-county mapping: plan() already refuses an entry naming another county unless it's a LAST3 host
    # county name, so this is a superset, and a slip in that mapping can't pass both checks the same way).
    # Matched on norm_id, like plan() and the removals service (RID1/NN1): an entry with collapsed spaces still hides.
    listed = {norm_id(e.get("id", "")) for e in supp.get("parcels", []) if isinstance(e, dict)}
    hidden = {k for k in by_id if norm_id(k) in listed}
    if supp.get("pending_noise"):
        raise Fail("names check: the removal list has pending decoy sets, but decoys are off (mb19)")
    for k, v in o.items():
        if k not in by_id:
            raise Fail("names check: an entry isn't a parcel ID of this county")
        if k in hidden:
            raise Fail("names check: a removed (or decoy) parcel still has a name")
        if not isinstance(v, list) or not 1 <= len(v) <= 2 or not all(isinstance(x, str) for x in v):
            raise Fail("names check: an entry isn't [name] or [name, name2] (no other fields)")
        if any(not x or x != " ".join(x.split()) or REDACTED.search(x) for x in v):
            raise Fail("names check: a blank, redacted or unnormalized name")
        if any(own != v for own in by_id[k]):
            raise Fail("names check: a name that doesn't match every row of its parcel ID")
    # TL2: an ID without a county code (no_fips) is never named: the page shows no owner and offers no removal for it.
    agree = {k for k, owns in by_id.items() if owns[0] and all(x == owns[0] for x in owns) and not no_fips(k)}
    if set(o) != agree - hidden:
        raise Fail("names check: the named parcels aren't exactly the agreeing named parcels minus removals")
    dups = {k for k, owns in by_id.items() if len(owns) > 1}
    return {"names": len(o), "hidden": len(hidden & set(by_id)), "entries": len(supp.get("parcels", [])),
            "pending": len(supp.get("pending_noise", [])), "private": len(by_id) - len(o), "dup_ids": len(dups),
            "dup_hidden": len({k for k in dups if k not in agree and any(by_id[k])})}


def names_dry_run(rows, county, supp, read_err, parcel=None, work=None, label="", errs=None, lines=None, fips=None,
                  pub_cache=None, water=None, key=""):
    """pages.yml manual-run input names_dry_run: builds the names file exactly as NAMES_LIVE=true would (plan() with
    names live + names_bytes()) and runs every privacy check on it (verify_names), in memory only: it's never written to
    the output folder, so it can't be published. With the parcel tile file (parcel) and a scratch folder
    (work) it also builds and checks the ownership layer (build_own, mb16) in that folder and deletes it. Prints counts,
    size and hash only. With several counties built, label names the county and the line leaves out how many removals
    hit it (the per-county count would tell which county a removal is in; build_all prints the total), and a removal-list
    failure (ListFail) isn't printed here but added to errs, which build_all prints once after every county. With lines
    (several counties) the PASS results go into lines as numbers ({"k": "dry" / "own-dry", ...}), and finish() prints
    only their totals: a county's own names / Private / ownership counts would place removals in it (mbC1b-2). pub_cache:
    the public union is kept there for the live build that follows (PL1f, ownership()); water: as build_own (PL2w).
    Returns pass or fail."""
    try:
        if read_err:
            raise Fail(read_err)
        names, _ = plan(rows, county, supp, True)
        b = names_bytes(names)
        v = verify_names(b, rows, county, supp)
        if parcel is not None and work is not None:
            d = work / "own-dry-run"
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            nums = {}
            try:
                _, _, line = build_own(parcel, names, rows, county, supp, d, nums=nums, fips=fips,
                                       say=(lambda s: lines.append(gated(s))) if lines is not None else print,
                                       pub_cache=pub_cache, water=water, key=key)
            except Exception as e:
                raise Fail(f"ownership lines: {where(e)}") from None
            finally:
                shutil.rmtree(d, ignore_errors=True)
            if lines is not None:
                lines.append({"k": "own-dry", **nums})
            else:
                print(f"ownership dry run{label}: PASS. {line}. Not published.")
        del names
        if lines is not None:
            # S92: only removal-free counts leave the county job (see print_lines)
            lines.append({"k": "dry", "entries": v["entries"], "pending": v["pending"], "dup_ids": v["dup_ids"],
                          "dup_hidden": v["dup_hidden"]})
            return "pass"
        hid = "" if label else f", {v['hidden']} hidden in this county"
        print(f"names dry run{label}: PASS. {v['names']} parcels would show a name, {v['private']} parcel IDs Private "
              f"(blank, redacted, removed or decoy); removal list {v['entries']} entries (removals and decoys are "
              f"mixed in it and can't be told apart){hid}, {v['pending']} pending decoy "
              f"sets; {v['dup_ids']} IDs on several rows ({v['dup_hidden']} disagree: no name); names file "
              f"{len(b)} bytes ({len(gzip.compress(b))} gzip), sha256 {hashlib.sha256(b).hexdigest()}. Not published.")
        return "pass"
    except Fail as e:
        if label and isinstance(e, ListFail) and errs is not None:
            errs.append(str(e))
            return "fail"
        msg = names_err_said(e) if label else str(e)
        print(f"::error::names dry run{label}: FAILED: {msg}. With NAMES_LIVE=true this build would publish no names file "
              f"(every parcel Private).")
        return "fail"


# ---------- Ownership lines (mb16) ----------
# Rural tax parcels are mostly 40-acre quarter-quarter sections, so one owner's farm or woods is often several adjoining tax
# parcels, and their lines drew a 40-acre grid (owner, Dec 2). The ownership layer joins TOUCHING parcels whose normalized
# owner name is the same into one "property line" shape (~1 m closing like the land merge, so the same owner across a road
# stays separate). It's derived from names, so it's built and published ONLY with the names file (NAMES_LIVE true and the
# names checks passed), as its own file own-<fips>.pmtiles, which restore() drops together with the names file. Its tiles
# carry no names and no parcel IDs: only geometry and a shape number o (the tap highlight's key; taps still read the tax
# parcel). Never merged, each its own shape (so a grouping can't link a hidden parcel to its owner's named ones): parcels
# on the removal list (removals and decoys), blank / redacted / disagreeing names (anything not in the names file), public
# tax-roll classes and placeholder IDs (county FIPS + letters only: right-of-way, water, ...).
# Public land (card PL1, owner Dec 4: public land still drew as 40-acre boxes): touching parcels of the same public
# tax-roll class in PUBLIC_MERGE (state, county, federal, county forest) merge into their own "public" groups, keyed ONLY
# by that class and the county (the STATEID's FIPS prefix), never by owner text, the names file or the removal list, so
# nothing about a private or removed parcel can change a public shape, and a public and a private parcel never share one.
# Their label points carry only the class c and the county f (the page words them with publicOwner, no names lookup).
# exempt (X4: churches, schools, cemeteries, towns, ...) is owned by many different bodies: never merged, as before.
PUBLIC_CLS = {"state", "county", "fed", "cfl", "exempt", "tribal"}
PUBLIC_MERGE = ("state", "county", "fed", "cfl")
PUB_UNION_SECS = 20 * 60   # the public union's ogr2ogr time limit; past it public land is left unmerged that build
# Public land label grid (card PL2, QA PL1 O1: a merged county forest got one label at its pole, so at z14-15 inside it no
# owner label was in view). Besides its poles, a public merge group gets label points on a lattice fixed to the map: nodes
# (i x PUB_GRID_DLON, j x PUB_GRID_DLAT) (~500 m apart at 44-47 N; a phone at z15 shows ~660 m across) that lie inside one
# of its shapes and at least PUB_GRID_MIN_M from its outer edge (inside, so they don't crowd private owner labels along
# its border; PL2w lowered it from 200 m to 100 m: Vilas phone views at z14.5-15 had their nodes ~150-170 m in, and the
# page's collision rules already let an owner label win: own-label's sort key puts owner names first) and PUB_GRID_HOLE_M from its open holes (PL2v, QA O2: in Vilas lake country the lakes are holes in the
# state land, and 200 m from every lake left whole z14-15 views without a label; a point is never in a hole, so never on
# the water). A hole holding a land parcel (a private inholding: any parcel but a placeholder ID like a lake or a road,
# by its box center, land_points) keeps PUB_GRID_MIN_M, so a public label never crowds a private owner's parcel.
# Not within PUB_GRID_POLE of the steps of a pole. Each carries g = how coarse a lattice it's also on
# (0: 500 m, 1: every 2nd node = 1 km, 2: 2 km); the page shows only g >= floor(14.5 - zoom) (zoom in half steps, from
# 12.5), so labels stay ~145-290 px apart (a 390 px phone always has a column in view) and the choice never depends on
# the view (no jumps while panning). Poles and grid points also stay off basemap water (PL2w, water_index below: a lake
# inside a state tax parcel isn't a hole). Public groups only:
# owner-name groups get no grid (their label rows are owner_points()'s, OL6), and grid points never reach the names
# API shards.
PUB_GRID_DLON, PUB_GRID_DLAT = 0.00625, 0.0045
PUB_GRID_LEVELS = 2
PUB_GRID_MIN_M = 100       # PL2w (QA, Vilas): 200 m left phone views at z14.5-15 without a label (nodes ~150-170 m in)
PUB_GRID_HOLE_M = 70       # from an open hole's edge (no land parcel in it); above grid_ok's GRID_OK_M check
GRID_OK_M = 50             # grid_ok's own, coarser distance from a shape's edges (independent of PUB_GRID_MIN_M)
PUB_GRID_LAND_M = 200      # from a hole holding a land parcel (a private inholding): PL2v's distance, kept by PL2w
PUB_LAND_CELL = 0.01       # degrees: the land_points index cell
# PL2v: placeholder IDs that aren't land (the page's pidKind 'row' / 'water' words); other placeholders such as
# 053UNIDENTIFIED are normal parcels to the page, so they count as land (full distance).
OPEN_PID = re.compile(r"\bR\.?O\.?W\b|RIGHT[ -]?OF[ -]?WAY|\bROAD|\bHWY|HIGHWAY|\bSTREET|\bRAIL|\bRR\b|WATER|HYDRO|LAKE|RIVER|"
                      r"\b(?:CREEKS?|SPRINGS?|FLOWAGES?|PONDS?|CHANNELS?|BOGS?)\b")
PRIVATE_PID = re.compile(r"\bPVT\b|\bPRIVATE\b")   # a private road ("ROW PVT", Langlade) is land, as on the page
PUB_GRID_POLE = 0.35       # x the lattice step: no grid node this close to one of the group's pole labels (PL2w: was 0.6,
                           # which with lakes and edges around left a Vilas z15 view without either; ~170 m)
PUB_GRID_CAND = 60000      # lattice nodes looked at per polygon; past it only every 2nd (4th, ...) node is (g >= 1, ...)
# PL3 (QA 2026-12-07, Northern Highland State Forest): a node in a lake, near a shore or with too little room left whole
# phone views at z13.5-15 without a label (a z13.5 view 97 % state land held no g >= 1 point). A node whose own spot
# fails, or has less room than PUB_GRID_WANT_M for its level, takes the best spot on a sub-lattice around it instead
# (PUB_GRID_SUB steps per lattice step, at most PUB_GRID_REACH of them each way, so every spot still belongs to exactly
# one node and keeps that node's level g; best = the most room up to the level's want, then the nearest to the node).
# A big block with room keeps the regular lattice (each node at its own spot); two spots of neighbouring nodes stay
# >= (1 - 2 x REACH / SUB) of a step apart (~110 m), so labels don't pile up.
PUB_GRID_SUB = 8
PUB_GRID_REACH = 3
# The room a level-0 / level >= 1 grid point looks for: what the page needs at the lowest zoom that level shows
# (z14 / z13; lblFit or the widest public text, Trempealeau County Forest, ~78 px at z13 = ~270 m at 44 N).
PUB_GRID_WANT_M = (140, 280)
PUB_GRID_SEP = 0.5   # lattice steps: a moved spot keeps this far from the spots of its neighbouring nodes when it can
PUB_GRID_OFFS = sorted(((a, b) for a in range(-PUB_GRID_REACH, PUB_GRID_REACH + 1)
                        for b in range(-PUB_GRID_REACH, PUB_GRID_REACH + 1) if a or b), key=lambda o: (o[0] ** 2 + o[1] ** 2, o))
PUB_GRID_OFFS_COARSE = [o for o in PUB_GRID_OFFS if abs(o[0]) in (0, PUB_GRID_REACH) and abs(o[1]) in (0, PUB_GRID_REACH)]
PUB_GRID_MOVES = 2 * 10 ** 6   # sub-lattice spots looked at per county at most (~45-200 us each), then coarser / none
PUB_GRID_MAX = 40000       # grid points per public group at most (~10,000 km2, over twice Wisconsin's biggest county)
PUB_GRID_ERRORS = (ArithmeticError, LookupError, ValueError, TypeError)   # skip one group's grid, never the layer
PLACEHOLDER = re.compile(r"\d{3}\s*[A-Z][A-Z .&/'\u2019-]*", re.I)   # an apostrophe too (Vilas: a lake name)


NO_FIPS = re.compile(r"\d{3}")


def no_fips(pid):
    """Pure (TL2, QA 2026-12-05 M1): an ID whose three-digit start isn't a Wisconsin county FIPS code (Menominee's "999"
    forest parcel): not a county tax parcel number. Like a FIPS + letters placeholder it never merges by owner or class,
    never gets a label, a names API entry or an ids index entry, and the page shows no owner and no removal link on it.
    (Every real STATEID starts with three digits; the page's noFips is the same rule.)"""
    pid = str(pid or "").strip()
    return bool(NO_FIPS.match(pid)) and pid[:3] not in WI_FIPS


def placeholder_id(pid):
    """Pure: a placeholder ID: county FIPS + letters only (PLACEHOLDER) or no county FIPS code at all (no_fips)."""
    return bool(PLACEHOLDER.fullmatch(pid or "")) or no_fips(pid)


# Tribal land (card TL1, R&D 2026-12-05): trust land is held by the United States, so on the tax roll it's federal (X1) or
# exempt (X4), and Menominee's is a TRIBAL placeholder ID. Merged as federal public land it drew and labelled "United States",
# which reads as public land. parcel_list() gives such a parcel the class "tribal" (in PUBLIC_CLS, not in PUBLIC_MERGE): never
# merged by name or by class, no label point, no public label grid, so no "United States" shape or label on it. Tribal =
# federal / exempt class or a TRIBAL placeholder (not a water / right-of-way one), with its inside point (box center, else
# pole) inside a reservation or off-reservation trust area of data/wi-tribal.json (tools/make_tribal.py). The boundary alone
# never decides (it's statistical, not a parcel map); the page adds its own check (no federal land layer under the tap).
# TL2 (QA 2026-12-05): exempt (X4) parcels are churches, schools and town parks as often as trust land (Oneida: all 7
# sampled exempt parcels), so exempt counts only in a wholly tribal reservation (TRIBAL_WHOLE: Menominee County is the
# Menominee Reservation); elsewhere it stays an exempt parcel with the page's "inside the reservation" note. That applies
# to Lac du Flambeau's exempt parcels too (R&D's spec doesn't say they're trust land). An ID without a county FIPS code
# (no_fips: Menominee's "999" forest parcel) counts like a TRIBAL placeholder. Holes in a reservation are ignored for
# these parcels (tribal_at outer=True): a federal parcel in a TIGER hole is trust land, not "United States" public land.
TRIBAL_CLS = ("fed",)
TRIBAL_WHOLE = {"Menominee"}
TRIBAL_PID = re.compile(r"\d{3}\s*(?:[A-Z .&/'\u2019-]*[ .&/'\u2019-])?TRIBAL(?![A-Z])[A-Z .&/'\u2019-]*", re.I)
TRIBAL_FILE = ROOT / "data" / "wi-tribal.json"
_TRIBAL = {}


def tribal_areas(path=None):
    """[(nation, kind, rings [[(lon, lat)]], bbox, outer rings)] from data/wi-tribal.json (cached; outer = the rings no
    other ring of the area holds). Raises Fail if it can't be read."""
    path = Path(path or TRIBAL_FILE)
    if path not in _TRIBAL:
        try:
            out = []
            for n, k, enc in json.loads(path.read_text(encoding="utf-8"))["areas"]:
                rings = []
                for a in enc:
                    x, y, r = a[0], a[1], [(a[0] / 1e5, a[1] / 1e5)]
                    for i in range(2, len(a), 2):
                        x, y = x + a[i], y + a[i + 1]
                        r.append((x / 1e5, y / 1e5))
                    rings.append(r)
                P = [q for r in rings for q in r]
                outer = [r for i, r in enumerate(rings) if outer_ring(i, rings)]
                out.append((str(n), k, rings, (min(q[0] for q in P), min(q[1] for q in P), max(q[0] for q in P), max(q[1] for q in P)),
                            outer))
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            raise Fail(f"tribal land boundaries unreadable ({type(e).__name__})")
        _TRIBAL[path] = out
    return _TRIBAL[path]


def outer_ring(i, rings):
    """Pure (TL2): is ring i an outer ring of its area (not a hole)? The page's rule exactly: of 3 sample vertices (at 0,
    1/3 and 2/3 of the ring), fewer than 2 lie inside another ring (a hole touching its outer ring at a vertex still
    counts as a hole)."""
    Q = rings[i]
    inside = 0
    for t in range(3):
        q = Q[(t * (len(Q) - 1)) // 3]
        inside += any(j != i and _in_ring(q[0], q[1], S) for j, S in enumerate(rings))
    return inside < 2


def tribal_hit(x, y, areas):
    """Pure (TL2): (nation, kind, hole) at (lon x, lat y), ranked like the page's tribalAt: an even-odd hit first (a
    reservation over trust land), then a spot only inside an area's outer boundary (in a hole: hole True); None outside."""
    best, rk = None, 0
    for a in areas:
        n, k, rings, b = a[0], a[1], a[2], a[3]
        if not (b[0] <= x <= b[2] and b[1] <= y <= b[3]):
            continue
        c = sum(_in_ring(x, y, r) for r in rings) % 2
        r = (4 if k == "r" else 3) if c else (2 if k == "r" else 1) if any(_in_ring(x, y, q) for q in a[4]) else 0
        if r > rk:
            best, rk = (n, k, not c), r
    return best


def tribal_at(x, y, areas, outer=False):
    """Pure: the nation whose reservation / trust area holds (lon x, lat y) (even-odd over its rings), or ''. outer: inside
    an area's outer boundary, holes ignored (TL2). Ranked like the page (tribal_hit)."""
    h = tribal_hit(x, y, areas)
    return h[0] if h and (outer or not h[2]) else ""


def inside_point(geom):
    """Pure: one point inside a parcel's first polygon: its box center if that's inside, else its pole; None if empty."""
    for poly in polygons(geom)[:1]:
        if poly and len(poly[0]) >= 4:
            xs, ys = [q[0] for q in poly[0]], [q[1] for q in poly[0]]
            x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if _in_ring(x, y, poly[0]) and not any(_in_ring(x, y, h) for h in poly[1:]):
                return x, y
            return tuple(label_point(poly))
    return None


def tribal_nation(pid, cls, geom, areas):
    """Pure (TL1 / TL2): the nation if this parcel feature is tribal land, else '': inside an area's outer boundary and
    federal class, a TRIBAL placeholder or an ID without a county FIPS code (any class), or exempt class in a wholly
    tribal reservation (TRIBAL_WHOLE, kind r); never a water / right-of-way placeholder."""
    pid = str(pid or "").strip()
    if not (cls in TRIBAL_CLS or cls == "exempt" or TRIBAL_PID.fullmatch(pid) or no_fips(pid)) or open_pid(pid):
        return ""
    pt = inside_point(geom)
    h = tribal_hit(pt[0], pt[1], areas) if pt else None
    if not h:
        return ""
    if cls == "exempt" and not (TRIBAL_PID.fullmatch(pid) or no_fips(pid)) and not (h[0] in TRIBAL_WHOLE and h[1] == "r"):
        return ""   # exempt counts only inside a wholly tribal reservation (not its off-reservation trust land)
    return h[0]


def owner_key(own):
    """Pure: the grouping key of an owner list: upper case, punctuation to spaces, whitespace collapsed, names joined."""
    return "|".join(" ".join(re.sub(r"[^\w&]+", " ", x.upper()).split()) for x in own)


def hidden_ids(supp, county):
    """Pure: STATEIDs the removal list hides in this county (removals and decoys alike), as an IdSet: `pid in` matches
    on norm_id, the same way plan() and verify_names() match (RID1/NN1)."""
    county = county.upper()
    return IdSet(str(e.get("id", "")).strip() for e in (supp or {}).get("parcels", [])
                 if isinstance(e, dict) and entry_county(e.get("id"), e.get("county")) == county)


def public_key(pid, cls, fips):
    """Pure: the public merge key (class, county FIPS) of a parcel of a PUBLIC_MERGE class with a real (non-placeholder)
    ID of the built county fips (its STATEID prefix), else None (also with no fips). Built from the tax-roll class and the
    ID's prefix only (PL1)."""
    if pid and fips and cls in PUBLIC_MERGE and not placeholder_id(pid) and pid[:3] == fips:
        return cls, fips
    return None


def merge_block(pid, cls, names, hidden):
    """Pure: why a parcel feature may never merge by owner name ('private', 'public', 'placeholder'), or '' if it may.
    'private' covers no ID, blank / redacted / disagreeing names, removals and decoys alike (counted together, so the log
    reveals nothing new). Parcels of a PUBLIC_MERGE class still merge, by class (public_key, PL1)."""
    if not pid or pid in hidden or not names.get(pid):
        return "private"
    if placeholder_id(pid):
        return "placeholder"
    if cls in PUBLIC_CLS:
        return "public"
    return ""


def ownership_groups(parcels, names, hidden, fips=None):
    """Pure. parcels: [(pid, cls)] per parcel feature in file order. names: the names file's dict (plan() with names live,
    removals applied). hidden: hidden_ids(). Returns (groups, stats): groups = [(merge, [feature index, ...])], every
    feature in exactly one group; merge is True (one owner name), "public" (one PUBLIC_MERGE class in one county, decided
    before and without names / hidden: PL1) or False (never merged); only merge groups go through the union (and only
    their touching members join). fips: the built county (no public groups without it)."""
    groups, at, why, pub = [], {}, {"private": 0, "public": 0, "placeholder": 0}, 0
    exempt = phid = 0   # S92: the log's never-merged counts, from the ID and the tax-roll class only (no names, no list)
    for i, (pid, cls) in enumerate(parcels):
        pk = public_key(pid, cls, fips)
        if pid and placeholder_id(pid):
            phid += 1
        elif pid and cls in PUBLIC_CLS and not pk:
            exempt += 1
        if pk:
            pub += 1
            if pk not in at:
                at[pk] = len(groups)
                groups.append(("public", []))
            groups[at[pk]][1].append(i)
            continue
        r = merge_block(pid, cls, names, hidden)
        if r:
            why[r] += 1
            groups.append((False, [i]))
            continue
        k = "n:" + owner_key(names[pid])
        if k not in at:
            at[k] = len(groups)
            groups.append((True, []))
        groups[at[k]][1].append(i)
    return groups, {"parcels": len(parcels), "multi": sum(1 for m, ix in groups if m is True and len(ix) > 1),
                    "pub": pub, "pubmulti": sum(1 for m, ix in groups if m == "public" and len(ix) > 1), **why,
                    "exempt": exempt, "phid": phid}


def plain_groups(parcels, fips=None):
    """Pure (S126A, unmerged mode): the grouping the public own file is drawn from when owner merging is off. Worked out
    from each parcel's ID and tax-roll class ALONE: the public merge groups (public_key, PL1) and every other parcel on
    its own. It takes no names and no removal list, so nothing a name or a removal changes can reach the file."""
    groups, at = [], {}
    for i, (pid, cls) in enumerate(parcels):
        pk = public_key(pid, cls, fips)
        if pk is None:
            groups.append((False, [i]))
            continue
        if pk not in at:
            at[pk] = len(groups)
            groups.append(("public", []))
        groups[at[pk]][1].append(i)
    return groups


OWN_MERGE_VAR = "OWN_MERGE"   # the repo variable (step env:); merging needs exactly "true"


def own_merged(supp, key):
    """The R1-auto gate (S126A, owner Dec 10), one decision per build, the same in every county: may the public own
    file draw same-owner touching parcels as one shape? Only when the repo variable OWN_MERGE is exactly "true" AND this
    build read the removal list with a version key AND the WHOLE list holds 0 entries and 0 pending sets. Never this
    county's share of the list: a per-county gate would switch one county at a time and so place a removal in it.
    Anything else (unset, "True", "1", no key, a list of another shape) is unmerged. So no public file ever holds a
    removal next to an owner merge. Reads the environment; otherwise pure."""
    if os.environ.get(OWN_MERGE_VAR) != "true" or not key or not isinstance(supp, dict):
        return False
    entries, pending = supp.get("parcels"), supp.get("pending_noise", [])
    return isinstance(entries, list) and isinstance(pending, list) and len(entries) == 0 and len(pending) == 0


def verify_ownership(groups, parcels, rows, county, supp, fips=None, drawn=False, key=""):
    """Independent privacy re-check of the ownership grouping before anything is built from it (live builds and the names
    dry run), worked out again from the raw rows and the removal list rather than trusting plan() / ownership_groups().
    drawn=True (S126A): groups is the grouping the PUBLIC own file is drawn from. This check then works the R1-auto
    rule out again by itself, from the whole list and the variable (never from own_merged()'s answer): any owner-name
    group while the list holds an entry or a pending set, was read without a version key (key), or OWN_MERGE isn't
    exactly "true", raises, and the county gets no own file. Pure but for that variable; raises Fail (never quoting an
    ID or a name)."""
    if not isinstance(supp, dict):
        raise Fail("ownership check: no removal list (ownership lines need one, like names)")
    if drawn and any(m is True for m, _ in groups):
        listed = [supp.get(k, []) for k in ("parcels", "pending_noise")]
        if os.environ.get(OWN_MERGE_VAR) != "true" or not key or "parcels" not in supp \
                or any(not isinstance(x, list) or x for x in listed):
            raise Fail("ownership check: an owner-name merge group in the public own file while owner merging is off "
                       "(OWN_MERGE isn't true, or the removal list isn't empty)")
    by_id = {}
    for sid, own in rows:
        if sid:
            by_id.setdefault(sid, []).append(own)
    hidden = hidden_ids(supp, county)
    if sorted(i for _, ix in groups for i in ix) != list(range(len(parcels))):
        raise Fail("ownership check: every parcel feature must be in exactly one group")
    for merge, ix in groups:
        if merge is False:
            if len(ix) != 1:
                raise Fail("ownership check: an unmerged group has more than one parcel")
            continue
        if merge == "public":   # PL1: one public class in one county, decided from the tax roll alone (no names)
            pks = {public_key(*parcels[i], fips) for i in ix}
            if not ix or None in pks or len(pks) != 1 or next(iter(pks))[1] != fips:
                raise Fail("ownership check: a public merge group holds a private, exempt, placeholder or no-ID parcel, "
                           "or mixes classes or counties")
            continue
        if merge is not True:
            raise Fail("ownership check: unknown group kind")
        keys = set()
        for i in ix:
            pid, cls = parcels[i]
            owns = by_id.get(pid) or [None]
            if not pid or pid in hidden:
                raise Fail("ownership check: a removed (or decoy) parcel is in a merge group")
            if not owns[0] or any(o != owns[0] for o in owns) or any(not x or REDACTED.search(x) for x in owns[0]):
                raise Fail("ownership check: a parcel without one agreed, unredacted owner name is in a merge group")
            if cls in PUBLIC_CLS or placeholder_id(pid):
                raise Fail("ownership check: a public or placeholder parcel is in a merge group")
            keys.add(owner_key(owns[0]))
        if len(keys) != 1:
            raise Fail("ownership check: a merge group mixes owner names")
    pkeys = [public_key(*parcels[ix[0]], fips) for m, ix in groups if m == "public"]
    if len(set(pkeys)) != len(pkeys):
        raise Fail("ownership check: one public class of a county is split over several groups")
    return {"parcels": len(parcels), "groups": len(groups)}


def parcel_list(path, tally=None, areas=None):
    """(pid, cls) of every feature in the parcel tile file (public fields only; it has no names); cls is "tribal" for
    tribal land (TL1, tribal_nation; the tiles keep the tax-roll class). tally (a dict) gets nation -> tribal features."""
    out, areas = [], tribal_areas() if areas is None else areas
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ft = json.loads(line)
            p = ft.get("properties") or {}
            pid, cls = str(p.get("pid") or ""), p.get("cls")
            n = tribal_nation(pid, cls, ft.get("geometry"), areas) if areas else ""
            if n:
                cls = "tribal"
                if tally is not None:
                    tally[n] = tally.get(n, 0) + 1
            out.append((pid, cls))
    return out


def parcel_geoms(parcel):
    """The geometry of every feature of the parcel tile file, in file order (None for a feature without one)."""
    return [json.loads(line).get("geometry") for line in parcel.read_text(encoding="utf-8").splitlines() if line.strip()]


def union_groups(geoms, multi, work, tag="", timeout=None):
    """ST_Union each group of multi {group number: [feature index]} in one ogr2ogr run (SQLite dialect, the
    DISSOLVE_CLOSE closing), split into connected pieces: {group number: [polygon coordinates]}. GDAL sees only the
    group number. Raises on any failure."""
    if not multi:
        return {}
    tmp_in, tmp_out = work / f"own-in{tag}.geojsonl", work / f"own-out{tag}.geojsonl"
    with open(tmp_in, "w", encoding="utf-8") as f:
        for gid, ix in multi.items():
            for i in ix:
                if geoms[i]:
                    f.write(json.dumps({"type": "Feature", "properties": {"gid": gid}, "geometry": geoms[i]},
                                       separators=(",", ":")) + "\n")
    r = DISSOLVE_CLOSE
    sql = (f'SELECT ST_Buffer(ST_Union(ST_Buffer(geometry, {r})), -{r}) AS geometry, gid '
           f'FROM "{tmp_in.stem}" GROUP BY gid')
    got = {}
    try:
        run(["ogr2ogr", "-f", "GeoJSONSeq", "-dialect", "SQLite", "-sql", sql, "-lco", "COORDINATE_PRECISION=6",
             str(tmp_out), str(tmp_in)], **({"timeout": timeout} if timeout else {}))
        for line in tmp_out.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\x1e")
            if line:
                ft = json.loads(line)
                gid = (ft.get("properties") or {}).get("gid")
                if gid not in multi or gid in got:
                    raise Fail("ownership: unexpected group in the merged output")
                got[gid] = polygons(ft.get("geometry"))
    finally:
        tmp_in.unlink(missing_ok=True)
        tmp_out.unlink(missing_ok=True)
    if any(not got.get(gid) for gid, ix in multi.items() if any(geoms[i] for i in ix)):
        raise Fail("ownership: GDAL didn't return every merge group")
    return got


def owner_multi(groups):
    """Pure: {group number: [feature index]} of the owner-name groups with several parcels (the private owner union)."""
    return {gid: ix for gid, (m, ix) in enumerate(groups) if m is True and len(ix) > 1}


def member_at(pt, cand, geoms):
    """Pure (OL6): which member feature of ONE owner group a label point is on. cand: that group's feature indexes in
    ascending order (never any other parcel: a removed, blank or public parcel is in no owner group, so it can never be
    picked). The lowest-index member whose shape holds the point (even-odd over the rings of any of its polygons); if
    none holds it (the point is on a shared line, or in a gap the union closed), the member whose edge is nearest
    within OWNER_NEAR_M metres, the lowest index on a tie; else None. The fixed order keeps the shard bytes the same
    from run to run (S3CH)."""
    x, y = pt
    kx, ky = 111320 * math.cos(math.radians(y)), 110540
    px, py, near = x * kx, y * ky, None
    for i in cand:
        for poly in polygons(geoms[i]):
            if not poly or len(poly[0]) < 4:
                continue
            xs, ys = [q[0] for q in poly[0]], [q[1] for q in poly[0]]
            if (min(xs) - x) * kx > OWNER_NEAR_M or (x - max(xs)) * kx > OWNER_NEAR_M \
                    or (min(ys) - y) * ky > OWNER_NEAR_M or (y - max(ys)) * ky > OWNER_NEAR_M:
                continue
            d = _sdist(px, py, [[[q[0] * kx, q[1] * ky] for q in ring] for ring in poly])
            if d > 0:
                return i
            if -d <= OWNER_NEAR_M and (near is None or -d < near[0]):
                near = (-d, i)
    return near[1] if near else None


MEMBER_CELL = 0.002    # member_index's grid cell (degrees, ~160 x 220 m)
MEMBER_SMALL = 32      # groups up to this many members are searched whole
MEMBER_SPAN = 256      # a member whose box covers more cells than this is a candidate everywhere


def member_index(mem, geoms):
    """Pure (OL6): f(pt) -> the members of one owner group (mem: feature indexes, ascending) whose box, plus a margin
    wider than OWNER_NEAR_M, holds pt, ascending. Only a speed-up for member_at over an owner with thousands of
    parcels: the answer is the same as searching every member."""
    if len(mem) <= MEMBER_SMALL:
        return lambda pt: mem
    pad, grid, wide = 1e-4, {}, []   # 1e-4 degrees is 8-11 m: more than OWNER_NEAR_M in both directions
    for i in mem:
        b = [math.inf, math.inf, -math.inf, -math.inf]
        _walk_xy((geoms[i] or {}).get("coordinates"), b)
        if b[0] > b[2]:
            continue
        c0, r0 = math.floor((b[0] - pad) / MEMBER_CELL), math.floor((b[1] - pad) / MEMBER_CELL)
        c1, r1 = math.floor((b[2] + pad) / MEMBER_CELL), math.floor((b[3] + pad) / MEMBER_CELL)
        if (c1 - c0 + 1) * (r1 - r0 + 1) > MEMBER_SPAN:
            wide.append(i)
            continue
        for c in range(c0, c1 + 1):
            for r in range(r0, r1 + 1):
                grid.setdefault((c, r), []).append(i)
    return lambda pt: sorted(grid.get((math.floor(pt[0] / MEMBER_CELL), math.floor(pt[1] / MEMBER_CELL)), []) + wide)


def owner_points(groups, parcels, geoms, pieces):
    """Pure, PRIVATE (S126A): the owner label rows for the names API shards, [(p, lon, lat, inscribed radius m, floor)],
    never written to a map file. OL6: one row per connected piece of an owner-name group (pieces: union_groups() of
    owner_multi(); a one-parcel group: each part of its parcel) whose inscribed radius at its pole is at least
    OWNER_FLOOR_M; p = the group member the pole is on (member_at: looked up among this group's own members only, so
    the row names a parcel of this owner that the point lies on, never the group's first-listed member somewhere
    else); a pole on no member within reach, or on a member without an ID, gets no row. floor = True on each ID's
    deepest row (the first of equal ones), so an ID has exactly one floor row (shard_floors) and nearly every row is
    one: the page labels a floor point from z16 whatever its room, which is what each separately outlined lot gets. An
    ID has at most SECTION_PT_PER_NAME rows, its deepest (a parcel with more roomy parts labels only those). A
    piece's row is worked out from that piece alone (its shape and its members), so hiding a parcel changes the rows of
    the piece that held it and no other row of that owner, with one exception: a parcel with rows in two pieces (its
    parts lie apart) has ONE floor, on its deepest row, so a change to one of those pieces can move that parcel's floor
    mark to or from its row in the other (the row's ID, point and room stay). The same in merged and unmerged mode: the owner union
    always runs in private, whatever the public own file draws."""
    out = []
    for gid, (m, ix) in enumerate(groups):
        if m is not True:
            continue
        mem = [i for i in ix if geoms[i]]
        # A group without a union (one parcel) is taken part by part, as the union would give them: a two-part parcel
        # has the same rows whether or not its owner has another parcel (so hiding that other parcel changes neither).
        shapes = [[p] for p in pieces[gid]] if gid in pieces else [[p] for i in mem for p in polygons(geoms[i])]
        find, rows = member_index(mem, geoms), []
        for polys in shapes:
            cand = [label_spot(p) for p in polys if p and len(p[0]) >= 4]
            if not cand:
                continue
            pt, rad = max(cand, key=lambda c: c[1])
            if rad < OWNER_FLOOR_M:
                continue
            i = member_at(pt, find(pt), geoms)
            if i is None or not parcels[i][0]:
                continue
            rows.append((parcels[i][0], pt[0], pt[1], rad))
        # At most SECTION_PT_PER_NAME rows per parcel ID, its deepest ones (of equal ones the earlier row): what a
        # section answer may carry per named parcel (section_rows_ok), so a parcel of many roomy parts can't fail the
        # county's shards. An ID is in one group only, so this is the whole county's cap.
        by = {}
        for k, row in enumerate(rows):
            by.setdefault(row[0], []).append(k)
        keep = {k for ks in by.values() for k in sorted(ks, key=lambda k: (-rows[k][3], k))[:SECTION_PT_PER_NAME]}
        rows = [row for k, row in enumerate(rows) if k in keep]
        deep = {}
        for k, row in enumerate(rows):
            if row[0] not in deep or row[3] > rows[deep[row[0]]][3]:
                deep[row[0]] = k
        out.extend(row + (deep[row[0]] == k,) for k, row in enumerate(rows))
    return out


OWN_SHAPES_MAX = 10 ** 7   # shape numbers of one county: obase (FIPS x 10^7) + 1 .. obase + 10^7 - 1


def ownership(parcel, groups, work, parcels, obase=0, owner=None, fips=None, stats=None, say=print, pub_cache=None,
              water=None, geoms=None):
    """Writes the public own file's tile inputs from groups, the grouping it is drawn from (build_own: the owner-name
    grouping in merged mode, plain_groups() otherwise): merge groups as their unioned, connected pieces (owner-name groups
    from owner = union_groups() of owner_multi(groups), worked out by the caller; public groups unioned here), every
    other parcel copied as it is (a parcel
    with no ID gets a negative shape number: the page's own-line skips it because parcel-line already draws it,
    but a tap still outlines it through hl-own; mbC2b). Writes work/own.geojson
    (layer own: properties {o: shape number} ONLY) and work/ownpt.geojson (layer ownpt: PUBLIC land label points only,
    S126A: a public group's poles carry {c: class, f: county FIPS, d} ONLY, worded by the page, PL1, plus
    its label grid points {c, f, g: grid level, d}, public_grid, PL2; d = the inscribed radius in metres, OL1, room_m /
    grid_room). NEVER an owner label point: no feature carries a parcel ID p (owner labels come only from the names
    API, owner_points()). Raises on any failure (the caller then ships tax-parcel lines and no labels). Shape numbers start after obase (county FIPS x
    10^7 in a build: unique across counties, so a tap highlight never lights up a neighbor county's shape). fips: the built
    county (public groups, PL1); stats (a dict) gets publoose = public parcels left unmerged because their union failed; say: where that
    warning goes (build_county's, so county logs read alike). pub_cache (a dict, PL1f): the public union's result (or its
    failure) for this parcel file and public grouping is kept there and reused by a later call with the same ones (the
    names dry run and the live build in one county job union public land once; it doesn't depend on names). geoms:
    parcel_geoms(parcel) when the caller has it. Returns
    (shapes file, points file, parcel features with a shape, ownership shapes, label points)."""
    geoms = parcel_geoms(parcel) if geoms is None else geoms
    if len(geoms) != sum(len(ix) for _, ix in groups):
        raise Fail("ownership: the parcel file and the groups disagree")
    merged, loose = {}, set()
    for gid, ix in owner_multi(groups).items():
        if not isinstance(owner, dict) or (not owner.get(gid) and any(geoms[i] for i in ix)):
            raise Fail("ownership: an owner-name merge group came without its union")
        if owner.get(gid):
            merged[gid] = owner[gid]

    # Public groups (PL1: all the state / county land of a county, the biggest unions) in their own run, so if GDAL
    # can't union them only they stay unmerged and unlabelled.
    pub = {gid: ix for gid, (m, ix) in enumerate(groups) if m == "public" and len(ix) > 1}
    # PL1f: public groups are keyed by tax-roll class and county only (never names or the removal list), so the same
    # parcel file gives the same public union; reuse it (gid numbers differ between calls, the member lists don't).
    st_ = parcel.stat()
    sig = (str(parcel), st_.st_size, st_.st_mtime_ns, fips, tuple(sorted(tuple(ix) for ix in pub.values())))
    hit = pub_cache.get(sig) if pub_cache is not None else None
    try:
        if hit is None:
            got = union_groups(geoms, pub, work, "-pub", PUB_UNION_SECS)
            merged.update(got)
            if pub_cache is not None:
                pub_cache.clear()   # one entry: the dry run's result is only for the live build right after it
                pub_cache[sig] = ("ok", {tuple(pub[g]): got[g] for g in got})
        elif hit[0] == "ok":
            merged.update({g: hit[1][tuple(ix)] for g, ix in pub.items() if tuple(ix) in hit[1]})
        else:
            raise Fail(hit[1])
    except (Fail, OSError, ValueError) as e:   # GDAL failed / timed out, or bad output; anything else fails the layer
        loose = set(pub)
        for g in pub:
            merged.pop(g, None)
        if pub_cache is not None and hit is None and isinstance(e, Fail):   # GDAL's answer (a timeout too) would repeat;
            pub_cache.clear()                                                 # a disk / temp file error may not
            pub_cache[sig] = ("fail", where(e))
        say(f"::warning::ownership: public land not merged this build ({where(e)}); its tax parcels are drawn as they are")
    if stats is not None:
        stats["publoose"] = sum(len(pub[g]) for g in loose)
    dst, pts, o, n_pt, n_grid, n_drop, grid_fail = work / "own.geojson", work / "ownpt.geojson", obase, 0, 0, 0, []
    land, pole_fail, pole_cnt = None, [], {}   # land_points(), built at the first public group's grid (PL2v); dry_spots errors (PL2w)
    # OL1: grid_room errors; public label points (poles + grid) and those that can never show (can_show). All removal-free:
    # the file holds public land's points only (S126A).
    room_fail, n_pub, nofit = [], 0, 0
    move_cnt = {}   # PL3: public grid nodes past PUB_GRID_MOVES (coarse moves / not moved); public only, removal-free
    move_budget = {"left": PUB_GRID_MOVES}   # PL3: sub-lattice spots, per county (deterministic, like dry_budget)
    dry_budget = {"left": DRY_WORK}   # PL2w: work for moving public poles off water, per county (deterministic)
    with open(dst, "w", encoding="utf-8") as f, open(pts, "w", encoding="utf-8") as fp:
        for gid, (m, ix) in enumerate(groups):
            # A parcel with no ID (never merged, so alone in its group) gets a negative number: the page's parcel-line
            # already draws pid-less parcels in every county, so own-line skips o < 0 (one outline, not two), while a tap
            # still finds and outlines the shape (hl-own by o). mbC2b.
            sign = 1 if m or parcels[ix[0]][0] else -1
            shapes = ([{"type": "Polygon", "coordinates": p} for p in merged[gid]] if gid in merged
                      else [geoms[i] for i in ix if geoms[i]])
            for g in shapes:
                o += 1
                if o - obase >= OWN_SHAPES_MAX:
                    raise Fail("ownership: more shapes than one county's shape numbers")
                f.write(json.dumps(feature("own", {"o": sign * o}, g), separators=(",", ":")) + "\n")
            # Label points: PUBLIC groups only (S126A: an owner-name group gets none here, in any mode). The group's
            # deepest piece, plus every other piece with room (group_labels).
            pk = public_key(*parcels[ix[0]], fips) if m == "public" and gid not in loose else None
            if pk:
                props = {"c": pk[0], "f": pk[1]}
                polys = [polygons(g) for g in shapes]
                spots = group_spots(polys)
                if water:   # PL2w: a public pole on a lake inside the tax parcel moves to dry land (or is dropped)
                    try:
                        spots = dry_spots(polys, spots, water, dry_budget, pole_cnt)
                    except PUB_GRID_ERRORS as e:   # the poles stay where they were; counted on their own
                        pole_fail.append(where(e))
                top = max(range(len(spots)), key=lambda i: spots[i][2]) if spots else -1
                for i, (_, pt, rad) in enumerate(spots):
                    # OL1: the group's deepest pole (the one MB-L1 always labels) carries b = 1, so the page labels it
                    # from z16 even with less room than LBLFIT16 (a 5 m strip lot's only label).
                    q = dict(props, d=room_m(rad), **({"b": 1} if i == top else {}))
                    n_pub += 1
                    nofit += not can_show(q["d"], pt[1], i == top)
                    fp.write(json.dumps(feature("ownpt", q, {"type": "Point", "coordinates": pt}),
                                        separators=(",", ":")) + "\n")
                    n_pt += 1
                # PL2: a public shape's label grid (public groups only; never in the names API shards)
                # Isolated like the public union: a failure skips this group's grid only (owner shapes, owner labels and
                # the pole labels still ship), and every point is checked before it's written (grid_ok); a bad one is
                # dropped and counted, so a grid bug can't cost the whole ownership layer at verify_own_file.
                try:
                    if land is None:
                        land = land_points(parcels, geoms)
                    cand = public_grid(polys, [s[1] for s in spots], land, water, move_cnt, move_budget,
                                       moves=water is not None)
                    if len(cand) > PUB_GRID_MAX:
                        raise ValueError("too many grid points")
                    ok = grid_ok(polys, cand, water)
                except PUB_GRID_ERRORS as e:
                    cand, ok = [], []
                    grid_fail.append(where(e))
                try:   # OL1: a room failure keeps the checked points with grid_ok's guaranteed GRID_OK_M
                    room = grid_room(polys, [pt for pt, _ in ok], water)
                except PUB_GRID_ERRORS as e:
                    room = [GRID_OK_M] * len(ok)
                    room_fail.append(where(e))
                # PL3: a grid point always has GRID_OK_M of room (grid_ok checked it); less means the two disagree:
                # dropped and counted, never written (verify_own_file would fail the whole layer on it)
                keep = [(q, d) for q, d in zip(ok, room) if type(d) is int and d >= GRID_OK_M]
                n_drop += len(cand) - len(keep)
                for (pt, g), d in keep:
                    n_pub += 1
                    nofit += not can_show(d, pt[1])
                    fp.write(json.dumps(feature("ownpt", dict(props, g=g, d=d), {"type": "Point", "coordinates": pt}),
                                        separators=(",", ":")) + "\n")
                    n_pt += 1
                    n_grid += 1
    if grid_fail or n_drop:
        say(f"::warning::ownership: public land label grid: {len(grid_fail)} land groups skipped"
            + (f" ({grid_fail[0]})" if grid_fail else "") + f", {n_drop} points dropped by the check this build; "
            "their pole labels still show")
    if move_cnt.get("coarse") or move_cnt.get("unmoved"):
        say(f"::warning::ownership: public land label grid: {move_cnt.get('coarse', 0)} nodes moved on the coarse ring and "
            f"{move_cnt.get('unmoved', 0)} not moved this build (over PUB_GRID_MOVES); views there may miss a public label")
    if pole_cnt.get("nobudget"):
        say(f"::warning::ownership: public land labels: {pole_cnt['nobudget']} poles near water not moved this build "
            "(over the DRY_WORK budget); those on the water were dropped")
    if pole_fail:
        say(f"::warning::ownership: public land labels: {len(pole_fail)} land groups' poles not checked against water "
            f"({pole_fail[0]}); they stay where they were this build")
    if room_fail:
        say(f"::warning::ownership: public land label grid: {len(room_fail)} land groups' label room not measured "
            f"({room_fail[0]}); their grid points get {GRID_OK_M} m this build")
    if n_pub and nofit * 2 > n_pub:
        say(f"::warning::ownership: {nofit} of {n_pub} public land label points have too little room to ever show on the "
            "map (OL1 d values look wrong)")
    if stats is not None:
        stats["roomfail"], stats["nofit"], stats["pubpoints"] = len(room_fail), nofit, n_pub
        stats["pubgrid"], stats["gridfail"] = n_grid, len(grid_fail) + n_drop + len(pole_fail)
        stats.update({"polemove": pole_cnt.get("moved", 0), "poledrop": pole_cnt.get("dropped", 0),
                      "polenobudget": pole_cnt.get("nobudget", 0), "gridcoarse": move_cnt.get("coarse", 0),
                      "gridunmoved": move_cnt.get("unmoved", 0)})
    # The bound: never more shapes than parcel pieces (a union can't add pieces; a multi-part parcel kept as is is one shape).
    verify_own_file(dst, pts, sum(max(1, len(polygons(g))) for g in geoms if g),
                    {public_key(*parcels[ix[0]], fips) for gid, (m, ix) in enumerate(groups) if m == "public" and gid not in loose})
    return dst, pts, sum(1 for g in geoms if g), o - obase, n_pt   # parcels incl. no-ID ones (counted as private)


def _sdist(x, y, poly):
    """Pure: signed distance from (x, y) to the polygon's edges (positive inside, even-odd over all rings)."""
    inside, d2 = False, float("inf")
    for ring in poly:
        for i in range(len(ring) - 1):
            (ax, ay), (bx, by) = ring[i][:2], ring[i + 1][:2]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
            dx, dy = bx - ax, by - ay
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
            d2 = min(d2, (ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2)
    return (1 if inside else -1) * d2 ** 0.5


def label_point(poly, steps=4000, dist=None):
    """Pure: the pole of inaccessibility of a polygon (the "polylabel" cell search): the inside point farthest from every
    edge, so an owner label sits well inside its shape. Precision 1/200 of the shape's size; at most `steps` cells.
    dist: another 1-Lipschitz signed distance to maximize instead of _sdist (PL2w: also away from basemap water)."""
    dist = dist or (lambda x, y: _sdist(x, y, poly))
    import heapq
    xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    w, h = x1 - x0, y1 - y0
    cell = max(min(w, h), max(w, h) / 64)   # a sliver doesn't start with thousands of cells (the search still refines)
    if min(w, h) <= 0:
        return [round(x0, 6), round(y0, 6)]
    prec, heap = max(w, h) / 200, []

    def push(x, y, hh):
        d = dist(x, y)
        heapq.heappush(heap, (-(d + hh * 2 ** 0.5), d, x, y, hh))

    for cx in range(int(w / cell) + 1):
        for cy in range(int(h / cell) + 1):
            push(x0 + (cx + .5) * cell, y0 + (cy + .5) * cell, cell / 2)
    best = (dist(x0 + w / 2, y0 + h / 2), x0 + w / 2, y0 + h / 2)
    n = 0
    while heap and n < steps:
        mx, d, x, y, hh = heapq.heappop(heap)
        n += 1
        if d > best[0]:
            best = (d, x, y)
        if -mx - best[0] <= prec:
            continue
        hh /= 2
        for dx in (-hh, hh):
            for dy in (-hh, hh):
                push(x + dx, y + dy, hh)
    return [round(best[1], 6), round(best[2], 6)]


def label_spot(poly, water=None):
    """Pure: (label point [lon, lat], inscribed radius in metres) of one polygon. The pole of inaccessibility is searched
    in local metres (longitude scaled by cos(latitude)), so the label is centered on the ground, not in degree space.
    water (PL2w, water_index()): the point is also kept off basemap water (radius = distance to the shape's edges or
    the water, whichever is nearer)."""
    xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
    kx, ky = 111320 * math.cos(math.radians((min(ys) + max(ys)) / 2)), 110540
    proj = [[[p[0] * kx, p[1] * ky] for p in ring] for ring in poly]
    dist = None
    if water:
        wet = []
        for w in water_near(water, min(xs), min(ys), max(xs), max(ys)):
            pw = [[[q[0] * kx, q[1] * ky] for q in ring] for ring in w]
            wx, wy = [q[0] for q in pw[0]], [q[1] for q in pw[0]]
            wet.append((min(wx), min(wy), max(wx), max(wy), pw))
        if wet:
            dist = lambda x, y: min(_sdist(x, y, proj), _wdist(x, y, wet))   # noqa: E731 (both 1-Lipschitz, so is the min)
    x, y = label_point(proj, steps=DRY_STEPS if dist else 4000, dist=dist)
    return [round(x / kx, 6), round(y / ky, 6)], max(0.0, (dist or (lambda a, b: _sdist(a, b, proj)))(x, y))


def group_labels(shapes):
    """Pure. shapes: one merge group's shapes, each a list of polygons (a kept multi-part parcel is one shape with several).
    Returns [(shape index, point)]: one point per shape at its deepest polygon's label spot, only for shapes whose inscribed
    radius there is >= LABEL_MIN_M, plus always the group's deepest shape (if >= LABEL_FLOOR_M), so slivers never get a
    label on a property line and every labelled owner keeps one label (MB-L1)."""
    return [(k, pt) for k, pt, _ in group_spots(shapes)]


def group_spots(shapes):
    """group_labels() with each point's inscribed radius in metres: [(shape index, point, radius)] (the names API orders
    label points by it, NA4)."""
    spots = []
    for k, polys in enumerate(shapes):
        cand = [label_spot(p) for p in polys if p and len(p[0]) >= 4]
        if cand:
            spots.append((k,) + max(cand, key=lambda s: s[1]))
    if not spots:
        return []
    top = max(spots, key=lambda s: s[2])
    return [(k, pt, r) for k, pt, r in spots if r >= LABEL_MIN_M or (k == top[0] and r >= LABEL_FLOOR_M)]


def can_show(d, lat, top=False):
    """Pure (OL1): whether a label point of room d (metres) at latitude lat can ever pass the page's room rule
    (ROOM_FIT_PX at ROOM_TOP_Z); a group's floor point (top) always can."""
    return top or 2 * d * 2 ** ROOM_TOP_Z / (78271.517 * math.cos(math.radians(lat))) >= ROOM_FIT_PX


def room_m(r):
    """Pure (OL1): a label point's d: its inscribed radius r in whole metres, 0..ROOM_MAX_M."""
    return int(max(0, min(round(r), ROOM_MAX_M)))


def grid_room(shapes, pts, water=None):
    """Pure (OL1, PL3): each public label grid point's d: its distance in metres to the nearest edge (holes included) of
    the group's polygon it lies in (the largest, if overlapping shapes hold it: raw parcels when the union failed),
    capped at ROOM_MAX_M, rounded down; with water (PL2w, water_index()) also no
    farther than its distance to basemap water (a lake inside a public tax parcel isn't a hole); 0 outside every
    polygon or on the water. [d] in the order of pts. Uses the bucketed _edge_dist, so big merged forests stay fast."""
    room = [0] * len(pts)
    for polys in shapes:
        for poly in polys:
            if not poly or len(poly[0]) < 4:
                continue
            xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            kx, ky = 111320 * math.cos(math.radians((y0 + y1) / 2)), 110540
            idx = {}
            for n, pt in enumerate(pts):
                if x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1:
                    idx.setdefault((pt[0] * kx, pt[1] * ky), []).append(n)
            if not idx:
                continue
            proj = [[[p[0] * kx, p[1] * ky] for p in ring] for ring in poly]
            for q, dist in zip(idx, _edge_dist(proj, list(idx), ROOM_MAX_M, ROOM_CELL_M)):
                for n in idx[q]:
                    room[n] = max(room[n], math.floor(dist or 0))
    if water:
        for n, pt in enumerate(pts):
            if room[n]:
                room[n] = max(0, min(room[n], math.floor(shore_m(water, pt[0], pt[1], room[n]))))
    return room


def _edge_dist(poly, nodes, cap, cell, outside=False):
    """Pure (PL3): for each node (x, y) its distance to the nearest edge of poly's rings (same plane units), capped at cap,
    or None if it isn't inside poly (even-odd over its rings); with outside, minus that distance instead of None. Edges are bucketed in cell-sized squares (the cells of
    points every cell / 2 along each edge: an edge point at distance D has one within D + cell / 4) and cell-high rows
    (the ray cast); the search widens ring by ring until no unseen cell can hold a nearer edge."""
    cells, rows, edges = {}, {}, []
    for ring in poly:
        for a, b in zip(ring, ring[1:]):
            e = (a[0], a[1], b[0], b[1])
            k = len(edges)
            edges.append(e)
            y0, y1 = sorted((e[1], e[3]))
            for cy in range(math.floor(y0 / cell), math.floor(y1 / cell) + 1):
                rows.setdefault(cy, []).append(k)
            n = max(1, math.ceil(math.hypot(e[2] - e[0], e[3] - e[1]) / (cell / 2)))
            for c in {(math.floor((e[0] + (e[2] - e[0]) * s / n) / cell), math.floor((e[1] + (e[3] - e[1]) * s / n) / cell))
                      for s in range(n + 1)}:
                cells.setdefault(c, []).append(k)
    out = []
    for x, y in nodes:
        inside = False
        for k in rows.get(math.floor(y / cell), ()):
            ax, ay, bx, by = edges[k]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        if not inside and not outside:
            out.append(None)
            continue
        cx, cy, best, r = math.floor(x / cell), math.floor(y / cell), cap * cap, 0
        # after ring r every edge within (r - 1) x cell - cell / 4 of the node has been seen
        while (r - 1) * cell - cell / 4 < min(best ** 0.5, cap):
            for gx in range(cx - r, cx + r + 1):
                for gy in ((cy - r, cy + r) if gx not in (cx - r, cx + r) else range(cy - r, cy + r + 1)):
                    for k in cells.get((gx, gy), ()):
                        best = min(best, _seg_d2(x, y, edges[k]))
            r += 1
        out.append(min(best ** 0.5, cap) * (1 if inside else -1))
    return out


def grid_level(i, j):
    """Pure: the label grid level g of lattice node (i, j): how many times both indices halve evenly (0..PUB_GRID_LEVELS)."""
    k = 0
    while k < PUB_GRID_LEVELS and i % (2 ** (k + 1)) == 0 and j % (2 ** (k + 1)) == 0:
        k += 1
    return k


def grid_node(i, j, a=0, b=0):
    """Pure: the [lon, lat] of lattice node (i, j), or of the spot a, b sub-steps (PUB_GRID_SUB per step, PL3) from it,
    rounded like every tile input."""
    return [round((i + a / PUB_GRID_SUB) * PUB_GRID_DLON, 6), round((j + b / PUB_GRID_SUB) * PUB_GRID_DLAT, 6)]


def on_grid(pt):
    """Pure: (i, j) if pt is exactly a spot of lattice node (i, j) as grid_node writes it (the node itself or, PL3, a
    sub-lattice spot at most PUB_GRID_REACH sub-steps from it each way), else None."""
    try:
        u, v = round(pt[0] / PUB_GRID_DLON * PUB_GRID_SUB), round(pt[1] / PUB_GRID_DLAT * PUB_GRID_SUB)
        i, j = round(u / PUB_GRID_SUB), round(v / PUB_GRID_SUB)
        a, b = u - i * PUB_GRID_SUB, v - j * PUB_GRID_SUB
    except (TypeError, IndexError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if abs(a) > PUB_GRID_REACH or abs(b) > PUB_GRID_REACH:
        return None
    return (i, j) if grid_node(i, j, a, b) == [pt[0], pt[1]] else None


def _deep_nodes(poly, nodes, rad, ring_rad=None):
    """Pure: the nodes (x, y) inside poly (even-odd over its rings, same plane units) and at least rad from every edge
    (ring_rad: one distance per ring, each at most rad, PL2v: an open hole's edges need less).
    Edges are bucketed in rad-sized cells (distance: the cells of points every rad/2 along the edge, so a long diagonal
    edge costs its length, not its box; any edge point within rad of a node is within 1.25 rad of one of them, so 5 x 5
    cells around the node cover it) and rad-high rows (the ray cast), so big merged shapes stay fast."""
    cells, rows = {}, {}
    edges, lim = [], []
    for n_ring, ring in enumerate(poly):
        r_e = rad if ring_rad is None else min(rad, ring_rad[n_ring])
        for a, b in zip(ring, ring[1:]):
            e = (a[0], a[1], b[0], b[1])
            k = len(edges)
            edges.append(e)
            lim.append(r_e * r_e)
            y0, y1 = sorted((e[1], e[3]))
            for cy in range(math.floor(y0 / rad), math.floor(y1 / rad) + 1):
                rows.setdefault(cy, []).append(k)
            n = max(1, math.ceil(math.hypot(e[2] - e[0], e[3] - e[1]) / (rad / 2)))
            for c in {(math.floor((e[0] + (e[2] - e[0]) * s / n) / rad), math.floor((e[1] + (e[3] - e[1]) * s / n) / rad))
                      for s in range(n + 1)}:
                cells.setdefault(c, []).append(k)
    out = []
    for x, y in nodes:
        inside = False
        for k in rows.get(math.floor(y / rad), ()):
            ax, ay, bx, by = edges[k]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        if not inside:
            continue
        cx, cy, near = math.floor(x / rad), math.floor(y / rad), False
        for gx in range(cx - 2, cx + 3):
            for gy in range(cy - 2, cy + 3):
                for k in cells.get((gx, gy), ()):
                    ax, ay, bx, by = edges[k]
                    dx, dy = bx - ax, by - ay
                    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
                    if (ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2 < lim[k]:
                        near = True
                        break
                if near:
                    break
            if near:
                break
        if not near:
            out.append((x, y))
    return out


def land_points(parcels, geoms):
    """Pure (PL2v): an index {cell: [(lon, lat), ...]} of one point inside every land parcel: any parcel feature but a
    water / right-of-way placeholder (open_pid), no-ID parcels included. The point is the box center when that's inside
    the parcel, else its pole of inaccessibility (an L-shaped inholding's box center can lie on the public land around
    it). public_grid keeps the full distance from a hole holding one (a private inholding), so only open holes (water,
    roads) let labels come closer."""
    idx = {}
    for (pid, _), g in zip(parcels, geoms):
        if open_pid(pid):
            continue
        for poly in polygons(g)[:1]:
            if poly and len(poly[0]) >= 4:
                xs, ys = [q[0] for q in poly[0]], [q[1] for q in poly[0]]
                x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                if not (_in_ring(x, y, poly[0]) and not any(_in_ring(x, y, h) for h in poly[1:])):
                    x, y = label_point(poly)
                idx.setdefault((math.floor(x / PUB_LAND_CELL), math.floor(y / PUB_LAND_CELL)), []).append((x, y))
    return idx


def open_pid(pid):
    """Pure (PL2v): a placeholder ID (FIPS + letters) for water or a right-of-way, like the page's pidKind."""
    m = PLACEHOLDER.fullmatch(pid or "")
    t = pid[3:].strip().upper() if m else ""
    return bool(m) and not PRIVATE_PID.search(t) and bool(OPEN_PID.search(t))


def _in_ring(x, y, ring):
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _open_hole(ring, land):
    """Pure (PL2v): True if no land point (land_points) is inside this hole ring ([lon, lat])."""
    if not land:
        return True
    xs, ys = [q[0] for q in ring], [q[1] for q in ring]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    for cx in range(math.floor(x0 / PUB_LAND_CELL), math.floor(x1 / PUB_LAND_CELL) + 1):
        for cy in range(math.floor(y0 / PUB_LAND_CELL), math.floor(y1 / PUB_LAND_CELL) + 1):
            for x, y in land.get((cx, cy), ()):
                if x0 <= x <= x1 and y0 <= y <= y1 and _in_ring(x, y, ring):
                    return False
    return True


# PL2w (QA 2026-12-05, Vilas): a lake inside a state tax parcel isn't a hole in the public shape, so a pole label
# landed ~135 m into one. Public label points (poles and grid) are kept off basemap water: the water polygons of the
# county's own Protomaps extract (base-<fips>.pmtiles, already built, read here with the stdlib at WATER_Z), indexed by
# water_index(). Tile-clipped pieces are fine: they cover the same water, and a point outside a piece is never nearer
# its clip edge than the piece itself. Any read error: no water check that build (a warning), labels as before.
WATER_Z = 13
WATER_CELL = 0.01   # degrees: the water index cell
WATER_MAX = 200000  # water polygons at most (a county has thousands); past it the index is refused (no water check)
DRY_STEPS = 1000    # label_point steps when a pole moves off water (each step also measures the nearby water)
DRY_WORK = 4 * 10 ** 8   # per county and build: vertex x step work for moving poles off water (dry_spots), then dropped


def _uvar(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7f) << s
        s += 7
        if c < 0x80:
            return r, i


def _pm_dir(b):
    """Pure: a PMTiles v3 directory -> [(tile id, run length, length, offset)]."""
    n, i = _uvar(b, 0)
    cols = []
    for _ in range(3):
        col = []
        for _ in range(n):
            v, i = _uvar(b, i)
            col.append(v)
        cols.append(col)
    ids, last = [], 0
    for v in cols[0]:
        last += v
        ids.append(last)
    off = []
    for k in range(n):
        v, i = _uvar(b, i)
        off.append(off[k - 1] + cols[2][k - 1] if v == 0 and k > 0 else v - 1)
    return list(zip(ids, cols[1], cols[2], off))


def pm_tileid(z, x, y):
    """Pure: the PMTiles v3 tile id (Hilbert order) of z/x/y."""
    d, s, tx, ty = 0, 2 ** z // 2, x, y
    while s > 0:
        rx, ry = 1 if tx & s else 0, 1 if ty & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                tx, ty = s - 1 - tx, s - 1 - ty
            tx, ty = ty, tx
        s //= 2
    return (4 ** z - 1) // 3 + d


def pm_tile(f, head, z, x, y, dirs=None):
    """The (decompressed) bytes of tile z/x/y of an open PMTiles v3 file, or None. dirs: a dict that keeps the parsed
    root / leaf directories between calls on the same file (water_index reads hundreds of tiles)."""
    import bisect
    dirs = {} if dirs is None else dirs
    def unz(b, comp):
        return gzip.decompress(b) if comp == 2 else b

    def read(off, ln):
        f.seek(off)
        return f.read(ln)
    rdo, rdl, _, _, ldo, _, tdo = struct.unpack("<7Q", head[8:64])
    icomp, tcomp = head[97], head[98]
    if icomp not in (1, 2) or tcomp not in (1, 2):
        raise ValueError("unsupported PMTiles compression")
    def directory(off, ln):
        if (off, ln) not in dirs:
            d_ = _pm_dir(unz(read(off, ln), icomp))
            dirs[(off, ln)] = (d_, [ent[0] for ent in d_])
        return dirs[(off, ln)]
    tid, (d, ids) = pm_tileid(z, x, y), directory(rdo, rdl)
    for _ in range(4):
        k = bisect.bisect_right(ids, tid) - 1
        if k < 0:
            return None
        e = d[k]
        if e[1] == 0:
            d, ids = directory(ldo + e[3], e[2])
            continue
        return unz(read(tdo + e[3], e[2]), tcomp) if tid < e[0] + e[1] else None
    return None


# Low-zoom statewide archives (card SW-Z, QA Dec 5: a z7.5 phone view took 15.5 s and 198 range reads over 69 county
# files). The assemble job's finish() joins every county's base tiles z0-LOW_MAX (Protomaps tiles are whole planet tiles,
# the same in every county's extract: the first county wins, like the page) and land overlay tiles LAND_ZOOMS[0]-LOW_MAX
# (merged across county lines by merge_mvt, the page's mergeMVT; only the DNR / land layers in LOW_OV_LAYERS, never
# parcel / own / ownpt, which start at z10 anyway) into low-base-<hash>.pmtiles + low-ov-<hash>.pmtiles, listed as the
# manifest's top-level "low" {base, overlays, max}. The page reads them below z(max + 1) while range streaming works;
# county files from z10 up, for saved counties, and whenever a low read fails. No owner data, no removal list: built
# from the published county files only. Any failure: no low archives this run (a warning), the page reads county files
# at every zoom as before.
LOW_MAX = 9
LOW_OV_LAYERS = frozenset([x[0] for x in LAYERS if x[0] not in OPTIONAL] + ["mfla"])   # not grant: read by taps only
# The only tile properties a low-zoom land layer may carry: the ones LAYERS declares (field map + constants), plus the BCPL
# piece number n and the MFL point flag h (an allowlist, so a new owner-like field can't reach the statewide file unnoticed).
LOW_KEYS = {}
for _l in [x for x in LAYERS if x[0] not in OPTIONAL]:   # a joined layer (LA2) has only its target's properties
    LOW_KEYS.setdefault(_l[0], set()).update(_l[3], _l[4])
LOW_KEYS["bcpl"].add("n")
LOW_KEYS["mfla"] = set()     # MFL1: the open MFL area layer has no properties
LOW_KEYS["mfl"].add("h")     # MFL1: hidden open-lands point (one marker per tract)
LOW_RE = re.compile(r"low-(base|ov)-[0-9a-f]{12}\.pmtiles")
LOW_ROOT_MAX = 16384 - 127   # the root directory must sit in the first 16 KB (the PMTiles client's first read)


def pm_tiles_upto(path, tid_end):
    """{tile id: decompressed tile bytes} of every tile of a PMTiles v3 vector file with tile id < tid_end (all zooms
    below z when tid_end = pm_tileid(z, 0, 0)). Raises ValueError on anything that isn't PMTiles v3 MVT."""
    res = {}
    with open(path, "rb") as f:
        head = f.read(127)
        if len(head) < 127 or head[:7] != b"PMTiles" or head[7] != 3 or head[99] != 1:
            raise ValueError("not a PMTiles v3 vector file")
        rdo, rdl, _, _, ldo, _, tdo = struct.unpack("<7Q", head[8:64])
        icomp, tcomp = head[97], head[98]
        if icomp not in (1, 2) or tcomp not in (1, 2):
            raise ValueError("unsupported PMTiles compression")

        def read(off, ln, comp):
            f.seek(off)
            b = f.read(ln)
            if len(b) != ln:
                raise ValueError("truncated PMTiles file")
            return gzip.decompress(b) if comp == 2 else b

        def walk(off, ln, depth):
            if depth > 4:
                raise ValueError("PMTiles directories nested too deep")
            for tid, rl, length, o in _pm_dir(read(off, ln, icomp)):
                if tid >= tid_end:
                    break
                if rl == 0:
                    walk(ldo + o, length, depth + 1)
                    continue
                data = read(tdo + o, length, tcomp)
                for t in range(tid, min(tid + rl, tid_end)):
                    res[t] = data
        walk(rdo, rdl, 0)
    return res


def _venc(n):
    out = bytearray()
    while n > 127:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def _pbf(b):
    """Pure: the protobuf fields of b as [(field, wire type, value)]: an int for varints, bytes otherwise."""
    out, i, n = [], 0, len(b)
    while i < n:
        k, i = _uvar(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = _uvar(b, i)
        elif w == 2:
            ln, i = _uvar(b, i)
            v, i = bytes(b[i:i + ln]), i + ln
        elif w in (1, 5):
            ln = 8 if w == 1 else 4
            v, i = bytes(b[i:i + ln]), i + ln
        else:
            raise ValueError("bad protobuf wire type")
        if i > n:
            raise ValueError("truncated protobuf")
        out.append((f, w, v))
    return out


def _pfe(f, w, v):
    return _venc(f * 8 + w) + (_venc(v) if w == 0 else (_venc(len(v)) + v if w == 2 else v))


def _layer_name(layer):
    return next((v.decode("utf-8") for f, w, v in _pbf(layer) if f == 1 and w == 2), "")


def _merge_layer(name, layers):
    """Pure: one MVT layer from several with the same name (the page's mergeLayer): features appended, their tags
    renumbered into the merged key / value tables; extent / version from the first."""
    keys, ki, vals, vi, feats, rest, seen = [], {}, [], {}, [], None, set()
    for x in layers:
        fs, km, vm = _pbf(x), [], []
        for f, w, v in fs:
            if f == 3:
                if v not in ki:
                    ki[v] = len(keys)
                    keys.append(v)
                km.append(ki[v])
            elif f == 4:
                if v not in vi:
                    vi[v] = len(vals)
                    vals.append(v)
                vm.append(vi[v])
        if rest is None:
            rest = [q for q in fs if q[0] > 4]
        for f, w, v in fs:
            if f != 2:
                continue
            o = bytearray()
            for g, gw, z in _pbf(v):
                if g == 2 and gw == 2:
                    tags, j, t = [], 0, []
                    while j < len(z):
                        n, j = _uvar(z, j)
                        t.append(n)
                    for idx, n in enumerate(t):
                        m_ = vm if idx % 2 else km
                        tags.append(m_[n] if n < len(m_) else 0)
                    o += _pfe(2, 2, b"".join(_venc(n) for n in tags))
                else:
                    o += _pfe(g, gw, z)
            o = bytes(o)
            if o not in seen:   # an identical feature from another county (DMU outlines aren't clipped) only once
                seen.add(o)
                feats.append(o)
    b = bytearray(_pfe(1, 2, name.encode("utf-8")))
    for ft in feats:
        b += _pfe(2, 2, ft)
    for k in keys:
        b += _pfe(3, 2, k)
    for v in vals:
        b += _pfe(4, 2, v)
    for f, w, v in rest or []:
        b += _pfe(f, w, v)
    return bytes(b)


def merge_mvt(tiles, keep=None):
    """Pure: one vector tile from several (the page's mergeMVT): same-named layers joined, a layer only one tile has
    copied byte for byte. keep: the only layer names kept (others dropped)."""
    by = {}
    for t in tiles:
        for f, w, v in _pbf(t):
            if f == 3 and w == 2:
                n = _layer_name(v)
                if keep is None or n in keep:
                    by.setdefault(n, []).append(v)
    return b"".join(_pfe(3, 2, ls[0] if len(ls) == 1 else _merge_layer(n, ls)) for n, ls in by.items())


def mvt_layer_keys(tile):
    """Pure: {layer name: set of property keys} of a vector tile."""
    out = {}
    for f, w, v in _pbf(tile):
        if f == 3 and w == 2:
            fs = _pbf(v)
            n = next((x[2].decode("utf-8") for x in fs if x[0] == 1), "")
            out.setdefault(n, set()).update(x[2].decode("utf-8") for x in fs if x[0] == 3)
    return out


def pm_zxy(tid):
    """Pure: z/x/y of a PMTiles v3 tile id (the inverse of pm_tileid)."""
    z = 0
    while tid >= (4 ** (z + 1) - 1) // 3:
        z += 1
    d, n = tid - (4 ** z - 1) // 3, 2 ** z
    x = y = 0
    s = 1
    while s < n:
        rx = 1 & (d // 2)
        ry = 1 & (d ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        d //= 4
        s *= 2
    return z, x, y


def pm_bytes(tiles, minz, maxz, bounds, name, meta=None):
    """Pure: a PMTiles v3 file (MVT, gzip tiles and directories, one root directory, clustered) of {tile id: raw tile}.
    Deterministic (gzip mtime 0), so its sha256 names it. meta: the metadata object instead of the low-zoom archives'
    {name, attribution} (tools/check.py builds own-file fixtures with it). Raises ValueError when the root directory
    doesn't fit in the first 16 KB."""
    ids = sorted(tiles)
    if not ids:
        raise ValueError("no tiles")
    blobs, ents, off = [], [], 0
    for t in ids:
        g = gzip.compress(tiles[t], mtime=0)
        ents.append((t, len(g), off))
        blobs.append(g)
        off += len(g)
    d, last = bytearray(_venc(len(ents))), 0
    for t, _, _ in ents:
        d += _venc(t - last)
        last = t
    d += b"".join(_venc(1) for _ in ents)
    d += b"".join(_venc(ln) for _, ln, _ in ents)
    for k, (_, ln, o) in enumerate(ents):
        d += _venc(0 if k and o == ents[k - 1][2] + ents[k - 1][1] else o + 1)
    root = gzip.compress(bytes(d), mtime=0)
    if len(root) > LOW_ROOT_MAX:
        raise ValueError("low-zoom archive: the root directory is too big")
    meta = gzip.compress(json.dumps({"name": name, "attribution": "Protomaps © OpenStreetMap; Wisconsin DNR"}
                                    if meta is None else meta, sort_keys=True).encode("utf-8"), mtime=0)
    rdo = 127
    mo = rdo + len(root)
    tdo = mo + len(meta)
    e7 = [round(v * 1e7) for v in bounds]
    head = (b"PMTiles\x03" + struct.pack("<8Q", rdo, len(root), mo, len(meta), tdo, 0, tdo, off)
            + struct.pack("<3Q", len(ids), len(ids), len(ids)) + bytes([1, 2, 2, 1, minz, maxz])
            + struct.pack("<4i", *e7) + bytes([minz]) + struct.pack("<2i", (e7[0] + e7[2]) // 2, (e7[1] + e7[3]) // 2))
    assert len(head) == 127
    return head + root + meta + b"".join(blobs)


def low_tiles(base_files, ov_files, maxz=LOW_MAX):
    """Pure but for reading the given county files: ({tile id: base tile}, {tile id: merged land tile}) for z0-maxz /
    LAND_ZOOMS[0]-maxz. base: the first file (in the order given) with the tile. Overlays: every file's tile merged,
    only LOW_OV_LAYERS kept; a tile left with no layer is dropped."""
    end, start = pm_tileid(maxz + 1, 0, 0), pm_tileid(LAND_ZOOMS[0], 0, 0)
    base, ov = {}, {}
    for p in base_files:
        for t, b in pm_tiles_upto(p, end).items():
            base.setdefault(t, b)
    for p in ov_files:
        for t, b in pm_tiles_upto(p, end).items():
            if t >= start:
                ov.setdefault(t, []).append(b)
    merged = {}
    for t, ls in ov.items():
        m = merge_mvt(ls, LOW_OV_LAYERS)
        if m:
            merged[t] = m
    return base, merged


def low_ok(ov):
    """Pure: may this set of low-zoom land tiles be published? Only LOW_OV_LAYERS layers, each with only the properties
    LOW_KEYS allows (so never a parcel ID or owner field), no tile above LOW_MAX."""
    end = pm_tileid(LOW_MAX + 1, 0, 0)
    for t, b in ov.items():
        if t >= end:
            return False
        for n, ks in mvt_layer_keys(b).items():
            if n not in LOW_OV_LAYERS or not ks <= LOW_KEYS[n]:
                return False
    return True


def build_low(out, entries):
    """Writes low-base-<hash>.pmtiles + low-ov-<hash>.pmtiles into out from the county files the manifest entries list
    (counties with data) and returns the manifest's "low" entry, or None (no county with data). Raises on any problem
    (finish() then publishes no low archives)."""
    cs = sorted((e for e in entries if e.get("status") != "none" and e.get("base") and e.get("overlays")),
                key=lambda e: e["fips"])
    if not cs:
        return None
    base, ov = low_tiles([out / e["base"] for e in cs], [out / e["overlays"] for e in cs])
    if not base or not ov or not low_ok(ov):
        raise ValueError("low-zoom archive: no tiles, or a layer that isn't land data")
    bb = [e["bbox"] for e in cs]
    bounds = [min(b[0] for b in bb), min(b[1] for b in bb), max(b[2] for b in bb), max(b[3] for b in bb)]
    low = {}
    for k, tiles, minz, nm in (("base", base, 0, "base"), ("overlays", ov, LAND_ZOOMS[0], "ov")):
        b = pm_bytes(tiles, minz, LOW_MAX, bounds, f"WI Shooting Hours low-zoom {nm}")
        if pm_tiles_upto_bytes(b) != tiles:
            raise ValueError("low-zoom archive: read-back differs")
        low[k] = f"low-{nm}-{hashlib.sha256(b).hexdigest()[:12]}.pmtiles"
        (out / low[k]).write_bytes(b)
    low["max"] = LOW_MAX
    print(f"low-zoom archive: {len(base)} base tiles z0-{LOW_MAX}, {len(ov)} land tiles z{LAND_ZOOMS[0]}-{LOW_MAX} "
          f"from {counties(len(cs))}")
    return low


def pm_tiles_upto_bytes(b, tid_end=None):
    """pm_tiles_upto on bytes in memory (build_low's read-back check)."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.pmtiles"
        p.write_bytes(b)
        return pm_tiles_upto(p, tid_end if tid_end is not None else pm_tileid(LOW_MAX + 1, 0, 0))


def low_entry_ok(m):
    """Pure: is the manifest's top-level "low" absent / null, or exactly {base, overlays, max} naming listed low-zoom
    files (LOW_RE) with max LAND_ZOOMS[0]..9? And is every low-* file it lists named by it?"""
    lo, files = m.get("low"), m.get("files") or {}
    lows = {n for n in files if n.startswith("low-")}
    if lo is None:
        return not lows
    return isinstance(lo, dict) and set(lo) == {"base", "overlays", "max"} and isinstance(lo["max"], int) \
        and not isinstance(lo["max"], bool) and LAND_ZOOMS[0] <= lo["max"] <= LOW_MAX \
        and isinstance(lo["base"], str) and isinstance(lo["overlays"], str) \
        and re.fullmatch(r"low-base-[0-9a-f]{12}\.pmtiles", lo["base"]) is not None \
        and re.fullmatch(r"low-ov-[0-9a-f]{12}\.pmtiles", lo["overlays"]) is not None \
        and lows == {lo["base"], lo["overlays"]}


def _pb(b):
    i = 0
    while i < len(b):
        k, i = _uvar(b, i)
        t = k & 7
        if t == 0:
            v, i = _uvar(b, i)
        elif t == 2:
            ln, i = _uvar(b, i)
            v, i = b[i:i + ln], i + ln
        elif t in (1, 5):
            v, i = b[i:i + (8 if t == 1 else 4)], i + (8 if t == 1 else 4)
        else:
            raise ValueError("bad protobuf wire type")
        yield k >> 3, v


def mvt_polygons(data, z, x, y, layer):
    """Pure: the polygons ([lon, lat] rings, exterior first) of one layer of a Mapbox vector tile (v2: exteriors have a
    positive shoelace area in tile pixels, y down; holes negative)."""
    out = []
    for f, lb in _pb(data):
        if f != 3:
            continue
        fields = list(_pb(lb))
        if not any(g == 1 and v == layer.encode() for g, v in fields):
            continue
        ext = next((v for g, v in fields if g == 5), 4096)
        n = 2 ** z
        for g, fb in fields:
            if g != 2:
                continue
            gt, cmds = 0, []
            for h, v in _pb(fb):
                if h == 3:
                    gt = v
                elif h == 4:
                    i = 0
                    while i < len(v):
                        c, i = _uvar(v, i)
                        cmds.append(c)
            if gt != 3:
                continue
            first = len(out)
            rings, cur, cx, cy, i = [], [], 0, 0, 0
            while i < len(cmds):
                cmd, cnt = cmds[i] & 7, cmds[i] >> 3
                i += 1
                if cmd == 7:
                    if len(cur) >= 3:
                        rings.append(cur + [cur[0]])
                    cur = []
                    continue
                for _ in range(cnt):
                    a, b = cmds[i], cmds[i + 1]
                    i += 2
                    cx, cy = cx + ((a >> 1) ^ -(a & 1)), cy + ((b >> 1) ^ -(b & 1))
                    if cmd == 1:
                        cur = []
                    cur.append((cx, cy))
            for r in rings:
                area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(r, r[1:]))
                ll = [[round((x + px / ext) / n * 360 - 180, 6),
                       round(math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + py / ext) / n)))), 6)] for px, py in r]
                if area > 0 or len(out) == first:
                    out.append([ll])
                elif area < 0:
                    out[-1].append(ll)
    return out


def water_index(path, bbox, z=WATER_Z):
    """The basemap water polygons ([lon, lat]) over bbox [w, s, e, n] from a local Protomaps PMTiles extract, as an index
    {"cells": {(cx, cy): [k]}, "polys": [(x0, y0, x1, y1, polygon)]} for in_water / water_near. Raises on a bad file."""
    polys, dirs = [], {}
    with open(path, "rb") as f:
        head = f.read(127)
        if head[:7] != b"PMTiles" or head[7] != 3:
            raise ValueError("not a PMTiles v3 file")
        x0, y1 = tile_xy(z, bbox[1], bbox[0])
        x1, y0 = tile_xy(z, bbox[3], bbox[2])
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                t = pm_tile(f, head, z, x, y, dirs)
                if t:
                    polys += mvt_polygons(t, z, x, y, "water")
                if len(polys) > WATER_MAX:
                    raise ValueError("too many water polygons")
    return water_from(polys)


def water_from(polys):
    """Pure: the water index (water_index) of a list of water polygons ([lon, lat] rings, exterior first)."""
    out, cells = [], {}
    for poly in polys:
        xs, ys = [q[0] for q in poly[0]], [q[1] for q in poly[0]]
        k = len(out)
        out.append((min(xs), min(ys), max(xs), max(ys), poly))
        for cx in range(math.floor(min(xs) / WATER_CELL), math.floor(max(xs) / WATER_CELL) + 1):
            for cy in range(math.floor(min(ys) / WATER_CELL), math.floor(max(ys) / WATER_CELL) + 1):
                cells.setdefault((cx, cy), []).append(k)
    return {"cells": cells, "polys": out}


def water_near(water, x0, y0, x1, y1):
    """Pure: the water polygons whose box meets [x0, x1] x [y0, y1] (degrees)."""
    if not water:
        return []
    ks = set()
    for cx in range(math.floor(x0 / WATER_CELL), math.floor(x1 / WATER_CELL) + 1):
        for cy in range(math.floor(y0 / WATER_CELL), math.floor(y1 / WATER_CELL) + 1):
            ks.update(water["cells"].get((cx, cy), ()))
    return [water["polys"][k][4] for k in sorted(ks) if water["polys"][k][0] <= x1 and water["polys"][k][2] >= x0
            and water["polys"][k][1] <= y1 and water["polys"][k][3] >= y0]


def in_water(water, x, y):
    """Pure: is [x, y] on basemap water (inside a water polygon, not on one of its islands)?"""
    return any(_in_ring(x, y, w[0]) and not any(_in_ring(x, y, h) for h in w[1:]) for w in water_near(water, x, y, x, y))


def _wdist(x, y, wet):
    """Pure: signed distance from (x, y) to the water polygons wet ([(x0, y0, x1, y1, polygon)], plane units): positive on
    land, negative on water. A polygon whose box is farther than the nearest water so far is skipped (a county's lakes)."""
    d = float("inf")
    for x0, y0, x1, y1, w in wet:
        bx, by = max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1)
        if bx * bx + by * by >= d * d:
            continue
        s = _sdist(x, y, w)
        if s > 0:
            return -s
        d = min(d, -s)
    return d


def shore_m(water, x, y, cap=None):
    """Pure (PL2w): metres from [x, y] (lon, lat) to the nearest basemap water, capped at cap (PUB_GRID_HOLE_M: nothing
    nearer), negative on the water. Looks only at water polygons whose box is within cap and segments within the
    nearest distance so far, so a county's worth of lakes stays fast."""
    cap = PUB_GRID_HOLE_M if cap is None else cap
    if in_water(water, x, y):
        return -1.0
    kx, ky = 111320 * math.cos(math.radians(y)), 110540
    d = cap
    for w in water_near(water, x - cap / kx, y - cap / ky, x + cap / kx, y + cap / ky):
        for ring in w:
            for a, b in zip(ring, ring[1:]):
                dx, dy = d / kx, d / ky
                if (min(a[0], b[0]) > x + dx or max(a[0], b[0]) < x - dx or min(a[1], b[1]) > y + dy
                        or max(a[1], b[1]) < y - dy):
                    continue
                d = min(d, _seg_d2(x * kx, y * ky, (a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky)) ** 0.5)
    return d


def dry_spots(shapes, spots, water, budget=None, cnt=None):
    """Pure (PL2w): a public group's pole label spots (group_spots) with any on basemap water or within PUB_GRID_HOLE_M
    of it (a shore, a small island) moved to the shape's deepest point off the water (label_spot with water; its radius
    is the distance to the shape's edge or the water, whichever is nearer). The moved spot keeps group_labels' rule
    (MB-L1): LABEL_MIN_M of room, or LABEL_FLOOR_M for the group's deepest shape; else it's dropped (the grid may still
    label the shape). budget: {"left": work} shared by a county's groups (DRY_WORK; a move costs 4 x DRY_STEPS x (the
    shape's vertices + the water vertices in its box), counted before it runs, so the result never depends on the
    runner's speed). A move it can't afford keeps a dry spot where it is and drops one on the water. cnt: a dict
    counting "moved", "dropped" (on water without budget, or no room after the move) and "nobudget". Returns
    [(shape index, point, radius)]."""
    if not water or not spots:
        return spots
    cnt = {} if cnt is None else cnt
    top = max(spots, key=lambda s: s[2])[0]
    out = []
    for k, pt, r in spots:
        if shore_m(water, *pt) < PUB_GRID_HOLE_M:
            polys = [p for p in shapes[k] if p and len(p[0]) >= 4]
            verts = sum(len(ring) for p in polys for ring in p)
            for p in polys:
                xs, ys = [q[0] for q in p[0]], [q[1] for q in p[0]]
                verts += sum(len(ring) for w in water_near(water, min(xs), min(ys), max(xs), max(ys)) for ring in w)
            work = 4 * DRY_STEPS * verts
            if budget is not None:
                if budget["left"] < work:
                    cnt["nobudget"] = cnt.get("nobudget", 0) + 1
                    if in_water(water, *pt):
                        cnt["dropped"] = cnt.get("dropped", 0) + 1
                    else:
                        out.append((k, pt, r))
                    continue
                budget["left"] -= work
            cand = [label_spot(p, water) for p in polys]
            best = max(cand, key=lambda c: c[1]) if cand else None
            if best is None or best[1] < (LABEL_FLOOR_M if k == top else LABEL_MIN_M) or in_water(water, *best[0]):
                cnt["dropped"] = cnt.get("dropped", 0) + 1
                continue
            pt, r = best
            cnt["moved"] = cnt.get("moved", 0) + 1
        out.append((k, pt, r))
    return out


def _seg_d2(x, y, e):
    ax, ay, bx, by = e
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
    return (ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2


def public_grid(shapes, poles, land=None, water=None, cnt=None, budget=None, moves=True):
    """Pure (PL2). shapes: one PUBLIC merge group's shapes (each a list of polygons, [lon, lat] rings); poles: that group's
    label points (group_spots). Returns [(point, g)]: at most one point per lattice node (grid_node), with the node's
    grid_level g, on a spot inside a shape (never in a hole), at least PUB_GRID_MIN_M from its outer edge and from holes
    holding a land parcel (land: land_points()), PUB_GRID_HOLE_M from other (open: water, road) holes' edges (PL2v), and
    not within PUB_GRID_POLE lattice steps of a pole. water (PL2w, water_index()): also never on basemap water and
    PUB_GRID_HOLE_M from its shores (a lake inside a public tax parcel isn't a hole). The spot is the node itself when it
    passes with PUB_GRID_WANT_M of room for its level, else (PL3) the passing sub-lattice spot within PUB_GRID_REACH
    sub-steps with the most room up to that want, then the nearest to the node. A spot next to a pole is never used (a
    node there may move clear of it: the pole may lack the room to show). Only nodes with a spot that can lie inside a
    polygon look at its sub-lattice, and at most budget["left"] spots in all (a dict shared by a county's groups, counted
    down before the work, so the result never depends on the runner's speed; default PUB_GRID_MOVES for this group): a
    polygon that would need more uses only PUB_GRID_OFFS_COARSE, else its nodes stay put; cnt (a dict) counts those
    nodes ("coarse", "unmoved") and the sub-lattice spots looked at ("spots"). moves False: each node's own spot only
    (ownership() passes it when the basemap water couldn't be read: a lake inside a tax parcel isn't a hole, and moved
    spots would be ~49x as many chances to land on one). Never for owner-name groups (the caller only passes public ones)."""
    best, spots, polys = {}, {}, []
    for polys_ in shapes:
        for poly in polys_:
            if not poly or len(poly[0]) < 4:
                continue
            xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
            reach = PUB_GRID_REACH / PUB_GRID_SUB
            i0, i1 = math.ceil(min(xs) / PUB_GRID_DLON - reach), math.floor(max(xs) / PUB_GRID_DLON + reach)
            j0, j1 = math.ceil(min(ys) / PUB_GRID_DLAT - reach), math.floor(max(ys) / PUB_GRID_DLAT + reach)
            if i1 < i0 or j1 < j0:
                continue
            step = 1
            while ((i1 - i0) // step + 1) * ((j1 - j0) // step + 1) > PUB_GRID_CAND:
                step *= 2
            kx, ky = 111320 * math.cos(math.radians((min(ys) + max(ys)) / 2)), 110540
            gap = PUB_GRID_POLE * min(PUB_GRID_DLON * kx, PUB_GRID_DLAT * ky)
            near = [(q[0] * kx, q[1] * ky) for q in poles   # only poles that can be near this polygon's spots
                    if min(xs) * kx - gap <= q[0] * kx <= max(xs) * kx + gap and min(ys) * ky - gap <= q[1] * ky <= max(ys) * ky + gap]
            radii = [PUB_GRID_MIN_M] + [PUB_GRID_HOLE_M if _open_hole(h, land) else PUB_GRID_LAND_M for h in poly[1:]]
            polys.append((poly, (min(xs), min(ys), max(xs), max(ys)), kx, ky, near, gap, radii,
                          [(i, j) for i in range(-(-i0 // step) * step, i1 + 1, step) for j in range(-(-j0 // step) * step, j1 + 1, step)]))
    want = lambda i, j: PUB_GRID_WANT_M[min(grid_level(i, j), 1)]
    top = max(PUB_GRID_WANT_M)
    # A node farther than this outside a polygon has no spot inside it PUB_GRID_HOLE_M (the least edge distance) deep
    reach_m = lambda kx, ky: math.hypot(PUB_GRID_DLON * kx, PUB_GRID_DLAT * ky) * PUB_GRID_REACH / PUB_GRID_SUB - PUB_GRID_HOLE_M
    cnt = {} if cnt is None else cnt
    budget = {"left": PUB_GRID_MOVES} if budget is None else budget   # PL3: sub-lattice spots left to look at
    near_poly = {}          # per polygon: the nodes with a spot that may lie inside it (pass 1 measures them)
    for rnd, offs in enumerate(([(0, 0)], PUB_GRID_OFFS if moves else [])):   # each node's own spot first; the sub-lattice only where needed
        for poly, (x0, y0, x1, y1), kx, ky, near, gap, radii, nodes in polys:
            idx, use = {}, offs
            if rnd:
                todo = [n for n in nodes if (n not in best or best[n][0][0] < want(*n)) and n in near_poly.get(id(poly), ())]
                if len(todo) * len(use) > budget["left"]:   # too many: the coarse ring (3 x 3 spots), else none
                    use = PUB_GRID_OFFS_COARSE if len(todo) * len(PUB_GRID_OFFS_COARSE) <= budget["left"] else []
                    cnt["coarse" if use else "unmoved"] = cnt.get("coarse" if use else "unmoved", 0) + len(todo)
                budget["left"] -= len(todo) * len(use)
                cnt["spots"] = cnt.get("spots", 0) + len(todo) * len(use)
            else:
                todo, rm = nodes, reach_m(kx, ky)
                if moves and PUB_GRID_OFFS and rm > 0:
                    proj = [[[p[0] * kx, p[1] * ky] for p in ring] for ring in poly]
                    pm = [(i * PUB_GRID_DLON * kx, j * PUB_GRID_DLAT * ky) for i, j in nodes]
                    near_poly[id(poly)] = {n for n, d in zip(nodes, _edge_dist(proj, pm, rm, max(ROOM_CELL_M / 2, rm / 4), True))
                                           if d > -rm}
            for i, j in todo:
                for a, b in use:
                    x, y = grid_node(i, j, a, b)
                    if not (x0 <= x <= x1 and y0 <= y <= y1):
                        continue
                    if any((x * kx - p) ** 2 + (y * ky - q) ** 2 < gap * gap for p, q in near):
                        continue
                    idx[(x * kx, y * ky)] = (i, j, a, b, x, y)
            if not idx:
                continue
            proj = [[[p[0] * kx, p[1] * ky] for p in ring] for ring in poly]
            deep = _deep_nodes(proj, list(idx), max(radii), radii)
            if not deep:
                continue
            for nd, dist in zip(deep, _edge_dist(proj, deep, top, ROOM_CELL_M / 2)):
                i, j, a, b, x, y = idx[nd]
                w = want(i, j)
                if water:   # PL2w: not on basemap water, PUB_GRID_HOLE_M from its shores
                    wet = shore_m(water, x, y, w)
                    if wet < PUB_GRID_HOLE_M:
                        continue
                    dist = min(dist or 0, wet)
                key = (min(dist or 0, w), -math.hypot(a * PUB_GRID_DLON * kx, b * PUB_GRID_DLAT * ky), -abs(a) - abs(b), a, b)
                spots.setdefault((i, j), []).append((key, [x, y]))
                if best.get((i, j)) is None or key > best[(i, j)][0]:
                    best[(i, j)] = (key, [x, y])
    # Each node takes its best spot that keeps PUB_GRID_SEP steps from the spots already taken (nodes at their own spot
    # first, then by level, then the roomiest), else its best spot (a label there beats none; the page's collision
    # rules keep two from overlapping).
    order = sorted(best, key=lambda n: (best[n][0][3:] != (0, 0), -grid_level(*n), -best[n][0][0], n))
    took = {}
    for i, j in order:
        mine = sorted(spots[(i, j)], key=lambda c: c[0], reverse=True)
        took[(i, j)] = next((pt for _, pt in mine if all(
            ((pt[0] - q[0]) / PUB_GRID_DLON) ** 2 + ((pt[1] - q[1]) / PUB_GRID_DLAT) ** 2 >= PUB_GRID_SEP ** 2
            for q in (took.get((i + di, j + dj)) for di in (-1, 0, 1) for dj in (-1, 0, 1)) if q)), mine[0][1])
    return [(took[n], grid_level(*n)) for n in sorted(took)]


def grid_ok(shapes, cand, water=None):
    """Pure (PL2): the grid points of one public group that pass the checks verify_own_file applies (exactly on a lattice
    node, g an int of that node's level, each node once) plus: inside one of the group's own shapes and at least
    GRID_OK_M off its edges (a separate, coarser look than public_grid's), and not on basemap water or within
    PUB_GRID_HOLE_M of its shore (water, PL2w; PL3: public_grid's own shore rule, re-checked for moved spots).
    Returns the passing [(point, g)]."""
    seen, good = set(), []
    for pt, g in cand:
        node = on_grid(pt)
        if node is None or type(g) is not int or not 0 <= g <= PUB_GRID_LEVELS or grid_level(*node) != g or node in seen:
            continue
        if water and shore_m(water, pt[0], pt[1]) < PUB_GRID_HOLE_M:   # -1 on the water
            continue
        seen.add(node)
        good.append((node, pt, g))
    inside = set()
    for polys in shapes:
        for poly in polys:
            if not poly or len(poly[0]) < 4:
                continue
            xs, ys = [p[0] for p in poly[0]], [p[1] for p in poly[0]]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            kx, ky = 111320 * math.cos(math.radians((y0 + y1) / 2)), 110540
            near = {(pt[0] * kx, pt[1] * ky): node for node, pt, _ in good if node not in inside
                    and x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1}
            if near:
                proj = [[[p[0] * kx, p[1] * ky] for p in ring] for ring in poly]
                inside.update(near[q] for q in _deep_nodes(proj, list(near), GRID_OK_M))
    return [(pt, g) for node, pt, g in good if node in inside]


def verify_own_file(path, pts, n_parcels, public=()):
    """The ownership tile inputs carry no names and no parcel IDs: shapes only geometry and a unique shape number o,
    never more shapes than parcel pieces; label points only {c, f} = one public merge group's (class, county) (PL1), at
    most one per shape, NEVER an owner label point (S126A: any point carrying a parcel ID p fails, whoever's it is; owner
    labels come only from the names API); plus public label grid points (PL2): only {c, f, g} of a public group, exactly on a lattice node whose
    grid_level is g (or, PL3, one of its sub-lattice spots: on_grid), each node once per group, with d >= GRID_OK_M.
    Every point also carries d (OL1): its room, an int 0..ROOM_MAX_M (not a
    bool); a point without it fails. Every group with poles (not grid points) has exactly one carrying b = 1 (the int,
    OL1: its group's floor point; ownership() writes it on the deepest pole it writes, so a fresh build always has one;
    only fresh build output is checked here). Raises Fail. Returns (shapes, points)."""
    public = set(public)
    os_ = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            p = json.loads(line).get("properties")
            if not isinstance(p, dict) or set(p) != {"o"} or not isinstance(p["o"], int):
                raise Fail("ownership check: a shape carries a field other than its number")
            os_.append(p["o"])
    if len(set(os_)) != len(os_) or len(os_) > n_parcels:
        raise Fail("ownership check: shape numbers repeat, or more shapes than parcels")
    n_pt, grid, per, tops, poled = 0, set(), {}, set(), set()
    for line in pts.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ft = json.loads(line)
            p, geo = ft.get("properties"), ft.get("geometry") or {}
            if not isinstance(p, dict) or type(p.get("d")) is not int or not 0 <= p["d"] <= ROOM_MAX_M:
                raise Fail("ownership check: a label point has no room d (an int 0..ROOM_MAX_M)")
            if "p" in p:   # S126A: its own message, before any other rule can refuse the point
                raise Fail("ownership check: a label point carries a parcel ID (owner label points never go into the "
                           "public own file)")
            d_, p = p["d"], {k: v for k, v in p.items() if k != "d"}
            key = (p.get("c"), p.get("f"))
            if "g" not in p:
                poled.add(key)
            if "b" in p:   # OL1: a group's floor point; never on a grid point (g), once per group
                if type(p["b"]) is not int or p["b"] != 1 or "g" in p or key in tops:
                    raise Fail("ownership check: a floor mark b that isn't 1 on one pole per group")
                tops.add(key)
                p = {k: v for k, v in p.items() if k != "b"}
            if (isinstance(p, dict) and set(p) == {"c", "f", "g"} and isinstance(p["c"], str) and isinstance(p["f"], str)
                    and (p["c"], p["f"]) in public and geo.get("type") == "Point"):
                node = on_grid(geo.get("coordinates") or [])
                g = p["g"]
                if node is None or type(g) is not int or grid_level(*node) != g or (p["c"], p["f"]) + node in grid:
                    raise Fail("ownership check: a public label grid point isn't on its own lattice node, once")
                if d_ < GRID_OK_M:   # PL3b: its own message (the room rule, not the lattice one)
                    raise Fail("ownership check: a public label grid point has less room d than GRID_OK_M")
                grid.add((p["c"], p["f"]) + node)
                per[(p["c"], p["f"])] = per.get((p["c"], p["f"]), 0) + 1
                if per[(p["c"], p["f"])] > PUB_GRID_MAX:
                    raise Fail("ownership check: more public label grid points than any county could hold")
                continue
            ok = isinstance(p, dict) and set(p) == {"c", "f"} and isinstance(p["c"], str) and isinstance(p["f"], str) \
                and (p["c"], p["f"]) in public
            if not ok or geo.get("type") != "Point":
                raise Fail("ownership check: a label point isn't a point with only a public group's class and county")
            n_pt += 1
    if n_pt > len(os_):
        raise Fail("ownership check: more label points than shapes")
    if poled != tops:
        raise Fail("ownership check: a label group without its floor mark b")
    return len(os_), n_pt + len(grid)


# S126A: what a built own-<fips>.pmtiles may hold, checked on the file itself (verify_own_tiles). No p (a parcel ID on a
# label point) anywhere: tippecanoe's keep list (-y) is exactly OWN_TILE_KEYS, so p can't reach a tile even if a point
# carrying it were written by mistake. No tilestats (C3 / S132: its per-layer feature count is a ready-made count of
# owner shapes).
OWN_TILE_KEYS = ("o", "c", "f", "g", "d", "b")
OWN_TILE_FIELDS = {"own": frozenset(["o"]), "ownpt": frozenset(["c", "f", "g", "d", "b"])}
OWN_META_MAX = 1 << 20   # bytes of (compressed) PMTiles metadata read at most
OWNV = {True: 2, False: 3}   # manifest county ownv: 2 = no owner points, merged; 3 = no owner points, unmerged


def low_keep(area, cls, ha, near=False):
    """Pure (mbC2t): does a shape of this many square metres and tax-roll class (None: an ownership shape) stay in the
    tiles of a zoom that keeps shapes from ha hectares? near: fill_near's answer: a tap there must still find it."""
    return area >= ha * 10000 or cls == "mfl-open" or near


# mbC2t review: the page judges public land by the parcels under the tap and within its NEAR_M (45 m):
# a private lot turns the card into "treat it as private", a road placeholder into a road line. iOS 1.1.5 has the page
# without the "Zoom in closer" answer, so every small parcel in or by such land stays in the z10 and z11 tiles, whatever
# its class: a tap there reads as with all the parcels. LOW_NEAR: how near, 15 m for how far a z10 tile rounds the two
# shapes, plus NEAR_M where the page looks at the neighbors too. Under a DNR easement or lease only a road or water
# placeholder changes the card (dnrVerdict), so only those stay there. Tested against the DNR's shapes as read, before the merge, the clip and the cut (PL4g): those only take
# land away, so nothing the page can show is missed. A lot reaching past every county outline stays too (the state's edge,
# ~100 m simplified): the page takes a parcel under the tap as proof that the spot is in Wisconsin.
# By class or ID, anywhere (low_own): the lots with a warning of their own on the page: federal and tribal ones (the tribal
# card needs the parcel; an exempt one only in Menominee) and closed MFL.
# "mflopen" (MW1): the tax roll's open MFL parcels (open_near), which stay at any size: without a house lot lying on one, that parcel
# answered the tap ("Likely open MFL land").
LOW_NEAR = {"dnr": 60, "cfl": 60, "mfl": 60, "fed": 15, "bcpl": 15, "mflopen": 15}   # metres
LOW_CLS = ("fed", "tribal", "mfl-closed")
# MW1, at z12 only: every small lot on or within 15 m of a publicly owned tax parcel (PUBLIC_MERGE) stays too, itself
# included. Tax parcels overlap: with a house lot left out, the county's parcel under it answered the tap ("County-owned
# land"). And the ownership file keeps the small shapes near either, so the line between public land and a house lot is
# always drawn (own_tiles).
LOW_TAX_M = {"tax": 15}   # metres
LOW_ROUND_M, LOW_CELL_M = 15, 200


def _seg_near(a, b, c, d, r2):
    """Pure: do the segments a-b and c-d (metres) cross or come within sqrt(r2) of each other?"""
    def pt(p, q, s):
        dx, dy = s[0] - q[0], s[1] - q[1]
        n = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((p[0] - q[0]) * dx + (p[1] - q[1]) * dy) / n)) if n else 0.0
        return (p[0] - q[0] - t * dx) ** 2 + (p[1] - q[1] - t * dy) ** 2 <= r2
    if pt(a, c, d) or pt(b, c, d) or pt(c, a, b) or pt(d, a, b):
        return True
    side = lambda p, q, s: (q[0] - p[0]) * (s[1] - p[1]) - (q[1] - p[1]) * (s[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def low_own(pid, cls):
    """Pure (mbC2t): has this parcel a warning of its own on the page (LOW_CLS, the page's tribalLand), wherever it is?"""
    return cls in LOW_CLS or no_fips(pid) or bool(TRIBAL_PID.fullmatch(str(pid or "").strip())) or (
        cls == "exempt" and str(pid or "").strip()[:3] == "078")   # Menominee County is the reservation (TRIBAL_WHOLE)


def fill_near(layers, county=(), metres_of=None):
    """mbC2t: near(polys, road): is a parcel (polygon coordinates; road: a road or water placeholder) in, over or near (LOW_NEAR) public land, or past
    every county outline? layers: {layer: GeoJSON lines file}. county: the outline rings of the county and its neighbors.
    metres_of: other layers and distances than LOW_NEAR (tax_near)."""
    polys, dist = [], metres_of or LOW_NEAR   # (metres, or None: a DNR easement or lease, rings)
    for name in dist:
        src = layers.get(name)
        if src and src.stat().st_size:
            with open(src, encoding="utf-8") as lines:
                for line in lines:
                    ft = json.loads(line) if line.strip() else {}
                    g, far = ft.get("geometry") or {}, dist[name] if name != "dnr" or dnr_owned(ft.get("properties")) else None
                    pts = g.get("coordinates") or []
                    polys += [(far, q) for q in ([[[pts, pts]]] if g.get("type") == "Point" else [[[q, q]] for q in pts]
                                                 if g.get("type") == "MultiPoint" else polygons(g))]   # a point: a "shape" of one spot
    polys = [(far, q) for far, q in ((far, [ring for ring in poly if ring]) for far, poly in polys) if q]
    county = [ring for ring in county if ring]
    first = polys[0][1][0][0] if polys else county[0][0] if county else (0, 44.5)
    kx, ky = 111320 * math.cos(math.radians(first[1])), 110574
    r, big = max(dist.values()), LOW_CELL_M * 10
    metres = lambda rings: [[(p[0] * kx, p[1] * ky) for p in ring] for ring in rings]

    def add_edges(ring, to, far=0):   # cell -> the edges whose box meets it
        for i in range(1, len(ring)):
            a, b = ring[i - 1], ring[i]
            for cx in range(math.floor(min(a[0], b[0]) / LOW_CELL_M), math.floor(max(a[0], b[0]) / LOW_CELL_M) + 1):
                for cy in range(math.floor(min(a[1], b[1]) / LOW_CELL_M), math.floor(max(a[1], b[1]) / LOW_CELL_M) + 1):
                    to.setdefault((cx, cy), []).append((a, b, far))
    edges, boxes, line, inside = {}, {}, {}, {}
    for far, poly in polys:
        poly = metres(poly)
        for ring in poly:
            add_edges(ring, edges, far)
        b = _box([poly])
        for cx in range(math.floor(b[0] / big), math.floor(b[2] / big) + 1):
            for cy in range(math.floor(b[1] / big), math.floor(b[3] / big) + 1):
                boxes.setdefault((cx, cy), []).append((b, poly, far))
    county = metres(county)
    for ring in county:
        add_edges(ring, line)

    def out(p):   # past every county outline? One answer per cell that no outline crosses
        k = (math.floor(p[0] / LOW_CELL_M), math.floor(p[1] / LOW_CELL_M))
        if k in line:
            return not any(_in_rings(p[0], p[1], [ring]) for ring in county)
        if k not in inside:
            inside[k] = any(_in_rings(p[0], p[1], [ring]) for ring in county)
        return not inside[k]

    def near(polys, road=False):
        lot = metres([ring for poly in polys for ring in poly if ring])
        for ring in lot:
            x, y = ring[0]   # one corner inside a unit, or an edge near a unit's edge
            for b, poly, far in boxes.get((math.floor(x / big), math.floor(y / big)), ()):
                if (road or far is not None) and b[0] <= x <= b[2] and b[1] <= y <= b[3] and _in_rings(x, y, poly):
                    return True
            for i in range(len(ring)):
                a, b = ring[i - 1], ring[i]
                x0, x1, y0, y1 = min(a[0], b[0]) - r, max(a[0], b[0]) + r, min(a[1], b[1]) - r, max(a[1], b[1]) + r
                for cx in range(math.floor(x0 / LOW_CELL_M), math.floor(x1 / LOW_CELL_M) + 1):
                    for cy in range(math.floor(y0 / LOW_CELL_M), math.floor(y1 / LOW_CELL_M) + 1):
                        for c, d, far in edges.get((cx, cy), ()):
                            if far is None:
                                if not road:
                                    continue
                                far = LOW_ROUND_M
                            if (min(c[0], d[0]) <= x1 and max(c[0], d[0]) >= x0 and min(c[1], d[1]) <= y1
                                    and max(c[1], d[1]) >= y0 and _seg_near(a, b, c, d, far * far)):
                                return True
        if not lot:
            return False
        xs, ys = [p[0] for ring in lot for p in ring], [p[1] for ring in lot for p in ring]
        for cx in range(math.floor(min(xs) / LOW_CELL_M), math.floor(max(xs) / LOW_CELL_M) + 1):   # a unit inside the lot
            for cy in range(math.floor(min(ys) / LOW_CELL_M), math.floor(max(ys) / LOW_CELL_M) + 1):
                if any((road or far is not None) and _in_rings(c[0], c[1], lot) for c, _, far in edges.get((cx, cy), ())):
                    return True
        return bool(county) and any(out(p) for ring in lot for p in ring)

    return near


def cls_parcels(parcel, f, classes):
    """The lines of a county's parcel input whose tax-roll class is one of these, copied to f."""
    with open(parcel, encoding="utf-8") as lines, open(f, "w", encoding="utf-8") as out:
        for line in lines:
            line = line.strip().lstrip("\x1e")
            if line and (json.loads(line).get("properties") or {}).get("cls") in classes:
                out.write(line + "\n")
    return f


def open_near(layers, parcel, work, county=()):
    """fill_near with the open MFL parcels of the county's parcel input beside the DNR's layers (LOW_NEAR "mflopen")."""
    return fill_near({**layers, "mflopen": cls_parcels(parcel, work / "parcel-mflopen.geojson", ("mfl-open",))}, county)


def tax_near(parcel, work):
    """MW1: fill_near's test against the publicly owned tax parcels of a county's parcel input (LOW_TAX_M)."""
    return fill_near({"tax": cls_parcels(parcel, work / "parcel-public.geojson", PUBLIC_MERGE)}, metres_of=LOW_TAX_M)


def zoom_runs(src, work, tag, near=None, near12=None):
    """mbC2t: the tippecanoe runs of a parcel or ownership input (GeoJSON lines): [(first zoom, last zoom, input file)],
    one per LOW_KEEP zoom with its own filtered copy of src (whole lines, nothing added; a zoom that keeps no shape has
    no run), then FULL_Z to the top zoom with src itself. The shape's area is its own geometry's, in true metres. near:
    fill_near's test, for the parcels; near12 (MW1): a small shape it finds stays at the last of these zooms, z12. The
    ownership shapes go by area and near12."""
    files, small = [], dict.fromkeys((z for z, _ in LOW_KEEP), 0)
    try:
        for z, ha in LOW_KEEP:
            f = work / f"{tag}-z{z}.geojson"
            files.append([open(f, "w", encoding="utf-8"), f, z, ha, 0])
        with open(src, encoding="utf-8") as lines:
            for line in lines:
                line = line.strip().lstrip("\x1e")
                if not line:
                    continue
                ft = json.loads(line)
                polys, pr = polygons(ft.get("geometry")), ft.get("properties") or {}
                cls = pr.get("cls")
                area, by = area_m2(polys), False
                if near and not all(low_keep(area, cls, x[3]) for x in files):
                    by = low_own(pr.get("pid"), cls) or near(polys, ph_kind(pr.get("pid")) in ("row", "water"))
                at12 = by or bool(near12) and not low_keep(area, cls, files[-1][3]) and near12(polys)
                for x in files:
                    if low_keep(area, cls, x[3], at12 if x is files[-1] else by):
                        x[0].write(line + "\n")
                        x[4] += 1
                        small[x[2]] += not low_keep(area, cls, x[3])
    finally:
        for x in files:
            x[0].close()
    if near:   # the parcels: from the raw roll and the DNR's shapes only, so it says nothing about removals. Never for the
        # ownership shapes: in a merged file their number follows the removal list (S92)
        print("parcel tiles: small lots kept in or by public land or open MFL, with a warning of their own or at the state's edge: "
              + ", ".join(f"z{z} {n}" for z, n in small.items()))
    return [(z, z, f) for _, f, z, _, n in files if n] + [(FULL_Z, PARCEL_ZOOMS[1], src)]


OWN_TILE_NAME = ("-n", "WI Shooting Hours ownership lines", "-A", "Wisconsin Statewide Parcel Map Initiative V12")


def own_tile_cmd(dst, src, pts, keep, z0=PT_Z, z1=PARCEL_ZOOMS[1]):
    """Pure: one tippecanoe call for the own file (own_tiles joins them). Keeps only OWN_TILE_KEYS, writes no tilestats,
    -r1 keeps every label point at every zoom of the run (so the PT_Z tiles hold every point: verify_own_tiles reads
    them). The ownpt layer only in the runs from PT_Z, and only when there is a point (a county without public
    land has none since S126A)."""
    return (["tippecanoe", "-o", str(dst), *keep, "--no-tile-stats", *[x for k in OWN_TILE_KEYS for x in ("-y", k)],
             f"-Z{z0}", f"-z{z1}", *OWN_TILE_NAME,
             "-r1", "-L", f"own:{src}"] + (["-L", f"ownpt:{pts}"] if z0 >= PT_Z and pts.stat().st_size else []))


def own_tiles(dst, src, pts, keep, work, near12=None):
    """Tiles the own file (mbC2t): zoom_runs' tippecanoe runs, then one tile-join into dst, without tilestats (which
    tile-join would add back: C3). near12 (MW1): the small shapes that stay at z12, by place alone. Returns the runs'
    .mbtiles (their sizes are logged)."""
    parts = []
    for z0, z1, f in zoom_runs(src, work, "own", near12=near12):
        parts.append(work / f"own-z{z0}.mbtiles")
        run(own_tile_cmd(parts[-1], f, pts, keep, z0, z1))
    run(["tile-join", "-o", str(dst), "--force", "--quiet", "--no-tile-size-limit", "--no-tile-stats", *OWN_TILE_NAME,
         *map(str, parts)])
    return parts


def pm_each(path, tid_end=None):
    """Yields (tile id, decompressed tile bytes) of a PMTiles v3 vector file in directory order, each stored tile once
    (a run of identical tiles is one entry), tile ids below tid_end only when given. Raises ValueError on anything that
    isn't PMTiles v3 MVT."""
    with open(path, "rb") as f:
        head = f.read(127)
        if len(head) < 127 or head[:7] != b"PMTiles" or head[7] != 3 or head[99] != 1:
            raise ValueError("not a PMTiles v3 vector file")
        rdo, rdl, _, _, ldo, _, tdo = struct.unpack("<7Q", head[8:64])
        icomp, tcomp = head[97], head[98]
        if icomp not in (1, 2) or tcomp not in (1, 2):
            raise ValueError("unsupported PMTiles compression")

        def read(off, ln, comp):
            f.seek(off)
            b = f.read(ln)
            if len(b) != ln:
                raise ValueError("truncated PMTiles file")
            return gzip.decompress(b) if comp == 2 else b

        def walk(off, ln, depth):
            if depth > 4:
                raise ValueError("PMTiles directories nested too deep")
            for tid, rl, length, o in _pm_dir(read(off, ln, icomp)):
                if tid_end is not None and tid >= tid_end:
                    break
                if rl == 0:
                    yield from walk(ldo + o, length, depth + 1)
                else:
                    yield tid, read(tdo + o, length, tcomp)
        yield from walk(rdo, rdl, 0)


def verify_own_tiles(path, deep=False):
    """S126A (C3, C4): the check on a built own-<fips>.pmtiles ITSELF, before it is tiled into a fragment, before the
    assemble job moves it into the map data and stamps ownv, and before a restore keeps a deployed copy. The PMTiles
    metadata lists only the layers own (fields exactly {o}) and ownpt (fields within {c, f, g, d, b}) and has no
    tilestats; and the tiles themselves carry no other layer or property key: every tile up to PT_Z, where the label
    points start (mbC2t; with -r1 its tiles hold every one; a listed ownpt layer not met by then is refused), or with
    deep=True every tile of the file (the county job). So a file with
    a parcel ID p on a point (one built before the cut, or by a wrong keep list) never passes, whatever a manifest says
    about it. Raises Fail (fixed words); returns how many tiles it read."""
    try:
        with open(path, "rb") as f:
            head = f.read(127)
            if len(head) < 127 or head[:7] != b"PMTiles" or head[7] != 3 or head[99] != 1:
                raise ValueError("not a PMTiles v3 vector file")
            mo, ml = struct.unpack("<2Q", head[24:40])
            if not 0 < ml <= OWN_META_MAX or head[97] not in (1, 2):
                raise ValueError("no metadata")
            f.seek(mo)
            raw = f.read(ml)
        if len(raw) != ml:
            raise ValueError("truncated PMTiles file")
        raw = gzip.decompress(raw) if head[97] == 2 else raw
        meta = json.loads(raw.decode("utf-8"))
        seen, n = {}, 0
        for _, tile in pm_each(path, None if deep else pm_tileid(max(head[100], PT_Z) + 1, 0, 0)):
            n += 1
            for name, keys in mvt_layer_keys(tile).items():
                seen.setdefault(name, set()).update(keys)
    except Fail:
        raise
    except Exception:   # noqa: BLE001  (any unreadable file is refused the same way; never the message)
        raise Fail("ownership tiles: the own file isn't a readable PMTiles vector file") from None
    if (isinstance(meta, dict) and "tilestats" in meta) or b"tilestats" in raw:
        raise Fail("ownership tiles: the own file's metadata carries tilestats")
    vl = meta.get("vector_layers") if isinstance(meta, dict) else None
    if not isinstance(vl, list) or not vl or any(
            not isinstance(x, dict) or not isinstance(x.get("id"), str) or not isinstance(x.get("fields"), dict) for x in vl):
        raise Fail("ownership tiles: the own file's metadata has no layer list")
    listed = {x["id"]: set(x["fields"]) for x in vl}
    if len(listed) != len(vl) or "own" not in listed or listed["own"] != OWN_TILE_FIELDS["own"] \
            or any(k not in OWN_TILE_FIELDS or not v <= OWN_TILE_FIELDS[k] for k, v in listed.items()):
        raise Fail("ownership tiles: the own file's metadata lists a layer or field other than own {o} and "
                   "ownpt {c, f, g, d, b}")
    if not n or "own" not in seen:
        raise Fail("ownership tiles: the own file has no ownership tile at its lowest zoom")
    if any(k not in OWN_TILE_FIELDS or not v <= OWN_TILE_FIELDS[k] for k, v in seen.items()):
        raise Fail("ownership tiles: a tile carries a layer or property other than own {o} and ownpt {c, f, g, d, b}")
    if "ownpt" in listed and "ownpt" not in seen:   # points this read never met can't be vouched for
        raise Fail("ownership tiles: the own file lists label points that none of the tiles read hold")
    return n


def own_want(lst):
    """The assemble job's own answer to "which own-file mode may this run publish" (S126A, A1 / A3): the ownv number,
    worked out from the run's whole removal-list state lst (merge_lists() / list_state(): read, version key, entries,
    pending, err) and the repo variable, never from what a fragment or a county job says about itself. 2 (merged) only
    when OWN_MERGE is exactly "true" and the list was read without a problem, with a version key, 0 entries and 0
    pending sets; 3 (unmerged) otherwise; None when the list state or its counts aren't known (then no own file is
    published or kept at all). finish(), restore() and guard() use it."""
    if not isinstance(lst, dict) or type(lst.get("entries")) is not int or type(lst.get("pending")) is not int \
            or lst["entries"] < 0 or lst["pending"] < 0:
        return None
    quiet = lst.get("read") is True and not lst.get("err") and bool(lst.get("key")) and lst["entries"] + lst["pending"] == 0
    return 2 if quiet and os.environ.get(OWN_MERGE_VAR) == "true" else 3


def own_file_ok(src):
    """Does this own file (a path, or its bytes) pass verify_own_tiles? Never raises."""
    import tempfile
    try:
        if isinstance(src, (bytes, bytearray)):
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / "own.pmtiles"
                f.write_bytes(src)
                verify_own_tiles(f)
        else:
            verify_own_tiles(src)
        return True
    except Exception:   # noqa: BLE001  (unreadable = not kept)
        return False


def ownv_ok(c):
    """Pure: does county entry c carry an own-file mode number exactly as finish() writes it (the int 2 or 3)?"""
    return isinstance(c, dict) and type(c.get("ownv")) is int and c["ownv"] in (2, 3)


# S92: the only fields the ownership log line (and the assemble job's totals) may print. Every one is removal-free: worked
# out from the parcel geometry, the tax-roll class, the parcel IDs and the public shapes, never from names or the removal
# list. Totals are summed over whichever counties built ownership in a run, so two runs whose county sets differ by one
# give that county's numbers by subtraction (mbC1b-2): a removal-dependent field here (owner shapes, owner groups, owner
# label points, Private) would reveal that county's removal count. check.py pins this tuple; a new field fails it until
# it's classified.
OWN_LOG_FIELDS = ("parcels", "pubpoints", "pubgrid", "pub", "pubmulti", "publoose", "gridfail", "polemove", "poledrop",
                  "polenobudget", "roomfail", "nofit", "gridcoarse", "gridunmoved", "exempt", "placeholder")


def own_nums(st, n_in, ost=None):
    """The ownership layer's log counts (summed over counties when several are built: see finish()), exactly the
    OWN_LOG_FIELDS, all removal-free (S92): parcels (parcel features with a shape); pubpoints (public label points: poles +
    grid, OL1's n_pub); pub / pubmulti (public parcels merged by class / classes with several, PL1); publoose (public
    parcels left unmerged when their union failed); pubgrid (public label grid points, PL2); gridfail (public groups whose
    grid was skipped plus grid points dropped by grid_ok); polemove / poledrop / polenobudget (PL2w, dry_spots); roomfail /
    nofit (OL1: public groups whose grid room wasn't measured, public label points that can never show); gridcoarse /
    gridunmoved (PL3: public label grid nodes moved on the coarse ring only / not moved, over PUB_GRID_MOVES); exempt (public-class
    parcels with a real ID that don't merge by class) and placeholder (placeholder IDs), from the ID and class alone. Never
    owner shapes, owner groups, owner label points or Private: they change with the removal list."""
    ost = ost or {}
    d = {"parcels": n_in, "pub": st["pub"], "pubmulti": st["pubmulti"], "exempt": st["exempt"], "placeholder": st["phid"]}
    d.update({k: ost.get(k, 0) for k in OWN_LOG_FIELDS if k not in d})
    return d


def own_line(d):
    """The count-only ownership log line. Reads only OWN_LOG_FIELDS (anything else in d is never printed, S92)."""
    d = {k: d.get(k, 0) for k in OWN_LOG_FIELDS}
    return (f"{d['parcels']} parcels; {d['pubpoints']} public label points ({d['pubgrid']} on public land's label grid); "
            f"{d['pub'] - d['publoose']} public parcels merged by land class ({d['pubmulti']} classes with several)"
            + (f", {d['publoose']} public parcels left unmerged this build" if d["publoose"] else "")
            + (f", {d['gridfail']} public label grid groups / points skipped this build" if d["gridfail"] else "")
            + (f", {d['polemove']} public poles moved off water" if d["polemove"] else "")
            + (f", {d['poledrop']} public poles dropped (on water or no room off it)" if d["poledrop"] else "")
            + (f", {d['polenobudget']} public poles near water not moved (over budget)" if d["polenobudget"] else "")
            + (f", {d['roomfail']} public label grid groups without measured room" if d["roomfail"] else "")
            + (f", {d['nofit']} public land label points too small to ever show" if d["nofit"] else "")
            + (f", {d['gridcoarse']} public label grid nodes moved on the coarse ring only (over the move budget)"
               if d["gridcoarse"] else "")
            + (f", {d['gridunmoved']} public label grid nodes not moved (over the move budget)" if d["gridunmoved"] else "")
            + f"; never merged by rule: {d['exempt']} public not merged (exempt), {d['placeholder']} placeholder IDs")


def build_own(parcel, names, rows, county, supp, work, obase=0, nums=None, lbls=None, fips=None, say=print, pub_cache=None,
              water=None, key="", info=None):
    """Groups, re-checks (verify_ownership) and builds the public own file's tile inputs and, in private, the owner label
    rows, from a names dict that passed verify_names. S126A: (1) the owner-name grouping and its union always run, in
    private, for the names API label rows (lbls: owner_points(), the same in both modes); (2) the gate own_merged(supp,
    key) picks what the public file is drawn from: that same grouping (merged mode) or plain_groups(), which takes no
    names and no list (unmerged mode); (3) verify_ownership(drawn=True) works the mode out again by itself and refuses
    an owner merge the gate should not have allowed. Returns (shapes file, points file, log line); fills nums
    (own_nums), lbls and info["merged"] (the mode built, for the fragment's ownm) when given; pub_cache: see
    ownership() (PL1f); water: water_index() of the county's basemap (PL2w: public label points stay off water); key:
    the removal list's version key this build read ("" = none: unmerged). Raises on any failure."""
    parcels = parcel_list(parcel)
    groups, st = ownership_groups(parcels, names, hidden_ids(supp, county), fips)
    verify_ownership(groups, parcels, rows, county, supp, fips)
    geoms = parcel_geoms(parcel)
    if len(geoms) != len(parcels):
        raise Fail("ownership: the parcel file and the groups disagree")
    pieces = union_groups(geoms, owner_multi(groups), work)   # private: label rows in every mode, shapes only if merged
    rows_l = owner_points(groups, parcels, geoms, pieces)
    merged = own_merged(supp, key)
    drawn = groups if merged else plain_groups(parcels, fips)
    verify_ownership(drawn, parcels, rows, county, supp, fips, drawn=True, key=key)
    ost = {}
    f, fp, n_in, _, _ = ownership(parcel, drawn, work, parcels, obase, pieces if merged else None, fips, ost, say,
                                  pub_cache, water, geoms)
    d = own_nums(st, n_in, ost)
    if nums is not None:
        nums.update(d)
    if lbls is not None:
        lbls.extend(rows_l)
    if info is not None:
        info["merged"] = merged
    return f, fp, own_line(d)


OWN_SELFTEST = {}   # the one result per process: True, or the reason it failed
# OL6 (C5): the removal drill on the owner label rows, with the real GDAL, where the rows are built. Its own result
# (the own file's self-test above the tiling step is a different proof, about the public file): a failure withholds
# this build's label rows (a tap still names the owner) and leaves the own file alone.
ROWS_SELFTEST = {}   # the one result per process: True, or the reason it failed
SELFTEST_PT_DEG, SELFTEST_R_M = 1e-4, 2.0   # how far a kept piece's pole (degrees) and room (metres) may differ


def selftest_drill(lab):
    """Pure (OL6, C5): rows_selftest's rules over its five builds' label rows (lab: [hide BETA, hide pair member 2,
    hide every named parcel, hide the first-listed 1, hide the deepest piece 4], each a sorted list of (p, lon, lat, r,
    floor)). Returns "" or the first rule broken (fixed words, no data)."""
    P = lambda n: f"00100000000{n}"
    same = lambda a, b: (a[0] == b[0] and a[4] is b[4] and abs(a[1] - b[1]) <= SELFTEST_PT_DEG
                         and abs(a[2] - b[2]) <= SELFTEST_PT_DEG and abs(a[3] - b[3]) <= SELFTEST_R_M)
    if len(lab) != 5:
        return "the label rows' self-test didn't run its five builds"
    ids = [sorted(r[0] for r in rows) for rows in lab]
    base, no2, none, no1, no4 = lab
    pair = [r for r in base if r[0] in (P(1), P(2))]
    lone = [r for r in base if r[0] == P(4)]
    if len(base) != 2 or len(pair) != 1 or len(lone) != 1 or not all(r[4] is True for r in base):
        return "the label rows aren't one floor row per owner piece"
    if none:
        return "a label row was left with every named parcel hidden"
    if ids[1] != [P(1), P(3), P(4)] or ids[3] != [P(2), P(3), P(4)] or len(no4) != 2 or P(4) in ids[4] or P(3) not in ids[4]:
        return "a hidden parcel kept a label row, or a piece that stayed lost its own"
    if not all(r[4] is True for rows in (no2, no1, no4) for r in rows):
        return "a piece's floor mark moved with a removal elsewhere"
    # The lone parcel is square on the ground, so its pole is its centre: its row must be the same row. The pair is a
    # 2 x 1 box whose every point on its middle line is equally deep, so its row is compared by parcel (either member),
    # floor mark and room only.
    if not all(same(lone[0], r) for rows in (no2, no1) for r in rows if r[0] == P(4)) \
            or not any(r[0] in (P(1), P(2)) and abs(r[3] - pair[0][3]) <= SELFTEST_R_M for r in no4):
        return "a removal changed the label row of another piece of the same owner"
    return ""


def rows_selftest(work):
    """OL6 (C5), with the real GDAL: hiding a parcel changes the label rows of the piece that held it and no other row
    of that owner. A tiny fake county (ALPHA: a touching pair, 1 and 2, and apart from it parcel 4, twice as wide: the
    owner's deepest piece; BETA: parcel 3; every parcel square on the ground) goes through build_own five times with
    five removal lists: BETA hidden (the reference), then a pair member, every parcel, ALPHA's first-listed parcel, and
    its deepest piece. selftest_drill reads the rows: one floor row per piece, keyed to a parcel of that piece; the
    other pieces' rows as in the reference (the same parcel ID and floor mark, the lone square's point within
    SELFTEST_PT_DEG and room within SELFTEST_R_M: a real union may write a ring from another start, which can move a
    pole by the search's precision); no row for a hidden parcel; none at all with every parcel hidden. Returns True, or
    why not (a short reason, no data); cached per process. A failure means no owner label rows this build."""
    if "r" in ROWS_SELFTEST:
        return ROWS_SELFTEST["r"]
    d = work / "rows-selftest"
    try:
        x, y, c, fips, county = -90.5, 44.5, 0.002, "001", "SELFTEST"
        cx = round(c / math.cos(math.radians(y)), 6)   # as long on the ground as c degrees of latitude
        sq = lambda i, j, n=1: {"type": "Polygon", "coordinates": [[[x + i * cx, y + j * c], [x + (i + n) * cx, y + j * c],
                                                                    [x + (i + n) * cx, y + (j + n) * c],
                                                                    [x + i * cx, y + (j + n) * c], [x + i * cx, y + j * c]]]}
        fx = [("001000000001", ["ALPHA TEST"], (0, 0)), ("001000000002", ["ALPHA TEST"], (1, 0)),
              ("001000000003", ["BETA TEST"], (3, 0)), ("001000000004", ["ALPHA TEST"], (5, 0, 2))]
        rows, lab = [(p, o) for p, o, _ in fx], []
        for hide in ((3,), (2,), (1, 2, 3, 4), (1,), (4,)):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            pf = d / "parcel.geojson"
            pf.write_text("".join(json.dumps(feature("parcel", {"pid": p}, sq(*ij))) + "\n" for p, _, ij in fx),
                          encoding="utf-8")
            supp = {"version": 1, "parcels": [{"id": f"00100000000{h}", "county": county} for h in hide], "pending_noise": []}
            rows_l = []
            build_own(pf, plan(rows, county, supp, True)[0], rows, county, supp, d, lbls=rows_l, fips=fips,
                      say=lambda s: None, key="selftest")
            lab.append(sorted(rows_l))
        r = selftest_drill(lab) or True
    except Exception as e:   # noqa: BLE001  (any problem: no label rows this build)
        r = f"self-test failed ({where(e)})"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    ROWS_SELFTEST["r"] = r
    return r


def rows_gate(lbls, work, say, label=""):
    """OL6 (C5): the owner label rows a county build may put in its shards: lbls while rows_selftest() (the removal
    drill on the real GDAL) passes, else none, with a warning (fixed words and the self-test's reason: no data). The
    names, the tap index and the own file are not touched. No rows: nothing to test."""
    if not lbls:
        return lbls
    ok = rows_selftest(work)
    if ok is True:
        return lbls
    say(f"::warning::map data:{label} the owner label rows didn't pass their self-test ({ok}); no owner labels this "
        "build (a tap still names the owner)")
    return []


def own_selftest(work, keep):
    """S126A (A2), with the real GDAL and tippecanoe, where the own files are built: in unmerged mode nothing in the
    built own FILE comes from names, the removal list or an owner group. A tiny fake county (six square parcels: one
    owner's touching pair, a second owner, a state pair; each about 3.5 ha, so only the state pair is in the z10 run) is
    built to its own.pmtiles three times through build_own + own_tiles, each with another non-empty removal list (so each is unmerged whatever OWN_MERGE says): an entry that
    hides the lone owner; one that hides a member of the touching pair; one that hides both owners' parcels. The three
    files must be byte-identical, pass verify_own_tiles (every tile), and the label rows must differ (the lists did
    reach the private side). Returns True, or why not (a short reason, no data); cached per process. A failure means
    no own file this build (tax-parcel lines)."""
    if "r" in OWN_SELFTEST:
        return OWN_SELFTEST["r"]
    d = work / "own-selftest"
    try:
        x, y, c, fips, county = -90.5, 44.5, 0.002, "001", "SELFTEST"
        sq = lambda i, j: {"type": "Polygon", "coordinates": [[[x + i * c, y + j * c], [x + (i + 1) * c, y + j * c],
                                                               [x + (i + 1) * c, y + (j + 1) * c], [x + i * c, y + (j + 1) * c],
                                                               [x + i * c, y + j * c]]]}
        fx = [("001000000001", None, ["ALPHA TEST"], (0, 0)), ("001000000002", None, ["ALPHA TEST"], (1, 0)),
              ("001000000003", None, ["BETA TEST"], (3, 0)), ("001000000004", None, ["ALPHA TEST"], (5, 0)),
              ("001000000005", "state", ["STATE TEST"], (0, 2)), ("001000000006", "state", ["STATE TEST"], (1, 2))]
        rows = [(p, o) for p, _, o, _ in fx]
        got, lab = [], []
        for hide in (["001000000003"], ["001000000002"], ["001000000001", "001000000002", "001000000003", "001000000004"]):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            pf = d / "parcel.geojson"
            pf.write_text("".join(json.dumps(feature("parcel", dict({"pid": p}, **({"cls": k} if k else {})), sq(*ij))) + "\n"
                                  for p, k, _, ij in fx), encoding="utf-8")
            supp = {"version": 1, "parcels": [{"id": h, "county": county} for h in hide], "pending_noise": []}
            names = plan(rows, county, supp, True)[0]
            rows_l, info = [], {}
            src, pts, _ = build_own(pf, names, rows, county, supp, d, lbls=rows_l, fips=fips, say=lambda s: None,
                                    key="selftest", info=info)
            if info.get("merged") is not False:
                raise Fail("the self-test built in merged mode")
            own_tiles(d / "own.pmtiles", src, pts, keep, d)
            verify_own_tiles(d / "own.pmtiles", deep=True)
            got.append((d / "own.pmtiles").read_bytes())
            lab.append(sorted(rows_l))
        why = ("the own file changes with the removal list" if len(set(got)) != 1 else
               "the label rows didn't follow the removal list" if lab[0] == lab[1] or lab[2] else "")
        r = True if not why else why
    except Exception as e:   # noqa: BLE001  (any problem: no own file this build)
        r = f"self-test failed ({where(e)})"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    OWN_SELFTEST["r"] = r
    return r


# ---------- Names API shards (card NA4; design names-api-design.md §1, §2.5) ----------
# The names lookup Lambda (wi-hours-removals, internal/names) answers label / tap / section requests from private weekly
# shards in the names bucket, written by tools/names_publish.py:
#   names/<run>/<fips>/<x>-<y>.json   one z13 tile of one county: {l: [[p, lon, lat, r, name, name2?], ...] by r desc,
#                                     t: {pid: [name, name2?]}, b: [i, ...]} (l = ownership label points, the point
#                                     in the tile; t = every named parcel whose bbox touches the tile; b, S126A = the
#                                     indexes into l of the floor points, ascending, [] when none: always written)
#   names/<run>/sections.json         {v: 1, run, tiles: {"x-y": [fips, ...]}, sec: {"n": {"x0-y0": named count}}} for
#                                     the fixed section grid (n = 2, 3, 4; x0, y0 multiples of n)
#   control.json                      {live, run, built, counties}, written last by the publisher
# The format is pinned by data/api-contract-names-v1.json and, for b and the answers' pt rows, by
# data/api-contract-names-v1-points.json (the Lambda's fixtures; each sha256 is pinned in both repos). The
# shards hold exactly the names file's entries (same names, same removals), so they're built only where a names file is
# (NAMES_LIVE, NAMES_COUNTIES, every names check passed), re-derived from the raw rows by verify_shards(), and checked
# against the published names file again by the assemble job (check_shards()).
SHARD_ZOOM = 13
SECTION_SIZES = (2, 3, 4)
API_PID = re.compile(r"[0-9]{3}[0-9A-Za-z .\-/]{1,40}")   # the Lambda's reParcel (contract.go)
API_NAME_MAX = 200                                          # runes per name field (contract.go MaxNameLen)
API_RUN = re.compile(r"[0-9]{1,20}-[0-9]{1,3}")             # a run tag the Lambda's control parser accepts
# S140 (SecOps, S126A): bounds of their own on what a shard's label rows can make an answer carry.
API_R_MAX = 10000          # a label row's r (inscribed radius, metres): name_shards() clamps to it, _shard_form() refuses more
SECTION_PT_PER_NAME = 4    # label rows a section answer can carry (its pt) per named parcel of the section ...
SECTION_PT_SLACK = 64      # ... plus this many (a small section of many-part parcels); verify_shards() refuses more


def api_name_ok(x):
    """Pure: a name the Lambda's contract accepts (validName: non-empty, trimmed, <= 200 runes, no control characters or
    line / paragraph separators)."""
    return isinstance(x, str) and bool(x) and x.strip() == x and len(x) <= API_NAME_MAX and not any(
        ord(c) < 0x20 or ord(c) == 0x7f or 0x80 <= ord(c) < 0xa0 or c in "  " for c in x)


def api_ok(pid, own, fips):
    """Pure: may this parcel be in the names API? Its ID is the county's (FIPS prefix: the Lambda finds a tap's county by
    it) in the contract's ID shape, with [name] / [name, name2] the contract accepts. Anything else is left out (reads
    "Private" like any other parcel without a name)."""
    return isinstance(pid, str) and pid[:3] == fips and len(pid) <= 43 and bool(API_PID.fullmatch(pid)) \
        and isinstance(own, list) and 1 <= len(own) <= 2 and all(api_name_ok(x) for x in own)


def tile_lon(x, z=SHARD_ZOOM):
    return x / 2 ** z * 360 - 180


def tile_lat(y, z=SHARD_ZOOM):
    return math.degrees(math.atan(math.sinh(math.pi - 2 * math.pi * y / 2 ** z)))


def in_tile(lon, lat, x, y, z=SHARD_ZOOM):
    """The Lambda's inTile: west / north edges inclusive, east / south exclusive (a point is in exactly one tile)."""
    return tile_lon(x, z) <= lon < tile_lon(x + 1, z) and tile_lat(y + 1, z) < lat <= tile_lat(y, z)


def tile_of(lon, lat, z=SHARD_ZOOM):
    """Pure: the z13 tile (x, y) holding a point by in_tile()'s rule (the float formula, nudged at an exact edge)."""
    n = 2 ** z
    x = min(n - 1, max(0, int(math.floor((lon + 180) / 360 * n))))
    y = min(n - 1, max(0, int(math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n))))
    for dx in (0, -1, 1):
        for dy in (0, -1, 1):
            if in_tile(lon, lat, x + dx, y + dy, z):
                return x + dx, y + dy
    return x, y


def box_tiles(box):
    """Pure: every z13 tile a [west, south, east, north] box touches."""
    x0, y0 = tile_of(box[0], box[3])
    x1, y1 = tile_of(box[2], box[1])
    return [(x, y) for x in range(min(x0, x1), max(x0, x1) + 1) for y in range(min(y0, y1), max(y0, y1) + 1)]


def _walk_xy(c, out):
    if isinstance(c, (list, tuple)) and len(c) >= 2 and all(isinstance(v, (int, float)) for v in c[:2]):
        out[0], out[1] = min(out[0], c[0]), min(out[1], c[1])
        out[2], out[3] = max(out[2], c[0]), max(out[3], c[1])
    elif isinstance(c, (list, tuple)):
        for v in c:
            _walk_xy(v, out)


def parcel_boxes(path):
    """{pid: [west, south, east, north]} over every feature of each parcel ID in the parcel tile file (no names in it)."""
    boxes = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ft = json.loads(line)
        pid = str((ft.get("properties") or {}).get("pid") or "")
        b = [math.inf, math.inf, -math.inf, -math.inf]
        _walk_xy((ft.get("geometry") or {}).get("coordinates"), b)
        if pid and b[0] <= b[2]:
            o = boxes.get(pid)
            boxes[pid] = b if not o else [min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])]
    return boxes


def tkey(x, y):
    return f"{x}-{y}"


def name_shards(names, boxes, labels, fips):
    """Pure. names: the names file's dict (plan() with removals applied, verify_names passed); boxes: parcel_boxes();
    labels: [(p, lon, lat, r, floor)] from owner_points() (one row per owner piece with room; floor: its own floor
    mark, a bool); fips: the county. Returns {"x-y": {"l": [[p, lon, lat, r, *names]...] (r desc, then p, lon, lat, floor
    first: a total order), "t": {pid: names}, "b": [indexes into l of the floor points, ascending]}} for every z13 tile
    with anything in it. Parcels without geometry or failing api_ok() are left out. S126A (S141): b is carried, never
    worked out here: this function reads names only to drop a row and to copy a name, so a row that stays has the floor
    mark owner_points() gave it whatever else the names dict holds. r is clamped to 0..API_R_MAX (S140)."""
    out = {}
    new = lambda: {"l": [], "t": {}, "b": []}
    for pid, own in names.items():
        if pid in boxes and api_ok(pid, own, fips):
            for x, y in box_tiles(boxes[pid]):
                out.setdefault(tkey(x, y), new())["t"][pid] = list(own)
    for p, lon, lat, r, floor in labels:
        if type(floor) is not bool:
            raise Fail("names API shards: a label point's floor mark isn't a bool")
        own = names.get(p)
        if own and api_ok(p, own, fips) and all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lon, lat, r)):
            x, y = tile_of(lon, lat)
            # l holds (row, floor) pairs until the sort below
            out.setdefault(tkey(x, y), new())["l"].append(
                ([p, lon, lat, round(min(max(0.0, r), float(API_R_MAX)), 2), *own], floor))
    for sh in out.values():
        # A total order (S3CH): two label points of one parcel with the same rounded radius used to keep their input
        # order, so the same data could give different shard bytes (and a full names upload every run).
        sh["l"].sort(key=lambda rf: (-rf[0][3], rf[0][0], rf[0][1], rf[0][2], not rf[1]))
        sh["b"] = [i for i, rf in enumerate(sh["l"]) if rf[1]]
        sh["l"] = [rf[0] for rf in sh["l"]]
    return out


def shard_floors(tiles):
    """Pure (S126A): across one county's shards (already through _shard_form), every parcel with a label row has exactly
    one floor row (owner_points() marks each ID's deepest row; OL6: a row carries the ID of the parcel its point is on).
    Raises Fail (no ID in it). Returns how many parcels have label rows."""
    rows, floors = {}, {}
    for sh in tiles.values():
        marked = set(sh["b"])
        for i, row in enumerate(sh["l"]):
            rows[row[0]] = rows.get(row[0], 0) + 1
            floors[row[0]] = floors.get(row[0], 0) + (i in marked)
    if any(n != 1 for n in floors.values()):
        raise Fail("names API check: a labelled parcel doesn't have exactly one floor point")
    return len(rows)


def section_rows_ok(tiles):
    """Pure (S140): for every fixed-grid section (SECTION_SIZES) of one county's shards, the label rows a section answer
    would carry (rows of the section's tiles whose parcel is named in the section: the Lambda's pt) number at most
    SECTION_PT_PER_NAME x the section's named parcels + SECTION_PT_SLACK. Raises Fail. Returns the sections looked at."""
    n_sec = 0
    for n in SECTION_SIZES:
        named, rows = {}, {}
        for k, sh in tiles.items():
            x, y = map(int, k.split("-"))
            sec = (x - x % n, y - y % n)
            named.setdefault(sec, set()).update(sh["t"])
            rows.setdefault(sec, []).extend(row[0] for row in sh["l"])
        for sec, ps in rows.items():
            if sum(p in named[sec] for p in ps) > SECTION_PT_PER_NAME * len(named[sec]) + SECTION_PT_SLACK:
                raise Fail("names API check: a section holds more label points than its named parcels allow")
        n_sec += len(rows)
    return n_sec


def on_box(lon, lat, box, slack=None):
    """Pure (OL6): is a label point inside its parcel's box [west, south, east, north] (parcel_boxes: every feature of
    the ID) with slack metres (default ROW_BOX_SLACK_M) to spare? No box: no."""
    if not box:
        return False
    slack = ROW_BOX_SLACK_M if slack is None else slack
    dx, dy = slack / (111320 * math.cos(math.radians(lat))), slack / 110540
    return box[0] - dx <= lon <= box[2] + dx and box[1] - dy <= lat <= box[3] + dy


def _shard_form(tiles, fips, own_of, labelable=None, boxes=None):
    """Shared strict checks of a shards dict (verify_shards / check_shards). own_of(pid) -> the only names this parcel may
    carry, or None (not allowed). Each shard is exactly {l, t, b} (b: S126A, the writer always writes it; the Lambda also
    reads a shard without one), every r within 0..API_R_MAX (S140). Returns (pairs {(pid, tile)}, label count). Raises Fail (never quoting an ID or name)."""
    if not isinstance(tiles, dict):
        raise Fail("names API check: shards aren't a tile map")
    pairs, n_l = set(), 0
    for k, sh in tiles.items():
        m = re.fullmatch(r"(0|[1-9][0-9]{0,3})-(0|[1-9][0-9]{0,3})", str(k))
        if not m or max(int(m.group(1)), int(m.group(2))) >= 2 ** SHARD_ZOOM:
            raise Fail("names API check: a shard key isn't a z13 tile")
        x, y = int(m.group(1)), int(m.group(2))
        if not isinstance(sh, dict) or set(sh) != {"l", "t", "b"} or not isinstance(sh["l"], list) \
                or not isinstance(sh["t"], dict) or not (sh["l"] or sh["t"]):
            raise Fail("names API check: a shard isn't {l, t, b} (no other fields, never empty)")
        # S126A: b as the Lambda's floors() reads it: ints (never a bool or a float), each a row of l, strictly ascending.
        if not isinstance(sh["b"], list) or any(type(i) is not int or not 0 <= i < len(sh["l"]) for i in sh["b"]) \
                or any(a >= b_ for a, b_ in zip(sh["b"], sh["b"][1:])):
            raise Fail("names API check: a shard's floor list b isn't ascending indexes into l")
        for pid, own in sh["t"].items():
            if not api_ok(pid, own, fips) or own != own_of(pid):
                raise Fail("names API check: a shard names a parcel that may not have that name here")
            if boxes is not None and (pid not in boxes or (x, y) not in box_tiles(boxes[pid])):
                raise Fail("names API check: a parcel is in a tile its outline doesn't touch")
            pairs.add((pid, k))
        last = math.inf
        for row in sh["l"]:
            if not isinstance(row, list) or not 5 <= len(row) <= 6:
                raise Fail("names API check: a label point isn't [p, lon, lat, r, name, name2?]")
            p, lon, lat, r, own = row[0], row[1], row[2], row[3], row[4:]
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (lon, lat, r)) \
                    or r < 0 or r > last or not in_tile(lon, lat, x, y):
                raise Fail("names API check: a label point is out of its tile or out of order")
            if r > API_R_MAX:   # S140
                raise Fail("names API check: a label point's r is over API_R_MAX")
            if not api_ok(p, own, fips) or own != own_of(p) or (labelable is not None and p not in labelable):
                raise Fail("names API check: a label point names a parcel that may not be labelled")
            if boxes is not None and not on_box(lon, lat, boxes.get(p)):   # OL6 (C3)
                raise Fail("names API check: a label point isn't on its own parcel")
            last, n_l = r, n_l + 1
    return pairs, n_l


def verify_shards(tiles, rows, county, supp, fips, boxes, parcels):
    """Independent privacy re-check of a county's shards before they leave the county job, worked out again from the raw
    rows, the removal list and the parcel file rather than trusting plan() / name_shards(): exactly verify_names'
    expected named set (agreeing, unredacted names minus removals, api_ok), each parcel in exactly the tiles its outline
    touches, label points only for parcels that may merge (not removed / decoy / redacted / disagreeing / public /
    placeholder), inside their tile and on their own parcel (OL6: within ROW_BOX_SLACK_M of the box of the ID's
    outlines, worked out from the parcel file, not from owner_points()); exactly one floor row per labelled parcel (shard_floors, S126A) and no section
    with more label rows than its named parcels allow (section_rows_ok, S140). Pure; raises Fail. Returns counts (tiles,
    parcels, labels)."""
    if not isinstance(supp, dict):
        raise Fail("names API check: no removal list (names need one, even an empty one)")
    if supp.get("pending_noise"):
        raise Fail("names API check: the removal list has pending decoy sets, but decoys are off (mb19)")
    by_id = {}
    for sid, own in rows:
        if sid:
            by_id.setdefault(sid, []).append(own)
    hidden = hidden_ids(supp, county)
    expect = {k: owns[0] for k, owns in by_id.items()
              if owns[0] and all(x == owns[0] for x in owns) and k not in hidden
              and not any(not x or x != " ".join(x.split()) or REDACTED.search(x) for x in owns[0])
              and api_ok(k, owns[0], fips)}
    cls = {}
    for pid, c in parcels:
        if pid:
            cls.setdefault(pid, set()).add(c)
    labelable = {k for k in expect if k in cls and not placeholder_id(k) and not (cls[k] & PUBLIC_CLS)}
    pairs, n_l = _shard_form(tiles, fips, expect.get, labelable, boxes)
    shard_floors(tiles)
    section_rows_ok(tiles)
    want = {(k, tkey(x, y)) for k in expect if k in boxes for x, y in box_tiles(boxes[k])}
    if pairs != want:
        raise Fail("names API check: the shards don't hold exactly the named parcels of each tile")
    return {"tiles": len(tiles), "parcels": len({p for p, _ in pairs}), "labels": n_l}


def check_shards(tiles, names, fips):
    """Assemble job: a county's shards against the names file it publishes (verify_names passed in the county job): only
    its parcels, with its exact names, in the contract's form, one floor row per labelled parcel. Raises Fail. Returns
    the named parcel IDs per tile."""
    _shard_form(tiles, fips, names.get)
    shard_floors(tiles)
    return {k: set(sh["t"]) for k, sh in tiles.items()}


def handover(api, r, fips):
    """finish() (NA7bc): hand a county's checked names + shards to the names API staging (api: {fips: (tiles, names)}).
    True only when api is a dict (names live, a staging folder) and the county's shards file is this county's, in the
    contract's form, and passes check_shards against the names that passed verify_names (r["names_b"]). Anything else:
    False, and the county gets no api marker (its parcels read "Private" on the map this run)."""
    if not isinstance(api, dict) or r.get("names_b") is None or not r.get("shards") or not Path(r["shards"]).is_file():
        return False
    try:
        sh = json.loads(Path(r["shards"]).read_text(encoding="utf-8"))
        names = json.loads(r["names_b"].decode("utf-8"))
        if not (isinstance(sh, dict) and sh.get("v") == 1 and sh.get("fips") == fips and isinstance(sh.get("tiles"), dict)
                and isinstance(names, dict)):
            return False
        check_shards(sh["tiles"], names, fips)
    except (ValueError, Fail, TypeError, AttributeError, KeyError):
        return False   # left out of the names API (write_names_api counts it as missing)
    api[fips] = (sh["tiles"], names)
    return True


def county_api(c):
    """Is c a county entry with the names API marker exactly as finish() writes it (api: 1, an int, not True)?"""
    return isinstance(c, dict) and type(c.get("api")) is int and c["api"] == 1


def unmark_all(out):
    """Fail closed, in place on out/manifest.json (if any): drop every county's names API marker (api, api_run, removals)
    and ownership file, and the names API switch. Returns how many counties lost a marker (a count only)."""
    f = Path(out) / "manifest.json"
    if not f.is_file():
        return 0
    m = json.loads(f.read_text(encoding="utf-8"))
    n = 0
    for c in m.get("counties") or []:
        if not isinstance(c, dict):
            continue
        n += "api" in c
        for k in ("api", "api_run", "removals"):
            c.pop(k, None)
        if c.get("own"):
            (m.get("files") or {}).pop(c["own"], None)
            (Path(out) / c["own"]).unlink(missing_ok=True)
            c["own"] = None
        c.pop("ownv", None)   # S126A (C4): the mode number never outlives the own file
    m.pop("names_api", None)
    write_json(f, m)
    return n


def api_run_ok(v):
    """Is v a county's api_run as finish() writes it next to api: 1: the run tag "<run id>-<attempt>" of the names API
    run that holds the county's shards (names-publish's served check compares it with control.json's run and withdraws
    the names API when they differ: fail closed). A marker without one (or with a malformed one) is never kept or
    published. "local-<n>" is a build outside Actions (tests): control never names it, so it never passes that check."""
    return isinstance(v, str) and bool(re.fullmatch(r"(?:[0-9]{1,20}|local)-[0-9]{1,4}", v))


def section_counts(per_county):
    """Pure. per_county: [{"x-y": {pid, ...}}] (one per county). Returns sections.json's sec: for n in SECTION_SIZES, the
    named-parcel count of every fixed-grid section (x0, y0 multiples of n) with any, as {"n": {"x0-y0": count}}. Counties'
    parcel IDs are disjoint (FIPS prefix), so a section's count is the sum of each county's distinct IDs in it (an ID in
    several of its tiles counts once): never below what the Lambda's bundle holds."""
    sec = {str(n): {} for n in SECTION_SIZES}
    for tiles in per_county:
        for n in SECTION_SIZES:
            blocks = {}
            for k, pids in tiles.items():
                x, y = map(int, k.split("-"))
                blocks.setdefault(tkey(x - x % n, y - y % n), set()).update(pids)
            for k, s in blocks.items():
                if s:
                    sec[str(n)][k] = sec[str(n)].get(k, 0) + len(s)
    return {n: m for n, m in sec.items() if m}


def write_names_api(d, run, built, api, withdraw="", expected=(), list_key=""):
    """Assemble job (names live): writes the names API staging folder for tools/names_publish.py, outside the map data:
    d/<run>/<fips>/<x>-<y>.json, d/<run>/sections.json and d/plan.json {v, run, built, counties, files} plus "list"
    (list_key, this run's removal-list version key, only when it has list_version_key()'s shape: S3CH) (files = object
    count under names/<run>/, sections.json included). api: {fips: (shards dict, names dict)} of the counties whose names
    file this run publishes (finish()). withdraw (a reason: a removal-list problem, or a restore without names): no county,
    so control lists none and the publisher deletes every older run. A county whose shards fail check_shards is left out.
    expected: the built NAMES_COUNTIES counties; any of them without shards here (left out, restored from its last good
    copy, no shards built) drops out of the names API for the week, so it's a ::warning:: and output names_missing=<n>
    (map-alert opens the issue). Prints totals only (a count, never which county). Returns the plan."""
    if not API_RUN.fullmatch(run):
        raise Fail("names API: the run tag must be <run id>-<attempt>")
    shutil.rmtree(d, ignore_errors=True)
    root = d / run
    root.mkdir(parents=True)
    counties_, idx, per, files = [], {}, [], 0
    for fips, (tiles, names) in sorted(({} if withdraw else api).items()):
        try:
            per_tile = check_shards(tiles, names, fips)
        except Fail:
            continue
        cd = root / fips
        cd.mkdir()
        for k, sh in sorted(tiles.items()):
            write_json(cd / f"{k}.json", sh)
            idx.setdefault(k, []).append(fips)
        files += len(tiles)
        per.append(per_tile)
        counties_.append(fips)
    write_json(root / "sections.json", {"v": 1, "run": run, "tiles": {k: sorted(v) for k, v in sorted(idx.items())},
                                        "sec": section_counts(per)})
    plan_ = {"v": 1, "run": run, "built": built, "counties": counties_, "files": files + 1}
    if LIST_KEY_RE.fullmatch(str(list_key or "")):
        # S3CH (SecOps S125): the removal-list version this run built with (list_version_key(): the manifest's public
        # per-county `removals`), so names_publish never adopts a live run staged under another list version. No key
        # (unknown) = that run uploads in full. Never printed.
        plan_["list"] = list_key
    write_json(d / "plan.json", plan_)
    left = len(api) - len(counties_) if not withdraw else 0
    missing = 0 if withdraw else len(set(expected) - set(counties_))
    emit_var("names_missing", missing)
    if missing:
        print(f"::warning::names API: {counties(missing)} in NAMES_COUNTIES got no names API shards this run, so the "
              f"names API answers nothing there until a later run (their parcels read Private)")
    # S92: county count only. The shard file and named parcel totals follow the removal list and the set of counties
    # staged this run, so two runs' totals subtracted would give one county's removals (see finish()).
    print(f"names API: staged {counties(len(counties_))}"
          + (f"; {counties(left)} left out (shards failed their check)" if left else "")
          + (f"; none ({withdraw}: the publisher lists no county)" if withdraw else ""))
    return plan_


# ---------- I/O (CI) ----------

GET_TRIES = 5                 # MAP-UNBLOCK: a county failed on one URLError (Burnett); waits 5, 15, 45, 120 s (~3 min)
GET_WAIT = (5, 3, 120)        # first wait, factor, cap (seconds), plus up to 20% jitter
_sleep = time.sleep           # check.py swaps it out


def transient(e):
    """A download error worth retrying: network / DNS / timeout / reset, a cut-off body, or HTTP 408, 425, 429, 5xx. A
    4xx (a dead link) or a bad certificate fails at once, so a real source failure isn't slowed down; any other TLS
    error (e.g. UNEXPECTED_EOF mid-download) is retried."""
    import http.client, socket, ssl
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (408, 425, 429) or e.code >= 500
    reason = getattr(e, "reason", None)
    if isinstance(e, ssl.SSLCertVerificationError) or isinstance(reason, ssl.SSLCertVerificationError):
        return False
    # MAP-UNBLOCK-2: any other TLS error (an UNEXPECTED_EOF cut mid-download arrives as a bare ssl.SSLError from read(),
    # not wrapped in URLError) is a network hiccup, retried as before #71.
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, socket.gaierror,
                          http.client.HTTPException, ssl.SSLError)) or isinstance(reason, ssl.SSLError)


def get(url, tries=None, timeout=120):
    tries = tries or GET_TRIES
    first, factor, cap = GET_WAIT
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read(), r.headers
        except Exception as e:
            if i == tries - 1 or not transient(e):
                e.host = urllib.parse.urlsplit(url).hostname   # for where(): the host only, never the path or query
                raise
            wait = min(cap, first * factor ** i)
            _sleep(wait * (1 + random.random() * 0.2))


# MAP-UNBLOCK-2: our own host (LIVE, CloudFront) gets fewer tries and a shorter socket timeout than the outside sources,
# and after one download from it fails (all tries) the rest of the run doesn't ask it again (LIVE_STATE["down"]): a
# failed restore makes the run "none" anyway (finish(): sure=False), so with the host hanging the assemble job (90 min)
# spends about 2 min here (3 tries x 30 s + waits 5, 15 s), not ~14 min per county.
LIVE_TRIES = 3
LIVE_TIMEOUT = 30             # seconds per connect / socket read (urlopen), not per file
LIVE_STATE = {"down": False}


def live_get(url):
    """get() for the deployed map data (last_good() / pull()), with LIVE_TRIES / LIVE_TIMEOUT and the run-wide stop."""
    if LIVE_STATE["down"]:
        raise Fail("last good map data: the live host failed earlier this run; not asked again")
    try:
        return get(url, LIVE_TRIES, LIVE_TIMEOUT)
    except Exception as e:
        if transient(e):   # the host hung / dropped us; a 404 on one file says nothing about the others
            LIVE_STATE["down"] = True
        raise


def run(cmd, quiet=False, timeout=None):
    """quiet=True for anything that reads owner names: only the exit code is printed, never the tool's output. timeout
    (seconds): a run that takes longer is stopped and raises Fail."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Fail(f"{Path(cmd[0]).name} timed out after {timeout} s") from None
    if r.returncode:
        if quiet:
            raise Fail(f"{Path(cmd[0]).name} failed (exit {r.returncode}); output hidden because its input has owner names")
        print("\n".join((r.stdout + r.stderr).splitlines()[-25:]))
        raise Fail(f"{Path(cmd[0]).name} failed (exit {r.returncode})")


# DNR2: a 200 answer that holds an error. On Dec 23 2026 the DNR's public land service refused about 6 in 10 of the same
# good query, at random and in 0.1 s, with "400 Invalid or missing input parameters", and a layer that isn't there says 500:
# its codes don't tell a busy moment from a dead layer. So every such answer gets BODY_TRIES tries with waits of 5, 15, 15 ...
# s, under 4 minutes in all like get()'s; only codes for "gone" or "not allowed" stop after BODY_NEVER_TRIES.
BODY_TRIES, BODY_WAIT = 12, (5, 3, 15)   # first wait, factor, cap (seconds), plus up to 20% jitter
BODY_NEVER, BODY_NEVER_TRIES = {401, 403, 404, 498, 499}, 2
BODY_SECS = 600   # one question's time limit: with get()'s own tries inside, a slow and busy service could take an hour


def ask(url, key=None, tries=None, timeout=120):
    """One JSON answer from an ArcGIS service, with a list under `key` if one is named. An error body, something that isn't
    JSON or a missing list is asked again (BODY_TRIES, or `tries`), then raises Fail with the service's own code and
    message, never the address: it is never an empty answer. Network errors have get()'s own tries; no new try starts
    after BODY_SECS."""
    (first, factor, cap), start = BODY_WAIT, time.monotonic()
    for i in range(tries or BODY_TRIES):
        code, body = None, get(url, tries, timeout)[0]
        try:
            d = json.loads(body)
        except ValueError:
            d = None
        if isinstance(d, dict) and "error" not in d and (key is None or isinstance(d.get(key), list)):
            return d
        if isinstance(d, dict) and "error" in d:
            e = d["error"] if isinstance(d["error"], dict) else {}
            code = e.get("code") if type(e.get("code")) is int else None
            msg = " ".join(re.sub(r"[^\w .,'()-]", "", w) for w in str(e.get("message") or "").split() if "/" not in w and "::" not in w)
            why = f"map service error {'without a code' if code is None else code}" + (f' "{msg[:80]}"' if msg else "")
        else:   # a 200 answer without the list isn't an empty layer (LA2 review)
            why = "no list of shapes from the map service" if isinstance(d, dict) else "the map service's answer isn't JSON we can read"
        if time.monotonic() - start > BODY_SECS or i + 1 >= min(tries or BODY_TRIES, BODY_NEVER_TRIES if code in BODY_NEVER else BODY_TRIES):
            f = Fail(f"{why}, {i + 1} tries")
            f.host = urllib.parse.urlsplit(url).hostname
            raise f
        _sleep(min(cap, first * factor ** i) * (1 + random.random() * 0.2))


def arcgis(url, where, fields, bbox, tries=None, timeout=120):
    meta = ask(url + "?f=json", None, tries, timeout)
    oid, page = meta.get("objectIdField") or "OBJECTID", min(int(meta.get("maxRecordCount") or 1000), 1000)
    out, off = [], 0
    while True:
        q = {"where": where, "geometry": ",".join(map(str, bbox)), "geometryType": "esriGeometryEnvelope", "inSR": 4326,
             "spatialRel": "esriSpatialRelIntersects", "outFields": ",".join(fields) or oid, "outSR": 4326,
             "geometryPrecision": 6, "orderByFields": oid, "resultOffset": off, "resultRecordCount": page, "f": "geojson"}
        d = ask(url + "/query?" + urllib.parse.urlencode(q), "features", tries, timeout)
        feats = d["features"]
        out += feats
        if len(feats) < page and not d.get("exceededTransferLimit") and not d.get("properties", {}).get("exceededTransferLimit"):
            return out
        if not feats:   # it says there are more but sends none: an unfinished read, never the whole layer
            raise Fail("the map service says it has more shapes but sent none")
        off += len(feats)


def fws_props(p):
    """Pure (LA2): the closed-area tile properties of one FWS hunt unit, or None when it isn't marked closed to hunting."""
    org, unit = str(p.get("org") or "").strip(), str(p.get("unit") or "").strip()
    if p.get("hunt") != "No" or not org:
        return None
    web = str(p.get("web") or "")
    return {"name": (org if unit.lower() in ("", "station") else f"{org}, closed part" if unit.lower() == "closed"
                     else f"{org}, unit {unit}" if unit.isdigit() else f"{unit}, {org}" if unit.endswith("WPA")
                     else f"{org}, {unit}"),
            "rest": "No hunting (U.S. Fish and Wildlife Service hunt units)",
            **({"url": web} if web.startswith("https://www.fws.gov/") else {})}


def layer_lines(name, bbox, tries=None, timeout=120):
    """One LAYERS name (all its rows) near a county, as GeoJSON lines with the tile properties."""
    out = []
    for _, url, where_, fields, const in [x for x in LAYERS if x[0] == name]:
        for ft in arcgis(url, where_, list(fields.values()), bbox, tries, timeout):
            if ft.get("geometry"):
                src = ft.get("properties") or {}
                props = {**{k: src.get(v) for k, v in fields.items() if src.get(v) not in (None, "")}, **const}
                props = fws_props(props) if name == "fws" else props
                if props is not None:
                    out.append(json.dumps(feature(JOIN.get(name, name), props, ft["geometry"]), separators=(",", ":")) + "\n")
    return out


def fresh_lines(name, bbox, kept, tries=2, timeout=30, few="used, as this county has no usable copy from this month to keep"):
    """A FRESH layer read now, after its statewide count shows the service is whole (LA2; the two counts: FRESH). `kept`:
    the county has a copy to fall back on. Two short tries unless told otherwise, so a service that is down costs a county
    about a minute. (lines, whether the count was a low one: then a warning says `few`, what is done with them)."""
    _, url, where_, _, _ = next(x for x in LAYERS if x[0] == name)
    n = ask(url + "/query?" + urllib.parse.urlencode({"where": where_, "returnCountOnly": "true", "f": "json"}),
            None, tries, timeout).get("count")
    least, usual = FRESH[name]
    if type(n) is not int or n < (usual if kept else least):
        raise Fail("the service answered with too few shapes statewide")
    if n < usual:
        print(f"::warning::map data: only {n} {FRESH_NAMES[name]} statewide (usually {usual} or more); {few}")
    return layer_lines(name, bbox, tries, timeout), n < usual


def dnr_layers(cfg, cache):
    """The county's non-name public land layers: (as-of date, {layer: file}). The cached copy (dnr_base), with every FRESH
    layer read again unless it was read in this run, and the JOIN layers added to theirs. The as-of date is the oldest
    copy's that is drawn, so it never claims more than it should."""
    asof, files, new, back = dnr_base(cfg, cache)
    oldest = asof
    files, dst = dict(files), cache / "dnr-now" / cfg["fips"]   # not in the cached folder
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    out, said = {}, []
    for name in FRESH:
        kept, date, word = files.pop(name, None), asof, "read now"
        if not kept and name in back:
            date, kept = back[name]
        try:
            lines = None if name in new and kept else fresh_lines(name, cfg["bbox"], kept)[0]
        except Exception as e:   # noqa: BLE001
            lines, word = None, f"copy from {date}"
            oldest = min(oldest, date) if kept else oldest
            print(f"::warning::map data: couldn't read the {FRESH_NAMES[name]} fresh ({where(e)}); " + (
                f"using the copy from {date}" if kept else "none on the map this build"))
        if lines is None:
            lines = kept.read_text(encoding="utf-8").splitlines(True) if kept else []
        out.setdefault(JOIN.get(name, name), []).extend(lines)
        said.append(f"{FRESH_NAMES[name]} {len(lines)} ({word})")
    for layer, lines in out.items():
        files[layer] = dst / f"{layer}.geojson"
        files[layer].write_text("".join(lines), encoding="utf-8")
    print("leases and closed areas near this county: " + ", ".join(said))
    return oldest, files


def dnr_copy(d, days):
    """A DNR copy's folder: (date read, {layer: file} of the layers still current (LAYER_REV), the layers saved from a low
    count), or None if there is none, it has another format, it is more than `days` old or its meta.json can't be read (a
    cut file: with a warning)."""
    if not (d / "meta.json").exists():
        return None
    try:
        m = json.loads((d / "meta.json").read_text())
        if m.get("v") != DNR_CACHE_VERSION or (dt.date.today() - dt.date.fromisoformat(m["fetched"])).days > days:
            return None
        rev = m.get("rev", {})
        return m["fetched"], {n: d / f"{n}.geojson" for n in m["layers"] if n in {x[0] for x in LAYERS} and rev.get(n, 0) == LAYER_REV.get(n, 0)}, m.get("low", [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"::warning::map data: a saved DNR copy can't be read ({type(e).__name__} in its meta.json); not used")
        return None


def dnr_base(cfg, cache):
    """The county's DNR layers: (date read, {layer: file}, layers read in this run, {OPTIONAL layer that isn't among them:
    (date, file) of last month's copy}), see dnr_read. The first build of a month has no copy under its key, and about one GitHub machine in nine can't reach the DNR's map server at all (Dec 23
    2026), which cost those counties their build. If the workflow put last month's copy in dnr-old (never in the cached
    folder: GitHub would save it under this month's key for good), it is used when the fresh read fails, with its own date.
    A low count of the DNR's closed areas fails that read too, by the same rule as next to this month's copy: a half-loaded
    list was saved for the whole month although last month's was fuller. Not when last month's was a low one itself: after
    a real drop the county would stay on an old copy every other month. Only for SHUT: fewer leases is the safe side."""
    asof, files, low = dnr_copy(cache / "dnr-old" / cfg["fips"], DNR_OLD_DAYS) or (None, {}, [])
    if not all(x[0] in files or x[0] in OPTIONAL for x in LAYERS):   # none, too old, or a changed layer isn't in it
        files = {}
    full = {n: f for n, f in files.items() if n in SHUT and n not in low and f.exists()}
    try:
        got = dnr_read(cfg, cache, full)
        return *got, {n: (asof, files[n]) for n in OPTIONAL & SHUT if n in files and n not in got[1] and files[n].exists()}
    except Exception as e:   # noqa: BLE001
        if not files:
            raise
        print(f"::warning::map data: couldn't read the DNR layers ({where(e)}); using last month's copy from {asof}")
        return asof, files, set(), {}


def dnr_read(cfg, cache, old):
    """Non-name public layers; cached (Actions cache) for up to 30 days: (date read, {layer: file}, layers read in this
    run). A layer whose LAYER_REV changed since the copy is read again and never taken from it (DNR1); it isn't put in the
    copy, whose key GitHub never saves twice, so it's read on every build until the next month's copy. The copy's folder
    appears only when every layer is in: a half-read one was saved under that key and kept the county without a copy.
    `old`: the closed areas last month's copy has from a full count (dnr_base). Only to refuse a low one by: the read
    fails, or for an OPTIONAL layer the short list is saved for later builds, marked low, but not given to this one.
    Nothing from it goes into the folder."""
    d, part = cache / "dnr" / cfg["fips"], cache / "dnr-part" / cfg["fips"]
    names, asof, files, counts = list(dict.fromkeys(x[0] for x in LAYERS)), dt.date.today().isoformat(), {}, {}
    copy = dnr_copy(d, DNR_MAX_AGE_DAYS)
    if copy:
        asof, files, _ = copy
        print(f"DNR layers: cached copy from {asof}")
        if all(n in files or n in OPTIONAL for n in names):   # an OPTIONAL layer the copy lacks: dnr_layers asks for it
            return asof, files, set()
    whole = not files
    old = old if whole else {}
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    new, low, held = set(), [], set()
    for name in [n for n in names if n not in files]:
        try:
            lines, few = ((layer_lines(name, cfg["bbox"]), False) if name not in FRESH
                          else fresh_lines(name, cfg["bbox"], None, few="saved for later builds; last month's copy has more")
                          if name in OPTIONAL and name in old else fresh_lines(name, cfg["bbox"], None) if name in OPTIONAL
                          else fresh_lines(name, cfg["bbox"], old.get(name), None, 120))   # needed, so all the tries
        except Exception as e:
            if name in OPTIONAL:   # LA2: it only adds a caution; without it the county still builds (dnr_layers warns)
                continue
            e.layer = name
            raise
        (part / f"{name}.geojson").write_text("".join(lines), encoding="utf-8")
        if lines:
            counts[name] = len(lines)
        files[name] = part / f"{name}.geojson"
        new.add(name)
        low += [name] * few
        held |= {name} if few and name in old and name in OPTIONAL else set()
    if whole:
        (part / "meta.json").write_text(json.dumps({"v": DNR_CACHE_VERSION, "fetched": asof, "layers": sorted(files),
                                                    "rev": {n: LAYER_REV[n] for n in files if n in LAYER_REV}, **({"low": low} if low else {})}))
        shutil.rmtree(d, ignore_errors=True)
        d.parent.mkdir(parents=True, exist_ok=True)
        part.replace(d)
        files, new = {n: d / f"{n}.geojson" for n in files if n not in held}, new - held
    print("DNR layers fetched: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return asof, files, new


# ---------- CWD sampling and carcass-disposal stations (card IN2) ----------
# The DNR's station list, statewide, into the manifest's top-level "cwd" {v, asof, s: [station, ...]} (a few dozen KB;
# no file of its own, so the S3 publish needs no new content-type rule). Privacy review 2026-12-05 + PR 100 re-check
# (privacy-compliance, binding): only the allowlisted fields are requested (never a request for all fields, never
# STATION_CONTACT, STATION_PHONE_NO, STATION_STREET_ADDR or STATION_ZIP), PUBLIC status only; text is NFKC-normalized
# and scrubbed of phone numbers (any separators, split groups, +country) and emails (also "[at]" / "at .. dot"), dates
# and times kept; a text the guard (cwd_left) still flags is withheld (hours: "see the DNR's station list", name / city
# dropped), and cwd_bad (also in guard()) fails the whole list if anything is left; by-appointment stations (often at a
# home) get no name, no hours and a point rounded to CWD_APPT_DP decimals (~1 km); the DNR station number is read only
# for the hide list (CWD_HIDE, a repo secret, station numbers only) and never published or printed. Built once per run
# (cwd_once: finish() and a fallback restore() share it), never in a county job; a failure never stops the run.
CWD_URL = DNR + "WM_CWD/WM_CWD_REG_SAMP_STATION_Ext/MapServer/0"
CWD_FIELDS = ("REGISTRATION_STATION_NO", "STATION_NAME", "STATION_CITY", "HOURS_DESC", "STATION_TYPE_CODE",
              "CWD_REG_TYPE_CODE", "STATION_STATUS_CODE", "DEER_DONATE_FLAG")
CWD_WHERE = "STATION_STATUS_CODE='PUBLIC'"
CWD_BBOX = (-93.0, 42.4, -86.7, 47.4)   # Wisconsin + a little
# STATION_TYPE_CODE -> the published type: k self-service kiosk, s staffed, a by appointment (sampling); d dumpster,
# l landfill, x transfer station (carcass disposal). Any other code (or registration type) drops the point.
CWD_TYPES = {"SELF_SERVICE": "k", "STAFFED": "s", "BY_APPT": "a", "DUMPSTER": "d", "LANDFILL": "l", "TRANSFERSTATION": "x"}
CWD_REG = ("CWD_TEST_ONLY", "CWD_REG_AND_TEST", "NON_DEER")
# The only keys a published station may have: t type, x / y lon / lat, n name, c city, h hours, don venison donation.
CWD_KEYS = frozenset(("t", "x", "y", "n", "c", "h", "don"))
CWD_CONTACT = "(contact: see DNR list)"
CWD_WITHHELD = "see the DNR's station list"   # hours text the guard still flags after the scrub
CWD_APPT_DP = 2          # by-appointment points: 2 decimals (~1 km), so a pin can't mark a home
CWD_MAX_AGE_DAYS = 7     # older than this, the layer is dropped (fail closed to no layer, never stale); the page too
CWD_MAX_TEXT = 240       # text longer than this is cut at a word
CWD_MAX_N = 3000
# cwd_status (step output; pages.yml map-alert opens the issue on none-failed / none-error / kept-error):
CWD_STATUSES = ("fresh", "fresh-drops", "kept", "kept-stale", "kept-error", "none-offseason", "none-failed", "none-error",
                "skipped")
_CWD_DASH = re.compile("[\u00ad\u2010-\u2015\u2212\ufe58\ufe63\uff0d]")   # Unicode dashes / minus -> "-"
_CWD_SEP = r"[\s./_,()\-]"
_CWD_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
# Date and time shapes, never a phone number: "Nov 21-29, 2026", m/d[/y] and "24/7", h:mm, HHMM-HHMM on the quarter hour.
_CWD_KEEP = (rf"\b{_CWD_MON}\s*\d{{1,2}}(?:st|nd|rd|th)?(?!\d)(?:\s*-\s*\d{{1,2}}(?!\d))?(?:,?\s*(?:19|20)\d\d(?!\d))?"
             r"|(?<!\d)\d{1,2}/\d{1,2}(?:/(?:\d{4}|\d{2}))?(?![\d/])"
             r"|(?<!\d)\d{1,2}:\d\d(?!\d)"
             r"|(?<!\d)(?:[01]?\d|2[0-3])(?:00|15|30|45)\s*(?:-|to)\s*(?:[01]?\d|2[0-3])(?:00|15|30|45)(?!\d)")
_CWD_KEEP_RE = re.compile(_CWD_KEEP, re.I)
# Phone numbers: digit groups joined by up to 3 separators (later groups 2+ digits), optional + or (, optional extension;
# replaced when the match holds 7+ digits (cwd_text). Date / time shapes are matched first and kept.
_CWD_DIGITS = re.compile(rf"(?:\+\s?|\()?(?<!\d)\d+(?:{_CWD_SEP}{{1,3}}\d{{2,}}){{0,5}}(?:\s*(?:x|ext\.?)\s*\d{{1,5}}(?!\d))?",
                         re.I)
_CWD_TLD = "com|net|org|edu|gov|us|biz|info"   # real endings only: "at Mt.Horeb" stays
_CWD_EMAIL = [re.compile(r"\S*@\S*"), re.compile(r"\S*\s*[\[({]\s*at\s*[\])}]\s*\S*(?:\s*(?:\[?dot\]?|\.)\s*\w+)*", re.I),
              re.compile(r"\b[\w.+-]+\s+at\s+[\w-]+(?:\s+dot\s+[\w-]+)+\b", re.I),
              re.compile(_CWD_AT_DOMAIN := r"\b[\w.+-]+\s+at\s+[\w-]+(?:\.[\w-]+)*\.(?:" + _CWD_TLD + r")\b", re.I)]


def cwd_norm(s):
    """NFKC (fullwidth digits / @ to ASCII), Unicode dashes to "-", control characters and runs of spaces collapsed."""
    import unicodedata
    s = unicodedata.normalize("NFKC", str(s or ""))
    # H1: format / combining characters (zero-width spaces and joiners, soft hyphens, marks) can't split a number.
    s = _CWD_DASH.sub("-", "".join(c for c in s if unicodedata.category(c) not in ("Cf", "Mn", "Me")))
    return re.sub(r"[\x00-\x1f\x7f\s]+", " ", s).strip()


def cwd_left(s):
    """Pure: does a text still look like it holds a phone number or an email? The guard (cwd_bad, and cwd_station's
    withhold step), independent of the scrub's own pattern: "@" (any width), "[at]" / "at .. dot", 7 digits in a row,
    a 3-3-4 shape with any separators, or 7+ digits within any 20 characters once date / time shapes are masked."""
    t = cwd_norm(s)
    if "@" in t or "\uff20" in str(s) or re.search(r"[\[({]\s*at\s*[\])}]|\bat\s+\S+\s+dot\b", t, re.I) \
            or re.search(_CWD_AT_DOMAIN, t, re.I) or re.search(r"\d{7}", t):
        return True
    # Fail closed (PR 100 round 3; no more pattern chasing): any standalone domain-ending word, "(a)", "'at'", or an
    # at / @ form within 30 characters of such a word withholds the text ("call us" included: those hours then read
    # "see the DNR's station list").
    if re.search(rf"\b(?:{_CWD_TLD})\b|\(\s*a\s*\)|['\u2018\u2019\"]\s*at\s*['\u2018\u2019\"]", t, re.I):
        return True
    m = _CWD_KEEP_RE.sub(" ~ ", t)
    # H1: digits split by any punctuation or spaces ("6 - 0 - 8 ...", "6 / 0 / 8 ...") once date / time shapes are out.
    if re.search(r"\d{3}\D{1,3}\d{3}\D{1,3}\d{4}", m) or re.search(r"\d{7}", re.sub(r"[^0-9A-Za-z~]", "", m)):
        return True
    d = [c.isdigit() for c in m]
    return any(sum(d[i:i + 20]) >= 7 for i in range(max(1, len(d) - 19)))


# IN2c (PR 105 review H1): hours texts are checked against an allowlist, so a contact person's name fails closed by
# design instead of by pattern. After cwd_norm (format characters such as a zero-width space are removed, so "Call<ZWSP>
# Jim" is one word, "CallJim") and with the scrub marker taken out, the hours are withheld (CWD_WITHHELD) when:
# - a word with a capital letter (Jim, JIM, CallJim, an initial J) isn't on the allowlist (_CWD_LOW_OK: ordinary words,
#   days, months, times and place words; its _CWD_CAP_OK part is the fixed list from the review) or the station's own
#   published name / city words. Capitalised ordinary words ("Please", "Located") are allowed anywhere, so a name
#   passes only if every word of it is an ordinary word on the list;
# - the word after a trigger (call, text, contact, ask, cell, tel, ph, mgr, owner, questions, notify, message, ...; past "to", "for",
#   "the", ... and an initial) isn't on _CWD_LOW_OK or the station's own words ("call jim", "ask for bob").
_CWD_DAYS = ("monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur thurs fri sat sun "
             "mondays tuesdays wednesdays thursdays fridays saturdays sundays weekday weekdays weekend weekends")
_CWD_MONTHS = "january february march april may june july august september october november december " \
              "jan feb mar apr jun jul aug sep sept oct nov dec"
_CWD_CAP_OK = frozenset((_CWD_DAYS + " " + _CWD_MONTHS + """ am pm a p m noon midnight dnr cwd wi hwy highway county cty
    st rd ave dr ln ct self serve service kiosk drop off open closed daily hours hrs by appointment appt only gate lot
    dumpster dumpsters station deer head heads box freezer n s e w f th""").split())
_CWD_LOW_OK = _CWD_CAP_OK | frozenset("""ahead first before after for the an and or us our station office store shop desk
    staff attendant attendants see to if with when on at in during hour number phone text texts call calls contact info
    information details appointments list please ext extension from this that it here arrival arriving any anytime
    between upon prior advance village city town week day days morning mornings evening evenings you your we they them
    owner owners manager management site location directions access times availability questions more further
    assistance help sign website map below above attached hunters hunter carcass carcasses no not all must be will is
    are can use used located available check place leave bring register registration sample samples sampling tag tags
    fill out form forms follow instructions posted enter through thru till until front back door side rear left right
    next near across behind inside outside building parking season seasons gun archery bow opening holiday holidays
    thanksgiving christmas eve except also every each year round seasonal email visit note normal business closes opens
    other times call ahead notify message messages sponsored staffed recall unstaffed available located id customer customers
    tag wildlife adopted return returned skull skulls club area sheet data active north south east west look hunting
    program sportsman sportsman's sportsmen dnr's landowner public private road street avenue drive lane court""".split())
_CWD_TRIGGER = frozenset("call calls text txt contact ask cell tel ph phone mgr manager owner owners questions reach "
                         "see talk speak notify message msg".split())
_CWD_SKIP = frozenset("to for with the a an at on me".split())
_CWD_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")


def cwd_words(*texts):
    """The lower-case words of a station's own published fields (its name and city), allowed in its hours."""
    return frozenset(w.lower() for t in texts for w in _CWD_WORD.findall(cwd_norm(t)))


def cwd_person(s, own=frozenset()):
    """Pure: should an hours text be withheld because it may name a person (the allowlist rule above)? own: the
    station's own name / city words (cwd_words)."""
    t = cwd_norm(s).replace(CWD_CONTACT, " ").replace(CWD_WITHHELD, " ")
    ws = [(m.group(0), "") for m in _CWD_WORD.finditer(t)]
    for k, (w, before) in enumerate(ws):
        lw = w.lower()
        if lw != w and lw not in _CWD_LOW_OK and lw not in own:
            return True
        if lw in _CWD_TRIGGER:
            rest = [x.lower() for x, _ in ws[k + 1:] if x.lower() not in _CWD_SKIP]
            if rest and len(rest[0]) == 1 and rest[0] not in ("n", "s", "e", "w"):
                rest = rest[1:] or ["?"]   # an initial: "call j smith" checks "smith"
            if rest and rest[0] not in _CWD_LOW_OK and rest[0] not in own:
                return True
    return False


def cwd_city(s):
    """Pure: a station city in title case when the DNR gives it all in capitals or all in lower case ("ST. CROIX
    FALLS" -> "St. Croix Falls", "MCFARLAND" -> "McFarland", "LAC DU FLAMBEAU" -> "Lac du Flambeau", "LAND O'LAKES" ->
    "Land O'Lakes", "ST.CROIX FALLS" -> "St.Croix Falls"); mixed case kept."""
    if not s or not (s.isupper() or s.islower()):
        return s
    def word(w, i):
        lw = w.lower()
        if i and lw in ("du", "de", "la", "of"):
            return "du" if lw == "du" else (lw if lw == "of" else lw.capitalize())
        w = re.sub(r"(^|[-'’.])([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), lw)
        return "Mc" + w[2:3].upper() + w[3:] if lw.startswith("mc") and len(lw) > 2 else w
    return " ".join(word(w, i) for i, w in enumerate(s.split(" ")))


def cwd_text(s):
    """Pure: a station text field for publishing (cwd_norm), emails and phone numbers replaced by CWD_CONTACT (once in a
    row), dates and times kept, cut at CWD_MAX_TEXT. '' for none."""
    s = cwd_norm(s)
    for r in _CWD_EMAIL:
        s = r.sub(CWD_CONTACT, s)
    pat = re.compile(f"(?P<k>{_CWD_KEEP})|(?P<p>{_CWD_DIGITS.pattern})", re.I)
    s = pat.sub(lambda m: m.group(0) if m.group("k") or sum(c.isdigit() for c in m.group(0)) < 7 else CWD_CONTACT, s)
    s = re.sub(r"(?:\(contact: see DNR list\)[\s,;/&-]*(?:or\s+|and\s+)?){2,}", CWD_CONTACT + " ", s).strip()
    if len(s) > CWD_MAX_TEXT:
        s = s[:CWD_MAX_TEXT].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return s


def _cwd_no(v):
    """A DNR station number for the hide list: "9001", 9001, 9001.0 and " 9001 " are the same station."""
    s = str(v if v is not None else "").strip()
    m = re.fullmatch(r"(\d+)(?:\.0*)?", s)
    return str(int(m.group(1))) if m else s.upper()


def cwd_station(props, geom, hide=frozenset(), why=None):
    """Pure: one DNR feature -> the published station dict, or None (not PUBLIC, unknown type / registration code, no
    point in Wisconsin, or on the hide list; why (a dict) counts the reason: status, type, reg, point, hidden; and
    scrubbed / withheld texts). By-appointment stations get no name, no hours and a ~1 km point (privacy review)."""
    why = {} if why is None else why
    bump = lambda k: why.__setitem__(k, why.get(k, 0) + 1)
    p = props or {}
    if str(p.get("STATION_STATUS_CODE") or "").strip() != "PUBLIC":
        return bump("status")
    t = CWD_TYPES.get(str(p.get("STATION_TYPE_CODE") or "").strip())
    if not t:
        return bump("type")
    if str(p.get("CWD_REG_TYPE_CODE") or "").strip() not in CWD_REG:
        return bump("reg")
    c = (geom or {}).get("coordinates") if (geom or {}).get("type") == "Point" else None
    try:
        x, y = float(c[0]), float(c[1])
    except (TypeError, ValueError, IndexError):
        return bump("point")
    if not (CWD_BBOX[0] <= x <= CWD_BBOX[2] and CWD_BBOX[1] <= y <= CWD_BBOX[3]):
        return bump("point")
    if _cwd_no(p.get("REGISTRATION_STATION_NO")) in hide:
        return bump("hidden")
    dp = CWD_APPT_DP if t == "a" else 5
    s = {"t": t, "x": round(x, dp), "y": round(y, dp)}
    for k, f in (("c", "STATION_CITY"), ("n", "STATION_NAME"), ("h", "HOURS_DESC")):
        if t == "a" and k != "c":
            continue
        v = cwd_text(p.get(f))
        if k == "c":
            v = cwd_city(v)
        if CWD_CONTACT in v:
            bump("scrubbed")
        if v and (cwd_left(v) or (k == "h" and cwd_person(v, cwd_words(s.get("n"), s.get("c"))))):
            bump("withheld")
            v = CWD_WITHHELD if k == "h" else ""
        if v:
            s[k] = v
    if str(p.get("DEER_DONATE_FLAG") or "").strip().upper() == "Y":
        s["don"] = 1
    return s


def cwd_hide(env=None):
    """The hide list (station operators who asked us to drop their point): DNR station numbers from env CWD_HIDE (the
    repo secret), separated by commas or spaces. Never printed."""
    v = (os.environ if env is None else env).get("CWD_HIDE") or ""
    return frozenset(_cwd_no(x) for x in re.split(r"[\s,;]+", v) if x.strip())


def cwd_build(feats, today, hide=frozenset(), why=None):
    """Pure: the manifest's "cwd" entry from the DNR features, checked by cwd_bad (raises Fail, counts only)."""
    st = [s for s in (cwd_station(f.get("properties"), f.get("geometry"), hide, why) for f in feats or []) if s]
    st.sort(key=lambda s: (s["y"], s["x"], s["t"]))
    e = {"v": 1, "asof": today.isoformat(), "s": st}
    bad = cwd_bad(e)
    if bad:
        raise Fail(f"CWD stations: {bad}")
    return e


def cwd_bad(e):
    """Pure: why the manifest's "cwd" entry may not be published ('' = fine): exactly {v: 1, asof (ISO date), s}; 1 to
    CWD_MAX_N stations, each with only CWD_KEYS, a known type, a point in Wisconsin, short non-empty strings that
    cwd_left doesn't flag; no name or hours on a by-appointment station and its point at most CWD_APPT_DP decimals;
    don only as 1."""
    if not isinstance(e, dict) or set(e) != {"v", "asof", "s"} or e["v"] != 1 or not isinstance(e["s"], list):
        return "malformed entry"
    try:
        dt.date.fromisoformat(str(e["asof"]))
    except ValueError:
        return "malformed as-of date"
    if not 1 <= len(e["s"]) <= CWD_MAX_N:
        return f"{len(e['s'])} stations"
    for s in e["s"]:
        if not isinstance(s, dict) or not set(s) <= CWD_KEYS or s.get("t") not in CWD_TYPES.values():
            return "a station has an unexpected field or type"
        if not all(isinstance(s.get(k), (int, float)) and not isinstance(s.get(k), bool) for k in ("x", "y")) \
                or not (CWD_BBOX[0] <= s["x"] <= CWD_BBOX[2] and CWD_BBOX[1] <= s["y"] <= CWD_BBOX[3]):
            return "a station is outside Wisconsin"
        if any(not isinstance(s[k], str) or not s[k] or len(s[k]) > CWD_MAX_TEXT + 1 for k in ("n", "c", "h") if k in s):
            return "a station has a malformed text field"
        if any(cwd_left(s[k]) for k in ("n", "c", "h") if k in s):
            return "a phone number or email is left in a station's text"
        if "h" in s and cwd_person(s["h"], cwd_words(s.get("n"), s.get("c"))):
            return "a contact person is named in a station's hours"
        if s["t"] == "a" and ("n" in s or "h" in s):
            return "a by-appointment station has a name or hours"
        if s["t"] == "a" and any(round(s[k], CWD_APPT_DP) != s[k] for k in ("x", "y")):
            return "a by-appointment station's point is too exact"
        if "don" in s and s["don"] != 1:
            return "a station has a malformed donation flag"
    return ""


def cwd_today():
    """The run's date in Wisconsin (America/Chicago), not the runner's UTC date (IN2c: a run after 6 PM CST would
    otherwise stamp tomorrow's as-of date). Without tz data: UTC-6 (CST), at most an hour off in summer, with a warning."""
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except ImportError:
        ZoneInfo = None
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo("America/Chicago")).date()
        except ZoneInfoNotFoundError:
            pass
    print("::warning::map data: CWD stations: no America/Chicago time zone data; the as-of date uses UTC-6")
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=6)).date()


CWD_UTC_ASOF_END = dt.date(2026, 12, 13)   # M2: until then a kept list may be a day ahead (the old UTC as-of date)


def cwd_why(e, today):
    """Pure: why a "cwd" entry may not be kept ('' = usable): "refused by our rules (<reason>; <n> stations)" (cwd_bad;
    status none-error / kept-error), "too old" (over CWD_MAX_AGE_DAYS) or "dated in the future". An as-of date one day
    ahead is allowed only on or before CWD_UTC_ASOF_END (lists stamped with the runner's UTC date before IN2c)."""
    bad = cwd_bad(e)
    if bad:
        n = sum(1 for s in e["s"] if cwd_bad({"v": 1, "asof": e["asof"], "s": [s]})) \
            if isinstance(e, dict) and isinstance(e.get("s"), list) and bad not in ("malformed entry", "malformed as-of date") else 0
        return f"refused by our rules ({bad}; {n} stations)"
    a = dt.date.fromisoformat(e["asof"])
    age = (today - a).days
    if age > CWD_MAX_AGE_DAYS:
        return "too old"
    if age < 0 and not (age == -1 and a <= CWD_UTC_ASOF_END):
        return "dated in the future"
    return ""


def cwd_fresh(e, today):
    """Pure: a usable, at most CWD_MAX_AGE_DAYS old "cwd" entry (cwd_why is '')?"""
    return not cwd_why(e, today)


# S79 (SecOps 2026-12-05): the CWD read has its own bounded fetch path (never get()'s 5 tries x 120 s): CWD_TRIES tries
# of CWD_TIMEOUT s each, CWD_BUDGET s for the whole read (then the last good list, status kept-error), at most
# ceil(CWD_MAX_N / page) + 1 pages, CWD_MAX_BYTES per response.
CWD_TRIES = 2
CWD_TIMEOUT = 30
CWD_BUDGET = 180
CWD_MAX_BYTES = 8_000_000
_cwd_clock = time.monotonic


class CwdSource(Fail):
    """The DNR service or the network failed (status kept / none-failed)."""


class CwdError(Fail):
    """A bound was hit (S79) or the list broke our own rules (status kept-error / none-error)."""


class _CwdRedirect(urllib.request.HTTPRedirectHandler):
    """S87: a redirect is followed only within https://dnrmaps.wi.gov/."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not str(newurl).startswith("https://dnrmaps.wi.gov/"):
            raise CwdError("CWD stations: the DNR service redirected off its own host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_CWD_OPENER = urllib.request.build_opener(_CwdRedirect)


def _cwd_open(req, timeout):
    return _CWD_OPENER.open(req, timeout=timeout)


def cwd_get(url, deadline):
    """One DNR read: CWD_TRIES tries, each at most CWD_TIMEOUT s and never past deadline; the body read in 64 KB chunks
    (read1) with the deadline and the byte cap checked after each, so a slow drip can't outlast the budget (the socket
    timeout also follows the time left). CwdSource for a network / HTTP failure (URLError, HTTPError, OSError,
    HTTPException, SSLError, TimeoutError); CwdError for a bound, an off-host redirect or anything else."""
    import http.client, ssl
    net = (urllib.error.URLError, OSError, http.client.HTTPException, ssl.SSLError, TimeoutError)
    late = f"CWD stations: the DNR read took over {CWD_BUDGET} s"
    for i in range(CWD_TRIES):
        left = deadline - _cwd_clock()
        if left <= 1:
            raise CwdError(late)
        try:
            with _cwd_open(urllib.request.Request(url, headers=UA), min(CWD_TIMEOUT, left)) as r:
                buf, n = [], 0
                rd = getattr(r, "read1", None) or r.read
                while True:
                    left = deadline - _cwd_clock()
                    if left <= 0:
                        raise CwdError(late)
                    try:
                        r.fp.raw._sock.settimeout(max(0.1, min(CWD_TIMEOUT, left)))
                    except Exception:
                        pass   # not a plain socket (a stub, a proxy): the deadline check bounds it
                    c = rd(65536)
                    if not c:
                        break
                    buf.append(c)
                    n += len(c)
                    if n > CWD_MAX_BYTES:
                        raise CwdError("CWD stations: a DNR response was over the size limit")
                if deadline - _cwd_clock() <= 0:
                    raise CwdError(late)
                return b"".join(buf)
        except CwdError:
            raise
        except net as e:
            if i == CWD_TRIES - 1 or not transient(e):
                raise CwdSource(f"CWD stations: the DNR service didn't answer ({type(e).__name__})") from None
            _sleep(min(5, max(0, deadline - _cwd_clock() - 1)))
        except Exception as e:
            raise CwdError(f"CWD stations: unexpected error reading the DNR service ({type(e).__name__})") from None
    raise CwdSource("CWD stations: the DNR service didn't answer")


def _cwd_json(b):
    try:
        d = json.loads(b)
    except ValueError:
        raise CwdSource("CWD stations: the DNR service sent something that isn't JSON") from None
    if not isinstance(d, dict) or "error" in d:
        raise CwdSource("CWD stations: DNR service error")
    return d


def cwd_fetch(deadline):
    """The PUBLIC stations (GeoJSON features, allowlisted fields only), paged within the S79 bounds."""
    meta = _cwd_json(cwd_get(CWD_URL + "?f=json", deadline))
    oid = meta.get("objectIdField") or "OBJECTID"
    try:
        page = max(1, min(int(meta.get("maxRecordCount") or 1000), 1000))
    except (TypeError, ValueError):
        page = 1000
    out, off = [], 0
    for _ in range(math.ceil(CWD_MAX_N / page) + 1):
        q = {"where": CWD_WHERE, "geometry": ",".join(map(str, CWD_BBOX)), "geometryType": "esriGeometryEnvelope",
             "inSR": 4326, "spatialRel": "esriSpatialRelIntersects", "outFields": ",".join(CWD_FIELDS), "outSR": 4326,
             "geometryPrecision": 6, "orderByFields": oid, "resultOffset": off, "resultRecordCount": page, "f": "geojson"}
        d = _cwd_json(cwd_get(CWD_URL + "/query?" + urllib.parse.urlencode(q), deadline))
        feats = d.get("features")
        if not isinstance(feats, list):   # a 200 answer without the list isn't "no stations" (page 2: a short list)
            raise CwdSource("CWD stations: the DNR service sent no station list")
        out += feats
        more = d.get("exceededTransferLimit") or (d.get("properties") or {}).get("exceededTransferLimit")
        if not feats or (len(feats) < page and not more):
            return out
        off += len(feats)
    raise CwdError(f"CWD stations: over {CWD_MAX_N} stations (page limit)")


def cwd_public_count(deadline):
    """How many PUBLIC stations the DNR layer has (one count-only query); CwdSource if no count comes back."""
    q = {"where": CWD_WHERE, "returnCountOnly": "true", "f": "json"}
    n = _cwd_json(cwd_get(CWD_URL + "/query?" + urllib.parse.urlencode(q), deadline)).get("count")
    if not isinstance(n, int) or isinstance(n, bool):
        raise CwdSource("CWD stations: the DNR count query gave no count")
    return n


def cwd_layer(live=None, fetch=None, today=None, env=None, total=None, st=None):
    """The manifest's "cwd" entry for this run, or None (no layer). Never raises. Counts only in the log.
    Fresh from the DNR (fetch(deadline) -> features; cwd_fetch within the S79 bounds). An empty PUBLIC list is off
    season (none-offseason) when the PUBLIC count (total(deadline)) is 0; a count that's missing or > 0 is a failure.
    On a failure the last good entry (live: a callable returning the deployed manifest) if it's at most
    CWD_MAX_AGE_DAYS old, except while CWD_HIDE is set (S80: a hide applies only to a fresh read, so then no layer).
    st (a dict) gets "status" (CWD_STATUSES): kept / none-failed for a DNR or network failure (CwdSource, OSError, HTTP),
    kept-error / none-error for anything else (a bound, our rules refusing the list, a bug); kept-stale when the kept
    list is CWD_STALE_DAYS+ old; fresh-drops when over CWD_DROP_SHARE of the stations were dropped (anything but hidden).
    An empty PUBLIC list from Sep 1 to Jan 31 is a failure (deer season), off season none-offseason."""
    import http.client
    st = {} if st is None else st
    today = today or cwd_today()
    hide = cwd_hide(env)
    deadline = _cwd_clock() + CWD_BUDGET
    kind = "failed"
    try:
        feats = (fetch or cwd_fetch)(deadline)
        if not feats:
            n = (total or cwd_public_count)(deadline)
            if n:
                raise CwdSource(f"CWD stations: no station returned, but the DNR counts {n} PUBLIC")
            if today.month >= 9 or today.month == 1:   # Sep 1 - Jan 31: deer season, an empty list is a failure
                raise CwdSource("CWD stations: the DNR lists no PUBLIC station during deer season")
            print("CWD stations: no PUBLIC station on the DNR's list (off season); no CWD station layer this run")
            st["status"] = "none-offseason"
            return None
        why = {}
        try:
            e = cwd_build(feats, today, hide, why)
        except Fail as ex:
            raise CwdError(str(ex)) from None
        n = {k: sum(s["t"] in k for s in e["s"]) for k in ("ksa", "dlx")}
        print(f"CWD stations: {len(e['s'])} published ({n['ksa']} sampling, {n['dlx']} carcass disposal), as of "
              f"{e['asof']}; {why.get('scrubbed', 0)} texts had a phone number or email removed, "
              f"{why.get('withheld', 0) + why.get('hidden', 0)} withheld")   # S81: hides counted with withheld texts
        drop = {k: why.get(k, 0) for k in ("status", "type", "reg", "point") if why.get(k)}
        if drop:
            print("::warning::map data: CWD stations dropped: " + ", ".join(
                f"{v} {dict(status='not PUBLIC', type='unknown type', reg='unknown registration type', point='no point in Wisconsin')[k]}"
                for k, v in drop.items()))
        unknown = sum(why.get(k, 0) for k in ("status", "type", "reg", "point"))   # every drop but hidden
        st["status"] = "fresh-drops" if unknown > CWD_DROP_SHARE * len(feats) else "fresh"
        if st["status"] == "fresh-drops":
            print(f"::warning::map data: CWD stations: {unknown} of {len(feats)} were dropped (not PUBLIC, unknown type or "
                  f"registration code, or no point in Wisconsin: the DNR may have changed its data); they're left off the map")
        return e
    except Exception as ex:
        src = isinstance(ex, CwdSource) or (isinstance(ex, (OSError, http.client.HTTPException))
                                            and not isinstance(ex, Fail))
        kind = "failed" if src else "error"
        print(f"::warning::map data: CWD stations not refreshed ({'source' if src else 'error'}: {where(ex)})")
    if hide:
        print("::warning::map data: no CWD station layer this run (the hide list applies only to a fresh DNR read)")
        st["status"] = "none-" + kind
        return None
    try:
        old = live() if live else None
        e = old.get("cwd") if isinstance(old, dict) else None
        w = cwd_why(e, today) if e is not None else ""
        if e is not None and not w:
            age = (today - dt.date.fromisoformat(e["asof"])).days
            print(f"CWD stations: kept the last good list (as of {e['asof']}, {age} days old)")
            st["status"] = "kept-error" if kind == "error" else "kept-stale" if age >= CWD_STALE_DAYS else "kept"
            return e
        if w:
            # M3: say why; a list our rules refuse is an error (none-error), not a DNR failure.
            print(f"::warning::map data: CWD stations: the last good list can't be kept: {w}")
            if w.startswith("refused"):
                kind = "error"
    except Exception as ex:
        print(f"::warning::map data: CWD stations: couldn't read the last good list ({where(ex)})")
    print(f"::warning::map data: no CWD station layer this run (no usable list from the last {CWD_MAX_AGE_DAYS} days)")
    st["status"] = "none-" + kind
    return None


CWD_STALE_DAYS = 5       # M1: a kept list this old expires within ~2 days: map-alert keeps the issue open
CWD_DROP_SHARE = 0.10    # M3/M4: more than this share of stations dropped (not hidden) -> fresh-drops (alert)
_CWD_RUN = {}


def cwd_once(live):
    """cwd_layer() once per process (one DNR read per run): finish() and a fallback restore() after it share it. Writes
    the step output cwd_status."""
    if "e" not in _CWD_RUN:
        st = {}
        _CWD_RUN["e"] = cwd_layer(live=live, st=st)
        _CWD_RUN["status"] = st.get("status", "none-error")
        emit_var("cwd_status", _CWD_RUN["status"])
    return _CWD_RUN["e"]


def cwd_mark_skipped():
    """A run that never reached the CWD step (no finish(), no whole restore): cwd_status skipped, so map-alert can tell
    it from a missing status."""
    if "status" not in _CWD_RUN:
        _CWD_RUN["status"] = "skipped"
        emit_var("cwd_status", "skipped")


def feature(layer, props, geom):
    return {"type": "Feature", "properties": props, "geometry": geom}


def dissolve_groups(feats):
    """Pure: groups features whose properties are all identical. Returns [(props, [geometry, ...])] in first-seen order.
    A group never mixes any property value (access codes included); tools/check.py tests this."""
    out, at = [], {}
    for ft in feats:
        props = {k: v for k, v in (ft.get("properties") or {}).items() if v is not None}
        k = json.dumps(props, sort_keys=True)
        if k not in at:
            at[k] = len(out)
            out.append((props, []))
        if ft.get("geometry"):
            out[at[k]][1].append(ft["geometry"])
    return out


def polygons(geom):
    """The polygon rings of a GeoJSON geometry (Polygon / MultiPolygon / GeometryCollection), as Polygon coordinate lists."""
    t = (geom or {}).get("type")
    if t == "Polygon":
        return [geom["coordinates"]]
    if t == "MultiPolygon":
        return list(geom["coordinates"])
    if t == "GeometryCollection":
        return [p for g in geom.get("geometries") or [] for p in polygons(g)]
    return []


def dissolve(name, src, work, nbase=0, timeout=None):
    """Merges one land layer's pieces by property (see DISSOLVE) with ogr2ogr (SQLite dialect + SpatiaLite ST_Union).
    The properties never go through GDAL: each group gets a number (gid), GDAL unions the geometry by gid, and the
    group's own properties are put back here. A group GDAL can't union keeps its original pieces; any GDAL failure keeps
    the whole layer as it was (with a warning). BCPL piece numbers start after nbase (county FIPS x 10^5 in a build, so
    they stay unique when neighboring counties' tiles are joined). timeout (s): a slower GDAL run counts as a failure (pieces
    tiled unmerged). Returns (file to tile, pieces in, features out)."""
    feats = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    groups = dissolve_groups(feats)
    if not groups:
        return src, 0, 0
    tmp_in, tmp_out, dst = work / f"dslv-{name}-in.geojsonl", work / f"dslv-{name}-out.geojsonl", work / f"{name}.geojson"
    with open(tmp_in, "w", encoding="utf-8") as f:
        for gid, (_, geoms) in enumerate(groups):
            for g in geoms:
                f.write(json.dumps({"type": "Feature", "properties": {"gid": gid}, "geometry": g}, separators=(",", ":")) + "\n")
    r = DISSOLVE_CLOSE
    sql = (f'SELECT ST_Buffer(ST_Union(ST_Buffer(geometry, {r})), -{r}) AS geometry, gid '
           f'FROM "{tmp_in.stem}" GROUP BY gid')
    try:
        run(["ogr2ogr", "-f", "GeoJSONSeq", "-dialect", "SQLite", "-sql", sql, "-lco", "COORDINATE_PRECISION=6",
             str(tmp_out), str(tmp_in)], timeout=timeout)
        merged = {}
        for line in tmp_out.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\x1e")
            if line:
                ft = json.loads(line)
                gid = (ft.get("properties") or {}).get("gid")
                if not isinstance(gid, int) or not 0 <= gid < len(groups) or gid in merged:
                    raise Fail(f"dissolve {name}: unexpected group in the merged output")
                merged[gid] = polygons(ft.get("geometry"))
    except Exception as e:
        print(f"::warning::map data: couldn't merge the {name} pieces by property ({where(e)}); tiling them unmerged")
        return src, len(feats), len(feats)
    n_out, kept = 0, 0
    with open(dst, "w", encoding="utf-8") as f:
        for gid, (props, geoms) in enumerate(groups):
            polys = merged.get(gid)
            if not polys:   # GDAL couldn't union this group: keep its pieces as they were
                kept += 1
                polys = [p for g in geoms for p in polygons(g)]
            if not polys:
                continue
            if name in SPLIT:   # no fields: one feature per connected piece (BCPL's numbered for the tap highlight)
                parts = [{**props, "n": nbase + i + 1} if name == "bcpl" else dict(props) for i in range(len(polys))]
                geo = [{"type": "Polygon", "coordinates": p} for p in polys]
            else:
                parts = [props]
                geo = [{"type": "MultiPolygon", "coordinates": polys} if len(polys) > 1 else {"type": "Polygon", "coordinates": polys[0]}]
            for pr, g in zip(parts, geo):
                f.write(json.dumps(feature(name, pr, g), separators=(",", ":")) + "\n")
                n_out += 1
    if kept:
        print(f"::warning::map data: {kept} {name} group(s) couldn't be merged; their pieces are tiled as they were")
    tmp_in.unlink()
    tmp_out.unlink()
    return dst, len(feats), n_out


def _arcs(d):
    arcs = []
    for a in d["arcs"]:
        x, y, p = a[0], a[1], [(a[0], a[1])]
        for i in range(2, len(a), 2):
            x, y = x + a[i], y + a[i + 1]
            p.append((x, y))
        arcs.append([(u / 1e3, v / 1e3) for u, v in p])
    return arcs


def _rings_of(c, arcs):
    out = []
    for ring in c[1]:
        pts = []
        for j, i in enumerate(ring):
            s = arcs[~i][::-1] if i < 0 else arcs[i]
            pts += s[1:] if j else s
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        out.append(pts)
    return out


# Closed areas listed by hand (LA4), by county FIPS: places the owner closes to hunting on its own map that no state layer
# has. Added to the layer `closed` on every build (with_hand_closed). In this file on purpose: a change here starts a map
# build (pages.yml); the land trusts' list in data/ starts one through its hash here (TRUST_SHA). `source` / `map_date` / `page` / `checked`: where the line comes from; open `page` each summer with
# the season dates, and when the county's map changes, redraw the line or take the entry out.
# Wazee Lake: the county's georeferenced PDF holds the area as one vector shape ("No Hunt/No Trap area", 77 points), read
# from the file, not traced by eye. Its roads are 1.8 m (median) from the Census roads; the line has a 5 m margin outward
# for that error and the rounding here. All of it is county forest, no private land. 616 ha, 624 ha with the margin. The
# county printed the same map again in its hunting handout of Nov 17 2026.
# The five county parks (LA5): pages 5 to 8 of that handout. Those pages are pictures without coordinates. Each was placed by
# its own scale bar and by its roads on the Census roads, then checked on the 2024 aerial photo. East and West Arbutus: the
# county's line runs along tax parcel lines and the shore, so the parcel lines are used, 5 m outward (West Arbutus' southwest
# corner is over the road from the parcel, so the picture's corner is used there). Merlin Lambert, Crawford
# Hills and Spaulding Pond: the picture's line, 10 m outward (roads within 3 m; clearings and buildings mostly within 10 m).
JACKSON_PARK = {
    "rest": "No hunting or trapping (Jackson County Forestry & Parks map)",
    "page": "https://www.co.jackson.wi.us/index.asp?SEC=317397BA-D40B-4950-A5BF-57F3797B2C77",
    "source": "https://www.co.jackson.wi.us/vertical/sites/%7B4C09F8F2-A8A2-4929-9E2A-A836851B00CC%7D/uploads/"
              "Hunting_in_the_Jackson_County_Forest.pdf",
    "map_date": "2026-11-09", "checked": "2026-12-23",
}
# Eau Claire, Juneau, Marinette, Oneida and Wood (LA6): each county's own rule closes these parks, and the DNR's county forest
# layer draws most of them as open forest. The lines are the counties' own park shapes (GIS layers, georeferenced PDFs), within
# about 1 m of the tax parcel lines nearly everywhere, simplified to 1-3 m and moved 5 m outward (8 to 10 m where the
# county's map is a PDF). Perch Lake is a picture, placed on the parcel corner, road and shore it shows.
# Dexter's PDF has no coordinates: placed by its roads (median 3.4 m); its lake lies inside the county's park shape. The land
# north of the bend in Park Rd is the part the ordinance leaves open. Two are closed in part and the county doesn't draw which
# part (Big Falls, Wilderness), so their text says so and the page reads "restricted". Camp Bird: permit only, no weapons; the
# county's shape leaves part of it out, so its line is the code's own description (16.02(4)(d)) on the tax parcel corners.
# Beaver Creek Reserve: a county facility run with the Friends of the reserve, whose rules allow no hunting or trapping.
# Those three have no margin outward: a neighbour's land must not read "restricted" when it is private
# (Big Falls' north edge is moved about 20 m south to the tax parcel line for the same reason).
# `map_date`: Eau Claire the code's date, Juneau the day its live layer was read, a map dated by month or year the first day.
EAU_CLAIRE_PARK = {
    "rest": "No hunting or trapping (Eau Claire County Code 16.30.210)",
    "page": "https://www.eauclairecounty.gov/government/transparency/county_code",
    "source": "https://gis.co.eau-claire.wi.us/agsserver/rest/services/BaseLayers/Park_Boundary/FeatureServer/0",
    "map_date": "2026-10-26", "checked": "2026-12-23",
}
JUNEAU_PARK = {
    "rest": "No hunting (Juneau County Forestry)",
    "page": "https://www.co.juneau.wi.gov/departments/land,_forestry,___parks/forestry/index.php",
    "source": "https://gismap.co.juneau.wi.us/server/rest/services/JuneauCo_PublicGIS/MapServer/47",
    "map_date": "2026-12-23", "checked": "2026-12-23",
}
MARINETTE_PARK = {
    "rest": "No hunting or trapping (Marinette County Code 16.09)",
    "page": "https://www.marinettecountywi.gov/departments/parks/outdoor-recreation/forestry-and-parks-ordinance/",
    "source": "https://web.s3.wisc.edu/rml-gisdata/MARINETTE_PARKS_2025.zip", "map_date": "2025-03-03",
    "checked": "2026-12-23",
}
ONEIDA_PARK = {
    "rest": "No hunting (Oneida County Forestry)", "page": "https://www.oneidacountywi.gov/departments/fr/hunting/",
    "checked": "2026-12-23",
}
# Chippewa, Clark and Price (LA6, second part): Kemper's Woods and Price's Big Falls have the county's own line. Clark's
# campgrounds and Smith Lake have only a campsite map, so the county land on that map says part of it is closed. Winx
# Flowage is the code's own description (the east half of a section). Only Big Falls leans out (5 m).
# Douglas (DG1): Ordinance 7.2 (the copy the county's ordinance page links, last amended April 20 2023) bans hunting and trapping in 12 "Developed
# Recreational Areas" (sections II.N and V.J). Nine have an edge on the county's own park maps, traced from the PDF and laid on the tax parcels: the
# edges are parcel lines (median 0.2 to 2 m off; Lucius Woods and Mooney Dam, small pictures, 4 m), so the parcel lines are used, 5 m outward. Not
# parcel lines: Fowlers Circle (Mooney Dam; the county draws its land south of the road and north of the dam as forest) and County Highway P
# (Minnesuing), on the Census roads within a few metres; the river and flowage shore at Gordon Dam. The Bird Sanctuary's area is 36 acres on the
# county's map and "20 acres" in its brochure, and the ordinance names only the buildings' and corral areas, so its text says part of it is closed (no
# margin). At Mooney Dam the shore east of the dam is a straight line a few meters out in the water (DG2: a notch there read open).
# The boat landings (DG2) have no edge on any county map, only a place: the DNR's boat access list, on the ramp in the air photo. So the drive, the turning
# loop, the ramp and its dock seen there get "Part of this area is closed", 3 to 6 m around them, not the woods around them. The Lyman Lake landing on that list is inside
# Anna-Gene County Park; the one at County Highway L is on no official list we found: not listed (no open land there).
# Wrenshall Grade (DG2): section IV.C bans rifles and shotgun slugs, nothing else, on four trails' right-of-way. This one is a strip of the county's own
# tax parcels (28 to 32 m wide, 60 m west of -92.270) from the state line to the junction with Corridor 2, named and drawn so on the county's winter
# trail map: the strip's own lines, no margin.
# The Saunders Grade, Wild Rivers and Gandy Dancer trails (DG3), the other three it names, are state trails, and the DNR's closed layer lists each as closed to
# hunting and trapping all year. Its strip isn't always on the trail: at the Wild Rivers pieces it is drawn 18 to 150 m to the side (medians; on the lanes of
# US 53 at the longest two), at the Gandy Dancer's 27 m, and on the Saunders Grade it stops at 46.619 while the DNR's trail layer has the state trail go on. So the
# trail itself read as if nothing closed it. These seven pieces are the trail where the DNR's own trail line runs more than 10 m from that strip: 15 m to
# each side of the line, an estimate, without the DNR's strip and other people's lots (open MFL land by the Gandy Dancer stays in); the Saunders Grade's
# own state parcel is used where it has one. Their words give the DNR's closure first, then the county's, and never say other hunting isn't closed;
# "within" keeps the text "restricted", also in a page that doesn't know it, because the edge is ours. Left out: 46.270 to 46.288 on the Wild Rivers, where
# the DNR's line and its strip are apart and we didn't settle which is the trail, stretches on private lots, and the Gandy Dancer's road stretches.
DOUGLAS_TRAIL_REST = "No rifles or shotgun slugs on this trail (Douglas County Ordinance 7.2)"
DOUGLAS_STATE_TRAIL_REST = "Closed to hunting and trapping all year within the state trail (DNR list); no rifles or shotgun slugs (Douglas County Ordinance 7.2)"
DOUGLAS_LANDING = "Part of this area is closed: no hunting or trapping within the boat landing (Douglas County Ordinance 7.2)"
# Eagle and Gull Islands (DG2): the park's hunting page, "Hunting and trapping are not allowed on Gull and Eagle Islands". The edge is the shore in the
# air photos, about 10 m outward (8 at the least), and all of the federal tax parcel: on the photos the DNR's own shape for them (the marten area) leaves
# land out, up to 70 m of Eagle and 105 m of Gull. Gull is a sand bar that moves. The page (src/map/land.js, APIS_NO) says this in its own card, and says
# it for the DNR's shape and the federal parcel there too.
# These two and the landings are the only lines drawn on a photo. Ask the photo server for a box in Web Mercator (bboxSR and imageSR 3857) and read `extent`
# with f=json: when the picture's sides don't fit the box it draws a bigger box without saying so, and a line traced as if it hadn't is too short
# (check_la4 holds the shapes against outside sizes, HAND_SIZE).
APIS_SHUT = {
    "rest": "No hunting or trapping (Apostle Islands National Lakeshore)", "page": "https://www.nps.gov/apis/planyourvisit/hunting.htm",
    "source": "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer", "map_date": "2026-01-05", "checked": "2026-12-23",
}
DOUGLAS_PARK = {
    "rest": "No hunting or trapping (Douglas County Ordinance 7.2)",
    "page": "https://www.douglascountywi.gov/DocumentCenter/View/115", "checked": "2026-12-23",
}
DOUGLAS_STATE_TRAIL = {
    **DOUGLAS_PARK, "rest": DOUGLAS_STATE_TRAIL_REST, "map_date": "2026-12-23",   # a live layer: the day it was read
    "source": "https://dnrmaps.wi.gov/arcgis/rest/services/LF_DML/LF_DNR_REC_OPPS_WTM_Ext/MapServer/1",
}
HAND_CLOSED = {"053": [{
    "name": "Wazee Lake Recreation Area",
    "rest": "No hunting or trapping (Jackson County Forestry & Parks map)",
    "page": "https://www.co.jackson.wi.us/index.asp?SEC=4F95A743-1460-4D2C-BD2E-763CEB1C4625",
    "source": "https://www.co.jackson.wi.us/vertical/sites/%7B4C09F8F2-A8A2-4929-9E2A-A836851B00CC%7D/uploads/"
              "WazeeNoHuntNoTrapMap11-17-22(1).pdf",
    "map_date": "2022-11-17", "checked": "2026-12-23",
    "ring": [
            (-90.73156, 44.27642), (-90.73510, 44.27650), (-90.73758, 44.27656), (-90.74174, 44.27666), (-90.74184, 44.27820),
            (-90.74200, 44.28187), (-90.74221, 44.28635), (-90.74228, 44.28768), (-90.74241, 44.29055), (-90.74239, 44.29190),
            (-90.74239, 44.29212), (-90.74198, 44.29282), (-90.74156, 44.29317), (-90.74118, 44.30144), (-90.73376, 44.30137),
            (-90.73215, 44.30117), (-90.73049, 44.29955), (-90.72529, 44.29895), (-90.72443, 44.29956), (-90.72279, 44.30014),
            (-90.72330, 44.30116), (-90.72420, 44.30379), (-90.72371, 44.30624), (-90.72242, 44.30781), (-90.72035, 44.30897),
            (-90.71719, 44.30974), (-90.71507, 44.30953), (-90.71183, 44.30858), (-90.70994, 44.30746), (-90.70839, 44.30596),
            (-90.70791, 44.30433), (-90.70847, 44.30195), (-90.70986, 44.30030), (-90.71231, 44.29894), (-90.71441, 44.29847),
            (-90.71703, 44.29849), (-90.72184, 44.29982), (-90.72229, 44.29906), (-90.72122, 44.29849), (-90.72010, 44.29738),
            (-90.72080, 44.29618), (-90.72089, 44.29561), (-90.71937, 44.29545), (-90.71867, 44.29427), (-90.71777, 44.29433),
            (-90.71577, 44.29318), (-90.71535, 44.29155), (-90.71404, 44.28989), (-90.71315, 44.28813), (-90.71202, 44.28595),
            (-90.71233, 44.28467), (-90.71344, 44.28412), (-90.71531, 44.28387), (-90.71535, 44.28267), (-90.71612, 44.28206),
            (-90.71881, 44.28279), (-90.71905, 44.28389), (-90.71869, 44.28476), (-90.71834, 44.28493), (-90.71890, 44.28513),
            (-90.72131, 44.28546), (-90.72202, 44.28583), (-90.72233, 44.28551), (-90.72205, 44.28535), (-90.72274, 44.28464),
            (-90.72391, 44.28500), (-90.72541, 44.28373), (-90.72314, 44.28234), (-90.72095, 44.28057), (-90.72076, 44.27928),
            (-90.72164, 44.27787), (-90.72328, 44.27716), (-90.72378, 44.27720), (-90.72362, 44.27631), (-90.72649, 44.27645),
            (-90.73156, 44.27642)],
}, {
    "name": "East Arbutus County Park", **JACKSON_PARK,
    "ring": [
            (-90.70299, 44.42227), (-90.70058, 44.42227), (-90.70062, 44.41856), (-90.70064, 44.40764), (-90.71086, 44.40761),
            (-90.71052, 44.40896), (-90.70995, 44.41023), (-90.70952, 44.41125), (-90.71085, 44.41189), (-90.71084, 44.41440),
            (-90.71049, 44.41470), (-90.70999, 44.41492), (-90.70933, 44.41578), (-90.70911, 44.41649), (-90.70915, 44.41701),
            (-90.70882, 44.41745), (-90.70809, 44.41791), (-90.70712, 44.41851), (-90.70649, 44.41942), (-90.70581, 44.42007),
            (-90.70545, 44.42104), (-90.70406, 44.42161), (-90.70349, 44.42192), (-90.70299, 44.42227)],
}, {
    "name": "West Arbutus County Park", **JACKSON_PARK,
    "ring": [
            (-90.72792, 44.41686), (-90.72652, 44.41693), (-90.72441, 44.41710), (-90.72389, 44.41689), (-90.72389, 44.41682),
            (-90.72424, 44.41665), (-90.72464, 44.41626), (-90.72488, 44.41609), (-90.72527, 44.41590), (-90.72562, 44.41575),
            (-90.72599, 44.41567), (-90.72633, 44.41558), (-90.72651, 44.41544), (-90.72666, 44.41527), (-90.72675, 44.41494),
            (-90.72681, 44.41449), (-90.72731, 44.41456), (-90.72753, 44.41467), (-90.72857, 44.41492), (-90.72826, 44.41539),
            (-90.72808, 44.41566), (-90.72792, 44.41605), (-90.72790, 44.41638), (-90.72792, 44.41686)],
}, {
    "name": "Merlin Lambert County Park", **JACKSON_PARK,
    "ring": [
            (-90.50239, 44.30546), (-90.50117, 44.30546), (-90.50072, 44.30499), (-90.50073, 44.30440), (-90.50192, 44.30380),
            (-90.50322, 44.30335), (-90.50385, 44.30312), (-90.50466, 44.30285), (-90.50693, 44.30249), (-90.50708, 44.30260),
            (-90.50694, 44.30303), (-90.50630, 44.30364), (-90.50595, 44.30432), (-90.50372, 44.30429), (-90.50337, 44.30426),
            (-90.50310, 44.30435), (-90.50257, 44.30478), (-90.50241, 44.30493), (-90.50239, 44.30546)],
}, {
    "name": "Crawford Hills County Park", **JACKSON_PARK,
    "ring": [
            (-90.57155, 44.34494), (-90.57123, 44.34483), (-90.57082, 44.34472), (-90.57011, 44.34425), (-90.57000, 44.34356),
            (-90.56986, 44.34275), (-90.56986, 44.34188), (-90.57060, 44.34173), (-90.57125, 44.34156), (-90.57180, 44.34142),
            (-90.57244, 44.34121), (-90.57378, 44.34183), (-90.57466, 44.34229), (-90.57401, 44.34333), (-90.57285, 44.34419),
            (-90.57215, 44.34467), (-90.57155, 44.34494)],
}, {
    "name": "Spaulding Pond County Park", **JACKSON_PARK,
    "ring": [
            (-90.42083, 44.34523), (-90.42011, 44.34501), (-90.41985, 44.34482), (-90.42007, 44.34446), (-90.42040, 44.34425),
            (-90.42166, 44.34336), (-90.42210, 44.34296), (-90.42265, 44.34265), (-90.42324, 44.34224), (-90.42336, 44.34198),
            (-90.42360, 44.34143), (-90.42445, 44.34178), (-90.42452, 44.34298), (-90.42437, 44.34437), (-90.42337, 44.34444),
            (-90.42264, 44.34462), (-90.42157, 44.34480), (-90.42083, 44.34523)],
}], "035": [{
    "name": "Coon Fork County Park", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.00816, 44.69072), (-91.00810, 44.70144), (-91.01612, 44.70170), (-91.01664, 44.70167),
            (-91.01715, 44.70158), (-91.01748, 44.70149), (-91.01795, 44.70131), (-91.01834, 44.70110),
            (-91.01867, 44.70085), (-91.02025, 44.69933), (-91.02084, 44.69870), (-91.02134, 44.69804),
            (-91.02194, 44.69714), (-91.02247, 44.69629), (-91.02327, 44.69483), (-91.02361, 44.69441),
            (-91.02355, 44.68721), (-91.00814, 44.68705), (-91.00816, 44.69072),
    ],
}, {
    "name": "L.L. Phillips County Park", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.37286, 44.81528), (-91.37296, 44.82113), (-91.37495, 44.82134), (-91.37547, 44.82136),
            (-91.37599, 44.82133), (-91.37654, 44.82127), (-91.37716, 44.82114), (-91.37778, 44.82095),
            (-91.37835, 44.82070), (-91.37844, 44.81747), (-91.37839, 44.81554), (-91.37841, 44.81543),
            (-91.37850, 44.81530), (-91.37851, 44.81517), (-91.37286, 44.81528),
    ],
}, {
    "name": "Lake Eau Claire County Park", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.14369, 44.75465), (-91.14365, 44.75309), (-91.14355, 44.75305), (-91.14202, 44.75374),
            (-91.13962, 44.75473), (-91.13903, 44.75510), (-91.13864, 44.75542), (-91.13769, 44.75647),
            (-91.13692, 44.75796), (-91.13665, 44.75817), (-91.13671, 44.75824), (-91.13710, 44.75818),
            (-91.13722, 44.75833), (-91.13844, 44.75893), (-91.13860, 44.75912), (-91.13871, 44.75918),
            (-91.13888, 44.75911), (-91.13930, 44.75887), (-91.13969, 44.75859), (-91.13993, 44.75833),
            (-91.13999, 44.75815), (-91.14020, 44.75792), (-91.14111, 44.75703), (-91.14135, 44.75675),
            (-91.14172, 44.75646), (-91.14228, 44.75576), (-91.14245, 44.75558), (-91.14279, 44.75543),
            (-91.14298, 44.75531), (-91.14322, 44.75503), (-91.14369, 44.75465),
    ],
}, {
    "name": "Harstad County Park", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.16870, 44.74191), (-91.17046, 44.74191), (-91.17040, 44.73731), (-91.16518, 44.73718),
            (-91.16517, 44.74003), (-91.16530, 44.74004), (-91.16532, 44.73997), (-91.16555, 44.73979),
            (-91.16572, 44.73970), (-91.16593, 44.73964), (-91.16628, 44.73964), (-91.16659, 44.73972),
            (-91.16713, 44.73977), (-91.16733, 44.73981), (-91.16752, 44.73989), (-91.16774, 44.74017),
            (-91.16799, 44.74066), (-91.16846, 44.74143), (-91.16832, 44.74153), (-91.16848, 44.74166),
            (-91.16864, 44.74162), (-91.16871, 44.74177), (-91.16870, 44.74191),
    ],
}, {
    "name": "Lowes Creek County Park", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.46868, 44.76111), (-91.46888, 44.76136), (-91.46914, 44.76145), (-91.46961, 44.76150),
            (-91.47009, 44.76145), (-91.47020, 44.76148), (-91.47039, 44.76164), (-91.47050, 44.76166),
            (-91.47079, 44.76166), (-91.47116, 44.76139), (-91.47117, 44.76139), (-91.47114, 44.76155),
            (-91.47131, 44.76167), (-91.47155, 44.76165), (-91.47175, 44.76146), (-91.47197, 44.76137),
            (-91.47217, 44.76140), (-91.47222, 44.76162), (-91.47240, 44.76173), (-91.47257, 44.76173),
            (-91.47279, 44.76160), (-91.47281, 44.76160), (-91.47284, 44.76163), (-91.47284, 44.76175),
            (-91.47259, 44.76219), (-91.47260, 44.76232), (-91.47281, 44.76262), (-91.47313, 44.76263),
            (-91.47334, 44.76245), (-91.47347, 44.76217), (-91.47352, 44.76214), (-91.47363, 44.76215),
            (-91.47358, 44.76373), (-91.48119, 44.76360), (-91.48126, 44.76115), (-91.47983, 44.76028),
            (-91.47915, 44.76007), (-91.47852, 44.75999), (-91.47363, 44.76007), (-91.47302, 44.75838),
            (-91.47210, 44.75515), (-91.47087, 44.75532), (-91.47059, 44.75433), (-91.47182, 44.75416),
            (-91.47151, 44.75295), (-91.46902, 44.75300), (-91.46902, 44.75294), (-91.46711, 44.75288),
            (-91.46699, 44.75293), (-91.46683, 44.75288), (-91.45502, 44.75254), (-91.45461, 44.75268),
            (-91.45567, 44.75499), (-91.45644, 44.75483), (-91.45841, 44.75517), (-91.45843, 44.75564),
            (-91.45890, 44.75635), (-91.45890, 44.76003), (-91.46871, 44.76022), (-91.46868, 44.76111),
    ],
}, {
    "name": "Lake Eau Claire County Beach", **EAU_CLAIRE_PARK,
    "ring": [
            (-91.11593, 44.76639), (-91.11706, 44.76606), (-91.11661, 44.76530), (-91.11650, 44.76528),
            (-91.11634, 44.76543), (-91.11618, 44.76550), (-91.11611, 44.76552), (-91.11589, 44.76554),
            (-91.11583, 44.76553), (-91.11571, 44.76555), (-91.11593, 44.76639),
    ],
}, {
    "name": "Beaver Creek Reserve", **EAU_CLAIRE_PARK,
    "rest": "No hunting or trapping (Beaver Creek Reserve rules)",
    "page": "https://beavercreekreserve.org/about/hours-fees-and-rules/", "map_date": "2026-12-23",
    "ring": [
            (-91.27732, 44.81421), (-91.27733, 44.81407), (-91.27821, 44.81393), (-91.27896, 44.81373),
            (-91.27981, 44.81337), (-91.28040, 44.81298), (-91.28110, 44.81229), (-91.28134, 44.81194),
            (-91.28158, 44.81140), (-91.28169, 44.81074), (-91.27729, 44.81064), (-91.27724, 44.80644),
            (-91.27680, 44.80642), (-91.27561, 44.80672), (-91.27537, 44.80683), (-91.27521, 44.80698),
            (-91.27509, 44.80715), (-91.27489, 44.80777), (-91.27483, 44.80861), (-91.27485, 44.80880),
            (-91.27502, 44.80891), (-91.27515, 44.80935), (-91.27481, 44.81006), (-91.27463, 44.81019),
            (-91.27450, 44.81023), (-91.27404, 44.81025), (-91.27292, 44.80987), (-91.27229, 44.80954),
            (-91.27059, 44.80819), (-91.27015, 44.80758), (-91.26969, 44.80716), (-91.26869, 44.80668),
            (-91.26716, 44.80572), (-91.26705, 44.80576), (-91.26703, 44.81062), (-91.26196, 44.81062),
            (-91.26188, 44.81424), (-91.26701, 44.81428), (-91.26710, 44.81602), (-91.26722, 44.81603),
            (-91.26751, 44.81544), (-91.26797, 44.81496), (-91.26858, 44.81458), (-91.26932, 44.81429),
            (-91.26944, 44.81654), (-91.27055, 44.81654), (-91.27062, 44.81790), (-91.27219, 44.81791),
            (-91.27227, 44.82157), (-91.28593, 44.82173), (-91.28596, 44.82034), (-91.28527, 44.82011),
            (-91.28404, 44.81925), (-91.28349, 44.81851), (-91.28329, 44.81775), (-91.28318, 44.81702),
            (-91.28323, 44.81657), (-91.28333, 44.81626), (-91.28323, 44.81594), (-91.28291, 44.81546),
            (-91.28274, 44.81466), (-91.28277, 44.81433), (-91.27779, 44.81414), (-91.27732, 44.81421),
    ],
}, {
    "name": "Big Falls County Park", **EAU_CLAIRE_PARK,
    "rest": "Part of this area is closed: no hunting in Big Falls Park, hunting allowed in its special use area "
            "(Eau Claire County Code 16.30.210)",
    "ring": [
            (-91.28985, 44.82271), (-91.29602, 44.82291), (-91.29604, 44.82205), (-91.30080, 44.82223),
            (-91.30121, 44.81497), (-91.29530, 44.81477), (-91.29528, 44.81607), (-91.29342, 44.81601),
            (-91.29336, 44.81956), (-91.28991, 44.81945), (-91.28985, 44.82271),
    ],
}], "057": [{
    "name": "Castle Rock County Park", **JUNEAU_PARK,
    "ring": [
            (-89.97551, 43.88189), (-89.97555, 43.88348), (-89.98478, 43.88351), (-89.98478, 43.88402),
            (-89.98504, 43.88402), (-89.98504, 43.88351), (-89.98557, 43.88352), (-89.98558, 43.89089),
            (-89.98115, 43.89090), (-89.98114, 43.89007), (-89.97899, 43.89008), (-89.97900, 43.89090),
            (-89.97549, 43.89090), (-89.97544, 43.89224), (-89.97301, 43.89320), (-89.97268, 43.89291),
            (-89.97233, 43.89255), (-89.97216, 43.89242), (-89.97186, 43.89179), (-89.97173, 43.89161),
            (-89.97169, 43.89140), (-89.97172, 43.89081), (-89.97177, 43.89061), (-89.97280, 43.88919),
            (-89.97295, 43.88894), (-89.97300, 43.88873), (-89.97296, 43.88836), (-89.97287, 43.88824),
            (-89.97229, 43.88767), (-89.97215, 43.88744), (-89.97205, 43.88698), (-89.97201, 43.88612),
            (-89.97224, 43.88550), (-89.97249, 43.88517), (-89.97252, 43.88489), (-89.97284, 43.88417),
            (-89.97315, 43.88371), (-89.97349, 43.88337), (-89.97396, 43.88305), (-89.97413, 43.88289),
            (-89.97416, 43.88267), (-89.97408, 43.88248), (-89.97473, 43.88224), (-89.97525, 43.88225),
            (-89.97526, 43.88189), (-89.97551, 43.88189),
    ],
}, {
    "name": "Kennedy County Park", **JUNEAU_PARK,
    "ring": [
            (-90.17230, 43.90871), (-90.17757, 43.90872), (-90.17770, 43.91968), (-90.16744, 43.91963),
            (-90.16742, 43.91233), (-90.17237, 43.91232), (-90.17230, 43.90871),
    ],
}, {
    "name": "Wilderness County Park", **JUNEAU_PARK,
    "rest": "Part of this park is closed: no hunting in the developed area only (Juneau County Forestry)",
    "ring": [
            (-89.98525, 44.15527), (-89.98535, 44.15798), (-89.98537, 44.16251), (-89.97612, 44.16251),
            (-89.97574, 44.16189), (-89.97550, 44.16160), (-89.97528, 44.16137), (-89.97520, 44.16122),
            (-89.97512, 44.16088), (-89.97509, 44.16021), (-89.97505, 44.15992), (-89.97472, 44.15915),
            (-89.97470, 44.15896), (-89.97476, 44.15882), (-89.97498, 44.15862), (-89.97535, 44.15838),
            (-89.97572, 44.15822), (-89.97635, 44.15789), (-89.97702, 44.15756), (-89.97787, 44.15697),
            (-89.97824, 44.15661), (-89.97852, 44.15625), (-89.97874, 44.15586), (-89.97903, 44.15557),
            (-89.97950, 44.15524), (-89.97993, 44.15507), (-89.98018, 44.15502), (-89.98205, 44.15379),
            (-89.98252, 44.15362), (-89.98310, 44.15325), (-89.98325, 44.15313), (-89.98362, 44.15299),
            (-89.98408, 44.15274), (-89.98451, 44.15245), (-89.98484, 44.15216), (-89.98520, 44.15181),
            (-89.98542, 44.15152), (-89.98583, 44.15078), (-89.98599, 44.15022), (-89.98600, 44.14944),
            (-89.98597, 44.14899), (-89.98579, 44.14806), (-89.99540, 44.14804), (-89.99531, 44.15526),
            (-89.98525, 44.15527),
    ],
}], "075": [{
    "name": "Veterans Memorial County Park", **MARINETTE_PARK,
    "ring": [
            (-88.21589, 45.27176), (-88.20551, 45.27137), (-88.20501, 45.26406), (-88.21584, 45.26452),
            (-88.21589, 45.27176),
    ],
}, {
    "name": "Goodman County Park", **MARINETTE_PARK,
    "ring": [
            (-88.34546, 45.52011), (-88.34533, 45.52380), (-88.32958, 45.52353), (-88.32962, 45.51986),
            (-88.32956, 45.51620), (-88.34533, 45.51645), (-88.34546, 45.52011),
    ],
}, {
    "name": "McClintock County Park", **MARINETTE_PARK,
    "ring": [
            (-88.32433, 45.48381), (-88.32417, 45.47664), (-88.32426, 45.46955), (-88.33449, 45.46954),
            (-88.33475, 45.47680), (-88.33490, 45.48391), (-88.32433, 45.48381),
    ],
}, {
    "name": "Morgan County Park", **MARINETTE_PARK,
    "ring": [
            (-87.89502, 45.66745), (-87.89510, 45.67111), (-87.89510, 45.67477), (-87.88472, 45.67479),
            (-87.88464, 45.66774), (-87.89502, 45.66745),
    ],
}, {
    "name": "Menominee River County Park", **MARINETTE_PARK,
    "ring": [
            (-87.70669, 45.28328), (-87.70049, 45.28316), (-87.70015, 45.28325), (-87.69807, 45.28321),
            (-87.69801, 45.28315), (-87.69810, 45.28298), (-87.69837, 45.28262), (-87.69882, 45.28219),
            (-87.69889, 45.28204), (-87.69916, 45.28126), (-87.69928, 45.28107), (-87.69942, 45.28073),
            (-87.69959, 45.27983), (-87.69959, 45.27949), (-87.70050, 45.27951), (-87.70048, 45.27965),
            (-87.70690, 45.27982), (-87.70669, 45.28328),
    ],
}, {
    "name": "Twelve Foot Falls County Park", **MARINETTE_PARK,
    "ring": [
            (-88.14013, 45.58350), (-88.12984, 45.58290), (-88.12983, 45.57599), (-88.14021, 45.57622),
            (-88.14026, 45.57982), (-88.14013, 45.58350),
    ],
}, {
    "name": "Twin Bridge County Park", **MARINETTE_PARK,
    "ring": [
            (-88.19961, 45.31538), (-88.19948, 45.31889), (-88.19449, 45.31867), (-88.18687, 45.31788),
            (-88.18683, 45.31780), (-88.18702, 45.31765), (-88.18725, 45.31762), (-88.18750, 45.31762),
            (-88.18800, 45.31772), (-88.18834, 45.31763), (-88.18921, 45.31749), (-88.19023, 45.31738),
            (-88.19209, 45.31698), (-88.19234, 45.31695), (-88.19255, 45.31714), (-88.19272, 45.31752),
            (-88.19293, 45.31784), (-88.19327, 45.31804), (-88.19347, 45.31812), (-88.19367, 45.31830),
            (-88.19364, 45.31813), (-88.19350, 45.31800), (-88.19338, 45.31781), (-88.19295, 45.31754),
            (-88.19281, 45.31736), (-88.19273, 45.31701), (-88.19250, 45.31680), (-88.19153, 45.31662),
            (-88.19139, 45.31652), (-88.19136, 45.31639), (-88.19146, 45.31611), (-88.19141, 45.31593),
            (-88.19150, 45.31583), (-88.19206, 45.31568), (-88.19220, 45.31559), (-88.19236, 45.31535),
            (-88.19234, 45.31519), (-88.19214, 45.31511), (-88.19208, 45.31502), (-88.19224, 45.31480),
            (-88.19272, 45.31461), (-88.19327, 45.31456), (-88.19385, 45.31464), (-88.19421, 45.31461),
            (-88.19457, 45.31452), (-88.19492, 45.31434), (-88.19502, 45.31413), (-88.19504, 45.31389),
            (-88.19516, 45.31375), (-88.19543, 45.31364), (-88.19555, 45.31350), (-88.19565, 45.31319),
            (-88.19563, 45.31307), (-88.19567, 45.31291), (-88.19639, 45.31253), (-88.19683, 45.31259),
            (-88.19745, 45.31278), (-88.19769, 45.31282), (-88.19781, 45.31279), (-88.19781, 45.31278),
            (-88.19738, 45.31274), (-88.19703, 45.31251), (-88.19686, 45.31250), (-88.19677, 45.31255),
            (-88.19662, 45.31250), (-88.19657, 45.31237), (-88.19658, 45.31199), (-88.19654, 45.31177),
            (-88.19633, 45.31148), (-88.19624, 45.31147), (-88.19603, 45.31149), (-88.19582, 45.31157),
            (-88.19555, 45.31158), (-88.19538, 45.31146), (-88.19529, 45.31126), (-88.19540, 45.31108),
            (-88.19568, 45.31094), (-88.19573, 45.31084), (-88.19572, 45.31083), (-88.19542, 45.31081),
            (-88.19522, 45.31063), (-88.19512, 45.31038), (-88.19497, 45.31028), (-88.19502, 45.31020),
            (-88.19662, 45.31031), (-88.19729, 45.31033), (-88.19776, 45.31045), (-88.19801, 45.31064),
            (-88.19758, 45.31086), (-88.19741, 45.31103), (-88.19729, 45.31126), (-88.19731, 45.31151),
            (-88.19746, 45.31176), (-88.19903, 45.31315), (-88.19940, 45.31361), (-88.19957, 45.31397),
            (-88.19964, 45.31427), (-88.19961, 45.31538),
    ],
}, {
    "name": "Thunder Mountain County Park", **MARINETTE_PARK,
    "ring": [
            (-88.28685, 45.30955), (-88.28702, 45.30210), (-88.29750, 45.30203), (-88.29729, 45.30567),
            (-88.29729, 45.30569), (-88.29745, 45.30569), (-88.29740, 45.30943), (-88.28685, 45.30955),
    ],
}, {
    "name": "Lake Noquebay County Park", **MARINETTE_PARK,
    "ring": [
            (-87.90467, 45.24321), (-87.90471, 45.24258), (-87.90721, 45.24261), (-87.90764, 45.24529),
            (-87.90665, 45.24556), (-87.90684, 45.24603), (-87.90547, 45.24607), (-87.90514, 45.24611),
            (-87.90457, 45.24634), (-87.90448, 45.24630), (-87.90467, 45.24321),
    ],
}, {
    "name": "Lake Noquebay County Park, west lot", **MARINETTE_PARK,
    "ring": [
            (-87.90823, 45.24458), (-87.90816, 45.24410), (-87.90740, 45.24421), (-87.90727, 45.24329),
            (-87.90809, 45.24331), (-87.90799, 45.24264), (-87.90901, 45.24267), (-87.90926, 45.24444),
            (-87.90823, 45.24458),
    ],
}, {
    "name": "Dave's Falls County Park", **MARINETTE_PARK,
    "ring": [
            (-87.99379, 45.49330), (-87.99385, 45.49336), (-87.99279, 45.49532), (-87.99219, 45.49695),
            (-87.98668, 45.49696), (-87.98664, 45.49336), (-87.98690, 45.49330), (-87.99379, 45.49330),
    ],
}, {
    "name": "Dolan Lake County Park", **MARINETTE_PARK,
    "ring": [
            (-88.11340, 45.51351), (-88.11310, 45.51183), (-88.11839, 45.51201), (-88.11890, 45.51391),
            (-88.11853, 45.51393), (-88.11344, 45.51374), (-88.11340, 45.51351),
    ],
}, {
    "name": "Long Slide Falls County Park", **MARINETTE_PARK,
    "ring": [
            (-87.93092, 45.68644), (-87.93097, 45.68271), (-87.93621, 45.68287), (-87.93610, 45.68662),
            (-87.93092, 45.68644),
    ],
}, {
    "name": "Camp Bird Youth Center", **MARINETTE_PARK,
    "rest": "Firearms and bows prohibited; entry by written permit only (Marinette County Code 16.08)",
    "source": "https://www.marinettecountywi.gov/i_marinette/d/Administration/ordinances/chapter_16_-_4.17.18.pdf", "map_date": "2018-04-17",
    "ring": [
            (-88.27249, 45.27372), (-88.26732, 45.27364), (-88.25724, 45.27340), (-88.25726, 45.27223),
            (-88.25719, 45.27150), (-88.25709, 45.27123), (-88.25694, 45.27098), (-88.25671, 45.27074),
            (-88.25530, 45.26971), (-88.25714, 45.26976), (-88.25720, 45.26244), (-88.26759, 45.26264),
            (-88.26749, 45.26631), (-88.27266, 45.26639), (-88.27249, 45.27372),
    ],
}], "085": [{
    "name": "Almon County Park", **ONEIDA_PARK,
    "source": "https://www.oneidacountywi.gov/wp-content/uploads/Almon-Park-Brochure-1.pdf", "map_date": "2021-04-01",
    "ring": [
            (-89.41874, 45.59240), (-89.41897, 45.58508), (-89.40841, 45.58509), (-89.40818, 45.59238),
            (-89.41874, 45.59240),
    ],
}, {
    "name": "Perch Lake County Park", **ONEIDA_PARK,
    "source": "https://www.oneidacountywi.gov/wp-content/uploads/perch_lake_map.pdf", "map_date": "2012-01-01",
    "ring": [
            (-89.57418, 45.63432), (-89.57403, 45.63438), (-89.57357, 45.63420), (-89.57318, 45.63384),
            (-89.57297, 45.63337), (-89.57285, 45.63321), (-89.57244, 45.63313), (-89.57218, 45.63294),
            (-89.57169, 45.63282), (-89.57169, 45.63128), (-89.57409, 45.63128), (-89.57396, 45.63208),
            (-89.57418, 45.63239), (-89.57451, 45.63279), (-89.57477, 45.63282), (-89.57493, 45.63272),
            (-89.57511, 45.63255), (-89.57540, 45.63282), (-89.57525, 45.63302), (-89.57419, 45.63298),
            (-89.57418, 45.63432),
    ],
}, {
    "name": "Enterprise County Forest Campground", **ONEIDA_PARK,
    "rest": "No hunting or trapping (Oneida County Code 14.18)", "page": "https://ecode360.com/33797051",
    "source": "https://www.oneidacountywi.gov/wp-content/uploads/Campground2025.pdf", "map_date": "2025-04-01",
    "ring": [
            (-89.39660, 45.48839), (-89.39695, 45.48839), (-89.39744, 45.48843), (-89.39827, 45.48834),
            (-89.39897, 45.48822), (-89.39925, 45.48820), (-89.39979, 45.48819), (-89.40061, 45.48810),
            (-89.40102, 45.48810), (-89.40091, 45.49027), (-89.39998, 45.49026), (-89.39997, 45.49153),
            (-89.39540, 45.49155), (-89.39543, 45.48896), (-89.39561, 45.48875), (-89.39590, 45.48856),
            (-89.39619, 45.48846), (-89.39660, 45.48839),
    ],
}], "141": [{
    "name": "Dexter County Park",
    "rest": "No hunting or trapping (Wood County Ordinance 600)",
    "page": "https://www.woodcountywi.gov/Departments/Parks/Dexter.aspx",
    "source": "https://www.woodcountywi.gov/Departments/Parks/Doc/Dexter%20Park%20Hunting%20Areas.pdf",
    "map_date": "2019-01-15", "checked": "2026-12-23",
    "ring": [
            (-90.12483, 44.39821), (-90.12483, 44.39864), (-90.12461, 44.39870), (-90.12368, 44.39793),
            (-90.12326, 44.39749), (-90.12244, 44.39691), (-90.11927, 44.39422), (-90.11885, 44.39311),
            (-90.11838, 44.39340), (-90.11465, 44.39003), (-90.11357, 44.38884), (-90.11292, 44.38784),
            (-90.11262, 44.38729), (-90.11298, 44.38719), (-90.11229, 44.38666), (-90.11197, 44.38559),
            (-90.11180, 44.38459), (-90.11180, 44.38429), (-90.11241, 44.38375), (-90.11175, 44.38375),
            (-90.11159, 44.38155), (-90.11259, 44.38118), (-90.11236, 44.38086), (-90.11172, 44.38110),
            (-90.11153, 44.38103), (-90.11150, 44.38069), (-90.11222, 44.38040), (-90.11144, 44.37919),
            (-90.11144, 44.37837), (-90.11300, 44.37776), (-90.11517, 44.37792), (-90.12115, 44.37853),
            (-90.12230, 44.37853), (-90.12905, 44.37921), (-90.12996, 44.37998), (-90.13004, 44.40165),
            (-90.12982, 44.40171), (-90.12871, 44.40082), (-90.12841, 44.40070), (-90.12756, 44.40014),
            (-90.12711, 44.39958), (-90.12658, 44.39922), (-90.12626, 44.39881), (-90.12596, 44.39860),
            (-90.12562, 44.39822), (-90.12483, 44.39821),
    ],
}], "017": [{
    "name": "Kemper's Woods",
    "rest": "Firearm discharge prohibited; hunting limited to turkey and deer on set dates (Chippewa County)",
    "page": "https://www.chippewacountywi.gov/648", "source": "https://www.chippewacountywi.gov/DocumentCenter/View/696",
    "map_date": "2026-12-23", "checked": "2026-12-23",
    "ring": [
            (-91.36034, 44.91528), (-91.35778, 44.91529), (-91.35787, 44.91174), (-91.35274, 44.91171),
            (-91.35283, 44.90807), (-91.36046, 44.90810), (-91.36034, 44.91528),
    ],
}], "019": [{
    "name": "Rock Dam County Park",
    "rest": "Part of this area is closed: no hunting or trapping within the park and campground (Clark County Code 28-81)",
    "page": "https://www.clarkcountywi.gov/_files/ugd/fc6b42_2d555345d6b94e4fbe5715dcabc2e3cf.pdf", "checked": "2026-12-23",
    "source": "https://www.clarkcountywi.gov/_files/ugd/a9bd51_094fcf57beed40c9b1a38d2d10f41153.pdf",
    "map_date": "2019-01-01",
    "ring": [
            (-90.85505, 44.73506), (-90.85505, 44.73365), (-90.85331, 44.73344), (-90.85265, 44.73329),
            (-90.85135, 44.73278), (-90.84898, 44.73173), (-90.84810, 44.73249), (-90.84797, 44.73266),
            (-90.84797, 44.73249), (-90.84790, 44.73256), (-90.84775, 44.73285), (-90.84771, 44.73310),
            (-90.84779, 44.73368), (-90.84882, 44.73360), (-90.84982, 44.73391), (-90.85010, 44.73413),
            (-90.85022, 44.73430), (-90.85024, 44.73463), (-90.85067, 44.73469), (-90.85127, 44.73503),
            (-90.85505, 44.73506),
    ],
}, {
    "name": "Sherwood County Park",
    "rest": "Part of this area is closed: no hunting or trapping within the park and campground (Clark County Code 28-81)",
    "page": "https://www.clarkcountywi.gov/_files/ugd/fc6b42_2d555345d6b94e4fbe5715dcabc2e3cf.pdf", "checked": "2026-12-23",
    "source": "https://www.clarkcountywi.gov/_files/ugd/a9bd51_3f344e15b18246b0b62e3097d841e5bf.pdf",
    "map_date": "2019-01-01",
    "ring": [
            (-90.37612, 44.42770), (-90.36844, 44.42768), (-90.36842, 44.43193), (-90.37609, 44.43195),
            (-90.37612, 44.42770),
    ],
}, {
    "name": "Snyder County Park",
    "rest": "Part of this area is closed: no hunting or trapping within the park and campground (Clark County Code 28-81)",
    "page": "https://www.clarkcountywi.gov/_files/ugd/fc6b42_2d555345d6b94e4fbe5715dcabc2e3cf.pdf", "checked": "2026-12-23",
    "source": "https://www.clarkcountywi.gov/_files/ugd/a9bd51_05b51331217f4e16ade7863f42136c63.pdf",
    "map_date": "2019-01-01",
    "ring": [
            (-90.71853, 44.57642), (-90.71854, 44.57595), (-90.71825, 44.57550), (-90.71826, 44.57533),
            (-90.71899, 44.57456), (-90.71870, 44.57456), (-90.71841, 44.57483), (-90.71731, 44.57483),
            (-90.71731, 44.57590), (-90.71712, 44.57590), (-90.71712, 44.58174), (-90.72090, 44.58170),
            (-90.72090, 44.57987), (-90.72021, 44.57907), (-90.72001, 44.57864), (-90.71974, 44.57887),
            (-90.71966, 44.57888), (-90.71962, 44.57878), (-90.71988, 44.57850), (-90.71982, 44.57836),
            (-90.71954, 44.57828), (-90.71934, 44.57834), (-90.71924, 44.57832), (-90.71920, 44.57827),
            (-90.71941, 44.57814), (-90.71941, 44.57799), (-90.71913, 44.57781), (-90.71901, 44.57766),
            (-90.71872, 44.57672), (-90.71853, 44.57642),
    ],
}, {
    "name": "Winx Flowage", "rest": "No hunting of migratory birds (Clark County Code 28-81)",
    "page": "https://www.clarkcountywi.gov/_files/ugd/fc6b42_2d555345d6b94e4fbe5715dcabc2e3cf.pdf", "checked": "2026-12-23",
    "source": "https://www.clarkcountywi.gov/_files/ugd/fc6b42_2d555345d6b94e4fbe5715dcabc2e3cf.pdf",
    "map_date": "2026-12-23",
    "ring": [
            (-90.69045, 44.55301), (-90.68017, 44.55293), (-90.68022, 44.53832), (-90.69044, 44.53842),
            (-90.69045, 44.55301),
    ],
}], "099": [{
    "name": "Big Falls County Park", "rest": "No hunting or trapping (Price County Code 398-27)",
    "page": "https://ecode360.com/11898473", "checked": "2026-12-23",
    "source": "https://www.co.price.wi.us/DocumentCenter/View/104", "map_date": "2024-09-17",
    "ring": [
            (-90.63405, 45.40352), (-90.63399, 45.40317), (-90.63365, 45.40282), (-90.63260, 45.40210),
            (-90.63227, 45.40195), (-90.63188, 45.40147), (-90.63192, 45.40099), (-90.63285, 45.40052),
            (-90.63311, 45.40069), (-90.63351, 45.40081), (-90.63442, 45.40142), (-90.63492, 45.40223),
            (-90.63502, 45.40227), (-90.63519, 45.40281), (-90.63562, 45.40320), (-90.63629, 45.40341),
            (-90.63708, 45.40341), (-90.63772, 45.40315), (-90.63814, 45.40323), (-90.63868, 45.40392),
            (-90.63912, 45.40436), (-90.63909, 45.40468), (-90.63878, 45.40521), (-90.63880, 45.40556),
            (-90.63966, 45.40672), (-90.64035, 45.40729), (-90.64078, 45.40782), (-90.64084, 45.40798),
            (-90.64071, 45.40804), (-90.64067, 45.40817), (-90.64032, 45.40820), (-90.63975, 45.40776),
            (-90.63967, 45.40766), (-90.63970, 45.40727), (-90.63962, 45.40726), (-90.63939, 45.40704),
            (-90.63939, 45.40699), (-90.63929, 45.40699), (-90.63925, 45.40688), (-90.63910, 45.40686),
            (-90.63906, 45.40676), (-90.63896, 45.40676), (-90.63884, 45.40664), (-90.63855, 45.40664),
            (-90.63851, 45.40675), (-90.63840, 45.40678), (-90.63829, 45.40670), (-90.63768, 45.40672),
            (-90.63767, 45.40665), (-90.63754, 45.40665), (-90.63745, 45.40652), (-90.63652, 45.40594),
            (-90.63530, 45.40558), (-90.63479, 45.40500), (-90.63440, 45.40473), (-90.63472, 45.40445),
            (-90.63472, 45.40438), (-90.63411, 45.40397), (-90.63405, 45.40352),
    ],
}, {
    "name": "Smith Lake County Park",
    "rest": "Part of this area is closed: no hunting or trapping within the park (Price County Code 398-27)",
    "page": "https://ecode360.com/11898473", "checked": "2026-12-23",
    "source": "https://www.co.price.wi.us/DocumentCenter/View/12107", "map_date": "2025-01-01",
    "ring": [
            (-90.50369, 45.90569), (-90.50369, 45.90038), (-90.50098, 45.90038), (-90.50098, 45.90070),
            (-90.50088, 45.90094), (-90.50088, 45.90110), (-90.50071, 45.90124), (-90.50067, 45.90149),
            (-90.50049, 45.90156), (-90.50029, 45.90149), (-90.50013, 45.90159), (-90.49937, 45.90230),
            (-90.49903, 45.90251), (-90.49893, 45.90266), (-90.49895, 45.90281), (-90.49888, 45.90299),
            (-90.49862, 45.90304), (-90.49858, 45.90316), (-90.49846, 45.90307), (-90.49833, 45.90313),
            (-90.49846, 45.90321), (-90.49823, 45.90322), (-90.49801, 45.90344), (-90.49800, 45.90350),
            (-90.49793, 45.90352), (-90.49807, 45.90382), (-90.49793, 45.90416), (-90.49777, 45.90431),
            (-90.49778, 45.90440), (-90.49809, 45.90472), (-90.49820, 45.90496), (-90.49866, 45.90524),
            (-90.49896, 45.90552), (-90.49835, 45.90550), (-90.49811, 45.90559), (-90.49799, 45.90569),
            (-90.50369, 45.90569),
    ],
}], "031": [{
    **DOUGLAS_PARK, "name": "Mooney Dam County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1121", "map_date": "2015-11-24",
    "ring": [
            (-91.57189, 46.26053), (-91.57182, 46.26051), (-91.57160, 46.26042), (-91.57115, 46.25987),
            (-91.57115, 46.25985), (-91.57127, 46.25966), (-91.57128, 46.25943), (-91.57086, 46.25897),
            (-91.57084, 46.25895), (-91.57073, 46.25896), (-91.57047, 46.25882), (-91.57026, 46.25882),
            (-91.57023, 46.25884), (-91.57012, 46.25883), (-91.56940, 46.25886), (-91.56934, 46.25883),
            (-91.56933, 46.25879), (-91.56944, 46.25861), (-91.56941, 46.25857), (-91.56911, 46.25857),
            (-91.56857, 46.25855), (-91.56817, 46.25854), (-91.56767, 46.25865),
            (-91.56762, 46.25862), (-91.56763, 46.25795), (-91.56767, 46.25793), (-91.56775, 46.25793),
            (-91.56827, 46.25796), (-91.56943, 46.25809), (-91.57012, 46.25820), (-91.57048, 46.25832),
            (-91.57088, 46.25852), (-91.57128, 46.25875), (-91.57163, 46.25880), (-91.57205, 46.25880),
            (-91.57233, 46.25882), (-91.57236, 46.25885), (-91.57234, 46.26046), (-91.57229, 46.26049),
            (-91.57189, 46.26053),
    ],
}, {
    **DOUGLAS_PARK, "name": "Gordon Dam County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1120", "map_date": "2015-11-24",
    "ring": [
            (-91.93018, 46.25469), (-91.93012, 46.25468), (-91.93005, 46.25463), (-91.92937, 46.25410),
            (-91.92877, 46.25387), (-91.92774, 46.25380), (-91.92613, 46.25337), (-91.92486, 46.25294),
            (-91.92482, 46.25291), (-91.92483, 46.25190), (-91.92487, 46.25188), (-91.93011, 46.25176),
            (-91.93019, 46.25177), (-91.93023, 46.25180), (-91.93023, 46.25406), (-91.93022, 46.25466),
            (-91.93018, 46.25469),
    ],
}, {
    **DOUGLAS_PARK, "name": "Lucius Woods County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1122", "map_date": "2016-01-05",
    "ring": [
            (-91.81816, 46.35276), (-91.81432, 46.35274), (-91.81427, 46.35271), (-91.81426, 46.35231),
            (-91.81304, 46.35212), (-91.81300, 46.35210), (-91.81299, 46.35206), (-91.81313, 46.35171),
            (-91.81330, 46.35150), (-91.81312, 46.35121), (-91.81301, 46.35114), (-91.81302, 46.35106),
            (-91.81315, 46.35101), (-91.81316, 46.35094), (-91.81301, 46.35071), (-91.81301, 46.35068),
            (-91.81309, 46.35062), (-91.81342, 46.35056), (-91.81377, 46.35045), (-91.81412, 46.35029),
            (-91.81443, 46.35009), (-91.81467, 46.34960), (-91.81457, 46.34929), (-91.81446, 46.34916),
            (-91.81446, 46.34913), (-91.81449, 46.34911), (-91.81984, 46.34915), (-91.81988, 46.34917),
            (-91.81996, 46.35148), (-91.81991, 46.35151), (-91.81976, 46.35152), (-91.81978, 46.35232),
            (-91.81974, 46.35235), (-91.81921, 46.35235), (-91.81916, 46.35238), (-91.81822, 46.35238),
            (-91.81821, 46.35273), (-91.81816, 46.35276),
    ],
}, {
    **DOUGLAS_PARK, "name": "Bass Lake County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1806", "map_date": "2012-04-17",
    "ring": [
            (-91.75715, 46.33837), (-91.75276, 46.33835), (-91.75272, 46.33833), (-91.75276, 46.33749),
            (-91.75246, 46.33666), (-91.75233, 46.33550), (-91.75237, 46.33527), (-91.75246, 46.33507),
            (-91.75264, 46.33482), (-91.75284, 46.33465), (-91.75631, 46.33466), (-91.75635, 46.33468),
            (-91.75641, 46.33478), (-91.75641, 46.33482), (-91.75627, 46.33500), (-91.75572, 46.33612),
            (-91.75555, 46.33673), (-91.75557, 46.33688), (-91.75561, 46.33703), (-91.75570, 46.33718),
            (-91.75579, 46.33730), (-91.75598, 46.33749), (-91.75624, 46.33770), (-91.75659, 46.33796),
            (-91.75685, 46.33812), (-91.75719, 46.33830), (-91.75719, 46.33834), (-91.75715, 46.33837),
    ],
}, {
    **DOUGLAS_PARK, "name": "Long Lake County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1811", "map_date": "2012-04-17",
    "ring": [
            (-91.78316, 46.33202), (-91.78294, 46.33202), (-91.78272, 46.33188), (-91.78259, 46.33184),
            (-91.78242, 46.33181), (-91.78231, 46.33181), (-91.78218, 46.33190), (-91.78214, 46.33190),
            (-91.78210, 46.33188), (-91.78209, 46.33116), (-91.78212, 46.33114), (-91.78480, 46.33114),
            (-91.78484, 46.33116), (-91.78484, 46.33120), (-91.78480, 46.33123), (-91.78316, 46.33202),
    ],
}, {
    **DOUGLAS_PARK, "name": "Minnesuing County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1810", "map_date": "2012-04-17",
    "ring": [
            (-91.73738, 46.48154), (-91.73723, 46.48154), (-91.73718, 46.48150), (-91.73610, 46.47975),
            (-91.73598, 46.47927), (-91.73598, 46.47923), (-91.73604, 46.47919), (-91.73740, 46.47912),
            (-91.73744, 46.47916), (-91.73754, 46.47939), (-91.73776, 46.47966), (-91.73797, 46.47987),
            (-91.73839, 46.48019), (-91.73870, 46.48037), (-91.73870, 46.48039), (-91.73867, 46.48042),
            (-91.73820, 46.48059), (-91.73848, 46.48106), (-91.73862, 46.48145), (-91.73862, 46.48149),
            (-91.73858, 46.48151), (-91.73738, 46.48154),
    ],
}, {
    **DOUGLAS_PARK, "name": "Anna-Gene County Park", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1807", "map_date": "2012-04-17",
    "ring": [
            (-91.98324, 46.46360), (-91.98310, 46.46357), (-91.98112, 46.46291), (-91.98109, 46.46288),
            (-91.98109, 46.46284), (-91.98102, 46.46281), (-91.98098, 46.46278), (-91.98094, 46.46282),
            (-91.98089, 46.46283), (-91.98008, 46.46255), (-91.97998, 46.46215), (-91.98007, 46.46191),
            (-91.98011, 46.46167), (-91.98041, 46.46110), (-91.98035, 46.46100), (-91.98032, 46.46063),
            (-91.98028, 46.46055), (-91.97993, 46.46024), (-91.97973, 46.46019), (-91.97951, 46.46020),
            (-91.97928, 46.46027), (-91.97909, 46.46039), (-91.97903, 46.46038), (-91.97900, 46.46036),
            (-91.97899, 46.46024), (-91.97905, 46.46016), (-91.97923, 46.46004), (-91.97933, 46.46001),
            (-91.97939, 46.45999), (-91.97953, 46.45998), (-91.97965, 46.45993), (-91.97997, 46.45985),
            (-91.98032, 46.45982), (-91.98045, 46.45982), (-91.98066, 46.45977), (-91.98094, 46.45962),
            (-91.98127, 46.45950), (-91.98137, 46.45940), (-91.98158, 46.45927), (-91.98197, 46.45915),
            (-91.98211, 46.45906), (-91.98229, 46.45898), (-91.98257, 46.45893), (-91.98270, 46.45893),
            (-91.98289, 46.45895), (-91.98312, 46.45892), (-91.98343, 46.45892), (-91.98353, 46.45891),
            (-91.98368, 46.45883), (-91.98389, 46.45882), (-91.98406, 46.45886), (-91.98436, 46.45913),
            (-91.98456, 46.45925), (-91.98486, 46.45940), (-91.98531, 46.45955), (-91.98570, 46.45965),
            (-91.98645, 46.46003), (-91.98667, 46.46009), (-91.98731, 46.46039), (-91.98797, 46.46061),
            (-91.98819, 46.46075), (-91.98832, 46.46088), (-91.98834, 46.46093), (-91.98831, 46.46101),
            (-91.98827, 46.46103), (-91.98823, 46.46103), (-91.98793, 46.46092), (-91.98770, 46.46080),
            (-91.98748, 46.46076), (-91.98732, 46.46070), (-91.98711, 46.46066), (-91.98684, 46.46067),
            (-91.98623, 46.46082), (-91.98602, 46.46093), (-91.98593, 46.46100), (-91.98582, 46.46111),
            (-91.98573, 46.46125), (-91.98568, 46.46141), (-91.98564, 46.46144), (-91.98353, 46.46161),
            (-91.98340, 46.46252), (-91.98329, 46.46354), (-91.98328, 46.46358), (-91.98324, 46.46360),
    ],
}, {
    **DOUGLAS_PARK, "name": "Park Creek Pond recreation area", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1808", "map_date": "2012-04-17",
    "ring": [
            (-91.82191, 46.35150), (-91.82056, 46.35150), (-91.82052, 46.35147), (-91.82051, 46.35117),
            (-91.82056, 46.35114), (-91.82108, 46.35113), (-91.82157, 46.35101), (-91.82172, 46.35088),
            (-91.82187, 46.35081), (-91.82221, 46.35067), (-91.82237, 46.35065), (-91.82247, 46.35061),
            (-91.82251, 46.35061), (-91.82256, 46.35064), (-91.82256, 46.35105), (-91.82251, 46.35108),
            (-91.82223, 46.35108), (-91.82221, 46.35147), (-91.82217, 46.35149), (-91.82191, 46.35150),
    ],
}, {
    **DOUGLAS_PARK, "name": "Bird Sanctuary clubhouse and horse area", "source": "https://www.douglascountywi.gov/DocumentCenter/View/1814", "map_date": "2012-04-17",
    "rest": "Part of this area is closed: no hunting or trapping within the clubhouse, kennels, stables and corral areas "
            "(Douglas County Ordinance 7.2)",
    "ring": [
            (-91.83494, 46.29719), (-91.83312, 46.29716), (-91.83286, 46.29694), (-91.83186, 46.29674),
            (-91.83149, 46.29651), (-91.83114, 46.29656), (-91.83110, 46.29685), (-91.83110, 46.29687),
            (-91.83148, 46.29711), (-91.82884, 46.29708), (-91.82916, 46.29628), (-91.82835, 46.29605),
            (-91.82836, 46.29454), (-91.82969, 46.29364), (-91.83049, 46.29333), (-91.83145, 46.29371),
            (-91.83223, 46.29397), (-91.83280, 46.29434), (-91.83329, 46.29499), (-91.83417, 46.29582),
            (-91.83490, 46.29621), (-91.83494, 46.29719),
    ],
}, {
    **DOUGLAS_PARK, "name": "North Flowage boat landing", "rest": DOUGLAS_LANDING, "map_date": "2026-12-23",
    "source": "https://dnrmaps.wi.gov/arcgis2/rest/services/PR_Recreation/PR_Boat_Access_Shore_Fishing_WTM_Ext/MapServer/2",
    "ring": [
            (-91.88500, 46.26482), (-91.88485, 46.26482), (-91.88455, 46.26478), (-91.88437, 46.26474),
            (-91.88433, 46.26467), (-91.88435, 46.26452), (-91.88435, 46.26417), (-91.88433, 46.26397),
            (-91.88432, 46.26382), (-91.88446, 46.26382), (-91.88448, 46.26392), (-91.88475, 46.26392),
            (-91.88483, 46.26398), (-91.88488, 46.26417), (-91.88490, 46.26441), (-91.88496, 46.26461),
            (-91.88500, 46.26476), (-91.88500, 46.26482),
    ],
}, {
    **DOUGLAS_PARK, "name": "Minnesuing boat landing", "rest": DOUGLAS_LANDING, "map_date": "2026-12-23",
    "source": "https://dnrmaps.wi.gov/arcgis2/rest/services/PR_Recreation/PR_Boat_Access_Shore_Fishing_WTM_Ext/MapServer/2",
    "ring": [
            (-91.74763, 46.47935), (-91.74704, 46.47935), (-91.74702, 46.47905), (-91.74691, 46.47891),
            (-91.74670, 46.47870), (-91.74656, 46.47856), (-91.74627, 46.47845), (-91.74622, 46.47838),
            (-91.74633, 46.47836), (-91.74671, 46.47843), (-91.74680, 46.47862), (-91.74704, 46.47884),
            (-91.74717, 46.47893), (-91.74768, 46.47893), (-91.74769, 46.47899), (-91.74763, 46.47902),
            (-91.74763, 46.47935),
    ],
}, {
    **DOUGLAS_PARK, "name": "Wrenshall Grade Recreational Trail", "source": "https://www.douglascountywi.gov/DocumentCenter/View/15272",
    "map_date": "2025-11-06", "rest": DOUGLAS_TRAIL_REST,
    "ring": [
            (-92.29071, 46.59923), (-92.28235, 46.59858), (-92.28182, 46.59859), (-92.28058, 46.59866),
            (-92.27951, 46.59878), (-92.27852, 46.59903), (-92.27828, 46.59911), (-92.27736, 46.59949),
            (-92.27604, 46.60025), (-92.26971, 46.60404), (-92.26961, 46.60423), (-92.26942, 46.60435),
            (-92.25896, 46.61056), (-92.25792, 46.61114), (-92.25709, 46.61156), (-92.25552, 46.61229),
            (-92.25460, 46.61267), (-92.25011, 46.61419), (-92.23474, 46.61888), (-92.22884, 46.62087),
            (-92.21915, 46.62408), (-92.20307, 46.62928), (-92.20101, 46.63002), (-92.19786, 46.63124),
            (-92.19274, 46.63330), (-92.19264, 46.63356), (-92.19239, 46.63361), (-92.19211, 46.63362),
            (-92.19187, 46.63370), (-92.19158, 46.63370), (-92.19141, 46.63386), (-92.19119, 46.63395),
            (-92.18956, 46.63450), (-92.18932, 46.63457), (-92.18902, 46.63456), (-92.18885, 46.63472),
            (-92.18859, 46.63476), (-92.18838, 46.63487), (-92.18791, 46.63501), (-92.18763, 46.63503),
            (-92.18744, 46.63517), (-92.18720, 46.63523), (-92.18580, 46.63571), (-92.18197, 46.63692),
            (-92.18202, 46.63744), (-92.18159, 46.63723), (-92.18102, 46.63724), (-92.18077, 46.63730),
            (-92.17935, 46.63779), (-92.16916, 46.64105), (-92.16888, 46.64105), (-92.16869, 46.64119),
            (-92.16706, 46.64171), (-92.16680, 46.64175), (-92.16651, 46.64175), (-92.16634, 46.64194),
            (-92.15805, 46.64460), (-92.15822, 46.64484), (-92.18046, 46.63771), (-92.18164, 46.63730),
            (-92.18220, 46.63770), (-92.18213, 46.63717), (-92.18974, 46.63474), (-92.19297, 46.63361),
            (-92.19692, 46.63190), (-92.19784, 46.63158), (-92.20144, 46.63018), (-92.20301, 46.62960),
            (-92.21790, 46.62479), (-92.23515, 46.61908), (-92.25004, 46.61451), (-92.25457, 46.61299),
            (-92.25550, 46.61262), (-92.25640, 46.61222), (-92.25774, 46.61157), (-92.25921, 46.61077),
            (-92.27025, 46.60420), (-92.27058, 46.60420), (-92.27080, 46.60410), (-92.27767, 46.60002),
            (-92.27788, 46.59991), (-92.27881, 46.59954), (-92.27981, 46.59929), (-92.28096, 46.59918),
            (-92.28229, 46.59913), (-92.29063, 46.59977), (-92.29071, 46.59923),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Saunders Grade Recreational Trail",
    "ring": [
            (-92.11138, 46.63478), (-92.11201, 46.63337), (-92.11204, 46.63334), (-92.11218, 46.63334),
            (-92.11225, 46.63323), (-92.11493, 46.62725), (-92.11495, 46.62717), (-92.11489, 46.62715),
            (-92.11492, 46.62705), (-92.11497, 46.62698), (-92.11505, 46.62698), (-92.11510, 46.62687),
            (-92.11855, 46.61915), (-92.11857, 46.61906), (-92.11819, 46.61906), (-92.11752, 46.62058),
            (-92.11750, 46.62060), (-92.11738, 46.62058), (-92.11735, 46.62061), (-92.11698, 46.62148),
            (-92.11459, 46.62678), (-92.11457, 46.62685), (-92.11457, 46.62687), (-92.11462, 46.62689),
            (-92.11459, 46.62696), (-92.11455, 46.62704), (-92.11446, 46.62708), (-92.11444, 46.62713),
            (-92.11281, 46.63078), (-92.11283, 46.63082), (-92.11291, 46.63084), (-92.11291, 46.63088),
            (-92.11181, 46.63335), (-92.11164, 46.63336), (-92.11059, 46.63562), (-92.10997, 46.63708),
            (-92.10994, 46.63714), (-92.10997, 46.63718), (-92.11022, 46.63726), (-92.11027, 46.63726),
            (-92.11029, 46.63724), (-92.11095, 46.63569), (-92.11138, 46.63478),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Wild Rivers Recreational Trail",
    "ring": [
            (-91.79602, 46.21315), (-91.79614, 46.21385), (-91.79630, 46.21438), (-91.79651, 46.21491),
            (-91.79677, 46.21540), (-91.79675, 46.21544), (-91.79656, 46.21545), (-91.79656, 46.21552),
            (-91.79639, 46.21569), (-91.79636, 46.21583), (-91.79636, 46.21601), (-91.79649, 46.21657),
            (-91.79675, 46.21711), (-91.79688, 46.21730), (-91.79712, 46.21748), (-91.79742, 46.21762),
            (-91.79772, 46.21772), (-91.79794, 46.21786), (-91.79800, 46.21793), (-91.79814, 46.21823),
            (-91.79828, 46.21845), (-91.79847, 46.21862), (-91.79893, 46.21882), (-91.79909, 46.21919),
            (-91.79915, 46.21924), (-91.79920, 46.21926), (-91.79935, 46.21924), (-91.79927, 46.21874),
            (-91.79924, 46.21868), (-91.79914, 46.21861), (-91.79870, 46.21842), (-91.79862, 46.21834),
            (-91.79847, 46.21813), (-91.79834, 46.21783), (-91.79823, 46.21770), (-91.79799, 46.21754),
            (-91.79758, 46.21739), (-91.79741, 46.21731), (-91.79724, 46.21719), (-91.79709, 46.21701),
            (-91.79699, 46.21678), (-91.79685, 46.21650), (-91.79673, 46.21598), (-91.79674, 46.21578),
            (-91.79691, 46.21560), (-91.79692, 46.21535), (-91.79632, 46.21330), (-91.79622, 46.21282),
            (-91.79626, 46.21227), (-91.79642, 46.21112), (-91.79655, 46.21059), (-91.79677, 46.20991),
            (-91.79683, 46.20980), (-91.79686, 46.20938), (-91.79673, 46.20937), (-91.79665, 46.20941),
            (-91.79649, 46.20968), (-91.79645, 46.21018), (-91.79625, 46.21073), (-91.79602, 46.21177),
            (-91.79599, 46.21225), (-91.79602, 46.21315),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Wild Rivers Recreational Trail",
    "ring": [
            (-91.79991, 46.25650), (-91.79996, 46.25664), (-91.80021, 46.25704), (-91.80027, 46.25722),
            (-91.80023, 46.25735), (-91.80034, 46.25762), (-91.80039, 46.25763), (-91.80044, 46.25759),
            (-91.80065, 46.25732), (-91.80065, 46.25722), (-91.80061, 46.25714), (-91.80053, 46.25691),
            (-91.80013, 46.25625), (-91.80005, 46.25605), (-91.79997, 46.25601), (-91.79991, 46.25602),
            (-91.79984, 46.25620), (-91.79983, 46.25631), (-91.79991, 46.25650),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Wild Rivers Recreational Trail",
    "ring": [
            (-91.79956, 46.26151), (-91.79926, 46.26078), (-91.79942, 46.26074), (-91.79950, 46.26067),
            (-91.79950, 46.26054), (-91.79936, 46.25993), (-91.79961, 46.25987), (-91.79975, 46.25972),
            (-91.79975, 46.25960), (-91.79958, 46.25878), (-91.80028, 46.25776), (-91.80018, 46.25750),
            (-91.80012, 46.25748), (-91.80006, 46.25752), (-91.79929, 46.25861), (-91.79922, 46.25871),
            (-91.79922, 46.25884), (-91.79939, 46.25965), (-91.79906, 46.25972), (-91.79898, 46.25981),
            (-91.79898, 46.25992), (-91.79913, 46.26052), (-91.79894, 46.26054), (-91.79886, 46.26060),
            (-91.79885, 46.26068), (-91.79890, 46.26072), (-91.79984, 46.26273), (-91.79987, 46.26274),
            (-91.79993, 46.26274), (-91.79998, 46.26267), (-91.79992, 46.26227), (-91.79956, 46.26151),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Wild Rivers Recreational Trail",
    "ring": [
            (-91.83351, 46.34115), (-91.83411, 46.34234), (-91.83578, 46.34682), (-91.83634, 46.34803),
            (-91.83620, 46.34835), (-91.83603, 46.34901), (-91.83602, 46.34977), (-91.83592, 46.35033),
            (-91.83585, 46.35057), (-91.83581, 46.35085), (-91.83568, 46.35117), (-91.83542, 46.35213),
            (-91.83529, 46.35251), (-91.83529, 46.35261), (-91.83523, 46.35268), (-91.83500, 46.35345),
            (-91.83504, 46.35368), (-91.83463, 46.35470), (-91.83443, 46.35512), (-91.83435, 46.35592),
            (-91.83348, 46.35774), (-91.83323, 46.35820), (-91.83285, 46.35931), (-91.83246, 46.36024),
            (-91.83153, 46.36228), (-91.83057, 46.36479), (-91.82940, 46.36722), (-91.82905, 46.36827),
            (-91.82864, 46.36880), (-91.82823, 46.36991), (-91.82747, 46.37173), (-91.82635, 46.37461),
            (-91.82513, 46.37734), (-91.82429, 46.37932), (-91.82416, 46.37957), (-91.82419, 46.37967),
            (-91.82423, 46.37969), (-91.82429, 46.37969), (-91.82480, 46.37878), (-91.82503, 46.37834),
            (-91.82519, 46.37793), (-91.82532, 46.37747), (-91.82591, 46.37644), (-91.82619, 46.37583),
            (-91.82626, 46.37538), (-91.82664, 46.37450), (-91.82666, 46.37448), (-91.82677, 46.37448),
            (-91.82679, 46.37445), (-91.82686, 46.37429), (-91.82684, 46.37424), (-91.82678, 46.37424),
            (-91.82679, 46.37418), (-91.82803, 46.37133), (-91.82899, 46.36887), (-91.82922, 46.36859),
            (-91.82959, 46.36774), (-91.82965, 46.36744), (-91.82989, 46.36695), (-91.83048, 46.36537),
            (-91.83113, 46.36412), (-91.83284, 46.36013), (-91.83288, 46.36004), (-91.83294, 46.36000),
            (-91.83303, 46.35978), (-91.83301, 46.35972), (-91.83338, 46.35888), (-91.83358, 46.35827),
            (-91.83402, 46.35740), (-91.83448, 46.35628), (-91.83476, 46.35538), (-91.83479, 46.35515),
            (-91.83491, 46.35493), (-91.83497, 46.35474), (-91.83531, 46.35351), (-91.83529, 46.35320),
            (-91.83546, 46.35281), (-91.83557, 46.35280), (-91.83560, 46.35275), (-91.83559, 46.35267),
            (-91.83542, 46.35266), (-91.83542, 46.35257), (-91.83564, 46.35256), (-91.83566, 46.35254),
            (-91.83565, 46.35251), (-91.83555, 46.35249), (-91.83555, 46.35245), (-91.83572, 46.35184),
            (-91.83592, 46.35118), (-91.83630, 46.35025), (-91.83638, 46.34973), (-91.83639, 46.34902),
            (-91.83655, 46.34842), (-91.83671, 46.34808), (-91.83669, 46.34796), (-91.83659, 46.34769),
            (-91.83616, 46.34682), (-91.83562, 46.34536), (-91.83560, 46.34534), (-91.83552, 46.34535),
            (-91.83484, 46.34331), (-91.83426, 46.34186), (-91.83305, 46.33956), (-91.83271, 46.33919),
            (-91.83259, 46.33890), (-91.83228, 46.33834), (-91.83219, 46.33829), (-91.83207, 46.33829),
            (-91.83199, 46.33833), (-91.83225, 46.33903), (-91.83241, 46.33929), (-91.83288, 46.33988),
            (-91.83351, 46.34115),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Wild Rivers Recreational Trail",
    "ring": [
            (-91.82059, 46.38771), (-91.82062, 46.38744), (-91.82118, 46.38617), (-91.82274, 46.38293),
            (-91.82298, 46.38269), (-91.82354, 46.38149), (-91.82372, 46.38082), (-91.82371, 46.38075),
            (-91.82363, 46.38075), (-91.82355, 46.38079), (-91.82298, 46.38199), (-91.82085, 46.38634),
            (-91.82031, 46.38763), (-91.82024, 46.38783), (-91.82019, 46.38845), (-91.82001, 46.38864),
            (-91.81994, 46.38893), (-91.81995, 46.38901), (-91.82005, 46.38901), (-91.82015, 46.38897),
            (-91.82053, 46.38856), (-91.82057, 46.38835), (-91.82057, 46.38783), (-91.82059, 46.38771),
    ],
}, {
    **DOUGLAS_STATE_TRAIL, "name": "Gandy Dancer Recreational Trail",
    "ring": [
            (-92.18355, 46.54839), (-92.18333, 46.54798), (-92.18306, 46.54768), (-92.18292, 46.54749),
            (-92.18258, 46.54731), (-92.18254, 46.54731), (-92.18251, 46.54751), (-92.18260, 46.54764),
            (-92.18301, 46.54810), (-92.18333, 46.54870), (-92.18338, 46.54871), (-92.18366, 46.54859),
            (-92.18355, 46.54839),
    ],
}], "003": [{
    **APIS_SHUT, "name": "Gull Island",
    "ring": [
            (-90.44579, 46.90573), (-90.44595, 46.90564), (-90.44599, 46.90554), (-90.44589, 46.90546),
            (-90.44575, 46.90547), (-90.44549, 46.90561), (-90.44494, 46.90595), (-90.44431, 46.90622),
            (-90.44398, 46.90633), (-90.44364, 46.90629), (-90.44317, 46.90633), (-90.44284, 46.90642),
            (-90.44256, 46.90643), (-90.44222, 46.90667), (-90.44223, 46.90672), (-90.44226, 46.90686),
            (-90.44249, 46.90702), (-90.44294, 46.90715), (-90.44317, 46.90717), (-90.44339, 46.90707),
            (-90.44357, 46.90695), (-90.44451, 46.90654), (-90.44579, 46.90573),
    ],
}], "007": [{
    **APIS_SHUT, "name": "Eagle Island",
    "ring": [
            (-91.03522, 46.94608), (-91.03502, 46.94602), (-91.03481, 46.94556), (-91.03457, 46.94541),
            (-91.03458, 46.94509), (-91.03477, 46.94490), (-91.03481, 46.94467), (-91.03468, 46.94453),
            (-91.03462, 46.94436), (-91.03426, 46.94412), (-91.03418, 46.94396), (-91.03418, 46.94376),
            (-91.03438, 46.94354), (-91.03439, 46.94338), (-91.03456, 46.94299), (-91.03482, 46.94267),
            (-91.03480, 46.94245), (-91.03488, 46.94227), (-91.03527, 46.94197), (-91.03544, 46.94194),
            (-91.03582, 46.94173), (-91.03625, 46.94134), (-91.03630, 46.94117), (-91.03646, 46.94104),
            (-91.03663, 46.94100), (-91.03713, 46.94100), (-91.03732, 46.94104), (-91.03740, 46.94112),
            (-91.03730, 46.94129), (-91.03731, 46.94147), (-91.03744, 46.94166), (-91.03733, 46.94192),
            (-91.03735, 46.94214), (-91.03748, 46.94226), (-91.03779, 46.94237), (-91.03789, 46.94255),
            (-91.03782, 46.94270), (-91.03790, 46.94278), (-91.03785, 46.94298), (-91.03769, 46.94310),
            (-91.03765, 46.94329), (-91.03737, 46.94362), (-91.03744, 46.94390), (-91.03716, 46.94441),
            (-91.03714, 46.94458), (-91.03723, 46.94467), (-91.03723, 46.94475), (-91.03712, 46.94494),
            (-91.03675, 46.94528), (-91.03658, 46.94557), (-91.03639, 46.94572), (-91.03613, 46.94577),
            (-91.03586, 46.94599), (-91.03553, 46.94595), (-91.03522, 46.94608),
    ],
}]}


TRUST_DAYS = 396   # 13 months: the owners' pages are read again every August
# The SHA-256 of data/closed-trust.json (line endings as LF: Windows checks it out with CRLF). pages.yml starts a map build for a change to this
# file, not to that one, so an edit of the list must change this line too: trust_places() refuses the list otherwise, and check.py fails.
TRUST_SHA = "88169ae057a0b424e9ca41cfc3fda57b70aa25086d1661a5f67d257df6b5af86"


def trust_places():
    """data/closed-trust.json's places, only while the file is the one TRUST_SHA names."""
    b = (ROOT / "data" / "closed-trust.json").read_bytes().replace(b"\r\n", b"\n")
    got = hashlib.sha256(b).hexdigest()
    if got != TRUST_SHA:
        raise Fail(f"data/closed-trust.json was changed but TRUST_SHA in tools/map_data.py wasn't: set TRUST_SHA to {got} in the same "
                   "commit (that also starts the map build that shows the change)")
    return json.loads(b.decode("utf-8"))["places"]


def trust_closed(fips, today=None):
    """LA3a: data/closed-trust.json's places in this county: land trust land its owner closes to hunting (whole places only).
    page, source and dates are for the yearly recheck; only the name, the text and the shape go into the tiles (no link: the
    owner's page is never offered from a closed place)."""
    mine = [h for h in trust_places() if h["fips"] == fips]
    good = [h for h in mine if ((today or dt.date.today()) - dt.date.fromisoformat(h["checked"])).days <= TRUST_DAYS]
    if len(good) < len(mine):
        print(f"::warning::map data: {len(mine) - len(good)} land trust place(s) in closed-trust.json not read for {TRUST_DAYS} days, left "
              "out (that land reads as private): read the owners' pages again")
    return good


def with_hand_closed(layers, fips, work, today=None):
    """`layers` with the county's HAND_CLOSED areas and land trust places (trust_closed) added to `closed`, in a new file: the
    cached DNR copy stays as read."""
    mine = [({"name": h["name"], "rest": h["rest"], "url": h["page"]}, [[[list(p) for p in h["ring"]]]]) for h in HAND_CLOSED.get(fips, ())]
    mine += [({"name": h["name"], "rest": h["rest"]}, h["polys"]) for h in trust_closed(fips, today)]
    if not mine:
        return layers
    old = layers["closed"].read_text(encoding="utf-8") if "closed" in layers else ""
    dst = work / "closed-hand.geojson"
    dst.write_text(old + "".join(json.dumps(feature("closed", props, {"type": "Polygon", "coordinates": polys[0]} if len(polys) == 1
                                                    else {"type": "MultiPolygon", "coordinates": polys}),
                                            separators=(",", ":")) + "\n" for props, polys in mine), encoding="utf-8")
    print(f"closed areas listed by hand: {len(mine)}")
    return {**layers, "closed": dst}


def county_rings(name, path=None):
    """Pure (reads data/wi-counties.json): the county's outline rings as closed [(lon, lat), ...] lists (~100 m
    simplified). Raises Fail if the county is missing."""
    d = json.loads((path or ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))
    c = next((c for c in d["counties"] if c[0].lower() == name.lower()), None)
    if not c:
        raise Fail("county outline not found in data/wi-counties.json")
    return _rings_of(c, _arcs(d))


def islet_rings(fips, path=None):
    """Pure (reads data/map-counties.json, "islets"; ISL1): one closed ring per box around the small islands the county
    outline lacks (the Census file has no such islands), for the county cut; the land map has the same boxes (ISLETS). Never an outline or an area.
    A box lies past every outline (check_isl1), so clip_sql's shapes don't overlap. Raises Fail on a malformed box."""
    out = []
    for i in json.loads((path or COUNTY_LIST).read_text(encoding="utf-8")).get("islets") or []:
        b = i.get("box")
        if not (isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) and round(v, 3) == v for v in b)
                and 0 < b[2] - b[0] <= ISLET_MAX and 0 < b[3] - b[1] <= ISLET_MAX):
            raise Fail("data/map-counties.json: an islet's box must be a small [west, south, east, north] in thousandths")
        if i.get("fips") == fips:
            w, s, e, n = b
            out.append([(w, s), (e, s), (e, n), (w, n), (w, s)])
    return out


def neighbor_rings(name, pad=CLIP_PAD, path=None):
    """Pure: [rings, ...] of every other county whose outline box comes within pad of this county's box (the counties a
    padded clip could reach). Shared borders are the same arcs in data/wi-counties.json, so neighbors' lines match exactly."""
    d = json.loads((path or ROOT / "data" / "wi-counties.json").read_text(encoding="utf-8"))
    arcs = _arcs(d)
    box = lambda rs: (min(x for r in rs for x, _ in r), min(y for r in rs for _, y in r),
                      max(x for r in rs for x, _ in r), max(y for r in rs for _, y in r))
    me = county_rings(name, path)
    x0, y0, x1, y1 = box(me)
    out = []
    for c in d["counties"]:
        if c[0].lower() == name.lower():
            continue
        rs = _rings_of(c, arcs)
        a0, b0, a1, b1 = box(rs)
        if a0 <= x1 + pad and a1 >= x0 - pad and b0 <= y1 + pad and b1 >= y0 - pad:
            out.append(rs)
    return out


def county_bbox(name, path=None):
    """Pure: the county's outline box grown by ~3 km (BBOX_PAD), rounded outward to 4 decimals (lon/lat, WGS84)."""
    rs = county_rings(name, path)
    xs, ys = [x for r in rs for x, _ in r], [y for r in rs for _, y in r]
    f = lambda v, up: (math.ceil if up else math.floor)(v * 1e4) / 1e4
    return (f(min(xs) - BBOX_PAD[0], False), f(min(ys) - BBOX_PAD[1], False), f(max(xs) + BBOX_PAD[0], True),
            f(max(ys) + BBOX_PAD[1], True))


def load_counties(path=None, outlines=None):
    """Pure (reads data/map-counties.json): ({fips: {fips, name, bbox}}, build [fips], names [fips]). Fails on a malformed
    list: FIPS not 3 digits or repeated, a name without an outline, a build / names FIPS that isn't listed, no build."""
    d = json.loads((path or COUNTY_LIST).read_text(encoding="utf-8"))
    cos = {}
    for c in d.get("counties") or []:
        fips, name = str(c.get("fips", "")), str(c.get("name", "")).strip()
        if not re.fullmatch(r"\d{3}", fips) or not name or fips in cos:
            raise Fail("data/map-counties.json: a county needs a unique 3-digit FIPS and a name")
        bb = c.get("bbox")
        if bb is not None and not (isinstance(bb, list) and len(bb) == 4 and bb[0] < bb[2] and bb[1] < bb[3]):
            raise Fail("data/map-counties.json: a bbox must be [west, south, east, north]")
        cos[fips] = {"fips": fips, "name": name, "bbox": tuple(bb) if bb else county_bbox(name, outlines)}
    build, names = d.get("build"), d.get("names")
    if not isinstance(build, list) or not build or len(set(build)) != len(build) or any(f not in cos for f in build) \
            or not isinstance(names, list) or any(f not in cos for f in names):
        raise Fail("data/map-counties.json: build (at least one) and names must list FIPS codes from counties")
    return cos, list(build), list(names)


def county_km2(rings):
    """Pure: the area in km2 of a county's outline rings (each ring's shoelace area in local metres, summed: islands add;
    Wisconsin's county outlines have no holes)."""
    tot = 0.0
    for r in rings:
        ys = [y for _, y in r]
        kx, ky = 111.32 * math.cos(math.radians((min(ys) + max(ys)) / 2)), 110.54
        tot += abs(sum(x0 * kx * y1 * ky - x1 * kx * y0 * ky for (x0, y0), (x1, y1) in zip(r, r[1:]))) / 2
    return tot


def ids_minimums(path=None, outlines=None):
    """The ids file minimum per county (NA7a / NA7af): the larger of its PARCEL_PROBES check-tile minimum and
    IDS_PER_KM2 x its outline area for every county in data/map-counties.json; a probe county not listed keeps its probe
    minimum; any other county 1 (ids_ok's default)."""
    cos, _, _ = load_counties(path, outlines)
    out = {f: p[3] for f, p in PARCEL_PROBES.items()}
    for f, c in cos.items():
        out[f] = max(out.get(f, 1), int(IDS_PER_KM2 * county_km2(county_rings(c["name"], outlines))))
    return out


try:   # NA7af: replaces the probe-only minimums above (check.py checks both parts and fails on IDS_MIN_ERR)
    IDS_MIN, IDS_MIN_ERR = ids_minimums(), ""
except Exception as e:   # a malformed county list / outline: never stop an import; main() refuses to build (IDS_MIN_ERR)
    IDS_MIN_ERR = str(e) if isinstance(e, Fail) else type(e).__name__   # our own Fail text, else the type only


def county_wkt(rings):
    """Pure: the rings as a WKT MULTIPOLYGON, every ring its own polygon (a hole would be filled in: over-inclusive,
    the safe side for clipping)."""
    return "MULTIPOLYGON(" + ",".join("((" + ",".join(f"{x:.3f} {y:.3f}" for x, y in r) + "))" for r in rings) + ")"


def clip_sql(rings, others, table):
    """Pure: the SQLite-dialect query that cuts each feature (gid) to the county. With no neighbor rings: the county grown
    by CLIP_PAD (mb13). With neighbors (shared-arc clipping, mbC1): county + (county grown by CLIP_PAD - every neighbor),
    so the pad only reaches past the outer state edge (lake, rivers, state lines) and two neighbors' pieces meet on the
    identical shared arc with no gap and no overlap. The cut shape comes back as GeoJSON text (CLIP_PREC decimals; '' when
    the shape doesn't meet the county, CLIP_ERR when it does but GEOS gave no cut (SpatiaLite's ST_Intersects returns
    -1 on an error, which is also true here)), never as a geometry column: OGR's SQLite dialect decides from the FIRST row whether a computed column is a
    geometry, so when a layer's first feature lay outside the county (NULL) every row came back with no shape and clip()
    tiled each one whole in every county it touches (card CF-DUP2: Price, Sawyer, Washburn, ... land drawn twice)."""
    me = f"GeomFromText('{county_wkt(rings)}')"
    g = f"ST_Buffer({me}, {CLIP_PAD})"
    for o in others:
        g = f"ST_Difference({g}, GeomFromText('{county_wkt(o)}'))"
    if others:
        g = f"ST_Union({me}, {g})"
    c = f"SetSRID({g}, ST_SRID(geometry))"
    return (f"SELECT CASE WHEN ST_Intersects(geometry, {c}) THEN "
            f"COALESCE(AsGeoJSON(ST_Intersection(geometry, {c}), {CLIP_PREC}), '{CLIP_ERR}') ELSE '' END AS gj, "
            f'gid FROM "{table}"')


def mfl_area_src(parcel, work):
    """MFL1: the tax roll's open MFL parcels (cls mfl-open) as an mfla layer source for dissolve(): geometry only, no
    properties (never the parcel ID). Returns (file, parcels written)."""
    dst, n = work / "mfla-raw.geojsonl", 0
    with open(parcel, encoding="utf-8") as src, open(dst, "w", encoding="utf-8") as f:
        for line in src:
            if "mfl-open" not in line:
                continue
            ft = json.loads(line.strip().lstrip("\x1e"))
            if (ft.get("properties") or {}).get("cls") == "mfl-open" and polygons(ft.get("geometry")):
                f.write(json.dumps(feature("mfla", {}, ft["geometry"]), separators=(",", ":")) + "\n")
                n += 1
    return dst, n


def mfl_marks(pts, areas, near_m=MFL_NEAR_M):
    """Pure (MFL1): which open-lands points the map draws. pts: [(lon, lat, key)] (key: the point's tile properties, the
    same for the points of one order); areas: [polygon coordinates] (the mfla pieces). Every point inside a piece belongs
    to that piece's tract; points in no piece are chained with points of the same key within near_m metres. Each tract
    shows one point, the one nearest its middle (a piece's box centre, a chain's mean). Returns [shown] per point."""
    cell, idx, mids = 0.02, {}, []
    for i, poly in enumerate(areas):
        xs, ys = [q[0] for q in poly[0]], [q[1] for q in poly[0]]
        mids.append(((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2))
        for cx in range(math.floor(min(xs) / cell), math.floor(max(xs) / cell) + 1):
            for cy in range(math.floor(min(ys) / cell), math.floor(max(ys) / cell) + 1):
                idx.setdefault((cx, cy), []).append((i, min(xs), min(ys), max(xs), max(ys)))
    group = [None] * len(pts)
    for j, (x, y, _) in enumerate(pts):
        for i, x0, y0, x1, y1 in idx.get((math.floor(x / cell), math.floor(y / cell)), ()):
            if x0 <= x <= x1 and y0 <= y <= y1 and _in_rings(x, y, areas[i]):
                group[j] = ("a", i)
                break
    # points in no piece: union-find on same key + distance
    up = list(range(len(pts)))

    def top(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    g2, grid = near_m / 111320, {}
    for j, (x, y, k) in enumerate(pts):
        if group[j] is None:
            grid.setdefault((math.floor(x / g2), math.floor(y / g2)), []).append(j)
    for (gx, gy), js in grid.items():
        for j in js:
            x, y, k = pts[j]
            c = math.cos(math.radians(y))
            for dx in (-2, -1, 0, 1, 2):
                for dy in (-1, 0, 1):
                    for o in grid.get((gx + dx, gy + dy), ()):
                        if o > j and pts[o][2] == k and math.hypot((pts[o][0] - x) * c, pts[o][1] - y) * 111320 <= near_m:
                            up[top(o)] = top(j)
    members = {}
    for j in range(len(pts)):
        members.setdefault(group[j] or ("o", top(j)), []).append(j)
    shown = [False] * len(pts)
    for g, js in members.items():
        mx, my = mids[g[1]] if g[0] == "a" else (sum(pts[j][0] for j in js) / len(js), sum(pts[j][1] for j in js) / len(js))
        c = math.cos(math.radians(my))
        shown[min(js, key=lambda j: (((pts[j][0] - mx) * c) ** 2 + (pts[j][1] - my) ** 2, j))] = True
    return shown


def mark_mfl(src, area_src, work):
    """MFL1: writes the open-lands points with h=1 on every point the map doesn't draw (mfl_marks). Any problem: the
    points as they were (all drawn, with a warning; counts None). Returns (file to tile, points, points drawn)."""
    feats = []
    try:
        feats = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
        areas = [p for line in (area_src.read_text(encoding="utf-8").splitlines() if area_src else []) if line.strip()
                 for p in polygons(json.loads(line).get("geometry"))]
        pts = []
        for ft in feats:
            g = ft["geometry"]
            c = g["coordinates"] if g["type"] == "Point" else g["coordinates"][0]
            props = {k: v for k, v in (ft.get("properties") or {}).items() if k != "h"}
            pts.append((float(c[0]), float(c[1]), json.dumps(props, sort_keys=True)))
        shown = mfl_marks(pts, areas)
        dst = work / "mfl-marked.geojson"
        with open(dst, "w", encoding="utf-8") as f:
            for ft, s in zip(feats, shown):
                props = {k: v for k, v in (ft.get("properties") or {}).items() if k != "h"}
                if not s:
                    props["h"] = 1
                f.write(json.dumps(feature("mfl", props, ft["geometry"]), separators=(",", ":")) + "\n")
        return dst, len(feats), sum(shown)
    except Exception as e:
        print(f"::warning::map data: couldn't thin the MFL open-lands points ({where(e)}); every point is drawn")
        return src, None, None


def _in_rings(lng, lat, rings):
    c = False
    for P in rings:
        j = len(P) - 1
        for i in range(len(P)):
            (xi, yi), (xj, yj) = P[i], P[j]
            if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                c = not c
            j = i
    return c


def touches(geom, rings):
    """Pure: True if any vertex of the GeoJSON polygon geometry lies inside the county rings (even-odd)."""
    for poly in polygons(geom):
        for ring in poly:
            for pt in ring:
                if _in_rings(pt[0], pt[1], rings):
                    return True
    return False


def make_valid(name, src, work):
    """Repairs the layer's shapes before the clip (CF-DUP): GEOS refuses to intersect an OGC-invalid polygon (rings that
    touch themselves, as ArcGIS allows, or the self-crossings that rounding to 6 decimals leaves in the dissolve's ~1 m
    closing curves), and SpatiaLite then returns no geometry, so the feature couldn't be clipped. ogr2ogr -makevalid
    (GEOS MakeValid) on a gid-only copy, full precision; the polygons of each repaired shape are kept (lines and points a
    repair leaves are dropped; the count of input shapes that come back missing or with no polygon is logged, counts only). Returns the file to
    clip; on any failure, or no polygon left at all, the input as it was (with a warning)."""
    dst = work / f"valid-{name}.geojsonl"
    try:
        run(["ogr2ogr", "-f", "GeoJSONSeq", "-makevalid", "-lco", "COORDINATE_PRECISION=9", str(dst), str(src)])
        out, seen = [], set()
        for line in dst.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            ft = json.loads(line)
            gid = (ft.get("properties") or {}).get("gid")
            if not isinstance(gid, int) or gid in seen:
                raise Fail(f"make valid {name}: unexpected feature in the output")
            seen.add(gid)
            polys = polygons(ft.get("geometry"))
            if polys:
                out.append(json.dumps({"type": "Feature", "properties": {"gid": gid},
                                       "geometry": {"type": "MultiPolygon", "coordinates": polys}}, separators=(",", ":")))
        gids = {json.loads(line)["properties"]["gid"] for line in src.read_text(encoding="utf-8").splitlines() if line.strip()}
        lost = len(gids - {json.loads(x)["properties"]["gid"] for x in out})   # missing, or no polygon in what came back
        if lost:
            print(f"::warning::map data: {lost} {name} shape(s) had no polygon after repair")
        if not out:   # nothing left to clip (an empty GeoJSONSeq file won't open): the shapes as they are
            raise Fail(f"make valid {name}: no polygons left")
        dst.write_text("".join(x + "\n" for x in out), encoding="utf-8")
        return dst
    except Exception as e:
        dst.unlink(missing_ok=True)
        print(f"::warning::map data: couldn't repair the {name} shapes before the clip ({where(e)}); clipping them as they are")
        return src


def keep_point(pt, rings, others):
    """Pure: does a point feature belong to this county (shared-arc clipping for points, e.g. the MFL open-lands points)?
    Inside the county: yes. Inside a neighbor: no (the neighbor's build has it). Outside every county (in a lake or
    across the state line): yes if within CLIP_PAD of the county's outline."""
    x, y = pt[0], pt[1]
    if _in_rings(x, y, rings):
        return True
    if any(_in_rings(x, y, o) for o in others):
        return False
    d2 = float("inf")
    for r in rings:
        for i in range(len(r) - 1):
            (ax, ay), (bx, by) = r[i], r[i + 1]
            dx, dy = bx - ax, by - ay
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
            d2 = min(d2, (ax + t * dx - x) ** 2 + (ay + t * dy - y) ** 2)
    return d2 ** 0.5 <= CLIP_PAD


def clip(name, src, work, rings, others=()):
    """Clips one layer to the county (clip_sql: shared-arc clipping with the neighbors' rings, CLIP_PAD only past the
    state edge) with ogr2ogr (SQLite dialect + SpatiaLite). Like dissolve(), the properties never go through GDAL (each
    feature gets a number). Points are kept or dropped whole by keep_point (no GDAL). Polygon pieces left with no area are
    dropped, unless a vertex of the original lies inside the county (GEOS gave up on a bad shape). The shapes are
    repaired first (make_valid, CF-DUP) and the cut shapes are read back as GeoJSON text (clip_sql, CF-DUP2), so that's
    rare. Such a shape is kept whole in every county it touches: each
    county fetches and merges its own pieces, so a neighbor may have clipped a valid copy, and dropping it here could
    lose the land with no alert; a double fill is the lesser fault (the page's mergeMVT keeps identical features once).
    Any GDAL failure keeps the layer unclipped (with a warning). Returns (file to tile, features in, features out)."""
    feats = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not feats:
        return src, 0, 0
    dst = work / f"{name}-clipped.geojson"
    pts = [(ft.get("geometry") or {}).get("type") in ("Point", "MultiPoint") for ft in feats]
    cut = {}
    if not all(pts):
        tmp_in, tmp_out = work / f"clip-{name}-in.geojsonl", work / f"clip-{name}-out.geojsonl"
        with open(tmp_in, "w", encoding="utf-8") as f:
            for gid, ft in enumerate(feats):
                if not pts[gid]:
                    f.write(json.dumps({"type": "Feature", "properties": {"gid": gid}, "geometry": ft.get("geometry")},
                                       separators=(",", ":")) + "\n")
        fixed = tmp_in
        try:
            fixed = make_valid(name, tmp_in, work)
            run(["ogr2ogr", "-f", "GeoJSONSeq", "-dialect", "SQLite", "-sql", clip_sql(rings, others, fixed.stem),
                 str(tmp_out), str(fixed)])
            for line in tmp_out.read_text(encoding="utf-8").splitlines():
                line = line.strip().lstrip("\x1e")
                if line:
                    props = json.loads(line).get("properties") or {}
                    gid, gj = props.get("gid"), props.get("gj")
                    if not isinstance(gid, int) or not 0 <= gid < len(feats) or gid in cut or pts[gid] \
                            or not isinstance(gj, (str, dict)):
                        raise Fail(f"clip {name}: unexpected feature in the clipped output")
                    cut[gid] = CLIP_ERR if gj == CLIP_ERR else polygons(json.loads(gj)) if gj and isinstance(gj, str)                         else polygons(gj) if gj else None
            # completeness (CF-DUP2): every shape sent to GDAL comes back exactly once, else the layer goes unclipped
            sent = {json.loads(x)["properties"]["gid"] for x in fixed.read_text(encoding="utf-8").splitlines() if x.strip()}
            if set(cut) != sent:
                raise Fail(f"clip {name}: GDAL didn't return every shape")
        except Exception as e:
            print(f"::warning::map data: couldn't clip the {name} layer to the county ({where(e)}); tiling it unclipped")
            return src, len(feats), len(feats)
        finally:
            for t in {tmp_in, fixed, tmp_out}:
                t.unlink(missing_ok=True)
    n_out, kept = 0, 0
    with open(dst, "w", encoding="utf-8") as f:
        for gid, ft in enumerate(feats):
            g0 = ft.get("geometry") or {}
            if pts[gid]:
                coords = [g0["coordinates"]] if g0["type"] == "Point" else g0["coordinates"]
                coords = [c for c in coords if keep_point(c, rings, others)]
                if not coords:
                    continue
                g = {"type": "Point", "coordinates": coords[0]} if len(coords) == 1 else {"type": "MultiPoint", "coordinates": coords}
            else:
                polys = cut.get(gid)
                # kept whole: GEOS gave no cut (CLIP_ERR), the shape was lost in the repair (no row), or GDAL said it
                # doesn't meet the county ('') although a vertex lies inside. A cut with no polygon (a shared edge) is dropped.
                if polys == CLIP_ERR or (polys is None and touches(g0, rings)):
                    kept += 1
                    polys = polygons(g0)
                if not polys:
                    continue
                g = {"type": "MultiPolygon", "coordinates": polys} if len(polys) > 1 else {"type": "Polygon", "coordinates": polys[0]}
            f.write(json.dumps(feature(name, ft.get("properties") or {}, g), separators=(",", ":")) + "\n")
            n_out += 1
    if kept:
        print(f"::warning::map data: {kept} {name} feature(s) couldn't be clipped; tiled whole")
    return dst, len(feats), n_out


# ---------- Land fill trimmed to the tax map (card PL4g) ----------
# QA Dec 7 (Eau Claire West Central Region HQ at 44.7953,-91.5234, Rhinelander Station): a few DNR facility polygons are
# digitized 30-45 m off the county parcel map (the DNR's own data), so the green fill and the tap highlight (hl-dnr draws
# the same 'dnr' features) covered private parcels and roads. PL4a only changed the tap card's words. Now, after the county
# clip, every owned DNR unit and every county forest unit loses the tax parcels the page's PL4a dnrVerdict calls non-public
# (trim_parcel: phKind 'tax' and a class not in the page's PUBLIC_LBL: private, no class, MFL open or closed, exempt,
# unknown words, railroads, private roads). Kept: public classes, road / water / public-word placeholders, gap-like and
# no-FIPS IDs, and anything with no parcel at all (lakes, rivers, the state-edge pad). Easements and leases (TRANS_TYPE
# 2, 5, 7, 9: the page's DNR_NOTOWN) sit on private land by design and are never trimmed. Large DNR properties fit the
# parcels within a metre or two, so they lose only slivers along their edges. Removal-free: the class and the parcel ID's
# kind decide, never a name or the removal list. Any failure keeps the layer (or the unit) as the DNR drew it, with a
# counts-only warning; the county never fails over it.
TRIM = ("dnr", "cfl")
TRIM_NOTOWN = ("2", "5", "7", "9")              # the page's DNR_NOTOWN
TRIM_PUBLIC = ("state", "county", "fed", "cfl")  # the page's PUBLIC_LBL
TRIM_CELL = 0.02          # degrees: the unit-piece box index cell
TRIM_UNIT_MAX = 60000     # candidate parcels per unit at most (more: that unit is left as drawn this build, counted)
TRIM_MAX = 400000         # candidate parcel rows per layer at most (the units with the most go first, counted)
TRIM_SECS = 300           # each GDAL run's time limit (repair, cut): 4 trim runs + 2 self-test runs = ~30 min at worst per county
TRIM_MIN_M2 = 1.0         # a unit that loses less than this keeps its own shape (rounding only)
# Shares below are of a unit's parcel-covered area (cov: the unit under any land parcel), not its whole area, so water and
# parcel gaps don't dilute them (PR 138 review). TRIM_BIG: "lost over N%", reported to the DNR by map-data (warned).
TRIM_BIG = {"dnr": 0.25, "cfl": 0.10}
# Per-unit cap: a unit that would lose more than this share keeps its shape (capped, warned, with the area it would lose),
# so a class problem shows in the log instead of erasing land. DNR 50%: the offset facilities lose ~30% (Eau Claire HQ:
# 71 of 239 QA grid points on private / exempt parcels), so 25% would leave exactly them as drawn. County forest 25%.
TRIM_CAP = {"dnr": 0.5, "cfl": 0.25}
# Layer guard, per county and layer: the whole layer stays as drawn (held, warned) when the would-be loss (trimmed plus
# capped, PL4k: by area, not a count of capped units; Burnett, Polk and Washburn were held by 6-9 capped lake islands and
# boat landings) is over this share of the sent units' cov and over TRIM_LAYER_MIN_M2 (5 ha: a county whose only DNR
# unit is an offset facility still trims), or no public-class parcel lies under any sent unit (a county-wide class gap,
# e.g. a forest coded open MFL as in Adams). Map-data's class check (Dec 7): real county forests are 0-3.3% non-agreeing.
TRIM_LAYER_SHARE = {"dnr": 0.25, "cfl": 0.10}
TRIM_LAYER_MIN_M2 = 50000
# Layers held by county FIPS whatever the guard says (PL4k), logged "held (listed)", counts only. Dane: its tax roll leaves
# state-owned DNR land with a blank AUXCLASS, so partial units (Lower Mud Lake, Upper Waubesa) would lose real public land
# and the guard's no-public test can't see a partial gap. Revisit after V13 (June 2027) or a Dane LIO fix.
TRIM_HOLD = {"dnr": {"025"}}
# State trails (PL4k): rail corridors sit inside neighbouring tax parcels or as blank-class strips on many rolls, and
# trimming cut 13 trails into dashes (27-53% lost). An owned DNR unit managed by Parks (ADMIN_CODE PR) named "... State
# Trail" is left as drawn (counted in "trails"); every such name on the live layer is PR (Dec 7). Not skipped: SIATA and
# "State Ice Age Trail Area" units (land blocks open to hunting, not rail strips) and North Country Trail Areas.
# TRIM_TRAIL_LIKE: owned units named with TRAIL but not a "Trail Area" or SIATA block or the National Scenic Trail; if a county has some and none is
# skipped as a state trail (ADMIN_CODE or the names changed), trim_land warns (counts only).
TRIM_TRAIL = re.compile(r"\bSTATE\s+TRAIL\b", re.I)
TRIM_TRAIL_LIKE = re.compile(r"(?<!SCENIC )\bTRAIL\b(?!\s+AREA\b)", re.I)   # not the National Scenic Trail
# Single DNR properties left as drawn (PL4o), by county FIPS and the DNR's whole property name, counted in "named".
# Waukesha's Ottawa SIATA: its 11.3 ha northern block (43.0010,-88.4406) is one tax parcel the roll shows as state-owned
# (286 of 289 grid points) but leaves without an AUXCLASS, so the trim cut it off the map; not a DNR offset (map-data,
# Dec 7). Its other owned pieces keep ~0.6 ha of untrimmed edge slivers. Not TRIM_EXEMPT_STATE (the parcel is blank, not
# X4) and not TRIM_HOLD (that would undo ~57 ha of correct trims in the county). A listed name the county's layer no
# longer has is warned (counts only). Revisit after V13 (June 2027) or once the county codes the parcel.
TRIM_NAMED = {"dnr": {"133": ("OTTAWA SIATA",)}}
# Exempt (X4) kept under owned DNR land only in these counties (PL4k, map-data's sample Dec 7: they code state DNR land X4;
# 121 of 146 Polk cut points, Pepin 26/27, Wood 28/30, Manitowoc 58/58, Pierce 46/51, St. Croix 9/9 on state-agency
# parcels; Marathon: Mead WA; Outagamie: Heath Van Handel 16/16; Racine 9/12). Known trade-off: in these counties
# non-state X4 under a DNR polygon stays green too (~17% of Polk's X4 cut points), with the page's cautious card. Elsewhere X4 is a church, school, town park or cemetery as often as not (TL2), so it is cut.
# Only a real tax parcel (not a placeholder: a RAILROAD or PRIVATE ISLAND coded X4 is still cut) whose STATEID starts with
# a listed FIPS. The page's DNR_EXEMPT_STATE is the same list (check.py).
TRIM_EXEMPT_STATE = {"dnr": {"073", "095", "091", "141", "071", "093", "109", "087", "101"}}
# A layer with more than TRIM_GAP_CAPPED capped units that are also over TRIM_GAP_SHARE of the units with an answer gets a
# counts-only "possible partial class gap" warning (not held). Burnett, Polk and Washburn have 6-9 capped islands and
# landings out of ~30-45 answered units, their normal baseline (a 1.5-4.5% would-be loss): quiet.
TRIM_GAP_CAPPED = 5
TRIM_GAP_SHARE = 1 / 3
TRIM_ERR, TRIM_EMPTY, TRIM_NONE = "ERR", "EMPTY", "NONE"   # trim_sql's gj when it has no shape to give
TRIM_CUT, TRIM_KEEP, TRIM_PUB = 1, 2, 3   # trim_land's row kinds r (0 = the unit)
TRIM_STATS = ("units", "area", "cov", "trimmed", "big", "m2", "capped", "cap_m2", "skipped", "held", "held_m2", "held_units",
              "failed", "trails", "listed", "listed_m2", "listed_units", "gaps", "trailmiss", "named", "namedmiss")
_PID_PH = re.compile(r"\d{3}\s*([A-Z][A-Z .&/'’-]*)", re.I)   # the page's pidKind / phKind placeholder test
_PID_RAIL = re.compile(r"\bRAIL|\bRR\b")
_PID_ROW = re.compile(r"\bR\.?O\.?W\b|RIGHT[ -]?OF[ -]?WAY|\bROAD|\bHWY|HIGHWAY|\bSTREET")
_PID_WATER = re.compile(r"WATER|HYDRO|LAKE|RIVER|\b(?:CREEKS?|SPRINGS?|FLOWAGES?|PONDS?|CHANNELS?|BOGS?)\b")
_PID_PUB = re.compile(r"\bSTATE\b|\bPUBLIC\b|\bNWR\b|\bDNR\b|\bCOUNTY\b|\bFEDERAL\b|\bNATIONAL\b")
_PID_GAP = re.compile(r"\bGAPS?\b|\bISLANDS?\b|\bMARSH(?:ES)?\b|\bLEVEES?\b")


def pid_kind(pid):
    """Pure: the page's pidKind ('nocode', 'rail', 'row', 'water', 'pub' or ''); check.py compares the two in Node."""
    if no_fips(pid):
        return "nocode"
    m = _PID_PH.fullmatch(str(pid or "").strip())
    if not m:
        return ""
    t = m.group(1).upper()
    return ("" if PRIVATE_PID.search(t) else "rail" if _PID_RAIL.search(t) else "row" if _PID_ROW.search(t)
            else "water" if _PID_WATER.search(t) else "pub" if _PID_PUB.search(t) else "")


def ph_kind(pid):
    """Pure: the page's phKind ('tax', 'pub', 'row', 'water' or 'gap')."""
    k = pid_kind(pid)
    if k == "nocode":
        return "gap"
    if k in ("row", "water", "pub"):
        return k
    if k == "rail":
        return "tax"
    s = str("" if pid is None else pid).strip()
    words = re.sub(r"^\d{3}\s*", "", s).upper()
    if PRIVATE_PID.search(words):   # PL4d: a private placeholder is a tax parcel, gap word or not ("PRIVATE ISLAND")
        return "tax"
    return "gap" if _PID_PH.fullmatch(s) and _PID_GAP.search(words) else "tax"


def trim_parcel(pid, cls, layer="dnr"):
    """Pure (PL4g): is this tax parcel cut out of the DNR / county forest fill? The parcels the page's dnrVerdict counts
    as non-public ('np'): a tax-parcel kind with a class outside PUBLIC_LBL, or (phCls, PL4d) a public-word placeholder
    ('pub') with a class of its own (not blank) outside PUBLIC_LBL; a blank-class 'pub' placeholder counts as public.
    Under county forest (layer "cfl") open MFL (W5 / W7) is kept too: map-data's class check (Dec 7) found real county
    forest parcels W4 / X3 almost everywhere, except Adams, whose stale roll codes ~80% of its forest as open MFL; blank,
    exempt (X4, rare there) and closed MFL are cut. Under owned DNR land exempt (X4) is kept only on a real tax parcel in
    a TRIM_EXEMPT_STATE county (exempt_state, PL4k; the page's dnrVerdict gives it the cautious 'exempt' line)."""
    k = ph_kind(pid)
    np = k == "tax" or (k == "pub" and cls is not None and str(cls).strip() != "")
    return (np and cls not in TRIM_PUBLIC and not (cls == "mfl-open" and layer == "cfl")
            and not (cls == "exempt" and exempt_state(pid, layer)))


def exempt_state(pid, layer):
    """Pure (PL4k): an exempt parcel kept under this layer: a real tax parcel (three FIPS digits then a digit or '-', never
    a FIPS + letters placeholder such as RAILROAD or PRIVATE ISLAND) of a county in TRIM_EXEMPT_STATE[layer]. The page's
    exemptState."""
    s = str("" if pid is None else pid).strip()
    return s[:3] in TRIM_EXEMPT_STATE.get(layer, ()) and bool(re.match(r"\d{3}[\d-]", s)) and not no_fips(s)


def dnr_owned(props):
    """Pure: an owned DNR unit, not an easement or lease (the page's DNR_NOTOWN: String(tt).trim() in 2, 5, 7, 9; a
    missing tt counts as owned, as on the page)."""
    tt = (props or {}).get("tt")
    if isinstance(tt, float) and tt.is_integer():   # as JavaScript's String(2.0) == "2"
        tt = int(tt)
    return ("" if tt is None else str(tt)).strip() not in TRIM_NOTOWN


def trim_trail(props):
    """Pure (PL4k): a DNR state trail: ADMIN_CODE PR (Parks) and a name with "State Trail" (TRIM_TRAIL; SIATA and Ice Age
    Trail Area blocks are not trails here)."""
    p = props or {}
    return str(p.get("adm") or "").strip().upper() == "PR" and bool(TRIM_TRAIL.search(str(p.get("name") or "")))


def trim_named(props, fips):
    """Pure (PL4o): the TRIM_NAMED entry of county fips this DNR unit is (the whole name, any case or spacing), or ''."""
    n = " ".join(str((props or {}).get("name") or "").split()).upper()
    return n if n in TRIM_NAMED["dnr"].get(fips, ()) else ""


def trim_unit(name, props, fips=None):
    """Pure (PL4g): is this land feature trimmed? County forest: always. DNR: an owned unit (dnr_owned) that isn't a
    state trail (trim_trail, PL4k) or a property listed for this county (trim_named, PL4o)."""
    if name == "cfl":
        return True
    if name != "dnr":
        return False
    return dnr_owned(props) and not trim_trail(props) and not trim_named(props, fips)


def m2_per_deg2(lat0):
    """Square metres per square degree at latitude lat0 (the local equirectangular scale area_m2 uses)."""
    return 111320 * math.cos(math.radians(lat0)) * 110574


def area_m2(polys, lat0=None):
    """Pure: the area of polygon coordinate lists in square metres (holes off). lat0: one scale latitude for every ring
    (PL4g compares a unit before and after the cut on its own box mid-latitude: a per-ring mean vertex latitude moves
    when the cut adds vertices on one side, and a 2.4 x 2.2 km unit that lost a 20 m2 notch read 608 m2 bigger); without
    it each ring uses its own mean vertex latitude."""
    a = 0.0
    for poly in polys:
        for i, ring in enumerate(poly):
            if len(ring) < 3:
                continue
            lat = sum(p[1] for p in ring) / len(ring) if lat0 is None else lat0
            s = abs(sum(ring[k][0] * ring[k + 1][1] - ring[k + 1][0] * ring[k][1] for k in range(len(ring) - 1))
                    + ring[-1][0] * ring[0][1] - ring[0][0] * ring[-1][1]) / 2
            s *= m2_per_deg2(lat)
            a += s if i == 0 else -s
    return max(a, 0.0)


def _box(polys):
    xs = [p[0] for poly in polys for p in poly[0]]
    ys = [p[1] for poly in polys for p in poly[0]]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def trim_row(pid, cls, layer):
    """Pure (PL4g): a parcel's row kind in trim_land's GDAL input, or None (not sent): TRIM_CUT (r 1) cut out
    (trim_parcel); TRIM_PUB (r 3) a public class (PUBLIC_LBL); TRIM_KEEP (r 2) any other land parcel (open MFL under
    county forest, a blank-class public-word placeholder); a kept exempt parcel (exempt_state) is TRIM_PUB. Road / water / gap-like / no-FIPS
    placeholders aren't land: not sent, so they count in no area."""
    if trim_parcel(pid, cls, layer):
        return TRIM_CUT
    if ph_kind(pid) not in ("tax", "pub"):
        return None
    # PL4k: a kept exempt parcel counts as public for the guard (else a listed county's layer would always be held)
    return TRIM_PUB if cls in TRIM_PUBLIC or (cls == "exempt" and exempt_state(pid, layer)) else TRIM_KEEP


def trim_sql(table):
    """Pure: the SQLite-dialect query, per unit u (row r 0): gj = the unit minus the union of its cut parcels (r 1), as
    GeoJSON text (CLIP_PREC decimals; TRIM_NONE no cut parcel (or their union failed: trim_land tells the two apart),
    TRIM_EMPTY nothing left (SpatiaLite returns NULL for an empty difference), TRIM_ERR GEOS gave no answer); cov = the
    planar area (square degrees) of the unit under any land parcel (r >= 1), pub = under a public-class parcel (r 3),
    both as text ('0' when there is none or it doesn't meet the unit, '' when GEOS gave no area). Every column is text or the unit number, never a geometry (CF-DUP2: OGR's
    SQLite dialect types a computed column from the first row)."""
    area = ("CASE WHEN {0} IS NULL OR ST_Intersects(l.geometry, {0}) = 0 THEN '0' "
            "ELSE COALESCE(CAST(ST_Area(ST_Intersection(l.geometry, {0})) AS TEXT), '') END")
    return (f"SELECT l.u AS u, CASE WHEN m.mask IS NULL THEN '{TRIM_NONE}' ELSE "
            f"COALESCE(AsGeoJSON(ST_Difference(l.geometry, m.mask), {CLIP_PREC}), "
            f"CASE WHEN ST_Covers(m.mask, l.geometry) = 1 THEN '{TRIM_EMPTY}' ELSE '{TRIM_ERR}' END) END AS gj, "
            f"{area.format('a.allp')} AS cov, {area.format('p.pubp')} AS pub "
            f'FROM "{table}" l '
            f'LEFT JOIN (SELECT u, ST_Union(geometry) AS mask FROM "{table}" WHERE r = {TRIM_CUT} GROUP BY u) m ON l.u = m.u '
            f'LEFT JOIN (SELECT u, ST_Union(geometry) AS allp FROM "{table}" WHERE r >= {TRIM_CUT} GROUP BY u) a ON l.u = a.u '
            f'LEFT JOIN (SELECT u, ST_Union(geometry) AS pubp FROM "{table}" WHERE r = {TRIM_PUB} GROUP BY u) p ON l.u = p.u '
            f"WHERE l.r = 0")


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


def trim_land(name, src, work, parcel, timeout=TRIM_SECS, fips=None):
    """PL4g: cuts the non-public tax parcels (trim_parcel) out of one land layer's trimmed units (trim_unit), after the
    county clip. Python picks each unit's candidate land parcels by box (TRIM_CELL index of the unit's polygon boxes;
    trim_row: cut / public / other); GDAL sees only a unit number u and a row kind r (geometry only, never a parcel ID
    or name): ogr2ogr -makevalid, then trim_sql, each with the timeout. Only units with a cut candidate are sent.
    Per unit, on one scale latitude (its box mid-latitude): loss = area before - after; cov = its area under land
    parcels. Left as drawn: skipped (no or a bad answer, NONE although cut parcels went in (a failed union), a bigger
    shape, lost in the repair, over TRIM_UNIT_MAX / TRIM_MAX); capped (loss over TRIM_CAP of cov: a class problem, not a
    DNR offset; TRIM_EMPTY included). Under TRIM_MIN_M2: its own shape. Then the layer guard (per county): the whole
    layer stays as drawn (held) when the would-be loss (trimmed + capped) passes TRIM_LAYER_SHARE of the sent units' cov
    (and TRIM_LAYER_MIN_M2), or no public-class parcel lies under any sent unit; a county (fips) in TRIM_HOLD[name] is
    held the same way whatever the guard says (listed). State trails (trim_trail) and a county's listed properties
    (trim_named, PL4o) are never sent (counted in trails / named). Any other failure (GDAL, a time-out, an incomplete
    answer) keeps the whole layer as drawn (failed). Returns (file to tile, stats): TRIM_STATS counts, m2 / cov / cap_m2
    in square metres."""
    st = dict.fromkeys(TRIM_STATS, 0)
    feats = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    units = [i for i, ft in enumerate(feats) if trim_unit(name, ft.get("properties"), fips) and polygons(ft.get("geometry"))]
    st["units"] = len(units)
    if name == "dnr":
        own = [ft.get("properties") for ft in feats if dnr_owned(ft.get("properties")) and polygons(ft.get("geometry"))]
        st["trails"] = sum(1 for p in own if trim_trail(p))
        like = sum(1 for p in own if TRIM_TRAIL_LIKE.search(str((p or {}).get("name") or "")))
        if like and not st["trails"]:   # the state trail skip may have stopped matching (ADMIN_CODE or names changed)
            st["trailmiss"] = 1
            print(f"::warning::land trim: {like} trail-named DNR units, none skipped as a state trail (check ADMIN_CODE "
                  "and the names; trails may be cut into dashes)")
        found = [n for n in (trim_named(p, fips) for p in own) if n]
        st["named"], st["namedmiss"] = len(found), len(set(TRIM_NAMED["dnr"].get(fips, ())) - set(found))
        if st["namedmiss"]:   # the DNR renamed or dropped it: the skip no longer protects the land it was listed for
            print(f"::warning::land trim: {st['namedmiss']} listed DNR propert(ies) not found by name, so not left whole "
                  "(check TRIM_NAMED against the DNR layer)")
    if not units:
        return src, st
    lat0 = {}
    for u in units:
        b = _box(polygons(feats[u]["geometry"]))
        lat0[u] = (b[1] + b[3]) / 2
    st["area"] = round(sum(area_m2(polygons(feats[u]["geometry"]), lat0[u]) for u in units))
    grid = {}
    for u in units:
        for poly in polygons(feats[u]["geometry"]):
            b = _box([poly])
            if not b:
                continue
            for cx in range(math.floor(b[0] / TRIM_CELL), math.floor(b[2] / TRIM_CELL) + 1):
                for cy in range(math.floor(b[1] / TRIM_CELL), math.floor(b[3] / TRIM_CELL) + 1):
                    grid.setdefault((cx, cy), []).append((u, b))
    hits, cnt, cut = {}, {}, {}   # parcel line -> (row kind, units its box meets); unit -> rows; unit -> cut rows
    with open(parcel, encoding="utf-8") as f:
        for n, line in enumerate(f):
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            ft = json.loads(line)
            p = ft.get("properties") or {}
            r = trim_row(p.get("pid"), p.get("cls"), name)
            if r is None:
                continue
            b = _box(polygons(ft.get("geometry")))
            if not b:
                continue
            us = set()
            for cx in range(math.floor(b[0] / TRIM_CELL), math.floor(b[2] / TRIM_CELL) + 1):
                for cy in range(math.floor(b[1] / TRIM_CELL), math.floor(b[3] / TRIM_CELL) + 1):
                    for u, ub in grid.get((cx, cy), ()):
                        if b[0] <= ub[2] and ub[0] <= b[2] and b[1] <= ub[3] and ub[1] <= b[3]:
                            us.add(u)
            if us:
                hits[n] = (r, us)
                for u in us:
                    cnt[u] = cnt.get(u, 0) + 1
                    if r == TRIM_CUT:
                        cut[u] = cut.get(u, 0) + 1
    want = [u for u in cut]   # only units with something to cut
    over = {u for u in want if cnt[u] > TRIM_UNIT_MAX}   # per unit, then in total (the biggest units go first)
    tot = sum(cnt[u] for u in want if u not in over)
    for u in sorted((u for u in want if u not in over), key=lambda u: -cnt[u]):
        if tot <= TRIM_MAX:
            break
        over.add(u)
        tot -= cnt[u]
    st["skipped"] = len(over)
    send = sorted(u for u in want if u not in over)
    if not send:
        return src, st
    tmp_in, tmp_out = work / f"trim-{name}-in.geojsonl", work / f"trim-{name}-out.geojsonl"
    fixed = work / f"trim-{name}-valid.geojsonl"
    keep = set(send)
    try:
        with open(tmp_in, "w", encoding="utf-8") as out:
            for u in send:
                out.write(json.dumps({"type": "Feature", "properties": {"u": u, "r": 0}, "geometry": feats[u]["geometry"]},
                                     separators=(",", ":")) + "\n")
            with open(parcel, encoding="utf-8") as f:
                for n, line in enumerate(f):
                    h = hits.get(n)
                    if not h or not h[1] & keep:
                        continue
                    g = json.loads(line.strip().lstrip("\x1e")).get("geometry")
                    for u in sorted(h[1] & keep):
                        out.write(json.dumps({"type": "Feature", "properties": {"u": u, "r": h[0]}, "geometry": g},
                                             separators=(",", ":")) + "\n")
        del hits
        # The repair (as make_valid, CF-DUP): GEOS refuses to cut OGC-invalid shapes, and tax parcels often are.
        src_sql, sent, cut_in = tmp_in, set(send), {u: cut[u] for u in send}
        try:
            run(["ogr2ogr", "-f", "GeoJSONSeq", "-makevalid", "-lco", "COORDINATE_PRECISION=9", str(fixed), str(tmp_in)],
                timeout=timeout)
            rows, lost, kept_u, kept_cut = [], 0, set(), {}
            for line in fixed.read_text(encoding="utf-8").splitlines():
                line = line.strip().lstrip("\x1e")
                if not line:
                    continue
                ft = json.loads(line)
                pr = ft.get("properties") or {}
                if not isinstance(pr.get("u"), int) or pr.get("r") not in (0, TRIM_CUT, TRIM_KEEP, TRIM_PUB):
                    raise Fail(f"trim {name}: unexpected feature in the repaired shapes")
                polys = polygons(ft.get("geometry"))
                if not polys:
                    lost += 1
                    continue
                if pr["r"] == 0:
                    kept_u.add(pr["u"])
                elif pr["r"] == TRIM_CUT:
                    kept_cut[pr["u"]] = kept_cut.get(pr["u"], 0) + 1
                rows.append(json.dumps({"type": "Feature", "properties": {"u": pr["u"], "r": pr["r"]},
                                        "geometry": {"type": "MultiPolygon", "coordinates": polys}}, separators=(",", ":")))
            if not rows:
                raise Fail(f"trim {name}: no polygons left after the repair")
            if lost:
                print(f"::warning::map data: {lost} {name} trim shape(s) had no polygon after repair")
            fixed.write_text("".join(x + "\n" for x in rows), encoding="utf-8")
            src_sql, sent, cut_in = fixed, kept_u, kept_cut
        except Exception as e:
            print(f"::warning::map data: couldn't repair the {name} trim shapes ({where(e)}); trimming them as they are")
        run(["ogr2ogr", "-f", "GeoJSONSeq", "-dialect", "SQLite", "-sql", trim_sql(src_sql.stem), str(tmp_out), str(src_sql)],
            timeout=timeout)
        got = {}
        for line in tmp_out.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\x1e")
            if line:
                pr = json.loads(line).get("properties") or {}
                u, gj = pr.get("u"), pr.get("gj")
                # GDAL's GeoJSON writer may hand a text column that holds JSON back as an object (as in clip())
                if not isinstance(u, int) or u not in keep or u in got or not isinstance(gj, (str, dict)):
                    raise Fail(f"trim {name}: unexpected feature in the trimmed output")
                got[u] = (gj, _num(pr.get("cov")), _num(pr.get("pub")))
        # completeness: every unit whose shape went to GDAL comes back once (a unit lost in the repair is counted there)
        if set(got) != sent:
            raise Fail(f"trim {name}: GDAL didn't return every unit")
    except Exception as e:
        print(f"::warning::map data: couldn't trim the {name} land to the tax parcels ({where(e)}); it's drawn as the DNR "
              "mapped it this build")
        st.update(dict.fromkeys(TRIM_STATS, 0), units=st["units"], area=st["area"], skipped=st["units"], failed=1,
                  **{k: st[k] for k in ("trails", "trailmiss", "named", "namedmiss")})
        return src, st
    finally:
        for t in (tmp_in, fixed, tmp_out):
            t.unlink(missing_ok=True)
    new, pub_m2, answered = {}, 0.0, 0
    for u in send:
        gj, cov, pub = got.get(u, (None, None, None))
        if gj is None or cov is None or pub is None:   # lost in the repair (warned), or GEOS gave no area: as drawn
            st["skipped"] += 1
            continue
        if gj == TRIM_NONE:
            # no cut parcel left after the repair is fine; NONE although cut parcels went in = their union failed
            st["skipped"] += bool(cut_in.get(u))
            continue
        k, orig = m2_per_deg2(lat0[u]), polygons(feats[u]["geometry"])
        before, cov_m2 = area_m2(orig, lat0[u]), cov * k
        if gj == TRIM_EMPTY:
            polys, after = [], 0.0
        else:
            try:
                g = None if gj == TRIM_ERR else gj if isinstance(gj, dict) else json.loads(gj)
            except ValueError:
                g = None
            if not isinstance(g, dict):   # GEOS gave no answer: as drawn
                st["skipped"] += 1
                continue
            polys = polygons(g)   # an empty or non-polygon answer: nothing left (capped below, as drawn)
            after = area_m2(polys, lat0[u]) if polys else 0.0
        loss = before - after
        if after > before + TRIM_MIN_M2:   # a bigger shape than it was: GEOS went wrong, as drawn
            st["skipped"] += 1
            continue
        # PL4k: only units with an answer count in the guard's cover and public area (a skipped unit's cover would
        # dilute the share, and its public parcels would hide a class gap in the others)
        st["cov"] += round(cov_m2)
        pub_m2 += pub * k
        answered += 1   # PL4k: the units with an answer (the class-gap warning's base)
        if loss < TRIM_MIN_M2:
            continue
        if loss > TRIM_CAP[name] * cov_m2:   # the per-unit cap, on its parcel-covered part (water and gaps don't dilute it)
            st["capped"] += 1
            st["cap_m2"] += round(loss)
            continue
        if not polys:   # nothing left but under the cap (a tiny cover): no shape to draw, so as drawn (PL4k)
            st["skipped"] += 1
            continue
        new[u] = polys
        st["trimmed"] += 1
        st["big"] += loss > TRIM_BIG[name] * cov_m2
        st["m2"] += round(loss)
    if st["capped"] > TRIM_GAP_CAPPED and st["capped"] > TRIM_GAP_SHARE * answered:   # PL4k: counts only, not held
        st["gaps"] = 1
        print(f"::warning::land trim: possible partial class gap ({st['capped']} capped)")
    if new and fips is not None and fips in TRIM_HOLD.get(name, ()):
        # listed (PL4k): this county's layer stays as drawn whatever the guard says; nothing counts as trimmed (the
        # would-be numbers in listed_m2 / listed_units)
        st.update(listed=1, listed_m2=st["m2"], listed_units=st["trimmed"], trimmed=0, m2=0, big=0)
        return src, st
    loss_all = st["m2"] + st["cap_m2"]   # PL4k: capped units count by the area they would lose, not by number
    if new and (pub_m2 <= 0 or (loss_all > TRIM_LAYER_SHARE[name] * st["cov"] and loss_all > TRIM_LAYER_MIN_M2)):
        # the layer guard: likely a county-wide class problem; the whole layer stays as drawn, so nothing counts as trimmed
        # (the would-be numbers in held_m2 / held_units)
        st.update(held=1, held_m2=st["m2"], held_units=st["trimmed"], trimmed=0, m2=0, big=0)
        return src, st
    if not new:
        return src, st
    dst = work / f"{name}-trimmed.geojson"
    with open(dst, "w", encoding="utf-8") as f:
        for i, ft in enumerate(feats):
            if i in new:
                polys = new[i]
                ft = feature(name, ft.get("properties") or {}, {"type": "MultiPolygon", "coordinates": polys} if len(polys) > 1
                             else {"type": "Polygon", "coordinates": polys[0]})
            f.write(json.dumps(ft, separators=(",", ":")) + "\n")
    return dst, st


def grant_exempt(src, work, parcel, timeout=TRIM_SECS):
    """LA3a: the state grant shapes without the tax parcels that aren't tax-exempt (cls "exempt", X4), so the flag never lies
    on taxed or public land beside them. Same GDAL steps and SQL as trim_land (trim_sql; trim_selftest passed first), but the
    other way when in doubt: a shape GDAL gave no sound answer for is left out, because without the flag the land just reads
    "Private land". The page checks the parcels under the tap again. The class decides: never a name or the removal list.
    Returns (file to tile, shapes in, shapes out); raises when nothing can be said (the caller drops the layer)."""
    feats = [json.loads(x) for x in src.read_text(encoding="utf-8").splitlines() if x.strip()]
    shapes = [polygons(ft.get("geometry")) for ft in feats]
    boxes = [(u, _box(p)) for u, p in enumerate(shapes) if p]
    boxes = [(u, b) for u, b in boxes if b]
    tmp_in, fixed, tmp_out = (work / f"grant-{x}.geojsonl" for x in ("in", "valid", "cut"))
    dst, out = work / "grant-exempt.geojson", {}
    try:
        with open(tmp_in, "w", encoding="utf-8") as f, open(parcel, encoding="utf-8") as ps:
            put = lambda u, r, g: f.write(json.dumps({"type": "Feature", "properties": {"u": u, "r": r}, "geometry": g},
                                                     separators=(",", ":")) + "\n")
            for u, _ in boxes:
                put(u, 0, {"type": "MultiPolygon", "coordinates": shapes[u]})
            for line in ps:
                ft = json.loads(line.strip().lstrip("\x1e") or "{}")
                if (ft.get("properties") or {}).get("cls") == "exempt":
                    continue
                b = _box(polygons(ft.get("geometry")))
                for u, ub in boxes if b else ():
                    if b[0] <= ub[2] and ub[0] <= b[2] and b[1] <= ub[3] and ub[1] <= b[3]:
                        put(u, TRIM_CUT, ft["geometry"])
        if boxes:
            run(["ogr2ogr", "-f", "GeoJSONSeq", "-makevalid", "-lco", "COORDINATE_PRECISION=9", str(fixed), str(tmp_in)],
                timeout=timeout)
            rows, kept = [], {}
            for line in fixed.read_text(encoding="utf-8").splitlines():
                line = line.strip().lstrip("\x1e")
                ft = json.loads(line) if line else {}
                pr, polys = ft.get("properties") or {}, polygons(ft.get("geometry"))
                if polys:   # polygons only, as trim_land: the repair can leave points and lines beside them
                    rows.append(json.dumps({"type": "Feature", "properties": {"u": pr["u"], "r": pr["r"]},
                                            "geometry": {"type": "MultiPolygon", "coordinates": polys}}, separators=(",", ":")))
                    if pr["r"] == TRIM_CUT:
                        kept[pr["u"]] = kept.get(pr["u"], 0) + 1
            fixed.write_text("".join(x + "\n" for x in rows), encoding="utf-8")
            run(["ogr2ogr", "-f", "GeoJSONSeq", "-dialect", "SQLite", "-sql", trim_sql(fixed.stem), str(tmp_out), str(fixed)],
                timeout=timeout)
            for line in tmp_out.read_text(encoding="utf-8").splitlines():
                line = line.strip().lstrip("\x1e")
                pr = (json.loads(line).get("properties") or {}) if line else {}
                u, gj = pr.get("u"), pr.get("gj")
                if type(u) is not int or not 0 <= u < len(feats):
                    raise Fail("grant land: unexpected feature in the cut output")
                if gj == TRIM_NONE:   # nothing to cut off, or (parcels were sent) GDAL couldn't join them
                    out[u] = shapes[u] if not kept.get(u) else None
                elif gj not in (TRIM_EMPTY, TRIM_ERR):
                    out[u] = polygons(gj if isinstance(gj, dict) else json.loads(gj or "null"))
    finally:
        for t in (tmp_in, fixed, tmp_out):
            t.unlink(missing_ok=True)
    got = [p for u, p in sorted(out.items()) if p]
    dst.write_text("".join(json.dumps(feature("grant", {}, {"type": "MultiPolygon", "coordinates": p}), separators=(",", ":")) + "\n"
                           for p in got), encoding="utf-8")
    return dst, len(feats), len(got)


def grant_owners():
    """LA3a: data/grant-owners.json's land trusts, the list the page links from (build.py puts it in the page)."""
    return json.loads((ROOT / "data" / "grant-owners.json").read_text(encoding="utf-8"))["owners"]


def grant_owner(names, owners):
    """Pure: the listed land trust a parcel's first owner name is, or ''. The page's grantOwner (check_la3a compares them)."""
    n = re.sub(r"[^A-Z0-9]+", " ", str((names or [""])[0]).upper())
    n = " ".join(w for w in n.split() if w not in ("THE", "AND"))
    return next((o["id"] for o in owners if n.startswith(tuple(o["names"]))), "") if n else ""


def _st_rect(i0, j0, i1, j1):
    c, x, y = 0.001, -91.53, 44.79
    return {"type": "Polygon", "coordinates": [[[x + i0 * c, y + j0 * c], [x + i1 * c, y + j0 * c], [x + i1 * c, y + j1 * c],
                                                [x + i0 * c, y + j1 * c], [x + i0 * c, y + j0 * c]]]}


TRIM_SELFTEST = {}   # the one result per process: True, or the reason it failed


def trim_selftest(work):
    """PL4g: trim_land on a tiny fixture with the real GDAL / SpatiaLite before any county layer is cut, so the SQL's
    semantics are measured where it runs (CF-DUP2 was this risk class). Unit 0 (20 x 10 cells of 0.001 degrees): a blank
    private parcel on columns 0-2, a state parcel on 2-16, nothing (water) on 16-20, a bow-tie private parcel in a corner
    (needs the repair): 179.5 cells left, cov 160.5, trimmed. Unit 1: one private parcel over all of it: EMPTY, capped. Unit 2:
    an easement (tt 2) over private land: never sent. Returns True, or why not (a short reason, no data); cached."""
    if "r" in TRIM_SELFTEST:
        return TRIM_SELFTEST["r"]
    d = work / "trim-selftest"
    try:
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        x, y = -91.53, 44.79
        bow = {"type": "Polygon", "coordinates": [[[x + .019, y + .009], [x + .020, y + .010], [x + .020, y + .009],
                                                   [x + .019, y + .010], [x + .019, y + .009]]]}
        (d / "dnr.geojson").write_text("".join(json.dumps(feature("dnr", p, g)) + "\n" for p, g in (
            ({"name": "T0", "tt": 1}, _st_rect(0, 0, 20, 10)), ({"name": "T1", "tt": 1}, _st_rect(30, 0, 32, 10)),
            ({"name": "T2", "tt": 2}, _st_rect(50, 0, 60, 10)))), encoding="utf-8")
        (d / "parcel.geojson").write_text("".join(json.dumps(feature("parcel", p, g)) + "\n" for p, g in (
            ({"pid": "035000000001"}, _st_rect(0, 0, 2, 10)), ({"pid": "035000000002", "cls": "state"}, _st_rect(2, 0, 16, 10)),
            ({"pid": "035000000003"}, bow), ({"pid": "035000000004"}, _st_rect(30, 0, 32, 10)),
            ({"pid": "035000000005"}, _st_rect(50, 0, 60, 10)))), encoding="utf-8")
        f, st = trim_land("dnr", d / "dnr.geojson", d, d / "parcel.geojson")
        got = {json.loads(x)["properties"]["name"]: json.loads(x)["geometry"] for x in f.read_text(encoding="utf-8").splitlines()
               if x.strip()}
        cell = area_m2(polygons(_st_rect(0, 0, 1, 1)), y + .005)
        a0 = area_m2(polygons(got.get("T0")), y + .005) / cell if got.get("T0") else -1
        why = ("not trimmed" if not (st["trimmed"] == 1 and abs(a0 - 179.5) < 0.3) else
               "cover area wrong" if abs(st["cov"] / cell - (160.5 + 20)) > 0.6 else
               "EMPTY not capped" if st["capped"] != 1 or got.get("T1") != _st_rect(30, 0, 32, 10) else
               "easement touched" if got.get("T2") != _st_rect(50, 0, 60, 10) else
               "counts wrong" if st["skipped"] or st["held"] or st["failed"] else "")
        r = True if not why else why
    except Exception as e:   # noqa: BLE001  (any problem: the trim doesn't run this build)
        r = f"self-test failed ({where(e)})"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    TRIM_SELFTEST["r"] = r
    return r


def trim_warn(name, d):
    """The ::warning:: for a trim result worth a look (counts only), or ''."""
    if not (d["capped"] or d["big"] or d["skipped"] or d["held"] or d["failed"] or d.get("trailmiss") or d.get("namedmiss")):
        return ""
    w = "DNR land" if name == "dnr" else "county forest"
    return (f"::warning::land trim: {w}: {d['big']} units lost over {round(TRIM_BIG[name] * 100)}% of their parcel-covered "
            f"area, {d['capped']} capped and {d['skipped']} skipped (left as drawn)"
            + (f", {d['held']} layer(s) held as drawn (layer guard; would have cut {d['held_m2'] / 10000:.1f} ha in "
               f"{d['held_units']} units)" if d["held"] else "")
            + (f", {d['failed']} county layer(s) not trimmed at all (an error)" if d["failed"] else "")
            + (f", {d['gaps']} layer(s) with a possible partial class gap (over {TRIM_GAP_CAPPED} and a third of the answered units capped)" if d.get("gaps") else "")
            + (f", {d['trailmiss']} layer(s) with trail-named units but none skipped as a state trail" if d.get("trailmiss") else "")
            + (f", {d['namedmiss']} listed DNR unit(s) not found by name" if d.get("namedmiss") else "")
            + "; map-data: check the classes or report the offset units to the DNR")


def trim_line(name, d):
    """The log line of trim_land's counts (counts and shares only: no name, no ID)."""
    pct = lambda m: f"{100 * m / d['cov']:.1f}%" if d["cov"] else "0%"
    return (f"{'DNR land' if name == 'dnr' else 'county forest'} {d['trimmed']} of {d['units']} units trimmed off "
            f"non-public tax parcels ({d['m2'] / 10000:.1f} ha, {pct(d['m2'])} of the parcel-covered area sent), "
            f"{d['big']} lost over {round(TRIM_BIG[name] * 100)}%; {d['capped']} over the {round(TRIM_CAP[name] * 100)}% "
            f"cap left as drawn (would lose {d['cap_m2'] / 10000:.1f} ha, {pct(d['m2'] + d['cap_m2'])} in all); "
            f"{d['skipped']} skipped" + (f"; HELD: whole layer left as drawn (would have cut {d['held_m2'] / 10000:.1f} ha "
                                         f"in {d['held_units']} units)" if d["held"] else "")
            + (f"; held (listed): {d['listed']} county layer(s) left as drawn (would have cut "
               f"{d['listed_m2'] / 10000:.1f} ha in {d['listed_units']} units)" if d.get("listed") else "")
            + (f"; {d['trails']} state trail units left whole" if d.get("trails") else "")
            + (f"; {d['named']} listed DNR unit(s) left whole" if d.get("named") else "")
            + (f"; {d['failed']} not trimmed (an error)" if d["failed"] else ""))


def tile_xy(z, lat, lon):
    import math
    return int((lon + 180) / 360 * 2 ** z), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** z)


def parcel_count(mbtiles, probe=PARCEL_PROBE):
    """Parcel features in the probe tile, or None when tippecanoe-decode isn't installed (local checks).
    The decoded tile has only public pid/cls values; it's counted, never printed."""
    if not shutil.which("tippecanoe-decode"):
        return None
    z, lat, lon, _ = probe
    x, y = tile_xy(z, lat, lon)
    r = subprocess.run(["tippecanoe-decode", "-l", "parcel", str(mbtiles), str(z), str(x), str(y)], capture_output=True, text=True)
    if r.returncode:
        return 0
    d = json.loads(r.stdout or "{}")
    return sum(len(L.get("features") or []) for L in d.get("features") or [] if L.get("type") == "FeatureCollection")


def biggest_tiles(*mbtiles, zooms=(10, 11, 12)):
    """{zoom: largest tile in bytes} over .mbtiles files (sqlite, stdlib), a tile in several files counted as one (what a
    phone loads for that spot: the parcel runs and the own runs together), or {} if one can't be read. Count-only log:
    Milwaukee and Dane hold ~10x Jackson's parcels, and their z10-12 city tiles are what a phone has to draw."""
    import sqlite3
    sizes = {}
    try:
        for m in mbtiles:
            con = sqlite3.connect(f"file:{m}?mode=ro", uri=True)
            try:
                for z, x, y, b in con.execute(f"SELECT zoom_level, tile_column, tile_row, LENGTH(tile_data) FROM tiles WHERE "
                                              f"zoom_level IN ({','.join('?' * len(zooms))})", list(zooms)):
                    sizes[(z, x, y)] = sizes.get((z, x, y), 0) + (b or 0)
            finally:
                con.close()
    except Exception:
        return {}
    big = {}
    for (z, _, _), b in sizes.items():
        big[int(z)] = max(big.get(int(z), 0), int(b))
    return big


def big_line(big):
    """The logged sizes of biggest_tiles' answer: "largest z10 0.13 MB, z11 ..."; plain words when nothing was measured."""
    return "largest " + ", ".join(f"z{z} {b / 1e6:.2f} MB" for z, b in sorted(big.items())) if big else "sizes not measured"


def low_over(big):
    """Pure (mbC2t): is a tile under FULL_Z bigger than LOW_TILE_MAX?"""
    return any(z < FULL_Z and b > LOW_TILE_MAX for z, b in big.items())


def county_key(name):
    """Pure: a county name as the SCO links file spells it: upper case, punctuation to spaces, "SAINT" -> "ST", single
    spaces ("St. Croix" -> "ST CROIX", "Fond du Lac" -> "FOND DU LAC"). MAP-UNBLOCK: an exact upper-case match missed
    St. Croix (our "ST. CROIX" vs the file's "ST CROIX")."""
    words = re.sub(r"[^A-Z0-9]+", " ", str(name).upper()).split()
    return " ".join("ST" if w == "SAINT" else w for w in words)


def v12_url(lines, county):
    """Pure: the county's V12 GDB zip URL from the links file's lines (first column = county name, matched by
    county_key), only on V12_HOST; else Fail."""
    want = county_key(county)
    row = next((r.split(",") for r in lines if r.strip() and county_key(r.split(",")[0]) == want), None)
    url = next((c.strip() for c in (row or []) if c.strip().endswith("_GDB.zip")), None)
    if not want or not url or not url.startswith(V12_HOST):
        raise Fail("V12 links file: no GDB zip for the county on the expected host")
    return url


def v12_gdb(url, work, tag, where_sql=None):
    """Downloads one V12 GDB zip (never cached: the raw file has owner names) and converts it into work/<tag>.geojsonl
    (only V12_FIELDS; where_sql limits the rows). Returns (that path, its as-of date)."""
    body, headers = get(url)
    lm = headers.get("Last-Modified")
    asof = email.utils.parsedate_to_datetime(lm).date().isoformat() if lm else dt.date.today().isoformat()
    z = work / f"{tag}.zip"
    z.write_bytes(body)
    del body
    gdb_dir = work / tag
    with zipfile.ZipFile(z) as zf:
        for n in zf.namelist():
            if ".." in n or n.startswith("/"):
                raise Fail("V12 zip: unexpected path")
        zf.extractall(gdb_dir)
    gdb = next((p for p in gdb_dir.rglob("*.gdb") if p.is_dir()), None)
    if not gdb:
        raise Fail("V12 zip: no .gdb folder")
    raw = work / f"{tag}.geojsonl"
    run(["ogr2ogr", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-lco", "COORDINATE_PRECISION=6", "-nlt", "CONVERT_TO_LINEAR",
         "-dim", "XY", "-select", ",".join(V12_FIELDS), *(["-where", where_sql] if where_sql else []), str(raw), str(gdb)],
         quiet=True)
    z.unlink(missing_ok=True)   # the raw owner data stays on disk only as long as it's needed
    shutil.rmtree(gdb_dir, ignore_errors=True)
    return raw, asof


def v12_rows(raw, out, fips, rows, classes, host=False, tally=None):
    """Reads one converted V12 file (GeoJSONSeq lines) into rows (STATEID, owner list or None) for plan() and parcel
    features into the open file out. Own file (host False): rows whose STATEID prefix another county's build picks up
    (row_home 'moved', LAST3) are left out, and another county's prefix nobody picks up fails the build. A host file
    (CROSS_PREFIX): only rows with this county's prefix. tally (a dict) gets the counts: rows, feats, moved (left to
    their prefix county), added (taken from a host file) and box (the added features' [w, s, e, n]). Returns tally."""
    t = {"rows": 0, "feats": 0, "moved": 0, "added": 0, "box": None} if tally is None else tally
    foreign = 0
    with open(raw, encoding="utf-8") as src:
        for line in src:
            line = line.strip().lstrip("\x1e")
            if not line:
                continue
            ft = json.loads(line)
            p = ft.get("properties") or {}
            sid = str(p.get("STATEID") or "").strip()
            if host:
                if sid[:3] != fips:
                    continue
                t["added"] += 1
            else:
                home = row_home(sid, fips)
                if home == "moved":
                    t["moved"] += 1
                    continue
                if home == "foreign":
                    foreign += 1
                    continue
            rows.append((sid, owner(p.get("OWNERNME1"), p.get("OWNERNME2"))))
            t["rows"] += 1
            if not ft.get("geometry"):
                continue
            if host:
                xs, ys = [], []
                for poly in polygons(ft["geometry"]):
                    for ring in poly[:1]:
                        xs += [q[0] for q in ring]
                        ys += [q[1] for q in ring]
                if xs:
                    b = t["box"] or [min(xs), min(ys), max(xs), max(ys)]
                    t["box"] = [min(b[0], min(xs)), min(b[1], min(ys)), max(b[2], max(xs)), max(b[3], max(ys))]
            props = {"pid": sid} if sid else {}
            cls = land_class(p.get("AUXCLASS"))
            if cls:
                props["cls"] = cls
                classes[cls] = classes.get(cls, 0) + 1
            out.write(json.dumps(feature("parcel", props, ft["geometry"]), separators=(",", ":")) + "\n")
            t["feats"] += 1
    if foreign:
        raise Fail(f"V12 file: {foreign} rows carry another Wisconsin county's STATEID prefix that no build picks up "
                   "(add the prefix to CROSS_PREFIX in tools/map_data.py first)")
    return t


def v12(county, work, fips, bbox=None):
    """Downloads the county's V12 parcels and returns (rows for plan(), parcel tile file, as-of date). Owner names stay
    in memory and in the work dir only. With fips, rows of this county's STATEID prefix in other counties' files
    (CROSS_PREFIX, LAST3) are added from those files, and this file's rows of a prefix another build picks up are left
    out; a bbox (the county's tile box) is checked to hold the added parcels."""
    lines = get(V12_LINKS)[0].decode("utf-8", "replace").splitlines()
    raw, asof = v12_gdb(v12_url(lines, county), work, "v12")
    rows, classes, t = [], {}, None
    parcel = work / "parcel.geojson"
    with open(parcel, "w", encoding="utf-8") as out:
        t = v12_rows(raw, out, fips, rows, classes)
        raw.unlink()
        own_ids, n_own = {sid for sid, _ in rows if sid}, len(rows)
        for h in CROSS_PREFIX.get(fips, ()):
            # The whole host file, no SQL filter: v12_rows keeps the rows whose stripped STATEID starts with this
            # county's FIPS, the same rule the host's own build uses to leave them out (a padded ID can't fall between).
            before = t["added"]
            try:
                hraw, hasof = v12_gdb(v12_url(lines, CROSS_NAMES[h]), work, f"v12-{h}")
                v12_rows(hraw, out, fips, rows, classes, True, t)
            except Exception as e:   # named, so map-alert's log shows which file failed (then the county's build fails)
                print(f"::warning::map data: the {CROSS_NAMES[h].title()} County V12 file (this county's STATEID-prefix "
                      f"parcels in it, LAST3) couldn't be read ({where(e)})")
                raise
            hraw.unlink()
            asof = min(asof, hasof)
            if t["added"] == before:   # strict: else ~5,400 parcels would silently vanish from the map (LAST3 review)
                raise Fail(f"V12 file: the {CROSS_NAMES[h].title()} County file has no rows with this county's STATEID "
                           "prefix (CROSS_PREFIX expects some); keeping the last good map data")
        t["shared"] = sum(1 for sid, _ in rows[n_own:] if sid in own_ids)
    print(f"V12 parcels: {len(rows)} rows, {t['feats']} with geometry; land classes: "
          + ", ".join(f"{k} {v}" for k, v in sorted(classes.items())))
    if t["moved"] or t["added"] or CROSS_PREFIX.get(fips):
        print(f"V12 cross-county prefixes: {t['added']} rows with this county's STATEID prefix added from the "
              + (" and ".join(CROSS_NAMES[h].title() for h in CROSS_PREFIX.get(fips, ())) or "other counties'")
              + f" V12 files ({t.get('shared', 0)} of them also in this county's own file); {t['moved']} rows of other "
              "counties' prefixes left to their builds")
    b = t["box"]
    if b and bbox and not (bbox[0] <= b[0] and bbox[1] <= b[1] and b[2] <= bbox[2] and b[3] <= bbox[3]):
        print("::warning::map data: parcels added from another county's V12 file reach past this county's bbox "
              "(data/map-counties.json): the map won't ask for them there; widen the bbox")
    return rows, parcel, asof


def basemap(cfg, cache, build, dest):
    """The county's basemap: its cached extract, else a new one from the pinned Protomaps build (MAPNET: up to BASE_TRIES
    tries, each stopped after BASE_SECS). An extract is written beside the cache and moved in only when it is whole, so a
    partial one is never used or cached. A pin Protomaps no longer serves fails at once. Raises Fail: the county then
    keeps its last good copy."""
    c = cache / "base" / f"{build}-{cfg['fips']}.pmtiles"
    if c.exists():
        print(f"basemap: cached extract of build {build}")
    else:
        url, part = f"https://build.protomaps.com/{build}.pmtiles", c.with_name(f"part-{c.name}")
        tries = min(BASE_TRIES, BASE_TRIES_ALL - BASE_USED.get(c, 0))
        for n in range(1, tries + 1):
            if n > 1:
                _sleep(BASE_WAIT * 2 ** (n - 2))
            BASE_USED[c] = BASE_USED.get(c, 0) + 1
            if base_gone(url):
                raise Fail(f"the pinned basemap build {build} has expired (Protomaps answers 404): set PROTOMAPS_BUILD to "
                           "a build it still serves (docs/map-data.md, Basemap build pin)")
            try:
                c.parent.mkdir(parents=True, exist_ok=True)
                run(["pmtiles", "extract", url, str(part), "--bbox=" + ",".join(map(str, cfg["bbox"])), "--maxzoom=15"],
                    timeout=BASE_SECS)
                base_whole(part)
                os.replace(part, c)
                break
            except Fail as e:
                print(f"basemap: try {n} of {tries} failed ({where(e)})")
            finally:
                part.unlink(missing_ok=True)
                # No empty folder either: actions/cache would save it under this pin's key, and that county could then
                # never cache a real extract (a saved key is never replaced).
                if not any(c.parent.iterdir()):
                    c.parent.rmdir()
        else:
            raise Fail(f"basemap: no whole extract of build {build} after {tries} tries")
    shutil.copyfile(c, dest)


BASE_TRIES = 4                # per basemap() call, waits 15, 30, 60 s
BASE_TRIES_ALL = 6            # per county: one with owner names calls basemap() twice (build_county), so the second gets 2
BASE_SECS = 480               # per try; an uncached basemap added ~6 s (median) to ~100 s (p90) on Dec 7. All 6 at their limit is
BASE_WAIT = 15                # ~55 min, which with a slow Map tools step and build still fits the county job's 150
BASE_USED = {}                # tries used so far, by the county's cache file


def base_gone(url):
    """Does Protomaps answer 404 / 410 for the pinned build? Any other answer or error says nothing (False): the extract
    itself then decides."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={**UA, "Range": "bytes=0-0"}), timeout=30):
            return False
    except urllib.error.HTTPError as e:
        return e.code in (404, 410)
    except Exception:   # noqa: BLE001  (a network problem: a blip, not an expired pin)
        return False


def base_whole(path):
    """Raises Fail unless path is a PMTiles v3 file at least as long as its own header says (a cut-off one is shorter)."""
    with open(path, "rb") as f:
        head = f.read(127)
    if len(head) < 127 or head[:8] != b"PMTiles\x03":
        raise Fail("the extract isn't a PMTiles v3 file")
    s = struct.unpack("<8Q", head[8:72])   # offset, length of the root directory, metadata, leaf directories, tiles
    if not s[7] or path.stat().st_size < max(s[i] + s[i + 1] for i in (0, 2, 4, 6)):
        raise Fail("the extract is cut off")


def write_json(path, obj):
    b = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    path.write_bytes(b)
    return b


def where(e):
    """A printable description of an exception: a Fail's message (written to be safe), else only type and line; then the
    DNR layer (dnr_base) and the host (get) of a failed download (DNR1)."""
    asked = [w for w in (getattr(e, "layer", None) and f"layer {e.layer}", getattr(e, "host", None)) if w]
    asked = f" [{', '.join(asked)}]" if asked else ""
    if isinstance(e, Fail):
        return str(e) + asked
    tb = traceback.extract_tb(e.__traceback__)[-1] if e.__traceback__ else None
    return f"{type(e).__name__}" + (f" at {Path(tb.filename).name}:{tb.lineno}" if tb else "") + asked


FILE_KEYS = ("base", "overlays", "ids", "names", "own")
# map_status ranks: the overall status of a run is its worst county's (pages.yml's map-alert issue reads it).
RANK = {"ok": 0, "names-withheld": 1, "restored": 2, "restored-no-names": 3, "none": 4}
# MAP-UNBLOCK: a county with no data at all (status none: it failed and had no last good copy, e.g. a county added this
# run) next to counties with data makes the run "partial", not "none": the others still publish (mapdata_s3.BUILT has it),
# while map-alert keeps the issue open and the sweep waits (both need "ok"). "none" stays the status of a run with no
# map data at all.
PARTIAL = "partial"


def overall(statuses, sure=True):
    """Pure: the run's map_status from its counties' (the worst; "partial" when the worst is none but a county has data).
    sure=False: some county is none only because its last good copy couldn't be read (it may be live): the run stays
    "none", so nothing is published and S3 keeps that county's live files (a partial publish would delete them)."""
    worst = max(statuses, key=RANK.get)
    return PARTIAL if worst == "none" and sure and any(s != "none" for s in statuses) else worst


def statuses_word(statuses):
    """Pure (MAP-UNBLOCK-2): the distinct non-ok county statuses, worst first, space-separated, when there are two or more
    ("" otherwise): the run's map_status is only the worst, so map-alert reads this to also name e.g. names-withheld next
    to a worse restored / partial. Words only: no county names, no counts."""
    seen = sorted({s for s in statuses if s != "ok"}, key=lambda s: -RANK.get(s, -1))   # an unknown word last
    return " ".join(seen) if len(seen) > 1 else ""


def last_good(url, fetch=None):
    """The deployed manifest (dict, raw bytes), checked: version 1 or 2 (mbC1), only expected file names, every file it
    points at listed. A v2 county with status none has no files; v2's statewide archives (base / overlays / own) must be
    null until they exist (S3 phase)."""
    raw = (fetch or live_get)(url + "manifest.json")[0]
    m = json.loads(raw)
    files = m.get("files") if isinstance(m, dict) else None
    if not isinstance(files, dict) or m.get("version") not in (1, 2) or not isinstance(m.get("counties"), list) \
            or not m["counties"] or any(m.get(k) for k in ("base", "overlays", "own")):
        raise Fail("last good map data: unexpected manifest format")
    used = set()
    for c in m["counties"]:
        if not isinstance(c, dict):
            raise Fail("last good map data: a county entry is malformed")
        if c.get("status") == "none":
            if any(c.get(k) for k in FILE_KEYS):
                raise Fail("last good map data: a county without data lists files")
            continue
        if not c.get("base") or not c.get("overlays"):
            raise Fail("last good map data: a county has no base or overlays file")
        used |= {c.get(k) for k in FILE_KEYS if c.get(k)}
    if not low_entry_ok(m):
        raise Fail("last good map data: a malformed low-zoom archive entry")
    if m.get("low"):
        used |= {m["low"]["base"], m["low"]["overlays"]}
    for name, meta in files.items():
        if not FILE_RE.fullmatch(name) or not isinstance(meta, dict) or not isinstance(meta.get("bytes"), int) \
                or not re.fullmatch(r"[0-9a-f]{64}", str(meta.get("sha256"))):
            raise Fail("last good map data: unexpected file entry in the manifest")
    if used != set(files):
        raise Fail("last good map data: manifest files and county entries disagree")
    return m, raw


def pull(url, name, meta, fetch=None):
    b = (fetch or live_get)(url + name)[0]
    if len(b) != meta["bytes"] or hashlib.sha256(b).hexdigest() != meta["sha256"]:
        raise Fail("last good map data: a file doesn't match the deployed manifest")
    return b


def restore(url, out, names_key, fetch=None, names_fips=None, lst=None):
    """Every county failed (or the run stopped before any county was built): put the deployed (last good) map data back
    into out/. A names file is never kept (NA7bc). A county's names API marker (api: 1) and ownership file are kept only
    if names_key (the removal list version read this run; passed only while NAMES_LIVE is true and the list parsed)
    equals the version they were built with (county "removals"), when names_fips is given the county is in
    NAMES_COUNTIES, and its ids file is an all-parcels index (S46 C2; a county whose index is dropped also loses status
    ok); otherwise they're dropped and the manifest rewritten. S126A (C4, A3): an ownership file is kept only when, on
    top of that, its ownv is exactly the mode number this run would build (own_want(lst): lst = this run's removal-list
    state; unknown = none kept) and the pulled copy itself passes verify_own_tiles (a file built before the cut carries
    owner points whatever the manifest says). An own file dropped for that reason alone doesn't count as lost names:
    the county keeps its marker and draws tax-parcel lines. Returns the status."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    LIVE_STATE["down"] = False   # a whole-set restore is one try of the live host (live_get)
    m, raw = last_good(url, fetch)
    drop, changed, idx, lost, got = set(), False, 0, False, {}
    noidx = {}
    want = own_want(lst)   # S126A: this run's own-file mode number, worked out here from the list state (None = unknown)

    def fetched(name):
        if name not in got:
            got[name] = pull(url, name, m["files"][name], fetch)
        return got[name]
    for c in m["counties"]:
        # S46 C2 / C4: names are never served without the county's all-parcels index, and an index is kept only while
        # it still passes the gate's content rules (the county minimum may have been raised since; more IDs than a
        # pre-NA7bc names file). A county whose index goes (below) loses its names API marker / ownership file too, and
        # its stale "ok" status.
        bad = not ids_keep(c) and bool(c.get("ids") or "ids_kind" in c)
        if not bad and ids_keep(c):
            ids_l = _loads(fetched(c["ids"]))
            bad = not ids_list_ok(c.get("fips"), ids_l) or bool(
                c.get("names") and not names_within(ids_l, _loads(fetched(c["names"]))))
        noidx[id(c)] = bad
        had = bool(c.get("names") or "api" in c or c.get("own"))
        # NA7bc: a names file is never published, so a deployed one (from before NA7bc) is always dropped. The names API
        # marker (api: 1) is kept only with the same proof a names file had: the county's names were built against the
        # removal list version read this run (names_key, only while NAMES_LIVE is true and the list parsed), it's in
        # NAMES_COUNTIES and its all-parcels index stays (S46 C2). Nothing is staged by a whole-set restore, so the live
        # names API run (built with that same list version) keeps serving it.
        if c.get("names"):
            drop.add(c["names"])
            c["names"] = None
            changed = True
        keep = county_api(c) and api_run_ok(c.get("api_run")) and not bad and ids_keep(c) and bool(names_key) \
            and c.get("removals") == names_key and (names_fips is None or c.get("fips") in names_fips)
        if not keep:
            if "api" in c or "api_run" in c:
                c.pop("api", None)
                c.pop("api_run", None)
                changed = True
            if "removals" in c:
                c.pop("removals")
                changed = True
            if c.get("own"):   # ownership lines come from names: never without the names API marker (mb16, NA7bc)
                drop.add(c["own"])
                c["own"] = None
            lost = lost or had
        elif c.get("own") and not (want is not None and ownv_ok(c) and c["ownv"] == want and own_file_ok(fetched(c["own"]))):
            got.pop(c["own"], None)
            drop.add(c["own"])   # S126A: another mode, no mode number, or a file that fails its own check
            c["own"] = None
            changed = True
        elif c.get("own"):
            got.pop(c["own"], None)   # checked; the write loop pulls it again (never every county's own file in memory)
        if not c.get("own") and "ownv" in c:   # the mode number never outlives the own file (C4)
            c.pop("ownv")
            changed = True
    if lost:
        # A restore that leaves any county without its names stages an empty names API plan (main(): withdraw), so no
        # county may keep its marker: the manifest and the names API must agree (code review).
        for c in m["counties"]:
            if "api" in c or "api_run" in c or "removals" in c or c.get("own"):
                c.pop("api", None)
                c.pop("api_run", None)
                c.pop("removals", None)
                if c.get("own"):
                    drop.add(c["own"])
                    c["own"] = None
                changed = True
            if "ownv" in c:
                c.pop("ownv")
                changed = True
    for c in m["counties"]:
        if noidx[id(c)]:   # a names index (or one that fails S46 C4) is never kept (NA7a, S46)
            if c.get("ids"):
                drop.add(c["ids"])
                idx += 1
            c["ids"] = None
            c.pop("ids_kind", None)
            if c.get("status") == "ok":
                c["status"] = "restored"
            changed = True
        elif names_fips is not None and c.get("fips") in names_fips and c.get("status") == "ok" and not ids_keep(c):
            c["status"] = "restored"   # S46 C2: a NAMES_COUNTIES county with status ok has its all-parcels index
            changed = True
    ids_dropped_warning(idx)
    # IN2: the CWD station list fresh from the DNR if it can be read, else the deployed one only while it's at most
    # CWD_MAX_AGE_DAYS old (cwd_layer); otherwise no layer, never a stale one.
    cwd = cwd_once(lambda: m)
    if cwd and not cwd_fresh(cwd, cwd_today()):
        cwd = None
    if cwd != m.get("cwd"):
        m.pop("cwd", None)
        if cwd:
            m["cwd"] = cwd
        changed = True
    # The names API switch (NA6) never outlives the names: dropped with the last county's names file.
    api_gone = names_api_strip(m)
    for name, meta in sorted(m["files"].items()):
        if name not in drop:
            (out / name).write_bytes(got[name] if name in got else pull(url, name, meta, fetch))
    if api_gone:
        print("map data: the names API switch was dropped from the restored manifest (no county kept names)")
    if drop or api_gone or changed:
        for n in drop:
            m["files"].pop(n)
        write_json(out / "manifest.json", m)
        # Only a county that lost its names (names API marker, ownership or a names file, without a kept marker) is
        # "no names"; a names index alone (after a names-withheld run) or a legacy names file dropped next to a kept
        # marker isn't.
        return "restored-no-names" if lost else "restored"
    (out / "manifest.json").write_bytes(raw)   # byte-identical to the deployed one
    return "restored"


def ids_keep(c):
    """May a restored county keep its ids file? Only an all-parcels index (ids_kind "all"). A names index ("named", or a
    manifest from before ids_kind, which only had names indexes) is never kept, names file or not (NA7a / SecOps S46a:
    next to the public V12 roll it gives the county's removals). No all-parcels file can stand in for a dropped one here
    (a restored county has no fresh parcel rows); the next build of the county writes one, and until then the removals
    service has no index for it (it accepts any parcel ID there, and the map build fails closed on an entry that
    matches no parcel)."""
    return c.get("ids_kind") == "all" and isinstance(c.get("fips"), str) and c.get("ids") == f"ids-{c['fips']}.json"


def ids_dropped_warning(n):
    """Counts only (no county): how many names indexes a restore dropped (NA7a)."""
    if n:
        print(f"::warning::map data: dropped {n} names index(es) from the last good copy; no removal index for "
              f"{'that county' if n == 1 else 'those counties'} until its next build")


def ids_ok(fips, ids):
    """Is this a usable all-parcels index for the county: a non-empty list of ID strings, at least IDS_MIN (NA7a; the
    county-sized minimum, NA7af)?"""
    return isinstance(ids, list) and bool(ids) and all(isinstance(x, str) and x for x in ids) \
        and len(ids) >= IDS_MIN.get(fips, 1)


def restore_county(m, url, out, cfg, names_key, fetch=None):
    """One county's build failed while others built (mbC1): put that county's last good files (from the deployed
    manifest m, already checked by last_good; None if there's none) into out and return (manifest entry, status). Its
    names API marker, ownership file and any (pre-NA7bc) names file are never kept (restored-no-names; names_key is
    no longer used for it); its ids file is kept only while it is an all-parcels index that passes the S46 content rule.
    No last good copy of the county -> an entry with status none and no files."""
    c = next((c for c in (m or {}).get("counties", []) if c.get("fips") == cfg["fips"] and c.get("status") != "none"), None)
    if not c:
        return {"fips": cfg["fips"], "name": cfg["name"], "bbox": list(cfg["bbox"]), "status": "none"}, "none"
    e, st = dict(c), "restored"
    # A county restored from its last good copy isn't in this run's names API staging (NA4), so it never carries a
    # names API marker, names kept or not (NA6 prerequisite).
    e.pop("names_api", None)
    # The last good ids file must still pass the S46 gate's content rule (C4: e.g. a county minimum raised since), or
    # the whole run would fail guard(); one that doesn't is dropped like a names index. A pre-NA7bc names file that
    # isn't a strict subset of the index means the index may be a names index: it goes too.
    ids_b = pull(url, e["ids"], m["files"][e["ids"]], fetch) if ids_keep(e) and e.get("ids") else None
    ids_l = _loads(ids_b) if ids_b is not None else None
    keep = ids_keep(e) and ids_list_ok(e.get("fips"), ids_l)
    if keep and e.get("names") and not names_within(ids_l, _loads(pull(url, e["names"], m["files"][e["names"]], fetch))):
        keep = False
    # NA7bc: never a names file, and never the names API marker either: this run stages a new names API plan without
    # this county (its old shards were built against the list version it was built with, and the publisher can't read
    # them back), so it reads "Private" until its next build (names_missing warns). Its ownership file goes with them.
    if e.get("names") or "api" in e or e.get("own"):
        st = "restored-no-names"
    e["names"], e["own"] = None, None
    e.pop("ownv", None)   # S126A (C4): never an own file here, so never its mode number
    e.pop("api", None)
    e.pop("api_run", None)
    e.pop("removals", None)
    if not keep:   # a names index (or a pre-ids_kind one, or one below the minimum) is never kept (NA7a, S46)
        ids_dropped_warning(1 if e.get("ids") else 0)
        e["ids"], ids_b = None, None
        e.pop("ids_kind", None)
    for k in FILE_KEYS:
        if e.get(k):
            (out / e[k]).write_bytes(ids_b if k == "ids" else pull(url, e[k], m["files"][e[k]], fetch))
    e["status"] = st
    return e, st


NAMES_API_RUN = re.compile(r"[0-9]{1,20}-[0-9]{1,3}")   # a run tag (names_publish.RUN_RE)


def names_api_ok(v):
    """Is v exactly the names API switch the map page reads, {"v": 1, "run": "<run id>-<attempt>"}?"""
    return isinstance(v, dict) and set(v) == {"v", "run"} and v["v"] == 1 and not isinstance(v["v"], bool) \
        and isinstance(v["run"], str) and bool(NAMES_API_RUN.fullmatch(v["run"]))


def names_api_strip(m):
    """In place: drop the manifest's names API switch (top-level "names_api", NA6) when no county has the names API
    marker (api: 1, NA7bc), every county-level switch (never written), and every county's marker that isn't exactly 1.
    Returns True if it removed anything. Only mapdata_s3.py writes names_api (NA6: carried over by the S3 publish and set
    by --point-names-api, both only while the NAMES_API_CLIENT variable is true). restore() uses it; restore_county()
    always drops a county's marker, mapdata_s3's scrub_manifest drops every one, and guard() refuses one without names."""
    gone = False
    for c in m.get("counties") or []:
        if isinstance(c, dict) and "names_api" in c:
            c.pop("names_api")
            gone = True
        if isinstance(c, dict) and "api" in c and not county_api(c):
            c.pop("api")
            c.pop("api_run", None)
            gone = True
    if "names_api" in m and not any(county_api(c) for c in m.get("counties") or []):
        m.pop("names_api")
        gone = True
    return gone


NO_LIST = object()   # guard(): "the caller has no removal-list state" (the S3 publish step), unlike None = unknown


def guard(out, names_ok, names_fips=None, build=None, lst=NO_LIST):
    """Last line of defence: only expected files, every one listed in the manifest; never a names file or a county
    names entry (NA7bc: names only through the names API); the names API marker (county api, exactly 1) and an ownership
    file only when names may be published, only for a county in NAMES_COUNTIES (names_fips given), and an ownership
    file only as its own county's, next to that county's marker. Every ids file is an all-parcels index (ids_kind
    "all"): a names index ("named", or no kind) is refused for every county, names or not (NA7a / SecOps S46a: next to
    the public V12 roll it gives the county's removals). Then the S46 ids gate (ids_gate(): kind, coverage (every
    county with the marker or an ownership file needs its all-parcels index), content; the build list too when build,
    this run's FIPS, is given): its first message is the Fail. S126A (C4, A3): an ownership file only next to its
    mode number ownv (exactly the int 2 or 3) and the number only next to a file; one mode for the whole manifest; with
    lst (this run's removal-list state) the number must be the one own_want(lst) allows (unknown = no own file at
    all); and every own file passes verify_own_tiles here again."""
    got = sorted(p.name for p in out.iterdir())
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    listed = sorted(list(m["files"]) + ["manifest.json"])
    named = [n for n in got if n.startswith(("names-", "own-"))]
    if got != listed or not all(FILE_RE.fullmatch(n) for n in got if n != "manifest.json") \
            or (not names_ok and named) or (names_fips is not None and any(n.split("-")[1][:3] not in names_fips for n in named)):
        raise Fail("dist/map/data has unexpected files")
    if not low_entry_ok(m):
        raise Fail("dist/map/data's low-zoom archive entry doesn't match its files")
    if "cwd" in m and cwd_bad(m["cwd"]):   # IN2 privacy rules, also on a restored manifest
        raise Fail(f"dist/map/data's CWD station list can't be published ({cwd_bad(m['cwd'])})")
    cs = [c for c in m.get("counties") or [] if isinstance(c, dict)]
    if any(n.startswith("names-") for n in list(m["files"]) + got) or any(c.get("names") for c in cs) \
            or m.get("names") or m.get("own"):
        raise Fail("dist/map/data has a names file (owner names come only from the names API)")
    if any(("api" in c or "api_run" in c)
           and (not county_api(c) or not api_run_ok(c.get("api_run")) or not names_ok
                or (names_fips is not None and c.get("fips") not in names_fips))
           for c in cs):
        raise Fail("dist/map/data's manifest marks a county for the names API without published names")
    own = {c["own"] for c in cs if c.get("own")}
    if any(c.get("own") and (not county_api(c) or c["own"] != f"own-{c.get('fips')}.pmtiles") for c in cs) \
            or own != {n for n in m["files"] if n.startswith("own-")}:
        raise Fail("dist/map/data has an ownership file without its county's names API marker")
    modes = {c["ownv"] for c in cs if ownv_ok(c)}
    if any(bool(c.get("own")) != ("ownv" in c) or ("ownv" in c and not ownv_ok(c)) for c in cs) or len(modes) > 1 \
            or (lst is not NO_LIST and modes and modes != {own_want(lst)}):
        raise Fail("dist/map/data has an ownership file without this run's ownership mode number (ownv)")
    if any(not own_file_ok(out / n) for n in sorted(own)):
        raise Fail("dist/map/data has an ownership file that fails its file check (a field other than the shape number "
                   "and public label fields, or tilestats)")
    # Every ids file is its own county's all-parcels index, and every county's ids entry is a listed file (no orphans).
    ref = [c["ids"] for c in cs if c.get("ids")]
    if sorted(ref) != sorted(n for n in m["files"] if n.startswith("ids-")) \
            or any(c.get("ids") and c["ids"] != f"ids-{c.get('fips')}.json" for c in cs):
        raise Fail("dist/map/data has an ids file that isn't its county's all-parcels index")
    gate = ids_gate(m, out, names_fips, build)   # S46: also refuses a names index (C1, as ids_named() did here)
    if gate:
        raise Fail(gate[0])
    # The names API switch (NA6): only while names may be published and some county has the names API marker; never on
    # a county.
    if ("names_api" in m and (not names_ok or not any(county_api(c) for c in cs))) or any("names_api" in c for c in cs):
        raise Fail("dist/map/data's manifest switches the names API on without published names")
    if "names_api" in m and not names_api_ok(m["names_api"]):
        raise Fail("dist/map/data's manifest has a malformed names API switch")


def ids_named(m):
    """Does this manifest list an ids file that isn't an all-parcels index (ids_kind "named", missing or anything else)?
    guard() and tools/check.py refuse that (NA7a)."""
    return any(isinstance(c, dict) and (c.get("ids") or "ids_kind" in c) and c.get("ids_kind") != "all"
               for c in (m or {}).get("counties") or [])


# S46 (SecOps 2026-12-05, C1-C4): the ids gate's failure messages. Counts only: never a FIPS, a county, an ID or a
# per-county number (tools/check.py checks that).
IDS_GATE_MSG = {
    "kind": 'map data (S46): {n} ids file(s) are not all-parcels indexes (ids_kind must be "all")',
    "cover": "map data (S46): {n} county(ies) serve owner names without an all-parcels ids file",
    "api": "map data (S46): the names API switch is on but no county has an all-parcels ids file",
    "build": "map data (S46): the manifest's counties don't match the build list ({n} missing, {k} extra)",
    "bad": "map data (S46): {n} ids file(s) are malformed, have duplicates or are below the county minimum",
    "subset": "map data (S46): {n} ids file(s) don't list more parcels than their county's names (not an all-parcels index)",
}
IDS_FILE_RE = re.compile(r"ids-\d{3}\.json")
NAMES_FILE_RE = re.compile(r"names-\d{3}-[0-9a-f]{12}\.json")


def _ids_all(c):
    """Is county entry c's ids file its own all-parcels index (ids_kind exactly "all", named ids-<its fips>.json)?"""
    return c.get("ids_kind") == "all" and isinstance(c.get("fips"), str) and c.get("ids") == f"ids-{c['fips']}.json"


def _serves_names(c):
    """Does county entry c serve owner names: a names / ownership file, or a names API marker (api, names_api)?"""
    return bool(c.get("names") or c.get("own")) or c.get("api") is not None or c.get("names_api") is not None


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _loads(b):
    try:
        return json.loads(b.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def ids_list_ok(fips, ids):
    """S46 C4: a JSON list of non-empty, unique ID strings that passes ids_ok() (the county minimum)."""
    return isinstance(ids, list) and all(isinstance(x, str) and x for x in ids) and len(set(ids)) == len(ids)         and ids_ok(fips, ids)


def names_within(ids, names):
    """S46 C4: is the names file (a dict) a strict subset of the ids list by key? An all-parcels index also lists every
    blank, redacted and removed parcel, so it always has more IDs than the county has names."""
    if not isinstance(names, dict) or not isinstance(ids, list):
        return False
    ids = set(ids)
    return len(names) < len(ids) and all(k in ids for k in names)


def ids_gate(m, out=None, names_fips=None, build=None):
    """Pure apart from reading out/ (S46, SecOps 2026-12-05): the all-parcels ids gate. Returns a list of failure
    messages (empty = pass), counts only. m: a manifest (built, or the live one); out: its folder (None = manifest only,
    as for the live check); names_fips: NAMES_COUNTIES (None = skip that part of C2); build: the build list's FIPS
    (None = skip C3).
    C1 kind: every listed ids file (or any ids_kind key) is ids_kind "all" and named ids-<its fips>.json.
    C2 coverage: every county that serves names, and every NAMES_COUNTIES county with status ok, has its all-parcels
    ids file; a top-level names_api needs at least one county with one.
    C3 build list: every build FIPS has exactly one entry, and no entry is outside the build list.
    C4 content (out given): each listed ids file is a JSON list of non-empty, unique strings that passes ids_ok(); a
    county's names file keys are a subset of its ids AND fewer (an all-parcels index also lists every blank, redacted
    and removed parcel), so the names file's keys passed off as an "all" index fail."""
    if not isinstance(m, dict) or not isinstance(m.get("counties"), list):
        return [IDS_GATE_MSG["bad"].format(n=1)]
    cs = [c for c in m["counties"] if isinstance(c, dict)]
    msgs = []
    n = sum(1 for c in cs if (c.get("ids") or "ids_kind" in c) and not _ids_all(c))
    if n:
        msgs.append(IDS_GATE_MSG["kind"].format(n=n))
    nf = set(names_fips) if names_fips is not None else set()
    n = sum(1 for c in cs if (_serves_names(c) or (c.get("fips") in nf and c.get("status") == "ok")) and not _ids_all(c))
    if n:
        msgs.append(IDS_GATE_MSG["cover"].format(n=n))
    if "names_api" in m and not any(_ids_all(c) for c in cs):
        msgs.append(IDS_GATE_MSG["api"])
    if build is not None:
        seen = [c.get("fips") for c in m["counties"] if isinstance(c, dict)]
        want = set(build)
        missing = sum(1 for f in want if f not in seen)
        extra = len(m["counties"]) - len(cs) + sum(1 for f in seen if f not in want) \
            + sum(seen.count(f) - 1 for f in want if seen.count(f) > 1)
        if missing or extra:
            msgs.append(IDS_GATE_MSG["build"].format(n=missing, k=extra))
    if out is not None:
        out, bad, small = Path(out), 0, 0
        for c in cs:
            name = c.get("ids")
            if not name:
                continue
            ids = _read_json(out / name) if isinstance(name, str) and IDS_FILE_RE.fullmatch(name) else None
            if not ids_list_ok(c.get("fips"), ids):
                bad += 1
                continue
            nm = c.get("names")
            if nm:
                names = _read_json(out / nm) if isinstance(nm, str) and NAMES_FILE_RE.fullmatch(nm) else None
                if not names_within(ids, names):
                    small += 1
            ids = names = None
        if bad:
            msgs.append(IDS_GATE_MSG["bad"].format(n=bad))
        if small:
            msgs.append(IDS_GATE_MSG["subset"].format(n=small))
    return msgs


def names_live_any(a):
    """NAMES_LIVE as main() read it (for log wording only)."""
    return str(getattr(a, "names_live", "")).strip().lower() == "true"


def build_county(a, cfg, out, work, supp, pub, multi, errs, dry_errs):
    """One county's normal build (card mbC1: every county on its own). Source problems raise: build_all then keeps the
    county's last good data. Writes base-<fips> and overlays-<fips> into out; returns what build_all needs to decide the
    names layer (names bytes, the ids list, the ownership tile in work, or why this county's names are withheld). A
    removal-list problem (ListFail) goes into errs and withholds names in every county. pub: owner names are live for
    this county (NAMES_LIVE and NAMES_COUNTIES)."""
    county, fips = cfg["name"].upper(), cfg["fips"]
    label = f" ({cfg['name']} County)" if multi else ""
    rows, parcel, v12_asof = v12(county, work, fips, cfg["bbox"])
    # With several counties, lines whose presence depends on the removal list (a county's dry-run PASS and ownership
    # lines) aren't printed here: finish() prints them for every county, or for none when the list had a problem, so no
    # county's log (each has its own in the matrix) stands out (mbC1b).
    lines = [] if multi else None
    # S92c: lines from before the names / ownership build (basemap) are plain strings, printed by finish() whatever the
    # removal list says; the ones after it are gated() (a removal-list problem skips that build in one county only).
    say_free = lines.append if multi else print
    say = (lambda s: lines.append(gated(s))) if multi else print
    pub_cache = {}   # PL1f: the dry run's public union is reused by the live ownership build below (one union, not two)
    cache = Path(a.cache)
    r_base, have_base, water = f"base-{fips}.pmtiles", False, None
    if pub or a.names_dry_run:   # PL2w: public label points stay off the basemap's water (only the ownership layer uses it)
        try:   # a basemap failure here isn't the dry run's: it's retried (and fails the county) where it always was
            basemap(cfg, cache, a.protomaps_build, out / r_base)
            have_base = True
        except Exception as e:
            say_free(f"::warning::map data:{label} basemap fetch failed before the ownership build ({where(e)}); public "
                     "land labels not checked against water and label grid moves off this build (each grid label at its "
                     "own node, so some views may hold no public label, even if the basemap retry below works)")
        if have_base:
            try:
                water = water_index(out / r_base, cfg["bbox"])
            except Exception as e:   # never fails the county: labels are just not water-checked this build
                say_free(f"::warning::map data:{label} basemap water not read ({where(e)}); public land labels not "
                         "checked against water and label grid moves off this build (each grid label at its own node, so "
                         "some views may hold no public label)")
    if a.names_dry_run:
        a.dry_results.append(names_dry_run(rows, county, supp, a.read_err, parcel, work, label, dry_errs, lines, fips,
                                           pub_cache, water, getattr(a, "removals_key", "") or ""))
    r = {"cfg": cfg, "asof": v12_asof, "names_b": None, "ids": None, "own": None, "ownm": None, "shards": None, "err": None,
         "st": None, "shown": 0,
         "lines": lines if multi else []}   # the same list say() appends to
    names = None
    if not (a.read_err or a.simulate == "privacy"):
        try:
            names, st = plan(rows, county, supp, pub)
            r["st"], r["shown"] = st, st["shown"]
            if pub:   # the same bytes and checks as the dry run: a file that fails them is never published
                r["names_b"] = names_bytes(names)
                verify_names(r["names_b"], rows, county, supp)
        except ListFail as e:
            errs.append(str(e))
            names, r["names_b"] = None, None
        except Fail as e:
            r["err"], names, r["names_b"] = str(e), None, None
    own_src = own_pt = None
    lbls = []
    if pub and r["names_b"] is not None and not errs:
        # Ownership lines (mb16): only with a names file that passed its checks. Any failure ships tax-parcel lines only.
        # S126A: no owner label point goes into it; the owner union still runs in private for the names API label rows
        # (lbls), and the R1-auto gate (own_merged) decides whether the file draws that union or every parcel on its own.
        try:
            nums, own_info = {}, {}
            own_src, own_pt, line = build_own(parcel, names, rows, county, supp, work, int(fips) * 10 ** 7, nums, lbls,
                                              fips, say, pub_cache, water, getattr(a, "removals_key", "") or "", own_info)
            own_mode = own_info["merged"]
            if multi:
                lines.append({"k": "own", **nums})   # finish() prints only the totals (mbC1b-2)
            else:
                print(f"ownership lines{label}: {line}")
        except Exception as e:
            own_src, lbls = None, []
            say(f"::warning::map data:{label} no ownership lines this build ({where(e)}); the map shows tax-parcel lines")
        lbls = rows_gate(lbls, work, say, label)   # OL6 (C5)
        # Names API shards (NA4): the same names as the names file, re-derived and checked here (verify_shards) while the
        # raw rows are still in memory. Any failure: this county isn't in the names API this run (its names file is).
        try:
            boxes = parcel_boxes(parcel)
            tiles = name_shards(names, boxes, lbls, fips)
            v = verify_shards(tiles, rows, county, supp, fips, boxes, parcel_list(parcel))
            r["shards"] = work / "shards.json"
            write_json(r["shards"], {"v": 1, "fips": fips, "tiles": tiles})
            del tiles, boxes
            if not multi:
                print(f"names API shards: {v['tiles']} tiles, {v['parcels']} named parcels, {v['labels']} label points")
        except Exception as e:
            r["shards"] = None
            say(f"::warning::map data:{label} no names API shards this build ({where(e)}); its parcels read Private this run")
    # Every parcel ID (as in the tiles), names county or not (NA7a): says nothing about removals, needs no removal list.
    # An ID without a county FIPS code (TL2: Menominee's "999") isn't a tax parcel number: the page offers no removal
    # for it, so it isn't in the removals index either.
    r["ids"], r["ids_kind"] = sorted({sid for sid, _ in rows if sid and not no_fips(sid)}), "all"
    # Removal-free counts, printed the same way whatever the removal list says (with the matrix every county has its own
    # public log, so a line that went missing on a removal-list problem would point at the county, mbC1b).
    b = plan(rows, county, None, False)[1]
    nocode = len({sid for sid, _ in rows if sid and no_fips(sid)})
    tb = thin_stats(rows, county)   # S92d / S92e: the raw roll only (no removal list), thin_skip IDs left out
    r["thin"] = names_thin(tb)   # S92c: finish() warns for names counties
    r["thin_ack"] = r["thin"] and thin_acked(tb, 0, fips)   # M3: accepted and still at or above its own floor
    r["no_names"] = tb["named"] == 0   # S92e: no owner name at all on the raw roll (names_none, the build issue)
    # LA3a: how many parcels on the raw roll each listed land trust's spellings find, by our own short code: a 0 says the page's
    # link never shows for it. The published roll alone (never the removal list or a grant shape), and never a name.
    ow = grant_owners()
    tr = {o["id"]: 0 for o in ow}
    for _, own in rows:
        g = grant_owner(own, ow)
        if g:
            tr[g] += 1
    if multi:
        lines.append({"k": "trusts", **tr})   # statewide totals only (print_lines)
    else:
        print("land trusts found on the tax roll (parcels): " + ", ".join(f"{k} {n}" for k, n in tr.items()))
    del rows, names
    # With several counties no per-county named count: next to the published count it would give the county's removals.
    print(f"parcel IDs: {b['ids']} ({b['dup_ids']} on more than one row; {b['no_id']} rows without one)"
          + ("" if multi else f", {b['named']} with an owner name"))
    # TL2: IDs whose 3-digit start isn't a county code are placeholders (no name, no removal); count them so a county
    # whose real STATEIDs lack the code would show up here (removal-free: from the raw IDs only).
    print(f"parcel IDs without a county code (placeholders): {nocode}")
    tally = {}   # TL1: tax-roll counts only (no names, no removal list), so every county's log reads alike
    parcel_list(parcel, tally)
    print(f"tribal land{label}: {sum(tally.values())} federal (exempt only in Menominee) / TRIBAL or no-county-code "
          "placeholder parcel features inside reservations or trust land, "
          "never merged or labelled as public land" + (" (" + ", ".join(f"{n} {c}" for n, c in sorted(tally.items())) + ")"
                                                      if tally else ""))
    st = r["st"]
    if st:
        if supp is None:   # only reached where this county publishes no names (else plan() fails without the list)
            print("removal list: not available (" + ("no names are published from this run" if names_live_any(a) else
                  "owner names are not live, so continuing without names") + ")")
        elif not multi:
            # S143: fixed words, no number. Decoys are off, so an entry count here is the exact number of removed
            # parcels, in a public log on every build: it would step by one per approval or restore.
            print("removal list: read")

    del water
    dnr_asof, layers = dnr_layers(cfg, cache)
    layers = with_hand_closed(layers, fips, work)
    r["base"], r["ov"], r["dnr"] = r_base, f"overlays-{fips}.pmtiles", dnr_asof
    if not have_base:
        basemap(cfg, cache, a.protomaps_build, out / r_base)
    keep = ["--force", "--quiet", "-P", "--no-feature-limit", "--no-tile-size-limit", "--no-tiny-polygon-reduction",
            "--detect-shared-borders", "--no-simplification-of-shared-nodes"]
    land_mb, parcel_parts = work / "land.mbtiles", []
    outlines = county_rings(cfg["name"]) + [ring for rs in neighbor_rings(cfg["name"]) for ring in rs]
    near, by_tax = open_near(layers, parcel, work, outlines), tax_near(parcel, work)
    for z0, z1, f in zoom_runs(parcel, work, "parcel", near, by_tax):   # mbC2t, MW1: z10 to z12 without lots too small to see
        parcel_parts.append(work / f"parcel-z{z0}.mbtiles")
        run(["tippecanoe", "-o", str(parcel_parts[-1]), *keep, f"-Z{z0}", f"-z{z1}", "-L", f"parcel:{f}"])
    parts, parcel_mb = list(parcel_parts), parcel_parts[-1]   # the last run has every parcel (the check tile is in it)
    probe = PARCEL_PROBES.get(fips)
    n = parcel_count(parcel_mb, probe) if probe else None
    if probe is None:
        print("::warning::map data: no parcel check tile for this county (add one to PARCEL_PROBES)")
    elif n is not None:
        print(f"parcel tiles: {n} parcels in the check tile (need {probe[3]})")
        if n < probe[3]:
            raise Fail("parcel tiles look nearly empty (tippecanoe dropped parcels)")
    print(f"parcel tiles: {big_line(biggest_tiles(*parcel_parts))}")
    # Merge the 40-acre land pieces by property first (DISSOLVE): one shape per property and access rule, no grid.
    layers = dict(layers)
    # MFL1: open MFL parcels merged into one area per tract (mfla), filled by the page instead of per tax parcel.
    mfla_src, n_mfla = mfl_area_src(parcel, work)
    print(f"MFL open parcels: {n_mfla}")
    if n_mfla:
        layers["mfla"] = mfla_src
    r["mfla"] = True   # built with the mfla layer (manifest "mfla": 1; the page fills older county files from parcels)
    for name in DISSOLVE:
        if name in layers and layers[name].stat().st_size:
            layers[name], n_in, n_out = dissolve(name, layers[name], work, int(fips) * 10 ** 5,
                                                 timeout=MFLA_TIMEOUT if name == "mfla" else None)
            print(f"land merge: {name} {n_in} pieces -> {n_out} features")
    # Clip the land layers to the county (CLIP, shared-arc clipping), so neighbors' tiles never hold the same land twice.
    if any(name in layers and layers[name].stat().st_size for name in CLIP):
        rings, others = county_rings(cfg["name"]) + islet_rings(fips), neighbor_rings(cfg["name"])
        for name in CLIP:
            if name in layers and layers[name].stat().st_size:
                layers[name], n_in, n_out = clip(name, layers[name], work, rings, others)
                print(f"county clip: {name} {n_in} features -> {n_out} inside {cfg['name']} County")
    # PL4g: the owned DNR land and the county forest fill lose the parcels the tax map says aren't public (trim_land),
    # after the real GDAL passed trim_selftest. Every outcome writes a counts line (failed: the layer drawn as the DNR
    # mapped it), so the assemble totals warn too.
    for name in TRIM:
        if name in layers and layers[name].stat().st_size:
            t0 = time.monotonic()
            try:
                ok = trim_selftest(work)
                if ok is not True:
                    raise Fail(f"the trim self-test didn't pass: {ok}")
                layers[name], tst = trim_land(name, layers[name], work, parcel, fips=fips)
            except Exception as e:   # never fails the county: the layer is drawn as the DNR mapped it
                print(f"::warning::map data: couldn't trim the {name} land to the tax parcels ({where(e)}); it's drawn as "
                      "the DNR mapped it this build")
                tst = {**dict.fromkeys(TRIM_STATS, 0), "failed": 1}
            print(f"land trim: {trim_line(name, tst)} in {time.monotonic() - t0:.0f} s")
            w = trim_warn(name, tst)
            if w:
                print(w)
            if multi:   # the assemble job prints the run's totals (print_lines)
                lines.append({"k": f"trim-{name}", **tst})
    if not GRANT_LAND:
        layers.pop("grant", None)
    if "grant" in layers and layers["grant"].stat().st_size:   # LA3a: tax-exempt parcels only, or not at all
        try:
            if trim_selftest(work) is not True:
                raise Fail("the trim self-test didn't pass")
            layers["grant"], n_in, n_out = grant_exempt(layers["grant"], work, parcel)
            print(f"state grant land: {n_in} shapes -> {n_out} with tax-exempt parcels")
        except Exception as e:
            del layers["grant"]
            print(f"::warning::map data: couldn't cut the state grant land to the tax-exempt parcels ({where(e)}); left out "
                  "this build, so that land reads as private land")
    if "mfl" in layers and layers["mfl"].stat().st_size:   # MFL1: one drawn open-lands point per tract
        layers["mfl"], n_pt, n_shown = mark_mfl(layers["mfl"], layers.get("mfla"), work)
        if n_pt is not None:
            print(f"MFL open-lands points: {n_shown} of {n_pt} drawn (one per tract)")
    land = [x for name, f in sorted(layers.items()) if f.stat().st_size for x in ("-L", f"{name}:{f}")]
    if land:
        # -r1: keep every MFL point at every zoom (the default drop rate kept 1 of 321 at z8).
        run(["tippecanoe", "-o", str(land_mb), *keep, "-r1", f"-Z{LAND_ZOOMS[0]}", f"-z{LAND_ZOOMS[1]}", *land])
        parts.append(land_mb)
    run(["tile-join", "-o", str(out / r["ov"]), "--force", "--quiet", "--no-tile-size-limit",
         "-n", "WI Shooting Hours land overlays", "-A", "Wisconsin DNR; Wisconsin Statewide Parcel Map Initiative V12",
         *map(str, parts)])
    # Ownership lines + public land label points: their own file, published (and restored) only with names live. Built
    # into work; finish() moves it into out only next to the county's names API marker. own_tile_cmd: -y keeps only the
    # shape number / public class + county (PL1) / label grid level (PL2) / label room (OL1) / floor mark, never a
    # parcel ID (S126A), no tilestats (C3); -r1 keeps every label point at every zoom. The built file is checked itself
    # (verify_own_tiles, every tile) after the real-tools self-test passed (own_selftest: the unmerged file doesn't
    # follow names or the removal list); either failing means no own file for this county.
    if own_src:
        own_mb = work / "own.pmtiles"
        try:
            ok = own_selftest(work, keep)
            if ok is not True:
                raise Fail(f"the ownership self-test didn't pass: {ok}")
            own_parts = own_tiles(own_mb, own_src, own_pt, keep, work, lambda polys: near(polys) or by_tax(polys))
            verify_own_tiles(own_mb, deep=True)
            r["own"], r["ownm"] = own_mb, 1 if own_mode else 0
            # mbC2t: the tile sizes, for the assemble job's log (print_lines: a line here would follow the removal list)
            sz = {f"own{z}": b for z, b in biggest_tiles(*own_parts).items()}
            sz.update({f"all{z}": b for z, b in biggest_tiles(*parcel_parts, *own_parts).items()})
            if multi:
                lines.append({"k": "own-tiles", **sz})
            else:
                print(own_sizes([(cfg["name"], sz)]))
        except Exception as e:
            own_mb.unlink(missing_ok=True)
            say(f"::warning::map data:{label} couldn't tile the ownership lines ({where(e)}); the map shows tax-parcel lines")
    return r


def build_parts(a, todo, names_fips, out, work, supp, names_live, multi):
    """Builds each county in todo on its own (build_county). Returns (results, errs, dry_errs): a failed county's result
    is {"cfg", "failed": True}; errs are removal-list problems (ListFail messages, printed once by finish(), never next
    to a county name)."""
    errs, dry_errs, results = [], [], []
    for cfg in todo:
        cw = work / cfg["fips"]
        cw.mkdir(parents=True, exist_ok=True)
        if len(todo) > 1:
            print(f"== {cfg['name']} County ==")
        try:
            results.append(build_county(a, cfg, out, cw, supp, names_live and cfg["fips"] in names_fips, multi, errs, dry_errs))
        except Exception as e:
            print(f"::warning::map data: {cfg['name']} County: the build failed ({where(e)}); keeping its last good map data")
            for k in (f"base-{cfg['fips']}.pmtiles", f"overlays-{cfg['fips']}.pmtiles"):
                (out / k).unlink(missing_ok=True)
            results.append({"cfg": cfg, "failed": True})
            if a.names_dry_run and len(a.dry_results) < len(results):
                a.dry_results.append("fail")
        # The raw parcels (owner names) go as soon as a county is done: its own V12 zip / GDB / converted file and the
        # host counties' ones (v12-<fips>*, CROSS_PREFIX, LAST3).
        for f in cw.glob("v12*"):
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)
    return results, errs, dry_errs


def _n(x):
    return len(x) if isinstance(x, list) else 0


def _len(x):
    return len(x) if isinstance(x, list) else None


LIST_VERSION_RE = re.compile(r"[A-Za-z0-9._+=-]{8,1024}")


LIST_KEY_RE = re.compile(r"[0-9a-f]{32}")   # list_version_key()'s shape (names_publish.read_plan checks it too)


def list_version_key(bucket, version_id, etag):
    """S71: the removal list's public version key (the manifest's per-county `removals`; restore() / list_stale compare it
    for equality only). Before S71 it was sha256(bucket + ETag); with SSE-S3 the ETag is the list's MD5, so a small list
    could be guessed offline against the public value. Now it also hashes the S3 VersionId of the exact object version
    read (from get-object's own response; versioning is on), which S3 assigns and isn't derived from the content, so the
    same bytes uploaded again get a new key and no guess of the content can be checked against it. Stable for one object
    version. "" (names withheld, fail closed) when any part is missing or the VersionId is S3's "null" (versioning off or
    suspended: every upload would share it, so a changed list could keep the old key). Never print the inputs or the key."""
    b, v, e = (str(x or "").strip() for x in (bucket, version_id, etag))
    if not b or not e or v.lower() in ("null", "none") or not LIST_VERSION_RE.fullmatch(v):
        return ""
    return hashlib.sha256(f"wi-removals-list-v2\n{b}\n{v}\n{e}".encode()).hexdigest()[:32]


def list_state(a, supp, errs, results):
    """What finish() needs to know about the removal list (no ID, no name): whether it was read, its version key, the
    first problem (unreadable, simulated, or a ListFail), and the counts for the one total line."""
    ok = isinstance(supp, dict)
    return {"read": supp is not None, "key": a.removals_key or "",
            "err": a.read_err or ("simulated removal-list failure (dry run)" if a.simulate == "privacy" else None)
            or (sorted(set(errs))[0] if errs else None),
            # S126A (A1): plain counts of the WHOLE list, or None when a part isn't a list (never 0 for "unknown")
            "entries": _len(supp.get("parcels")) if ok else 0, "pending": _len(supp.get("pending_noise", [])) if ok else 0,
            "matched": sum(r["st"]["matched"] for r in results if r.get("st"))}


def build_all(a, todo, names_fips, out, work, supp, names_live):
    """The normal build in one job, county by county (card mbC1; the matrix splits the same steps into write_fragment +
    assemble, mbC1b). A county whose build fails keeps its last good files (or gets status none); if every county fails
    this raises and main() restores the whole deployed set. Returns the status (finish())."""
    if a.simulate == "source":
        raise Fail("simulated source failure (dry run)")
    multi = len(todo) > 1
    results, errs, dry_errs = build_parts(a, todo, names_fips, out, work, supp, names_live, multi)
    a.dry_list_err = bool(dry_errs)
    print_dry_errs(dry_errs)
    if all(r.get("failed") for r in results):
        raise Fail("every county's build failed")
    return finish(a, results, names_fips, out, names_live, dict(list_state(a, supp, errs, results), dry_err=bool(dry_errs)), multi,
                  getattr(a, "api", None))


def print_dry_errs(dry_errs):
    for msg in sorted(set(dry_errs)):
        print(f"::error::names dry run: FAILED: {msg}. With NAMES_LIVE=true this build would publish no names file "
              f"(every parcel Private).")


def finish(a, results, names_fips, out, names_live, lst, multi, api=None):
    """Decides the names layer per county and writes the manifest. Names are published only when NAMES_LIVE is true, the
    county is in NAMES_COUNTIES, its names passed every check and the removal list is fine (lst["err"] None); a
    removal-list problem withholds names in every county. A failed county keeps its last good files (restore_county).
    api (a dict): gets {fips: (shards, names)} for every county whose fresh names file is published here (the names API
    staging, NA4; a restored county isn't in it). Returns the overall status (the worst county's)."""
    if multi and lst["read"]:
        # No "matched" count with several counties: it covers only the counties that built this run, so two runs'
        # numbers subtracted would give one county's removals (mbC1b-2 review).
        print("removal list: read")   # S143: no entry count (see build_county's line)
    gerr = lst["err"]
    a.names_list_err = bool(gerr)
    LIVE_STATE["down"] = False   # one run's live-host stop (live_get) starts here
    key, m_live, entries = lst["key"] or None, False, []
    # S126A (A1, A3): the own-file mode this run may publish, worked out here from the run's whole list state and the
    # repo variable (own_want), never taken from the fragments. Every fragment with an own file must have been built in
    # exactly that mode; one that wasn't (a re-used fragment from an attempt with another variable value, a county job
    # whose gate disagreed, an unknown list state) means NO own file in any county this run: tax-parcel lines, never a
    # mix of modes and never a merged file next to a list entry.
    want = own_want(lst)
    built = [r.get("ownm") for r in results if not r.get("failed") and r.get("own")]
    own_fit = want is not None and all(type(x) is int and x == (1 if want == 2 else 0) for x in built)
    own_bad = own_none = 0   # own files that failed the assemble job's check; names counties built without one
    if built and not own_fit:
        print("::warning::map data: the county builds' ownership files don't all match this run's ownership mode (or "
              "the removal list's state isn't known), so no ownership file is published this run; the map shows "
              "tax-parcel lines")
    a.list_key = key if names_live and lst["read"] and not gerr else ""   # S66: the S3 publish compares live markers
    unsure = 0   # failed counties whose "none" isn't proven (live manifest unreadable, or the restore itself failed)
    shown = {"published": [0, 0], "not staged": [0, 0], "not listed": [0, 0], "not live": [0, 0]}   # [counties, parcels] (several counties)
    for r in results:
        cfg = r["cfg"]
        fips, pub, label = cfg["fips"], names_live and cfg["fips"] in names_fips, f"{cfg['name']} County: " if multi else ""
        if not r.get("failed") and not (r.get("ids_kind") == "all" and ids_list_ok(fips, r.get("ids"))
                                        and (not pub or r.get("names_b") is None
                                             or names_within(r["ids"], _loads(r["names_b"])))):
            # NA7a: no usable all-parcels index (empty, too short, or a fragment from before NA7a): the county failed,
            # so it keeps its last good copy (status restored / none, which map-alert reports). S46 C4: the same for an
            # index with duplicates or no more IDs than its names file, so one county never fails guard() for all.
            print(f"::warning::map data: {label}no usable all-parcels index this run; keeping its last good map data")
            for k in (r.get("base"), r.get("ov")):
                if k:
                    (out / k).unlink(missing_ok=True)
            r["failed"] = True
        if r.get("failed"):
            if m_live is False:
                try:
                    m_live = last_good(a.last_good)[0]
                except Exception as e:
                    print(f"::warning::map data: couldn't read the last good map data ({where(e)})")
                    m_live = None
            try:
                e, st = restore_county(m_live, a.last_good, out, cfg, key if pub and lst["read"] and not gerr else "")
                unsure += st == "none" and m_live is None
            except Exception as e2:
                unsure += 1
                print(f"::warning::map data: {label}couldn't restore its last good map data ({where(e2)}); no map data for it")
                for k in FILE_KEYS:
                    for p in out.glob(f"{k}-{fips}*"):
                        p.unlink()
                e, st = {"fips": fips, "name": cfg["name"], "bbox": list(cfg["bbox"]), "status": "none"}, "none"
            entries.append(e)
            continue
        e = {"fips": fips, "name": cfg["name"], "bbox": list(cfg["bbox"]), "base": r["base"], "overlays": r["ov"],
             "ids": None, "names": None, "own": None,
             "asof": {"parcels": r["asof"], "parcels_release": "V12", "dnr": r["dnr"], "basemap": a.protomaps_build}}
        if r.get("mfla"):   # MFL1: its overlays carry the merged open MFL areas (restores copy the entry with it)
            e["mfla"] = 1
        err = (gerr or r["err"]) if pub else None   # a county without names has nothing to withhold
        # Only an all-parcels index, names county or not, names withheld or not (NA7a; checked above).
        e["ids"], e["ids_kind"] = f"ids-{fips}.json", "all"
        write_json(out / e["ids"], r["ids"])
        if err:
            if r["err"] and not gerr:
                # A county's own names check failed. With several counties its words aren't printed next to the county
                # name (one could say a removed parcel was involved, which would place a removal in that county): only an
                # allowlisted, removal-free reason code (S92c, names_err_said), else "the names checks failed".
                print(f"::error::map data: {label}{names_err_said(r['err']) if multi else r['err']}. Names layer withheld"
                      f"{' for this county' if multi else ''}: no names file (every parcel shows Private).")
            st = "names-withheld"
        else:
            if pub and r["names_b"] is not None:
                # NA7bc: names are served only by the names API (no names file is ever written to the map data). The
                # county gets api: 1 (the client's gate, cleared by every names-off path) only when its shards pass
                # check_shards against the names that passed verify_names, and are handed to the staging (api); its
                # ownership file only with api.
                if handover(api, r, fips):
                    e["api"] = 1
                    e["api_run"] = run_tag()   # the names API run holding its shards (names-publish checks control serves it)
                    if key:
                        e["removals"] = key   # the removal-list version these names were built with (restore() matches it)
                    if r["own"] and r["own"].exists() and own_fit:
                        # C4: stamped only next to a passing check of this exact file, here, not only in its county job
                        if own_file_ok(r["own"]):
                            e["own"], e["ownv"] = f"own-{fips}.pmtiles", want
                            shutil.move(str(r["own"]), str(out / e["own"]))
                        else:
                            own_bad += 1
                    own_none += not e.get("own")
                if multi:
                    k = "published" if e.get("api") else "not staged"
                    shown[k] = [shown[k][0] + 1, shown[k][1] + r["shown"]]
                else:
                    print(f"names: {'served by the names API' if e.get('api') else 'not staged for the names API'}, "
                          f"{r['shown']} parcels")
            else:
                why = "not listed" if names_live else "not live"
                if multi:
                    shown[why] = [shown[why][0] + 1, shown[why][1] + r["shown"]]
                else:
                    print(f"names file: not published ({'not in NAMES_COUNTIES' if names_live else 'NAMES_LIVE is not true'}); "
                          f"{r['shown']} parcels would show a name")
            st = "names-withheld" if gerr else "ok"   # (only a county without names reaches here with gerr)
        e["status"] = st
        entries.append(e)
        r["names_b"] = None
    if own_bad:
        print(f"::warning::map data: the ownership file of {counties(own_bad)} failed its file check in the assemble job "
              "and isn't published (tax-parcel lines there)")
    # A county that serves names but got no ownership file this build (its self-test, tiling or file check failed, or
    # the modes didn't agree) draws tax-parcel lines. The build still says ok, so map-alert gets a fixed flag (never a
    # count): otherwise every county could lose its ownership lines with only warnings in the log.
    if own_none:
        emit_var("own_missing", 1)
        print("::notice::map data: a county that serves owner names has no ownership file this build (tax-parcel lines there)")
    # A4: owner merging is asked for (OWN_MERGE true) but this build's list state says unmerged. Fixed words, no count:
    # map-alert asks the owner to set the variable to false, after which it stays false (A7).
    if names_live and not gerr and want == 3 and os.environ.get(OWN_MERGE_VAR) == "true" and lst.get("read") is True \
            and lst.get("key"):
        emit_var("own_switch", 1)
        print("::notice::map data: ownership outlines are drawn per tax parcel this build although OWN_MERGE is true")
    if multi:
        # S92 (mbC1b-2): county counts only, never a named-parcel total. Names are served only by the rate-limited names
        # API (NA7bc: no public names file), and a total over the counties published this run changes when a names county
        # fails, is restored, or joins / leaves NAMES_COUNTIES: two runs' totals subtracted would give that county's
        # named count, which next to the public V12 roll is its removal count. Gating on "every names county is in the
        # sum" wouldn't help across a join or a leave, so no total is printed at all.
        if shown["published"][0]:
            print(f"names: for the names API in {counties(shown['published'][0])}")
        for k, why in (("not staged", "shards not handed to the names API"), ("not listed", "not in NAMES_COUNTIES"),
                       ("not live", "NAMES_LIVE is not true")):
            if shown[k][0]:
                print(f"names: not published for {counties(shown[k][0])} ({why})")
    # S92c: the county builds' warnings print whatever the removal list says; only the numeric totals and the gated()
    # lines (presence follows a removal-list problem in one county) wait for a list without problems.
    if multi:
        print_lines(results, len(getattr(a, "dry_results", None) or []) == len(results)
                    and all(x == "pass" for x in a.dry_results), totals=not gerr and not lst.get("dry_err"))
    # S92c: names health from the raw roll (removal-free, see names_thin): a NAMES_COUNTIES county whose public roll
    # names too few parcels is named by FIPS and counted in names_thin (map-alert) while names are live.
    thin = [r["cfg"] for r in results if not r.get("failed") and r.get("thin")]
    acked = {r["cfg"]["fips"]: bool(r.get("thin_ack")) for r in results if not r.get("failed") and r.get("thin")}
    a.thin_names = [c["name"] for c in thin]
    tn = sorted(c["fips"] for c in thin if names_live and c["fips"] in names_fips)
    if tn:
        ack = [c["fips"] for c in thin if c["fips"] in tn and acked.get(c["fips"])]
        print(f"::warning::names health: the public V12 roll names no parcel, or under {NAMES_THIN_SHARE:.0%} of the "
              f"parcel IDs, in NAMES_COUNTIES county FIPS {', '.join(tn)} (raw roll only, no removal list): check that "
              f"county's V12 owner fields; its parcels mostly read Private"
              + (f" (accepted as thin, NAMES_THIN_ACK: {', '.join(ack)})" if ack else ""))
        if len(tn) > len(ack):
            emit_var("names_thin", len(tn) - len(ack))
    # S92e: a NAMES_COUNTIES county whose raw roll names no parcel at all (every parcel reads Private there): a broken
    # names build, so map-alert puts names_none in the "Map data build failing" issue too, not only in names health.
    nn = sorted(r["cfg"]["fips"] for r in results if not r.get("failed") and r.get("no_names")
                and names_live and r["cfg"]["fips"] in names_fips)
    if nn:
        print(f"::error::names health: the public V12 roll names no parcel at all in NAMES_COUNTIES county FIPS "
              f"{', '.join(nn)} (raw roll only, no removal list): every parcel there reads Private; check that county's "
              f"V12 owner fields")
        emit_var("names_none", len(nn))
    if gerr:
        print(f"::error::map data: {gerr}. Names layer withheld in every county: no names file (every parcel shows "
              f"Private); the rest of the map data is fresh and the hours site still deploys.")
    # SW-Z: the statewide low-zoom archives from the county files now in out (fresh and restored alike). Never stops the
    # run: without them the page reads county files at every zoom, as before.
    for p in out.glob("low-*"):
        p.unlink()
    try:
        low = build_low(out, entries)
    except Exception as e:
        for p in out.glob("low-*"):
            p.unlink()
        low = None
        print(f"::warning::map data: no low-zoom archive this run ({where(e)}); the map reads county files at every zoom")
    # IN2: the CWD station list (statewide, in the manifest); its last good copy only if it's at most 7 days old.
    cwd = cwd_once(lambda: m_live if m_live else last_good(a.last_good)[0])
    files = {}
    for p in sorted(out.iterdir()):
        b = p.read_bytes()
        files[p.name] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    manifest = {"version": 2, "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "base": None, "overlays": None, "own": None, "low": low, "counties": entries, "files": files}
    if cwd:
        manifest["cwd"] = cwd
    write_json(out / "manifest.json", manifest)
    guard(out, names_ok=names_live and not gerr, names_fips=names_fips, build=[r["cfg"]["fips"] for r in results], lst=lst)
    print("sizes: " + ", ".join(f"{k} {v['bytes'] / 1e6:.2f} MB" for k, v in files.items()))
    print("counties: " + ", ".join(f"{e['name']} {e['status']}" for e in entries))
    a.finished = True   # the names API stages this run's counties (main()); not set if anything above raised
    sts = [e["status"] for e in entries]
    st = overall(sts, sure=not unsure)
    more = statuses_word(sts)
    if more:
        emit_var("status_words", more)
    if st == PARTIAL:
        print(f"::warning::map data: {counties(sum(s == 'none' for s in sts))} failed with no last good "
              f"copy (status none, no map data there); the other counties publish")
    elif st == "none" and unsure:
        emit_var("none_why", "unread")
        print("::warning::map data: a failed county's last good copy couldn't be read (it may still be live), so no map "
              "data is published this run; S3 keeps its last good copy")
    return st


LINE_KINDS = {"dry", "own-dry", "own", "own-tiles", "trusts"} | {f"trim-{n}" for n in TRIM}   # PL4g: the land trim counts
MAX_KEYS = {"entries", "pending"}   # the removal list's own counts: the same in every county, so not summed


def counties(n):
    return f"{n} count{'y' if n == 1 else 'ies'}"


def own_sizes(sizes):
    """The log lines of the own files' largest tiles (mbC2t), over counties [(name, {"own10": bytes, "all10": ...})]:
    own = the ownership file, all = with the county's parcel tiles at the same spot. The largest at each zoom with its
    county, and a warning naming the counties over LOW_TILE_MAX under FULL_Z. Sizes of public files: per tax parcel they
    don't follow the removal list at all, and shapes are merged by owner only while that list is empty (S126A)."""
    def top(k):
        big = [max(((d[f"{k}{z}"], n) for n, d in sizes if f"{k}{z}" in d), default=None) for z in (10, 11, 12)]
        return ", ".join(f"z{z} {x[0] / 1e6:.2f} MB ({x[1]})" for z, x in zip((10, 11, 12), big) if x) or "not measured"
    none = [n for n, d in sizes if not d]
    over = [n for n, d in sizes if low_over({int(k[3:]): v for k, v in d.items() if k.startswith("all")})]
    return (f"ownership tiles ({counties(len(sizes))}): largest {top('own')}; with the parcels: {top('all')}"
            + (f"\n::warning::ownership tiles: not measured in {counties(len(none))}" if none else "")
            + (f"\n::warning::map tiles: over {LOW_TILE_MAX / 1e6:.2f} MB under z{FULL_Z} (parcels + ownership in one tile) in "
               f"{', '.join(sorted(over))}: slow on a phone; raise LOW_KEEP" if over else ""))


def print_lines(results, all_pass=False, totals=True):
    """Several counties (finish()): the county builds' warnings as they are; the ownership counts of the counties
    that built ownership lines as totals (removal-free fields only, OWN_LOG_FIELDS: that set of counties changes from run
    to run, so a removal-dependent total would give one county's removals by subtraction, S92); and the names-dry-run / ownership-dry-run
    counts as totals only when every built county passed (all_pass), else no numbers: a total over just the counties
    that passed could be subtracted from another run's to give one county's counts (mbC1b-2 review)."""
    tot, mv, trim, sizes, trusts = {}, [0, 0], {}, [], {}
    for r in results:
        for ln in r.get("lines") or []:
            if isinstance(ln, str):
                print(ln)
                continue
            if str(ln.get("k")).startswith("trim-"):   # PL4g: removal-free (tax-roll class only), so totalled whatever totals says
                t = trim.setdefault(ln["k"][5:], dict.fromkeys(TRIM_STATS, 0))
                for k in TRIM_STATS:
                    t[k] += ln.get(k, 0)
                continue
            if ln.get("k") == "trusts":   # LA3a: removal-free too (the raw roll)
                for k, v in ln.items():
                    if k != "k":
                        trusts[k] = trusts.get(k, 0) + v
                continue
            if ln.get("k") == "own":   # PL3: removal-free (public shapes only), so warned whatever totals says
                mv[0] += ln.get("gridcoarse", 0)
                mv[1] += ln.get("gridunmoved", 0)
            if ln["k"] == "gated":
                if totals:
                    print(ln["s"])
                continue
            if not totals:
                continue
            if ln["k"] == "own-tiles":
                sizes.append(((r.get("cfg") or {}).get("name") or "?", {k: v for k, v in ln.items() if k != "k"}))
                continue
            t = tot.setdefault(ln["k"], {"counties": 0})
            t["counties"] += 1
            for k, v in ln.items():
                if k != "k":
                    t[k] = max(t.get(k, 0), v) if k in MAX_KEYS else t.get(k, 0) + v
    if "own" in tot:
        print(f"ownership lines ({counties(tot['own']['counties'])}, totals): {own_line(tot['own'])}")
        if tot["own"].get("publoose"):
            print(f"::warning::ownership lines: {tot['own']['publoose']} public parcels left unmerged this build "
                  f"(their union failed or timed out); they show as tax parcels until the next build")
        if tot["own"].get("polenobudget"):
            print(f"::warning::ownership lines: {tot['own']['polenobudget']} public poles near water not moved this build "
                  f"(over the DRY_WORK budget); those on the water were dropped")
        if tot["own"].get("gridfail"):
            print(f"::warning::ownership lines: {tot['own']['gridfail']} public land label grid groups / points skipped this "
                  f"build; those public shapes show only their pole labels until the next build")
    if sizes:
        print(own_sizes(sizes))
    if trusts:
        print("land trusts found on the tax roll (parcels, totals): " + ", ".join(f"{k} {n}" for k, n in trusts.items()))
    for name in TRIM:
        if name in trim:
            print(f"land trim (totals): {trim_line(name, trim[name])}")
            w = trim_warn(name, trim[name])
            if w:
                print(w)
    if mv[0] or mv[1]:
        print(f"::warning::public land label grid: {mv[0]} nodes moved on the coarse ring only and {mv[1]} not moved this "
              f"build (over PUB_GRID_MOVES); views there may miss a public label until the next build")
    for k in ("own-dry", "dry"):
        if k in tot and not all_pass:
            print(f"{'ownership' if k == 'own-dry' else 'names'} dry run: PASS in {counties(tot[k]['counties'])}; "
                  f"counts are printed only when every built county passes. Not published.")
            del tot[k]
    if "own-dry" in tot:
        print(f"ownership dry run ({counties(tot['own-dry']['counties'])}, totals): PASS. {own_line(tot['own-dry'])}. "
              f"Not published.")
    if "dry" in tot:
        d = tot["dry"]
        # S92: no named, Private or names-file size total: summed over the counties built this run (a build list that
        # changes by one county gives that county's numbers by subtraction, whatever all_pass says), they follow its
        # removals. The removal list's own counts are statewide; IDs on several rows come from the roll alone.
        print(f"names dry run ({counties(d['counties'])}, totals): PASS. Removal list {d['entries']} entries "
              f"(removals and decoys are mixed in it and can't be told apart), {d['pending']} pending decoy sets; "
              f"{d['dup_ids']} IDs on several rows ({d['dup_hidden']} disagree: no name). Not published.")


def line_ok(x):
    """A fragment's carried log item: a warning string, or a counts dict of a known kind with only integer values."""
    if isinstance(x, dict) and x.get("k") == "gated":   # S92c: a warning string whose presence follows the list
        return set(x) == {"k", "s"} and isinstance(x["s"], str)
    return isinstance(x, str) or (isinstance(x, dict) and x.get("k") in LINE_KINDS
                                  and all(isinstance(v, int) and not isinstance(v, bool) for k, v in x.items() if k != "k"))


# ---------- The matrix (card mbC1b) ----------
# map-data.yml builds each county in its own job (write_fragment -> a "fragment" folder the job uploads to the private
# S3 prefix build/runs/<run id>/<fips>/ with tools/mapdata_s3.py), then one assemble job pulls them back and runs the
# same finish() as the one-job build: per-county fallback, the names decision, the manifest and guard(). The fragment
# holds the county's tiles, ids.json, and (only when owner names are live for it and passed every check) names.json +
# own.pmtiles; fragment.json (counts, as-of dates, removal-list state) is written last, so a half-written fragment is
# never read. A missing or malformed fragment = that county's build failed.
FRAG_RE = re.compile(r"(base|overlays)-\d{3}\.pmtiles|ids\.json|names\.json|own\.pmtiles|shards\.json|fragment\.json")


def run_tag():
    """This run attempt, "<GITHUB_RUN_ID>-<GITHUB_RUN_ATTEMPT>" ("local-1" outside Actions). A fragment records it; the
    assemble job uses only fragments of this run (any attempt up to this one, see attempt_of() and reuse_ok())."""
    return f"{os.environ.get('GITHUB_RUN_ID') or 'local'}-{os.environ.get('GITHUB_RUN_ATTEMPT') or '1'}"


def attempt_of(tag):
    """The attempt number of a fragment's run tag if it's this run's, at this attempt or an earlier one; else None."""
    rid, att = run_tag().rsplit("-", 1)
    m = re.fullmatch(r"(.+)-(\d{1,4})", str(tag or ""))
    if not m or m.group(1) != rid or not att.isdigit() or int(m.group(2)) > int(att):
        return None
    return int(m.group(2))


class NoProof(Fail):
    """No county fragment of this run attempt arrived while owner names are live for a built county (the re-run county
    jobs delivered nothing, or only the assemble job was re-run, whose job list has no county job and so refuses every
    earlier fragment): nothing read the current removal list, so the assemble job publishes nothing new (S3 keeps its
    last good copy; mbC1b-2). refused: how many earlier-attempt fragments were refused before it stopped."""
    refused = 0

    @classmethod
    def with_refused(cls, n, msg):
        e = cls(msg)
        e.refused = n
        return e


def reuse_ok(r, lst, fresh_keys, any_fresh):
    """Re-runs (mbC1b-2): may the assemble job use a fragment its run wrote in an EARLIER attempt (a county job that
    wasn't re-run)? Its owner names and ids were built against the removal list as that job read it, which may be older
    than this attempt's. With a county job in this attempt: only if that attempt's county jobs all read the list and got
    exactly this fragment's version (fresh_keys == {its key}), or the fragment doesn't depend on the list at all
    (list_free: no names / ownership file, an all-parcels ids file, no names-check error). With no county job in this
    attempt (the re-run county jobs delivered nothing; read_fragments never gets here for an assemble-only re-run, whose
    job list counts as unknown): only a fragment without owner-derived files; main() stops (NoProof) rather than publish
    or drop names it can't check. A refused fragment = that county wasn't built (restore_county: names only if proven
    against this attempt's list)."""
    plain = r.get("names_b") is None and r.get("own") is None and r.get("shards") is None
    if any_fresh:
        # Same version as this attempt's read; a fragment that doesn't depend on the list; or, when this attempt read no
        # single version (no list yet, unreadable, or it changed: names are withheld everywhere then), any fragment
        # without owner-derived files.
        return (bool(lst.get("read")) and fresh_keys == {str(lst.get("key") or "")}) or list_free(r) \
            or (not fresh_keys and plain)
    return plain


def list_free(r):
    """Nothing in this fragment depends on the removal list: not a names county when it was built ("pub" false: since
    NA7a every county's ids file is an all-parcels one, so the ids kind no longer tells), no names / ownership file, an
    all-parcels ids file and no names-check error. Its own list state is ignored when it's reused."""
    return (not r.get("pub") and r.get("names_b") is None and r.get("own") is None and r.get("shards") is None
            and r.get("ids_kind") == "all" and not r.get("err"))


def write_fragment(a, cfg, frag, work, supp, names_live, names_fips, multi):
    """Matrix job: build one county into frag/ for the assemble job. Never raises for a county failure (the fragment then
    says failed and the assemble job keeps the county's last good map data). Removal-list problems go into the fragment
    and are printed once by the assemble job, never in this county's log."""
    shutil.rmtree(frag, ignore_errors=True)
    frag.mkdir(parents=True)
    pub = names_live and cfg["fips"] in names_fips
    errs, dry_errs = [], []
    if a.simulate == "source":
        print("::warning::map data: DRY RUN, simulated source failure: this county isn't built")
        results = [{"cfg": cfg, "failed": True}]
        if a.names_dry_run:
            a.dry_results.append("fail")
    else:
        results, errs, dry_errs = build_parts(a, [cfg], names_fips, frag, work, supp, names_live, multi)
    r = results[0]
    fr = {"v": 1, "run": run_tag(), "fips": cfg["fips"], "name": cfg["name"], "failed": bool(r.get("failed")), "pub": pub,
          "list": list_state(a, supp, errs, results), "dry_errs": sorted(set(dry_errs)),
          "dry": (a.dry_results[-1] if a.dry_results else "fail") if a.names_dry_run else None}
    if not r.get("failed"):
        fr.update(asof=r["asof"], dnr=r["dnr"], base=r["base"], ov=r["ov"], err=r["err"], st=r["st"], shown=r["shown"],
                  lines=r.get("lines") or [], ids_kind=r.get("ids_kind"), mfla=bool(r.get("mfla")), thin=bool(r.get("thin")),
                  thin_ack=bool(r.get("thin_ack")), no_names=bool(r.get("no_names")))
        if r["ids"] is not None:
            write_json(frag / "ids.json", r["ids"])
        if pub and r["names_b"] is not None:
            (frag / "names.json").write_bytes(r["names_b"])
            if r["own"] and r["own"].exists() and r.get("ownm") in (0, 1):
                shutil.move(str(r["own"]), str(frag / "own.pmtiles"))
                fr["ownm"] = r["ownm"]   # S126A: the mode this own file was built in (1 merged, 0 unmerged)
            if r.get("shards") and r["shards"].exists():   # names API shards (NA4): owner-derived like names.json
                shutil.move(str(r["shards"]), str(frag / "shards.json"))
        r["names_b"] = None
    # The exact files this attempt wrote: the assemble job refuses a fragment folder with anything else in it.
    fr["files"] = sorted(p.name for p in frag.iterdir() if p.name != "fragment.json")
    write_json(frag / "fragment.json", fr)
    # No file count: a county whose names were withheld has fewer files, and its public log must read like the others.
    print(f"fragment: {'build failed (the assemble job keeps the last good map data)' if fr['failed'] else 'built'}")
    return fr


def _read_one(d, cfg, out):
    """One county's fragment from d/<fips>/: (result, removal-list state, dry, dry_errs). Raises on anything unexpected."""
    fips, fd = cfg["fips"], d / cfg["fips"]
    fr = json.loads((fd / "fragment.json").read_text(encoding="utf-8"))
    base, ov = f"base-{fips}.pmtiles", f"overlays-{fips}.pmtiles"
    allowed = {"fragment.json", "ids.json", "names.json", "own.pmtiles", "shards.json", base, ov}
    if not isinstance(fr, dict) or fr.get("v") != 1 or attempt_of(fr.get("run")) is None or fr.get("fips") != fips \
            or not isinstance(fr.get("list"), dict) or not all(line_ok(x) for x in fr.get("lines") or []) \
            or any(p.name not in allowed for p in fd.iterdir()) or not isinstance(fr.get("files"), list) \
            or sorted(p.name for p in fd.iterdir() if p.name != "fragment.json") != sorted(fr["files"]):
        raise Fail("a county fragment is malformed")
    lst, dry, dry_errs = fr["list"], fr.get("dry"), [str(x) for x in fr.get("dry_errs") or []]
    old = attempt_of(fr.get("run")) != attempt_of(run_tag())
    if fr.get("failed"):
        return {"cfg": cfg, "failed": True, "old": old}, lst, dry, dry_errs
    if fr.get("base") != base or fr.get("ov") != ov:
        raise Fail("a county fragment is malformed")
    ids = json.loads((fd / "ids.json").read_text(encoding="utf-8")) if (fd / "ids.json").is_file() else None
    if ids is not None and not (isinstance(ids, list) and all(isinstance(x, str) for x in ids)):
        raise Fail("a county fragment is malformed")
    if ids is None and not fr.get("err") and not lst.get("err"):   # a county built without problems always has its ids
        raise Fail("a county fragment is malformed")
    if (fd / "shards.json").is_file() and not (fd / "names.json").is_file():   # shards only ever come with a names file
        raise Fail("a county fragment is malformed")
    for k in (base, ov):
        shutil.move(str(fd / k), str(out / k))
    st = fr.get("st")
    r = {"cfg": cfg, "old": old, "asof": fr.get("asof"), "dnr": fr.get("dnr"), "base": base, "ov": ov, "err": fr.get("err"),
         "st": st if isinstance(st, dict) else None, "shown": int(fr.get("shown") or 0), "ids": ids,
         "names_b": (fd / "names.json").read_bytes() if (fd / "names.json").is_file() else None,
         "own": fd / "own.pmtiles" if (fd / "own.pmtiles").is_file() else None,
         # S126A: exactly the int 1 or 0 next to an own file; anything else reads None (finish() then publishes no own
         # file in any county)
         "ownm": fr.get("ownm") if type(fr.get("ownm")) is int and fr.get("ownm") in (0, 1)
         and (fd / "own.pmtiles").is_file() else None,
         "shards": fd / "shards.json" if (fd / "shards.json").is_file() else None,
         "lines": list(fr.get("lines") or []), "pub": fr.get("pub") is not False,
         "mfla": fr.get("mfla") is True,
         "thin": fr.get("thin") is True, "thin_ack": fr.get("thin_ack") is True,   # S92c / M3: raw roll only
         # S92e: raw roll only. A fragment without no_names (or with anything but True) reads False: that county
         # isn't counted in names_none this run (names_thin still flags a roll with no names, from thin)
         "no_names": fr.get("no_names") is True,
         "ids_kind": "all" if fr.get("ids_kind") == "all" else None}   # a names index is never published (NA7a)
    return r, lst, dry, dry_errs


def read_ran(path, cos):
    """The counties whose matrix job ran in THIS run attempt, from the job names the assemble job listed through the
    Actions API (one per line, e.g. "map / county Monroe"; mbC1b-2 review). None if the list is missing or unreadable:
    then every county counts as having run, so no earlier attempt's fragment stands in for a county job that may have
    run and failed to deliver (fail closed)."""
    if not path or not Path(path).is_file():
        return None
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    by_name = {c["name"].upper(): f for f, c in cos.items()}
    ran = set()
    for ln in lines:
        m = re.search(r"(?:^|/ )county (.+)$", ln.strip())
        if m and m.group(1).strip().upper() in by_name:
            ran.add(by_name[m.group(1).strip().upper()])
    return ran or None   # a list without any county job is unknown too (renamed jobs, an API change): fail closed


def read_fragments(d, todo, out, names_live=True, ran=None):
    """Assemble job: every county's fragment, checked (only expected file names, the right county, this run). A missing
    or malformed one = that county's build failed, and so is one from an earlier attempt that reuse_ok() refuses or whose
    county job ran again in this attempt (ran: read_ran(); None = unknown = every county ran). Moves the tiles into out.
    Returns (results, lists, dry, dry_errs, rerun, refused): rerun = only earlier attempts' fragments arrived (the
    re-run county jobs delivered no fragment; an assemble-only re-run refuses them all, see read_ran); refused = how many earlier-attempt
    fragments were refused. Raises NoProof (see reuse_ok)."""
    got = {}
    for cfg in todo:
        try:
            got[cfg["fips"]] = _read_one(d, cfg, out)
        except Exception as e:
            got[cfg["fips"]] = e
    new = [g[1] for g in got.values() if not isinstance(g, Exception) and not g[0].get("old")]
    rerun = not new and any(not isinstance(g, Exception) for g in got.values())
    keys = {str(x.get("key") or "") for x in new}
    fresh_keys = keys if len(keys) == 1 and all(x.get("read") for x in new) else set()
    results, lists, dry, dry_errs, refused = [], [], [], [], 0
    # Earlier-attempt fragments whose county job ran again in this attempt: refused whatever comes first in the loop
    # (counted here too, so a NoProof stop below still reports them).
    reran = {f for f, g in got.items() if not isinstance(g, Exception) and g[0].get("old") and (ran is None or f in ran)}
    for cfg in todo:
        g, fips = got[cfg["fips"]], cfg["fips"]
        reran.discard(fips)
        if not isinstance(g, Exception) and g[0].get("old"):
            # An earlier attempt's fragment (its county job wasn't re-run, as far as we know).
            if ran is None or fips in ran:
                # Its job ran in this attempt (or we can't tell) but delivered no fragment: never stand in for it.
                print(f"::warning::map data: {cfg['name']} County: its job ran in this run attempt"
                      f"{'' if ran is not None else ' (or the job list was unavailable)'} but delivered no fragment; "
                      f"keeping its last good map data")
                g, refused = None, refused + 1
            elif g[0].get("failed"):
                # Adds nothing (not even its removal-list state, which could only be older).
                print(f"::warning::map data: {cfg['name']} County: its build failed in an earlier run attempt and its job "
                      f"wasn't re-run; keeping its last good map data")
                g = None
            elif not reuse_ok(g[0], g[1], fresh_keys, bool(new)):
                if rerun:
                    raise NoProof.with_refused(refused + len(reran), "no county fragment from this run attempt arrived, so the owner names in the earlier "
                                  "attempt's fragments can't be checked against the current removal list"
                                  if names_live else
                                  "no county fragment from this run attempt arrived and the earlier attempt's fragments "
                                  "hold owner names, which NAMES_LIVE (now off) no longer allows")
                print(f"::warning::map data: {cfg['name']} County: its fragment is from an earlier run attempt that read "
                      f"another removal-list version; keeping its last good map data")
                g, refused = None, refused + 1
        if isinstance(g, tuple):
            r, lst, dr, de = g
            if not (r.get("old") and new and list_free(r)) or lst.get("err"):
                # A reused list-free fragment's clean list read is only stale; its list ERROR still withholds names
                # everywhere (an entry that matches no parcel is only seen by the county it names).
                lists.append(lst)
            dry_errs += de
        else:
            if isinstance(g, Exception):
                why = "no fragment from its matrix job" if not (d / fips / "fragment.json").is_file() else where(g)
                print(f"::warning::map data: {cfg['name']} County: {why}; keeping its last good map data")
            for k in (f"base-{fips}.pmtiles", f"overlays-{fips}.pmtiles"):
                (out / k).unlink(missing_ok=True)
            r, dr = {"cfg": cfg, "failed": True}, "fail"
        results.append(r)
        dry.append(dr or "fail")
    return results, lists, dry, dry_errs, rerun, refused


def _list_count(lists, k):
    """Pure: the largest of the county jobs' removal-list count k (entries / pending: the same list, so the same number
    in every job that read it), 0 with no list state at all (the list is then not "read" either), None when any of them
    isn't a plain non-negative int."""
    vals = [x.get(k) for x in lists]
    if any(type(v) is not int or v < 0 for v in vals):
        return None
    return max(vals, default=0)


def merge_lists(a, lists, results):
    """The removal-list state of the whole run from the county jobs' (each read the list itself). One version for every
    county or the names layer waits (a list that changed between county jobs can't be matched to one version); any
    county's problem is every county's (ListFail rule: no county singled out)."""
    keys = {str(x.get("key") or "") for x in lists if x.get("read")}
    errs = sorted({str(x["err"]) for x in lists if x.get("err")})
    if len(keys) > 1:
        errs.insert(0, "removal list: it changed while the counties were being built, so no single version can be "
                       "matched (the next run publishes names again)")
    sim = "simulated removal-list failure (dry run)" if a.simulate == "privacy" else None
    return {"read": bool(lists) and all(x.get("read") for x in lists), "key": next(iter(keys)) if len(keys) == 1 else "",
            "err": sim or (errs[0] if errs else None),
            # S126A (A1): the whole list's counts as every county job counted them. A fragment whose list state has no
            # plain int count makes them unknown (None): own_want() then allows no own file, never "empty".
            "entries": _list_count(lists, "entries"), "pending": _list_count(lists, "pending"),
            "matched": sum(int(r["st"].get("matched") or 0) for r in results if r.get("st"))}




def emit_var(name, value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def emit(status):
    print(f"map data status: {status}")
    for var, line in (("GITHUB_OUTPUT", f"map_status={status}\n"), ("GITHUB_STEP_SUMMARY", f"Map data: **{status}**\n")):
        if os.environ.get(var):
            with open(os.environ[var], "a", encoding="utf-8") as f:
                f.write(line)


def dry_by_county(todo, dry, list_err):
    """Pure: the names dry run's one word per county (county-rollout Gate 4 needs a pass / fail for each candidate,
    including counties not yet in NAMES_COUNTIES; every built county is dry-run). No counts: with several counties those
    stay totals (print_lines). A removal-list problem (ListFail: e.g. an entry that matches no parcel, seen only by the
    county it names) fails EVERY county here, so the words never show which county a removal is in."""
    words = ", ".join(f"{c['name']} {'fail' if list_err or d != 'pass' else 'pass'}" for c, d in zip(todo, dry))
    return f"names dry run by county: {words}" + (" (a removal-list problem fails every county)" if list_err else "")


def dry_thin_line(names):
    """S92c: the names dry run's names-health line (Gate 4): the built counties whose public V12 roll names no parcel or
    under NAMES_THIN_SHARE of its parcel IDs (names_thin: the raw roll only, never the removal list)."""
    return (f"names dry run: thin raw roll (no owner name, or names on under {NAMES_THIN_SHARE:.0%} of parcel IDs, "
            f"public roll only): {', '.join(sorted(names)) if names else 'none'}")


def emit_dry(result):
    print(f"names dry run: {result}")
    for var, line in (("GITHUB_OUTPUT", f"names_dry_run={result}\n"),
                      ("GITHUB_STEP_SUMMARY", f"Names dry run (nothing published): **{result}**\n")):
        if os.environ.get(var):
            with open(os.environ[var], "a", encoding="utf-8") as f:
                f.write(line)


def pick_counties(cos, build_list, want):
    """Pure: the county configs to build: --counties (comma-separated FIPS codes or names) or the list's build."""
    out = []
    for w in [x.strip() for x in (want or "").split(",") if x.strip()] or build_list:
        c = cos.get(w) or next((c for c in cos.values() if c["name"].upper() == w.upper()), None)
        if not c:
            raise Fail("--counties: a county isn't in data/map-counties.json")
        if c not in out:
            out.append(c)
    return out


def fallback(a, out, key, names_fips, names_live, e, lst=None):
    """The build stopped before any county could be published: put the whole deployed (last good) set back. lst: this
    run's removal-list state when it is known (S126A: restore() keeps an own file only in the mode it allows). Returns
    the status."""
    print(f"::warning::map data: the build failed ({where(e)}). The hours site still deploys; "
          f"restoring the last good map data from the live site.")
    try:
        status = restore(a.last_good, out, key, names_fips=names_fips, lst=lst)
        guard(out, names_ok=names_live and bool(key), names_fips=names_fips, lst=lst)
        m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        print(f"restored the map data built {m.get('built')} ({len(m['files'])} files, each checked by sha256)")
        return status
    except Exception as e2:
        print(f"::warning::map data: couldn't restore the last good map data ({where(e2)}); publishing none")
        # map-alert: "couldn't be read", not "there was no last good copy" (MAP-UNBLOCK-2); a 404 on the live manifest
        # really is no copy.
        missing = isinstance(e2, urllib.error.HTTPError) and e2.code == 404 and str(e2.url or "").endswith("manifest.json")
        if not missing:
            emit_var("none_why", "unread")
        shutil.rmtree(out, ignore_errors=True)
        return "none"


def read_list(path):
    """(parsed removal list or None, read error or None). Never prints it."""
    if path and Path(path).is_file():
        try:
            return json.loads(Path(path).read_text(encoding="utf-8")), None
        except ValueError:
            return None, "removal list: not valid JSON"
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--counties", default="")      # comma-separated FIPS or names; default: build in data/map-counties.json
    ap.add_argument("--out", default=str(ROOT / "dist" / "map" / "data"))
    ap.add_argument("--cache", default="")         # Actions-cached: basemap + DNR layers only
    ap.add_argument("--work", default="")          # scratch: raw V12 (has names); never cached, deleted after
    ap.add_argument("--suppressions", default="")  # $RUNNER_TEMP/suppressions.json, or missing
    ap.add_argument("--removals-key", default="")  # list_version_key() of that list ("" if not read; S71)
    ap.add_argument("--names-live", default="false")
    ap.add_argument("--protomaps-build", default="")
    ap.add_argument("--last-good", default=LIVE)   # the deployed map data, restored after a source failure
    ap.add_argument("--simulate", default="")      # dry run (workflow_dispatch): source | privacy | none
    ap.add_argument("--names-dry-run", default="false")   # workflow_dispatch: build + check names as if live, publish none
    # The matrix (mbC1b): --matrix prints the county list for the county jobs; --fragment DIR builds one county
    # (--counties) into DIR for the assemble job; --assemble DIR turns every county's fragment into --out (the full set
    # tools/mapdata_s3.py publishes to S3).
    ap.add_argument("--matrix", action="store_true")
    ap.add_argument("--fragment", default="")
    ap.add_argument("--assemble", default="")
    ap.add_argument("--ran-file", default="")   # assemble: job names of this run attempt (Actions API), see read_ran()
    # Names API staging (NA4): with names live, the shards + sections.json + plan.json for tools/names_publish.py go here
    # (outside the map data; never served, never an artifact).
    ap.add_argument("--names-api", default="")
    # S66 (SecOps): the removal-list version this run built (or restored) names against, written to this file for the S3
    # publish step ("" when names aren't live or the list wasn't usable). The manifest's "removals" keys are this same
    # value, so the file holds nothing that isn't public; it's never printed or an output.
    ap.add_argument("--list-key-file", default="")
    a = ap.parse_args()
    cos, build_list, names_list = load_counties()
    if a.matrix:
        print("matrix=" + json.dumps([{"fips": f, "name": cos[f]["name"]} for f in build_list], separators=(",", ":")))
        return
    if IDS_MIN_ERR:   # NA7af: never fall back to a weaker ids minimum silently
        raise Fail(f"the county-sized ids minimums couldn't be worked out ({IDS_MIN_ERR}): check data/map-counties.json "
                   f"and data/wi-counties.json")
    a.names_dry_run = a.names_dry_run.strip().lower() == "true"
    a.dry_results = []
    a.simulate = a.simulate.strip().lower()
    if a.simulate == "none":
        a.simulate = ""
    if a.simulate not in SIMULATE:
        raise Fail("--simulate must be source, privacy or none")
    if a.simulate:
        print(f"::warning::map data: DRY RUN, simulating a {a.simulate} failure")
    todo, names_fips = pick_counties(cos, build_list, a.counties), set(names_list)
    names_live = a.names_live.strip().lower() == "true"
    if not re.fullmatch(r"\d{8}", a.protomaps_build):
        raise Fail("PROTOMAPS_BUILD must look like 20261201")
    if a.fragment and a.assemble:
        raise Fail("--fragment and --assemble are separate jobs")
    if not a.assemble and not (a.cache and a.work):
        raise Fail("--cache and --work are needed to build")
    mode = "county job" if a.fragment else "assemble" if a.assemble else "build"
    print(f"map data ({mode}): {len(todo)} county build(s): {', '.join(c['name'] for c in todo)}; owner names "
          f"{'live' if names_live else 'off'} (NAMES_COUNTIES: {', '.join(cos[f]['name'] for f in names_list) or 'none'})")

    if a.fragment:
        if len(todo) != 1:
            raise Fail("--fragment builds exactly one county (--counties)")
        work = Path(a.work)
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        supp, a.read_err = read_list(a.suppressions)
        try:
            # S92: the CI paths (--fragment, --assemble) always log as with several counties (multi): no per-county
            # ownership, names, named or matched-removal count is printed even when the build list holds one county; its
            # numbers come out only as the assemble job's totals (print_lines / finish), under the same rules.
            write_fragment(a, todo[0], Path(a.fragment), work, supp, names_live, names_fips, True)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return

    out = Path(a.out)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    if a.names_api:
        shutil.rmtree(a.names_api, ignore_errors=True)   # never a stale staging folder: no plan.json = nothing to publish
    a.api = {} if a.names_api and names_live else None
    if a.assemble:
        multi, lst = True, None   # S92: as the county jobs (see --fragment above)
        try:
            results, lists, a.dry_results, dry_errs, rerun, refused = read_fragments(
                Path(a.assemble), todo, out, names_live, read_ran(a.ran_file, cos))
            if refused:
                emit_var("refused", refused)
            lst = dict(merge_lists(a, lists, results), dry_err=bool(dry_errs))
            a.dry_list_err = bool(dry_errs)
            if rerun:
                # No county fragment of this attempt: no county job of this attempt read the removal list, so no names
                # (fresh, or kept from the deployed copy) can be proven against it (mbC1b-2). While names are live for a
                # built county, publish nothing new rather than drop its names.
                if names_live and any(c["fips"] in names_fips for c in todo):
                    raise NoProof("no county fragment from this run attempt arrived, so nothing read the current removal "
                                  "list while owner names are live")
                lst["key"] = ""
            print_dry_errs(dry_errs)
            if a.simulate == "source":
                raise Fail("simulated source failure (dry run)")
            if all(r.get("failed") for r in results):
                raise Fail("every county's build failed")
            status = finish(a, results, names_fips, out, names_live, lst, multi, getattr(a, "api", None))
        except NoProof as e:
            if e.refused:
                emit_var("refused", e.refused)
            # Not a crash (mbC1b-2 review): its own status, no map data, S3 keeps its last good copy (the kill-switch
            # deletes still run there while names are off).
            print(f"::error::map data: {e}: publishing nothing new (S3 keeps the last good map data). Re-run all jobs "
                  f"of the latest failing run.")
            shutil.rmtree(out, ignore_errors=True)
            status = "no-proof"
        except Exception as e:
            ok = lst and names_live and lst["read"] and not lst["err"]
            a.list_key = lst["key"] if ok else ""
            status = fallback(a, out, a.list_key, names_fips, names_live, e, lst)
    else:
        work = Path(a.work)
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        supp, a.read_err = read_list(a.suppressions)
        try:
            status = build_all(a, todo, names_fips, out, work, supp, names_live)
        except Exception as e:
            shutil.rmtree(work, ignore_errors=True)
            key = a.removals_key if names_live and supp is not None and not a.read_err else ""
            a.list_key = key
            status = fallback(a, out, key, names_fips, names_live, e, list_state(a, supp, [], []))
        shutil.rmtree(work, ignore_errors=True)
    emit(status)
    cwd_mark_skipped()   # IN2: cwd_status is never empty when map_data.py ran to the end
    if a.list_key_file:   # S66: for the S3 publish step's list check (empty = unknown: it fails closed)
        Path(a.list_key_file).write_text(getattr(a, "list_key", "") or "", encoding="utf-8")
    # Names API (NA4), names live: the counties whose fresh names file this run publishes (finish()); a county restored
    # from its last good copy inside finish() is left out for that week (its old shards were built against an older
    # removal list, and the publisher can't read them back), the safe direction. A removal-list problem, or a whole-set
    # restore that had to drop the names markers, withdraws every county; anything else that
    # publishes no new map data (a crash, no-proof, a whole-set restore that kept its names, none) leaves the live run's
    # shards as they are, but the names served check (pages.yml names-served) withdraws them unless control serves the
    # run that marked each county and every marker carries this run's removal-list version (PR 85, S66).
    if getattr(a, "finished", False):
        withdraw = "removal-list problem" if getattr(a, "names_list_err", True) else ""
    elif status == "restored-no-names":
        withdraw = "restored without names"
    else:
        withdraw = None   # nothing new published: the live run's shards stay
    if a.api is not None and withdraw is not None:
        try:
            write_names_api(Path(a.names_api), run_tag(), dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            a.api, withdraw, [c["fips"] for c in todo if c["fips"] in names_fips],
                            getattr(a, "list_key", "") or "")
        except Exception as e:
            shutil.rmtree(a.names_api, ignore_errors=True)
            emit_var("names_missing", sum(c["fips"] in names_fips for c in todo) if not withdraw else 0)
            # Fail closed (PR 85 review): the live names API run was built with an older removal list, so it must not
            # keep serving. This run's manifest loses every marker (its counties read Private) and names-publish
            # withdraws the names API (control off) on names_failclosed=1.
            emit_var("names_failclosed", 1)   # first: if the unmark below fails, names-publish still withdraws
            n = unmark_all(out)
            print(f"::warning::names API: nothing staged this run ({where(e)}); fail closed: {n} county marker(s) "
                  f"removed from this run's map data and the names API is withdrawn, so every parcel reads Private "
                  f"until a run stages names again")
    a.api = None
    if a.names_dry_run:
        if len(a.dry_results) < len(todo):
            print("::error::names dry run: FAILED: the map build stopped before the names could be built and checked.")
        elif len(todo) > 1:
            print(dry_by_county(todo, a.dry_results, getattr(a, "dry_list_err", False)))
        if getattr(a, "finished", False):   # S92c: county-rollout Gate 4 records this with each county's pass / fail
            print(dry_thin_line(a.thin_names))
        emit_dry("pass" if len(a.dry_results) == len(todo) and all(x == "pass" for x in a.dry_results) else "fail")


if __name__ == "__main__":
    try:
        main()
    except Fail as e:
        print(f"::error::map data: {e}")
        sys.exit(1)
    except Exception as e:   # never print the message: it could quote data
        tb = traceback.extract_tb(e.__traceback__)[-1]
        print(f"::error::map data failed: {type(e).__name__} at {Path(tb.filename).name}:{tb.lineno}")
        sys.exit(1)
