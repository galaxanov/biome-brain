"""Headlands and rocky ground (headland.py) and granite outcrops
(outcrops.py): the rock paint of a headland, the bare-scrub rock rule, the
rocky_grass surface and its material, and the outcrop rows with their
seating, cap and switch."""

from __future__ import annotations

import glob
import json
import math
import os
import re
from types import SimpleNamespace as B

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import headland as H                      # noqa: E402
from biome_brain import outcrops as O                      # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import load_profile               # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
ADDON = os.path.join(ROOT, "enfusion", "addon")
STOCK = json.load(open(os.path.join(HERE, "stock_resources.json"), encoding="utf-8"))

X0, Y0 = 500000.0, 4000000.0


def _area(n=200, cell=2.0, x0=X0, y0=Y0):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(x0, y0 + n * cell, cell, cell), cell_m=cell,
                       rows=n, cols=n)


def _xy(area):
    t = area.transform
    r, c = np.indices(area.shape)
    return t.c + (c + 0.5) * t.a, t.f + (r + 0.5) * t.e


def _slope(dem, cell=2.0):
    gy, gx = np.gradient(dem, cell)
    return np.degrees(np.arctan(np.hypot(gx, gy))).astype("float32")


_BIOMES = [B(code=1, key="redwood", kind="forest"), B(code=2, key="coastal_scrub", kind="scrub"),
           B(code=3, key="annual_grassland", kind="grass"), B(code=4, key="pasture", kind="grass")]
ZONE = {"name": "rock", "center": [X0 + 200, Y0 + 200], "radius_m": 160}


# --------------------------------------------------------------------------- #
# zones
# --------------------------------------------------------------------------- #
def test_headland_zones_take_circles_and_polygons_and_refuse_the_rest():
    z = H.headland_zones({"headlands": [ZONE, {"polygon": [[0, 0], [10, 0], [10, 10]]}]})
    assert z[0]["center"] == (X0 + 200, Y0 + 200) and z[0]["radius_m"] == 160
    assert z[1]["polygon"][1] == (10.0, 0.0) and z[1]["name"] == "headland_2"
    assert H.headland_zones({}) == [] and H.headland_zones(None) == []
    assert len(H.headland_zones({"headlands": ZONE})) == 1           # one zone, not a list
    for bad in ({"center": [0, 0]}, {"radius_m": 5}, {"polygon": [[0, 0], [1, 1]]}, "x"):
        with pytest.raises(ValueError):
            H.headland_zones({"headlands": [bad]})


def test_headland_strength_is_full_in_the_core_and_fades_to_nothing_at_the_edge():
    area = _area()
    x, y = _xy(area)
    d = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1])
    w, lim = H.headland_strength(area, H.headland_zones({"headlands": [ZONE]}))
    assert (w[d < 0.7 * 160] == 1).all()
    assert (w[d > 161] == 0).all()
    ring = (d > 0.8 * 160) & (d < 0.95 * 160)
    assert ((w[ring] > 0) & (w[ring] < 1)).all()
    assert (lim == H.HEADLAND_ROCK_SLOPE_DEG).all()


def test_world_noise_is_the_same_in_a_window_of_the_map():
    big, small = _area(200), _area(50, x0=X0 + 100, y0=Y0 + 140)
    a, b = H.world_noise(big, 10.0, 3), H.world_noise(small, 10.0, 3)
    # small's cells: columns 50..99, rows (200 - 70 - 50)..(200 - 70)
    assert np.allclose(a[80:130, 50:100], b)
    assert -1.0 <= a.min() < -0.5 and 0.5 < a.max() <= 1.0


# --------------------------------------------------------------------------- #
# the headland rock rule
# --------------------------------------------------------------------------- #
def _plane(area, deg):
    """Ground rising northward at `deg` degrees, 1 m above the sea at the south."""
    _x, y = _xy(area)
    return ((y - Y0) * math.tan(math.radians(deg)) + 1.5).astype("float32")


