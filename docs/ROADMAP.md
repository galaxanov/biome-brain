# Roadmap — one tool that does it all

*Set 2026-12-03, after the prior-art survey (`PRIOR_ART.md`) and a security/
architecture scan of tubalainen.*

## The goal

**One standalone download that turns real-world GIS into a Workbench-ready Arma
Reforger map** — the user brings a DEM, we do land cover + species labeling +
vegetation + Enfusion packaging. One install, not a chain of tools.

The "keep the engine small" rule (PYTHON_PLAN §0.7) still governs the vegetation
core; terrain-merge, packaging, and GUI live as separate thin modules around it.

## Scope decisions (settled)

- **Not a QGIS plugin.** A plugin needs QGIS first — not "one download." Standalone.
- **The user supplies the DEM; we do NOT fetch it.** Dropping the fetch stage
  removes the API-key sources (Lantmäteriet, Dataforsyningen, OpenTopography…) and
  the external binaries (osmium/osmosis/GDAL) that the tubalainen scan surfaced.
  DEM sourcing is region-specific and the user's domain (e.g. Harrison uses CA
  state lidar). We ship a **"where to get DEMs" doc** instead of a downloader.
- **We keep the key-free heightmap EXPORT** (user DEM → Enfusion `.asc` + import
  params). That is resample-and-write, no keys or binaries — part of packaging.
- **GUI: a local web app, styled with the apple-design skill.** Cross-platform,
  reuses tubalainen's FastAPI/web pattern, native drag-and-drop + map preview.

## What we absorb (MIT, with attribution — see PRIOR_ART.md)

- **tubalainen — the packaging subsystem only** (not the web app, Docker, or the
  elevation/satellite fetchers): `enfusion_project_generator` + its `config/`
  (forests/lakes/roads/enfusion) + `spline_cleanup` + `entity_naming`. Port into
  our engine, keep the MIT notice. This turns our masks/splines into a
  Workbench-ready project.
- **ARTE (MIT)** — cherry-pick road/river DEM-flattening + import params if better.
- **giorbev classification (MIT, license ⚠)** — reimplement the K-means + terrain
  technique (technique, not code) as the non-CA land-cover slot.
- **GameRealisticMap (unlicensed)** — architecture ideas only.

## Target architecture

```
one app (CLI / wizard / web GUI)
        │
        ▼
user DEM (topo [+ bathy], drag-drop) ─► [merge] seamless topobathy DEM   (build-dem, enhanced)
land cover (CALVEG / WorldCover / OSM / user DB) ─► class grid
        ├─ [LABELING] veg + terrain + imagery → species/biome        (OURS — the core)
        ├─ [EXPORT]   per-species chunked polylines + density masks   (OURS, contract fixed)
        └─ [PACKAGE]  Enfusion project + heightmap .asc + import params (absorb tubalainen)
        ▼
Workbench-ready Reforger project
```

## Phases (proposed)

1. **P1 — non-CA land-cover slot.** ESA WorldCover + Sentinel-2 NDVI + K-means
   refinement + our terrain arbitration → biome-level labels where there's no
   CALVEG. Unlocks maps outside California. Ships on the current tool.
2. **P2 — DEM drag-and-drop + merge enhancements** (details below). Makes
   user-supplied terrain frictionless.
3. **P3 — output contract fix.** Chunked closed polylines + per-species cluster
   density. ⚠ Confirm Forest Generator field names in a browser first.
4. **P4 — packaging stage.** Absorb tubalainen's `enfusion_project_generator`
   subsystem; emit a Workbench-ready project incl. the heightmap `.asc`.
5. **P5 — web GUI** (local web app + apple-design). Drag-drop DEM, pick profile,
   live map preview + progress, one-click build. `biome-brain gui` starts the
   server and opens the browser. Optional later: a Tauri desktop wrapper.

## P2 — DEM merge enhancements

Current `build-dem` (`merge_topobathy`) already fuses a land DEM + repeatable
bathymetry (finest-first priority), fills holes from nearest wet cell, blends the
shoreline, clamps/smooths deep water, and writes a hole-free Enfusion-CRS DEM.
Land is authoritative; bathy fills only land-nodata (ocean) cells.

Add, for messy real-world drag-and-drop inputs:
1. **Auto-mosaic multiple topography files.** Make `--land` repeatable (or accept
   a folder); build the GDAL VRT internally so a user can drop several lidar tiles
   instead of pre-merging them.
2. **Optional overlap-by-sea-level.** Today the topo/bathy seam is defined by
   nodata, which assumes the topo marks ocean as nodata. Add a mode that resolves
   genuine overlap by elevation — topo above 0 m, bathy below 0 m, same shoreline
   blend — so a topo that fills the ocean with real values still merges correctly.

## P1 — non-CA land-cover slot (design)

New loader producing a class grid on the heightmap grid **without** a species
inventory, from global free inputs: ESA WorldCover 10 m (biome-granularity
classes), Sentinel-2 NDVI (density + seasonality), and our existing terrain
derivatives. Method: start from WorldCover classes, refine with K-means on the
Sentinel-2 bands within each class, let terrain arbitration map clusters to the
profile's biomes. Returns the same interface as the `osm`/`calveg` slots.

**Honesty (and an invitation):** outside California this yields **biome-level**
labels, not surveyed species. The profile's biome→species mix supplies species,
as it does for CALVEG gaps. Document this plainly. **If a user has a species-level
vegetation dataset for their region, invite them to open a GitHub issue/PR and we
add it as a first-class land-cover source, the same way CALVEG works.** (Route
contact through GitHub issues — never a personal email in the public repo.)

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
2. Web GUI delivery: `biome-brain gui` (browser) for the MVP; decide later whether
   a Tauri desktop wrapper is worth it for a true one-app feel.
3. Profile schema for the new land-cover + DEM-merge options (keep it small).
