"""Closed shrub cover from a lidar canopy (brush.py, output.brush)."""

from __future__ import annotations

import json
import os
import re
from types import SimpleNamespace

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")

from biome_brain import brush as B                                # noqa: E402
from biome_brain import features as F                             # noqa: E402
from biome_brain.lidar import CHM_NODATA                          # noqa: E402
from biome_brain.objects import default_mapping, write_object_csv  # noqa: E402
from biome_brain.profile import ProfileError, load_profile        # noqa: E402
from test_stands import X0, Y1, _area, _chm_file                  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain", "BB_Features.c")
SCRUB, GRASS, WET = 1, 2, 3


def _profile(chm=None, output=None, **img):
    biome = lambda code, key, kind: SimpleNamespace(code=code, key=key, kind=kind, species=[])
    return SimpleNamespace(
        biomes=[biome(SCRUB, "coastal_scrub", "scrub"), biome(GRASS, "annual_grassland", "grass"),
                biome(WET, "wet_meadow", "grass")],
        output=output or {}, sources={"canopy": {"path": chm} if chm else {}, "imagery": img})


def _hill(n=100, slope=0.0):
    z = np.repeat((np.arange(n)[::-1] * 2.0 * slope)[:, None], n, 1).astype("float32")
    return {"dem": z, "land": np.ones((n, n), bool),
            "slope_deg": np.full((n, n), np.degrees(np.arctan(slope)), "float32")}


def _rows(path):
    from biome_brain.handplaced import _read_csv
    return _read_csv(path)


def _closed(seed=0, share=0.75):
    """200 x 200 m of 1-2.5 m shrub in clumps, about `share` of it, bare between."""
    from scipy import ndimage
    rng = np.random.default_rng(seed)
    f = ndimage.gaussian_filter(rng.random((200, 200)), 2.5)
    on = f > np.quantile(f, 1 - share)
    return np.where(on, rng.integers(2, 6, f.shape), 0).astype("uint8")


# -- the crowns ------------------------------------------------------------- #
def test_crowns_cover_most_of_a_closed_stand_with_few_bushes(tmp_path):
    path = _chm_file(tmp_path, _closed())
    s, seen, st = B.crown_spots(path, _area(), np.ones((100, 100), bool))
    per_ha = len(s["x"]) / 4.0
    assert seen.all() and st["covered_m2"] > 0.75 * st["shrub_m2"]
    assert 60 < per_ha < 330
    from scipy.spatial import cKDTree
    d, _ = cKDTree(np.c_[s["x"], s["z"]]).query(np.c_[s["x"], s["z"]], k=2)
    assert d[:, 1].min() > 1.0


def test_no_crown_stands_where_the_lidar_sees_no_tall_shrub(tmp_path):
    chm = np.zeros((200, 200), "uint8")
    chm[:, :100] = 1                       # 0.5 m: the ground cover's
    chm[60:140, 120:180] = 4               # a 2 m thicket
    chm[80:100, 140:160] = 20              # with a 10 m tree in it
    s, _seen, _st = B.crown_spots(_chm_file(tmp_path, chm), _area(), np.ones((100, 100), bool))
    assert len(s["x"])
    r = 200 - s["z"]
    assert ((s["x"] > 117) & (s["x"] < 183) & (r > 57) & (r < 143)).all()
    tree = (s["x"] > 138) & (s["x"] < 162) & (r > 78) & (r < 102)
    assert not tree.any()
    assert np.allclose(s["height"], 2.0)


def test_spots_do_not_depend_on_the_blocks_or_the_window(tmp_path):
    path = _chm_file(tmp_path, _closed(3))
    on = np.ones((100, 100), bool)
    a, _, sa = B.crown_spots(path, _area(), on)
    b, _, sb = B.crown_spots(path, _area(), on, block_px=70)
    for k in a:
        assert np.allclose(a[k], b[k])
    assert sa == sb
    # a map of the raster's south-west quarter: the same spots, away from its edge
    from rasterio.transform import from_origin
    from biome_brain.area import TerrainArea
    area = _area()
    sub = TerrainArea(crs=area.crs, transform=from_origin(X0, Y1 - 60, 2.0, 2.0), cell_m=2.0,
                      rows=70, cols=70)
    c, _, _ = B.crown_spots(path, sub, np.ones((70, 70), bool))
    inner = lambda s: {(round(float(x), 2), round(float(z), 2)) for x, z in zip(s["x"], s["z"])
                       if x < 85 and z < 85}
    assert len(inner(a)) > 20 and len(inner(a) ^ inner(c)) <= 0.05 * len(inner(a))


