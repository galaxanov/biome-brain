# Biome Brain: Python implementation plan

*GRM-based, Python, Reforger output. Based on GameRealisticMap / ArmaRealMap by
Julien Etelain (jetelain). We port its design and algorithms; we copy no source
text. See §M for licensing and §N for provenance.*

Status date: 2026-12-02. We produced this plan from GRM's full source. We
synthesized it on Claude Fable 5.2, cross-checked it against an Opus run, and
corrected it for the 13 findings of an adversarial critique. The two model runs
agreed independently (CALVEG > OSM > NLCD → DEM bands → NAIP density → builders
catalog → drop Arma 3 output). Confidence is high.

---

## 0. Key decisions (settled)

1. **Raster-first.** One canonical grid. Vectors are used only to load inputs
   and to write output splines. Every layer is a numpy array on that grid.
2. **One owner per layer.** `biome_id` is decided in exactly one stage
   (land-cover + arbitration). The builders stage writes **only** the `zone`
   raster (core/edge/halo); it never changes `biome_id`.
3. **One arbitration mechanism.** Ties resolve by biome order + a `when:`
   expression. No separate `bands` block, no YAML min/max ranges.
4. **CALVEG is authoritative for species.** A definite CALVEG cell (`claims`) is
   never renamed by DEM, imagery, or a halo.
5. **CRS comes from the generator, then the DEM.** Never assume it. USGS 1 m DEM
   and NAIP for California are usually EPSG:26910. Confirm with `inspect`.
6. **Output is hole-free Polygons, not LineStrings.** We verified this against the
   Reforger generator. It makes one spline per polygon exterior ring and drops
   interior rings (§I).
7. **The engine stays small.** Target < 2,500 lines, flat package, no DI. If
   `pipeline.py` passes 150 lines, it is turning into GRM. Stop and simplify.

### Inputs on hand (correction to the source run)
The Point Sur DEM tiles **exist**. They are 4 USGS 1 m tiles on the NAS at
`/Volumes/Harrison/Claude Projects/arma-bigsur-map/gis/source_raw/usgs_1m/`
(CA_AZ_FEMA_R9_Lidar_2017, EPSG:26910). Phase 0 copies or points at these, not a
fresh download. CALVEG and NAIP still need fetching.

---

## A. Package layout

Flat package, ~17 small files, < 2,500 lines total.

```
src/biome_brain/
  __init__.py
  cli.py          # run | inspect | diff | preview
  profile.py      # YAML -> dataclasses, defaults, validation, packing lint
  area.py         # TerrainArea: crs, origin, cell, rows, cols, bounds, transform, wgs84 bbox
  pipeline.py     # Ctx, @stage, memo, input-only file cache, cycle check (<150 lines)
  rio.py          # read_to_grid, write_gtiff, write_png, vector read/clip
  osm.py          # osmnx fetch (key filter), bbox-keyed cache, tag-rule classifier
  terrain.py      # DEM derivatives (section F)
  landcover.py    # CALVEG/OSM/NLCD -> class rasters; precedence; arbitration; biome_id
  conditions.py   # `when:` string -> boolean raster (ast whitelist, ~60 lines)
  exclude.py      # hard_clear and understory_clear rasters
  zones.py        # core/edge/halo zone raster from a finished biome_id (was "builders")
  imagery.py      # NDVI, canopy fraction, gaps
  patches.py      # Voronoi species patches -> species_id raster
  density.py      # per-species density raster, density classes
  export.py       # splines (GeoJSON), masks (GeoTIFF), report.json, preview PNG
  reforger.py     # handoff files + the generator fork patch
profiles/big-sur.yaml
tests/            # synthetic 256x256 tile; no downloads
NOTICE
```

---

## B. Pipeline stages (in order)

Each stage is `@stage("name") def f(ctx)`. It pulls inputs with `ctx.get(...)`.
Results are memoized. CLI: `--from <stage>`, `--only <stage>`, `--force`, `--debug`.

