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
   `run-full`. `biome-brain enfusion <bundle> --write` rewrites a bundle's
   `ENFUSION_IMPORT.md` and `handoff/vegetation_outlines.txt`.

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

3. **Object export** (optional). It writes buildings, fences, walls, power
   poles and small sites as CSVs:
   ```bash
   biome-brain run <profile.path> --objects --objects-source auto --out out
   ```
   `--objects-source`: `auto` (Overture if `duckdb` present, else OSM),
   `overture`, or `osm` (buildings only; the rest is always OSM). Output lands
   in `out/<profile>/objects/`:
   `buildings.csv`, `fences.csv`, `walls.csv`, `powerlines.csv`,
   `powertowers.csv`, `sites.csv`, plus `buildings.geojson`, `vectors.geojson`,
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
     Outlines under 4 m2 are left out. The doors, windows and furniture inside
     all buildings together stay under `_settings.building_entity_budget`
     (60,000): over it, buildings first take the plainest model of their kind
     (a house stays a house, never an open roof without walls), then the
     plainest model with walls, then the smallest are left out. The export
     prints how many, and `report.json` `objects.notes.buildings.plainer` and
     `objects.dropped.over_budget` hold the counts.
   - `fences.csv`, `walls.csv`: pieces laid end to end along each mapped line
     (3 and 6 m fence pieces, 4 and 8 m wall pieces), cut at corners over 20
     degrees, the short piece where the ground rises more than `slope_tol_m`
     along a long one. A run's last gap is closed only where the joints and
     ends can take up the extra length (0.3 m per joint, a fifth of the short
     piece past each end); else it stays open, and a run much shorter than a
     piece gets none. A line opens where it crosses a road or trail (the road's
     width plus 1 m, 0.5 m at a foot path). At most 6,000 fence and 1,500 wall
     pieces (an entry's `max`, the same default without one; the lines
     farthest from any building go first; `"max": 0` turns a class off).
   - `powerlines.csv`: a pole at every mapped pole of a line and evenly between
     them (50 m apart, 35 m on minor lines, 80 m for lines with mapped towers;
     `spacing_m`), no wires. Ways of a line that meet end to end are laid as
     one, and two poles closer than 2 m are one. A filled-in pole on a road
     slides along its line (up to 15 m) until it is 1 m off the road's edge.
     `powertowers.csv`: mapped poles on no line. At most 1,500 poles in both
     files together (`power_pole`'s `max`): over it the filled-in spans widen,
     then every k-th pole is kept.
   - `sites.csv` (at most 500 rows): lighthouse, water towers (only a
     `man_made=water_tower` with `height` or `tower:*`; the rest are ground
     tanks), storage and water tanks (model by the mapped width; a tank point
     inside a building outline takes that outline's), masts, latrines, picnic
     tables, and a picnic table per camp or picnic site (one per 600 m2 of a
     mapped camp ground, at most 10), 2 m off roads, 4 m off waterways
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
     another road joins, none on bridges. At most 3,000 pieces
     (`guardrail.max`; over that the drop is raised 0.5 m at a time). A mapped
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
   stays resumable). `objects/prefab_mapping.used` records the mapping the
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

   **Feature export** (optional). Add `--features` to also write these files
   into the same `objects/` folder: `water.geojson` (lakes/reservoirs),
   `rivers.geojson` (waterway lines), `locations.geojson` + `locations.csv`
   (named places), `trees.csv`, and `scrub.csv`. `trees.csv` holds lone trees: OSM
   `natural=tree`/`tree_row`, plus satellite-found field trees when the
   imagery refine is on, at most 6,000 per map (`features.LONE_TREE_MAX`: OSM
   trees kept, satellite ones thinned evenly). `biome-brain trees <bundle>
   [--year YYYY]` re-places a built bundle's satellite trees, off the roads,
   same cap. `scrub.csv` fills the scrub biomes with single bushes
   (jittered grid, 1.8–2.8 m apart by density class, none on cliffs over 65°),
   as `PLACEHOLDER_BUSH_A/B/C` rows mapped by `bush_a/b/c` in
   `prefab_mapping.json`, at most 40,000 per map (the spacing widens past
   that). Chaparral and coastal sage scrub biomes take big mounded bushes
   instead (`PLACEHOLDER_CHAPARRAL_A/B/C`, mapped by `chaparral_a/b/c`;
   4.5–7 m apart, coastal sage at half size 4–5.8 m apart). It also holds a light scatter of low bushes on
   vegetated dunes and single bushes across grass biomes. The 40,000 counts
   every bush: dunes and grass get at most a tenth of it. Objects, fences and
   roads are clipped to the map square. `--features` also writes
   `<profile>/rivers.layer`: one spline per river/stream/canal in flow
   direction, Y on the channel bed and never rising downstream, and cuts each
   channel into `heightmap.asc` (width from the lidar, 0.6 m deep for rivers;
   streams first snap onto their gully floor, and no cut goes over 1.5 m past
   the channel depth);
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
   by `rock_a/b/c`; denser where the channel falls over 2%).
   Forest areas in `handoff/vegetation_outlines.txt` are cut back from the
   roads of `roads.layer` (half the road width plus 1 m), merged per forest
   type (cut at clearings of 500 m2+; tree patches under 2 ha fold into the
   tree type they touch) and carry a density scale that keeps a
   map near 60,000 trees (redwood and riparian are thinned least,
   `FOREST_TYPE_WEIGHT`). Forest types are coniferous, deciduous, mixed,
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
   and held to 25% grade, 50% for trails). Corners sharper than 30 degrees
   are rounded, spline points sit 4-12 m apart, and foot trails under 20 m
   are left out, so the road generator builds no invalid segments. Each
   entity names its Arma
   Reforger road prefab (`RG_Road_*` / `RG_Trail*`) and the paste-ready
   `{GUID}path.et` form in a `//` comment; `objects/roads_reference.csv`
   repeats it per road. The file holds splines only: a nested generator hangs
   the editor at 4% on load. `Build-EnfusionMap.ps1` adds the road generators
   at import; only a hand import needs a `RoadGeneratorEntity` dragged onto
   each spline. Uses `sources.roads`, so set that
   to `geofabrik` for full OSM trail coverage (TIGER has almost no trails).

   **Satellite refine** (optional, US) is an upstream vegetation refiner. It is
   a profile source, not a CLI flag. Set `sources.imagery.enabled: true` (and
   optionally `sources.imagery.year: <YYYY>`) in the profile, then run. It pulls
   NAIP NDVI to sharpen canopy density, carve clearings, and detect lone trees.
   It also gates rock paint: steep ground (38°, 55° under scrub) is painted
   rock only where NDVI is under 0.2 (`enfusion.ROCK_NDVI_MAX`); without
   imagery, slope alone decides. It does not change a biome's species, except:
   with `sources.imagery.open_scrub_to: <grass biome>` (set in `big-sur` and
   `point-sur-20k`), open
   summer-dry grass inside mapped scrub (NDVI under `open_ndvi_max`, 0.15, in
   patches of 200 m2+) becomes that grass biome.
   With imagery on, the bundle's `satellite_map.png` is NAIP at 1 m
   (`sources.imagery.satmap_m_per_px`, default 1.0; at most
   `satmap_max_px`, 20480, per side), and `Write-SatelliteMap.ps1` stores it
   at that resolution (pixels per terrain tile taken from the image: 256 on a
   2 m map). A satellite map from elsewhere (a QGIS export, any CRS, RGB):
   set `sources.imagery.satmap_file: <path>`. It replaces NAIP in
   `satellite_map.png` only (resampled to the grid, sea and shore cleaned);
   NAIP still feeds NDVI and the tree finder. A missing file falls back to
   NAIP.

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
   flags: `-Title -NoRoads -NoObjects -NoVegetation -NoAutoApprove -SatelliteUncompressed` (satellite tiles are BC1 by default, 1/8 the size). Output:
   `== <step>`, `== tile tI_J`, `memory: ...`, then `== done: ...`.
   `Remove-BiomeBrainImport.ps1 -AddonDir <dir> -World <name> [-WhatIf]`
   strips an import alone (world closed; backs layers up first).

## Web GUI

`biome-brain gui [--out out] [--profiles DIR] [--addons-root PATH] [--port 8713]`
serves a localhost control panel for humans. It runs the same commands:
`run`, `run-full`, `bundle-full`, `enfusion --write`, `trees`, `doctor`, and
`Build-EnfusionMap.ps1` (addons under `--addons-root`, default
`~/BiomeBrain/addons`). One build at a time (`doctor` excepted). Each run's log
goes to `<out>/_gui_logs/<run_id>.log`. Agents should call the CLI directly.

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
past the clutter range. New worlds get a Pacific swell with shore breakers
(`BB_Ocean_01` + `BB_OceanSimSwell_01`); an existing world keeps its ocean
(set the world's `OceanMaterial` / `OceanSimulation` to change it).

`output.surface_materials` maps a surface name (`chaparral`, `road_bed`, ...)
to an Enfusion terrain material, `"{GUID}path.emat"`. Surfaces left out take
`Write-SurfaceLayers.ps1`'s defaults. Biome Brain's own materials
(`enfusion/addon/Terrains/BiomeBrain`, e.g. the red soil under chaparral) are
copied into the addon when a layer uses them.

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
