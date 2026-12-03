"""Biome arbitration (Phase 1: terrain-only, residual).

Every land cell is a residual: its biome is the highest-weight biome whose `when:`
is true (ties broken by declaration order), else the fallback. Small arbitration
clusters are sieved into their neighbours. Ocean/nodata stays 0.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import numpy as np

from .conditions import eval_when


def resolve_biome_id(land, biomes, fallback_code, when_masks):
    """biome_id (uint8), arbitrated (bool). Weight-primary, declaration-order tie-break."""
    shape = land.shape
    biome_id = np.zeros(shape, np.uint8)
    best_w = np.full(shape, -np.inf, np.float32)
    for spec in biomes:                       # ascending declaration order
        elig = land & when_masks[spec.code]
        take = elig & (spec.weight > best_w)  # strict '>' keeps the earlier biome on a tie
        biome_id[take] = spec.code
        best_w[take] = spec.weight
    residual = land & (biome_id == 0)
    biome_id[residual] = fallback_code
    return biome_id, land.copy()


def sieve_biome_id(biome_id, arbitrated, sieve_m2, cell_m, connectivity=8):
    import rasterio.features
    size_px = max(1, int(round(sieve_m2 / (cell_m ** 2))))
    try:
        out = rasterio.features.sieve(biome_id, size=size_px, mask=arbitrated,
                                      connectivity=connectivity)
    except TypeError:
        # Older rasterio without the mask kw: sentinel ocean, sieve, restore.
        sent = biome_id.copy()
        sent[~arbitrated] = 255
        out = rasterio.features.sieve(sent, size=size_px, connectivity=connectivity)
        out[~arbitrated] = 0
        # A tiny land cluster whose largest neighbour is the 255 ocean region can be
        # rewritten to 255; restore those to their original biome so no land cell
        # carries the sentinel (keeps this path equivalent to the masked one).
        leaked = (out == 255) & arbitrated
        out[leaked] = biome_id[leaked]
    return out.astype(np.uint8)


def build_biome_id(reg, profile, cell_m):
    """Evaluate every biome when: over the raster registry, arbitrate, sieve."""
    land = reg["land"]
    when_masks = {}
    for spec in profile.biomes:
        if spec.when_compiled is None:
            when_masks[spec.code] = np.ones(land.shape, bool)
        else:
            when_masks[spec.code] = eval_when(spec.when_compiled, reg) & land
    biome_id, arbitrated = resolve_biome_id(land, profile.biomes,
                                            profile.fallback_code, when_masks)
    sieve_m2 = (profile.geometry or {}).get("sieve_m2", 100)
    biome_id = sieve_biome_id(biome_id, arbitrated, sieve_m2, cell_m)
    return biome_id