| # | Stage | Output | Owner note |
|---|---|---|---|
| 1 | `profile`, `area` | dataclasses; `TerrainArea` (from the generator map def, else DEM) | |
| 2 | `dem`, `slope_deg`, `aspect_deg`, `northness`, `eastness`, `tpi_local`, `tpi_canyon`, `ocean`, `land`, `dist_coast_m`, `dist_stream_m`, `insolation`, `fog`, `moisture` | float32 rasters | |
| 3 | `osm_raw`, `calveg_raw`, `nlcd_raw`, `valid` | clipped, valid, in grid CRS + a validity mask | |
| 4 | `hard_clear`, `understory_clear` | bool rasters | |
| 5 | `lc_calveg`, `lc_osm`, `lc_nlcd`, `lc_source`, `disagree` | class-code rasters + source-id + disagreement raster | |
| 6 | **`biome_id`** | uint8; precedence + tie arbitration + residual fill + sieve | **only this stage writes biome_id** |
| 7 | `zone` | uint8: 0 none, 1 core, 2 edge, 3 halo | reads a finished `biome_id` |
| 8 | `ndvi`, `canopy`, `gaps` | imagery rasters | |
| 9 | `species_id` | uint8 from Voronoi patches inside each biome | |
| 10 | `density_<species>`, `density_class` | float32; uint8 class | |
| 11 | `splines`, `masks`, `handoff`, `preview`, `report` | files in `out/<area>/` | |

Sequential. numpy/scipy/rasterio already run native code. No threads.

---

## C. Land-cover + arbitration (`landcover.py`): the one `biome_id` owner

**Precedence.** `biome_id` starts at 0. For each source in `[calveg, osm, nlcd]`,
fill only cells still 0. `lc_source` records who decided each cell
(1 calveg, 2 osm, 3 nlcd, 4 arbitration, 5 fallback) and goes into spline
properties and the preview.

- **CALVEG**: read, `to_crs`, clip, `make_valid`. Do not dissolve; keep
  attributes. Rasterize `type_field` → code raster, a polygon-id raster, and the
  cover field → a canopy-prior raster. A `claims` code is definite. Non-veg codes
  (URB/WAT/AGR) are **exclusion**, not fallthrough.
- **OSM**: `osmnx.features_from_bbox` with a key filter; GeoPackage cache keyed by
  bbox + key list + TTL. **Never cache a failed reply** (a GRM defect). Coarse, so
  OSM classes are always `candidates`, never `claims`.
- **NLCD** (deferred past v1): nearest-resample onto the grid; coarse → `candidates`.
- **Residual** (GRM `DefaultAreasBuilder`): `biome_id == 0 & land`.

**Tie / residual arbitration: one mechanism.** For each tie or residual cell:
candidate set = biomes whose `candidates` hold the cell's class (residual = all).
Resolve by **biome declaration order + a true `when:`**; highest `weight` breaks
remaining ties; else `fallback`. Clean *only arbitration-decided* cells with
`rasterio.features.sieve`. Definite CALVEG cells are never touched. Lint: a CALVEG
code may appear in only one `claims` list.

**No-data & disagreement (required).** Carry the `valid` mask; exclude no-data
before any percentile or gap test. Rows to handle explicitly: inland DEM no-data
(not ocean); NAIP no-data; CALVEG code in no biome (→ OSM, logged); CALVEG
non-veg codes (exclusion); NLCD water/developed/ag classes (unmapped → exclusion
or candidate). Rule: **CALVEG herbaceous/barren + high NAIP canopy + OSM/NLCD
forest = a tie, not a definite claim** (catches stale CALVEG / burn scars). Write
a CALVEG×OSM×NLCD confusion table to `report.json`.

---

## D. Builders → zones only (`zones.py`)

A builder reads rasters + a finished `biome_id` and writes the `zone` raster. It
**does not** decide species. Order below is GRM's verified precedence
(Forest > Scrub > Rocks > Scree). We mark any deviation "ours".

