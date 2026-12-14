"""bundle-full helpers: whole-map rasters built in strips match the one-pass ones."""

from __future__ import annotations

import numpy as np

from biome_brain.bundle_full import slope_in_strips
from biome_brain.terrain import slope_aspect


def test_slope_in_strips_matches_the_whole_map_gradient():
    rng = np.random.default_rng(3)
    dem = np.cumsum(rng.normal(0, 1.5, (301, 257)), axis=0).astype("float32")
    dem += np.linspace(0, 80, 257, dtype="float32")[None, :]
    whole, _, _, _ = slope_aspect(dem, 1.0)
    for rows in (7, 64, 300, 1000):
        assert np.allclose(slope_in_strips(dem, 1.0, rows=rows), whole, atol=1e-4)


def test_slope_in_strips_smooths_like_build_terrain():
    from scipy.ndimage import gaussian_filter
    dem = (np.random.default_rng(3).random((200, 64)) * 10).astype("float32")
    land = np.ones(dem.shape, bool)
    land[:, :5] = False
    smoothed = gaussian_filter(dem, sigma=1.5, mode="nearest")
    dz_r, dz_c = np.gradient(smoothed, 2.0)
    whole = np.degrees(np.arctan(np.hypot(dz_c, dz_r))).astype("float32")
    whole[~land] = 0.0
    for rows in (7, 64, 500):
        got = slope_in_strips(dem, 2.0, rows=rows, smooth_m=3.0, land=land)
        assert np.allclose(got, whole, atol=1e-3)
