# AGENTS.md: driving Biome Brain without a human

This file is for coding agents. It is the short, machine-first path. Humans
read `README.md` and use the web GUI (`biome-brain gui`).

Biome Brain turns GIS layers into Arma Reforger / Enfusion vegetation density
masks. It can also make World Editor object-import CSVs. It is a Python CLI.
Everything below runs headless. It uses no browser and no terminal prompts.

## Install

```bash
python -m venv .venv && .venv/bin/pip install -e .      # needs GDAL/PROJ (brew install gdal)
.venv/bin/pip install -e '.[objects]'                   # add Overture building export (duckdb)
```

All commands are `biome-brain <cmd>` (entry point `biome_brain.cli:main`). Add
`--help` to any subcommand for its flags.

## The scriptable path (no prompts)

0. **Big downloads need consent.** Over 20 MB in all, a command does not
   start to download by itself. It prints the file, its source, its size, the
   target folder and the command to allow it, and exits with code **77**. Ask
   the person, then run the same command with `--allow-downloads` (on `run`,
   `run-full`, `bundle-full`, `fetch`, `trees`, `lidar-canopy`, `wizard`).
   - What is on the PC is never asked about. A Geofabrik extract older than
     `cache_days` is used as it is, with a note; the flag fetches a new one.
   - `BIOME_BRAIN_NO_DOWNLOADS=1` always refuses, also with the flag and in
     the web page, and refuses small files too. Small queries of the map
     window (Overpass, Overture, up to 20 MB of a photo or height raster) still
     run. Set it in tests and when you must not download. The test suite does.
   - `fetch --dry-run` lists tiles and sizes and never needs consent.
   - A refusal is not a failed source: the build stops, it does not go on
     without the data. In Python: `biome_brain.downloads.allow()`.

   | Source | What is fetched | Size |
   |---|---|---|
   | Geofabrik (`geofabrik`) | a whole region, once | norcal 1.1 GB, Upper Bavaria 408 MB, list of regions 3.5 MB |
   | ESA WorldCover (a place) | whole 3 x 3 degree tiles, once | 85-110 MB each |
   | `fetch`: USGS 1 m, CUDEM | whole tiles, once | 70-370 MB each |
   | USGS 3DEP heights (a place) | the part under the map, each build | about 3.5 MB per km2 at 1 m, 0.04 at 10 m |
   | NAIP photos (`imagery`) | the part under the map, cached | about 8 MB per km2 for each flight year, read once for NDVI and once for the satellite map |
   | `lidar-canopy` | points under the map | about 6 bytes a point, often GB |
   | CUDEM sea floor (US coast) | the part under the map, cached | about 0.3 MB per km2 |
   | TIGER roads | whole counties, once | 3-21 MB each |
   | Terrain tiles (30 m, sea floor) | up to 36 tiles, once | about 0.5 MB each |
   | DuckDB extensions (Overture) | once per PC | 20 + 10 MB |
   | Overpass, OSM API, Overture | queries of the map window | small, not asked |

1. **Discover presets**. Machine-readable, no YAML reading:
   ```bash
   biome-brain profiles --json
   ```
   Each item: `name`, `path` (absolute), `title`, `biomes`, `species`,
   `needs_calveg`, `fetch_ready`. `fetch_ready: true` means the profile runs
   with no local data (or with just a DEM). Pick these when you have no GIS
   files. `needs_calveg: true` (e.g. `big-sur`) needs a CALVEG vegetation layer.

2. **Run the pipeline**, one window:
   ```bash
   biome-brain run <profile.path> --out out            # uses profile's own DEM/window
   biome-brain run <profile.path> --dem my.tif --out out
   biome-brain run <profile.path> --window e0,n0,e1,n1 --out out
   ```
   A `fetch_ready` profile with no `--dem` pulls SRTM + ESA WorldCover + live
   OSM for its AOI. Add `--no-osm` to skip OSM (terrain only), `--no-seabed`
   to skip the sea floor. For the full tiled map, run
   `biome-brain run-full <profile.path> --out out` (writes `out/<profile>_full`;
   `--limit-tiles N` for a smoke test), then
   `biome-brain bundle-full <profile.path> --out out` for its Enfusion bundle
   `out/<profile>` (`--no-objects --no-features --no-roads --no-seabed
   --no-osm --objects-source ...`; ~10-15 min at 20 km), or pass `--bundle` to
   `run-full`. `biome-brain enfusion <bundle> --write [--scattered N]` rewrites
   a bundle's `ENFUSION_IMPORT.md` and `handoff/vegetation_outlines.txt` (and,
   with a lidar canopy, its lone trees: the same step as the build's last).

   **OSM source** (`sources.osm.source`) sets where water, buildings, and
   railways come from. `overpass` is live OSM, bounded to the AOI. It is best
   for small maps, but throttled. `file` is a local Geofabrik `.gpkg`/`.shp`
   you set in `sources.osm.file`. `geofabrik` auto-downloads the smallest
   Geofabrik region extract that covers the AOI, caches it, and reads it
   offline. It is best for big or repeated builds. With `geofabrik`, `--features`
   (waterways, water areas, place names, mapped lone trees) reads the extract
   too, unless a fresh Overpass cache for that window exists (a map built
   before keeps its input). The extract has no tree rows, bays, capes, hills
   or ridges. `sources.roads.source` adds
   `tiger` and also takes `geofabrik`. `run-full` and `bundle-full` accept
   `--osm-source overpass|file|geofabrik`.
   `sources.osm.snapshot` (`carmel` only): a frozen local file of OSM
   features (`path`: every layer of a GeoPackage, tags as columns,
   `addr_street` also read as `addr:street`; `bbox: [W, S, E, N]` it was
   fetched by, a map reaching over 0.002 degrees past it ignores it). It
   answers the object export's fences, walls, power and sites, the street
   furniture and the mapped lone trees instead of Overpass (also with
   `--no-osm`): no network, the same rows every build. A key it does not hold
   falls through to the usual sources. While any Overpass query waits, a line
   says so every 30 s (`osm.WAIT_NOTE_S`).