| Zone op | GRM source | What it does |
|---|---|---|
| `core` | `ForestBuilder` / `ScrubBuilder` | zone 1 for each forest/scrub biome cell, minus `hard_clear` |
| `edge` | `ForestEdgeBuilder` (`InnerCrown`, area > 200 m²) | zone 2 = inner band; **raster-only in v1** (a 2 px annulus does not survive spline simplify); blocked by `understory_clear` |
| `halo` | `ForestRadialBuilder` (`OuterCrown`) | zone 3 = cells within `outer_m` of a forest biome **AND** (`lc_source` is arbitration/fallback, or a non-woody class) **AND** canopy ≥ threshold when NAIP exists. **Never over a CALVEG-claimed cell.** Carries its **own small-tree/sapling mix**, not the forest mix (GRM uses a separate radial collection). |

Rings use `scipy.ndimage.distance_transform_edt` inside/outside the biome mask.
`rock`/`water_edge` are no-plant/again-raster-only. `trees`/`tree_rows` are
phase-6 optional point/line outputs.

**Corrected GRM facts** (do not mis-attribute): watercourses do **not** cut
forest in GRM (`BasicBuilderBase.GetPriority` = buildings, non-trail roads,
railways, lakes only); only `path` and `pedestrian` (unpaved) are trails.
`footway` is a 3 m clear that *does* cut forest. `bridleway`/`steps`/`cycleway`
are not roads. Road widths and any waterway/power-line canopy cut are **ours**,
labelled as such in the profile.

---

## E. Profile schema (`profiles/big-sur.yaml`)

Derived from GRM's three-level model (collection → cluster → item), renamed
biome → mix → species. Density in stems/ha (GRM per-m² × 10,000). `claims` =
definite (no `when:` veto); `candidates` = possible (needs `when:`/arbitration).

