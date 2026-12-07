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

![The Biome Brain web GUI, with the guided walkthrough open on step 1](docs/img/gui-wizard.png)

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

The GUI drives the whole build from your browser. Two ways to get the data:

- **My data**. Drop your own GeoTIFF tiles into one box. Land tiles mosaic into
  the DEM. Sea-floor (bathymetry) tiles merge under it. The box guesses land vs
  sea from each file name. Click a tile's pill to flip it. Fill in the data
  sources (CALVEG, roads, water) or take the profile defaults.
- **Fetch (NASA + OSM)**. Build anywhere on Earth with no local data, GRM-style:
  SRTM elevation (keyless AWS terrain tiles) + ESA WorldCover land cover + live
  OpenStreetMap vectors. Detail is lower than your own lidar. The GUI warns you.

The same 2 km area, built both ways. Fetch uses coarse global data. My data uses
1 m lidar and CALVEG species polygons, so the terrain and vegetation are sharper.

<table>
<tr>
<td align="center"><b>Fetch (SRTM + WorldCover)</b></td>
<td align="center"><b>My data (1 m lidar + CALVEG)</b></td>
</tr>
<tr>
<td><img src="docs/img/compare-auto-fetch.png" width="380" alt="Fetch mode preview"></td>
<td><img src="docs/img/compare-manual-mydata.png" width="380" alt="My data mode preview"></td>
</tr>
</table>

**Picking the area.** A slippy OpenStreetMap map runs in both modes. In *My data*
mode the GUI overlays your DEM's hillshade at its real place on Earth. Click to
drop a terrain square, or type a centre coordinate.

**Terrain size.** A Reforger terrain is *grid size (faces) × grid cell size (m)*.
The size menu offers that matrix, from 2 km up to ~51 km (Everon scale), e.g.
`8192² faces @ 1.5 m = 12.3 km`. The engine resamples the DEM to the faces/cell
you choose before the build. In *Whole DEM* mode an **Output cell size** control
coarsens the whole map. For example, export a 2 m map from a 1 m lidar DEM (Bohemia
recommends 2 m: a quarter of the data, plenty for most terrain).

**Where water, buildings and roads come from.** Each has a source dropdown.
*Overpass* is live OSM, bounded to the area, best for a small map. *File* uses a
Geofabrik `.gpkg`/`.shp` you already have. **Geofabrik** auto-downloads the
smallest Geofabrik region extract covering your area, caches it, then reads it
offline. Roads add *TIGER/Line* (US Census, per county).

**Object export (optional).** Turn on *Export objects* to also write per-class
CSVs under `objects/` for the Arma Reforger **Object Import Tool** (or *Import
Objects Extended*) to place in the World Editor:
- `buildings.csv`: one prefab per footprint, yaw aligned to the longest wall.
- `fences.csv`, `walls.csv`: a segment prefab stamped along each OSM barrier.
- `powerlines.csv`: a pole along each power line. `powertowers.csv`: one per
  OSM tower/pole node.

Plus `buildings.geojson` + `vectors.geojson` (durable data) and an editable
`prefab_mapping.json`. Buildings come from **Overture Maps** (OSM + Google +
Microsoft + Esri, merged and de-duplicated), which fills the rural gaps bare OSM
misses, falling back to OSM; fences/walls/power come from OSM. Overture needs the
optional `duckdb` package (`pip install -e '.[objects]'`).

![Building footprints over downtown Monterey, on the hillshade](docs/img/building-placement-monterey.png)

*A 2 km tile over downtown Monterey: 2,578 Overture building footprints, placed
on the Enfusion grid over the terrain hillshade. Each exports as one prefab, yaw
aligned to its longest wall.*