3. **Object export** (optional). It writes buildings, fences, walls, power
   poles and small sites as CSVs:
   ```bash
   biome-brain run <profile.path> --objects --objects-source auto --out out
   ```
   `--objects-source`: `auto` (Overture if `duckdb` present, else OSM),
   `overture`, or `osm` (buildings only; the rest is always OSM). The Overture
   outlines of a window are kept in the OSM cache folder
   (`overture_buildings_<release>_<window>.gpkg`; a release never changes, so
   the copy has no age limit and needs no network or `duckdb`). When Overture
   cannot be read and there is no copy of this release, the export takes the
   copy of an older one, else OSM (with `overture`: the last export's
   buildings), prints a `NOTE:` line and writes it to `report.json`
   `objects.source_notes`; `objects.source_used` names the source. Output lands
   in `out/<profile>/objects/`:
   `buildings.csv`, `fences.csv`, `walls.csv`, `powerlines.csv`,
   `powertowers.csv`, `sites.csv` (and `roadside_fences.csv`, see Road-side
   fences below), plus `buildings.geojson`, `vectors.geojson`,
   an editable `prefab_mapping.json` and `prefab_mapping.defaults.json` (the
   built-in mapping it was written from; do not edit).
   CSV row: `"prefab" PosX PosY PosZ Yaw 0 0 Scale`
   in Enfusion world metres from the map's SW corner. Every row names a model
   that ships with Arma Reforger (`src/biome_brain/stockmodels.py`), so nothing
   is skipped at import and no prefab has to be filled in.
   - `buildings.csv`: each size class (`shed` under 80 m2, `small` under 300,
     `medium` under 1,000, `large`) holds a list of models (44 in all: houses,
     cabins, barns, sheds, garages, workshops). A building takes a model at
     most 20% + 1 m longer or wider than its outline (the rule), and prefers
     one that covers at least 45% of its area and whose ground rises under
     1.5 m beneath it; on steeper ground it takes the one with the least rise
     that still covers 30% (never a garden shed on a house outline), so some
     stand partly in the hill. The hash of its position picks among the
     closest: the same house on every run and in every window. A model that
     would reach into its neighbour or onto a road (over 1 m2) is fitted again
     inside its own outline. The row's X/Z is the
     model's pivot, shifted so the model sits on the outline; the building
     itself does not move. OSM `building=house`/`garage`/`barn`... picks a
     house or an outbuilding; untagged outlines of 45-450 m2 get 60% houses.
     Outlines under 4 m2 are left out. Under a
     `building_entities` limit (Count limits below; none by default) buildings
     first take the plainest model of their kind (a house stays a house, never
     an open roof without walls), then the plainest model with walls, then the
     smallest are left out. The export prints how many, and `report.json`
     `objects.notes.buildings.plainer` and `objects.dropped.over_budget` hold
     the counts.
   - `fences.csv`, `walls.csv`: pieces laid end to end along each mapped line
     (3 and 6 m fence pieces, 4 and 8 m wall pieces), cut at corners over 20
     degrees, the short piece where the ground leaves the straight line between
     a long one's ends by more than `slope_tol_m` (pieces lie along the slope). A run's last gap is closed only where the joints and
     ends can take up the extra length (0.3 m per joint, a fifth of the short
     piece past each end); else it stays open, and a run much shorter than a
     piece gets none. A line opens where it crosses a road or trail (the road's
     width plus 1 m, 0.5 m at a foot path). A stretch that runs along a road or
     trail on its surface is moved sideways off it, to half the road width plus
     0.5 m from the centreline (`ROAD_SIDE_M`); a piece whose middle is still on
     a road (squeezed between two) is left out (`report.json`
     `objects.notes.fence.moved_off_road` / `dropped_on_road`). Under a limit
     (none by default) the lines farthest from any building go first; `"max": 0`
     in an entry turns a class off.
   - `powerlines.csv`: a pole at every mapped pole of a line and evenly between
     them (50 m apart, 35 m on minor lines, 80 m for lines with mapped towers;
     `spacing_m`), no wires. Ways of a line that meet end to end are laid as
     one, and two poles closer than 2 m are one. A filled-in pole on a road
     slides along its line (up to 15 m) until it is 1 m off the road's edge.
     `powertowers.csv`: mapped poles on no line. Under a `power_poles`
     limit (both files together; none by default) the filled-in spans widen,
     then every k-th pole is kept.
   - `sites.csv`: lighthouse, water towers (only a
     `man_made=water_tower` with `height` or `tower:*`; the rest are ground
     tanks), storage and water tanks (model by the mapped width; a tank point
     inside a building outline takes that outline's), masts, latrines, picnic
     tables, and a picnic table per camp or picnic site (one per 600 m2 of a
     mapped camp ground), 2 m off roads, 4 m off waterways
     (`rivers.geojson`/`water.geojson` of a features export) and on ground no
     steeper than 25%; a camp site mapped on a road is moved up to 12 m. Two
     structures of a kind closer than the model's width are one. No campfire
     by default: the game's only one (`Fireplace_01`) is lit, lights and
     sounds from server start and is replicated; add a `fireplace` entry to
     the mapping to place it beside each table. The building outline under a
     placed tower or tank gets no house.
   - `guardrails.csv` (written with `--roads`, into the same folder): crash
     barrier pieces (12, 6, 3 m) beside motorway, trunk, primary and secondary
     roads where the ground within 6 m of the paved edge lies over 3 m
     (`guardrail.drop_m`) under the road, in runs of 24 m or more, open where
     another road joins, none on bridges. The paved edge of the drop search
     is the class's own stock generator (Highway 1: 4 m off the centre), not
     the drawn asphalt, while the rail stands 0.75 m off the drawn asphalt
     (5.75 m on the 10 m wide striped Highway 1). Under a
     `guardrails` limit (none by default) the drop is raised 0.5 m at a time. A mapped
     `barrier=guard_rail` is laid as mapped. With no rail the file is written
     empty (not deleted), so an `-Update` build does not place the old rails
     from the addon's copy of the bundle.

   `prefab_mapping.json`: per key, `"prefab"` is one resource name or a list
   to choose from (buildings, fences, walls, guard rails, power poles, sites);
   the `bush_*`, `chaparral_*`, `rock_*` and `tree` keys take one name, which
   the Workbench plugin reads at import (a list there is its first name).
   The models of buildings, fences, walls, poles, sites and rails are chosen
   in Python and written into the CSVs, so an edit to them does nothing at
   import until you run `biome-brain objects <bundle>`: it re-picks those
   classes from the bundle's own files (no download, no re-run), rewrites
   the CSVs, `report.json` and the object rows of `manifest.json`, and leaves
   a file whose content does not change untouched (a stopped `-Resume` build
   stays resumable). The build makes its CSVs with this same step, last
   (after `--features` and `--roads`): every class and the guard rails stand
   on the heights the bundle ships (`heightmap.asc`, river channels cut) and
   keep off the final road lines of `roads.layer`, so `objects` on a bundle
   nobody edited gives the same CSVs. The road lines are loaded for the
   objects also when no roads are exported (`--objects` without `--roads`,
   `bundle-full --no-roads`): they are kept in `objects/road_lines.geojson`
   (the raw OSM/TIGER lines, no `roads.layer` is written) for a later
   re-pick. `objects/prefab_mapping.used` records the mapping the
   CSVs were made with; `Build-EnfusionMap.ps1` prints a WARNING when the
   mapping was edited since. A bundle built before this version (walls and
   poles skipped at import, 4 house models) needs `biome-brain objects
   <bundle>` once, and a new export for `sites.csv`. A mapping file that is
   not valid JSON (a trailing comma) stops the export or re-pick with exit
   code 1 and the line of the error; nothing is written over it. Your edits
   stay; untouched keys follow the built-in mapping of the version you run.
   A profile's `output.objects` (`mapping`, `power_wires`,
   `building_entity_budget`) wins over the file for that export and is not
   kept as an edit: drop it from the profile and the default comes back. A
   model Biome Brain does not know is placed with its pivot at the outline's
   middle.
   `_settings.power_wires: true` is a trial: it writes `<profile>/powerlines.layer`
   (splines naming the game's power line generator) instead of pole rows, and
   `Build-EnfusionMap.ps1` does not import that file yet.
   A source that cannot be reached empties nothing: the last download is used,
   however old; without one the class's CSV stays as it was (with
   `sources.osm.source: geofabrik`, buildings and sites then come from the
   extract). `--no-osm` asks Overpass nothing: buildings and sites come from
   the Geofabrik extract when the profile uses one (or Overture), every other
   class keeps what the last export read.
   The game's buildings carry their doors, windows and furniture as entities:
   `report.json` `objects.nested_entities` counts them, `objects.models` the
   models used.

   **Town buildings** (`output.objects.town: true`, only `carmel` sets it;
   `src/biome_brain/town.py`). The buildings come from `sources.buildings`
   (`file`: Overture/OSM GeoPackage, `osm_tags`: OSM outlines joined by the
   Overture record id or by place, `parcels`: county land-use codes,
   `downtown`: `{polygon: [[e, n], ...], role: shop}` in the grid CRS), and
   each outline gets a role: house, outbuilding, shop, hotel, church, chapel,
   civic, school, fire (a lot's small second building and outlines under
   30 m2 are outbuildings; untagged rest houses; downtown houses are shops).
   Each role picks from the town catalogue (`stockmodels.TOWN_ROWS`, 83
   models measured from the game's files; `prefab_mapping.json`
   `town_<kind>`): every model of its kinds, along the outline and turned
   90 degrees, scored by box over outline (IoU), storey count from Overture
   `height`, and the ground (no corner of the foundation floats under the
   plugin's seat; uphill corners at most 1.2 m buried), a second model on
   long or L-shaped outlines, two side-by-side narrow shops as one, shops
   set to their street side. A model crowding a neighbour or the road is
   tried smaller and shifted, else left out. Under a `building_entities`
   limit (none by default) the smallest are left out. `report.json` `objects.town` holds roles, model
   kinds, fill, IoU, float and bury quantiles; `objects.notes.buildings`
   the counts (`merged`, `front`, `second`, `shifted`, `crowded_left_out`,
   `bury`, `float`). Every other profile keeps the size-bucket pick above
   (Point Sur 20 km re-pick: byte-identical CSVs).

   **Road-side fences** (optional, off by default). Profile key
   `output.objects.roadside_fences: {enabled: true}` (on in `big-sur` and
   `point-sur-20k`; `big-sur` has imagery off, so it places none). Fences
   beside main roads (`roads:`, default motorway, trunk, primary, secondary,
   tertiary) that OSM does not map, only through grassland (grass biomes;
   forest, scrub, water, the sea, buildings within 20 m, the map edge and
   imagery that could not be read end a stretch) and only where the NAIP
   imagery confirms a line parallel to the road: NDVI is read at 1 m in
   512 m tiles along the main roads (the profile's `sources.imagery` year and
   cache; needs `enabled: true`, else one note and no fences), straightened
   along the road (1 m stations), filtered for a step or a thin line in
   greenness that holds 100 m, from half width + `edge_clear_m` (7) out to
   `max_offset_m` (20 m from the centreline of an 8 m road, scaled with the
   road's width: 11-20 m beside a primary road, 10-15 m beside a tertiary
   one, 14-35 m beside a motorway). Per stretch one line is taken: the
   distance most of the found length agrees on; finds more than
   `offset_tol_m` (3) from it do not count. A stretch is fenced whole when
   that line covers `min_share` (0.30) of it and `min_confirmed_m` (100 m;
   70 m when it covers 40%, 50 m for a stretch the map edge cuts), at that
   line's distance held across the gaps (never more than 3 m from it) and
   smoothed over 60 m. Left out: where a mapped fence runs along within
   12 m, water and stream crossings (8 m), the shore, ground over 35
   degrees, lidar canopy over 5 m (`sources.canopy.path`), any point nearer
   the road than the fence's own distance (inside a tight bend or a sharp
   corner), and lines under 60 m (`min_piece_m`). Where a main road ends on
   another, its fences stop 2 m short of the other road's fence line; road
   crossings and driveways open as for any fence. The waterways come from
   the build's features export, or without `--features` are loaded for this
   step alone (OSM cache, Geofabrik or Overpass; with `--no-osm` a fresh
   cache only); when they cannot be loaded no road-side fence is placed (one
   note). NAIP tiles that cannot be read get no fence and one note (tiles
   read, with holes, failed); a NAIP mosaic with a failed image is not
   cached (`imagery.ndvi_grid`), so the next build reads it again. The lines
   go to `objects/roadside_fences.geojson` when the sources are gathered;
   the pieces go into `objects/roadside_fences.csv`, a class of its own
   (`roadside_fence` in `prefab_mapping.json`: PoleFence_02, 8 m and 4 m
   pieces; the Workbench plugin imports the file like
   `fences.csv`), laid whatever happened to the mapped fences' source, so a
   build and `biome-brain objects <bundle>` give the same rows (`report.json`
   `objects.roadside_fences`: `pieces`, `left_out_cap`;
   `objects.roadside_detection`: per road and side `grass_m`,
   `candidate_m`, `confirmed_m`, `fenced_m`, `no_imagery_m`, offsets; and
   `ndvi_tiles`, `ndvi_tiles_failed`, `ndvi_tiles_partial`). Switching the
   option off removes both files at the next build. Point Sur: 4.3 km of
   fence and 747 pieces on the 5 km test window; 6.2 km and 1,085 pieces on the 20 km
   map (2,382 mapped fence pieces). `output.objects` as a dict turns the object export on unless it holds
   `enabled: false` (then it only holds settings for a build with
   `--objects` or `bundle-full`).

   **Town streets** (optional, off by default; on in `carmel`). Profile key
   `output.objects.streetscape` (`src/biome_brain/streetscape.py`): `parcels`
   (lot polygons with a land use column `use_field`), `residential` and
   `commercial` code prefixes, `commercial_exclude`, `mix`, `median_roads`,
   `beach_roads`. The street side of every residential lot (its outline
   where no lot lies outside and a road runs within 14 m, along it) gets one
   boundary picked by a hash of the lot: a low dry-stone wall
   (`StoneWall_02`, into `walls.csv`), one of two wooden garden fences
   (`WoodenFence_01`/`_03`) or a hedge of dog rose or juniper bushes (into
   `fences.csv`), or none; 0.4 m inside the lot, 0.8 m off the house, a
   driveway gap (mapped `service=driveway`, else 3.2 m near one end) and a
   gate facing the house; crossings open as for any fence. Mapped
   `barrier=hedge` and `retaining_wall` lines are laid too. Street lamps
   only downtown (commercial lots closed over the streets between them, in
   pieces of 1.5 ha or more): every 30 m on each side of a `median_roads`
   street, 45 m on the others, none on a median, on the sidewalk (2.2 m in
   front of the lot line where it is 3 m or wider, else 0.6 m; a mapped
   footway does not keep a lamp off); tall lamps on a 32 m grid in
   parking lots over 800 m2; mapped `highway=street_lamp` anywhere. Benches
   on the median of a `median_roads` street (40 m) and on the sea side of a
   `beach_roads` street (45 m, facing the sea), mapped benches and bins, and
   a bin by every third bench and fifth lamp (into `sites.csv`). No count
   limit on any of them. Sources: `objects/garden_lines.geojson` and
   `objects/street_furniture.geojson` (removed when the option is off);
   `report.json` `objects.streetscape` (pieces) and
   `objects.streetscape_sources` (lengths, counts, notes). No parked cars:
   the game's only static car models are burnt wrecks (`S105_wreck_static`,
   `S1203_wreck_static`); the rest are driveable vehicles.

   **The town together** (`carmel`: `output.objects.town`,
   `output.objects.streetscape`, `output.town_green`, `output.beach`). The
   garden lines are laid after the houses and cut 0.5 m around each placed
   model's footprint (`streetscape.MODEL_CLEAR_M`; a model may reach past its
   outline), and no lamp, bench or bin stands in one (`report.json`
   `objects.streetscape.cut_by_models_m`, `furniture_in_a_model`). The object
   step writes `objects/town_keepout.json` (model rectangles, garden wall and
   fence pieces as laid, hedge bushes; local metres) only for a map with a
   town pick or a streetscape, and the lone-tree step reads it: the models
   count as houses for the town's trees and shrubs, a trunk stands 0.7 m off
   a wall or fence and 1.0 m off a hedge bush, a garden shrub 0.6 m and 1.2 m
   (no second hedge on a hedge), and bare soil or gravel under a hedge bush
   becomes lawn (`towngreen.hedge_ground`; `tree_budget.json`
   `lone.town.bushes_off_garden_lines`, `hedge_ground_cells`). No tree, garden
   shrub or forest area stands in a swimming pool or on a sports pitch of the
   `town_green.paved` file, and the forest areas are also cut 2.5 m around
   every building outline and placed model outside the town. The beach's
   open sand stays sand inside the town.

   **Five more town rules** (the first four work in a profile with
   `output.town_green` or `output.objects.town`; the last needs only a lidar
   canopy).
   - Trees at the road's edge (`roadtrees.py`): in town a trunk is tested
     against the asphalt as it is drawn, not the wider painted road bed. It
     keeps 0.5 m off it, 1.75 m on through roads and beside a guard rail,
     and 0.6 m off the middle of a footway. A lidar crown over the street
     belongs to a tree at its side: the trunk moves to the nearer edge it fits
     on, at most 3.5 m, else the tree is left out. Outside the town the
     painted bed keeps the trees off as before.
   - Planted medians (`townstreets.median_areas`): the strip between the two
     one-way lines of one street name (at most 24 m apart, 1.2 m or wider) is
     painted as mulch (`pine_floor`), 1.5 m on under the asphalt. It stays
     paved when under 20% of it is green in the satellite photo or stands
     under 0.5 m of canopy or more.
   - Sidewalks (`townstreets.pave_walks`): a footway is paved when its OSM
     tags say so (a paved `surface`, `footway=sidewalk` or `crossing`) or,
     untagged, when it runs through the commercial and retail land of
     `town_green.paved`. It is drawn with the game's concrete panel row
     (`BB_RG_Sidewalk_01`, the game's `RG_ConcretePanelRow_01_A` darker, 2.25 m) on asphalt paint and ends at the
     asphalt it meets. A street without a mapped sidewalk gets none.
   - Large outlines (`town._fill_large`): an outline of 350 m2 or more that
     the usual one or two models cover less than half of is filled wing by
     wing, each wing on one of the outline's two directions, where most of it
     is still bare. Kept when that covers at least 10% more of the outline
     (`objects.notes` `filled`, `wings`). Wings are seated by the same rule as
     every house (`grounding.py`).
   - Power poles from the lidar (`overhead.py`): a nearly straight string of
     single cells 7-25 m high, 150 m or longer, with open ground on both
     sides is an overhead line OSM does not map. Its poles are laid like
     those of a mapped line; a line OSM has within 20 m is not laid twice.
     Off with `output.objects.lidar_power_lines: false`. Needs no network.
     Lines under ground or hidden in trees are not found.

   **Feature export** (optional). Add `--features` to also write these files
   into the same `objects/` folder: `water.geojson` (lakes/reservoirs),
   `rivers.geojson` (waterway lines), `locations.geojson` + `locations.csv`
   (named places), `trees.csv`, and `scrub.csv`. `trees.csv` holds lone trees: OSM
   `natural=tree`/`tree_row`, plus satellite-found field trees when the
   imagery refine is on (OSM trees all stay, wherever they stand, a forest area included, and count as
   lone trees). There is no limit on trees: each
   forest area is planted at its density class, or with a lidar canopy raster
   (`sources.canopy.path`, made by `biome-brain lidar-canopy`) at its real
   canopy cover, and every crown found outside is a lone tree.
   `output.trees_per_crown: <k>` (a number over 0, or a dict by forest type,
   `{coniferous: 12, deciduous: 4, default: 8}`; a type without a number keeps
   the cover rule; off by default) makes a
   lidar forest follow its crowns instead: k trees for every crown top the
   lidar shows in the area (the tops the lone trees stand on), at most 500 per
   hectare. Cover alone plants 420 trees per hectare under wide old crowns
   (Carmel's pines: 49 crown tops per hectare). It also leaves the clearings
   of the lidar open (`enfusion.canopy_gaps`: no crown of 5 m, 6 m wide and
   100 m2 or more): they are cut out of the tree areas, not of the scrub.
   `trees_per_crown` in
   `handoff/forest_inputs.json`, then `enfusion --write`, changes a built bundle.
   `output.scattered_trees: <N>` is the most trees that may stand outside the
   mapped forests (a count for the whole map, not a share: 0.1 is refused;
   0 = none, no groves either). It is left aside when the build is a `--window`
   of the profile's `aoi`, or when the profile's canopy raster is missing (the
   build prints a note). With a tree total (`output.limits.trees` or
   `trees_per_km2`) the lone trees come out of it and the forests are scaled to
   what is left; N is then a tenth of the total when it is not set.
   With a lidar canopy the lone trees come from the lidar, not the imagery:
   one per crown top (5 m or taller, 4 m apart; wires, poles and brush left
   out) outside the final forest areas, off roads, water, buildings, the
   shore, cliffs over 55 degrees and ground the imagery shows bare (a crown
   10 m tall with 30 m2 around its top stays on bare ground, and on steep
   ground the imagery shows green). `PosY` is the ground under the tree
   (bilinear in `heightmap.tif`). Tree cover
   of 1,000 m2 or more outside the mapped forests becomes forest area (a
   grove: the biome of the forest it touches and that biome's own forest
   type, else the most widespread `deciduous` biome; it replaces scrub),
   planted and counted like any forest area (area x 500/ha x its scale), and under an N is paid from it before the lone trees. Groves are planted unless N is 0: if they alone pass N, no lone trees are placed and
   `tree_budget.json` says so. When N is too small for every crown, the 250 m
   squares take turns; in each, trees in open country go before those within
   16 m of a forest, the biggest first. Lone trees never take what the forest
   areas need at their lowest scale (0.02). Scrub bushes in a grove or within 2.5 m
   of a lone tree are dropped (`objects/scrub_all.csv` keeps the full list).
   `handoff/tree_budget.json` records the sums (`total`, null for no limit, `forest_trees`,
   `lone_trees`, `grove_trees`, why crowns were dropped, `lone.osm_in_forest`,
   `notes`: a number left aside, lone trees held back, a map over its total).
   `biome-brain trees <bundle> [--scattered N] [--year YYYY]` places a built
   bundle's lone trees again (lidar bundle: from the lidar, no imagery
   needed; else from NAIP, off the roads) and rescales its forests. For a
   bundle built with a lidar canopy, `run`, `bundle-full`, `enfusion --write`
   and `trees` end in the same step and give the same `trees.csv`,
   `scrub.csv` and outlines. Lone trees need `--features`: without it no
   command places any, and a rebuild deletes the last build's `trees.csv`,
   `trees_osm.csv`, `scrub.csv` and `scrub_all.csv`. Without lidar, `run` and
   `trees` each find trees in the imagery their own way, and
   `enfusion --write` only counts the rows of `trees.csv` (it refuses
   `--scattered`; use `trees --scattered N`).
   `scrub.csv` fills the scrub biomes with single bushes
   (jittered grid, 1.8–2.8 m apart by density class, none on cliffs over 65°),
   as `PLACEHOLDER_BUSH_A/B/C` rows mapped by `bush_a/b/c` in
   `prefab_mapping.json`. The spacing decides how many: no limit by default. Chaparral and coastal sage scrub biomes take big mounded bushes
   instead (`PLACEHOLDER_CHAPARRAL_A/B/C`, mapped by `chaparral_a/b/c`;
   4.5–7 m apart, coastal sage at half size 4–5.8 m apart). It also holds a light scatter of low bushes on
   vegetated dunes and single bushes across grass biomes. With a lidar
   canopy raster (`sources.canopy.path`, in the map's CRS; another CRS
   prints a note and keeps the grid) these stand on the real shrub stands,
   not on a grid (`stands.py`). A stand is canopy 0.5-5 m tall, 4 m2 or
   more, 2 m clear of tree crowns. It takes a bush at its top, and a bigger
   one more at its other canopy maxima 5 m apart: ceil(sqrt(area / 25 m2))
   in all, so 900 m2 takes 6. The model and size follow the canopy height:
   under 1 m bush_b/c (scale 0.85), 1-2 m bush_a (up to 1.3), from 2 m
   chaparral_a (0.5-0.8), each times a random 0.85-1.15. Ground the raster
   does not survey, and every map without a canopy, keeps the even grid (7 m
   on dunes, 16 m on grass). Under an
   `output.limits.bushes` (it counts every bush) the open ground
   gets at most a quarter of it with a canopy (a tenth without), and the
   scrub fill takes the rest. Under that cap the bushes go in this order:
   every dune stand's top, then the top of every stand of 1,000 m2 or more,
   then the other stands' tops (the bigger ones more often, weighted by the
   root of the area), and only then second and later spots. A dune field's dune grass
   takes dune bushes on its stands, its other grass none.
   `report.json` `features.open_ground` holds `lidar_stands`,
   `stands_with_bush`, `stand_spots`, `stand_bushes`, `grid_bushes` (and
   `field_bushes` with dune fields). Point Sur window: about 10,000
   open-ground bushes on lidar stands, every stand of 1,000 m2 or more
   included (measured under the old limit of 40,000).

   **Closed brush** (`brush.py`; on by itself with a lidar canopy, profile
   key `output.brush`). Where the lidar looked, the scrub's bushes stand on
   the shrub it shows instead of the grid above, outside any `bushes` limit
   (that stays for the open ground and for scrub no lidar surveyed).
   - Crowns of 3.4 m radius go over shrub (canopy 0.5-5 m tall, 2 m clear of
     tree crowns) that averages `min_height_m` (0.75) or more, where the most
     uncovered shrub lies, in three passes (`passes`, 1-4: more bushes, more
     cover). About 170 per ha of scrub; the same spots in every window.
   - Models `PLACEHOLDER_BRUSH_MAT/LOW/MOUND/TALL` (`brush_mat` juniper,
     `brush_low` dwarf birch, `brush_mound` and `brush_tall` grey willow in
     `prefab_mapping.json`): by the canopy height, and by the satellite
     photo's green over red (green shrub takes willow, grey-brown shrub
     juniper and birch). The row's 9th number is the sink that brings the
     top down to the canopy. The Workbench plugin leans them with the live
     ground (90 % of the slope, at most 40 degrees); it reads the engine's
     angle signs back from the first one and prints them (`objects: brush
     leans with the ground`).
   - The crown's radius stays off roads, trails, buildings, water and
     a sea cave; hand-placed sites keep the crown clear. None on cut bank paint.
   - Ground: mapped scrub with under 35 % shrub (10 m means, patches of
     150 m2 or more) becomes grass (`sources.imagery.open_scrub_to`, else the
     map's commonest dry grass), which then follows the photo; dry grass with
     50 % or more shrub of 1 m or taller (300 m2 or more, not in a dune
     field) becomes the nearest scrub. `gaps: false` and `grass_brush: false`
     turn these off. Not where over 10 % is trees or no lidar looked.
   - Lower shrub is ground cover of `BB_SageScrub_01` (no entities).
   - `output.brush: false` gives the old scatter back; a wrong setting stops
     the profile load. `report.json`: `brush` (`gap_ha`, `brush_ha`) and
     `features.brush` (`bushes`, `models`, `shrub_ha`, `shrub_covered`).
   - Full-size maps get many bushes (about 1 million on `point-sur-20k`, a third of it with `passes: 1`):
     `passes: 1` or `min_height_m: 1.5` is the lever.

   Objects, fences and
   roads are clipped to the map square. `--features` also writes
   `<profile>/rivers.layer`: one spline per river/stream/canal in flow
   direction, Y on the channel bed and never rising downstream, and cuts each
   channel into `heightmap.asc` (width from the lidar, 0.6 m deep for rivers;
   streams first snap onto their gully floor, and no cut goes over 1.5 m past
   the channel depth); with `--roads` (written first) a waterway passes under
   every road but a foot trail or track as through a culvert: its spline is
   cut in two over the drawn road width plus 3 m each side (more where its
   water ribbon is wide), only where it crosses the road or ends on it (where
   it only runs beside a road its spline stays whole), pieces under 15 m left
   out, and the road bed
   (drawn half width + 1.5 m) gets no channel cut, pebble paint or boulder (a
   bridge deck, see Road bridges, is a real bridge: the water under it stays
   whole, cut, painted and with its boulders, and only its approach roads
   keep them off their beds; with no deck, a mapped bridge 2 m or more over
   the water is left alone, and so is any mapped bridge over a river: its
   road is not lifted, so a cut would dam the river; a mapped bridge low over
   a creek is cut like a road; `report.json` `features.culverts`:
   `crossings`, `touches`, `beside`, `bridges_left`, `bridges_cut`,
   `decks_over`, `gap_m`);
   the Workbench plugin adds an `R_RiverMedium_01` generator under each river
   and canal, as wide as the spline's `width:` (a little over the widest cut),
   and under every creek, steep gullies included, marked
   `water: <m>`: the whole lidar channel plus 1 m (banks raised to hide the
   edges). Every waterway is traced along the lidar channel floor.
   (`roadlayer.STREAM_WET_MAX_GRADE`, off by default, can leave creek reaches
   steeper than a grade dry.) All of them get wet
   banks and Biome Brain's clear water (`BB_RiverClear_01`, copied into the
   addon from `enfusion/addon` by `Build-EnfusionMap.ps1`). The channel and a river's gravel bars are painted pebbles
   (`handoff/surface_riverbed.png`, layer `riverbed`), and `objects/rocks.csv`
   holds boulders in and beside the channels (`PLACEHOLDER_ROCK_A/B/C`, mapped
   by `rock_a/b/c`; denser where the channel falls over 2%). Each boulder goes
   into the ground until its low side rests (`seating.py`; the row's 9th
   number, metres over the ground); one that would be all but buried, on
   ground too steep for it, is left out. The canyon floors' stones, root
   plates and branch piles sit the same way.

   **How objects stand on the ground** (`grounding.py`, plugin `BB_Seat.c`).
   One rule seats every object, in the Workbench plugin at import and at every
   settle, on the terrain as it is then, and offline for the check:
   - It uses the model's feet: where its mesh reaches the ground line, with
     the lowest point there (a foundation's edge, a post's end, a root), read
     from the game's meshes into `model_feet.py` by `scripts/measure_feet.py`
     (needs `lz4` and the game). Run that again when a new model is used; a
     test fails for a model of ours without feet, and the plugin seats an
     unknown one by its bounding box and names it. `BB_ModelFeet.c` is the
     plugin's copy: do not edit either by hand.
   - Lean: fence, wall and rail pieces pitch along their run (at most 40
     degrees) so their ends meet; logs lie along the slope (35); low plants
     (35), bushes over 2.2 m (20), stumps and branch piles (25) and loose props
     (15) lie on the plane of the ground; a bush whose row has a sink (the
     closed brush, `brush.py`) leans up to 40; trees, poles, buildings and
     rocks stay upright. The yaw never changes.
   - Height: the pivot on the ground, then down until no foot hangs, at most a
     share of the object's height (`KINDS`). A building stands level with the
     high side of its ground (0.3 m under it), its foundation (1-9 m deep in
     the game's houses) fills the low side; when no outside door can be used
     there it goes down to the first one that can, at most 1.2 m under the
     high side. The export turns a house round (180 degrees) when only the
     other way round leaves a door one can use.
   - Kept as they are: hand-placed rows with an offset, rows held over the
     ground (a log over a creek), outcrops, bridges, stairs, our own cave
     models. A negative offset of a generated row (a rock's sink) is the least
     it goes down. A hand-placed row without an offset is never lifted.
   - Generated plants and rocks that would still hang over 0.25 m (ground too
     steep for them) are left out of `trees.csv`, `scrub.csv`, `rocks.csv` and
     `canyon.csv`.
   - Nothing grows in a house: rows of `scrub.csv`, `canyon.csv` and
     `rocks.csv` within 1 m of a building's model (not only its mapped
     outline) are taken out (`clear_buildings`; `report.json` `grounding.
     out_of_houses`).
   - The game's fences, stone walls, guard rails and tree stumps carry
     `placement slopelandcontact`: the editor then sets height and lean itself
     and fights the rule in every round. The plugin sets it to `none`
     (`FreePlacement`).
   - Every offline step samples `heightmap.asc` as Workbench does: sample
     (column, row from the south) is the terrain vertex at (column x cell, row
     x cell), not a cell's middle (`grounding.sampler`).
   - The floating check: `report.json` `grounding` (`floating`, `by_file`:
     `count`, `worst_gap_m`, `over_10cm`, `floating`, `buried`, `held`,
     `no_usable_door`; `worst` with places) on every build and
     `biome-brain objects`, with a WARNING line when anything hangs over
     0.25 m. `Build-EnfusionMap.ps1` settles until two rounds in a row move
     nothing; after 8 rounds that still move an object over 0.25 m the build
     ends as failed, with the world saved and each object at its last better
     height (the road generators change the ground for a while after a
     reload), then measures the entities themselves (`BB_GroundCheck`), prints
     one line per kind, writes the worst places to `<World>.floating.txt`
     beside the world, and warns in red at the end when anything floats.
   - `scripts/make_seat_test.py <dir>` writes a small bundle with every kind
     on slopes of 0 to 40 degrees; `docs/workbench-tests/grounding.md`.

   **Edge paint** (optional, profile keys `output.verge`, `output.cut_bank`,
   `output.creek_fringe`: `true` or a dict of settings; `enabled: false`
   turns one off; on in `point-sur-20k` and `big-sur`). Three late
   ground-paint layers are written after the objects step, on the bundle's
   final roads, fences and river channels (`groundedges.py`, the way the
   riverbed is added). They are paint only and add no entity.
   - `verge` (`BB_Verge_01`): the golden grass, taller (0.95 m) and a little
     greener, with oat grass, dry thistle, dock and yarrow. It lies 4 m
     (`width_m`) beyond the bed of every road except foot trails, on grass
     only, and none within 25 m (`building_m`) of a building. `fences: true`
     adds 2 m (`fence_m`) each side of every mapped and road-side fence
     (off by default and in the profiles: the block budget has no room).
   - `cut_bank` (`BB_CutBank_01`): orange-brown soil with small stones and
     nothing growing, on steep bare ground. `rules`, each [min slope, reach
     m, max NDVI]: `creek` [30, 15, 0.20] beside a creek or river; `coast`
     [30, 40, 0.15] above the sea; `road` [35, 12, 0.15] beside a road bed
     and at least `road_up_m` (1 m) above it (a cut, not a fill); `grass`
     [38, null, 0.10]: steep grass anywhere, with imagery only. A rule set to
     `false` is off. `photo` (true): red soil where the satellite photo shows
     it (`bluffcolor.py`), over grass, scrub and rock paint. Two numbers that
     no exposure step moves: redness (R-G)/(R+G) over 0.04 and hue
     (R-G)/(R-B) over 0.36 (dry grass is as red but yellower), on 25 degrees
     or more under NDVI 0.12 and not brighter than 155 (pale sand cuts); in
     the 25 m beside a road and above it 18 degrees, NDVI 0.20, 0.03 and
     0.34. A cell counts by the cosine of its slope squared and a shaded cell
     not at all, so a steep or shaded face takes the colour of its rim, foot
     and ledges (3 m mean, else 8 m); with no lit ground near it keeps its
     paint. The photo is the one of the survey (`satellite_photo.png` when a
     season changed the map). The other rules go on grass, and on scrub only
     where the imagery shows it bare. Without imagery the first three rules hold on grass by
     slope alone. It is never under lidar canopy of `canopy_m` (2.5 m) or
     more, and patches under `min_m2` (100 m2) are left out.
     `exclude: [{x, y, r_m}]` circles in the map CRS get none, and neither
     does any `output.headlands` zone (Point Sur's dark rock is not soil).
     `include: [{x, y, r_m}]` circles make every grass, scrub and rock slope of
     24 degrees or more in them cut bank, whatever the imagery shows.
   - `creek_fringe` (`BB_CreekFringe_01`): lush grass with nettle, dock and
     oat grass, 3 m (`near_m`) beyond the cut of every creek through grass,
     and out to 6 m (`far_m`) where NDVI is 0.18 (`ndvi_min`) or more.
   - Grass here is `grass`, any `*_grass` surface and its splits
     (`dry_grass_green`, `dry_grass_bare`, `rocky_grass`). No strip or cut
     bank crosses a dune field: the export writes its cells (the field and
     the scrub frayed into it, swale and green dune grass included) to
     `handoff/dune_field_mask.png`, and the edge step leaves them alone.
   - A wrong key or value stops the profile load.
   - Masks are `handoff/surface_<name>.png`. In `surface_layers.json` the
     layers sit after the forest floors (verge, creek_fringe) and over rock
     (cut_bank). Cut bank wins over creek fringe, and creek fringe over
     verge.
   - `report.json` `handoff.edges` holds the hectares per layer and per
     cut-bank rule. `handoff.surface_layers` and `surface_masks` include the
     late layers. `biome-brain objects <bundle>` does not repaint them.

   **Lush canyon floors** (`lushcanyon.py`, `canyonplants.py`; profile key
   `output.lush_canyons`: on in every profile, `false` turns it off, a dict
   changes its numbers). Needs `--features` (it reads `rivers.layer`).
   - The zone comes from the canyon itself, not from the land cover's
     polygons. A cell is canyon floor within 80 m of a creek and at most 8 m
     above it, or within 40 m and 15 m up. It is lush where the lidar shows
     canopy of 2 m or taller on `cover_min` (0.45) of the ground around it and
     the imagery is not brown (NDVI `ndvi_min`, 0.12, or more). Within 16 m of
     the channel a closed canopy counts whatever the NDVI (shadow), and within
     8 m half the cover or NDVI `ndvi_green` (0.22) is enough. A gap in the
     green bank is closed unless the imagery shows bare gravel.
   - A creek falling over 9% has a zone of 30 m and 7 m up; one over 18% is a
     gully: 14 m, ground paint only. Under mapped redwood the zone ends
     `redwood_m` (25) from the channel. None on ground under 2 m above the
     sea or within 25 m of it, in a dune field, on a road bed, or within 4 m of
     a building. Without lidar: green NDVI over mapped forest or scrub within
     30 m; without both: mapped tree forest within 15 m.
   - Ground: `canyon_floor` (`BB_CanyonFloor_01`: dark moist litter under tall
     ferns, nettle, broad-leaved herbs and seedlings, ground cover only, no
     entities) to the water's edge; the pebble `riverbed` is drawn in to 0.5 m
     beside the water. Ground over 46 degrees within 30 m of the channel is
     `canyon_wall` (`BB_CanyonWall_01`: grey rock with ferns, dry tufts and
     bramble).
   - Plants: `objects/canyon.csv`, the game's own models (`MODELS` in
     `canyonplants.py`): a tree per lidar crown and more where the canopy has
     no clear top, as tall as the lidar says (alder, crack willow, and birch
     and rowan for the pale leaning trunks; hornbeam for bay, lime for big-leaf
     maple; spruce for redwood only where the map has redwood or a crown passes
     34 m); sallow, elder and hazel thicket; bramble and burdock; logs,
     stumps, root plates, a log across the creek every 70 m or so; stones at
     the water; rock ribs and ledge plants on the walls. No count cap, only
     spacing. Trunks and logs stay off roads, trails, water, buildings and
     hand-placed objects; crowns may hang over them.
   - The forest outlines, the lone trees and the scrub bushes are cut out of
     the zone. `plants: false` keeps the paint and leaves the forests as they
     are. `trees` and `enfusion --write` make the same `canyon.csv` again;
     `objects` does not touch it.
   - Rows are like the other CSVs, with an optional 9th number (metres above
     the ground, as in `handplaced.csv`). `#block x0 z0 x1 z1` lines go before
     each 256 m block: the plugin skips the blocks outside its tile.
   - `handoff/lush_mask.png` (240 floor, 160 gully, 80 wall; +1 where the map
     has redwood), `handoff/lush_canyons.json` (the settings used);
     `report.json` `handoff.lush_canyons` (hectares) and
     `handoff/tree_budget.json` `canyons` (counts per kind and model, trees per
     ha, the densest 1,024 m square). The trees are not part of `total` there.

   **Objects placed by hand** (kept across every rebuild). Put a CSV per
   site in `placements/<profile name>/<site>.csv` (or the folder
   `output.objects.placements` names; `false` turns it off, `true` is the
   default folder). Header row, then one row per object:
   ```
   prefab,easting,northing,height,yaw,scale,note
   "{F08D8E78433D713A}Prefabs/Structures/Houses/Shed/Shed_01/Shed_01.et",598641.8,4018477.6,ground,0,1,shed below the lighthouse
   ```
   - `prefab` is a game resource name. One Biome Brain does not know
     (`stockmodels.py`) is placed and reported. `PLACEHOLDER_<KEY>` is
     mapped at import by `prefab_mapping.json`, with that key's
     `yaw_offset` added, and a key the built-in mapping lacks is a warning.
   - `easting`/`northing` are where the model's pivot stands, in the
     profile's CRS (EPSG:26910 at Point Sur), not local map metres: one file
     serves a window and the full map. Values under 1,000, or a row off the
     map that would lie on it read as local metres, are errors.
   - `height` is empty or `ground`, or `ground+0.5`/`ground-0.3` (metres
     above or below the ground, at most 100).
   - `yaw` is compass degrees clockwise from north (the model's +Z), default
     0. `scale` defaults to 1 (0.1-10). `note` is free text. Lines starting
     with `#` are comments.
   - The object step (`run`/`bundle-full` with objects, and `biome-brain
     objects <bundle>`) reads the folder as it is now: a deleted folder
     means no hand-placed objects. It copies the files into
     `objects/handplaced_sites.json`. A re-pick of a bundle away from the
     checkout uses that copy and says so. A profile with no site folder
     writes no hand-placed files.
   - It writes `objects/handplaced.csv`: clipped to the map square (no limit on
     rows unless `output.limits.handplaced` or `output.objects.handplaced_max`
     sets one; a wrong value, or a `placements` that is not true, false
     or a folder, stops the profile load; a relative folder is read from the
     profile file's own folder). Y is the shipped heightmap as the
     Workbench terrain holds it, plus the offset. A row with an offset
     carries it as a 9th number, which the Workbench plugin keeps over the
     live ground (entity `BB_Obj_handplaced_<n>_z<cm>`, also after
     settling). It also writes `objects/handplaced.geojson`, the footprints.
   - Generated objects make room: a mapped building outline 30% of whose own
     area a hand-placed building covers gets no model (it comes back when
     the row goes); a generated building model on a hand-placed object is
     fitted again inside its outline, and left out only if it still
     overlaps it by over 1 m2; fence, wall, road-side fence and guard rail
     pieces, site objects (by their width) and poles on a hand-placed
     footprint (1 m around it) are left out; lidar lone trees (3 m) are
     dropped (before a tree limit), so the room goes to other crowns; bushes
     and boulders (1 m) are taken off. Before the door of a building whose
     door is known (`prefab_sizes.DOORS`: the cabin `Shed_02_square`) 3 x 3 m
     and 1.5 m round it (crowns) stay free of trees, bushes, canyon plants and
     stones the same way (`handplaced.geojson`, `door: true`). Hand-placed
     rows are not moved or left out for it.
   - The doors and furniture of hand-placed buildings count in
     `objects.nested_entities` and are paid first from a `building_entities` limit.
   - `report.json` `objects.handplaced` holds `rows`, `sites`, `outside`,
     `unknown_prefabs`, `errors`, `over_cap`, `nested_entities`, `cleared`
     and `problems`. `manifest.json` has a `handplaced` layer row. The
     Workbench plugin imports the file like `sites.csv`.
   - Check site files without building: `biome-brain placements <files or
     folders> [--bundle <bundle>] [--json]` (read-only; exit code 1 on an
     error). `placements/point-sur-20k/point-sur-lightstation.csv` is the
     example (3 rows: a shed, a water tank, a picnic table).
   - A prefab of Biome Brain's own (`/BiomeBrain/`) is placed only once its
     `.xob` is in `enfusion/addon`; the log names the ones left out. A
     `enfusion/notches/<name>.json` (`notches.py`) also cuts the terrain down
     to that model's floor, as the last height step (held again after the bridge
     banks and the river channels): lowering only, on cells of
     2 m or less, noted in `objects/notches.json`. Move such a row and the map
     must be exported again (a re-pick leaves the model out). The sea cave at
     Bixby Creek beach is the only one so far: `docs/bixby-cave.md`.
   Forest areas in `handoff/vegetation_outlines.txt` are cut back from the
   roads of `roads.layer` (half the road width plus 1 m) and 8 m back from open
   beach sand (`enfusion.SAND_CLEAR_M`: the riparian band followed a creek over
   the beach to the sea), merged per forest
   type (cut at clearings of 500 m2+; tree patches under 2 ha fold into the
   tree type they touch) and carry a density scale: with a lidar canopy the
   area's canopy cover, else that of its density class. Only under a tree
   limit are they thinned (`FOREST_TYPE_WEIGHT`: redwood and riparian least
   without lidar). Forest types are coniferous, deciduous, mixed,
   redwood (tall spruce, its birch turned hornbeam for a tanoak/bay
   understory) and riparian (alder and crack willow: a ragged band about 7 m
   beyond each river bank, 6 m along creeks in open ground, cut out of the
   other forest; the trees are cleared to the river's local width, from
   `rivers_water.geojson` beside `rivers.layer`, not its widest point). The plugin swaps the birch in Reforger's generators for the
   forest's own species at the same size.

   **Roads + trails export** (optional). Add `--roads` to write
   `out/<profile>/roads.layer`: one spline-only `SplineShapeEntity` per road
   and trail, in local metres (SW corner = 0,0, +X east, +Z north),
   terrain-following (Y sampled from the DEM every 5 m, de-spiked, smoothed
   and held to 25% grade, 50% for trails). The lines are shaped first (Road
   shape, below); foot trails under 20 m are left out. Each
   entity names its Arma
   Reforger road prefab (`RG_Road_*` / `RG_Trail*`) and the paste-ready
   `{GUID}path.et` form in a `//` comment; `objects/roads_reference.csv`
   repeats it per road. The file holds splines only: a nested generator hangs
   the editor at 4% on load. `Build-EnfusionMap.ps1` adds the road generators
   at import; only a hand import needs a `RoadGeneratorEntity` dragged onto
   each spline. Uses `sources.roads`, so set that
   to `geofabrik` for full OSM trail coverage (TIGER has almost no trails).
   **Road surface** (`roadsurface.py`, always on). What a road is made of
   comes from OSM's own tags (`surface`, `tracktype`, `smoothness`, `width`,
   `lanes`, `lane_markings`) before the rule by class: the Old Coast Road is
   `unclassified` and a dirt road. Where the tags come from, best first: the
   road source's own columns; `sources.roads.tags_file: {path, layer}` (a
   local file with `osm_id` and the tag columns); a lookup by `osm_id`, kept
   in `<osm cache>/osm_road_tags.json` (read again after `cache_days`; a failed
   lookup keeps the old answers; `--no-osm` reads the file only). The lookup
   is one Overpass request for the map, else the OSM API in requests of 200
   ways, at most 10 per map (2,000 ways, the longest first). Ways it did not
   reach (a city) take Overture Maps' `road_surface`, one query by OSM way id
   (`overture`; needs duckdb). `docs/road-sources.md` has what the other
   sources (TIGER, county, Forest Service, HPMS) are worth.
   `sources.roads.drawn: [{highway: "service:paved:7", line: [[e, n], ...], instead_of: [<OSM way id>],
   name}]` draws a road by its middle line in the map's CRS and leaves out the
   OSM ways it replaces (a car park OSM has as an outline); a mistake stops the
   profile load. `sources.roads.surface_lookup: false` turns it off. TIGER has no OSM ids
   and no surface: the class rule.
   - Untagged pieces of one name that join take the surface their tagged
     neighbours agree on (`neighbour`), unpaved only from a piece of their own
     class group or a higher one (through roads; unclassified, residential and
     living streets; service lanes and tracks): a gravel lane does not make a
     street gravel. Between asphalt and dirt, and everywhere else, the class
     rule holds (`class`).
   - Unpaved: `dirt` (dirt, ground, unpaved, sand, ...) is `RG_Road_Forest_01`
     (tan), `gravel` (gravel, compacted, ...) `RG_Road_Dirt_02` (grey,
     stony), `grass` `RG_Road_Dirt_01` (grass in the middle). RoadWidth by
     the `width` tag, 4 m for one lane, 6 m for two, else
     `roadlayer.UNPAVED_ROAD_M` (unclassified 5.5, residential 5). One road of
     one name has one look and width, its pieces mapped as tracks too. No
     painted lines, no guard rails, `road_shape` limits of a lane; it runs in
     under the asphalt of the road it ends on, whose edge line opens for it.
     Service roads and tracks keep their look when they are unpaved.
   - Residential and unclassified roads are asphalt without painted lines;
     `lane_markings=yes` gives them the dashed ones (`residential:lined`).
   - A service road or track tagged paved gets plain asphalt, 4 m wide.
     `lane_markings=no` or `lanes=1` takes the painted lines off (not off
     motorway, trunk and primary).
   - The answer rides in the `highway` value, as `class:surface[:width]`
     (`unclassified:dirt:5.5`, `tertiary:paved`), in the road frame, in
     `roads.layer` and in `road_lines.geojson`. Code that compares classes
     must use `roadlayer.base_class`.
   - `roads_reference.csv`: `highway` (the class alone), `surface` and
     `width_m` as drawn, `surface_from` (`source`, `tags_file`, `lookup`,
     `overture`, `neighbour`, `class`). `report.json` `roads.surfaces`: roads and km by
     surface and by origin.

   **Road shape** (`output.road_shape`, on by default for every map;
   `roadshape.py`). OSM draws a road as straight sticks beside the real one,
   and the game drapes the asphalt on the shipped ground: its road generators
   level the terrain in the editor only, a tiled build saves none of it. So
   the lines and the ground are made right before anything reads them. Parts:
   - `snap`: the line moves sideways onto the flat strip the DEM shows (at
     most 5 m for motorway to secondary, 4 m for tertiary and residential,
     3 m for service roads and tracks, foot trails not at all). With no clear
     strip, on a bridge, or beside a bigger road it stays. In a town (three
     or more street corners within 200 m) it stays too: the flat strips there
     are yards. `carmel` sets `snap: false` for the whole map.
   - `curve`: ways that go on as one road become one smooth line. The bend
     changes gradually, no bend is under the class's least radius (25 m main,
     10 m minor, 6 m service, 4 m track) unless none that wide fits; a
     hairpin opens to 1.35 x half the road's width, and a closed way that is
     nearly a circle (a turning circle) stays that circle. Elsewhere the line stays
     within 1.2 m of the snapped one. Spline points are 8 m apart on main
     roads, 5-6 m on the others, closer (2.5 m at least) in tight bends. The
     painted lines are cut from the same curve. Ways alike in class, bridge,
     tunnel, layer and direction become one row. A bridge with a model of its
     own (`bridge_models.py`) never moves: the road comes to it.
   - `profile`: the road's height along the line, with limited change of grade
     (0.15% per metre on main roads) within 2.5 m of the ground (1-2 m on
     small roads). It meets a bridge at its deck's height and a bigger road
     at that road's height, level with it as long as the two beds overlap.
     From there it may ramp at 15% past its own limits. A street in a town
     stays within 0.4 m of the lidar, with shorter humps and 2% per metre.
     A side road that
     starts at a bridge's end (Old Coast Road at Bixby) meets the deck's
     height, filled up to 6 m there; one that passes under does not. What a
     service lane's line hangs over an edge is cut off (45% and over, a drop
     of 4 m or more, within 60 m): a dead end, or the outer bend of a turnout
     that comes back to where it left. A lane that leads on stays whole.
   - `bed`: the shipped heightmap is set to that height across the asphalt and
     a shoulder (0.75 of a cell at least); main roads lean up to 4% into
     their bends. The hillside runs into it over 2 x the cut or 2.5 x the fill
     (at most 9 m), and no road cuts or fills a cell more than 4 m (main),
     3, 2 or 1.5 m (up to 4 m on a ramp to a bigger road); where two beds
     overlap the two add up. None under decks, on a mapped bridge
     that gets no deck (it would dam the water), in the sea, at a building
     (from 0.5 m past the asphalt on), or for foot trails. Only with `--roads`.
     Biomes, slopes and rock paint come from the ground without the beds.
   - `joins`: a smaller road ends 0.3 m inside the asphalt of the paved road
     it meets or crosses, earlier at a slant, so it never covers the edge
     line; what is left under 5 m is dropped. An unpaved road drawn along
     another within 1 m for 8 m is drawn once. Roads on a bridge, in a tunnel
     or on another layer pass over or under; two carriageways both stay.
     An unpaved lane opens the edge line over its own width only, and not at
     all where it leaves at under 30 degrees (a gravel turnout: the line runs
     past it); a paved road opens it as before.
   `road_shape: false` (or `{enabled: false}`) turns all of it off,
   `road_shape: {snap: false}` one part; any other key or value stops the
   profile load. The shaped lines reach the carve masks, road-bed paint,
   guard rails, fences, objects, rivers and bridges. `run-full` shapes them
   on the same heights as `bundle-full`, so after an update or a change of
   this key run `run-full` again (`bundle-full` warns).
   `report.json` `roads.shape` holds how far lines moved and the beds' hectares,
   cut and fill; `roads.joins` the cuts; `roads.bad_segments` how many
   segments the game will log as invalid (a bend tighter than half the
   RoadWidth, `roadshape.bad_segments`). Point Sur 20 km: 602 such segments on
   78 roads before (the game logged 568 on 78), 28 on 11 after; Highway 1's
   sideways slope over 8% on 23% of its length before, 0% after.
   Not yet seen in Workbench or the game.
   **Painted lines** (with `--roads`). Main roads are striped with the
   game's own line generators, as splines of their own in
   `out/<profile>/road_markings.layer` (`Road_<n>_<kind><k>`, in the world
   `BB_Road_*`, so `-Update` and `Remove-BiomeBrainImport.ps1` take them);
   `Build-EnfusionMap.ps1` imports them after the roads. `primary` and `trunk`
   (Highway 1) take `RG_Road_Asphalt_E_01` at RoadWidth 10 (8.85 m of
   asphalt; was `E_02` at 8 m) with a double yellow centre (two
   `RG_Runway_Line50_01_Yellow`, 0.12 m wide, 0.12 m apart) and white edge
   lines (`RG_Runway_Line50_01`, 0.15 m, 3.675 m out). `secondary` gets a
   double yellow centre, `tertiary` a single one, `motorway` white edges;
   residential and unclassified are bare `E_01` (no lines; see Road surface). A one-way
   road has no centre line and a yellow edge on the left of its travel
   (OSM `-1`/Geofabrik `T` run against the line). Side roads are drawn
   narrower than Highway 1 (`roadlayer.ROAD_WIDTH_M`: secondary RoadWidth 8,
   tertiary, residential, unclassified and links 7, living_street 6; stock
   was 12): the plugin sets RoadWidth from the `| width: <m> |` of a road's
   roads.layer line, before `fq:`. Lines open where another road (not a foot
   trail, track or cycleway) meets them, over its drawn asphalt plus 2 m
   each side, where its centreline crosses that line: the edge on its side,
   every line where a road crosses (none under or over a bridge, tunnel or
   another OSM layer). The next way of the same class within 45 degrees of
   straight goes on as the same road, its lines joined; lines stop 2 m short
   of a dead end. A side road with its own painted lines
   (`E_01_DashedLine`) that ends on a striped road stops at that road's
   asphalt edge (less 0.3 m), so its white lines do not cross the highway's
   lane. A profile changes it per class with
   `output.road_stripes: {primary: {centre: double_yellow|yellow|none,
   edges: white|none, road: <asphalt RG_Road_*>, road_width_m: <m>},
   tertiary: false}`, or `output.road_stripes: false` for no lines (Highway 1
   then is `E_02` again). `objects/roads_reference.csv` has
   `generator_width_m` and `markings` per road. Guard rails and the objects
   kept off roads follow the drawn width. Point Sur, 2 km window: 10 lines
   on 2.6 km of Highway 1 (20 entities); about 180 lines on the 20 km map.
   **Road bridges** (with `--roads`; `output.bridges: {enabled: true}`, on in
   `point-sur-20k` and `big-sur`; `bridges.py`). A road way mapped
   `bridge=yes` whose ground falls 4 m or more under the straight line between
   its ends (`min_gap_m`; at least 12 m long, a grade under 10%, ground nowhere
   over 1 m above the line) becomes a deck: its spline in `roads.layer` runs
   straight between the road heights 4-14 m behind each end and is marked
   `| bridge: deck` (before `width:` and `fq:`); the plugin builds no spline
   and no road generator for it, so nothing reshapes the canyon. The deck is
   laid from `objects/bridges.csv` (`"prefab" X Y Z Yaw 0 Roll 1`, Y the
   pivot's absolute height, Roll the deck's rise): the game's
   `ConcreteBridge_01_Narrow(_Long)_PillarSmall` pieces (26 and 13 m, 10 m
   wide, own asphalt and railings, a road-network bridge component) end to
   end over the gap, and under every joint off the ground a pier of stacked
   `ConcreteBridge_01_Pillar_narrow` (11.35 m each, the lowest 1 m in the
   ground). In the world they are `BB_Road_Bridge_<n>_Y<mm>`: the height is in
   the name and every settle puts them back at it. The deck covers the gap
   only; the rest of the way stays a road on the ground, and an end under 8 m
   goes on the road that continues there. The heightmap is graded to the deck
   ends (the road bench over the last 8 m, faded out by 20 m) and bank over
   the deck's first metres is cut. Road-bed paint stays off the deck, the
   creek under it flows on uncut (no culvert), a deck gets no painted line
   (the stock deck has no centre line; a line spline would lie in its plane)
   and no guard rail (`roads_reference.csv` `bridge` 1; it has railings), and
   trees, fences and houses are kept off its line like any road. Caps:
   `max_pieces` 200, `max_pillars` 400. `report.json` `roads.bridges` lists
   each deck (pieces, pillars, heights, approach grades) and the bridge ways
   left on the ground (`not_decked`, why). Point Sur 20 km: 15 decks (Bixby
   Creek with its own model, Rocky Creek 117 m, the Little Sur and the Big Sur
   River, eleven side roads), 38 pieces and 31 pillars (about 70 entities).
   An end of a road on a deck, where the next spline of the same road takes
   over, or where a paved side road stops on another road's asphalt carries
   `| flush: start|end|start+end |` in its `roads.layer` line
   (`roadlayer.flush_ends`): the import gives that end no end piece, so the
   asphalt runs up to it instead of fading out over its last 4 m. Road-bed
   paint stays under a deck's ends where the ground is less than 2 m below
   (`bridges.UNDER_CLEAR_M`), or plants stand through the deck.
   **Bridges over rivers** get a deck whatever the drop: a way mapped as a
   bridge (roads and tracks, not foot trails) that crosses a mapped
   `waterway=river` or canal. `load_roads` marks it (column `over_water`; the
   waterways of the features export, read with or without it). The deck covers
   the channel and 2 m of each bank, past the mapped way's end by up to 10 m,
   its underside 0.6 m over the water at least; where the road is lower the
   deck is lifted (`lift_m`) and the road beds climb to it over 20-40 m; it is
   never steeper than `max_grade`. A bridge over a creek gets a deck the same
   way (0.2 m of air) unless it would lift the road over 1 m: then the creek
   keeps its culvert, as under any road. Point Sur 20 km: 15 decks (6 without
   this rule), among them both Coast Road bridges over the Little Sur; 4
   bridge ways of foot trails over a drop stay on the ground. Carmel: none.
   A bridge can have a **model of its own** (`bridge_models.py`; only Bixby
   Creek Bridge so far, the real arch): three sections (`BB_BixbyBridge_01_South`,
   `_Arch`, `_North`) take the place of the deck pieces and piers in
   `bridges.csv`. `load_roads` then lays the mapped way on the real deck's line
   (217.6 m, from the lidar) and bends Highway 1 within 45 m to meet it. On by
   default for a bridge way with both ends within 30 m of the real ones;
   `output.bridges.models: {bixby: false}` (or `models: false`) gives the stock
   deck. The model is used only when its three `.xob` files are in
   `enfusion/addon` and the prefabs name them (they are, since 15 December
   2026; seen in the game); without them the bridge is the stock viaduct and `report.json` `roads.bridges.models_not_imported` says so.
   Build and import steps: `docs/bixby-bridge.md`.

   **Satellite refine** (optional, US) is an upstream vegetation refiner. It is
   a profile source, not a CLI flag. Set `sources.imagery.enabled: true` (and
   optionally `sources.imagery.year: <YYYY>`) in the profile, then run. It pulls
   NAIP NDVI to sharpen canopy density, carve clearings, and detect lone trees
   (with a lidar canopy the lidar finds them; NDVI then only rules out bare
   ground, saved as `handoff/ndvi.png`).
   It also gates rock paint: steep ground (38°, 55° under scrub and dry grass) is painted
   rock only where NDVI is under 0.2 (`enfusion.ROCK_NDVI_MAX`); without
   imagery, slope alone decides. It does not change a biome's species, except:
   with `sources.imagery.open_scrub_to: <grass biome>` (set in `big-sur` and
   `point-sur-20k`), open
   summer-dry grass inside mapped scrub (NDVI under `open_ndvi_max`, 0.15, in
   patches of 200 m2+) becomes that grass biome. With a lidar canopy
   (`sources.canopy.path`) a cell opens only where the lidar also sees no
   shrub over the same 5 m: mean canopy under `open_chm_max_m` (0.4 m) and
   under `open_shrub_max` (0.2) of it `open_shrub_min_m` (0.5 m) or taller.
   Dormant summer sage is as brown as dry grass to NDVI; the lidar tells
   them apart. Cells the lidar did not survey keep the NDVI rule;
   `open_lidar: false` turns the lidar check off. Point Sur window: 179 ha of
   scrub opened by NDVI alone, 38 ha with the lidar (looser: 1.0, 0.6, 0.3
   gives 90 ha). The scrub the lidar
   keeps takes bushes like any scrub. `open_lidar` must be
   true or false and the three limits finite numbers (`open_shrub_max`
   0..1, the others 0 or more), else the profile load stops.
   The satellite map keeps the photo's own colours; nothing grades it by
   default, headlands included. `sources.imagery.satmap_grade`, the old
   dry-season grade, is gone: the key is still checked, and an old profile
   loads with a note on stderr, read as `output.season: {name: summer,
   strength: <its strength>, weather: false}` (its other keys do nothing; with
   an `output.season` of its own it is ignored).

   **Season of the grass** (`season.py`; months, sources and confidence in
   `docs/seasons.md`). `output.season`, or `--season` on `run`, `run-full
   --bundle` and `bundle-full`: `satellite` (default, and in every profile:
   the photo as it is), `spring` (February-April, nearly all green),
   `early-summer` (May-June, turning), `summer` (July-August), `indian-summer`
   (September-October). Also `{name, strength: 0..1, weather: false}`. A
   season moves only the grass: each place gets a green index from its height,
   slope direction, distance to the sea and hollows (a fit on Sentinel-2
   greenness of 138 grass plots), the photo's grass is moved so that its mean
   over 100 m has it, at its own brightness and blue and no further than the
   photo's own golds and greens go (`GOLD_END`, `GREEN_END`), and the ground paint is
   chosen from the moved map. Trees, scrub, rock, sand, roofs and dune fields
   keep the photo. It also sets the weather (`spring`, `early-summer`:
   `ca-coast-shoulder`; `summer`: `ca-coast-summer`; `indian-summer`:
   `ca-coast-indian-summer`) over `output.weather`, not over a
   `"{GUID}path.conf"` of your own; `satellite` leaves the weather alone.
   ```bash
   biome-brain season <bundle> indian-summer     # [--strength 0.5] [--keep-weather]
   ```
   changes a finished bundle (no download, no re-run; takes the build lock;
   about 12 s for 5 km, 5 min and 6 GB for the 20 km map):
   `satellite_map.png`, `surface_dry_grass*.png`, `surface_layers.json`, and
   `season` in `manifest.json` and `report.json`. It is the same step every
   build ends with. Always from the photo, kept as `satellite_photo.png` and
   `handoff/photo_grass/`, so seasons do not add up, and `satellite` puts both
   back byte for byte. A built world then needs the satellite map and the
   ground paint written again (`Write-SatelliteMap.ps1`,
   `Write-SurfaceLayers.ps1`, Workbench closed) and, for the weather,
   `Update-Atmosphere.ps1 -Weather <name>`; no import.
   With imagery on, the bundle's `satellite_map.png` is NAIP at 1 m
   (`sources.imagery.satmap_m_per_px`, default 1.0; at most
   `satmap_max_px`, 20480, per side), and `Write-SatelliteMap.ps1` stores it
   at that resolution (pixels per terrain tile taken from the image: 256 on a
   2 m map). A satellite map from elsewhere (a QGIS export, any CRS, RGB):
   set `sources.imagery.satmap_file: <path>`. It replaces NAIP in
   `satellite_map.png` only (resampled to the grid, sea and shore cleaned);
   NAIP still feeds NDVI and the tree finder. A missing file falls back to
   NAIP.

   **Headlands and rocky slopes** (`headland.py`). Profile key
   `output.headlands`: a list of zones, each `{name, center: [e, n],
   radius_m}` or `{name, polygon: [[e, n], ...]}` in the terrain's CRS
   (optional `rock_slope_deg`, 0-90, and `fade_m`, over 0). A bad zone stops
   the profile load. Inside a zone, rock paint needs only 32 degrees and no
   NDVI. The limit is 5 degrees lower per metre the ground stands above its
   mean within 8 m (ribs), higher in gullies, and jittered by world-lattice
   noise (±6 degrees, 10 m). It fades to nothing at the zone's edge (a
   circle is at full strength out to 75% of its radius; a polygon from
   `fade_m`, default 100 m, inside its edge), measured on the zone itself,
   so a `--window` that cuts a zone paints what the full map paints. Rock
   under 6 m wide, below 1 m elevation, or in patches under 100 m2 is left
   out. The rule works only in the zones' window (no full-map arrays).
   `point-sur-20k` and `big-sur` name the Point Sur rock (598604, 4018515,
   420 m): about 8 ha of rock on it (was 1.5). With NDVI, scrub under
   NDVI 0.10 is rock from 38 degrees (green scrub from 55), in patches of
   300 m2 or more (`SCRUB_BARE_MIN_PATCH_M2`: single noisy pixels made
   thousands of rock crumbs, each one more material in its block), its edge
   frayed into the scrub over 12 m in world-fixed clumps, only onto ground of
   30 degrees or more (`fray_bare_scrub`; with a hard rim a bare patch on a
   sage hill read as a pale stamped disc). Golden grass
   (`dry_grass` and any `dry_grass_*`) of 28 degrees or more (±3 jitter)
   under NDVI 0.10, in patches of 400 m2 or more, becomes `rocky_grass`
   (`BB_RockyGrass_01`: the golden blades with loose stones and rock debris
   as clutter, no entities): about 13 ha on the 5 km window.
   Write-SurfaceLayers puts it in the grass family. Rock (headland or not)
   and rocky grass win over the grass split and the dune fields where they
   meet. **Grey sea bluffs** (`bluffcolor.grey_bluff`): grass or scrub of 32
   degrees or more (±3 jitter) within 150 m of the sea, under NDVI 0.12, that
   the photo shows grey (redness under 0.03, the same shade and steep-face
   rule as `cut_bank`'s `photo`) is rock, in patches of 100 m2 or more.
   `BB_Rock_01` takes half its colour from the satellite map (SatMapBlend
   0.5, SatMapBrightness 0.33); its own is a dark brown-grey (albedo 0.068,
   0.060, 0.047), so rock is about half as bright as the sand, as in the photo
   and in pictures from the ground. From mid range it has strong relief
   (`MiddleNOPower` 1.5, 30 m repeat). Far off the terrain shows the satellite
   map, so a headland has the photo's colour there (no grade).

   **Outcrops** (`outcrops.py`, off by default, on in `point-sur-20k`).
   `output.objects.outcrops: {enabled: true}` writes `objects/outcrops.csv` in
   the last object step (`objects/outcrops.json` holds the setting;
   `biome-brain objects <bundle>` gives the same rows; switching it off
   removes both files and, on a re-pick, the report and manifest rows). No cap;
   `max: N` (a whole number of 0 or more, checked at profile load) sets one:
   whole groups are dropped, surf first, then shore, cliff, headland.
   - The models are the game's granite rocks under Biome Brain's own tint
     (`BB_Shore*`: 17 prefabs and 19 materials written by
     `assets/shore_rocks/write_rocks.py`, no new model): the colour of
     `BB_Rock_01`, near and far. Change both together
     (`tests/test_bluffcolor.py` holds them to each other).
   - `headland`: rock paint at least 6 m wide in an `output.headlands` zone:
     one rock or slab, or a cliff piece on faces of 50 degrees or more within
     40 m of the sea, plus 2-6 boulders and stones 2.5-8 m around it, groups
     22 m apart, ribs first.
   - `cliff`: rock paint outside the zones on faces of 42 degrees or more
     within 90 m of the sea and 3 m or more above it, not where the photo
     shows red soil or in a `cut_bank.include` circle: a cliff piece or a rock grown into the face, small ones
     where a ledge holds them, groups 20 m apart, ribs first.
   - `shore`: bluff toes and beach ends (under 30 degrees, 1-8 m above the
     sea, within 30 m of it, a 35-degree face at least 5 m higher within
     25 m): 3-12 stones and boulders, groups 22 m apart, 40% with a bigger
     rock. On sand paint 30% of the groups.
   - `surf`: sea bed up to 2.5 m deep within 40 m of a steep face, groups 30 m
     apart; a rock stands 0.4 m or more out of the still sea.
   - A group's small rocks keep (r1 + r2)/2 from each other and 0.6 of the
     big rock's footprint radius from its centre. Every rock keeps 3 m and its
     own radius off roads, its radius off hand-placed objects, 4 m off
     buildings, and stays out of river beds.
   - Rows are `"prefab" X Y Z Yaw Pitch Roll Scale`. Pitch and Roll are the
     degrees the model's +Z end and +X side are raised: 0.8 of the slope, a
     combined tilt of at most 35 degrees; cliff pieces stand upright. Y is
     the ground less a sink that puts the footprint into the ground all
     round. The Workbench plugin imports them with those angles and that
     sink and does not re-seat them (checked in Workbench).
   - `report.json` `objects.outcrops`: `pieces`, `groups`,
     `pieces_by_place`, `models`, `left_out_cap`. `ENFUSION_IMPORT.md` lists
     the file. Each is one entity. Point Sur 5 km window: 1,827
     (headland 516, cliff 278, shore 693, surf 340); 2.5 km window at Bixby
     Bridge: 1,048 (cliff 525, shore 233, surf 290).

   **Count limits** (`limits.py`): there are none. No class of objects is
   thinned, dropped or made plainer because of how many there are: natural
   spacing, the placement rules and the real canopy cover decide. A profile
   turns limits on with `output.limits`, one key per class; a key left out, or
   `none`, is no limit, 0 places none of the class, and an unknown key or a
   value that is no whole number stops the profile load:
   ```yaml
   output:
     limits: {building_entities: 60000, bushes: 40000, trees_per_km2: 6000}
   ```
   | key | counts | built in until 2026-12-15 |
   | --- | --- | --- |
   | `building_entities` | doors, windows and furniture of all buildings | 60,000 |
   | `fences`, `walls`, `roadside_fences`, `guardrails` | pieces | 6,000, 1,500, 3,000, 3,000 |
   | `power_poles` | poles, on lines and loose | 1,500 |
   | `sites`, `camp_tables` | site objects; tables per camp ground | 500, 10 |
   | `handplaced`, `outcrops`, `river_boulders` | rows | 3,000, 1,500, 4,000 |
   | `bushes` | scrub, dune and grass bushes together | 40,000 |
   | `trees` | forests and lone trees | 60,000 (no lidar) |
   | `trees_per_km2` | the same, per km2 of land | 6,000 (lidar) |
   | `scattered_trees` | groves and lone trees | a tenth of the total |
   - The settings of single classes still count when set, and win:
     `output.scattered_trees`, `output.objects.building_entity_budget`,
     `output.objects.handplaced_max`, `output.objects.outcrops.max` and a
     class's `max` in `prefab_mapping.json` or `output.objects.mapping`.
   - The object limits travel with the bundle in `prefab_mapping.json`
     (`_settings.limits`; edit them there for one bundle), the tree limits in
     `handoff/forest_inputs.json`. `bushes` and `river_boulders` apply at the
     feature export only. The old built-in numbers in a `prefab_mapping.json`
     from before are not taken for limits when nobody changed them; a tree
     number recorded in an old bundle stays until `trees <bundle> --scattered
     none`.
   - `report.json` `totals`: `limits` (those in force), `entities`, and
     `classes`: per class `count`, `per_km2` (of land) and `densest` (the
     fullest 1024 m square: `count`, `x`, `z`), with the doors and furniture in
     buildings (`building_entities`) and the trees the forest generators are
     expected to plant (`forest_trees`). `run`, `bundle-full`, `objects`,
     `trees` and `enfusion --write` refresh it and print it as one line.
   - Not limits, and always on: the spacing of bushes, crowns and pieces,
     slope and road rules, 5 materials per terrain block, spline points per
     road, image sizes.

4. **Check a result**. JSON for agents:
   ```bash
   biome-brain doctor <profile.path> --out out --json
   ```
   It reports what the profile has, what it needs, and what to run next.

5. **Inspect a raster/vector source** before using it:
   ```bash
   biome-brain inspect path/to/source.tif
   ```

6. **Build the Workbench world** (Windows, Arma Reforger Tools installed):
   ```powershell
   ./enfusion/tools/Build-EnfusionMap.ps1 -Bundle out/<profile> -AddonDir <addon dir> -World <name> [-TileSize 1024] [-Update | -Resume]
   ```
   Imports terrain, satellite, ground paint, roads, rivers, forests and objects
   (no manual generator or Object Import Tool step). `-TileSize 1024` for big
   maps (20 km: 3.5 h, 12 GB peak, before empty tiles were skipped and
   reopens cut; a memory guard pauses or stops cleanly between tiles). A world that already holds an import
   (`BB_Road_`/`BB_River_`/`BB_Veg_`/`BB_Obj_` in `<World>_Layers/*.layer`) is
   refused unless `-Update` (strips the old import from the closed world's
   layers via `Remove-BiomeBrainImport.ps1`, keeps user entities, rebuilds;
   terrain and ground paint come from the bundle) or `-Resume` (finishes a
   stopped build; `<AddonDir>/<World>.build_progress.json`). Not both. Other
   flags: `-Title -NoRoads -NoObjects -NoVegetation -NoShoreMap -NoAutoApprove -SatelliteUncompressed` (satellite tiles are BC1 by default, 1/8 the size). Output:
   `== <step>`, `== tile tI_J`, `memory: ...`, then `== done: ...`.
   `Remove-BiomeBrainImport.ps1 -AddonDir <dir> -World <name> [-WhatIf]`
   strips an import alone (world closed; backs layers up first).
   `Update-Atmosphere.ps1 -AddonDir <dir> -World <name> [-Weather
   ca-coast-summer|ca-coast-indian-summer|ca-coast-shoulder|ca-coast-winter|stock|"{GUID}path.conf"]
   [-Fog "Key=value,..."] [-NoOcean] [-WhatIf] [-Force]` puts this checkout's
   weather and ocean files into a built world and sets its weather, in seconds
   (and gives its terrain the physics preset `Terrain` where it has none: cars
   cannot drive in a world built before 15 December 2026):
   it copies the files and edits a few keys of the world's `.layer` text.
   Workbench and the game must be closed (`-Force`: neither has this addon
   open); what it replaces is backed up (the first backup and the newest
   `-KeepBackups`, default 2, are kept). The swell angle comes from the bundle's
   manifest (`ocean.swell_from_deg`). `-ShoreMap` also builds the shore map in
   a Workbench it starts and closes (the game must be closed; a world built
   from 14 December 2026 on has one already).

   **Models of our own** (`fbximport.py`). With the addon open in Workbench
   (`Start-Workbench.ps1 -Gproj <addon>/addon.gproj -Module ResourceManager -Wait`)
   and the `.fbx` files inside it:
   ```bash
   biome-brain import-fbx <addon>/Assets/.../*.fbx [--as model|animation] [--check]
   ```
   It picks the type from each file and Workbench never asks "model or
   animation": a mesh without keyframes is a model, an armature with keyframes
   and no mesh an animation. With both, or neither, the object property
   `bb_import` in the file (set by the script that builds it) or `--as`
   decides; without either the step stops, before Workbench is asked anything.
   A setting the file contradicts is refused. It writes the `.xob.meta` /
   `.anm.meta` first (materials by the GUID at the end of their names, collider
   presets from the `usage` property, surface materials, a GUID that depends
   only on the path in the addon), then calls the plugin's `BB_ImportSource`.
   An existing `.meta` is kept, so running it again rebuilds the model with the
   same GUID. `--check` writes nothing. Exit code 1 = not imported, with the reason.

7. **One build at a time** per PC (per user account), however it was started.
   What counts as a build: `run`, `run-full`, `bundle-full`,
   `enfusion --write`, `trees`, `objects`, `season`, `fetch`, `build-dem`, `lidar-canopy`,
   `import-fbx`, `wizard`, a build started in the GUI, `Build-EnfusionMap.ps1`,
   `Update-Atmosphere.ps1`, and `Remove-BiomeBrainImport.ps1` run on its own. A start while one runs
   changes nothing, prints what is running (what, since when, from the command
   line or the GUI, its log file, the GUI address; `biome-brain` on stderr,
   the `.ps1` scripts on stdout) and exits with code **75**. Wait and run it
   again. Never refused: `inspect`, `doctor`, `profiles`, `placements`,
   `status`, `enfusion` without `--write`, `fetch --dry-run`, `import-fbx --check`,
   `Remove-BiomeBrainImport.ps1 -WhatIf`, `Update-Atmosphere.ps1 -WhatIf`, `gui`.
   ```bash
   biome-brain status --json
   ```
   Read-only, exit code 0. Keys: `busy` (bool); `run` (null, or the running
   build: `run_id`, `kind`, `label`, `started_by` `command_line`|`gui`, `host`
   `python`|`powershell`, `pid`, `started` (epoch s), `elapsed_s`, `cmd`,
   `log_path`, `out_dir`, `profile`, `bundle`, `addon`, `world`); `gui` (null,
   or `url`, `pid` of the open GUI); `last` (the build that ended last:
   `run_id`, `label`, `rc`, `cancelled`, `ended`, `log_path`; `rc: null` means
   it died: killed, a crash, a reboot); `state_dir`. `busy: true` with
   `run: null` means a build is just starting: ask again.
   Exit codes of a build: 0 done, 1 failed (also: stopped from the GUI),
   2 bad arguments, **75** another build is running, **77** a big download
   needs `--allow-downloads` (step 0), 130 Ctrl+C (`biome-brain`
   commands; a `.ps1` build stopped with Ctrl+C is recorded as stopped).
   Every build writes its output, as it runs, to `<state>/logs/<run_id>.log`
   (UTF-8, newest 30 kept; a `.ps1` build's log is a PowerShell transcript).
   Lines GDAL or duckdb print straight to the console are not in it. `<state>`
   is `~/BiomeBrain/state`; set `BIOME_BRAIN_STATE_DIR=<full path>` to move it
   (the tests do; a path that is not full is taken from the home folder, not
   the working folder). Builds with different state folders do not see each
   other. The lock is held by the running process, so a killed build, a crash
   or a reboot never leaves the PC blocked. A checkout from before this rule
   takes no lock: it is neither refused nor shown.

## Web GUI

`biome-brain gui [--out out] [--profiles DIR] [--addons-root PATH] [--port 8713]`
serves a localhost control panel for humans. Agents should call the CLI
directly. The page is one card: "Where" (the map square and its size; the Size
list also holds the ready-made areas; a button swaps the map for own terrain
files), "Look" (the profile) and one button, "Build my map". "Options" (what
goes in, data sources, name and quick test, Workbench) and "Fix or redo a
step" (build finished map files in Workbench, `enfusion --write`, `trees`,
`bundle-full`, `doctor`) are closed until opened. In the page "map files"
means the bundle.

The button (`POST /api/build`, logic in `webgui/choices.py` and
`webgui/buildplan.py`) decides by itself; `POST /api/plan` takes the same
request, changes nothing and says what it would do (`says` is the one line
under the button):
- **One piece or tiled.** Over 8,192 height points on the longer side
  (`choices.ONE_PIECE_MAX`), and every ready-made area (a profile with `aoi`
  and `tiling`): tile by tile into `<out>/<name>_full`, then the bundle
  `<out>/<name>` (the code of `run-full` and `bundle-full`). Else in one piece
  (`run`). A tiled map from a place or own files gets its own
  `<name>_full/profile.yaml`, so `bundle-full` can be run on it again.
- **Then Workbench** (`Build-EnfusionMap.ps1`, addons under `--addons-root`,
  default `~/BiomeBrain/addons`), unless "Stop before Workbench" or a quick
  test is on, or Arma Reforger Tools are missing. Target: the addon this map
  went to before, else a new one named after the map. `-Resume` when that
  world has a stopped build of the same bundle and options, `-Update` when it
  holds an import, else a new world. `-TileSize 1024` over 4 km. The server
  starts this second step, so the page may be closed; if the server was closed
  between the steps, press the button again.
- **Bundle used again** when the same request made it and its Workbench build
  stopped, or never ran and the program has not changed since
  (`gui_build.json` in the bundle).
- **Download size**: the line under the button says how much is downloaded
  first when it is over 20 MB (`webgui/sizes.py` adds up what is not on the PC;
  `download: {checking, bytes, items, says}` in the plan; `checking` while the
  sizes are looked up, `wait: true` in the request waits for them). `confirmed:
  true` is the consent and goes into the job as `allow_downloads`. A step that
  ends with code 77 is offered again after a yes (`allow_downloads: true` in
  `/api/task` and `/api/build`).
- **A yes first** (HTTP 428 until `confirmed: true`): a big download, updating a world, and
  replacing another map's files of the same name.

The status card shows every map build in four stages, read from its log
(`STAGES` in `static/index.html`; a word renamed in a log line must be renamed
there, `test_page_stages_know_the_log_words` checks it). A step prints its line
when it is done, so a stage starts at the line before its first step:
- "Terrain and plants": up to `satmap` (one piece, else the first line of the
  next stage); tiled: all of `run-full`, then up to `handoff` of the bundle step.
- "Roads and objects": up to the `objects: N buildings` line.
- "Bundle": trees, forest outlines, report, up to `out`.
- "Workbench world": `Build-EnfusionMap.ps1`.

One build at a time (`doctor` excepted), and it is the same rule as step 7:
the GUI shows whatever build runs on the PC, also one started in a terminal
(what it is, where it was started, its log as it runs, how it ended, History),
and answers a start with HTTP 409 and that build's id. One GUI per PC: a
second `biome-brain gui` opens the first one's page, prints its address and
exits 0. Closing the page or the GUI's own window does not stop a build;
opened again, the GUI shows it, and the page brings the last choices back
(kept in the browser). Logs: `<state>/logs/<run_id>.log` for every build, and
a copy in `<out>/_gui_logs/<run_id>.log` for builds the GUI started. Stop in
the GUI ends a `biome-brain` build wherever it was started (its exit code is
1), and a build script started with `powershell -File` (Workbench stays open).
A build script typed into an open PowerShell window is stopped there, with
Ctrl+C.

## Profile schema (what you may edit)

A profile is one YAML file: `species` (palette), `biomes`, `fallback`,
`terrain`, `sources`, `geometry`, `output`. The `biomes` are ordered:
declaration order sets non-increasing weight. Each biome has a `when:` rule
that arbitrates placement. The first satisfied, highest-weight biome wins.
`when: null` is a catch-all.

`refine:` is a list of terrain re-class rules applied after land cover
(CALVEG claims included): `{to: <biome>, from: [<biome>, ...], when: "<expr>",
min_m2: 2000}` moves the `from` cells where `when:` holds; patches under
`min_m2` stay. `big-sur` uses it for redwood canyon floors.

Chaparral ground (`BB_RedSoil_01`) carries Biome Brain's dense shrub clutter
(`enfusion/addon/Configs/Clutter/BiomeBrain`) and blends in the satellite colour
past the clutter range. Road and trail beds take `BB_RedSoilBare_01`, the same
soil without the clutter (shrubs must not grow through a road). New worlds get a Pacific swell
(`BB_Ocean_01` + `BB_OceanSimSwell_01`); an existing world keeps its ocean
(set the world's `OceanMaterial` / `OceanSimulation` to change it).

Waves are two systems. The shore breakers run toward the land by themselves,
but only with the world's `ShoreSimulation` set (every import does it where it
is empty, on old worlds too) and a shore map: `Build-EnfusionMap.ps1` makes it
last (`BB_BuildShoreMap`: `<World>.smd`, `<World>_SMD.conf`, `.Shore/` beside
the `.ent`; a warning when Workbench writes none; `-NoShoreMap` leaves it out).
Build it again when the coast or the sea floor near it changes (a bundle made
before `output.shoreline` has other heights there, so its map is out of date
once the new terrain is in). The open-sea swell runs one way over
the whole map: `output.swell_from_deg` (compass bearing it comes from, 0 to
360; 315 in `big-sur` and `point-sur-20k`; left out, the side the sea is on)
goes into the manifest as `ocean: {swell_from_deg, swell_source, wind_angle}`,
and the build script writes `wind_angle` into the addon's copy of
`BB_OceanSimSwell_01.emat` (one angle per addon, so two coasts need two
addons). No sea, or sea all round with no key: the file's own 315 stays. The
engine's angle was measured in the game (14 December 2026, sea heights read by
script over 15 s): it counts from east toward north, where the swell goes
(`ocean.ANGLE_CONVENTION = "math_to"`, the same word in
`enfusion/tools/OceanAngle.ps1`): angle 0 ran east, 90 north, 315 south-east.
For a north-west swell that is the same number as a compass bearing, so 315
was right; other coasts were not. The build and `Update-Atmosphere.ps1` take
the angle from `ocean.swell_from_deg`, never from the stored `wind_angle`,
so a bundle made before is written right. The old ocean (angle 90) sent the
swell north, along the Point Sur beach instead of onto it, and there were no
breakers: that was the "wrong direction". Results and pictures:
`docs/workbench-tests/waves.md`.

