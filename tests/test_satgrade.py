"""Season grade of the satellite map (sources.imagery.satmap_grade): grass-kind
cells take the dry-season colour ratio at their own brightness; scrub, forest
and the sea never change."""
import inspect
import os
from collections import namedtuple

import numpy as np
import pytest

from biome_brain import imagery as I

B = namedtuple("B", "key code kind")
BIOMES = [B("forest", 1, "forest"), B("scrub", 2, "scrub"), B("grass", 3, "grass"),
          B("pasture", 4, "grass"), B("marsh", 5, "water_edge")]
PROFILES = os.path.join(os.path.dirname(__file__), "..", "profiles")


def _cfg(**kw):
    return I.satmap_grade_settings({"satmap_grade": {"season": "summer", **kw}})


def test_settings_off_unless_asked():
    assert I.satmap_grade_settings(None) is None
    assert I.satmap_grade_settings({}) is None
    assert I.satmap_grade_settings({"satmap_grade": False}) is None
    assert I.satmap_grade_settings({"satmap_grade": {"enabled": False}}) is None
    assert I.satmap_grade_settings({"satmap_grade": {"strength": 0}}) is None
    on = I.satmap_grade_settings({"satmap_grade": True})
    assert on["ratio"] == I.SATGRADE_SEASONS["summer"]
    assert on["strength"] == I.SATGRADE_STRENGTH and on["ndvi"] == I.SATGRADE_NDVI
    assert on["bare_ndvi"] == I.SATGRADE_BARE_NDVI
    c = _cfg(strength=0.5, ratio=[1, 0.9, 0.6], ndvi=[0.05, 0.25], biomes=["grass"])
    assert c["ratio"] == (1.0, 0.9, 0.6) and c["strength"] == 0.5
    assert c["ndvi"] == (0.05, 0.25) and c["biomes"] == ["grass"]


@pytest.mark.parametrize("bad", [{"season": "monsoon"}, {"strength": 1.5},
                                 {"ratio": [1, 0.8]}, {"ndvi": [0.3, 0.1]},
                                 {"bare_ndvi": [-0.1, 0.0]}, {"bare_ndvi": [0.2, 0.0]}, "gold",
                                 {"strength": None}, {"ndvi": 0.1}, {"bare_ndvi": None},
                                 {"ratio": 1}, {"strength": [0.5]}])
def test_settings_refuse_bad_values(bad):
    with pytest.raises(ValueError):
        I.satmap_grade_settings({"satmap_grade": bad})


def test_profiles_point_sur_and_big_sur_have_it_on_and_the_rest_off():
    from biome_brain.profile import load_profile
    for name in os.listdir(PROFILES):
        if not name.endswith(".yaml"):
            continue
        p = load_profile(os.path.join(PROFILES, name))
        on = I.satmap_grade_settings(p.sources.get("imagery")) is not None
        assert on == (p.name in ("point-sur-20k", "big-sur")), p.name


def test_profile_load_refuses_a_bad_grade(tmp_path):
    from biome_brain.profile import load_profile, ProfileError
    src = open(os.path.join(PROFILES, "point-sur-20k.yaml"), encoding="utf-8").read()
    old = "satmap_grade: {season: summer, strength: 0.7}"
    assert old in src
    for new in ("satmap_grade: {season: winter}",
                "satmap_grade: {biomes: [no_such_biome]}",
                "satmap_grade: {strength: null}",          # a wrong type: a message, not a traceback
                "satmap_grade: {ndvi: 0.1}"):
        f = tmp_path / "p.yaml"
        f.write_text(src.replace(old, new), encoding="utf-8")
        with pytest.raises(ProfileError):
            load_profile(str(f))


