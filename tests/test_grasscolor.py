"""The grass paint follows the satellite photo (grasscolor.py): the photo's own
colour decides green against gold, the NDVI only tells bare soil and fills in
shade, and each material's own tint is the photo's mean colour of its class."""

from __future__ import annotations

import inspect
import os
import re

import numpy as np
import pytest

pytest.importorskip("rasterio")

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import grasscolor as G                    # noqa: E402

from test_ground_surfaces import _BIOMES, _area            # noqa: E402

MATS = os.path.join(os.path.dirname(__file__), "..", "enfusion", "addon", "Terrains", "BiomeBrain")
GOLD, GREEN = (150, 143, 118), (110, 127, 93)              # index -0.024, +0.072


def _photo(n, rgb=GOLD):
    return np.broadcast_to(np.array(rgb, "uint8"), (n, n, 3)).copy()


def _scene(n=120, biome=None):
    code = next(b.code for b in _BIOMES if E.surface_for(b) == "dry_grass") if biome is None else biome
    bid = np.full((n, n), code, "uint8")
    return bid, {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32")}


def _share(masks, name):
    return float((masks[name] > 0).mean()) if name in masks else 0.0


def test_the_photo_decides_green_against_gold_not_the_ndvi():
    n = 120
    bid, reg = _scene(n)
    photo = _photo(n)
    photo[:, n // 2:] = GREEN
    # the NDVI says the opposite everywhere
    ndvi = np.full((n, n), 0.40, "float32")
    ndvi[:, n // 2:] = 0.05
    m = E.build_surface_masks(bid, reg, _area(n=n), _BIOMES, ndvi=ndvi, photo=photo)
    left, right = np.s_[:, :n // 2 - 6], np.s_[:, n // 2 + 6:]
    assert (m["dry_grass"][left] > 0).all() and (m["dry_grass_green"][right] > 0).all()
    # without a photo the NDVI still does
    m = E.build_surface_masks(bid, reg, _area(n=n), _BIOMES, ndvi=ndvi)
    assert (m["dry_grass_green"][left] > 0).all()
    # and the photo needs no NDVI
    m = E.build_surface_masks(bid, reg, _area(n=n), _BIOMES, photo=photo)
    assert (m["dry_grass_green"][right] > 0).all() and "dry_grass_bare" not in m


def test_brightness_and_exposure_do_not_matter():
    n = 80
    d = np.ones((n, n), bool)
    for k in (0.6, 1.0, 1.4):
        rgb = np.clip(np.array(GREEN) * k, 0, 255)
        assert E.grass_mottling(d, None, 2.0, photo=_photo(n, rgb))[0].all()
        rgb = np.clip(np.array(GOLD) * k, 0, 255)
        assert not E.grass_mottling(d, None, 2.0, photo=_photo(n, rgb))[0].any()


def test_bare_ground_is_low_ndvi_that_the_photo_does_not_show_green():
    n = 120
    d = np.ones((n, n), bool)
    ndvi = np.full((n, n), -0.10, "float32")
    green, bare = E.grass_mottling(d, ndvi, 2.0, photo=_photo(n))
    assert bare.all() and not green.any()
    green, bare = E.grass_mottling(d, ndvi, 2.0, photo=_photo(n, GREEN))
    assert green.all() and not bare.any()


def test_shade_is_not_painted_as_green_grass():
    n = 160
    d = np.ones((n, n), bool)
    photo = _photo(n)
    shade = np.zeros((n, n), bool)
    shade[40:120, 78:82] = True                   # a tree's shadow, 8 m wide: dark and bluish green
    photo[shade] = (40, 52, 42)
    ndvi = np.full((n, n), 0.08, "float32")
    green, _ = E.grass_mottling(d, ndvi, 2.0, photo=photo)
    assert not green.any()
    # a wide shadow: the NDVI answers for it, dry and green alike
    photo[30:130, 30:130] = (40, 52, 42)
    idx = G.photo_index(photo, d, 2.0, ndvi)
    far = np.s_[75:85, 75:85]
    assert np.isfinite(idx).all()
    a, b = G.INDEX_OF_NDVI
    dark = (np.asarray(photo, "float32").mean(-1) < 60)
    d2 = dark | (np.add.outer(np.arange(n), np.arange(n)) < 0)
    lone = G.photo_index(photo, d2, 2.0, ndvi)      # shade with no lit grass at all is read as it is
    assert np.isfinite(lone[far]).all() and a + b * 0.08 < G.GREEN_INDEX_MIN < a + b * 0.40


def test_trees_and_roads_beside_the_grass_have_no_say():
    n = 100
    d = np.ones((n, n), bool)
    d[:, 48:52] = False
    photo = _photo(n)
    photo[:, 48:52] = (30, 70, 30)
    assert not E.grass_mottling(d, None, 2.0, photo=photo)[0].any()


def test_green_and_gold_interlock_and_the_middle_is_a_mixture():
    n = 300
    d = np.ones((n, n), bool)
    t = _area(n=n).transform
    def green(idx):
        s = 250.0
        rgb = np.zeros((n, n, 3), "float32")
        rgb[..., 0], rgb[..., 1], rgb[..., 2] = s * (1 - idx) / 2, s * (1 + idx) / 2, 100
        return E.grass_mottling(d, None, 2.0, transform=t, photo=rgb)[0].mean()
    assert green(-0.03) == 0 and green(0.08) == 1
    assert 0.3 < green(G.GREEN_INDEX_MIN) < 0.7
    assert 0 < green(0.012) < 0.4 and 0.6 < green(0.032) < 1


def test_strips_do_not_show():
    n = 150
    rng = np.random.default_rng(2)
    from scipy import ndimage
    photo = _photo(n).astype("float32")
    wob = ndimage.gaussian_filter(rng.normal(size=(n, n)), 4)
    photo[..., 1] += 40 * wob / wob.std() * 0.3
    photo[20:60, 20:60] *= 0.5
    ndvi = ndimage.gaussian_filter(rng.normal(size=(n, n)), 4).astype("float32")
    d = rng.random((n, n)) > 0.05
    t = _area(n=n).transform
    a = E.grass_mottling(d, ndvi, 2.0, transform=t, photo=photo)
    b = E.grass_mottling(d, ndvi, 2.0, transform=t, photo=photo, strip=40)
    assert (a[0] == b[0]).all() and (a[1] == b[1]).all() and a[0].any()


def test_pasture_and_built_land_follow_the_photo_and_a_wet_meadow_stays_green():
    from types import SimpleNamespace as NS
    n = 60
    dry = next(b for b in _BIOMES if E.surface_for(b) == "dry_grass")
    biomes = list(_BIOMES) + [NS(key="pasture", code=90, kind="grass"),
                              NS(key="wet_meadow", code=91, kind="grass")]
    bid = np.full((n, n), dry.code, "uint8")
    bid[:, 20:40], bid[:, 40:] = 90, 91
    reg = {"land": np.ones((n, n), bool)}
    for rgb, want in ((GOLD, "dry_grass"), (GREEN, "dry_grass_green")):
        m = E.build_surface_masks(bid, reg, _area(n=n), biomes, photo=_photo(n, rgb))
        assert (m[want][:, :40] > 0).all() and (m["grass"][:, 40:] > 0).all()
        assert not (m["grass"][:, :40] > 0).any()


def test_both_builds_hand_the_photo_to_the_paint():
    from biome_brain import bundle_full, pipeline
    for src in (inspect.getsource(pipeline.run_pipeline), inspect.getsource(bundle_full.bundle_full)):
        assert src.index("clean_satellite_png(") < src.index("photo_grid(") < src.index("photo=photo")
        assert "grade" not in src.replace("degrade", "")


# mean sRGB of the stock textures the grass is made of (0..1)
TEX = {"BCRMap MountainGrass_01_BCR": (.2932, .2774, .1871),
       "BCRMap ForestClearing_Deciduous_01_BCR": (.4127, .3510, .2923),
       "BCRMap polyplane_MountainGrass_01_aut_BCR": (.3234, .3274, .2267),
       "BCRMiddleMap MountainGrass_01_Middle_aut_BCR": (.3167, .3027, .2288),
       "BCRMiddleMap MountainGrass_Middle_02_BCR": (.3396, .3512, .2614),
       "BCRMiddleMap Dirt_01_Middle_BCR": (.8491, .8491, .8491)}


def _own(name, tint, tex):
    s = open(os.path.join(MATS, name + ".emat"), encoding="utf-8").read()
    c = np.array([float(v) for v in re.search(r"^ %s (\S+) (\S+) (\S+)" % tint, s, re.M).groups()])
    t = re.search(r'^ %s "\{\w+\}\S*/(\w+)\.edds"' % tex, s, re.M).group(1)
    out = c * np.array(TEX[f"{tex} {t}"])
    return out / out.mean()


@pytest.mark.parametrize("name, want", [("GoldenGrass", G.GOLD_CHROMA), ("GreenGrass", G.GREEN_CHROMA),
                                        ("GrassBare", G.BARE_CHROMA), ("Verge", G.MIXED_CHROMA),
                                        ("RockyGrass", G.ROCKY_CHROMA)])
def test_a_grass_material_has_the_photos_colour_of_its_class(name, want):
    parts = [_own(f"BB_{name}_01", "Color", "BCRMap")]
    if name != "RockyGrass":                      # its far ground is stones, its blades the gold's
        parts += [_own(f"BB_{name}_01", "MiddleColor", "BCRMiddleMap"), _own(f"BB_cp_{name}_01", "Color", "BCRMap")]
    for own in parts:
        assert np.abs(own - np.array(want)).max() < 0.02, (name, own)


def test_the_limit_is_the_midpoint_of_the_two_materials():
    mid = (G.green_index(np.array(G.GOLD_CHROMA)) + G.green_index(np.array(G.GREEN_CHROMA))) / 2
    assert float(mid) == pytest.approx(G.GREEN_INDEX_MIN, abs=0.003)