def test_steep_green_ground_in_a_headland_is_rock_without_the_ndvi_gate():
    area = _area()
    land = np.ones(area.shape, bool)
    zones = H.headland_zones({"headlands": [ZONE]})
    x, y = _xy(area)
    core = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1]) < 100
    for deg, want in ((38.0, 0.95), (24.0, 0.0)):
        dem = _plane(area, deg)
        rock = H.headland_rock(area, zones, _slope(dem), dem, land)
        assert rock[core].mean() >= want if want else not rock[core].any()
        assert not rock[~(np.hypot(x - ZONE["center"][0], y - ZONE["center"][1]) < 160)].any()
    # through build_surface_masks: green scrub (NDVI 0.5) at 38 degrees
    dem = _plane(area, 38.0)
    bid = np.full(area.shape, 2, np.uint8)
    reg = {"land": land, "slope_deg": _slope(dem), "elev": dem}
    ndvi = np.full(area.shape, 0.5, "float32")
    m = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=ndvi, headlands=[ZONE])
    assert m["rock"][core].mean() > 0.95 and not m["sage_scrub"][core].all()
    m0 = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=ndvi)      # no headland: no change
    assert "rock" not in m0 and m0["sage_scrub"].all()


def test_headland_rock_takes_ribs_before_gullies_and_its_edge_is_ragged():
    area = _area()
    x, y = _xy(area)
    # a 31-degree face (under the 32-degree limit) with ribs and gullies 24 m apart
    dem = _plane(area, 31.0) + 2.0 * np.sin((x - X0) / 24.0 * 2 * np.pi).astype("float32")
    zones = H.headland_zones({"headlands": [ZONE]})
    rock = H.headland_rock(area, zones, _slope(dem), dem, np.ones(area.shape, bool))
    core = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1]) < 100
    rel = H.local_relief(dem, area.cell_m)
    assert rock[core & (rel > 1.0)].mean() > 0.7
    assert rock[core & (rel < -1.0)].mean() < 0.2
    # the edge across the plane is not a straight contour
    rows_with_rock = [np.nonzero(rock[:, c])[0] for c in range(80, 120)]
    assert len({int(r.max()) for r in rows_with_rock if len(r)}) > 3


def test_headland_rock_leaves_thin_lines_and_the_swash_alone():
    area = _area()
    zones = H.headland_zones({"headlands": [ZONE]})
    dem = np.full(area.shape, 5.0, "float32")
    slope = np.zeros(area.shape, "float32")
    slope[100, 50:150] = 45.0                      # a berm face one cell wide
    slope[60:80, 90:110] = 45.0                    # a 40 m face
    rock = H.headland_rock(area, zones, slope, dem, np.ones(area.shape, bool))
    assert not rock[100].any() and rock[65:75, 95:105].all()
    dem[60:80, 90:110] = 0.5                       # under HEADLAND_MIN_ELEV_M: wet sand
    assert not H.headland_rock(area, zones, slope, dem, np.ones(area.shape, bool)).any()


def test_bare_scrub_is_rock_from_38_degrees_green_scrub_from_55():
    area = _area(50)
    bid = np.full(area.shape, 2, np.uint8)
    slope = np.full(area.shape, 42.0, "float32")
    ndvi = np.full(area.shape, 0.05, "float32"); ndvi[:, 25:] = 0.15
    reg = {"land": np.ones(area.shape, bool), "slope_deg": slope}
    m = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=ndvi)
    assert m["rock"][:, :25].all() and not m["rock"][:, 25:].any()
    assert m["sage_scrub"][:, 25:].all()
    # no NDVI: the old rule alone (55 degrees)
    m = E.build_surface_masks(bid, reg, area, _BIOMES)
    assert "rock" not in m