```yaml
profile: big-sur
version: 1
credit: "Config model adapted from GameRealisticMap (Julien Etelain), MIT"
seed: 1337

area:
  crs: EPSG:26910                 # must equal the DEM/generator CRS; confirm with `inspect`
  bbox_wgs84: [-121.915, 36.290, -121.885, 36.315]   # Point Sur test window
  cell_m: 1.0                     # 2.0 for full-map runs (the Reforger generator uses 2 m)
  margin_m: 300                   # read border for slope/TPI/short distances

sources:
  dem:    {path: "data/point-sur/dem/*.tif"}          # copy from NAS usgs_1m
  naip:   {path: "data/point-sur/naip/*.tif", red_band: 1, nir_band: 4}
  calveg: {path: data/calveg/central_coast.gpkg, type_field: CWHR_TYPE,
           detail_field: REGIONAL_DOMINANCE_TYPE_1, cover_field: TOTAL_TREE_CFA}
  osm:    {fetch: overpass, cache_days: 30}
  # nlcd deferred past v1

terrain:
  smooth_m: 3
  tpi_radii_m: {tpi_local: 50, tpi_canyon: 300}
  ocean: {max_elev_m: from_inspect, min_area_m2: 20000}   # set from the coast histogram, not a guess
  fog: {top_m: 450, fade_m: 150, reach_m: 6000}
  moisture: {fog: 0.4, canyon: 0.3, shade: 0.2, stream: 0.1}
  insolation_sun: [[90,30],[135,55],[180,70],[225,55],[270,30]]   # [azimuth, altitude]
  cliff_deg: 55

exclude:
  hard_clear:                     # cuts canopy (GRM BasicBuilderBase.GetPriority = buildings/roads/rail/lakes)
    road_m: {motorway: 14, trunk: 12, primary: 12, secondary: 10, tertiary: 9,
             residential: 8, unclassified: 8, service: 6, track: 4, default: 8}   # ours
    railway_m: 5                                                                  # GRM
    min_water_area_m2: 350                                                        # GRM
    cutline_m: {default: 10, firebreak: 10, power_line: 10, piste: 15}            # GRM
    # NOTE: power-line / waterway canopy cuts are OURS, off by default
  understory_clear: {trail_extra_m: 1, buildings_m: 2.5}

species:                          # one key = one Forest Generator prefab
  redwood:          {label: Coast redwood,   layer: tree,  prefab: null, spacing_radius_m: 2.5, edge_setback_m: 3.0, surface: pine_floor}
  tanoak:           {label: Tanoak,          layer: tree,  prefab: null, spacing_radius_m: 2.5, edge_setback_m: 2.0, surface: forest_floor}
  bay_laurel:       {label: California bay,   layer: tree,  prefab: null, spacing_radius_m: 3.0, edge_setback_m: 2.0, surface: forest_floor}
  coast_live_oak:   {label: Coast live oak,   layer: tree,  prefab: null, spacing_radius_m: 4.0, edge_setback_m: 2.0, surface: forest_floor}
  chamise:          {label: Chamise,          layer: shrub, prefab: null, spacing_radius_m: 0.8, edge_setback_m: 0.0, surface: grass}
  monterey_cypress: {label: Monterey cypress, layer: tree,  prefab: null, spacing_radius_m: 4.0, edge_setback_m: 2.0, surface: pine_floor}

biomes:                           # declaration order IS tie precedence
  redwood_canyon:
    kind: forest
    claims:     {calveg: [RDW]}
    candidates: {calveg: [MHC, DFR], osm: [forest]}
    when: "moisture > 0.55 and tpi_canyon < 0 and elev < 700"
    weight: 1.0
    density: {per_ha: [120, 260], canopy: {lo: 0.35, hi: 0.85}, gap_below: 0.20, min_gap_m2: 150}
    mix:
      - {species: redwood,    weight: 0.70}
      - {species: tanoak,     weight: 0.20}
      - {species: bay_laurel, weight: 0.10, when: "tpi_local < -2"}
    patch_m: 60
    halo: {outer_m: 25, factor: 0.5, species: tanoak}     # own small-tree species
  oak_woodland:
    kind: forest
    claims:     {calveg: [COW, BOW]}
    candidates: {calveg: [MHW, MHC], osm: [forest]}
    when: "slope_deg < 30 and elev > 100 and elev < 900 and moisture < 0.6"
    weight: 0.8
    density: {per_ha: [30, 100], canopy: {lo: 0.15, hi: 0.70}, gap_below: 0.10, min_gap_m2: 100}
    mix: [{species: coast_live_oak, weight: 1.0}]
    patch_m: 80
    halo: {outer_m: 25, factor: 0.5, species: coast_live_oak}
  chaparral:
    kind: scrub
    claims:     {calveg: [MCH, CRC]}
    candidates: {osm: [scrub, heath]}
    when: "insolation > 0.6 and slope_deg >= 20"
    weight: 0.8
    density: {per_ha: [800, 2500], canopy: {lo: 0.20, hi: 0.70}, gap_below: 0.10, min_gap_m2: 100}
    mix: [{species: chamise, weight: 1.0}]
    halo: {outer_m: 15, factor: 0.5, species: chamise}
  cypress_bluff:
    kind: forest
    claims:     {calveg: [CPC]}
    candidates: {osm: [forest]}
    when: "dist_coast_m < 300 and elev < 80 and tpi_local >= 0"
    weight: 0.6
    density: {per_ha: [10, 60], canopy: {lo: 0.20, hi: 0.70}, gap_below: 0.10, min_gap_m2: 100}
    mix: [{species: monterey_cypress, weight: 1.0}]
  # later: mixed_evergreen, coastal_scrub, riparian (kind: water_edge), grassland (kind: grass), bare (kind: rock)

fallback: {biome: grassland}
geometry: {min_part_m2: 25, sieve_m2: 100, min_edge_area_m2: 200}
output:
  unit: biome_stand           # default: one spline per (biome, zone, density_class); species mix lives in the FG prefab
  per_species_splines: false  # opt-in for single-species groves
  max_splines: 4000           # hard cap; report the count per forest_type
  splines: {min_area_m2: 200, simplify_m: 1.5, max_simplify_m: 5.0, max_points: 120}
  density_classes: [0.33, 0.66]
  masks: {dtype: float32, store: per_ha}   # store per_ha directly, not a normalized ratio
```