> Biome Brain does not place buildings itself. It feeds a tool that does. Read
> the header of `src/biome_brain/objects.py` for the coordinate handoff: object
> X/Z are Enfusion world metres from the map's south-west corner, Y is a
> best-effort DEM sample (use the import tool's terrain snapping for exact), yaw
> is the longest-wall bearing, and each prefab path in `prefab_mapping.json` is a
> placeholder until you drop in a real resource name from your asset set.

**Feature export (optional).** Turn on *Export features* to also write, into the
same `objects/` folder:
- `water.geojson`: lake / reservoir / river-bank polygons (with `name`/`kind`).
- `rivers.geojson`: waterway centre-lines (river / stream / canal) for splines.
  The bundle also gets `rivers.layer`: one spline per river, stream or canal
  in flow direction, on the channel bed (the lowest ground within 4 m of the
  mapped line) and never rising downstream, so a bridge deck in the heightmap
  does not dam it. The channel is also cut into `heightmap.asc`: across the
  width the lidar shows (ground within 0.3 m of the water, 6-16 m for rivers,
  4-8 m for canals, 2-5 m for streams, smoothed along the river), 1 m deep in
  the middle for rivers (0.4 m for streams), with banks blending back over
  3 m. The Workbench plugin puts Reforger's `R_RiverMedium_01` generator under
  each spline, a little wider than the widest cut, so the banks trim the
  water and its width follows the real channel (Big Sur River: 8-18 m of
  water, where an uncarved 8 m ribbon was half under the banks). Carving
  only lowers ground, so a re-run gives the same terrain. The river and canal
  water (plus 1 m) is cut out of the forest outlines, so no tree stands in it;
  streams are left under the canopy.
- `locations.geojson` + `locations.csv`: named places and landmarks (town /
  hamlet / peak / bay …) as points, with world X/Z/Y for map markers.
- `trees.csv`: **lone trees**, individual trees standing in open ground, not in
  any forest polygon. Always includes OSM `natural=tree` points and `tree_row`
  lines. With *Satellite refine* on, it also places trees found from the imagery
  (isolated canopy blobs the map never recorded).
- `scrub.csv`: **scrub bushes**, one row per bush filling the scrub biomes
  (coastal sage, chaparral). Reforger's brushland generators leave scrub almost
  bare and mix in pines, so the bushes are placed one by one, 1.8–2.8 m apart
  by density class, and the scrub areas get no generator.
  It also dots the vegetated dunes with low bushes and stands the odd single
  bush in grassland, as on the real coast. Each bush is its own World Editor
  entity, so a map holds at most 40,000 (`SCRUB_MAX_BUSHES`): past that the
  spacing widens evenly over the whole map.

**Tree budget.** Reforger's forest generators plant about 1,000 trees a
hectare. Big Sur village (260 ha of forest) grew 205,000 trees and Workbench
ran out of GPU memory, and every one is a static entity each player loads on
joining. So `handoff/vegetation_outlines.txt` gives each forest area a density
scale that keeps a map near 60,000 trees (`FOREST_TREE_BUDGET`), with sparse
ground thinned more than dense ground, and the plugin scales the generator's
densities to match. On large merged areas a generator plants about 500 trees
a hectare per unit of scale (`FOREST_TREES_PER_HA`); the rebuilt village
planted 58,170. Workbench's memory also grows with every generator, so the
areas of one forest type are merged into a few large ones, cut apart at every
clearing of 500 m² or more so no generator fills a meadow (Big Sur village:
793 areas down to 74). A tree patch under 2 ha that touches a bigger patch of
another tree type is planted by that neighbour instead, so the village has 38
forest generators.

![The full object and feature handoff for Monterey](docs/img/object-export-monterey.png)

*The full World Editor handoff for the same Monterey tile: building footprints,
road centre-lines, waterways, lone trees, and named places as map markers.*

**Satellite refine (optional, US).** Turn on *Satellite refine* in the vegetation
section to pull NAIP imagery (NDVI) as an upstream refiner: it sharpens canopy
density, carves clearings, and feeds the lone-tree detector. Off = terrain +
land cover alone. It never changes which *species* a biome is. It changes only
how much, and where the odd field tree stands.

**Surface layers.** The Enfusion handoff (`<profile>/handoff/`) writes the
surface masks plus `surface_layers.json`. This is an ordered, importable terrain
material-layer stack (base first, hard surfaces on top). Each
`material_prefab` is empty for you to fill from your Reforger install. Scrub and chaparral get their own `scrub` class, and land with no
biome just behind the beach becomes `dune` (with satellite imagery, only where
it is not bare sand). Built-up land with no biome (CALVEG `URB`, OSM urban) is
`grass`, never dune. Every road and trail bed, at its road prefab's width,
is `road_bed`, painted last with `Dirt_01` so terrain grass does not grow
through the road meshes. `Write-SurfaceLayers.ps1` paints scrub and dune
with Reforger's `Heather_01` and `BeachGrass_01`.

### Scripting (no GUI)

```bash
biome-brain profiles                                   # list the bundled presets
biome-brain profiles --json                            # same, machine-readable (agents)
biome-brain run   profiles/big-sur.yaml --out out      # one window
biome-brain run   profiles/big-sur.yaml --objects --features --out out
biome-brain run-full profiles/big-sur.yaml --out out   # tile the whole AOI
biome-brain doctor profiles/big-sur.yaml --out out     # sanity-check a result
biome-brain doctor profiles/big-sur.yaml --json        # report as JSON (agents)
```

Agents: see **`AGENTS.md`** for the headless, no-prompt path (discover presets,
run, export objects, check results, all machine-readable). To make your own
agent drive it, see **`docs/AGENT_PROMPTS.md`**. It has copy-paste prompts (build
a map anywhere, compare auto vs manual, export objects, author a new region).

A dozen **California ecoregion presets** (`profiles/ca-*.yaml`) are also
available: redwood coast, Sierra conifer and subalpine, Central Valley, oak-woodland
foothills, Central and South coast chaparral, Transverse ranges, and Mojave,
Sonoran and Great Basin deserts. All are terrain-driven (ESA WorldCover + terrain
bands + OSM). They run in Fetch mode or with just a DEM. No CALVEG is needed.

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
- [ ] Imagery slot (NAIP NDVI / canopy density)
- [ ] `profiles/big-sur.yaml` tuned against a hillshade
- [ ] Hero per-tree scatter (optional)
- [ ] Large maps: tile-by-tile Workbench import, shrubs as ground clutter, per-km² budgets measured from Everon (see `docs/ROADMAP.md` P6)

## Contributing

Issues and PRs welcome.

## License

MIT. See [LICENSE](LICENSE).
