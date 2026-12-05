# Prior art & positioning

*Survey date: 2026-12-03. A four-way parallel source scan produced it (whopops
cluster, GRM ecosystem, Enfusion Workbench baseline, broad GIS-to-foliage
landscape). Claims are cited to primary sources (repos, the BI Community wiki,
official Reforger docs) where the fetcher could reach them. Items marked ⚠ rest
on search-engine snippets and need a manual confirm.*

## The claim

Biome Brain does a specific combination. **That combination appears genuinely
novel.** It uses real species-level vegetation data (CALVEG/EVeg) as the primary
"what grows here" source. Terrain derivatives (slope/aspect/moisture/fog/insolation)
arbitrate. Satellite NDVI sets density. The output feeds Arma Reforger (Enfusion)
per-species density masks and per-species forest splines. No tool, in the Arma
world or an adjacent engine, does all three layers at species fidelity:

- Arma/Reforger tools stop at generic "forest vs. not" (one Forest Generator per
  polygon) or a 2-class deciduous/coniferous floor texture.
- Adjacent-engine tools use generic land-cover classes (NLCD) or synthetic
  climate layers (Houdini Biome Plant Scatter), not real species inventory.
- **No known consumer** feeds forest-inventory data (USFS CALVEG/EVeg, LANDFIRE
  EVT, FIA) into game or 3D-scene foliage. That input is Biome Brain's most
  distinctive choice.

Confidence: medium-high that no public tool matches the full stack; high that the
CALVEG/forest-inventory → game-foliage input is unused elsewhere. Caveats: repo
READMEs were read, not all source code; closed Discords/forums are not fully
searchable; one QGIS/arch-viz analog (DLA 2024, Rhino/Enscape) could not be read
in full.

## The landscape

| Tool | Engine | Input | Vegetation fidelity | License | Verdict |
|---|---|---|---|---|---|
| **Enfusion Workbench** (Forest/River/Road/Lake Generators) | Reforger | shapes drawn by hand | Forest Generator fills a polygon with a **species mix** (per-type cluster density); **no** land-cover→species classification. Placement is artist-driven | platform | **Rely on** |
| **ARTE** (QGIS plugin) | Reforger | DEM, OSM, imagery | **None**: heightmap, satmap, road/river carving, import params. Treats trees as satmap noise | MIT | **Absorb (terrain)** |
| **tubalainen** base-map generator | Reforger | DEM, OSM, Sentinel-2 | **Generic**: one spline per OSM forest polygon; 2-class deciduous/coniferous floor masks; full Workbench project + packaging | MIT | **Absorb (base pipeline)** |
| **WorldForge** (Arribas22) | Reforger (+Arma3 import) | Copernicus DEM, **ESA WorldCover**, OSM | Generic forests + whole-map *style* presets (not per-area) | MIT ⚠ (API NOASSERTION) | Gap |
| **Reforger Mapper** (benjibossk) | Reforger | Copernicus/IGN LiDAR, OSM | Generic, rule-based (slope ≤35°, production/riparian zones) | MIT | Gap |
| **giorbev Map Generator Pro** | Reforger | a finished Workbench heightmap | Terrain-derivative + **K-means on satmap** → material masks; single forest class, biome *presets*, no real veg data | MIT ⚠ (API NOASSERTION) | **Absorb (technique)** / watch |
| **GameRealisticMap / ArmaRealMap** (jetelain) | **Arma 3 only** (Reforger planned, unbuilt as of 2026-04) | OSM, SRTM, Sentinel-2 | Generic: all `forest`/`wood` → one "Forest" bag of probability-mixed models; optional hand-written elevation `Condition`; no data-driven species | **Unlicensed** (all rights reserved) | Ideas only (our blueprint) |
| **grad_meh / grad_aff** (gruppe-adler) | Arma 3 | existing .wrp maps | Exports objects, no species classification | MIT | Not relevant (reverse) |
| **whopops/reforger-map-tools** | n/a | finished Reforger world | Bakes in-engine trees onto a **web map**; reverse direction | none (repo **deleted**, 404) | Not relevant (reverse) |
| **EnfusionMapMaker** (nickludlam) | Reforger | finished world | Extracts map/location data for a web map | NOASSERTION | Not relevant (reverse) |

Closest *technique* analogs outside Arma: **DLA 2024** (Rhino/Enscape, NLCD class
→ asset, elevation/slope refine, canopy raster → density; same precedence shape,
generic classes) and **Houdini SideFX Labs Biome Plant Scatter** (per-species
viability from climate layers, synthetic input).

## The Enfusion Forest Generator: output contract we target

From the BI Community wiki (fetcher was 403-blocked; ⚠ confirm field names in a
browser before finalising the output schema):

- Input is a **Shape drawn with the Vector Tool**; the Forest Generator entity
  (`FG_`) must be a **direct child** of the shape (required since Reforger 1.0.0).
- Shape is treated as a **polyline**. A spline's curves are **ignored, only its
  points are used**. Emit **polylines, closed, ≥3 points**.
- Keep each generator **bounded** (a few hundred metres); one giant hull fills
  very slowly → emit **many chunked polygons**, not one map-spanning shape.
- **Species mix** = multiple entity types in one generator, each with its own
  **density in clusters-per-hectare** (`C DENS HA`, plus `Min CDENSHA`). A
  normalised per-prefab **Weight** field is confirmed for the *Prefab* Generator
  and Object Brush, **unconfirmed for the Forest Generator**. It mixes by
  per-type density, not (verified) a weight list.
- Surface/material masks drive **ground appearance and satmap albedo**, **not**
  foliage placement. Clearance from Road/River generators carves foliage out.

**Implication for Biome Brain's export:** emit chunked, closed polylines per
species (or per biome with a cluster config listing the species mix), each
carrying per-species cluster density, rather than one smooth spline per polygon.
(Refines PYTHON_PLAN §0 item 6.)

## What is ours (the gap nobody fills)

The **labeling/classification step**: deciding *which species/biome* goes where
from vegetation polygons + terrain derivatives + imagery, and producing the
Forest Generator's inputs **at scale** (per-species density masks + per-species
chunked polylines). Nothing in the Workbench, ARTE, tubalainen, WorldForge, or
GRM does this; it is manual everywhere today.

## Absorb map & licensing

"Absorb" means **vendor-with-attribution** (keep the upstream copyright + LICENSE,
add a NOTICE entry), or **reimplement the technique** (techniques/algorithms are
not copyrightable). Never copy unlicensed code.

| Source | License | How we absorb |
|---|---|---|
| tubalainen base-map generator | MIT | Base pipeline (terrain, masks, roads, water, **Enfusion packaging**). Vendor/port with attribution. |
| ARTE | MIT | Road/river DEM-flattening and Enfusion import params where better than tubalainen. Port with attribution. |
| giorbev Map Generator Pro | MIT ⚠ | **Reimplement** the K-means/terrain-derivative classification as a land-cover slot (technique, not code) until its license is confirmed. |
| GameRealisticMap | unlicensed | **Ideas/architecture only** (builders catalog). No code reuse. |

See `ROADMAP.md` for the phased plan to build the all-in-one tool on top of these.
