"""Grey rock or red soil by the satellite photo (bluffcolor.py), and the dark
coast rocks that carry the cliff paint's colour (assets/shore_rocks)."""
from __future__ import annotations

import json
import os
import re
import sys

import numpy as np
import pytest

pytest.importorskip("rasterio")
from PIL import Image                                       # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from test_groundedges import CELL, N, _area, _bundle, _mask  # noqa: E402
from test_headland import STOCK                             # noqa: E402

from biome_brain import bluffcolor as BC                    # noqa: E402
from biome_brain import groundedges as GE                   # noqa: E402
from biome_brain import outcrops as O                       # noqa: E402
from biome_brain import season                              # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
ADDON = os.path.join(ROOT, "enfusion", "addon")
# measured on the NAIP photo at Bixby Bridge and Point Sur
SOIL, GREY, GOLD, SAND_CUT = (143, 125, 100), (149, 143, 125), (170, 151, 108), (214, 185, 134)


def _photo(rgb, shape=(N, N)):
    return np.broadcast_to(np.array(rgb, "uint8"), shape + (3,)).copy()


def _red(photo, slope=40.0, ndvi=0.0, **kw):
    s = np.full(photo.shape[:2], slope, "float32")
    n8 = np.full(photo.shape[:2], int(1 + (ndvi + 1) * 127), "uint8")
    return BC.red_soil(photo, s, n8, np.ones(photo.shape[:2], bool), CELL, **kw)


def test_red_soil_is_told_from_grey_rock_dry_grass_and_pale_sand():
    assert _red(_photo(SOIL)).all()
    for other in (GREY, GOLD, SAND_CUT):
        assert not _red(_photo(other)).any(), other
    assert not _red(_photo(SOIL), slope=15.0).any()         # flat bare ground is no bank
    assert not _red(_photo(SOIL), ndvi=0.3).any()           # plants


def test_an_exposure_step_changes_nothing():
    dark = (np.array(SOIL) * 0.75).astype("uint8")
    assert _red(_photo(dark)).all()
    assert not _red(_photo((np.array(GREY) * 0.75).astype("uint8"))).any()


def test_a_shaded_or_very_steep_face_takes_the_colour_of_the_ground_beside_it():
    p = _photo(SOIL)
    p[40:46] = (40, 46, 58)                                 # a strip of blue shade
    assert _red(p)[40:46].all()
    slope = np.full((N, N), 35.0, "float32")
    slope[40:46] = 85.0                                     # a wall: its few pixels say grey
    p[40:46] = GREY
    n8 = np.full((N, N), 128, "uint8")
    assert BC.red_soil(p, slope, n8, np.ones((N, N), bool), CELL)[40:46].all()


def test_less_is_asked_of_the_cut_slope_above_a_road():
    weak = (126, 117, 100)                                  # part soil, part grass: redness 0.037
    assert not _red(_photo(weak), slope=22.0, ndvi=0.16).any()
    near = np.full((N, N), np.inf, "float32")
    near[:, :20] = 10.0
    got = _red(_photo(weak), slope=22.0, ndvi=0.16, to_road=near)
    assert got[:, 1:19].all() and not got[:, 21:].any()


def test_grey_bare_bluffs_by_the_sea_are_rock():
    area = _area()
    ones = np.ones((N, N), bool)
    slope, nd = np.full((N, N), 40.0, "float32"), np.zeros((N, N), "float32")
    coast = np.broadcast_to(np.arange(N) * 4.0, (N, N)).astype("float32")
    got = BC.grey_bluff(_photo(GREY), slope, nd, ones, coast, ones, area)
    assert got[:, coast[0] <= BC.GREY_COAST_M].all() and not got[:, coast[0] > BC.GREY_COAST_M].any()
    assert not BC.grey_bluff(_photo(SOIL), slope, nd, ones, coast, ones, area).any()
    assert not BC.grey_bluff(None, slope, nd, ones, coast, ones, area).any()
    assert not BC.grey_bluff(_photo(GREY), slope * 0.5, nd, ones, coast, ones, area).any()


def test_the_cut_bank_takes_red_soil_over_rock_and_the_switch_turns_it_off(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path)
    Image.fromarray(np.where((rows >= 60) & (rows <= 70) & (cols < 50), 255, 0).astype("uint8")).save(
        bundle / "handoff" / "surface_rock.png")
    p = _photo(GREY)
    p[:, :25] = SOIL
    Image.fromarray(p).save(bundle / "satellite_map.png")
    rules = {"rules": {"grass": False, "creek": False, "coast": False, "road": False}}
    rep = GE.write_ground_edges(str(bundle), area, {"cut_bank": rules})
    cut = _mask(bundle, "cut_bank")
    assert cut[62:68, 2:22].all() and not cut[62:68, 30:].any()
    assert rep["cut_bank_rules_ha"]["photo"] > 0
    order = [x["surface"] for x in json.loads((bundle / "handoff" / "surface_layers.json").read_text())["layers"]]
    assert order.index("rock") < order.index("cut_bank") < order.index("riverbed")
    # a second run sees the same ground; the rocks' step sees the same soil
    again = GE.write_ground_edges(str(bundle), area, {"cut_bank": rules})
    assert again["layers_ha"] == rep["layers_ha"] and (_mask(bundle, "cut_bank") == cut).all()
    # the photo a season left beside its own map is the one that counts
    Image.fromarray(_photo(GREY)).save(bundle / season.PHOTO)
    GE.write_ground_edges(str(bundle), area, {"cut_bank": rules})
    assert _mask(bundle, "cut_bank") is None
    os.remove(bundle / season.PHOTO)
    GE.write_ground_edges(str(bundle), area, {"cut_bank": {**rules, "photo": False}})
    assert _mask(bundle, "cut_bank") is None
    with pytest.raises(ValueError, match="photo must be true or false"):
        GE.validate_edges({"cut_bank": {"photo": 1}})