def test_wide_crowns_keep_their_edge_off_a_road(tmp_path):
    path = _chm_file(tmp_path, np.full((200, 200), 4, "uint8"))
    road = np.zeros((100, 100), bool)
    road[:, 50] = True                     # x 100-102
    rows, _s, rep = B.place(path, _area(), ~road, _hill(), blocked=road)
    x = np.array([r["x"] for r in rows])
    gap = np.abs(x - 101)
    assert rep["bushes"] == len(rows) > 100
    assert gap.min() >= 1.8 and (gap < 6).any()
    radius = np.array([B.crown_radius(r["prefab"], r["scale"]) for r in rows])
    assert (gap - radius).min() > -2.5


# -- the models ------------------------------------------------------------- #
def test_models_follow_height_and_photo():
    n = 4000
    u = np.random.default_rng(0).random((2, n))
    def share(h, green):
        ix, scale, sink = B.looks(np.full(n, h), np.full(n, 3.4), np.full(n, green), *u)
        assert (sink > 0).all() and scale.max() <= B.SCALE_LIMITS[1]
        return np.bincount(ix, minlength=4) / n, scale, sink
    low, tall = share(1.0, 0.0)[0], share(4.0, 0.0)[0]
    assert low[0] + low[1] > 0.9 and tall[3] > 0.5 and tall[1] == 0
    mound = B.KEYS.index("brush_mound")
    assert share(1.6, 1.0)[0][mound] > share(1.6, 0.0)[0][mound] + 0.3
    # the visible top follows the canopy: low shrub is not a 3 m mound
    ix, scale, sink = B.looks(np.full(n, 1.0), np.full(n, 3.4), np.full(n, 0.5), *u)
    top = scale * np.array([B.MODELS[k][2] for k in B.KEYS])[ix] - sink
    assert np.median(top) < 1.8 and top.min() > 0.7


def test_photo_green_share_reads_the_colours():
    photo = np.zeros((100, 100, 3), "uint8")
    photo[:, :50] = (110, 104, 90)
    photo[:, 50:] = (80, 110, 60)
    g = B.green_share(photo, np.array([40.0, 160.0]), np.array([100.0, 100.0]), _area())
    assert g[0] == 0 and g[1] == 1
    assert (B.green_share(None, np.zeros(3), np.zeros(3), _area()) == 0.5).all()


def test_every_brush_key_is_mapped_here_and_in_the_plugin():
    m = default_mapping()
    c = open(PLUGIN, encoding="utf-8").read()
    for key, (prefab, width, height, sunk) in B.MODELS.items():
        assert m[key]["prefab"] == prefab
        assert re.search(r'if \(key == "%s"\)\s+return "%s";' % (key, re.escape(prefab)), c)
        assert B.crown_radius(B.PREFIX + key[6:].upper(), 1.0) == width / 2 and 0 < sunk <= 0.5
    assert B.crown_radius("PLACEHOLDER_BUSH_A", 1.0) == 0.0


def test_the_brush_keeps_its_sink_and_leans_with_the_slope():
    c = open(PLUGIN, encoding="utf-8").read()
    assert 'kind == "rocks" || kind == "scrub" || kind == "trees")' in c              # the sink, also when settling
    from biome_brain import grounding as G
    for key, (prefab, _w, height, most) in B.MODELS.items():
        assert G.PLACEHOLDERS[key.upper()] == prefab[:18]
        kind, h, span, feet, doors = G.model(prefab)
        for deg in (0, 20, 35):
            g = lambda x, z, t=np.tan(np.radians(deg)): 100 + t * np.asarray(z, float)
            s = G.seat(kind, h, span, feet, doors, g, [0.0], [0.0], [30.0], [1.0], sink=np.array([most * height]))
            assert s.y[0] <= 100 - most * height + 1e-9            # never raised back
            assert np.hypot(*s.up[0]) == pytest.approx(np.tan(np.radians(deg)), abs=1e-6)
            assert s.gap[0] <= 0.1