`output.shoreline` (`shoreline.py`; on for every map, `false` turns it off) lets
the land run into the sea. The land/sea split calls every sea-connected cell up
to `sea_level_m` sea, and the sea-floor step gave all of them a floor that began
1.1 m deep, beside land that kept its 1.0-1.2 m: a wall of 2.0-2.6 m over one
cell along every coast, with the square outline of the grid. Now:
- The game's sea is at 0 m. `sea_level_m` (or 5 cm over the lidar's flat water
  where that is higher) goes to 0 m: the ground beside the sea is lowered by
  it, less and less up to `top_over_m` (6 m) above it (or
  `terrain.ocean.sea_to_zero_m`) and from 40 to 120 m inland. The waterline is
  then a height contour, not cell edges; the land keeps its area. Roads and
  buildings over 1.5 m keep their heights (12 m blend beside them; a trail on
  the beach goes down with it), low ground behind the
  beach stays 5 cm over the sea. `manifest.json` `sea_level_m` is 0.
- Under the water the lidar's own foreshore goes on, then a floor as steep as
  the beach above it (5% at least, 1:30 farther out), into the build's own sea
  floor by `floor_blend_m` (80 m). Past that nothing changes, unless the build
  found no floor or one under 3 m deep everywhere (a small map): then a shelf
  to 12 m.