CWHR codes (`RDW`, `COW`, `BOW`, `MHW`, `MHC`, `DFR`, `MCH`, `CRC`, `CPC`, …) and
the CALVEG field names are from memory. **Verify both with `biome-brain inspect`
on the real file before relying on them.**

**Load-time validation** (`profile.py`): unknown key → error; mix weights not
~1 → normalize + warn; a CALVEG code in two `claims` → error. **Packing lint**
(GRM `DensityHelper.GetMaxDensity`) on `mix`, **`edge`, and `halo`**:
`cap_per_ha = 0.8 / Σ(w·π·r²) · 10⁴`; warn above the real jam limit
`0.55/Σ(...)·10⁴`. (redwood_canyon: Σ=20.5 m² → jam 268/ha; profile max 260, ok.)

---

## F. Terrain derivatives (`terrain.py`)

float32 on the grid; read DEM with `margin_m`, compute, crop. Use the raw DEM.

| Name | How |
|---|---|
| `elev` | DEM on grid (window read if CRS matches, else bilinear). Fill no-data. `dem_s = gaussian_filter(dem, smooth_m/cell)` feeds slope/aspect. |
| `slope_deg` | `dzdrow,dzdx = np.gradient(dem_s, cell)`; `degrees(arctan(hypot(dzdx,dzdrow)))` |
| `aspect_deg` | `degrees(arctan2(-dzdx, dzdrow)) % 360` (rows N→S). Unit test: plane rising east → 270. |
| `northness`,`eastness` | `cos/sin(aspect)`, 0 where `slope_deg < 2` (avoid wrap in rules) |
| `tpi_local`,`tpi_canyon` | `elev - uniform_filter(elev, 2r/cell+1)` at 50 m, 300 m. Negative = canyon. |
| `ocean`,`land` | `elev ≤ max_elev_m`‖no-data, `ndimage.label`, keep edge-touching parts > `min_area_m2`. Set `max_elev_m` from the coast histogram `inspect` prints (NAVD88 lidar near Monterey ≈ 0.9 m, not 0.5). |
| `dist_coast_m` | `distance_transform_edt(land)·cell`, computed on a **coarse grid over bbox + fog reach** (margin 300 m ≪ reach 6000 m); OSM coastline fallback if the window has no ocean. |
| `dist_stream_m` | rasterize OSM streams/rivers; EDT·cell. If OSM absent in Phase 1, derive drainage from `tpi_canyon` and weight the stream term 0 with a warning. |
| `insolation` | mean over sun list of `max(0, sin(alt)cos(slope)+cos(alt)sin(slope)cos(az−aspect))`, 0..1. No cast shadows v1. |
| `fog` | `clip((top_m−elev)/fade_m,0,1)·clip(1−dist_coast_m/reach_m,0,1)` |
| `moisture` | `w.fog·fog + w.canyon·clip(−tpi_canyon/40,0,1) + w.shade·(1−insolation) + w.stream·clip(1−dist_stream_m/100,0,1)` |

`conditions.py` parses `when:` with `ast`: raster names, numbers, comparisons,
`and/or/not`, `+ - * /` only; anything else errors by name.

---

## G. Imagery (`imagery.py`): new, GRM has none

1. Read NAIP red+NIR; resample to grid (`Resampling.average`).
2. `ndvi = (nir−red)/(nir+red+1e-6)`; exclude no-data first.
3. NAIP uncalibrated → rescale 2nd..98th land percentiles to 0..1. Print the
   flight date in `inspect`.
4. Shadow guard: `red+nir < 3rd pct` → NDVI unknown; use the CALVEG cover prior.
5. `canopy = uniform_filter(ndvi_norm > veg_threshold, 10 m)`.
6. `gaps = canopy < gap_below` inside tree/shrub biomes; drop gaps < `min_gap_m2`;
   skip small/narrow patches (GRM `IsSmallOrNarrow`).
7. A gap zeros density and cuts the spline; it **never** changes `biome_id`/`species_id`.
8. No imagery → canopy = CALVEG cover prior (else 0.6) × smooth noise.