# -- the ground ------------------------------------------------------------- #
def _ground_case():
    biome = np.full((100, 100), SCRUB, "uint8")
    biome[:, 50:] = GRASS
    shrub, tall, tree = np.full((100, 100), 0.9), np.full((100, 100), 0.5), np.zeros((100, 100))
    tall[:, 50:] = 0.1
    shrub[10:30, 10:30] = 0.1              # a gap of 1,600 m2 in the scrub
    shrub[60:63, 10:13] = 0.1              # 36 m2: too small
    tall[10:40, 60:80] = 0.8               # a thicket in the grass
    return biome, (shrub, tall, tree)


def test_gaps_turn_to_grass_and_thickets_to_scrub(tmp_path):
    biome, shares = _ground_case()
    chm = _chm_file(tmp_path, np.zeros((200, 200), "uint8"))
    out, rep = B.regrid_biomes(biome, _area(), _profile(chm), shares=shares)
    assert (out[10:30, 10:30] == GRASS).all() and (out[60:63, 10:13] == SCRUB).all()
    assert (out[10:40, 60:80] == SCRUB).all() and (out[50:, 50:] == GRASS).all()
    assert rep == {"gap_ha": 0.16, "brush_ha": 0.24}
    assert (biome[10:30, 10:30] == SCRUB).all()                    # the input stays
    only, rep = B.regrid_biomes(biome, _area(), _profile(chm, {"brush": {"gaps": False}}), shares=shares)
    assert (only[10:30, 10:30] == SCRUB).all() and rep["gap_ha"] == 0
    # the lidar's blind spots and wooded ground keep their biome
    blind = tuple(np.full((100, 100), np.nan) for _ in range(3))
    assert (B.regrid_biomes(biome, _area(), _profile(chm), shares=blind)[0] == biome).all()


def test_without_a_canopy_or_switched_off_nothing_changes(tmp_path):
    biome, shares = _ground_case()
    chm = _chm_file(tmp_path, np.zeros((200, 200), "uint8"))
    for prof in (_profile(), _profile(str(tmp_path / "none.tif")), _profile(chm, {"brush": False})):
        out, rep = B.regrid_biomes(biome, _area(), prof, shares=shares)
        assert out is biome and rep == {}


# -- the export ------------------------------------------------------------- #
def test_export_puts_brush_on_the_shrub_without_a_cap(tmp_path):
    chm = _closed(1)
    chm[:, 160:] = CHM_NODATA              # no lidar in the east
    prof = _profile(_chm_file(tmp_path, chm))
    biome = np.full((100, 100), SCRUB, "uint8")
    out = tmp_path / "objects"
    out.mkdir()
    rep = F.export_scrub(_hill(slope=0.5), _area(), str(out), profile=prof, biome_id=biome,
                         max_count=50)
    rows = _rows(out / "scrub.csv")
    brush = [r for r in rows if r["prefab"].startswith(B.PREFIX)]
    assert len(brush) == rep["brush"]["bushes"] > 50               # the old cap holds the rest only
    assert 0 < len(rows) - len(brush) <= 50
    assert all(r["x"] >= 155 for r in rows if not r["prefab"].startswith(B.PREFIX))
    assert all(r["dy"] < 0 for r in brush) and not any("dy" in r for r in rows if r not in brush)
    ground = np.array([r["y"] - r["dy"] for r in brush])
    assert np.allclose(ground, [r["z"] * 0.5 - 0.5 for r in brush], atol=0.6)


def test_the_tree_step_and_hand_placed_sites_keep_the_sink(tmp_path):
    from shapely.geometry import box
    from biome_brain import bundle_trees, handplaced
    area = _area()
    key = B.PREFIX + "MOUND"
    row = lambda x: {"prefab": key, "x": x, "y": 0.0, "z": 100.0, "yaw": 0.0, "scale": 1.0, "dy": -0.4}
    path = write_object_csv([row(100.0), row(103.5), row(120.0)], str(tmp_path / "scrub.csv"))
    assert [r["dy"] for r in bundle_trees._read_rows(path)] == [-0.4] * 3
    hut = box(X0 + 98, Y1 - 102, X0 + 101, Y1 - 98)
    clear = handplaced.Clearance([hut])
    gone = handplaced.prune_bundle_rows(str(tmp_path), area, clear)
    left = _rows(path)
    assert gone == {"scrub.csv": 2}        # on it, and with its 3.5 m crown over it
    assert [(r["x"], r["dy"]) for r in left] == [(120.0, -0.4)]