- A shore that rises over 0.5 (27 degrees) within 12 m of the sea is rocky:
  the floor goes down with the cliff's slope, rough, and offshore rocks of the
  lidar stay. Under 0.22 it is sand; between, a mix, and the photo's pale sand
  or grey rock tips it.
- Paint: `wet_sand` in the swash (up to `wet_up_m`, 0.8 m, give or take 0.4 m
  of world-fixed noise) and on the shallow floor off sand, `rock` on a rocky
  shore and the shallow floor off it, down to 3-5.5 m. `sand` is no longer laid
  as a 6 m strip under cliffs, and the 30 m beach band behind it ends at 14 to
  46 m, in world-fixed noise (it copied the coast line as a straight edge). `Write-SurfaceLayers.ps1` paints `SeaBed_01`
  (dark, weedy) only where no layer paints: on the shallows and the sand's edge
  it was the black patches and the black rim.
- A waterway whose last point lies within 60 m of the sea on ground under 6 m
  runs on into it, so its channel and water cross the beach.
- `report.json` `shoreline`: `changed_cells`, `floor_raised_cells`. A bad key or
  value stops the profile load. `output.beach`'s seam ramp
  (`beach.shore_heights`) only runs with `shoreline: false`; its sand and
  satellite rules work with both.

`output.dune_fields` (set in `big-sur` and `point-sur-20k`: `el_sur_dunes`
and `point_sur_tombolo`) marks old dunes that the land cover maps as grass:
a list of `{name, polygon: [[e, n], ...] in the profile CRS, relief_m
(0.30; 0.25 in both profiles), max_elev_m (25)}`. Inside the polygon, grass-biome land (surface
`dry_grass` or `grass`) below `max_elev_m` is dune field where the ground is
rough (the DEM less its 20 m Gaussian, standard deviation over 20 m, over
`relief_m`; the sea first takes the nearest land height, so a window and a
tiled build see the same ground) or within 16 m of such ground (holes filled; `relief_m: 0`
takes all the grass, a sand flat). It is painted by the satellite: `sand`
under NDVI 0.03, 0.09 on crests (ground above its 8 m Gaussian), both
warped by 0.05 of world-fixed noise (`enfusion.edge_noise`, 12 m and 4 m)
so the sand frays into the grass (single cells left out), a damp swale
over 0.22 in hollows only, painted `dry_grass_green` (the olive grass; the
stock coastal grass, `water_edge`, read as a mint-green spring lawn),
`dune` (beach grass) between; without NDVI all `dune`. Dune grass over
NDVI 0.25 is painted the same olive, hollow or not (`DUNE_GREEN_NDVI_MIN`;
the pale beach grass blades took the photo's green and read as mint).
Every edge is then frayed (`enfusion.fray_edges`) in world-fixed clumps of
about 7 m (`clump_random`, `FRAY_CLUMP_M`; single cells vanish in the
writer's 3 m blur): the band is 18 m wide for sand (`DUNE_SAND_FRAY_M`; no
sand more than 0.08 NDVI over its limit), 6 m for swales, 14 m for the
field's own edge into the grass beside it (inside the polygon and below
`max_elev_m` only) and 16 m between the field and the scrub inside the
polygon (`DUNE_SCRUB_FRAY_M`). The scrub and green-grass parts are paint
only: biomes and bushes stay. Its grass bushes become dune
bushes. A bad entry stops the
profile load. Point Sur window: about 32 ha (first ground batch: dune 18, sand 10,
swale 3.7; the second frays the edges), none east of Highway 1.

