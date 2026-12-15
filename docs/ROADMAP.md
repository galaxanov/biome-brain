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

## P6: large maps (set 2026-12-07)

The 2 km Big Sur village test showed the limits. The World Editor import, not the
game, is what runs out of memory. Workbench reached 26–29 GB of 32 GB, and the
graphics card ran out of memory. Two causes: the whole import is one undo step
holding every placed entity, and memory grows with each forest generator. Merging
forest areas (793 → 94) and the per-map budgets (60,000 trees, 40,000 bushes) fixed
the 2 km map. They do not scale to a full map. The plan:

1. **Import tile by tile.** `run-full` already tiles the export. Make the Workbench
   import match it: one tile per world layer, then save and reopen the world to
   free the undo memory, then the next tile. Memory then depends on tile size, not
   map size. This is the main change.
   *Started 2026-12-07:* `Build-EnfusionMap.ps1 -TileSize <m>` imports each
   tile's roads, rivers, forests and objects, then settles, saves and reopens.
   Big Sur village in four 1 km tiles: Workbench peaked at 7.4 GB and fell back
   to 3.3–3.9 GB after each reopen; the results matched the one-pass import.
   Still to do: one world layer per tile (all tiles share the default layer
   today), and a test on a map bigger than 2 km.
   *Checked 2026-12-07 for a 20 km Point Sur map:* the export side is not
   ready. `run-full` writes the terrain, vegetation masks, forest polygons and
   heightmap.asc, but not the rest of the Enfusion bundle (vegetation outlines,
   ground paint, satellite map, roads, rivers, buildings, bushes, rocks) that
   `Build-EnfusionMap.ps1` imports. The per-map budgets (item 3) would also
   thin a 20 km map's forests about 100 times.
   *Since then:* `bundle-full` writes that bundle (about 10-15 min at 20 km),
   and the 20 km Point Sur map built in Workbench with `-TileSize 1024` in
   3.5 h, peaking at 12 GB. `-Resume` finishes a stopped build and `-Update`
   rebuilds a world that already holds an import. The web GUI drives all of
   it.
2. **Shrubs as ground clutter.** Draw chaparral and scrub cover with terrain
   material clutter (batched, cheap), not one entity per bush. Keep single bushes
   and trees for landmarks: windbreaks, lone oaks, forest edges.
3. **Per-km² budgets.** Replace the per-map caps with trees and bushes per km².
   *2026-12-15:* the caps are off by default (`output.limits` turns them on)
   until the limits are known; `report.json` `totals` has the counts.
   Measure Everon's vegetation density in Workbench first and match it, so the
   numbers come from a shipped map, not a guess.
4. **Size check.** The full Big Sur AOI is about 40 × 40 km, roughly ten times
   Everon's area. Aim at about 20 km first. Measure server memory and join times
   on a built map before going larger.
   *Measured 2026-12-07 (Workbench 1.9):* an empty 1 m terrain of 16,384 m
   (16,385 vertices a side) opens in about 10 s at 3 GB. 18,432 m and 20,480 m
   stop on load with "Requested >AllocationLimit of memory". So 16,384 m is
   the largest 1 m terrain; going bigger needs 2 m cells.

## P7: Californian assets (set 2026-12-07)

The Big Sur map still reads as Europe because every tree, bush and prop is a
Reforger stand-in from Bohemia's European library. In priority order, by how
much of the map each covers (Big Sur village: scrub 27%, redwood 20%, oak
woodland 20%, mixed 17%):

1. **Trees:** coast redwood (sapling to old-growth, fallen log, sprout ring),
   coast live oak, tanoak, Pacific madrone, California bay, Douglas-fir.
2. **Scrub:** coyote brush, California sagebrush, chamise, manzanita,
   ceanothus, toyon, poison oak.
3. **River:** western sycamore, white alder, arroyo willow.
4. **Ground:** golden summer grass clutter, redwood duff and oak litter,
   sword fern and redwood sorrel, sandstone road-cut rock.
5. **Village and road:** Highway 1 lines (double yellow), US signs (public
   domain designs), split-rail and barbed-wire fences, mailboxes,
   board-and-batten cabins, a concrete river bridge. Reforger's guardrail
   and wooden power poles pass as they are.

Where they come from:
- **No new models:** golden grass (tint), road lines and US signs (textures).
- **Blender (free, to install), built from scratch:** shrubs, fences, props,
  cabins first; then redwood and coast live oak, then madrone, tanoak, bay.
  First prove the path with one test redwood: FBX into Workbench, XOB, prefab,
  then into the redwood forest generator.
- **SpeedTree:** no free tier exports (the Learning Edition exports nothing,
  the trial damages exported meshes). Indie is $19 a month. Its store sells
  coast live oak and coast redwood. Check the licence for Workshop mods first.
- **Workshop dependencies:** HQ City roads (American roads), US Building Pack
  01, American Houses. Every player downloads them, so watch the size.

Each tree or bush needs 3 to 4 LODs plus a far billboard and trunk-only
collision, and replaces a stand-in one for one, so entity counts hold.

## Open decisions

1. Confirm the tubalainen packaging port scope before vendoring (which `config/`
   and `services/` files come in, and their attribution/NOTICE).
2. Web GUI delivery: `biome-brain gui` (browser) for the MVP. Decide later whether
   a Tauri desktop wrapper gives enough value for a true one-app feel.
3. Profile schema for the new land-cover + DEM-merge options (keep it small).
