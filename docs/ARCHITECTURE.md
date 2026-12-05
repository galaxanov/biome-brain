# Architecture

Biome Brain has two parts: a **map-agnostic engine** and a
**per-map profile**. This design keeps the tool reusable on any terrain. Each
map defines its own biomes and species.

## Data flow

```
          ┌────────────────────────── engine (map-agnostic) ──────────────────────────┐
DEM ─────►│ terrain-derivative core: elevation, slope, aspect, curvature,              │
          │   distance-to-water, moisture/fog band, insolation                         │
veg ─────►│ land-cover slot: load polygons, reproject, rasterize to the grid           │──► per-species
polys     │   (CALVEG species > OSM global > NLCD fallback)                             │    splines
imagery ─►│ imagery slot: NDVI, canopy density, gaps, health                           │    + density masks
(OSM/     │ scoring / labeling step: combine per profile rules -> species + density     │    + QA overlays
 CALVEG)  └───────────────────────────────────────────────────────────────────────────┘
profile ─────────────────────────────► biomes, species palette, rules
```

## Decision precedence

1. **Vegetation polygons decide WHAT.** Species identity comes from vegetation
   polygons. Use the best source first: CALVEG/CDFW fine-scale vegetation
   (California, species-level); OpenStreetMap landuse/natural polygons (global,
   free, coarse: `natural=wood`, `landuse=forest`, `natural=scrub`,
   `landuse=meadow/grass`, wetland); NLCD (US raster fallback). The existing Arma
   terrain tools get land cover from OSM. We use OSM the same way and refine it.
2. **Terrain derivatives REFINE and ARBITRATE.** They set biome banding, smooth
   transitions, break ties between overlapping classes, and fill where polygons
   are coarse or missing. Example: redwood only wins in cool, moist, low,
   north-facing or valley cells near drainage.
3. **Imagery decides HOW MUCH.** NDVI and canopy metrics set density, carve gaps
   and clearings, and thin unhealthy stands. Imagery never renames a species.

Rules are explicit and tunable (a transparent scorer), not a trained black box.
An ML classifier may later replace or augment the scoring step, behind the same
interface.

## The engine (map-agnostic)

- **terrain-derivative core**: pure DEM math. It knows no species.
- **land-cover slot**: pluggable loaders (`calveg`, `osm`, `nlcd`, ...). Each
  loader returns a class grid (and/or polygons) aligned to the heightmap grid.
  `osm` pulls from a geofabrik extract. `calveg` overrides it with species where
  species exist.
- **imagery slot**: pluggable loaders (`naip`, ...). Each loader returns
  density/health rasters aligned to the grid.
- **scoring / labeling step**: organized as a *builders catalog* (pattern
  borrowed from GameRealisticMap). It holds many small builders. Each builder
  owns one feature class (forest, scrub, grassland, water-edge, ...). Each
  builder reads the aligned layers and profile. It emits that class's
  polygons/splines and density, per the precedence above. This design keeps
  species rules modular and testable.
- **export**: writes GeoTIFF masks (engine use), PNG previews, and QA hillshade
  overlays (human review).

## The profile (per-map)

A YAML file declaring `biomes`, each with:
- the land-cover classes it claims,
- the terrain conditions that refine it,
- its species list with base densities.

Plus global `density` modulation (NDVI cutoffs, gap carving). See
`profiles/big-sur.yaml`.

## Output contract

Two primary outputs, both on the target terrain's exact grid and CRS:

1. **Per-species splines/polygons**: one labeled closed spline set per species
   (redwood, oak, chaparral, ...). This is the native Enfusion path. Each set is
   wired to a *different* Forest Generator prefab. It is the existing generators'
   single "forest" spline, split by species. Exported as GeoJSON/shapefile.
2. **Per-species density masks**: single-band rasters, 0–1 density, for surface
   painting and for generators that take a mask. Imagery modulates them (NDVI,
   gaps).

Why both: Reforger places forests with a Forest Generator on a spline. So the
split splines are the real deliverable. The masks drive surface materials and
density. They keep the output usable by mask-based tools.

Optional add-on: hero per-tree scatter. This is explicit point lists for a few
landmark trees (giant redwoods), exported as GeoJSON.

## Prior art (design borrowed; some of these are unlicensed, so code is not)

- **GameRealisticMap** (jetelain/ArmaRealMap): our design blueprint. It has
  modular builders (`Nature`/`ManMade`/`ElevationModel`) and per-region biome
  configs (= our profiles), OSM-first. It is unlicensed (all-rights-reserved)
  and Arma 3 only. So we copy the patterns, not the files, and target Reforger
  ourselves.
- Arma 3 **Terrain Processor**: OSM shapefiles → polygon fill with object
  templates at per-hectare density (the density pattern we mirror).
- **tubalainen base map generator**: OSM forest polygons → forest splines,
  heightmap, surface masks, and Enfusion project. We split its forest by species.
- **ARTE QGIS plugin** (gruppe-adler): DEM/satmap + OSM terrain engineering.
- **LW Map Multi Tool**: rule-based surface repaint. A reference for the scorer.

## Platform

Mask generation is pure Python + GDAL and runs on macOS/Linux/Windows. Only the
final in-engine import needs Enfusion Workbench (Windows).
