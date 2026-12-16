"""Grey rock or red soil: the satellite photo decides, on steep bare ground.

The Big Sur bluffs are two grounds. The faces over the sea are grey to
grey-brown rock; the rim above them, the gullies and the cut slopes of
Highway 1 are bare orange-red soil. Slope and NDVI cannot tell the two apart
(both are steep and bare), the photo can. Two numbers say it, both free of
brightness, so an exposure step between two flight lines changes nothing:

  redness  (R - G) / (R + G): how far from grey or green
  hue      (R - G) / (R - B): 0 yellow, 1 purple-red

Measured (NAIP at Bixby Bridge and Point Sur): red soil redness 0.065-0.083
and hue 0.41-0.49; grey cliff 0.02-0.034 and 0.22-0.37; golden summer grass
0.03-0.075 and 0.28-0.34. So dry grass is as red as the soil, but yellower:
the hue keeps it out.

Steep faces and shade. The photo is taken from above: a 60 degree face gets
half the pixels its surface needs and a wall none, and a north face lies in
shade, where the light is blue sky. So a cell counts by the cosine of its
slope, squared, and a shaded cell (SHADE_DARK of the land around it) not at
all; the mean over SMOOTH_M takes the colour of the rim, the foot and the
ledges beside it, then the mean over WIDE_M. A cell with no lit ground near
is unknown, and unknown ground keeps the paint it had.
"""
from __future__ import annotations

import numpy as np

SMOOTH_M = 3.0
WIDE_M = 8.0
LIT_SHARE = 0.15                  # this much lit, flat-enough ground in the near mean, else the wide one
SHADE_REACH_M = 15.0
SHADE_DARK = 0.65
SHADE_MIN = 55.0                  # mean RGB

SOIL_RED = 0.040
SOIL_HUE = 0.36
SOIL_LIGHT_MAX = 155.0            # mean RGB: the soil is 106-139, a pale sand cut 178
SOIL_SLOPE_DEG = 25.0
SOIL_NDVI_MAX = 0.12
# above a road (its cut slope) the ground is known to be dug: less is asked
CUT_REACH_M = 25.0
CUT_UP_M = 0.5
CUT_SLOPE_DEG = 18.0
CUT_NDVI_MAX = 0.20
CUT_RED = 0.030
CUT_HUE = 0.34

GREY_RED = 0.030
GREY_SLOPE_DEG = 32.0
GREY_JITTER_DEG = 3.0
GREY_NDVI_MAX = 0.12
GREY_COAST_M = 150.0
GREY_MIN_M2 = 100.0


def reach_m() -> float:
    """How far a cell's answer looks: the halo a strip needs."""
    return 4.0 * SHADE_REACH_M + 4.0


def bluff_colour(photo, slope, land, cell_m: float):
    """(redness, hue, brightness 0-255) of the ground on the grid, float32, NaN
    where the photo shows no lit ground near. `photo` the satellite map on the grid (uint8),
    `slope` in degrees, `land` the cells that are not sea."""
    from .grasscolor import _mean_over
    from scipy import ndimage as nd
    rgb = np.asarray(photo, "float32")
    lum = rgb.mean(-1)
    land = np.asarray(land, bool)
    around = _mean_over(lum, land, SHADE_REACH_M / cell_m)
    lit = land & ~(lum < SHADE_DARK * around) & (lum >= SHADE_MIN)
    w = np.where(lit, np.cos(np.radians(np.nan_to_num(slope))) ** 2, 0.0).astype("float32")
    sums = {}
    for m in (SMOOTH_M, WIDE_M):
        s = m / cell_m
        sums[m] = (nd.gaussian_filter(w, s), [nd.gaussian_filter(w * rgb[..., k], s) for k in range(3)])
    near = sums[SMOOTH_M][0] >= LIT_SHARE
    den = np.where(near, sums[SMOOTH_M][0], sums[WIDE_M][0])
    ok = den > 0.03
    r, g, b = (np.where(near, a, c) / np.where(ok, den, 1.0)
               for a, c in zip(sums[SMOOTH_M][1], sums[WIDE_M][1]))
    red = np.where(ok, (r - g) / np.maximum(r + g, 1.0), np.nan)
    hue = np.where(ok, (r - g) / np.maximum(r - b, 4.0), np.nan)
    return red.astype("float32"), hue.astype("float32"), np.where(ok, (r + g + b) / 3.0, np.nan).astype("float32")