`output.surface_materials` maps a surface name to an Enfusion terrain
material, `"{GUID}path.emat"`. Surfaces left out take
`Write-SurfaceLayers.ps1`'s defaults. Surface names, bottom to top
(`enfusion.SURFACE_PAINT_ORDER`): `grass`, `dry_grass`, `dry_grass_green`,
`dry_grass_bare`, `rocky_grass`, `crop`, `dirt`,
`scrub`, `sage_scrub`, `chaparral`, `forest_floor`, `oak_floor`,
`pine_floor`, `redwood_floor`, `verge`, `creek_fringe`, `dune`,
`water_edge`, `gravel`, `asphalt`, `sand`, `wet_sand`, `rock`, `cut_bank`,
`canyon_floor`, `canyon_wall`, `riverbed`,
`road_bed` (`verge`, `creek_fringe` and `cut_bank` are the late edge
layers, `rocky_grass` the headland rule's, `canyon_floor` and `canyon_wall`
the lush canyons'). A biome's surface comes from
`enfusion.surface_for`: the listed Big Sur keys, else whole words of the key
(`redwood` -> `redwood_floor`; `oak` with `woodland` or `savanna` ->
`oak_floor`; a conifer word, `ponderosa` or `subalpine` -> `pine_floor`;
scrub with `chaparral` -> `chaparral`, with `sage`, `sagebrush` or `coastal`
-> `sage_scrub`), else its kind. `dry_grass` is `annual_grassland`,
`perennial_grassland`, `valley_grassland` and `coastal_grassland`; other
grass stays `grass`, a green lawn (a profile whose grassland is summer-dry
sets `surface_materials.grass` to `BB_GoldenGrass_01`, as
`ca-south-coast-chaparral` and `ca-transverse-ranges` do).
The satellite photo decides the grass at the player's feet (`grasscolor.py`,
`enfusion.grass_mottling`): `dry_grass` cells, pasture (grass-kind biomes,
not a wet meadow) and built land with no biome are `dry_grass_green` where the
green index (G - R) / (G + R) of the bundle's `satellite_map.png` is over
`GREEN_INDEX_MIN` (0.022, the midpoint of the two materials' own colours),
else golden `dry_grass`, or `dry_grass_bare` (bare soil, trails, cattle
tracks) where the NDVI is under 0.0 and the photo is not green. The index is
the mean over 3 m of grass only, less 0.02 of world-fixed noise (`edge_noise`,
20 m and 7 m), then a 3 x 3 majority: patches fray, and ground near the limit
is clumps of both, which is the in-between colour (a third material would
bring the mean colour error from 4.7 to 4.1 of 255 levels, before the 60% the
materials take from the photo: not worth one of a block's five). Shade is not
green grass: a cell under 0.65 of the brightness of the grass around it takes
the lit grass beside it, and with none near, the NDVI's answer
(`INDEX_OF_NDVI`). Brightness never counts. Without a satellite map the NDVI
decides as before: green over 0.25, bare under 0.0, smoothed over 3 m. Bare
patches narrower than 14 m (`GRASS_BARE_MIN_WIDTH_M`) stay golden (they
read as small pale discs), and the rest fray into the gold over 10 m
(`GRASS_BARE_FRAY_M`, as the dune field edges do). No golden or green
default is left on a map that paints `dry_grass`; the stock lawn (`grass`,
Grass_01) read as a mint-green spring meadow. A wet grass biome keeps `grass`: one
whose key has a whole word `wet`, `marsh`, `seep`, `wetland`, `fen`, `bog`
or `spring` (`enfusion.WET_GRASS_WORDS`). Point Sur
window (5 km), NDVI rule -> photo rule: `dry_grass` 583 -> 415 ha,
`dry_grass_green` 82 -> 260, `dry_grass_bare` 30 -> 28; computed colour of
the grass paint against the photo: 20 -> 1.4 of 255 levels.

Biome Brain's own ground materials (`enfusion/addon/Terrains/BiomeBrain`,
ground cover in `enfusion/addon/Configs/Clutter/BiomeBrain`) are copied into
the addon when a layer uses them. Each is a stock material copied whole with
a few lines changed, built from stock textures and ground-cover models: no
entities, no cost to a server. The own tint of each grass material (`Color`
and `MiddleColor` times the texture's mean, and the blades') is the mean
colour the photo has on that class (`grasscolor.GOLD_CHROMA` and the like;
`tests/test_grasscolor.py` holds the `.emat` files to it), at the brightness
tuned in the game: gold is the photo's pale straw 1 : 0.95 : 0.78, not the
1 : 0.72 : 0.33 it was. Not seen in the game yet. Defaults: `dry_grass` = `BB_GoldenGrass_01`
(dry-grass footsteps; its blades, `BB_cp_GoldenGrass_01`, 0.55 m, take 0.6
of their colour from the satellite map; past the clutter range the gold
`MountainGrass_01_Middle_aut` texture at `MiddleBCRBlend` 0.6 and
`SatMapBlend` 0.6). Its ground cover, `BB_c_set_GoldenGrass_01`, has no
mask and one collection (`BB_c_collection_golden_forbs_01`), mixed evenly
over the field (Occurrence, 79 of 100): the stock false oat grass 46,
oat-grass tussocks (`BB_c_oat_grass_01`) 12, dry thistle 7 and its smaller
autumn form 3, rusty curled dock 4, yarrow 4, and knee-high grey Artemisia
mounds (`BB_c_golden_sage_mound_01`, Density 0.3, MaxDrawDistance 0.6) 3:
at full weight the grass views lost 10-17% fps and read orange from 25 m. A clutter set with no mask must name
exactly one collection (as every stock one does). `dry_grass_green` =
`BB_GreenGrass_01` (the stock mountain grass texture, tinted the photo's green, with
the golden ground cover, so no clutter seam at the gold, and olive blades
`BB_cp_GreenGrass_01`, the gold blades in green, taking 0.6 of their
colour from the satellite map as the gold do: the stock set's yellow flowers
and green blades read as a spring meadow), `dry_grass_bare` = `BB_GrassBare_01` (red-brown soil, short
sparse blades `BB_cp_GrassBare_01`, no clutter); both blend the satellite
map as the gold does and join its family in `Write-SurfaceLayers.ps1`
(a dropped one's ground goes to the golden grass). `oak_floor` =
`BB_OakFloor_01` (the same grass with leaf litter, the same
`SatMapBlend` and middle texture, but the older, warmer tints and blades,
`BB_cp_OakGrass_01`: the forest floors were left as they were), `redwood_floor` = `BB_RedwoodFloor_01` (dark duff,
ferns, moss; no satellite colour), `sage_scrub` = `BB_SageScrub_01` (dry
ground under low grey-green shrubs), `sand` = `BB_Sand_01` (warm buff, sand
footsteps, nothing growing; the colour is the game's fine sand texture
`ST_Dirt_Sand`, not `Dirt_03` with its pale pebbles, and only the relief is
still `Dirt_03`'s, nearly flat), `wet_sand` = `BB_WetSand_01` (the same sand at
0.6 of its brightness, smoother), `chaparral` = `BB_RedSoil_01`, `riverbed` =
`BB_RiverBed_01` (wet brown gravel from afar; its far colour was near black
and drew a creek as a black strip), `canyon_floor` = `BB_CanyonFloor_01`,
`canyon_wall` = `BB_CanyonWall_01`. `big-sur` and `point-sur-20k` also set `road_bed` =
`BB_RedSoilBare_01` and `rock` = `BB_Rock_01` (dark brown-grey; no ground cover: loose stones floated on its steep faces).
`grass`, `scrub` (`Heather_01`), `dune` (`BeachGrass_01`), `rock`
(`Rock_01`), `forest_floor` and `pine_floor` stay stock. A bundle exported
before these surfaces existed keeps its old masks and `surface_layers.json`:
a build from it changes the sand only. Export again (`run`, `bundle-full`)
for the new ground. Rules: steep land (38°; 55° under scrub and `dry_grass`)
is `rock`; no-biome land by the sea (within 600 m, under 40 m) is `dune`
where plants grow and `sand` where the satellite shows bare ground or in the
30 m beach band; at the water the shore step decides between sand, wet sand
and rock (`output.shoreline`). A terrain block (32 cells) holds 5 materials. Where more
meet, the writer keeps the road and river beds, the wet sand and the sea bed first, gives a shore block's sea bed to its wet sand or rock (a straight edge
in 3-5 m of water, not in the beach), drops the `verge`
first and the `creek_fringe` next (`DropFirst`), then the others with the
least paint in the block (beside wet sand, sand, dune and canyon floor
count 8 times their paint: a beach that went ended at a straight 64 m edge), gives a dropped material's ground to a like one in
the block (`Families`: the grass family is `grass`, `dry_grass`,
`dry_grass_green`, `dry_grass_bare`, `rocky_grass`, `oak_floor`, `crop`,
`water_edge`, `verge`, `creek_fringe`; `canyon_floor` is with the forest
floors, `canyon_wall` with `rock`; `cut_bank` is in no family, so a
dropped cut bank falls to the grass or scrub around it, never to the kept
riverbed or road bed), and prints `N of M blocks had more than 5 materials`. The base layer (the first surface
in paint order) shows only where no mask paints.

Air. A new world gets Everon's exposure (`Lighting_Eden.et` values), the
stock post-process stack (`GenericWorldPP_Default.et`), lens flares and the
wet shore band, Everon's ambient sounds, a sky probe (`EnvProbe_Eden.et`,
100 m over the map centre) and the stock fog. An existing world keeps its
air, also on `-Update`: `BB_ResetEnvironment` (NET API) removes the light,
post-process, fog, managers and ambient sound so the next import adds them
again. `output.environment: ca-coast` (set in `big-sur` and `point-sur-20k`;
manifest key `environment`) turns a new world's fog from grey to a cool
blue-white coast haze. `output.weather` (manifest key `weather_machine`)
sets the time-and-weather manager's `WeatherStateMachine` on every import:
`ca-coast-summer`, `ca-coast-indian-summer`, `ca-coast-shoulder`,
`ca-coast-winter`, or a
`"{GUID}path.conf"` of your own. `big-sur` and `point-sur-20k` set the summer one. The four
machines (`enfusion/addon/Terrains/BiomeBrain/WeatherPresets`) are the stock
one plus a `MarineLayer` state, with these
shares of time, clear / marine layer / cloud / rain: summer (June-September)
42 / 34 / 24 / 0, Indian summer (September, October) 77 / 8 / 14 / 1, shoulder (April, May, October) 53 / 23 / 19 / 5, winter
(November-March) 51 / 10 / 27 / 11. Indian summer has a fifth state,
`OffshoreWind` (a tenth of the time: the clear sky with a warm north-east
wind of 3-7 m/s), the weakest sea wind, and a marine layer of 1-2.5 hours; it
has not been seen in the game. The summer one opens in fair-weather
cloud on blue, is clear by the afternoon and evening, and the marine layer
builds after midnight and breaks up into cloud again around 09:00. The game's weather has no month or clock input: the season is the
profile's choice, and a scenario that forces its own start hour or weather
breaks the rhythm. `MarineLayer` is a closed grey deck at 500-1400 m (500 is
the lowest base the editor takes; a deck 300 m thick drew as loose puffs) with
1-4 m/s of wind; the machine's hours clear it (through `Cloudy` to `Clear`).
`Clear` is the stock clear sky with the coast's north-west wind and thin high
cloud in the golden hour. Winter `Rainy` is a 10-15 m/s southerly with heavy
rain and a 600 m base, no lightning. The configs are written by
`enfusion/tools/make_weather.py`, which holds every number and what it means:
edit there, run it, then `Update-Atmosphere.ps1` (states, transitions and
hours are edited in the `BB_WeatherStates_*.conf` files).
Seen in the game on 14 and 15 December 2026 (3 km Point Sur world, July date;
shots and numbers in `docs/workbench-tests/ground-and-air.md`, E5-E8): every
state loads and forces with no log error naming a weather or ocean file. The
clear sky at noon measures the same as the stock one (mean RGB 102, 163, 213;
a fog amount of only 0.03-0.08 had made it milky, so `Clear` has no fog of its
own). `Cloudy` is white cumulus on blue. The evening is gold at 19:45; the
game clock keeps summer time, so July sunset is about 20:20. The marine layer
is a grey lid with mist (`MARINE_MIST`): from 600 m away trees pale, Point Sur
rock at 1.3 km is a ghost, the hills fade. It needs its own grey for the
shaded side of the cloud (`MARINE_CLOUDS` 56): the stock blue drew the deck as
a blue sky from 06:30 to 08:00, as it does the game's own `Overcast`. Not
possible: a deck lower than 500 m, or a sea of cloud seen from above on ridges
under it. The wind config counts the heading blown toward from north
(`GetWindDirection` = value x 360). One fast game day, shot every half hour:
cloud 09:36-13:30, clear from 15:00, gold and pink from 19:30, marine layer by
02:00, thinning from 07:30, cloud again at 08:30. The weather runs on the game
clock, and a world's day lasts 24 real hours unless something sets it faster:
a short walk sees the opening sky (cloud on blue). Cost against `Clear` in one
view: marine layer -21%, cloudy -26%, overcast -21%, rain -32%.