# --------------------------------------------------------------------------- #
# rocky grass
# --------------------------------------------------------------------------- #
def test_steep_bare_golden_grass_becomes_rocky_grass_in_patches():
    area = _area(100)
    bid = np.full(area.shape, 3, np.uint8); bid[:, 80:] = 4          # golden grass | pasture
    slope = np.full(area.shape, 33.0, "float32"); slope[:, 40:60] = 15.0
    ndvi = np.full(area.shape, 0.05, "float32"); ndvi[50:, :40] = 0.2
    slope[0:4, 60:64] = 33.0                                          # 64 m2: too small
    reg = {"land": np.ones(area.shape, bool), "slope_deg": slope}
    m = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=ndvi)
    stony = m["rocky_grass"] > 0
    assert stony[:50, 4:36].all()                     # steep and bare
    assert not stony[50:, :40].any()                  # steep and green: golden grass
    assert not stony[:, 44:56].any()                  # gentle
    assert not stony[:, 80:].any()                    # pasture is not golden grass
    assert not (stony & (m["dry_grass"] > 0)).any()   # it takes the cells over
    assert "rock" not in m                            # and is not rock paint
    assert "rocky_grass" not in E.build_surface_masks(bid, reg, area, _BIOMES)   # no NDVI


def test_rocky_grass_takes_the_split_golden_grass_masks_too():
    area = _area(40)
    masks = {"dry_grass_gold": np.full(area.shape, 255, np.uint8),
             "sage_scrub": np.zeros(area.shape, np.uint8)}
    got = H.rocky_grass(area, masks, np.full(area.shape, 40.0), np.full(area.shape, 0.0))
    assert got.all()


def test_rocky_grass_has_a_place_a_material_and_a_family():
    assert E.SURFACE_PAINT_ORDER.index("dry_grass") < E.SURFACE_PAINT_ORDER.index("rocky_grass") \
        < E.SURFACE_PAINT_ORDER.index("dune")
    assert "rocky_grass" in E.SURFACE_GRAY
    ps = open(os.path.join(ROOT, "enfusion", "tools", "Write-SurfaceLayers.ps1"), encoding="utf-8").read()
    assert re.search(r"rocky_grass\s*=\s*'\{43236F0D0C8412D1\}Terrains/BiomeBrain/BB_RockyGrass_01\.emat'", ps)
    fam = re.search(r'new\[\] \{ "grass", "dry_grass"[^}]*\}', ps).group(0)
    assert '"rocky_grass"' in fam                      # a crowded block hands it back to grass
    mat = open(os.path.join(ADDON, "Terrains", "BiomeBrain", "BB_RockyGrass_01.emat"), encoding="utf-8").read()
    assert "BB_cp_GoldenGrass_01.emat" in mat          # the golden blades
    assert "BB_c_set_RockyGrass_01.conf" in mat and "Debris_Rock_01_Middle_BCR" in mat
    sets = open(os.path.join(ADDON, "Configs", "Clutter", "BiomeBrain", "BB_c_set_RockyGrass_01.conf"),
                encoding="utf-8").read()
    assert "BB_c_collection_rocky_grass_01.conf" in sets
    col = open(os.path.join(ADDON, "Configs", "Clutter", "BiomeBrain", "BB_c_collection_rocky_grass_01.conf"),
               encoding="utf-8").read()
    assert "c_stones_sharp_small_01.conf" in col and "c_rock_debris_sharp_01.conf" in col


def test_rock_material_keeps_its_buff_tint_and_debris_and_takes_a_little_satellite():
    mat = open(os.path.join(ADDON, "Terrains", "BiomeBrain", "BB_Rock_01.emat"), encoding="utf-8").read()
    blend = float(re.search(r"^ SatMapBlend (\S+)", mat, re.M).group(1))
    assert 0.2 <= blend <= 0.4
    assert "c_set_Debris_Rock_01.conf" in mat and re.search(r"^ Color 1\.7 1\.45 1\.1 1", mat, re.M)