def _num(text, key):
    return np.array([float(x) for x in re.search(rf"^ {key} (\S+) (\S+) (\S+)", text, re.M).groups()])


def test_rock_soil_and_sand_keep_the_photos_brightness_to_each_other():
    """Albedo = tint x the texture's linear mean (measured in the game files)."""
    tex = {"Ground_Granite_01": (0.0847, 0.0813, 0.0790), "Dirt_03": (0.1354, 0.1179, 0.1000),
           "ST_Dirt_Sand": (0.6182,) * 3}
    mid = {"Debris_Rock_01": (0.0788, 0.0767, 0.0723), "Dirt_03": (0.5169, 0.4882, 0.4657)}
    near, far = {}, {}
    for n in ("Rock", "CutBank", "Sand", "WetSand"):
        t = open(os.path.join(ADDON, "Terrains", "BiomeBrain", f"BB_{n}_01.emat"), encoding="utf-8").read()
        near[n] = _num(t, "Color") * tex[re.search(r" BCRMap .*/(\w+)_BCR", t).group(1)]
        far[n] = _num(t, "MiddleColor") * mid[re.search(r" BCRMiddleMap .*/(\w+)_Middle_BCR", t).group(1)]
        if n.endswith("Sand"):      # seen in the game: the far colour is Color x MiddleColor
            far[n] = far[n] * _num(t, "Color")
            assert np.allclose(near[n], far[n], rtol=0.06), n      # no colour step with distance
        else:                       # these two take half their far colour from the satellite map
            assert np.allclose(near[n], far[n], rtol=0.06), n
    lum = {n: v.mean() for n, v in near.items()}
    assert 0.40 < lum["Rock"] / lum["Sand"] < 0.60                 # the photo: 0.47-0.60
    assert 1.1 < lum["CutBank"] / lum["Rock"] < 1.6
    assert 0.5 < lum["WetSand"] / lum["Sand"] < 0.7
    ratio = lambda v: v[0] / v[2]
    assert ratio(near["CutBank"]) > 2.1 and 1.35 < ratio(near["Rock"]) < 1.6
    assert 1.35 < ratio(near["Sand"]) < 1.5                        # dry sand under cloud in the photo: 1.43
    assert np.allclose(near["WetSand"] / near["WetSand"].mean(), near["Sand"] / near["Sand"].mean(), atol=0.02)


def test_the_shore_rocks_are_stock_models_under_the_cliffs_own_colour():
    sys.path.insert(0, os.path.join(ROOT, "assets", "shore_rocks"))
    import write_rocks as W
    t = open(os.path.join(ADDON, "Terrains", "BiomeBrain", "BB_Rock_01.emat"), encoding="utf-8").read()
    assert np.allclose(_num(t, "Color") * (0.0847, 0.0813, 0.0790), W.TARGET, rtol=0.03)
    assert set(W.ROCKS) == set(O.OUTCROP_MODELS)
    for key, row in O.OUTCROP_MODELS.items():
        g, path = re.fullmatch(r"\{([0-9A-F]{16})\}(.+)", row[0]).groups()
        text = open(os.path.join(ADDON, path), encoding="utf-8").read()
        assert text == W.prefab(key) and f"{{{g}}}{path}" in open(os.path.join(ADDON, path + ".meta")).read()
        stock = path.replace("BiomeBrain/ShoreRocks/BB_Shore", "Granite/Granite")
        assert stock in STOCK or stock.replace("GraniteB", "Granite_B") in STOCK      # the same stock rock
        for mat in re.findall(r'AssignedMaterial "\{([0-9A-F]{16})\}([^"]+)"', text):
            body = open(os.path.join(ADDON, mat[1]), encoding="utf-8").read()
            assert mat[0] in open(os.path.join(ADDON, mat[1] + ".meta")).read()
            assert re.match(r'MatPBR\w+ : "\{[0-9A-F]{16}\}Assets/Rocks/Granite/Data/', body)
        # the near and the far model, under the slot names of the model file
        assert re.findall(r'SourceMaterial "([^"]+)"', text) == list(W.SLOTS[key])
        assert W.SLOTS[key][0] in (W.PHYSICS, W.GAME, W.ROCKS[key][1])
        assert W.SLOTS[key][1].upper() in ("MLOD", "08__DEFAULT", W.ROCKS[key][1].upper() + "_MLOD")
    guids = [W.guid(v[-1]) for v in (*W.MATERIALS.values(), *W.ROCKS.values())]
    assert len(set(guids)) == len(guids)