**Better-than-GRM, deferred but designed in:** let imagery *flag* (not rename) a
CALVEG forest cell that shows no canopy as burn-scar/stale (Dolan 2020, Basin
2008) → suppress density there. Marked as a tie in §C.

---

## H. Density & patches (`density.py`, `patches.py`)

The Enfusion Forest Generator does the per-tree scatter. Biome Brain emits a
per-area field, not a dart engine.

1. **Per-area density:** `per_ha = lerp(min,max, clip((canopy−lo)/(hi−lo),0,1))`.
2. **Zones:** core ×1.0; halo ×`factor` (0.5); edge its own `per_ha` (raster-only v1).
3. **Setback** (GRM `FitRadius`): drop tree cells within `edge_setback_m` of a
   no-tree cell by EDT; tree-to-tree species borders stay in contact.
4. **Patches / clustering** (GRM seed map + 50 m window): jittered seeds at
   `patch_m`; each seed gets a species by mix weight; a seed whose `when:` is
   false **redraws from the passing set** (fixes GRM's `GetRandom` loop bug);
   label every cell by nearest seed (`distance_transform_edt(..., return_indices=True)`).
5. **Noise:** `gaussian_filter(rng.standard_normal, 50/cell)` → ±15%, one global
   seed (continuous across patches). Replaces FastNoiseLite.
6. **Per-species raster:** `density_<species> = per_ha where species_id matches`,
   stored as **per_ha** (not a ratio). Zero in gaps and `hard_clear`.
7. **Density classes:** quantize on `(per_ha−min)/(max−min)` (NOT per_ha/cap,
   which collapses everything to "medium"), sieve, polygonize.
8. **Seeds:** `SeedSequence([seed, zlib.crc32(key)])`. No `X+Y` seeds, no shared RNG.

---

## I. Reforger / Enfusion output (`export.py`, `reforger.py`)

Verified against the tubalainen generator source on 2026-12-02 (pin its commit in
a contract test).

**What the generator does today:**
- `webapp/services/enfusion_project_generator.py::_generate_vegetation_layer`
  takes `forest_features`: a **WGS84 GeoJSON FeatureCollection**. Caller:
  `map_generator.py` (~line 1540), `forest_features=osm_data.get("forests")`.
- Writes `vegetation.layer`, one closed `SplineShapeEntity` per Polygon **exterior
  ring**; **interior rings are dropped**.
- Rings simplified to ≤ 120 points (`MAX_SPLINE_POINTS_NATURAL`); parts < 100 m² dropped.
- `config/forests.py::KNOWN_FOREST_PREFABS` maps `forest_type` → `FG_*.et`; ships
  empty (then the user drags a prefab per spline).
- Local frame: SW origin, +X east, +Z north, 2 m cell. Surfaces are N×N 8-bit PNGs.

**Our export:**
1. Polygonize each (biome, zone, class) mask (`rasterio.features.shapes`); drop < `min_area_m2`.
2. **Grid-coherent simplify** with `shapely.coverage_simplify` (shapely ≥ 2.1) so
   neighbours don't open gaps/overlaps; tolerance 1.5×cell removes stair-steps.
3. **Split holes** (NDVI gaps): fill holes < `min_gap_m2` first, then one cut-line
   through each remaining hole. Without this the generator drops the gap.
4. **Point cap:** > 120 pts → raise tolerance to `max_simplify_m`, else split along
   the long bbox axis; repeat.
5. CCW rings; reproject to EPSG:4326, 7 decimals. **Also** emit `splines_local/`
   in grid metres (deferred) and consider exporting in local metres to remove the
   generator's reprojection entirely.

Feature props: `id, name, biome, forest_type (<biome>_<zone>_<class>), zone,
density_class, density_per_ha, prefab, source, area_m2`.

**Default output unit = one spline per biome stand type.** The species mix lives
inside the FG prefab. Confirm in Workbench that one prefab takes weighted tree
entries. Per-species Voronoi splines are opt-in. Cap total at `max_splines` and
report the count per `forest_type` (90 types × 10 species × classes would explode).

**Grid-alignment contract (Phase 1, not Phase 5):** Derive `area` from the
generator's map definition (SW origin, N cells, 2 m, CRS), not just the DEM. Add a
4-control-point test that lands on the same local X/Z in both tools within 1 cell.
State the pixel rule once (heightmap vertices = pixel-is-point, masks =
pixel-is-area, half-cell offset). Build `land` from the game sea level too, or
trees stand in game water.

**Generator fork patch (~30 lines, Phase 5):**

| # | Problem | Patch |
|---|---|---|
| 1 | No external forest input | if config path set, load `reforger/forests.geojson` instead of `osm_data["forests"]` (precedent: it already swaps in Lantmäteriet data) |
| 2 | `normalize_polygons` unions ALL forests → species merge | group by `forest_type`, normalize each group |
| 3 | `_forest_child` ignores preset `forest_type` | `ft = props.get("forest_type") or forest_type_from_osm(props)` |
| 4 | Prefab catalog hard-coded/empty | merge `forest_prefabs.json` into `KNOWN_FOREST_PREFABS` |
| 5 | `COUNTRY_CRS` has no US entry (equirect fallback) | add a CRS override, pass the profile CRS |

Runs/tests on macOS (Python in Docker). California FG prefabs don't exist yet, so
`prefab: null` and spline-only output is the valid Phase-5 end state.

---

## J. What we drop from GRM

Arma 3 writers (WRP/PBO/PAA, SatMap/IdMap, rvmat, TerrainBuilder CSV, P: drive);
the object path (dart throwing, `RadiusPlacedLayer`, `Composition`, transforms,
`ModelInfoLibrary`); DI/plumbing (adapters, visitor, Task/semaphore, progress
scopes, `ContextSerializer`, `HugeImage`); geometry internals (vendored Clipper,
integer scaling, `KeepOrientation`, parallel merge); elevation/satellite loaders
(SRTM/AW3D30, ocean-depth blend, road flattening, constraint solver, XYZ tiles);
the OSM ring-assembly interpreter; Studio GUI; `.grma3a`/`Library/*.json` asset
libraries; urban layers (buildings, fences, lamps, airports); weather/ice; and
GRM's known defects (`GetRandom` fallback loop, `X+Y` seeds, cached Overpass
errors). We reimplement those defects correctly.

