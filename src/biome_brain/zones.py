"""Builders -> zone raster. Phase 1: core only (0 none, 1 core).

A builder reads a finished `biome_id` and marks planting zones. It does NOT decide
species. Edge/halo rings are deferred to Phase 4.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import numpy as np


def build_zone(biome_id, biomes, land, hard_clear=None):
    """zone: 0 none, 1 core. Core = forest/scrub biome cells minus `hard_clear`
    (roads, railways, lakes, building footprints cut the canopy)."""
    zone = np.zeros_like(biome_id, dtype=np.uint8)
    for spec in biomes:
        if spec.kind in ("forest", "scrub"):
            zone[(biome_id == spec.code) & land] = 1   # 1 = core
    if hard_clear is not None:
        zone[hard_clear] = 0                            # a road/building cuts the canopy
    return zone
