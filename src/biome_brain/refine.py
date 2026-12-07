"""Terrain re-classing after land cover: a profile's `refine:` rules.

Land cover (CALVEG) maps a vegetation type per polygon, tens of hectares at a
time; inside one the trees still follow the terrain. A rule moves the cells of
some biomes to another where its `when:` holds, e.g. Big Sur's hardwood-conifer
and oak polygons whose canyon floors and shady lower sides are redwood:

    refine:
      - to: redwood
        from: [montane_hardwood_conifer, coastal_oak_woodland]
        when: "tpi_canyon < -15 and northness > -0.2"
        min_m2: 2000

The mask is opened (no single-cell speckle) and patches under min_m2 are left
as they were, so the result is whole stands, not noise.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from .conditions import eval_when


def apply_refine(biome_id: np.ndarray, reg, biomes, rules, *, cell_m: float = 1.0):
    """Apply each rule in order. Returns (biome_id, {to_key: moved cells})."""
    if not rules:
        return biome_id, {}
    code = {b.key: b.code for b in biomes}
    out = biome_id.copy()
    moved = {}
    min_px_r = max(1, int(round(2.0 / cell_m)))      # 2 m opening
    for r in rules:
        src = np.isin(out, [code[k] for k in r.sources])
        m = eval_when(r.when_compiled, reg) & src
        m = ndimage.binary_opening(m, iterations=min_px_r) & src
        lab, n = ndimage.label(m)
        if n:
            sizes = np.bincount(lab.ravel())
            keep = sizes * cell_m * cell_m >= r.min_m2
            keep[0] = False
            m = keep[lab]
        out[m] = code[r.to]
        moved[r.to] = moved.get(r.to, 0) + int(m.sum())
    return out, moved