def test_point_sur_profile_names_its_headland():
    prof = load_profile(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"))
    z = H.headland_zones(prof.output)
    assert len(z) == 1 and z[0]["center"] == (598604.0, 4018515.0) and z[0]["radius_m"] == 420


# --------------------------------------------------------------------------- #
# outcrops
# --------------------------------------------------------------------------- #
def test_outcrops_are_off_in_every_shipped_profile():
    for path in glob.glob(os.path.join(ROOT, "profiles", "*.yaml")):
        assert O.outcrop_setting(load_profile(path)) is None, os.path.basename(path)


def test_outcrop_models_are_the_games_granite_with_the_right_guids():
    for key, (res, rad, ymin, ymax) in O.OUTCROP_MODELS.items():
        m = re.fullmatch(r"\{([0-9A-F]{16})\}(Prefabs/Rocks/Granite/\w+\.et)", res)
        assert m and STOCK.get(m.group(2)) == m.group(1), res
        assert rad > 0 and ymin <= 0 < ymax
    for table in (O.HEAD_BIG, O.HEAD_CLIFF, O.HEAD_SMALLS, O.SHORE_ROCKS, O.SHORE_ANCHOR):
        assert all(k in O.OUTCROP_MODELS for k, _w, _s in table)


def test_outcrop_settings_are_written_when_on_and_removed_when_off(tmp_path):
    on = B(output={"headlands": [ZONE], "objects": {"outcrops": {"enabled": True, "max": 99999}}})
    off = B(output={"objects": {"outcrops": {"enabled": False}}})
    odir = str(tmp_path / "objects")
    assert O.write_outcrop_settings(odir, on)
    s = json.load(open(os.path.join(odir, O.SETTINGS_FILE)))
    assert s["max"] == O.OUTCROP_MAX and s["headlands"][0]["radius_m"] == 160
    assert not O.write_outcrop_settings(odir, off)
    assert not os.path.exists(os.path.join(odir, O.SETTINGS_FILE))
    assert O.outcrop_setting(B(output={})) is None and O.outcrop_setting(B(output=None)) is None


def test_a_rock_on_flat_ground_stands_level_and_a_little_sunk():
    area = _area(50)
    dem = np.full(area.shape, 10.0, "float32")
    pitch, roll, y = O.seat(dem, area, "boulder_1", 50.0, 50.0, 30.0, 1.0)
    assert pitch == 0 and roll == 0 and 9.7 < y < 9.95


def test_a_rock_on_a_slope_leans_with_it_and_sinks_its_low_side():
    area = _area(50)
    dem = _plane(area, 20.0)                           # rising north
    g = float(O._bilinear(dem, area, np.array([50.0]), np.array([50.0]))[0])
    want = math.degrees(math.atan(O.ALIGN_SHARE * math.tan(math.radians(20.0))))
    pitch, roll, y = O.seat(dem, area, "boulder_1", 50.0, 50.0, 0.0, 1.0)
    assert abs(pitch - want) < 0.5 and abs(roll) < 0.5     # +Z (north) end raised
    pitch, roll, _ = O.seat(dem, area, "boulder_1", 50.0, 50.0, 90.0, 1.0)
    assert abs(pitch) < 0.5 and abs(roll + want) < 0.5     # facing east: its +X (south) side low
    assert y < g - O.EMBED_M                               # the downhill edge is in the ground
    # a cliff piece stands upright
    p, r, _ = O.seat(dem, area, "cliff_1", 50.0, 50.0, 0.0, 0.4)
    assert p == 0 and r == 0
    # on a 60-degree face nothing leans more than MAX_TILT_DEG; a small stone sinks too deep
    steep = _plane(area, 60.0)
    s = O.seat(steep, area, "rock_1", 50.0, 50.0, 0.0, 0.4)
    assert s is None or abs(s[0]) <= O.MAX_TILT_DEG + 0.01
    assert O.seat(steep, area, "stone_3", 50.0, 50.0, 0.0, 0.8) is None


def _coast(n=200):
    """Sea west of x=60 m, a flat beach 3 m up to x=100 m, a 45-degree bluff."""
    area = _area(n)
    x, _y = _xy(area)
    lx = x - X0
    dem = np.where(lx < 60, -2.0, 3.0).astype("float32")
    dem = np.where(lx > 100, 3.0 + (lx - 100), dem).astype("float32")
    return area, dem


def test_shore_groups_sit_at_the_foot_of_the_bluff_out_of_the_swash():
    area, dem = _coast()
    rows, rep = O.place_outcrops(dem, area, sea_level=0.0)
    assert rows and rep["pieces_by_place"]["shore"] == len(rows) and rep["groups"]["headland"] == 0
    xs = np.array([r["x"] for r in rows])
    assert xs.min() > 60 and xs.max() < 112            # on the beach by the bluff (rocks spread 10 m)
    for r in rows:
        assert r["prefab"] in {v[0] for v in O.OUTCROP_MODELS.values()}
    # groups are SHORE_GROUP_SPACING_M apart along the 400 m of coast
    assert 4 <= rep["groups"]["shore"] <= 8


def test_headland_groups_have_an_outcrop_and_boulders_and_the_cap_takes_whole_groups():
    area = _area()
    x, y = _xy(area)
    d = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1])
    dem = (60.0 - 0.45 * d).clip(-5, None).astype("float32")    # a cone, 24 degrees
    rock = (d < 120) & (dem > 1)
    rows, rep = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                                 sea_level=0.0)
    head = [r for r in rows if r["kind"] == "headland"]
    assert rep["groups"]["headland"] >= 20
    assert sum(r["key"].startswith(O.BIG) for r in head) >= 0.8 * rep["groups"]["headland"]
    assert len(head) > 2 * rep["groups"]["headland"]
    lean = np.array([math.hypot(r["pitch"], r["roll"]) for r in head])
    assert lean.max() > 5                               # they lean with the cone
    # the cap: whole groups, and never past OUTCROP_MAX
    few, rep2 = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                                 sea_level=0.0, cap=20)
    assert len(few) <= 20 and rep2["left_out_cap"] == len(rows) - len(few)
    _r, rep3 = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                                sea_level=0.0, cap=10 ** 6)
    assert rep3["cap"] == O.OUTCROP_MAX
    # the same rows every time (a build and `biome-brain objects` agree)
    again, _ = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                                sea_level=0.0)
    assert again == rows