def red_soil(photo, slope, ndvi8, land, cell_m: float, *, to_road=None, inner=slice(None)):
    """Steep bare ground the photo shows red, on the rows `inner` of a strip:
    SOIL_* anywhere, CUT_* within CUT_REACH_M of a road that lies below
    (`to_road`: metres to it on the inner rows, inf elsewhere). `ndvi8` is
    handoff/ndvi.png (0 = unknown): its mean over SMOOTH_M counts, and gaps of
    one cell close, else the pixel noise of the photo makes lace of a bank."""
    from .grasscolor import _mean_over
    from scipy import ndimage as nd
    red, hue, light = bluff_colour(photo, slope, land, cell_m)
    n = _mean_over((np.asarray(ndvi8, "float32") - 1.0) / 127.0 - 1.0, (ndvi8 > 0) & land, SMOOTH_M / 2 / cell_m)
    with np.errstate(invalid="ignore"):
        out = ((slope >= SOIL_SLOPE_DEG) & (n < SOIL_NDVI_MAX) & (red > SOIL_RED) & (hue > SOIL_HUE))
        cut = ((slope >= CUT_SLOPE_DEG) & (n < CUT_NDVI_MAX) & (red > CUT_RED) & (hue > CUT_HUE))
        out &= light < SOIL_LIGHT_MAX
        cut &= light < SOIL_LIGHT_MAX
    out[inner] |= cut[inner] & (to_road <= CUT_REACH_M) if to_road is not None else False
    return (out | nd.binary_closing(out, structure=np.ones((3, 3), bool)))[inner]


def drop_small(mask, min_cells: float):
    """`mask` less its patches under min_cells."""
    from scipy import ndimage as nd
    if min_cells <= 1 or not mask.any():
        return mask
    lab, _n = nd.label(mask, structure=np.ones((3, 3), bool))
    size = np.bincount(lab.ravel())
    size[0] = 0
    return (size >= min_cells)[lab]


def grey_bluff(photo, slope, ndvi, land, dist_coast, allowed, area):
    """Steep bare ground by the sea that the photo shows grey: rock, whatever
    the land cover drew there (`allowed`: the grass and scrub cells). The
    general rule asks 55 degrees of grass and of scrub; on the sea bluff that
    left green crumbs and soil patches on grey faces. Box by box, no full-grid
    floats."""
    from .enfusion import edge_noise
    out = np.zeros(area.shape, bool)
    if photo is None or ndvi is None or slope is None or dist_coast is None:
        return out
    cell = float(area.cell_m)
    with np.errstate(invalid="ignore"):
        cand = (land & allowed & (dist_coast <= GREY_COAST_M)
                & (slope >= GREY_SLOPE_DEG - GREY_JITTER_DEG) & (ndvi < GREY_NDVI_MAX))
    if not cand.any():
        return out
    for core, wide, inner in _tiles(cand, reach_m() / cell):
        red, _h, _l = bluff_colour(photo[wide], slope[wide], land[wide], cell)
        jit = edge_noise(area.transform, *core, scales_m=(12.0, 5.0), seed=61)
        with np.errstate(invalid="ignore"):
            out[core] = (cand[core] & (red[inner] < GREY_RED)
                         & (slope[core] + GREY_JITTER_DEG * jit >= GREY_SLOPE_DEG))
    return drop_small(out, GREY_MIN_M2 / (cell * cell))


def bundle_soil(bundle: str, area, dem, where):
    """The cells of `where` that the photo of a bundle shows as red soil
    (SOIL_*), read from the bundle's photo, NDVI and heights, not from the
    cut-bank paint: a build lays its rocks before it paints its edges, and
    `biome-brain objects` after, and both must give the same rocks."""
    import os
    from .enfusion import NDVI_PNG
    from .grasscolor import photo_grid
    from .groundedges import _png
    from .season import PHOTO
    out = np.zeros(area.shape, bool)
    if not where.any():
        return out
    photo = photo_grid(bundle, area, PHOTO)
    if photo is None:
        photo = photo_grid(bundle, area)
    nd8 = _png(os.path.join(bundle, "handoff", NDVI_PNG), area.shape)
    if photo is None or nd8 is None:
        return out
    cell = float(area.cell_m)
    for core, wide, inner in _tiles(where, reach_m() / cell):
        g = np.array(dem[wide], "float32")
        land = np.isfinite(g) & (g > 0.5)
        g[~np.isfinite(g)] = 0.0
        gy, gx = np.gradient(g, cell)
        hit = red_soil(photo[wide], np.degrees(np.arctan(np.hypot(gx, gy))), nd8[wide], land, cell)
        out[core] = hit[inner] & where[core]
    return out


def _tiles(where, pad: float, n: int = 1024):
    """(core, core and halo, core within that) slices of the tiles `where` touches."""
    p = int(np.ceil(pad))
    for r in range(0, where.shape[0], n):
        for c in range(0, where.shape[1], n):
            core = (slice(r, min(r + n, where.shape[0])), slice(c, min(c + n, where.shape[1])))
            if where[core].any():
                wide = tuple(slice(max(s.start - p, 0), min(s.stop + p, m)) for s, m in zip(core, where.shape))
                yield core, wide, tuple(slice(a.start - w.start, a.stop - w.start) for a, w in zip(core, wide))
