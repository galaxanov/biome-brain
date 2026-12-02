# Arma 4 Biome Engine

A data-driven vegetation tool for **Arma Reforger / Arma 4** (Enfusion) terrains.

Give it a DEM, optional vegetation polygons, and optional satellite imagery.
It decides what grows where and exports **per-species density masks** on the
heightmap grid. Those masks drive Enfusion procedural foliage (and feed common
terrain generators).

The engine is **map-agnostic**. All map-specific choices live in a **profile**
(a config file). Swap the profile to paint a desert, a taiga, or a coastline.
The flagship profile is **Big Sur, California** (redwood canyons, oak and grass
mid-slopes, chaparral shoulders over the sea, cypress bluffs).

> Status: early development. Mac-first (pure Python + GDAL). No Windows or game
> engine required to produce masks — only the final in-engine import needs
> Workbench.

## How it decides (precedence)

1. **Vegetation polygons decide WHAT** — species identity. Authoritative source
   where available (e.g. CALVEG/CDFW for California; NLCD as a generic fallback).
2. **Terrain derivatives REFINE and ARBITRATE** — elevation, slope, aspect,
   distance-to-water, a moisture/fog band, insolation. They set biome banding,
   smooth transitions, and fill where polygons are coarse or missing.
3. **Satellite imagery decides HOW MUCH** — NDVI, canopy density, gaps, health.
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

See `docs/ARCHITECTURE.md` for detail.

## Status / roadmap

- [ ] Terrain-derivative core (DEM → predictors)
- [ ] Land-cover slot (CALVEG / NLCD loaders)
- [ ] Imagery slot (NAIP NDVI / canopy density)
- [ ] Scoring step + mask export
- [ ] `profiles/big-sur.yaml` tuned against a hillshade
- [ ] Hero per-tree scatter (optional)

## Contributing

Issues and PRs welcome. This is a small two-person project to start — see the
open issues for where help is most useful.

## License

MIT. See [LICENSE](LICENSE).
