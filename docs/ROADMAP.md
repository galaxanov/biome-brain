# Roadmap: one tool that does it all

*Set 2026-12-03, after the prior-art survey (`PRIOR_ART.md`) and a security/
architecture scan of tubalainen.*

## The goal

**One standalone download turns real-world GIS into a Workbench-ready Arma
Reforger map.** The user brings a DEM. We do land cover, species labeling,
vegetation, and Enfusion packaging. One install, not a chain of tools.

The "keep the engine small" rule (PYTHON_PLAN §0.7) still governs the vegetation
core. Terrain-merge, packaging, and GUI are separate thin modules around it.

## Scope decisions (settled)

- **Not a QGIS plugin.** A plugin needs QGIS first. That is not "one download." Standalone.
- **The user supplies the DEM. We do NOT fetch it.** Dropping the fetch stage
  removes the API-key sources (Lantmäteriet, Dataforsyningen, OpenTopography…) and
  the external binaries (osmium/osmosis/GDAL) that the tubalainen scan found.
  DEM sourcing is region-specific and the user's domain (e.g. Harrison uses CA
  state lidar). We ship a **"where to get DEMs" doc** instead of a downloader.
- **We keep the key-free heightmap EXPORT** (user DEM → Enfusion `.asc` + import
  params). That is resample-and-write. It uses no keys or binaries. It is part of packaging.
- **GUI: a local web app, styled with the apple-design skill.** It is cross-platform.
  It reuses tubalainen's FastAPI/web pattern. It has native drag-and-drop and map preview.

## What we absorb (MIT, with attribution. See PRIOR_ART.md)

- **tubalainen, the packaging subsystem only** (not the web app, Docker, or the
  elevation/satellite fetchers): `enfusion_project_generator` + its `config/`
  (forests/lakes/roads/enfusion) + `spline_cleanup` + `entity_naming`. Port it into
  our engine. Keep the MIT notice. This turns our masks/splines into a
  Workbench-ready project.
- **ARTE (MIT).** Cherry-pick road/river DEM-flattening + import params if better.
- **giorbev classification (MIT, license ⚠).** Reimplement the K-means + terrain
  technique (technique, not code) as the non-CA land-cover slot.
- **GameRealisticMap (unlicensed).** Architecture ideas only.

## Target architecture

```
one app (CLI / wizard / web GUI)
        │
        ▼
user DEM (topo [+ bathy], drag-drop) ─► [merge] seamless topobathy DEM   (build-dem, enhanced)
land cover (CALVEG / WorldCover / OSM / user DB) ─► class grid
        ├─ [LABELING] veg + terrain + imagery → species/biome        (OURS, the core)
        ├─ [EXPORT]   per-species chunked polylines + density masks   (OURS, contract fixed)
        └─ [PACKAGE]  Enfusion project + heightmap .asc + import params (absorb tubalainen)
        ▼
Workbench-ready Reforger project
```

## Phases (proposed)

1. **P1, non-CA land-cover slot.** ESA WorldCover + Sentinel-2 NDVI + K-means
   refinement + our terrain arbitration → biome-level labels where there is no
   CALVEG. This unlocks maps outside California. It ships on the current tool.
2. **P2, DEM drag-and-drop + merge enhancements** (details below). This makes
   user-supplied terrain frictionless.
3. **P3, output contract fix.** Chunked closed polylines + per-species cluster
   density. ⚠ Confirm Forest Generator field names in a browser first.
4. **P4, packaging stage.** Absorb tubalainen's `enfusion_project_generator`
   subsystem. Emit a Workbench-ready project incl. the heightmap `.asc`.
5. **P5, web GUI** (local web app + apple-design). Drag-drop DEM, pick profile,
   live map preview + progress, one-click build. `biome-brain gui` starts the
   server and opens the browser. Optional later: a Tauri desktop wrapper.

## P2: DEM merge enhancements

Current `build-dem` (`merge_topobathy`) already fuses a land DEM + repeatable
bathymetry (finest-first priority). It fills holes from the nearest wet cell, blends the
shoreline, clamps/smooths deep water, and writes a hole-free Enfusion-CRS DEM.
Land is authoritative. Bathy fills only land-nodata (ocean) cells.

Add these for messy real-world drag-and-drop inputs:
1. **Auto-mosaic multiple topography files.** Make `--land` repeatable (or accept
   a folder). Build the GDAL VRT internally so a user can drop several lidar tiles
   instead of pre-merging them.
2. **Optional overlap-by-sea-level.** Today the topo/bathy seam is defined by
   nodata. That assumes the topo marks ocean as nodata. Add a mode that resolves
   genuine overlap by elevation: topo above 0 m, bathy below 0 m, same shoreline
   blend. Then a topo that fills the ocean with real values still merges correctly.

## P1: non-CA land-cover slot (design)

New loader. It produces a class grid on the heightmap grid **without** a species
inventory, from global free inputs: ESA WorldCover 10 m (biome-granularity
classes), Sentinel-2 NDVI (density + seasonality), and our existing terrain
derivatives. Method: start from WorldCover classes. Refine with K-means on the
Sentinel-2 bands within each class. Let terrain arbitration map clusters to the
profile's biomes. It returns the same interface as the `osm`/`calveg` slots.

**Honesty (and an invitation):** outside California this yields **biome-level**
labels, not surveyed species. The profile's biome→species mix supplies species,
as it does for CALVEG gaps. Document this plainly. **If a user has a species-level
vegetation dataset for their region, invite them to open a GitHub issue/PR. We then
add it as a first-class land-cover source, the same way CALVEG works.** (Route
contact through GitHub issues. Never use a personal email in the public repo.)

```yaml
sources:
  landcover:
    source: worldcover        # worldcover | calveg | osm | nlcd
    worldcover: {path: data/worldcover/<region>.tif}
    refine: {method: kmeans, bands: [B04, B08, B11], k_per_class: 3}
```

## Open decisions

1. Confirm the tubalainen packaging port scope before vendoring (which `config/`
   and `services/` files come in, and their attribution/NOTICE).
2. Web GUI delivery: `biome-brain gui` (browser) for the MVP. Decide later whether
   a Tauri desktop wrapper gives enough value for a true one-app feel.
3. Profile schema for the new land-cover + DEM-merge options (keep it small).
