"""Phase 3a: planting density from the CALVEG canopy prior.

Density here is a *relative* 0..1 factor per cell, not an absolute stem count.
Absolute stems/ha is deferred to the Enfusion import, where the object budget
lives. The factor is::

    factor = canopy_factor * zone_factor * edge_factor

- canopy_factor: CALVEG TOTAL_TREE_CFA (0..1) where present. Where absent
  (non-tree CWHR types, or a polygon with no cover value) a per-kind default,
  so grass/scrub plant at their own base rate instead of reading as bare.
- zone_factor: core 1.0, halo `halo_factor` (0.5). Halo rings arrive in Phase 4;
  until then every planted cell is core, so this is 1.0.
- edge_factor: density ramps from 0 up to 1 across `setback_m` inward from a
  hard-clear edge (road / building) or the land/ocean edge, so canopy does not
  butt up against a cleared road or the waterline.

The factor is quantized into classes (1 sparse, 2 medium, 3 dense) by fixed
breaks; splines are then cut per (biome, class) for the Reforger handoff.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Per-kind canopy_factor used where the CALVEG cover value is missing (NaN).
# Woody biomes read as moderately stocked; ground/edge kinds plant full so a
# missing tree-cover number never thins a shrubland or grassland to nothing.
DEFAULT_KIND_CANOPY = {
    "forest": 0.6,
    "scrub": 1.0,
    "grass": 1.0,
    "water_edge": 0.8,
    "rock": 0.3,
}
DEFAULT_CLASS_BREAKS = (0.33, 0.66)   # factor < .33 -> 1, < .66 -> 2, else 3
DEFAULT_SETBACK_M = 15.0
DEFAULT_HALO_FACTOR = 0.5


@dataclass(frozen=True)
class DensityParams:
    class_breaks: tuple = DEFAULT_CLASS_BREAKS
    setback_m: float = DEFAULT_SETBACK_M
    halo_factor: float = DEFAULT_HALO_FACTOR
    kind_canopy: dict = field(default_factory=lambda: dict(DEFAULT_KIND_CANOPY))

    @classmethod
    def from_profile(cls, profile) -> "DensityParams":
        d = (profile.geometry or {}).get("density", {}) or {}
        kc = dict(DEFAULT_KIND_CANOPY)
        kc.update(d.get("kind_canopy", {}) or {})
        breaks = tuple(d.get("class_breaks", DEFAULT_CLASS_BREAKS))
        if len(breaks) != 2 or not (0 < breaks[0] < breaks[1] < 1):
            raise ValueError(f"density.class_breaks must be two rising values in (0,1): {breaks}")
        return cls(class_breaks=breaks,
                   setback_m=float(d.get("setback_m", DEFAULT_SETBACK_M)),
                   halo_factor=float(d.get("halo_factor", DEFAULT_HALO_FACTOR)),
                   kind_canopy=kc)


def canopy_factor(reg, profile, biome_id) -> np.ndarray:
    """0..1 canopy factor per cell. CALVEG cover where known; a per-kind default
    where the cover value is NaN; 0 where no biome or off land."""
    params = DensityParams.from_profile(profile)
    land = reg["land"]
    shape = land.shape
    cf = reg.get("calveg_canopy")
    cf = np.full(shape, np.nan, "float32") if cf is None else cf.astype("float32").copy()

    kind_by_code = {b.code: b.kind for b in profile.biomes}
    nan = np.isnan(cf)
    for code, kind in kind_by_code.items():
        fill = params.kind_canopy.get(kind, 0.6)
        sel = nan & (biome_id == code)
        cf[sel] = fill
    cf = np.nan_to_num(cf, nan=0.0)          # any leftover NaN (biome 0) -> 0
    cf[biome_id == 0] = 0.0
    cf[~land] = 0.0
    return np.clip(cf, 0.0, 1.0).astype("float32")


def edge_factor(reg, biome_id, cell_m, setback_m) -> np.ndarray:
    """Ramp 0..1 over `setback_m` inward from a hard clear or the ocean edge.

    0 at the edge (nothing planted hard against a road or waterline), 1 once a
    cell is at least `setback_m` from any such edge."""
    from scipy.ndimage import distance_transform_edt
    land = reg["land"]
    hard = reg.get("hard_clear")
    background = ~land
    if hard is not None:
        background = background | hard
    if not background.any():
        # No real edge anywhere (fully inland tile, no roads/buildings): every
        # cell is infinitely far from a clear. distance_transform_edt on an
        # all-foreground array fabricates distances from the raster corner, so
        # short-circuit to full density instead.
        ef = np.ones(land.shape, "float32")
    elif setback_m <= 0:
        ef = (~background).astype("float32")
    else:
        dist = distance_transform_edt(~background) * cell_m
        ef = np.clip(dist / setback_m, 0.0, 1.0).astype("float32")
    ef[biome_id == 0] = 0.0
    ef[~land] = 0.0
    return ef


def zone_factor(reg, biome_id, zone, halo_factor) -> np.ndarray:
    """1.0 on core, `halo_factor` on halo (zone==2), 0 off biome/land.

    Phase 1/3a zone is core-only (0/1), so this is 1.0 on every planted cell.
    A planted biome cell that the zone builder did not mark (e.g. a grass biome,
    which is not woody core) still plants at full rate."""
    land = reg["land"]
    zf = np.ones(land.shape, "float32")
    if zone is not None:
        zf[zone == 2] = halo_factor
    zf[biome_id == 0] = 0.0
    zf[~land] = 0.0
    return zf


def classify(density: np.ndarray, biome_id, breaks) -> np.ndarray:
    """Quantize a 0..1 density factor into classes 1/2/3; 0 where no biome.

    A planted cell is always at least class 1 (sparse) so a positive-biome cell
    never vanishes from the handoff just because its factor rounds low."""
    lo, hi = breaks
    cls = np.ones(density.shape, "uint8")      # planted default = sparse
    cls[density >= lo] = 2
    cls[density >= hi] = 3
    cls[biome_id == 0] = 0
    return cls


def build_density(reg, profile, biome_id, zone, cell_m, ndvi=None,
                  *, ndvi_weight=0.4, veg_ndvi_min=0.15, gap_factor=0.0):
    """Compute the density factor + class grids. Writes `density` and
    `density_class` into `reg` and returns (density float32, density_class uint8).

    If `ndvi` (Phase 3b NAIP) is given, it refines the canopy factor and carves
    bare gaps inside vegetated biomes; `reg['ndvi_gap']` marks the carved cells."""
    from .imagery import refine_canopy, carve_gaps
    params = DensityParams.from_profile(profile)
    cf = canopy_factor(reg, profile, biome_id)
    cf = refine_canopy(cf, ndvi, weight=ndvi_weight)   # no-op when ndvi is None
    ef = edge_factor(reg, biome_id, cell_m, params.setback_m)
    zf = zone_factor(reg, biome_id, zone, params.halo_factor)
    density = (cf * zf * ef).astype("float32")
    density, gap = carve_gaps(density, ndvi, biome_id,
                              veg_ndvi_min=veg_ndvi_min, gap_factor=gap_factor)
    density[biome_id == 0] = 0.0
    density[~reg["land"]] = 0.0
    density_class = classify(density, biome_id, params.class_breaks)
    reg["density"] = density
    reg["density_class"] = density_class
    if ndvi is not None:
        reg["ndvi_gap"] = gap
    return density, density_class