def test_outcrops_keep_off_blocked_ground():
    area = _area()
    x, y = _xy(area)
    d = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1])
    dem = (60.0 - 0.45 * d).clip(-5, None).astype("float32")
    rock = (d < 120) & (dem > 1)
    blocked = np.zeros(area.shape, bool); blocked[:, :100] = True         # the west half
    rows, _ = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                               sea_level=0.0, blocked=blocked)
    assert rows and min(r["x"] for r in rows) >= 200.0


def test_bundle_outcrops_follow_the_switch_file(tmp_path):
    area = _area()
    x, y = _xy(area)
    d = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1])
    dem = (60.0 - 0.45 * d).clip(-5, None).astype("float32")
    from PIL import Image
    (tmp_path / "handoff").mkdir(); (tmp_path / "objects").mkdir()
    Image.fromarray(np.where((d < 120) & (dem > 1), 255, 0).astype(np.uint8)).save(
        tmp_path / "handoff" / "surface_rock.png")
    csv = tmp_path / "objects" / O.CSV_FILE
    assert O.write_bundle_outcrops(str(tmp_path), area, dem) is None and not csv.exists()
    O.write_outcrop_settings(str(tmp_path / "objects"),
                             B(output={"headlands": [ZONE], "objects": {"outcrops": {"enabled": True}}}))
    rep = O.write_bundle_outcrops(str(tmp_path), area, dem)
    lines = csv.read_text().splitlines()
    assert rep["pieces"] == len(lines) > 0
    for ln in lines:
        m = re.fullmatch(r'"\{[0-9A-F]{16}\}Prefabs/Rocks/Granite/\w+\.et"( -?[\d.]+){7}', ln)
        assert m, ln
    assert any(float(ln.split()[5]) != 0 for ln in lines)          # pitch filled in
    os.remove(tmp_path / "objects" / O.SETTINGS_FILE)
    assert O.write_bundle_outcrops(str(tmp_path), area, dem) is None and not csv.exists()


def test_the_plugin_imports_outcrops_with_their_angles_and_leaves_them_seated():
    src = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain",
                            "BB_Features.c"), encoding="utf-8").read()
    files = re.search(r"array<string> files = \{([^}]*)\}", src).group(1)
    assert '"outcrops"' in files
    assert "OUTCROP_PITCH_SIGN * nums[4], yaw, OUTCROP_ROLL_SIGN * nums[5]" in src
    settle = src[src.index("int SettleObjects("):src.index("//! Give the world everything")]
    assert 'StartsWith("BB_Obj_outcrops_")' in settle
