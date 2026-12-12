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

3. **Object export** (optional). It writes buildings, fences, walls, and power
   as CSVs:
   ```bash
   biome-brain run <profile.path> --objects --objects-source auto --out out
   ```
   `--objects-source`: `auto` (Overture if `duckdb` present, else OSM),
   `overture`, or `osm`. Output lands in `out/<profile>/objects/`:
   `buildings.csv`, `fences.csv`, `walls.csv`, `powerlines.csv`,
   `powertowers.csv`, plus `buildings.geojson`, `vectors.geojson`, and an
   editable `prefab_mapping.json`. CSV row: `"prefab" PosX PosY PosZ Yaw 0 0 Scale`
   in Enfusion world metres from the map's SW corner. Prefab paths in
   `prefab_mapping.json` are placeholders. Swap in real resource names.

   **Feature export** (optional). Add `--features` to also write these files
   into the same `objects/` folder: `water.geojson` (lakes/reservoirs),
   `rivers.geojson` (waterway lines), `locations.geojson` + `locations.csv`
   (named places), `trees.csv`, and `scrub.csv`. `trees.csv` holds lone trees: OSM
   `natural=tree`/`tree_row`, plus satellite-found field trees when the
   imagery refine is on (satellite ones thinned evenly to the cap below; OSM
   trees all stay, wherever they stand, a forest area included, and count as
   lone trees). One tree total covers the forests and the lone trees: 60,000
   per map, or with a lidar canopy raster (`sources.canopy.path`, made by
   `biome-brain lidar-canopy`) 6,000 per km2 of land. `output.scattered_trees: <N>`
   is how many of those stand outside the mapped forests (default: a tenth of
   the total, so 6,000 without lidar; `point-sur-20k` sets 120,000); the
   forests are scaled to the total less the lone trees placed. N is a count
   of trees for the whole map (not a share: 0.1 is refused; 0 = none, no
   groves either). It is left aside for the default tenth when the build is a
   `--window` of the profile's `aoi`, or when the profile's canopy raster is
   missing (the build prints a note).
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
   planted and counted like any forest area (area x 500/ha x its scale), and
   is paid from the same N before the lone trees. Groves are planted whenever
   N is over 0: if they alone pass N, no lone trees are placed and
   `tree_budget.json` says so. When N is too small for every crown, the 250 m
   squares take turns; in each, trees in open country go before those within
   16 m of a forest, the biggest first. Lone trees never take what the forest
   areas need at their lowest scale (0.02). Scrub bushes in a grove or within 2.5 m
   of a lone tree are dropped (`objects/scrub_all.csv` keeps the full list).
   `handoff/tree_budget.json` records the sums (`total`, `forest_trees`,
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
   map near 60,000 trees, lone trees included (redwood and riparian are
   thinned least, `FOREST_TYPE_WEIGHT`; with a lidar canopy the scale is each
   area's canopy cover, thinned alike to 6,000 trees per km2 of land). Forest types are coniferous, deciduous, mixed,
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
   NAIP NDVI to sharpen canopy density, carve clearings, and detect lone trees
   (with a lidar canopy the lidar finds them; NDVI then only rules out bare
   ground, saved as `handoff/ndvi.png`).
   It also gates rock paint: steep ground (38°, 55° under scrub and dry grass) is painted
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

7. **One build at a time** per PC (per user account), however it was started.
   What counts as a build: `run`, `run-full`, `bundle-full`,
   `enfusion --write`, `trees`, `fetch`, `build-dem`, `lidar-canopy`,
   `wizard`, a build started in the GUI, `Build-EnfusionMap.ps1`, and
   `Remove-BiomeBrainImport.ps1` run on its own. A start while one runs
   changes nothing, prints what is running (what, since when, from the command
   line or the GUI, its log file, the GUI address; `biome-brain` on stderr,
   the `.ps1` scripts on stdout) and exits with code **75**. Wait and run it
   again. Never refused: `inspect`, `doctor`, `profiles`,
   `status`, `enfusion` without `--write`, `fetch --dry-run`,
   `Remove-BiomeBrainImport.ps1 -WhatIf`, `gui`.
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
   2 bad arguments, **75** another build is running, 130 Ctrl+C (`biome-brain`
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
serves a localhost control panel for humans. It runs the same commands:
`run`, `run-full`, `bundle-full`, `enfusion --write`, `trees`, `doctor`, and
`Build-EnfusionMap.ps1` (addons under `--addons-root`, default
`~/BiomeBrain/addons`). One build at a time (`doctor` excepted), and it is
the same rule as step 7: the GUI shows whatever build runs on the PC, also one
started in a terminal (what it is, where it was started, its log as it runs,
how it ended, History), and answers a start with HTTP 409 and that build's id.
One GUI per PC: a second `biome-brain gui` prints the first one's address and
exits 0. Logs: `<state>/logs/<run_id>.log` for every build, and a copy in
`<out>/_gui_logs/<run_id>.log` for builds the GUI started. Stop in the GUI
ends a `biome-brain` build wherever it was started (its exit code is 1), and a
build script started with `powershell -File` (Workbench stays open). A build
script typed into an open PowerShell window is stopped there, with Ctrl+C.
Agents should call the CLI directly.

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
soil without the clutter (shrubs must not grow through a road). New worlds get a Pacific swell with shore breakers
(`BB_Ocean_01` + `BB_OceanSimSwell_01`); an existing world keeps its ocean
(set the world's `OceanMaterial` / `OceanSimulation` to change it).

`output.surface_materials` maps a surface name to an Enfusion terrain
material, `"{GUID}path.emat"`. Surfaces left out take
`Write-SurfaceLayers.ps1`'s defaults. Surface names, bottom to top
(`enfusion.SURFACE_PAINT_ORDER`): `grass`, `dry_grass`, `crop`, `dirt`,
`scrub`, `sage_scrub`, `chaparral`, `forest_floor`, `oak_floor`,
`pine_floor`, `redwood_floor`, `dune`, `water_edge`, `gravel`, `asphalt`,
`sand`, `rock`, `riverbed`, `road_bed`. A biome's surface comes from
`enfusion.surface_for`: the listed Big Sur keys, else whole words of the key
(`redwood` -> `redwood_floor`; `oak` with `woodland` or `savanna` ->
`oak_floor`; a conifer word, `ponderosa` or `subalpine` -> `pine_floor`;
scrub with `chaparral` -> `chaparral`, with `sage`, `sagebrush` or `coastal`
-> `sage_scrub`), else its kind. `dry_grass` is `annual_grassland`,
`perennial_grassland`, `valley_grassland` and `coastal_grassland`; other
grass stays `grass`, a green lawn (a profile whose grassland is summer-dry
sets `surface_materials.grass` to `BB_GoldenGrass_01`, as
`ca-south-coast-chaparral` and `ca-transverse-ranges` do).

Biome Brain's own ground materials (`enfusion/addon/Terrains/BiomeBrain`,
ground cover in `enfusion/addon/Configs/Clutter/BiomeBrain`) are copied into
the addon when a layer uses them. Each is a stock material copied whole with
a few lines changed, built from stock textures and ground-cover models: no
entities, no cost to a server. Defaults: `dry_grass` = `BB_GoldenGrass_01`
(tall dry grass and thistle, dry-grass footsteps; its blades,
`BB_cp_GoldenGrass_01`, take half their colour from the satellite map and
half from their own straw tint), `oak_floor` = `BB_OakFloor_01` (the same
grass with leaf litter), `redwood_floor` = `BB_RedwoodFloor_01` (dark duff,
ferns, moss; no satellite colour), `sage_scrub` = `BB_SageScrub_01` (dry
ground under low grey-green shrubs), `sand` = `BB_Sand_01` (pale, sand
footsteps, nothing growing), `chaparral` = `BB_RedSoil_01`, `riverbed` =
`BB_RiverBed_01`. `big-sur` and `point-sur-20k` also set `road_bed` =
`BB_RedSoilBare_01` and `rock` = `BB_Rock_01` (buff, with rock debris).
`grass`, `scrub` (`Heather_01`), `dune` (`BeachGrass_01`), `rock`
(`Rock_01`), `forest_floor` and `pine_floor` stay stock. A bundle exported
before these surfaces existed keeps its old masks and `surface_layers.json`:
a build from it changes the sand only. Export again (`run`, `bundle-full`)
for the new ground. Rules: steep land (38°; 55° under scrub and `dry_grass`)
is `rock`; no-biome land by the sea (within 600 m, under 40 m) is `dune`
where plants grow and `sand` where the satellite shows bare ground or in the
30 m beach band. A terrain block (32 cells) holds 5 materials. Where more
meet, the writer keeps the road and river beds and the strongest others,
gives a dropped material's ground to a like one in the block, and prints
`N of M blocks had more than 5 materials`. The base layer (the first surface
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
`ca-coast-summer`, `ca-coast-shoulder`, `ca-coast-winter`, or a
`"{GUID}path.conf"` of your own. No shipped profile sets it yet. The three
machines (`enfusion/addon/Terrains/BiomeBrain/WeatherPresets`) are the stock
one plus a `MarineLayer` state (fog, overcast, light wind), with these
shares of time, clear / marine layer / cloud / rain: summer (June-September)
58 / 35 / 7 / 0, shoulder (April, May, October) 53 / 23 / 19 / 5, winter
(November-March) 51 / 10 / 27 / 11. The summer one opens in the marine
layer, clear by early afternoon, fog building again from the evening to
dawn. The game's weather has no month or clock input: the season is the
profile's choice, and a scenario that forces its own start hour or weather
breaks the rhythm. Nothing in this paragraph and none of the new ground
materials has been seen in Workbench yet; what to look at, with pass and
fail signs, is in `docs/workbench-tests/ground-and-air.md`.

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
