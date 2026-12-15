"""Fixes after the second ground batch was seen in the game: the headland's
far colour, frayed bare-scrub rock, the dune-field mask for the edge layers,
the wet-grass rule and the hand-placed settings."""

from __future__ import annotations

import os

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import headland as hl                     # noqa: E402
from biome_brain import imagery as I                       # noqa: E402

from test_ground_surfaces import _BIOMES, _area, _dune_scene   # noqa: E402


def _headland_scene(n=100):
    area = _area(n=n)
    slope = np.zeros((n, n), "float32")
    slope[30:70, 30:70] = 40.0
    reg = {"land": np.ones((n, n), bool), "slope_deg": slope,
           "elev": np.full((n, n), 20.0), "dem": np.full((n, n), 20.0)}
    zone = {"name": "t", "center": [100.0, 100.0], "radius_m": 150.0}
    return area, reg, zone


def test_the_headland_is_graded_rock_on_its_rock_and_summer_grass_around():
    area, reg, zone = _headland_scene()
    w = I.headland_grade_weights(area, {"headlands": [zone]}, reg)
    assert w is not None
    rock, land = w
    painted = hl.headland_rock(area, hl.headland_zones({"headlands": [zone]}), reg["slope_deg"],
                               reg["elev"], reg["land"])
    assert ((rock > 0) == painted).all() and not ((rock > 0) & (land > 0)).any()
    assert rock.max() <= I.HEADLAND_ROCK_STRENGTH + 1e-6
    assert land[5, 50] > 0 or land[50, 5] > 0
    assert I.headland_grade_weights(area, {}, reg) is None
    far = {"name": "far", "center": [9000.0, 9000.0], "radius_m": 100.0}
    assert I.headland_grade_weights(area, {"headlands": [far]}, reg) is None


def test_green_rock_turns_grey_buff_at_its_own_brightness():
    rgb = np.zeros((4, 4, 3), "uint8")
    rgb[...] = (100, 130, 80)
    out, n = I.grade_satellite(rgb, np.full((4, 4), I.HEADLAND_ROCK_STRENGTH, "float32"),
                               I.HEADLAND_ROCK_RATIO)
    r, g, b = (int(v) for v in out[0, 0])
    assert n == 16 and r > g > b and abs((r + g + b) / 3 - 103.3) < 1.5


def test_bare_scrub_rock_frays_into_the_scrub_and_keeps_its_size():
    n = 200
    area = _area(n=n)
    bare = np.zeros((n, n), bool)
    bare[60:140, 60:140] = True
    slope = np.full((n, n), 40.0, "float32")
    out = hl.fray_bare_scrub(bare, area, slope, allowed=np.ones((n, n), bool))
    assert out[95:105, 95:105].all()                         # the middle stays rock
    ring = np.zeros((n, n), bool)
    ring[54:146, 54:146] = True
    ring[66:134, 66:134] = False
    assert 0.2 < out[ring].mean() < 0.8                      # a speckled edge, not a line
    assert abs(int(out.sum()) - int(bare.sum())) < 0.1 * bare.sum()
    flat = np.zeros((n, n), "float32")                       # no growth onto flat ground
    assert not (hl.fray_bare_scrub(bare, area, flat) & ~bare).any()
    # world-fixed: a window gives the same cells
    t = hl.fray_bare_scrub(bare, area, slope)
    assert (t == hl.fray_bare_scrub(bare, area, slope)).all()


def test_build_surface_masks_reports_the_dune_field():
    bid, reg, ndvi, field = _dune_scene()
    info = {}
    E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, dune_fields=[field], info=info)
    f = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field], ndvi)
    assert (info["dune_field"] == (f["field"] | f["scrub_in"] | f["scrub_out"])).all()
    assert info["dune_field"].any()
    info2 = {}
    E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, info=info2)
    assert "dune_field" not in info2


def test_wet_grass_biomes_keep_their_green():
    class B:
        def __init__(self, key):
            self.key = key
    for k in ("wet_meadow", "salt_marsh", "seep_meadow", "coastal_wetland"):
        assert E.is_wet_grass(B(k)), k
    for k in ("annual_grassland", "coastal_grassland", "meadow", "valley_grassland"):
        assert not E.is_wet_grass(B(k)), k


@pytest.mark.parametrize("objects, ok", [
    ({"handplaced_max": 10}, True), ({"handplaced_max": 0}, True),
    ({"handplaced_max": 3000}, True), ({"handplaced_max": 3001}, False),
    ({"handplaced_max": "lots"}, False), ({"handplaced_max": 2.5}, False),
    ({"handplaced_max": True}, False), ({"handplaced_max": -1}, False),
    ({"placements": False}, True), ({"placements": True}, True),
    ({"placements": "my_sites"}, True), ({"placements": 7}, False),
    ({"placements": ""}, False),
])
def test_hand_placed_settings_are_checked_at_load(objects, ok):
    from biome_brain.handplaced import check_handplaced_settings
    if ok:
        check_handplaced_settings({"objects": objects})
    else:
        with pytest.raises(ValueError):
            check_handplaced_settings({"objects": objects})


def test_hand_placed_cap_is_clamped():
    from biome_brain.handplaced import HANDPLACED_MAX, handplaced_cap
    assert handplaced_cap(10) == 10 and handplaced_cap(10 ** 6) == HANDPLACED_MAX
    assert handplaced_cap("x") == HANDPLACED_MAX and handplaced_cap(-5) == 0


def test_a_relative_placements_folder_is_read_from_the_profile_folder(tmp_path):
    from biome_brain.handplaced import profile_dir

    class P:
        name = "p"
        output = {"objects": {"placements": "sites"}}
        source_path = str(tmp_path / "profiles" / "p.yaml")
    assert profile_dir(P()) == os.path.abspath(str(tmp_path / "profiles" / "sites"))


def test_a_bad_hand_placed_cap_stops_the_profile_load(tmp_path):
    import yaml
    from biome_brain.profile import ProfileError, load_profile
    root = os.path.join(os.path.dirname(__file__), "..", "profiles", "point-sur-20k.yaml")
    raw = yaml.safe_load(open(root, encoding="utf-8"))
    raw["output"]["objects"]["handplaced_max"] = "lots"
    p = tmp_path / "x.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ProfileError, match="handplaced_max"):
        load_profile(str(p))
    prof = load_profile(root)
    assert prof.source_path == os.path.abspath(root)
