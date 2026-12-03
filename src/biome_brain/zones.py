"""Builders -> zone raster. 0 none, 1 core, 2 halo.

A builder reads a finished `biome_id` and marks planting zones. It does NOT
decide species.

- core (1): woody (forest/scrub) biome cells, minus the hard clears (roads,
  railways, lakes, building footprints cut the canopy).
- halo (2): an outward apron of width `halo_m` around the core, on land, not
  already core, not hard-cleared. The density builder's zone_factor thins the
  halo (x halo_factor), so vegetation feathers out at a forest edge instead of
  stopping at a hard line. halo_m = 0 disables it (Phase 1 behaviour: core only).

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import numpy as np


def _disk(radius: int) -> np.ndarray:
    """A boolean disk structuring element of the given pixel radius."""
    r = max(1, int(radius))
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return (x * x + y * y) <= r * r


def build_zone(biome_id, biomes, land, hard_clear=None, *,
               halo_m: float = 0.0, cell_m: float = 1.0):
    """zone: 0 none, 1 core, 2 halo. Core = woody biome cells minus hard clears;
    halo = an outward apron of width `halo_m` around the core."""
    zone = np.zeros_like(biome_id, dtype=np.uint8)
    woody = np.zeros(biome_id.shape, bool)
    for spec in biomes:
        if spec.kind in ("forest", "scrub"):
            woody |= (biome_id == spec.code)
    core = woody & land
    if hard_clear is not None:
        core = core & ~hard_clear
    zone[core] = 1

    if halo_m and halo_m > 0 and core.any():
        from scipy.ndimage import binary_dilation
        r = max(1, int(round(halo_m / cell_m)))
        dil = binary_dilation(core, structure=_disk(r))
        halo = dil & land & ~core
        if hard_clear is not None:
            halo = halo & ~hard_clear
        zone[halo] = 2
    return zone
