"""The closed roof of a redwood canyon, planted from the lidar.

The redwood generator keeps 5 m round its tall spruces and plants about 150
trees per hectare, which hide a third of the ground. The lidar shows 0.8 of it
hidden: one closed roof with few tops of its own. So a forest area of
enfusion.CROWN_FILL_TYPES gets a tree on every crown top of CROWN_FILL_MIN_M or
more, and between the tops one wherever the roof is that tall, as tall as the
roof there and CROWN_FILL_GAP of its height from the next (the tallest first).
bundle_trees.place_lidar_trees writes them to objects/trees.csv under the rules
of every other tree: none on a road, in water or on a building. The places lie
on a lattice of the raster, so a window and the whole map find the same ones.
No count is capped.
"""
from __future__ import annotations

import numpy as np

STEP_M = 2.0


def short_blocks(blocks: list, short: list) -> list:
    """The blocks to fill: of CROWN_FILL_TYPES, where the generator falls short
    of the lidar's cover (a map thinned by its tree total has none)."""
    from .enfusion import CROWN_FILL_TYPES
    return [i for i, b in enumerate(blocks) if b["type"] in CROWN_FILL_TYPES and short[i] >= 1]


def tops_of(blocks: list, which: list, x, z, height, crown_of) -> np.ndarray:
    """crown_of (the block each crown top plants a tree for, -1 for none) with
    every top of CROWN_FILL_MIN_M or more in a block of `which`."""
    import shapely
    from .enfusion import CROWN_FILL_MIN_M
    out = np.array(crown_of)
    tall = np.flatnonzero(np.asarray(height) >= CROWN_FILL_MIN_M)
    if not len(tall):
        return out
    tree = shapely.STRtree(shapely.points(np.asarray(x)[tall], np.asarray(z)[tall]))
    for b in which:
        out[tall[tree.query(blocks[b]["local"], "contains")]] = b
    return out


def fill(chm_path: str, bounds, blocks: list, which: list, x, z, height) -> tuple:
    """(x, z, height m, block) of the trees between the crown tops (x, z, height)
    in the blocks of `which`."""
    import rasterio
    import shapely
    from rasterio.windows import Window
    from scipy import ndimage
    from scipy.spatial import cKDTree
    from .cypress import thin
    from .enfusion import CROWN_FILL_GAP, CROWN_FILL_GAP_MIN_M, CROWN_FILL_MIN_M
    from .lidar import CHM_NODATA, CHM_STEP_M
    from .lushcanyon import CANOPY_CAP_M
    left, bottom = bounds[:2]
    x, z, height = (np.asarray(v, "float64") for v in (x, z, height))
    tops = np.c_[x, z][height >= CROWN_FILL_MIN_M]
    near = cKDTree(tops) if len(tops) else None
    out = [np.zeros((0, 4))]
    with rasterio.open(chm_path) as ds:
        every = max(1, int(round(STEP_M / abs(ds.transform.a))))
        for b in which:
            poly = blocks[b]["local"]
            x0, z0, x1, z1 = poly.bounds
            c0, r0 = (int(v) - 2 for v in np.floor(~ds.transform * (left + x0, bottom + z1)))
            c1, r1 = (int(v) + 2 for v in np.ceil(~ds.transform * (left + x1, bottom + z0)))
            g = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0), boundless=True, fill_value=CHM_NODATA)
            g = np.where(g == CHM_NODATA, 0, g).astype("float32") * CHM_STEP_M
            g[g >= CANOPY_CAP_M] = 0.0
            g = ndimage.median_filter(g, 3)                 # no wires, no single returns
            rr, cc = np.nonzero(g >= CROWN_FILL_MIN_M)
            on = ((rr + r0) % every == 0) & ((cc + c0) % every == 0)
            rr, cc = rr[on], cc[on]
            e, n = ds.transform * (cc + c0 + 0.5, rr + r0 + 0.5)
            p = np.c_[np.asarray(e) - left, np.asarray(n) - bottom, g[rr, cc]].reshape(-1, 3)
            p = p[shapely.contains(poly, shapely.points(p[:, 0], p[:, 1]))]
            if near is not None and len(p):                 # the tops stand where they are
                p = p[near.query(p[:, :2])[0] >= np.maximum(CROWN_FILL_GAP_MIN_M, CROWN_FILL_GAP * p[:, 2])]
            p = p[thin(p[:, 0], p[:, 1], p[:, 2], CROWN_FILL_GAP, CROWN_FILL_GAP_MIN_M)]
            out.append(np.c_[p, np.full(len(p), b)])
    got = np.concatenate(out)
    return got[:, 0], got[:, 1], got[:, 2], got[:, 3].astype(int)