---

## K. Phased build order

**Phase 0: setup & inspect.** Deps: `osmnx, pyproj, pyogrio, pillow` (+ existing
numpy/rasterio/geopandas/shapely/scipy/pyyaml). Write `cli.py inspect <path>`
(CRS, resolution, bounds, bands, NAIP date, vector fields+samples, **coast
histogram**). Copy the 4 Point Sur DEM tiles from the NAS; run `inspect`; set
`area.crs`/`bbox_wgs84`. Use a 2–3 km window at 1 m for tests.

**Phase 1: FIRST RUNNABLE MILESTONE: DEM-only banding.** `area, pipeline, rio,
terrain, conditions, profile(min), landcover(arbitration-only), zones(basic),
export(basic), cli run`. DEM + profile only; drainage from `tpi_canyon`, stream
term weight 0. Out: §F rasters, `biome_id.tif`, one spline per biome, hillshade
preview. **Accept:** runs a 2 km window < 2 min; aspect test passes; ocean empty;
canyons→redwood, sea-facing shoulders→chaparral on the preview; splines open in
QGIS over the DEM; 4-control-point alignment test within 1 cell.

**Phase 2: land-cover.** `osm, landcover(CALVEG/OSM), exclude`. CALVEG>OSM with
`lc_source`/`disagree`. **Accept:** a `claims` cell keeps its CALVEG biome under
any `when:`; roads cut canopy, trails don't; confusion table in `report.json`.

**Phase 3: imagery.** `imagery, density`. **Accept:** density follows NAIP
canopy; gaps become clearings; `species_id` identical with/without NAIP.

