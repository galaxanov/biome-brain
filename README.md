# Biome Brain

> **Pre-alpha.** This is an early release. Commands, profiles, and data formats
> can change before 1.0. Expect rough edges. Found a bug? Please
> [open an issue](https://github.com/galaxanov/biome-brain/issues/new/choose).

A data-driven vegetation tool for **Arma Reforger / Arma 4** (Enfusion) terrains.

![Big Sur, California. The full 40 km map at 1 m, coloured by biome](preview.png)

*The flagship Big Sur map: a 39,936 m square at 1 m, built from CALVEG species data
and terrain. Redwood canyons (dark green), chaparral ridges (orange), oak woodland
and grass terraces, over a crisp Pacific coastline.*

Give it a DEM, optional vegetation polygons, and optional satellite imagery.
It decides what grows where and exports **per-species density masks** on the
heightmap grid. Those masks drive Enfusion procedural foliage (and feed common
terrain generators).

The engine is **map-agnostic**. All map-specific choices live in a **profile**
(a config file). Swap the profile to paint a desert, a taiga, or a coastline.
The flagship profile is **Big Sur, California** (redwood canyons, oak and grass
mid-slopes, chaparral shoulders over the sea, cypress bluffs).

> Status: early development. Mac-first (pure Python + GDAL). No Windows or game
> engine is required to produce masks. Only the final in-engine import needs
> Workbench.

> **New here?** [docs/ZERO_TO_MAP.md](docs/ZERO_TO_MAP.md) is the full
> end-to-end walk-through: install, build a map bundle from GIS data, and import
> every product into the Enfusion World Editor, starting from zero.

## Quick start: the web GUI

![The Biome Brain web GUI: where, look, and one Build my map button](docs/img/gui-build.png)

*The control panel runs in your browser. A guided walkthrough explains each step.*

**macOS / Linux:**

```bash
./install.sh               # one command: venv + install (uv or pip), then smoke-tests it
#   ./install.sh --objects # also install the Overture building export (duckdb)
source .venv/bin/activate
biome-brain gui            # opens a control panel at http://localhost:8713
```

**Windows (PowerShell):**

```powershell
.\install.ps1              # venv + install, then smoke-tests it
#   .\install.ps1 -Objects # also install the Overture building export (duckdb)
.\.venv\Scripts\biome-brain.exe gui
```

Both installers offer a desktop shortcut (a `.app` with the Biome Brain icon on
macOS, a `.desktop` launcher on Linux, a `.lnk` on Windows). Add `--shortcut` /
`-Shortcut` to skip the question.

Or do it by hand:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .            # needs GDAL/PROJ for rasterio + geopandas (brew install gdal)
biome-brain gui
```

Three choices and one button:

1. **Where.** One of:
   - **A place**: click the map (or search) and choose a size. Anywhere on Earth, nothing to download yourself. Ground
     height comes from US lidar (1 m) or, elsewhere, SRTM (~30 m); land cover
     from ESA WorldCover; roads, water and buildings from OpenStreetMap. On a
     surveyed US coast, NOAA CUDEM (~3 m) sharpens the shoreline and
     near-shore sea floor.
   - **A ready-made area**, in the Size list: areas that come with Biome Brain
     (a profile with an area and a tiling block, e.g. `point-sur-20k`). Their terrain files must
     be on the PC.
   - **Use my own terrain files**: drop your GeoTIFFs into one box and say for each
     if it is **land** or **sea floor** (click its pill to change it). Land
     files are joined; sea-floor files go under them.
2. **Look.** What grows there (a profile). "General" works anywhere;
   the California looks know that state's plants.
3. **Build my map.** One line under the button says what will happen and roughly
   how long it takes. If over 20 MB has to be downloaded first, the line says how
   much, and the button asks you before it starts. Data you already have is not
   downloaded again. The button makes the map files (the bundle), then builds
   the world in Workbench, by itself. Tick **Stop before Workbench** to end
   there. Everything else sits under **Options**, closed, with sensible
   choices already made.

The same 2 km area, built both ways. The left one uses coarse global data, the right one
1 m lidar and CALVEG species polygons, so the terrain and vegetation are sharper.

<table>
<tr>
<td align="center"><b>A place on the map (SRTM + WorldCover)</b></td>
<td align="center"><b>My own files (1 m lidar + CALVEG)</b></td>
</tr>
<tr>
<td><img src="docs/img/compare-auto-fetch.png" width="380" alt="Preview of a map from a picked place"></td>
<td><img src="docs/img/compare-manual-mydata.png" width="380" alt="Preview of a map from own files"></td>
</tr>
</table>

**Picking the area.** Click the map to place the square, or type a position. With your
own files the map shows your terrain at its real place on Earth.

**Terrain size.** A Reforger terrain is *grid size (faces) × grid cell size (m)*.
The size menu offers that matrix, from 2 km up to ~51 km, e.g. `12.3 km · a height
point every 1.5 m`. The engine resamples the DEM to that before the build. With
*All of it* (own files), **Options > Distance between height points** coarsens the
whole map. For example, export a 2 m map from a 1 m lidar DEM (Bohemia
recommends 2 m: a quarter of the data, plenty for most terrain).

**Where water, buildings and roads come from.** Each has a source dropdown (Options).
*Overpass* is live OSM, bounded to the area, best for a small map. *File* uses a
Geofabrik `.gpkg`/`.shp` you already have. **Geofabrik** auto-downloads the
smallest Geofabrik region extract covering your area, caches it, then reads it
offline (it asks first: Northern California is 1.1 GB). Roads add *TIGER/Line* (US Census, per county).

**Object export (optional).** *Buildings, fences and power lines* (on in the GUI; `--objects`) writes per-class
CSVs under `objects/`. `Build-EnfusionMap.ps1` (see *Building the world in
Workbench* below) places them for you. They also work with the Arma Reforger
**Object Import Tool** (or *Import Objects Extended*) if you import by hand:
- `buildings.csv`: one building per footprint, turned to its longest wall. Each
  gets a house, cabin, barn, shed or garage from the game that fits its
  outline, so a village is not the same house over and over. Only when you
  set a limit on doors, windows and furniture does a town get plainer houses.
- `fences.csv`, `walls.csv`: fence and wall pieces laid end to end along each
  mapped line, open where the line crosses a road, and moved to the roadside
  where a line mapped along a road would stand on it.
- `roadside_fences.csv` (with the profile's `output.objects.roadside_fences`
  on and the satellite refine): the fences beside main roads that the map
  data leaves out, only through grassland and only where the aerial imagery
  shows one fence line along the road at a steady distance
  (`objects/roadside_fences.geojson`), in a lighter post fence. Not where the
  imagery could not be read, not under tall lidar canopy, not across streams
  (the waterways are loaded for this even without *Export features*).
  Open-field fences come from the map data only.
- `powerlines.csv`: poles along each power line (no wires yet), one per spot
  where ways meet, kept off the roads. `powertowers.csv`: mapped poles that
  stand on no line.
- `sites.csv`: the small things a map shows: a lighthouse, water towers, tanks,
  radio masts, latrines and picnic tables (kept off roads, water and steep
  ground). No campfires: the game's only one burns from server start; add a
  `fireplace` entry to `prefab_mapping.json` if you want it.
- `guardrails.csv` (with *Export roads*): crash barriers along main roads where
  the ground drops away beside them.

Every row names a model that ships with Arma Reforger, so the objects appear
without any setup. To use other models, edit `prefab_mapping.json` (each entry
takes one model or a list to choose from) and run `biome-brain objects <bundle>`
before building: the models are written into the CSVs, so an edit alone
changes nothing at import (the build script warns when the file was edited
since). The build picks the models with the same step, last, on the
finished heights and road lines, so `biome-brain objects <bundle>` with
nothing edited changes nothing. The objects keep off the roads also when
roads are not exported (the road lines are loaded anyway and kept in
`objects/road_lines.geojson`). Bush, rock and tree entries take one name and are read at import. A
mapping file with a typing mistake stops the command and is left as it is. A
bundle built with an earlier version needs `biome-brain objects <bundle>`
once (walls and poles were skipped at import, buildings had 4 models).

Plus `buildings.geojson` + `vectors.geojson` (durable data). Buildings come from
**Overture Maps** (OSM + Google + Microsoft + Esri, merged and de-duplicated),
which fills the rural gaps bare OSM misses, falling back to OSM; everything else
comes from OSM. Overture needs the optional `duckdb` package
(`pip install -e '.[objects]'`).

![Building footprints over downtown Monterey, on the hillshade](docs/img/building-placement-monterey.png)

*A 2 km tile over downtown Monterey: 2,578 Overture building footprints, placed
on the Enfusion grid over the terrain hillshade. Each exports as one building, turned
to its longest wall.*

> The Python side does not place buildings itself. It writes the CSVs, and the
> Biome Brain Workbench plugin (run by `Build-EnfusionMap.ps1`) or the Object
> Import Tool places them. Read the header of `src/biome_brain/objects.py` for the coordinate handoff: object
> X/Z are Enfusion world metres from the map's south-west corner, Y is a
> best-effort DEM sample (use the import tool's terrain snapping for exact), and
> yaw is the longest-wall bearing. The models in `prefab_mapping.json` are the
> game's own; swap in your asset set's resource names if you have one.

**Feature export (optional).** Turn on *Export features* to also write, into the
same `objects/` folder:
- `water.geojson`: lake / reservoir / river-bank polygons (with `name`/`kind`).
- `rivers.geojson`: waterway centre-lines (river / stream / canal) for splines.
  The bundle also gets `rivers.layer`: one spline per river, stream or canal
  in flow direction, on the channel bed (the lowest ground within 4 m of the
  mapped line) and never rising downstream, so a bridge deck in the heightmap
  does not dam it. The channel is also cut into `heightmap.asc`: across the
  width the lidar shows (ground within 0.3 m of the water, 6-16 m for rivers,
  4-8 m for canals, 2-5 m for streams, smoothed along the river), 0.6 m deep in
  the middle for rivers (shallow like the Big Sur River at the village; 0.25 m
  for streams, whose water fills the whole lidar channel), with low banks blending back over 5 m. Creeks are often mapped a few metres up their gully's side, so each
  stream is first moved sideways onto the lowest ground within 15 m (and once
  more, within 5 m, after its corners are rounded), and no cell is cut more
  than 1.5 m below the ground plus the channel depth: where a creek still runs
  over a road fill or down a cascade, its water goes under the ground there
  instead of through a trench (Big Sur village: deepest cut 14 m before, 2.5 m
  now). The Workbench plugin puts Reforger's `R_RiverMedium_01` generator under
  each spline, a little wider than the widest cut, so the banks trim the
  water and its width follows the real channel (Big Sur River: 8-18 m of
  water, where an uncarved 8 m ribbon was half under the banks). Its water is
  Biome Brain's clear river (`Terrains/BiomeBrain/BB_RiverClear_01.emat`):
  Reforger's river surface turns opaque olive 1 m down, this one shows the
  golden gravel bed and its boulders through a faint warm tint. Carving
  only lowers ground, so a re-run gives the same terrain. The river and canal
  water (plus 1 m) is cut out of the forest outlines, so no tree stands in it;
  streams are left under the canopy. The river runs over **pebbles**: the cut,
  plus the gravel bars beside a river (low ground up to 8 m past the water and
  under 0.8 m above it), is painted golden-brown gravel (`BB_RiverBed_01`,
  Reforger's `Pebbles_01` tinted warm)
  (`handoff/surface_riverbed.png`, the `riverbed` layer, over rock and under
  the road beds). The generator's wet banks are on.
- `rocks.csv`: **river boulders**, a cluster of 1-4 every 7 m along a river
  (1-3 every 20 m along a stream, none in canals), three times as often where
  the channel falls faster than 2% (riffles); a quarter of a river's land on
  its gravel bars, plus a cobble every 4 m at its water's edge. At most 4,000
  per map (`RIVER_ROCK_MAX`), each an entity. Rows are `PLACEHOLDER_ROCK_A/B/C` (`rock_a/b/c` in
  `prefab_mapping.json`; left as placeholders they are Reforger's
  `Granite_BeachStone_01/02` and, one in ten, `Granite_Boulder_01`), scaled 0.5-1.2, many
  breaking the surface (0.4-0.9 in streams, cobbles 0.3-0.6), and set 0.25 m
  into the gravel.
- `locations.geojson` + `locations.csv`: named places and landmarks (town /
  hamlet / peak / bay …) as points, with world X/Z/Y for map markers.
- `trees.csv`: **lone trees**, individual trees standing in open ground, not in
  any forest polygon. Always includes OSM `natural=tree` points and `tree_row`
  lines. With *Satellite refine* on, it also places trees found from the imagery
  (isolated canopy blobs the map never recorded). Each tree is an entity, so a
  map holds at most a tenth of its tree total (6,000 without lidar) unless
  the profile says otherwise (see *Scattered trees* below): OSM trees all
  stay and count first, and the satellite-found ones are thinned evenly to
  the room left.
  `biome-brain trees <bundle>` places a built bundle's lone trees again
  (off the roads, same limit) without a re-run.
- `scrub.csv`: **scrub bushes**, one row per bush filling the scrub biomes
  (coastal sage, chaparral). Reforger's brushland generators leave scrub almost
  bare and mix in pines, so the bushes are placed one by one, and the scrub
  areas get no generator. Chaparral is a closed, head-high thicket, so it takes
  Reforger's widest mounded shrubs (`PLACEHOLDER_CHAPARRAL_A/B/C`: wide grey
  willow, spreading juniper, hazel) 4.5–7 m apart; coastal sage scrub takes the
  same mounds at half size, 4–5.8 m apart (patchy, with grass between); other scrub (desert, sagebrush)
  keeps small bushes 1.8–2.8 m apart. A wide bush covers several times the
  ground for the same entity count. Chaparral ground is Biome Brain's own red
  soil (`Terrains/BiomeBrain/BB_RedSoil_01.emat`, shipped in `enfusion/addon`
  and copied into the addon when used): Reforger's forest-clearing ground
  tinted to the red-brown of Santa Lucia trails and road cuts (USDA 5YR-7.5YR
  subsoils). The stock dirts read grey-yellow and mountain grass olive.
  It also dots the vegetated dunes with low bushes and stands the odd single
  bush in grassland, as on the real coast. With a lidar canopy raster these
  open-ground bushes stand on the real shrub stands the lidar shows (a bush
  at each stand's top, more on big stands, the model and size by the canopy
  height), not on an even grid; without one they keep the grid. Each bush is
  its own World Editor entity, and the spacing decides how many there are.
- `handplaced.csv`: **objects placed by hand**, from the site files in
  `placements/<profile>/<site>.csv` (prefab, easting, northing, height,
  yaw, scale, note; see AGENTS.md). They survive every rebuild, and
  generated buildings, fences, trees and bushes make room for them.
  `biome-brain placements <files>` checks site files without building.

**No count limits.** A build does not thin anything because of a total: forests
stand as dense as their density class or the lidar canopy says, bushes at their
natural spacing, and every mapped building, fence and pole gets its model. How
much Workbench and a server can hold is still being measured (Big Sur village,
205,000 trees on 260 ha, ran Workbench out of GPU memory when it was imported in
one piece; big maps are imported tile by tile). `report.json` `totals` counts
every class, per km² and in the fullest 1024 m square, and the build prints the
totals in one line. To limit a class, set it in the profile:

```yaml
output:
  limits: {trees_per_km2: 6000, bushes: 40000, building_entities: 60000}
```

All keys, and the numbers that were built in before, are in AGENTS.md (*Count
limits*).

**Forest areas.** `handoff/vegetation_outlines.txt` gives each forest area a
density scale and the plugin scales the generator's densities to match. On
large merged areas a generator plants about 500 trees a hectare per unit of
scale (`FOREST_TREES_PER_HA`); the village, rebuilt under the old total of 60,000, planted 58,170. Workbench's
memory also grows with every generator, so the areas of one forest type are
merged into a few large ones, cut apart at every clearing of 500 m² or more so
no generator fills a meadow (Big Sur village: 793 areas down to 74). A tree
patch under 2 ha that touches a bigger patch of another tree type is planted by
that neighbour instead, so the village has 38 forest generators.

**Scattered trees.** The lone trees of `trees.csv` are every crown found
outside the forests. `output.scattered_trees: <number>` limits how many trees
may stand outside the mapped forests: a number of trees for the whole map, not
a share (0.1 is refused); 0 means none. A test build of a window of the map, or
a build on a PC that lacks the profile's lidar raster, leaves the number aside
and says so. Trees mapped in OpenStreetMap always stay, also inside a forest,
and count towards the number.

With a lidar canopy-height raster (`sources.canopy.path`, made by
`biome-brain lidar-canopy`) each
forest area's density is its real canopy cover, and the trees outside the
forests are read from the lidar too:

- A **grove** is tree cover of 1,000 m² or more that the vegetation map calls
  scrub or open ground. It becomes a forest area: part of the forest it
  touches, or an oak wood of its own (also beside a small oak patch that is
  planted with the redwoods around it). It replaces the scrub under it, and
  it is planted as densely as any forest with the same tree cover.
- Smaller clumps and single crowns get **lone trees**, one per crown top
  (5 m or taller, at least 4 m apart), never inside a forest area, on a road,
  in water, on a building, on a cliff, on the shore or on ground the satellite
  image shows bare. Power lines, poles and tall brush are left out. A big
  crown (10 m tall or more) is kept on bare ground, and on steep ground that
  is green: these are real trees, often leafless in the summer air photo.
- Under a scattered-tree number groves are paid first, lone trees from the
  rest. If there are more crowns than that, every 250 m square of the map
  keeps its best trees in turn, trees out in the open before trees at a
  forest's edge, the biggest first. If the groves alone need more than the
  number, they are still planted and no lone trees are.

`handoff/tree_budget.json` in the bundle shows the sums, with a note when a
number could not be used as given. `biome-brain trees <bundle> --scattered
<number>` (or `none`) tries another number on a built bundle in a few minutes, forests
included. Lone trees are part of the feature export (`--features`): a bundle
built without it has none.

**Californian species.** Every Reforger forest generator mixes in silver
birch, which California has none of. The plugin swaps each birch for a tree of
the forest's own kind at the same size (hornbeam in oak woodland, pine among
pines). Montane hardwood-conifer is conifer-led, as on the Pine Ridge Trail:
the spruce-pine stand (Douglas-fir and ridge pines), its birch turned to
hornbeam for tanoak and madrone. Redwood forest uses the tall spruce stand.
A profile's `refine:` rules re-class ground after land cover: `big-sur` turns
the canyon floors and shady lower sides of its hardwood-conifer and oak
polygons (`tpi_canyon < -15`, below 500 m) into redwood, as along every Big Sur creek. Rivers get a thin, broken line of bank trees (alder and crack willow, about
7 m each side with a ragged edge; 6 m along creeks that run through open
ground), cut out of the forest it lies on, so it replaces trees rather than
adding them. Redwood stands keep a broadleaf understory (hornbeam standing in
for tanoak and bay), so they blend into the bank trees.

![The full object and feature handoff for Monterey](docs/img/object-export-monterey.png)

*The full World Editor handoff for the same Monterey tile: building footprints,
road centre-lines, waterways, lone trees, and named places as map markers.*

**Satellite refine (optional, US).** Turn on *Satellite refine* in the vegetation
section to pull NAIP imagery (NDVI) as an upstream refiner: it sharpens canopy
density, carves clearings, and feeds the lone-tree detector. It also keeps rock
paint off green ground: steep ground (38°, 55° under scrub) is painted rock only
where NDVI is under 0.2 (`ROCK_NDVI_MAX`); without imagery, slope alone decides.
Off = terrain + land cover alone. It does not change which *species* a biome is,
with one exception set per profile:
`sources.imagery.open_scrub_to: annual_grassland` (on in `big-sur` and
`point-sur-20k`) turns the
summer-dry grass openings inside mapped chaparral and coastal scrub into
grassland. CALVEG paints whole scrub hillsides, but on the Big Sur coast about
a fifth of that ground is open grass (NAIP NDVI under 0.15), which used to be
filled with bushes. Dormant summer sage is as brown as dry grass to the
satellite, so with a lidar canopy (`sources.canopy.path`) a scrub cell opens
only where the lidar sees no shrub there either (mean canopy under 0.4 m,
under a fifth of it 0.5 m or taller; `open_chm_max_m`, `open_shrub_max`,
`open_shrub_min_m`, `open_lidar: false` to turn it off).

The grass follows the satellite photo: where the photo shows it green, the
ground at your feet is green, where it shows it gold, gold. A season is a
choice: `output.season` in the profile, `--season`, or on a finished map

```bash
biome-brain season out/<profile> indian-summer
```

`satellite` (the photo, default), `spring`, `early-summer`, `summer` and
`indian-summer` change the grass on the satellite map and on the ground
together, and the weather with it. Trees, scrub, rock and sand stay. What the
real months look like, with sources: [docs/seasons.md](docs/seasons.md).

With imagery on, the satellite map (`satellite_map.png`, what the terrain shows
from a distance) is NAIP at 1 m per pixel, twice as sharp as the editor's
default import. Set `sources.imagery.satmap_m_per_px` to change it: 2 m quarters
the disk use and the addon download, 0.6 m is NAIP's own detail.

**Surface layers.** The Enfusion handoff (`<profile>/handoff/`) writes the
surface masks plus `surface_layers.json`. This is an ordered, importable terrain
material-layer stack (base first, hard surfaces on top). Each
`material_prefab` comes from the profile's `output.surface_materials` (one
`"{GUID}path.emat"` per surface name, e.g. `road_bed`; `big-sur` puts its road
and trail beds on the red soil); an empty one takes `Write-SurfaceLayers.ps1`'s
default for the surface. California's summer-dry ground has surfaces of its
own, each with a Biome Brain material built from Reforger's own textures and
plants (ground cover, not placed objects, so it costs a server nothing):
`dry_grass` (tall golden grass with oat tussocks, dead thistle, dock, yarrow
and knee-high sage mounds, not a lawn; with imagery it is mottled by the
satellite into `dry_grass_green`, green grass, and `dry_grass_bare`,
red-brown soil with sparse short blades), `oak_floor` (the same grass with
leaf litter under open oaks), `redwood_floor` (dark duff with ferns),
`sage_scrub` (coastal sage) and `chaparral`; the beach is pale `sand` with
sand footsteps. Land with no
biome just behind the beach becomes `dune` where plants grow and `sand` where
it is bare. `output.dune_fields` marks old dunes the land cover maps as grass
(hand-drawn polygons; Point Sur's dunes and tombolo): their rough ground is
painted `dune`, bare `sand` and damp swale (the olive `dry_grass_green`) by
the satellite, their edges frayed in clumps over 6-18 m so sand and dune grass
interlock instead of meeting along a line. Built-up land with no biome
(CALVEG `URB`, OSM urban) is `grass`, never dune (on a map that
paints dry grass: green or gold as the satellite photo shows it, like pasture). Bare
patches under 14 m across stay golden. A headland named in the profile
(`output.headlands`; the Point Sur rock) is painted rock from 32 degrees,
and steep, bare golden grass elsewhere becomes `rocky_grass` (the gold with
loose stones). Late edge layers follow the final roads, fences and creeks
(`output.verge`, `cut_bank`, `creek_fringe`): a strip of taller ungrazed
grass beside the roads, orange-brown raw soil on steep bare creek banks,
bluffs and road cuts, and a green rush and nettle strip along creeks
through grass. All of it is paint: no entity. Every road and trail bed, at its road prefab's width,
is `road_bed`, painted last with `Dirt_01` so terrain grass does not grow
through the road meshes. `Write-SurfaceLayers.ps1` paints other scrub and dune
with Reforger's `Heather_01` and `BeachGrass_01`. Reforger holds five
materials in one terrain block (64 m at 2 m cells); where more meet, the
writer keeps the road and river beds, drops the verge first and then the
creek fringe, then the weakest others, hands a
dropped material's ground to a similar one, and says how many blocks that
happened in. A bundle made before these surfaces existed has to be exported
again to get them.

A new Workbench world also gets its air: Everon's light settings, a sky
probe, and, for the Big Sur profiles (`output.environment: ca-coast`), a cool
blue-white haze in place of the grey. Four weather sets for the Big Sur
coast (summer with a marine layer at dawn, cloud in the morning and a clear evening, a warm, clear Indian
summer not yet tried in the game, a shoulder season, a rainy winter) ship with the addon and are switched on per profile with
`output.weather`. `enfusion/tools/Update-Atmosphere.ps1` puts them into a world
that is already built, without a rebuild:

```powershell
enfusion/tools/Update-Atmosphere.ps1 -AddonDir <addon> -World <world> -Weather ca-coast-summer
```

The weather and the sea were tried in the game on a Point Sur test map on
14 December 2026. The swell now comes from the north-west and runs onto the
beach, with white breakers on every shore (before, it ran along the beach and
there were no breakers), and it is calmer, about a 1.7 m summer swell. Clear
weather has the game's own blue sky, with a gold evening; mornings have white
clouds; at dawn the marine layer is a grey lid with mist that pales the far
hills. A cloud deck to look down on from a hill is not possible. The new ground has not been checked yet:
`docs/workbench-tests/ground-and-air.md` and `waves.md` say what was seen and
what is left to look at.

### What the GUI decides, and fixing a step

- **Small or big map.** A map of up to 8,192 height points a side is made in
  one go. A bigger one, and every ready-made area, is made in tiles (the tiles
  in `out/<name>_full`), then put together, so memory stays low. The line under
  the button says which.
- **New, update or carry on.** The world goes into the Workbench project this
  map went to before, else into a new one with the map's name. A build that
  stopped is carried on. A world that already holds a map is updated: the old
  map is taken out, your own entities stay, and you are asked first, because
  updating a built world has crashed Workbench before. **Options > Workbench**
  lets you choose the project, world name, title, tile size, what to leave
  out, and new / update / carry on yourself. Needs Windows with Arma Reforger
  Tools; without them the build stops after the map files.
- **Map files are used again** when nothing changed and only the Workbench part
  is left. **Options > Make the map files again** turns that off.
- **Quick test** (Options, big maps): only the first tiles, then stop.
- **Fix or redo a step** (closed at the bottom): build finished map files in
  Workbench, write the forest outlines again, place the single trees again,
  make a big map's files again from its tiles, or check what a look has and
  needs. The check also works while a build is running.
- **Closing is safe.** Close the page, or the GUI's own window, and the build
  goes on. Open Biome Brain again: it shows the running build, and your last
  choices are still filled in. If the window was closed between the map files
  and the Workbench part, press **Build my map** again: it goes on from there.
- **One build at a time, on the whole PC.** It does not matter where a build
  was started: in the GUI, with `biome-brain run` in a terminal, or with the
  Workbench build script. While one runs, a second one is refused, so two
  builds never write the same files. In a terminal the second one says what
  is running and exits with code 75. Checks still run. `biome-brain status`
  says what is running. Only one GUI runs too: opening it a
  second time takes you back to the one that is open.
- **The GUI shows whatever is running.** A build you started in a terminal
  appears in the GUI by itself: what it is, that it came from the command
  line, when it started, and its log as it runs. This also works when you
  open the GUI or reload the page in the middle of a build. **Stop** works for
  it too. One exception: a build script you typed into an open PowerShell
  window is stopped in that window, with Ctrl+C.
- **One status card, four stages.** Every map goes through *Terrain and
  plants*, *Roads and objects*, *Bundle* and *Workbench world*, whatever its
  size and wherever it was started; each is done, running, waiting or left
  out. One line under them says the tile or step, the time so far and the time
  left. Workbench memory shows only when it passes 10 GB. When the build ends,
  the same card shows the result (the key numbers and one next step), or where
  and why it stopped. **Show log** opens the log; it opens by itself when a
  build fails.
- **History.** Past and running builds stay listed after you reload the page
  or restart the GUI, also the ones started in a terminal (marked "command
  line"). Open one to see its log again; a running one keeps streaming. A
  build that died (the PC restarted, the program was killed) shows as "Ended".
  Every log is saved to `~/BiomeBrain/state/logs/<run id>.log` (the newest 30
  are kept); builds started in the GUI also keep one in
  `out/_gui_logs/<run id>.log`.

Addons go in `%USERPROFILE%\BiomeBrain\addons` (`~/BiomeBrain/addons`) by
default, outside OneDrive. Pick another folder with
`biome-brain gui --addons-root PATH`.

### Building the world in Workbench (Windows)

One command takes a bundle to a finished Enfusion world: terrain, satellite
map, normal maps, ground paint, roads, rivers, forests, objects, sky, ocean,
lighting and the sun for the map's real place. It imports the roads, rivers,
forests and objects itself, so there is no `RoadGeneratorEntity` to drag and
no Object Import Tool step.
The satellite map goes in at the bundle's resolution (1 m: 256 px per terrain
tile). The tiles the game loads are BC1-compressed, so a 20 km map's satellite
map adds about 0.5 GB to the addon instead of 3.6 GB (`-SatelliteUncompressed`
keeps them raw).

```powershell
./enfusion/tools/Build-EnfusionMap.ps1 -Bundle out/point-sur-20k `
    -AddonDir "$env:USERPROFILE/BiomeBrain/addons/point sur" -World pointsur -TileSize 1024
```

- `-TileSize <metres>` imports a big map one tile at a time, so Workbench's
  memory follows the tile, not the map. Empty tiles (open sea) are passed
  over, only tiles with roads or rivers wait for their generators before the
  save, and the world is reopened only when memory has grown (`-ReopenGrowthGB
  6`), the PC's memory is 80% full (`-ReopenAtUsedPct 80`) or 40 tiles have
  passed (`-ReopenEveryTiles 40`). The 20 km map took 3.5 hours (12 GB peak)
  before this; most of that was waiting, and about 1 to 1.25 hours is
  expected now. A 2.56 km tile builds in about 3 minutes.
- Memory guard: before each tile the script checks Workbench's memory and the
  PC's free memory (`-MaxWorkbenchGB`, default 60% of RAM; `-MinFreeGB 3`).
  Past the limit it saves and reopens the world, then pauses up to
  `-MemoryPauseMinutes 15`; if memory never recovers it stops with everything
  saved, for `-Resume`.
- `-Update` rebuilds a world that already holds a Biome Brain import. Without
  it such a world is refused (importing over an old import crashed Workbench).
  It parks Workbench on an empty test world, takes the old import out of the
  closed world's `.layer` files (backed up first), then builds as new. Your own
  entities and layers stay. Edits to imported entities, hand-sculpted terrain
  and hand-painted ground are replaced from the bundle.
- `-Resume` finishes a build that stopped (a crash, a closed window, a
  reboot). Progress is kept in `<AddonDir>/<World>.build_progress.json`; a
  changed bundle or options stop it rather than mix two builds. `-Update` and
  `-Resume` cannot go together.
- Also: `-Title`, `-NoRoads`, `-NoObjects`, `-NoVegetation`, `-NoShoreMap`, `-NoAutoApprove`
  (answer Workbench's script prompt yourself).
- One build at a time: if another Biome Brain build is running on the PC (a
  `biome-brain run`, a build from the GUI, another copy of this script), the
  script says what is running and exits with code 75 without changing
  anything. Its own run shows in the GUI with its log.

To take an import out without rebuilding, close the world (or the editor) and
run `enfusion/tools/Remove-BiomeBrainImport.ps1 -AddonDir <addon> -World <world>`.
It removes every `BB_Road_*`, `BB_River_*`, `BB_Veg_*` and `BB_Obj_*` entity
and leaves the rest of each layer file byte for byte. It backs the layers up to
`Documents/BiomeBrain backups` first (the newest 3 kept; `-KeepBackups N`,
`-NoBackup`). `-WhatIf` only counts what it would remove.

More detail: [docs/PC_ENFUSION_HANDOFF.md](docs/PC_ENFUSION_HANDOFF.md).

### Scripting (no GUI)

```bash
biome-brain profiles                                   # list the bundled presets
biome-brain profiles --json                            # same, machine-readable (agents)
biome-brain run   profiles/big-sur.yaml --out out      # one window
biome-brain run   profiles/big-sur.yaml --objects --features --roads --out out
biome-brain run-full profiles/point-sur-20k.yaml --out out     # big map, tile by tile
biome-brain bundle-full profiles/point-sur-20k.yaml --out out  # its Enfusion bundle
biome-brain enfusion out/point-sur-20k --write         # rewrite the forest outlines
biome-brain trees out/point-sur-20k                    # place the lone trees again
biome-brain doctor profiles/big-sur.yaml --out out     # sanity-check a result
biome-brain doctor profiles/big-sur.yaml --json        # report as JSON (agents)
biome-brain status                                     # what is building on this PC right now
```

Only one build runs at a time on a PC. A command that would start a second
one prints what is running and exits with code 75; run it again when the first
has finished. `biome-brain status --json` is the same answer for scripts.

A command never starts a big download by itself. If it needs more than 20 MB
that is not on your PC, it stops (exit code 77) and prints the file, where it
comes from, its size and the folder it goes to. Run the same command again with
`--allow-downloads` to allow it. Set `BIOME_BRAIN_NO_DOWNLOADS=1` to refuse
every download, for tests and agents.

Agents: see **`AGENTS.md`** for the headless, no-prompt path (discover presets,
run, export objects, check results, all machine-readable). To make your own
agent drive it, see **`docs/AGENT_PROMPTS.md`**. It has copy-paste prompts (build
a map anywhere, compare auto vs manual, export objects, author a new region).

A dozen **California ecoregion presets** (`profiles/ca-*.yaml`) are also
available: redwood coast, Sierra conifer and subalpine, Central Valley, oak-woodland
foothills, Central and South coast chaparral, Transverse ranges, and Mojave,
Sonoran and Great Basin deserts. All are terrain-driven (ESA WorldCover + terrain
bands + OSM). They run from the GUI (a place on the map) or with just a DEM. No CALVEG is needed.

## How it decides (precedence)

1. **Vegetation polygons decide WHAT**: species identity. Sources, best first:
   CALVEG/CDFW fine-scale vegetation (California, species-level); OpenStreetMap
   landuse/natural polygons (global, free: forest/scrub/grass/wetland); NLCD
   (US raster fallback).
2. **Terrain derivatives REFINE and ARBITRATE**: elevation, slope, aspect,
   distance-to-water, a moisture/fog band, insolation. They set biome banding,
   smooth transitions, and fill where polygons are coarse or missing.
3. **Satellite imagery decides HOW MUCH**: NDVI, canopy density, gaps, health.
   It modulates density. It never overrides the species name.

Rules-first and tunable, not a black box. An ML classifier is an optional later
upgrade, not a requirement.

## Architecture

```
inputs ──►  engine (map-agnostic)  ──►  per-species density masks (GeoTIFF/PNG)
            + profile (per-map config)
```

- **Engine:** terrain-derivative core, pluggable land-cover slot, pluggable
  imagery slot, a scoring step.
- **Profile:** biomes, species palette, and the rules mapping inputs to density.

See `docs/ARCHITECTURE.md` for the design, and **`docs/PYTHON_PLAN.md` for the
full implementation plan** (module layout, profile schema, phased build order,
and the verified Reforger-generator handoff).

## Prior art: borrow, don't rebuild

The Arma 3 / Reforger terrain scene already solves the plumbing. Biome Brain
plugs into it and adds the one missing thing: deciding *which species* each area
is, instead of one generic forest.

- **GameRealisticMap** (jetelain/ArmaRealMap) is the closest prior art and our
  **design blueprint**: OSM + SRTM elevation + Sentinel-2 imagery → terrain via a
  modular *builders* system and per-region *biome configs* (our profiles are the
  same idea). We follow its architecture, **not its code**: it is unlicensed
  (all-rights-reserved) and **Arma 3 only**, so we reimplement the vegetation
  layer for Reforger ourselves.
- **OSM → polygons:** Arma 3's official Terrain Processor workflow pulls OSM
  shapefiles (geofabrik) and fills forest/meadow polygons with object templates
  at a per-hectare density. We reuse OSM the same way, as the global land-cover
  source.
- **tubalainen base map generator** (a dependency of the Big Sur map project):
  turns OSM forest polygons into one spline per forest, ready for an Enfusion
  Forest Generator prefab. We keep it and split its single "forest" into
  per-species splines.
- **ARTE QGIS plugin** (gruppe-adler): DEM/satmap extraction + OSM terrain
  engineering (flatten under roads, smooth rivers). Use for the terrain side.
- **LW Map Multi Tool:** rule-based surface repaint (by height/slope/shore).
  Same idea as our scorer. A good reference.

What's new here: a **labeling layer** that assigns a species/biome to each
polygon from CALVEG + terrain + imagery, then emits **per-species splines**
(each wired to a different Forest Generator) plus density masks. We do not
re-implement heightmaps, road flattening, satmaps, or the Enfusion import. The
tools above do that already.

## Status / roadmap

- [x] Terrain-derivative core (DEM → predictors)
- [x] Land-cover loaders: OSM (geofabrik / Overpass), CALVEG, ESA WorldCover
- [x] Scoring / labeling step
- [x] Export: per-species splines (for Forest Generators) + density masks
- [x] Topo + bathymetry merge into one Enfusion-ready DEM
- [x] Local web GUI (`biome-brain gui`): drop data, pick the area on a map, build
- [x] Fetch mode: build anywhere from SRTM + ESA WorldCover + OSM (GRM-style)
- [x] Object export: Overture (OSM+ML) buildings + OSM fences/walls/power → World Editor CSVs
- [ ] Object export phase 2: proper Wall/Powerline generator shapes (not stamped segments)
- [x] Imagery slot (NAIP NDVI / canopy density)
- [x] One-command Workbench build (`Build-EnfusionMap.ps1`, tile by tile, `-Update` / `-Resume`)
- [ ] `profiles/big-sur.yaml` tuned against a hillshade
- [ ] Hero per-tree scatter (optional)
- [ ] Large maps: shrubs as ground clutter, per-km² budgets measured from Everon (see `docs/ROADMAP.md` P6)

## Contributing

Issues and PRs welcome.

## License

MIT. See [LICENSE](LICENSE).