def test_weight_only_on_grass_and_falls_with_ndvi():
    bio = np.array([[1, 2, 3, 3, 3, 3, 4, 5, 0, 3, 3]] * 9, "uint8")
    ndvi = np.array([[0.0, 0.0, 0.05, 0.20, 0.35, np.nan, 0.0, 0.0, 0.0, -0.03, -0.10]] * 9,
                    "float32")
    c = _cfg()
    w = I.satmap_grade_weight(bio, ndvi, BIOMES, c, cell_m=6.0)     # no smoothing at 6 m
    row = w[4]
    assert row[0] == 0 and row[1] == 0 and row[7] == 0 and row[8] == 0   # forest scrub marsh sea
    assert row[2] == pytest.approx(0.7)                               # dry grass: full
    assert row[3] == pytest.approx(0.35, abs=1e-5)                    # halfway up the ramp
    assert row[4] == 0                                                # irrigated / swale
    assert row[5] == 0                                                # no NDVI: not graded
    assert row[6] == pytest.approx(0.7)                               # pasture is grass kind
    assert row[9] == pytest.approx(0.35, abs=1e-5)                    # halfway to sand
    assert row[10] == 0                                               # dune sand, wet swale
    only = I.satmap_grade_weight(bio, ndvi, BIOMES, _cfg(biomes=["pasture"]), cell_m=6.0)
    assert only[4, 2] == 0 and only[4, 6] == pytest.approx(0.7)
    assert I.satmap_grade_weight(bio, None, BIOMES, c, cell_m=6.0) is None
    assert I.satmap_grade_weight(bio, ndvi, [BIOMES[0]], c, cell_m=6.0) is None


def test_ndvi_is_smoothed_so_a_lone_crown_does_not_punch_a_hole():
    bio = np.full((20, 20), 3, "uint8")
    ndvi = np.full((20, 20), 0.05, "float32")
    ndvi[10, 10] = 0.6                                               # one 1 m crown
    w = I.satmap_grade_weight(bio, ndvi, BIOMES, _cfg(), cell_m=1.0)
    assert w[10, 10] > 0.5


def test_grade_keeps_brightness_and_moves_hue_toward_gold():
    rgb = np.array([[[131, 132, 105], [100, 110, 80], [160, 165, 130],
                     [230, 224, 212], [131, 132, 105]]], "uint8")
    w = np.array([[0.7, 0.7, 0.7, 0.7, 0.0]], "float32")
    out, n = I.grade_satellite(rgb, w, I.SATGRADE_SEASONS["summer"])
    v, o = rgb.astype(float), out.astype(float)
    assert np.abs(o.mean(-1) - v.mean(-1)).max() <= 1.0             # brightness kept
    for i in range(3):
        assert o[0, i, 0] > o[0, i, 1] > o[0, i, 2]                  # R > G > B: gold
        assert o[0, i, 0] / o[0, i, 1] > v[0, i, 0] / v[0, i, 1]
    # the light and dark mottling stays: darker stays darker by the same mean
    assert (o[0, 2].mean() - o[0, 1].mean()) == pytest.approx(v[0, 2].mean() - v[0, 1].mean(), abs=1)
    assert tuple(out[0, 3]) == (230, 224, 212)                       # pale sand: left alone
    assert tuple(out[0, 4]) == (131, 132, 105)                       # weight 0: unchanged
    assert n == 3


def _bundle(d, rgb):
    from PIL import Image
    d.mkdir()
    Image.fromarray(rgb, "RGB").save(str(d / "satellite_map.png"))
    return str(d)


def test_grade_png_never_touches_scrub_forest_or_sea_pixels(tmp_path, monkeypatch):
    from PIL import Image
    rng = np.random.default_rng(1)
    bio = np.zeros((10, 10), "uint8")
    bio[:, 3:5] = 1                                                  # forest
    bio[:, 5:7] = 2                                                  # scrub
    bio[:, 7:] = 3                                                   # grass
    bio[:2, 7:] = 0                                                  # sea in the corner
    ndvi = np.full((10, 10), 0.05, "float32")
    w = I.satmap_grade_weight(bio, ndvi, BIOMES, _cfg(), cell_m=2.0)
    rgb = np.dstack([rng.integers(90, 150, (40, 40)) for _ in range(3)]).astype("uint8")
    rgb[..., 1] = np.maximum(rgb[..., 1], rgb[..., 0])               # greenish
    one = I.grade_satellite_png(_bundle(tmp_path / "one", rgb), w, I.SATGRADE_SEASONS["summer"])
    a = np.asarray(Image.open(tmp_path / "one" / "satellite_map.png"))
    cell = np.repeat(np.repeat(bio, 4, 0), 4, 1)                     # 4 px per cell
    assert (a[cell != 3] == rgb[cell != 3]).all()                    # only grass moves
    moved = (a != rgb).any(-1)
    assert moved[cell == 3].mean() > 0.9
    assert one["graded_px"] == int(moved.sum()) and one["px"] == 1600
    # in strips: the same picture
    monkeypatch.setattr(I, "GRADE_STRIP_PX", 7 * 40)
    I.grade_satellite_png(_bundle(tmp_path / "strips", rgb), w, I.SATGRADE_SEASONS["summer"])
    b = np.asarray(Image.open(tmp_path / "strips" / "satellite_map.png"))
    assert (a == b).all()