**Phase 4: zones, patches, spline hygiene.** `zones, patches, export(full)`.
**Accept:** no output polygon has a hole; no ring > 120 pts; zones never overlap;
two runs, one seed → identical files; spline count ≤ `max_splines`.

**Phase 5: Reforger handoff.** `reforger` + the fork patch. Read
`surface_mask_generator.py` first. **Accept:** the generator's own tests pass;
`vegetation.layer` has one spline group per `forest_type`.

**Phase 6: full Big Sur & tuning.** `cell_m: 2`; Geofabrik extract if Overpass is
slow; NLCD; `trees`/`tree_rows`; Poisson preview; tune against hillshade+NAIP.

---

## L. Tooling the task implies

Add `biome-brain diff runA runB`: changed-cell count per biome, area per
biome/source/zone, spline counts. Cache **only slow inputs** (DEM read, OSM fetch,
CALVEG clip, NAIP resample) with a sidecar hash of path+mtime+area. Recompute the
rest in memory. A blind per-stage cache returns stale rasters after a profile
edit, which is the main work loop.

---

## M. Licensing & attribution

**Resolve first.** GRM is stated MIT by its author (the user confirmed with
Julien; the only in-repo grant is `GameRealisticMap.Studio/.../AboutView.xaml`:
"Licensed under MIT license terms"). There is no root `LICENSE` file and GitHub
reports `license: null`; our own README currently says "unlicensed". Action:
1. Reimplement in Python; port logic/constants, **copy no source text** (this plan
   already does).
2. Do **not** copy `Builtin/*.grma3a` (Arma Public License) or `clipper.cs`
   (Boost). Use GRM density numbers only as starting values.
3. Ask Julien to add a root `LICENSE` file (one issue; the user sends it).
4. Then correct our README/ARCHITECTURE wording to match (MIT, with the above).

`NOTICE`:
```
Biome Brain ports design and algorithms from GameRealisticMap / ArmaRealMap
(https://github.com/jetelain/ArmaRealMap), Copyright (c) 2021-2023 Julien Etelain,
stated by its author as licensed under MIT license terms (GameRealisticMap Studio
About view, commit 2aef204). No GameRealisticMap source code is included.
```
Module header for ported-logic files (`landcover.py, osm.py, exclude.py,
zones.py, patches.py, density.py, profile.py, area.py`):
```python
# Logic ported from GameRealisticMap (https://github.com/jetelain/ArmaRealMap),
# (c) Julien Etelain, MIT. Reimplemented in Python; see NOTICE.
```
Data credits (README): © OpenStreetMap contributors (ODbL) on OSM-derived output;
CALVEG (USDA FS), NLCD (USGS), NAIP (USDA) public domain; tubalainen generator MIT.

---

## N. Provenance of this plan

- GRM read in full by 7 subsystem readers (Osm, Nature, Algorithms, Geometry,
  builder framework, biome configs, output/elevation/satellite).
- Synthesized on Claude Fable 5.2 (which additionally read the Reforger generator
  source and the license files directly), cross-checked against a Claude Opus run.
- Both runs independently converged on the spine (CALVEG>OSM>NLCD → DEM bands →
  NAIP density → builders catalog → drop Arma 3 output). Confidence is high.
- Corrected for a 13-point adversarial critique: single `biome_id` owner; halo
  never over CALVEG; polygon output + hole-splitting; grid-alignment contract in
  Phase 1; no-data/disagreement table; one arbitration mechanism; density-class
  math; packing lint on edge/halo; coverage_simplify; `diff` command; trimmed v1
  scope; corrected GRM attributions.

## O. Open items (need a decision or a real file)

1. GRM root `LICENSE` file (§M). User sends Julien one issue.
2. CALVEG field names / CWHR codes. Verify with `inspect`.
3. Does one FG prefab accept a weighted multi-species mix? Confirm in Workbench
   (decides §I output unit).
4. Generator surface-mask value convention (`surface_mask_generator.py`). Read in Phase 5.
5. Fork patch vs upstream PR to the generator. User's call.
6. California FG prefabs don't exist. Output is spline-only until Workbench (~2027).
