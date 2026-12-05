# Tiling design: the full 32 km map at 1 m

## The problem

- Full AOI: 32 × 32 km at 1 m = **1.02 billion cells**. One float32 raster = **4.1 GB**.
- The pipeline holds ~15–20 full-grid rasters at once. This makes a **60–100 GB working set**.
- The machine has **24 GB RAM**. A whole-grid 1 m run is physically impossible.
- The pipeline today reads the whole DEM into one array and runs each stage on it.

The fix is to process the map in **overlapping tiles**. Then no stage holds
more than one tile. One question matters: which stages reach beyond a single
cell? Those stages break at a simple tile seam. This doc classifies every stage.
It then gives an architecture that is seam-exact where it matters.

## Reach of every stage

"Reach" = how far from a cell the stage reads. A tile needs a **margin** (halo
read beyond its core) equal to the largest *local* reach. A margin cannot fix a
truly *global* stage. Each global stage gets a separate coarse whole-map pass.

| Stage | Op | Reach | Class |
|---|---|---|---|
| ocean/land | `label` of border-connected nodata, min-area | whole map | **GLOBAL** |
| fill nodata | `distance_transform_edt` indices | near nodata only | local (margin) |
| smooth | `gaussian_filter` σ=3 px | ~9 px | local |
| slope/aspect | `np.gradient` | 1 px | local |
| northness/eastness | from aspect | 0 | pointwise |
| tpi_local | `uniform_filter` 50 m | **50 px** | local |
| tpi_canyon | `uniform_filter` 300 m | **300 px** | local (largest) |
| insolation | from slope/aspect | 0 | pointwise |
| dist_coast | `distance_transform_edt(~ocean)` | whole map | **GLOBAL** (but smooth, feeds fog) |
| dist_stream | `distance_transform_edt(~channel)`, saturates 100 m | ~100 px from a channel | local (channel needs tpi_canyon) |
| fog | `f(elev, dist_coast)` | 0 | pointwise |
| moisture | `f(fog, tpi_canyon, insol, dist_stream)` | 0 | pointwise |
| CALVEG grid | rasterize clipped polygons | 0 (vector clip) | pointwise |
| OSM exclude | rasterize buffered lines, ≤7 m buffer | ~7 px | local |
| biome decision | `when:` vectorized eval | 0 | pointwise |
| sieve | `rasterio.features.sieve` min-area on *arbitrated* cells | ~patch size | semi-global (cosmetic) |
| zone halo | `binary_dilation` disk 12 m | 12 px | local |
| density canopy | pointwise | 0 | pointwise |
| density edge | `distance_transform_edt` setback 15 m | 15 px | local |
| NDVI | windowed COG read per tile bbox | 0 (per tile) | pointwise |
| vectorize splines | `features.shapes` per polygon | per-tile, seams must weld | **cross-tile** |

**Largest local reach = tpi_canyon at 300 px.** A margin of **384 px** (300 + the
~9 px smooth + slack) makes every *local* stage seam-exact inside the core.

A margin cannot fix four things:
1. **ocean/land**. It needs the whole-map connected-component answer.
2. **dist_coast**. The nearest ocean can be km away. It feeds fog on a 6 km scale.
3. **sieve**. This is a connected-component min-area. A near-threshold patch across a
   seam could sieve differently. The effect is cosmetic. Sieve within tile+margin to reduce it.
4. **spline/forest vectorization**. A forest that crosses a seam must become one
   polygon, not two.

## Architecture: three passes

### Pass G: global scaffold (coarse, whole map, fits RAM)

Read the DEM **decimated to 8 m** (4000 × 4000 = 16 M cells, < 1 GB). Compute:
- **ocean region**. `label` the coarse nodata. Keep border-connected parts over
  min area. This answers only the global question "is this nodata the ocean or an
  interior lake?" The *crisp* coastline comes later from the 1 m nodata per tile.
- **dist_coast (coarse)**. Use `distance_transform_edt(~ocean) · 8 m`. It feeds fog,
  which is smooth on a 6 km scale. So 8 m resolution is invisible in the result.
  (This is exactly what `docs/PYTHON_PLAN.md` already specified for `dist_coast`.)