def test_grade_bundle_satmap_off_leaves_the_file_alone(tmp_path):
    rgb = np.full((20, 20, 3), 120, "uint8")
    d = _bundle(tmp_path / "b", rgb)
    png = os.path.join(d, "satellite_map.png")
    before = open(png, "rb").read()
    bio = np.full((10, 10), 3, "uint8")
    ndvi = np.full((10, 10), 0.05, "float32")
    assert I.grade_bundle_satmap(d, {"enabled": True}, bio, ndvi, BIOMES, 2.0) is None
    notes = []
    img = {"enabled": True, "satmap_grade": {"season": "summer"}}
    assert I.grade_bundle_satmap(d, img, bio, None, BIOMES, 2.0, log=notes.append) is None
    assert "no NDVI" in notes[0]
    assert open(png, "rb").read() == before
    rep = I.grade_bundle_satmap(d, img, bio, ndvi, BIOMES, 2.0, log=notes.append)
    assert rep["season"] == "summer" and rep["strength"] == 0.7
    assert rep["graded_px"] == 400 and rep["full_px"] == 400         # grey pasture turns tan
    assert open(png, "rb").read() != before


def test_run_and_bundle_full_both_grade_after_the_clean():
    from biome_brain import pipeline, bundle_full
    for mod in (pipeline, bundle_full):
        src = inspect.getsource(mod)
        assert src.index("grade_bundle_satmap(") > src.index("clean_satellite_png(")


def test_dune_fields_keep_the_photo_colour():
    """A dune field (output.dune_fields) is painted beach grass, sand and
    swale, not golden grass: its grass cells are not graded."""
    bio = np.full((8, 8), 3, "uint8")
    ndvi = np.full((8, 8), 0.05, "float32")
    field = np.zeros((8, 8), bool)
    field[:, :4] = True
    w = I.satmap_grade_weight(bio, ndvi, BIOMES, _cfg(), cell_m=6.0, exclude=field)
    assert (w[field] == 0).all() and (w[~field] > 0).all()
    assert (I.satmap_grade_weight(bio, ndvi, BIOMES, _cfg(), cell_m=6.0) > 0).all()


def test_dune_field_cells_follow_the_profile():
    """dune_field_cells is the surface split's own dune field (or None)."""
    import rasterio.crs
    from biome_brain.area import TerrainArea
    from rasterio.transform import from_origin
    P = namedtuple("P", "output biomes")
    grass = B("annual_grassland", 3, "grass")
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910), transform=from_origin(0, 40, 2, 2),
                       cell_m=2.0, rows=20, cols=20)
    bio = np.full(area.shape, 3, "uint8")
    reg = {"land": np.ones(area.shape, bool), "dem": np.zeros(area.shape, "float32")}
    assert I.dune_field_cells(bio, reg, area, P({}, [grass]), None) is None
    poly = [[0, 0], [20, 0], [20, 40], [0, 40]]
    prof = P({"dune_fields": [{"name": "d", "polygon": poly, "relief_m": 0}]}, [grass])
    f = I.dune_field_cells(bio, reg, area, prof, None)
    assert f is not None and f[:, :9].all() and not f[:, 11:].any()


def test_run_and_bundle_full_leave_the_dune_fields_ungraded():
    from biome_brain import bundle_full, pipeline
    for mod in (pipeline, bundle_full):
        src = inspect.getsource(mod)
        assert "exclude=dune_field_cells(" in src
