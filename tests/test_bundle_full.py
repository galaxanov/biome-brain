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


def _full_profile():
    import copy
    import os
    from biome_brain.profile import load_profile
    p = load_profile(os.path.join(os.path.dirname(__file__), "..", "profiles", "point-sur-20k.yaml"))
    p.raw = copy.deepcopy(p.raw)
    return p


def test_masks_made_from_other_settings_or_code_are_named(tmp_path, monkeypatch):
    from biome_brain import fullrecord
    p = _full_profile()
    d = str(tmp_path)
    why, doubts = fullrecord.check(d, p)                  # masks from before the record
    assert why is None and "nothing says" in doubts[0]
    fullrecord.write(d, p, tiles=9, of=9, finished=False)
    assert "did not finish" in fullrecord.check(d, p)[0]
    fullrecord.write(d, p, tiles=9, of=9, finished=True)
    assert fullrecord.check(d, p) == (None, [])
    # what the masks never read raises no doubt; what they do read is named
    p.raw["sources"]["imagery"]["satmap_file"] = "other.tif"
    p.raw["output"]["scattered_trees"] = 5
    assert fullrecord.check(d, p) == (None, [])
    p.raw["sources"]["imagery"]["open_ndvi_max"] = 0.2
    p.raw["biomes"] = dict(reversed(list(p.raw["biomes"].items())))     # order = priority
    assert fullrecord.check(d, p)[1] == ["the profile changed since: sources, biomes"]
    p = _full_profile()
    monkeypatch.setattr(fullrecord, "_code", lambda: "other")
    assert "code" in fullrecord.check(d, p)[1][0]
    fullrecord.write(d, p, tiles=2, of=9, finished=True)
    assert "only 2 of 9 tiles" in fullrecord.check(d, p)[1][0]


def test_bundle_full_refuses_the_masks_of_a_run_that_was_cut_short(tmp_path, capsys):
    from biome_brain import fullrecord
    from biome_brain.bundle_full import bundle_full
    p = _full_profile()
    full = tmp_path / f"{p.name}_full"
    full.mkdir()
    for f in ("biome_id.tif", "density_class.tif", "zone.tif", "heightmap.tif",
              "biome_forests.geojson"):
        (full / f).write_text("")
    fullrecord.write(str(full), p, tiles=9, of=9, finished=False)
    assert bundle_full(p, out_root=str(tmp_path)) == 1
    assert "did not finish" in capsys.readouterr().out