Store both as small arrays in memory (and to disk for resume). Upsample each
into a tile on demand (ocean nearest-neighbour, dist_coast bilinear).

### Pass T: tiled fine pass (1 m, per tile, core + 384 px margin)

Tile the AOI into **core blocks of 4096 × 4096** (8 × 8 = 64 tiles for 32 km).
Read each as `core + 384 px` margin via `read_dem(..., boundless=True)`. The DEM
source is a **VRT over the 20 lidar tiles**. No 4 GB merge is needed: vegetation is
land-only, and the seabed heightmap is a separate terrain-export concern. For each
tile, with its own `TerrainArea` (window transform):

1. `nodata_1m = dem == nodata`; `ocean_1m = nodata_1m & upsample(coarse ocean)`;
   `land_1m = ~nodata_1m`. **Crisp 1 m coastline**, correct lake/ocean split.
2. Run `build_terrain` on the tile, but inject the coarse `dist_coast` (upsampled)
   instead of the local transform, so fog is globally correct. `dist_stream` stays
   a local 1 m transform (channel is within the 384 px margin; term saturates at
   100 m). The sand fringe refines `dist_coast` to 1 m where `ocean_1m` is present.
3. CALVEG: clip polygons to tile+margin bbox, rasterize. OSM exclude: from the
   pre-fetched local cache (see below), clip + buffer + rasterize.
4. Biome decision (`when:`), sieve within tile+margin, zone halo, density. Run all as
   today, on the tile.
5. **Crop the margin off**. Write the core to the output window.

Peak memory per tile ≈ (4096+768)² × 4 B × ~20 rasters ≈ **1.9 GB**. This is well
under 24 GB. Tiles run one at a time, or in a small pool if RAM allows.

### Pass S: stitch and export

- **Rasters** (`biome_id`, `density`, `density_class`, `zone`, plus a chosen
  subset of derivatives): create each as a **tiled BigTIFF** at full 32000² size.
  Write each tile's core to its window. Never hold the full array.
- **Vectors** (`splines/biomes.geojson`, `handoff/biome_forests.geojson`):
  vectorize per tile, then **dissolve by (biome, class)** across the whole set.
  Adjacent tiles share the grid, so seam edges are coincident. Then `unary_union`
  welds a forest split across a seam back into one polygon. Grid-coherent simplify
  runs after the dissolve.
- **Preview**: render from a **decimated read** of the `biome_id` BigTIFF (for example
  4000 × 4000), never the full grid.

## OSM: fetch once, not 64 times

Today OSM is fetched per `TerrainArea` via Overpass. This is slow and flaky even over
8 × 4 km. Over 64 tiles that is 64 Overpass calls. Instead, **pre-fetch the whole
AOI once** (one Overpass call, or a Geofabrik `.osm.pbf` extract for the county
read locally). Cache it to a single GeoPackage. Have each tile clip from it. This
is faster and offline-repeatable. It removes the per-tile network dependency.

## Correctness checklist (for the review pass)

- [ ] A cell in a tile core gets the **same value** it would in a whole-map run,
      for every local stage (verify against the 8 × 4 km window run, which fits).
- [ ] fog is continuous across seams (coarse dist_coast is shared).
- [ ] No seam line visible in `biome_id`, `density`, `zone` rasters.
- [ ] A forest crossing a seam is **one** polygon after dissolve.
- [ ] Lakes are not misread as ocean; the 1 m coastline is crisp.
- [ ] Edge tiles (boundless fill) do not fabricate land or density.

## What this does NOT change

- The per-tile math is the existing code, unchanged. Tiling adds an orchestration
  layer plus two injected globals (ocean region, coarse dist_coast).
- The seabed/heightmap export is separate (that is `build-dem` + bathymetry).
- Resolution stays 1 m. No quality is traded for memory.

## Open inputs

1. **Full AOI bounds.** The profile has no `aoi` block yet. We need the 32 km square
   to tile against (center on Point Sur in EPSG:26910, or explicit `bounds_utm`).
2. **Which derivative rasters to persist at full 1 m** (each is 4 GB on disk).
   Default: `biome_id`, `density`, `density_class`, `zone` only. Derivatives on
   request.
3. **Tile core size** (4096 default) and whether to run a small tile pool.