def test_no_brush_on_a_cut_bank(tmp_path):
    from PIL import Image
    (tmp_path / "handoff").mkdir()
    (tmp_path / "objects").mkdir()
    bank = np.zeros((100, 100), "uint8")
    bank[:50] = 255                        # the north half
    Image.fromarray(bank).save(tmp_path / "handoff" / "surface_cut_bank.png")
    row = lambda p, z: {"prefab": p, "x": 50.0, "y": 0.0, "z": z, "yaw": 0.0, "scale": 1.0}
    path = write_object_csv([row(B.PREFIX + "MAT", 150.0), row(B.PREFIX + "MAT", 50.0),
                             row("PLACEHOLDER_BUSH_A", 150.0)], str(tmp_path / "objects" / "scrub.csv"))
    layers = tmp_path / "handoff" / "surface_layers.json"
    layers.write_text(json.dumps({"layers": [{"surface": "grass", "mask": "surface_grass.png"}]}))
    assert B.clear_cut_banks(str(tmp_path), _area()) == 0
    layers.write_text(json.dumps({"layers": [{"surface": "cut_bank", "mask": "surface_cut_bank.png"}]}))
    assert B.clear_cut_banks(str(tmp_path), _area()) == 1
    assert [r["z"] for r in _rows(path)] == [50.0, 150.0]


# -- the profile ------------------------------------------------------------ #
def test_settings():
    assert B.brush_settings({})["min_height_m"] == 0.75 and B.brush_settings({"brush": False}) is None
    assert B.brush_settings({"brush": {"enabled": False}}) is None
    assert B.brush_settings({"brush": {"min_height_m": 1.5}})["min_height_m"] == 1.5
    for bad in ("yes", {"gaps": 1}, {"min_height_m": 9}, {"min_height_m": "1"}, {"colour": 1}, {"passes": 0}, {"passes": 9}, {"passes": True}):
        with pytest.raises(ValueError):
            B.brush_settings({"brush": bad})


def test_a_wrong_setting_stops_the_profile_load(tmp_path):
    src = open(os.path.join(ROOT, "profiles", "ca-central-coast.yaml"), encoding="utf-8").read()
    import yaml
    raw = yaml.safe_load(src)
    raw.setdefault("output", {})["brush"] = {"min_height_m": 12}
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    with pytest.raises(ProfileError, match="output.brush"):
        load_profile(str(p))


# -- the ground cover ------------------------------------------------------- #
def test_sage_scrub_ground_is_a_closed_dark_cover_that_follows_the_photo():
    addon = os.path.join(ROOT, "enfusion", "addon")
    read = lambda *p: open(os.path.join(addon, *p), encoding="utf-8").read()
    stock = json.load(open(os.path.join(ROOT, "tests", "stock_resources.json"), encoding="utf-8"))
    mat = read("Terrains", "BiomeBrain", "BB_SageScrub_01.emat")
    num = lambda s, k: float(re.search(r"^ %s (\S+)" % k, s, re.M).group(1))
    assert num(mat, "SatMapBlend") >= 0.8 and "BB_cp_ScrubGrass_01.emat" in mat
    blades = read("Terrains", "BiomeBrain", "BB_cp_ScrubGrass_01.emat")
    assert num(blades, "SatMapLerp") >= 0.8 and num(blades, "Height") <= 0.45
    col = read("Configs", "Clutter", "BiomeBrain", "BB_c_collection_sage_scrub_01.conf")
    occ = {re.search(r"/(\w+)\.conf", c).group(1): int(o) for c, o in re.findall(
        r'ClutterConfig "([^"]+)"\s*\n\s*Occurrence (\d+)', col)}
    assert sum(occ.values()) <= 100
    brush = [n for n in occ if n.startswith("BB_c_brush_")]
    assert len(brush) == 3 and sum(occ[n] for n in brush) >= 70
    for n in brush:
        conf = read("Configs", "Clutter", "BiomeBrain", n + ".conf")
        guid, path = re.search(r'Model "\{([0-9A-F]{16})\}([^"]+)"', conf).groups()
        assert stock[path] == guid
        meta = read("Configs", "Clutter", "BiomeBrain", n + ".conf.meta")
        assert re.search(r'Name "(\{[0-9A-F]{16}\})', meta).group(1) + "Configs/Clutter/BiomeBrain/" + n + ".conf" in col
