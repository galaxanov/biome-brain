# Architecture

The Arma 4 Biome Engine is split in two: a **map-agnostic engine** and a
**per-map profile**. This keeps the tool reusable on any terrain while letting
each map define its own biomes and species.

## Data flow

```
          ┌────────────────────────── engine (map-agnostic) ──────────────────────────┐
DEM ─────►│ terrain-derivative core: elevation, slope, aspect, curvature,              │
          │   distance-to-water, moisture/fog band, insolation                         │
veg ─────►│ land-cover slot: load polygons, reproject, rasterize to the grid           │──► per-species
polys     │   (CALVEG/CDFW authoritative; NLCD generic fallback)                        │    density masks
imagery ─►│ imagery slot: NDVI, canopy density, gaps, health                           │    (GeoTIFF + PNG)
          │ scoring step: combine per profile rules -> species + density               │──► QA overlays
          └───────────────────────────────────────────────────────────────────────────┘
profile ─────────────────────────────► biomes, species palette, rules
```

## Decision precedence

1. **Vegetation polygons decide WHAT.** Species identity comes from authoritative
   polygons where available. For California that is CALVEG/CDFW fine-scale
   vegetation. NLCD is the generic nationwide fallback.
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

- **terrain-derivative core** — pure DEM math; no knowledge of any species.
- **land-cover slot** — pluggable loaders (`calveg`, `nlcd`, ...). Each returns
  a rasterized class grid aligned to the heightmap grid.
- **imagery slot** — pluggable loaders (`naip`, ...). Returns density/health
  rasters aligned to the grid.
- **scoring step** — reads the profile, combines the layers per the precedence
  above, emits per-species density.
- **export** — writes GeoTIFF masks (engine use) + PNG previews + QA hillshade
  overlays (human review).

## The profile (per-map)

A YAML file declaring `biomes`, each with:
- the land-cover classes it claims,
- the terrain conditions that refine it,
- its species list with base densities.

Plus global `density` modulation (NDVI cutoffs, gap carving). See
`profiles/big-sur.yaml`.

## Output contract

Per-species masks are single-band rasters, values 0–1 density, on the exact
heightmap grid and CRS of the target terrain. Consumers:
- Enfusion procedural foliage layers keyed to each mask (final, Windows/2027).
- Common terrain generators' forest step (e.g. the Reforger base map generator),
  extended to be species-aware.

Optional add-on: hero per-tree scatter — explicit point lists for a handful of
landmark trees (giant redwoods), exported as GeoJSON.

## Platform

Mask generation is pure Python + GDAL and runs on macOS/Linux/Windows. Only the
final in-engine import needs Enfusion Workbench (Windows).
