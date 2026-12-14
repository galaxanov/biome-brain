# Reforger / Enfusion handoff

Biome Brain feeds the tubalainen map generator
(`arma_reforger_base_map_generator_ng`). Its own Enfusion text is limited to
spline layers (`roads.layer`, `rivers.layer`); the Biome Brain Workbench
plugin (`enfusion/tools/Build-EnfusionMap.ps1`) builds the world from the
bundle. Each run writes a `handoff/` directory under the output.

```
out/<profile>/handoff/
  biome_forests.geojson     forests GeoJSON (WGS84), drop-in for the generator
  surface_grass.png         8-bit grayscale surface masks (0=absent, 255=full)
  surface_forest_floor.png
  surface_pine_floor.png
  surface_rock.png
  surface_sand.png
  surface_preview.png       combined grayscale preview
  enfusion_mapping.json     biome -> forest_type -> FG_*.et  and  biome -> surface
  handoff_report.json       counts + notes
```

## 1. Vegetation: `biome_forests.geojson`

One closed polygon per `(woody biome, density class)`. Only biomes with a
forest type appear (grass / crop / wetland produce a surface mask, no spline).

Each feature's properties are what the generator's `forest_type_from_osm()`
reads, plus Biome Brain enrichment:

| property | meaning |
|---|---|
| `leaf_type` | `needleleaved` / `broadleaved` / `mixed`. The generator maps this to coniferous / deciduous / mixed |
| `type` | `forest` or `scrub`. The generator maps `scrub` to the scrub forest type |
| `forest_type` | our resolved type (coniferous / deciduous / mixed / redwood / riparian / scrub). `redwood` and `riparian` are tree forests for the Workbench plugin (tall spruce; alder and crack willow); their `leaf_type` stays needleleaved / broadleaved for OSM-style readers |
| `biome` | the Biome Brain biome key (e.g. `redwood`) |
| `cwhr` | the CALVEG CWHR code (e.g. `RDW`) |
| `density_class` | 1 sparse / 2 medium / 3 dense (from the canopy + NDVI prior) |

**Use it:** pass this file to the generator as its `forest_features`
(in place of OSM woodland). It emits one `SplineShapeEntity` per polygon in
`*_vegetation.layer`. Because polygons are pre-split by `density_class`, you can
later assign denser `FG_*` prefabs to class-3 polygons.

## 2. Forest Generator prefabs: YOUR step

`enfusion_mapping.json` lists each forest type with an **empty** `fg_prefab`.
Fill these with confirmed `FG_*.et` paths from your own Reforger install
(Resource Browser → search `FG_Forest`), exactly like
`config/forests.py::KNOWN_FOREST_PREFABS` in the generator. Until you fill them, the
generator emits spline-only vegetation (valid: drag a Forest Generator on by
hand). Prefab paths are install-specific. Biome Brain never fabricates them.

## 3. Surface masks

8-bit grayscale `L` PNGs, one per surface class present, aligned to the biome
grid. Import them as Enfusion surface layers. The grayscale value per class follows the
generator's surface vocabulary (grass 100, forest_floor 80, pine_floor 70,
rock 200, sand 220, …) in `surface_preview.png`. The per-class masks are 0/255.

**Dimension caveat:** the final export surface masks must be `N x N` on the
square export terrain (`N` = heightmap faces). The per-window masks here are a
format demo on the 8×4 km test window.

## Mapping (default)

`src/biome_brain/enfusion.py` holds the default biome → forest_type and
biome → surface tables. Edit them there (or we can move them into the profile) to
retune which CWHR types feather as conifer vs broadleaf, or which ground surface
each biome paints.