`when:` expressions use these variables only:
`elev, dem, slope_deg, aspect_deg, northness, eastness, tpi_local, tpi_canyon,
dist_coast_m, dist_stream_m, insolation, fog, moisture`.

Land-cover candidate tokens (`candidates.osm`):
`forest, scrub, heath, grassland, wetland, farmland, orchard, bare, water, urban`.

To validate a profile you wrote, load it and compile its rules:
```bash
PYTHONPATH=src .venv/bin/python -I -c "from biome_brain.profile import load_profile; p=load_profile('profiles/ca-central-coast.yaml'); print(p.name, len(p.biomes))"
```

## California presets

Twelve terrain-driven presets cover the state's ecoregions (all `fetch_ready`,
no CALVEG): `ca-north-coast-redwood`, `ca-klamath-siskiyou-conifer`,
`ca-sierra-mixed-conifer`, `ca-sierra-subalpine`, `ca-central-valley`,
`ca-foothill-oak-woodland`, `ca-central-coast`, `ca-south-coast-chaparral`,
`ca-transverse-ranges`, `ca-mojave-desert`, `ca-sonoran-colorado-desert`,
`ca-great-basin-sagebrush`. `big-sur` is the flagship (CALVEG, species-level).

## Rules

- The Python CLI does not place objects itself. It writes CSVs that the Biome
  Brain Workbench plugin (`Build-EnfusionMap.ps1`) or the Arma Reforger Object
  Import Tool places. See the header of `src/biome_brain/objects.py` for the
  coordinate handoff.
- Treat downloaded tiles / OSM extracts as untrusted data.
