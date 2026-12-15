"""The grass at the player's feet takes the satellite photo's own colour.

The satellite map the game shows (`satellite_map.png`) is the truth for green
against gold. Far off the terrain shows that photo; close by it shows a grass
material. So the material of a grass cell is the one whose own colour lies
nearer the photo's colour there. No season idea is in it.

Green against gold is one number, the green index (G - R) / (G + R): under 0
straw, over 0 green. Brightness is left out of it, so an exposure step between
two flight lines changes nothing.

Measured on the 20 km Point Sur map (1,820 ha of grass, photo of May, June and
October 2024 and July 2025): index -0.056, -0.020 and 0.090 at the 5th, 50th
and 95th percentile. Two materials leave 4.7 of 255 levels between a
material's own colour and the photo (95th percentile 7.5), three leave 4.1,
and the materials take 60% of their colour from the photo anyway: so there is
no in-between material, and ground near the limit is clumps of both.
"""
from __future__ import annotations

import os

import numpy as np

# The mean colour of the photo's grass on each side of the limit, as R, G, B
# over their mean. Each grass material's own tint (Color x texture,
# MiddleColor x middle texture, blade Color x blade texture) is set to its one
# (tests/test_grasscolor.py holds the .emat files to it).
GOLD_CHROMA = (1.098, 1.045, 0.858)
GREEN_CHROMA = (1.000, 1.154, 0.846)
BARE_CHROMA = (1.105, 1.033, 0.862)
ROCKY_CHROMA = (1.103, 1.033, 0.864)
MIXED_CHROMA = (1.076, 1.068, 0.856)       # all the grass: the verge


def green_index(rgb):
    """(G - R) / (G + R) of an (..., 3) array; 0 where both are 0."""
    r, g = np.asarray(rgb[..., 0], "float32"), np.asarray(rgb[..., 1], "float32")
    s = r + g
    return np.divide(g - r, s, out=np.zeros(s.shape, "float32"), where=s > 0)


# A cell is green where the photo's index is over the midpoint of the two
# materials' own colours.
GREEN_INDEX_MIN = 0.022
# World-fixed noise on that limit: green and gold interlock in clumps. Between
# about 0.00 and 0.04 the ground is a mixture, the in-between colour.
INDEX_EDGE_NOISE = 0.02
INDEX_SMOOTH_M = 3.0
# Shade is not green grass: a cell this much darker than the grass around it
# (Gaussian SHADE_REACH_M) is left out of the mean and takes the colour of the
# lit grass beside it. 2% of Point Sur's grass; shaded dry ground (NDVI under
# 0.1) reads +0.057 there, the same ground in the sun -0.03.
SHADE_REACH_M = 15.0
SHADE_DARK = 0.65
# With no lit grass near (a wide shadow) the NDVI gives the index: the line
# through all the map's grass, r 0.55.
INDEX_OF_NDVI = (-0.027, 0.265)


def photo_grid(bundle: str, area, name: str = "satellite_map.png"):
    """A bundle's satellite map as the mean colour of each terrain cell
    (uint8, rows x cols x 3), or None without the file."""
    from PIL import Image
    from . import rio
    path = os.path.join(bundle, name)
    if not os.path.exists(path):
        return None
    with rio.open_png(path) as im:
        im = im.convert("RGB")
        if im.size != (area.cols, area.rows):
            im = im.resize((area.cols, area.rows), Image.BOX)
        return np.asarray(im)


def _mean_over(values, where, sigma):
    """Gaussian mean over the cells of `where` only; NaN with none near."""
    from scipy import ndimage
    w = where.astype("float32")
    den = ndimage.gaussian_filter(w, sigma)
    num = ndimage.gaussian_filter(np.where(where, values, 0).astype("float32"), sigma)
    return np.divide(num, den, out=np.full(den.shape, np.nan, "float32"), where=den > 0.05)


def index_reach(cell_m: float) -> int:
    """Cells of padding photo_index needs round a strip."""
    return int(np.ceil(4 * (SHADE_REACH_M + INDEX_SMOOTH_M) / cell_m)) + 4


def photo_index(photo, grass, cell_m: float, ndvi=None):
    """The photo's green index on the grass cells, smoothed over
    INDEX_SMOOTH_M of grass only (a tree or a road beside it has no say),
    shade left out (constants above). NaN where nothing is known."""
    grass = np.asarray(grass, bool)
    lum = np.asarray(photo, "float32").mean(-1)
    around = _mean_over(lum, grass, SHADE_REACH_M / cell_m)
    lit = grass & ~(lum < SHADE_DARK * around)
    sigma = INDEX_SMOOTH_M / cell_m
    out = _mean_over(green_index(photo), lit, sigma)
    if ndvi is not None:
        nd = np.asarray(ndvi, "float32")
        n = _mean_over(np.nan_to_num(nd), grass & np.isfinite(nd), sigma)
        a, b = INDEX_OF_NDVI
        out = np.where(np.isfinite(out), out, a + b * n)
    return np.where(grass, out, np.nan).astype("float32")
