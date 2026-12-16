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
    # the bare half is rock, its edge frayed into the green scrub (fray_bare_scrub)
    rock = m["rock"] > 0
    assert rock[:, :19].all() and not rock[:, 31:].any()
    assert 0.2 < rock[:, 19:31].mean() < 0.8
    assert (m["sage_scrub"] > 0)[:, 31:].all()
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
    ndvi[:, 80:] = 0.3            # green pasture (dry pasture is golden grass: batch 1)
    slope[0:4, 60:64] = 33.0                                          # 64 m2: too small
    reg = {"land": np.ones(area.shape, bool), "slope_deg": slope}
    m = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=ndvi)
    stony = m["rocky_grass"] > 0
    assert stony[:50, 4:36].all()                     # steep and bare
    assert not stony[50:, :40].any()                  # steep and green: golden grass
    assert not stony[:, 44:56].any()                  # gentle
    assert not stony[:, 80:].any()                    # green pasture is not golden grass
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
    assert "BB_c_stones_sharp_01.conf" in col and "BB_c_rock_debris_01.conf" in col


def test_rock_material_takes_a_little_of_the_photo_and_grows_no_loose_stones():
    mat = open(os.path.join(ADDON, "Terrains", "BiomeBrain", "BB_Rock_01.emat"), encoding="utf-8").read()
    blend = float(re.search(r"^ SatMapBlend (\S+)", mat, re.M).group(1))
    assert blend == 0.2 and re.search(r"^ SatMapBrightness 0\.33", mat, re.M)
    assert "ClutterConfig" not in mat


def test_point_sur_profile_names_its_headland():
    prof = load_profile(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"))
    z = H.headland_zones(prof.output)
    assert len(z) == 1 and z[0]["center"] == (598604.0, 4018515.0) and z[0]["radius_m"] == 420


# --------------------------------------------------------------------------- #
# outcrops
# --------------------------------------------------------------------------- #
def test_outcrops_are_on_at_point_sur_only():
    for path in glob.glob(os.path.join(ROOT, "profiles", "*.yaml")):
        on = O.outcrop_setting(load_profile(path)) is not None
        assert on == (os.path.basename(path) == "point-sur-20k.yaml"), os.path.basename(path)


def test_outcrop_tables_name_known_models():
    for key, (res, rad, ymin, ymax) in O.OUTCROP_MODELS.items():
        assert rad > 0 and ymin <= 0 < ymax          # the files: tests/test_bluffcolor.py
    for table in (O.HEAD_BIG, O.HEAD_CLIFF, O.HEAD_SMALLS, O.SHORE_ROCKS, O.SHORE_ANCHOR,
                  O.FACE_ROCKS, O.SURF_ROCKS):
        assert all(k in O.OUTCROP_MODELS for k, _w, _s in table)


def test_outcrop_settings_are_written_when_on_and_removed_when_off(tmp_path):
    on = B(output={"headlands": [ZONE], "objects": {"outcrops": {"enabled": True, "max": 99999}}})
    off = B(output={"objects": {"outcrops": {"enabled": False}}})
    odir = str(tmp_path / "objects")
    assert O.write_outcrop_settings(odir, on)
    s = json.load(open(os.path.join(odir, O.SETTINGS_FILE)))
    assert s["max"] == 99999 and s["headlands"][0]["radius_m"] == 160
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
    g = float(O._height(dem, area, np.array([50.0]), np.array([50.0]))[0])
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
    assert rep["pieces_by_place"]["cliff"] == 0              # no rock paint
    rows = [r for r in rows if r["kind"] == "shore"]
    assert rows and rep["pieces_by_place"]["shore"] == len(rows) and rep["groups"]["headland"] == 0
    # the sea within 40 m of a bluff has rocks; those in 2 m of water stand out of it
    x, _y = _xy(area)
    near = np.where(x - X0 > 80, 3.0 + (x - X0 - 80), dem).astype("float32")
    surf = [r for r in O.place_outcrops(near, area, sea_level=0.0)[0] if r["kind"] == "surf"]
    assert surf and max(r["x"] for r in surf) < 61
    assert all(r["y"] + O.OUTCROP_MODELS[r["key"]][3] * r["scale"] >= O.SURF_MIN_OUT_M for r in surf)
    xs = np.array([r["x"] for r in rows])
    assert xs.min() > 60 and xs.max() < 112            # on the beach by the bluff (rocks spread 10 m)
    for r in rows:
        assert r["prefab"] in {v[0] for v in O.OUTCROP_MODELS.values()}
    # groups are SHORE_GROUP_SPACING_M apart along the 400 m of coast
    assert 10 <= rep["groups"]["shore"] <= 400 / O.SHORE_GROUP_SPACING_M * 2
    # on sand paint most groups stay out
    few, _r = O.place_outcrops(dem, area, sea_level=0.0, sand=np.ones(area.shape, bool))
    assert 0 < sum(r["kind"] == "shore" for r in few) < 0.6 * len(rows)


def test_no_dark_cliff_rock_on_the_road_cut_or_on_red_soil():
    """A pile stood on the orange cut above Highway 1. Under the road is sea
    cliff, above it the road's cut; a bridge and a farm track cut nothing."""
    from shapely.geometry import LineString
    from biome_brain.objects import _Roads
    area, dem = _coast()
    dem = np.where(dem > 3, 3 + (dem - 3) * 1.2, dem).astype("float32")
    rock, (left, bottom) = dem > 3, area.bounds[:2]
    line = LineString([(left + 135, bottom), (left + 135, bottom + 400)])

    def cliff(hw, **kw):
        rows, rep = O.place_outcrops(dem, area, rock=rock, sea_level=0.0, roads=_Roads([(line, hw)]), **kw)
        assert sum(r["kind"] != "cliff" for r in rows) == others
        return {(r["key"], r["x"], r["z"]) for r in rows if r["kind"] == "cliff"}, rep["left_out_road_or_soil"]
    others = sum(r["kind"] != "cliff" for r in O.place_outcrops(dem, area, rock=rock, sea_level=0.0)[0])
    track, n = cliff("track")
    assert n == 0 and any(x > 145 for _k, x, _z in track)
    bridge, n = cliff("primary", bed=np.zeros(area.shape, bool))
    assert n == 0
    road, n = cliff("primary", bed=np.ones(area.shape, bool))
    half = _Roads([(line, "primary")]).half[0]
    assert n > 0 and max(x for _k, x, _z in road) < 135 - half - O.ROADSIDE_M + 0.01
    under = {r for r in bridge if r[1] < 115}
    assert under and len(under & road) >= 0.9 * len(under)         # the sea cliff keeps its rocks
    # red soil: the rocks go where a third of their footprint is on it
    x, _y = _xy(area)
    _r, rep = O.place_outcrops(dem, area, rock=rock, sea_level=0.0, red=x - left > 120)
    red = [r["x"] for r in _r if r["kind"] == "cliff"]
    assert rep["left_out_road_or_soil"] > 0 and red and max(red) < 125


def test_cliff_pieces_stand_on_rock_faces_by_the_sea_off_soil_and_roads():
    area, dem = _coast()
    dem = np.where(dem > 3, 3 + (dem - 3) * 1.2, dem).astype("float32")      # a 50-degree face
    rock = dem > 3
    x, _y = _xy(area)
    rows, rep = O.place_outcrops(dem, area, rock=rock, sea_level=0.0,
                                 soil=lambda where: where & (x - X0 > 140))
    face = [r for r in rows if r["kind"] == "cliff"]
    assert rep["groups"]["cliff"] > 10 and any(r["key"].startswith("cliff") for r in face)
    anchors = [r["x"] for r in face if r["key"].startswith(O.BIG)]
    assert 100 < min(anchors) and max(anchors) < 141            # none on the red soil above
    for r in face:
        if r["key"].startswith("cliff"):
            assert r["pitch"] == 0 and (r["yaw"] + 26) % 360 > 180       # faces the sea (west)

    class Roads:                                      # a road at x = 130 m
        kinds = ()

        def __len__(self):
            return 1

        def clear(self, e, n, gap):
            return abs(e - X0 - 130) >= gap
    off, _ = O.place_outcrops(dem, area, rock=rock, sea_level=0.0, roads=Roads())
    for r in off:
        rad = O.OUTCROP_MODELS[r["key"]][1] * r["scale"]
        assert abs(r["x"] - 130) >= O.ROAD_GAP_M + rad           # no part of it over the road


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
    # a cap leaves out whole groups; without one nothing is left out
    few, rep2 = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                                 sea_level=0.0, cap=20)
    assert len(few) <= 20 and rep2["left_out_cap"] == len(rows) - len(few)
    assert rep["cap"] is None and rep["left_out_cap"] == 0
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
        m = re.fullmatch(r'"\{[0-9A-F]{16}\}Prefabs/Rocks/BiomeBrain/ShoreRocks/\w+\.et"( -?[\d.]+){7}', ln)
        assert m, ln
    assert any(float(ln.split()[5]) != 0 for ln in lines)          # pitch filled in
    os.remove(tmp_path / "objects" / O.SETTINGS_FILE)
    assert O.write_bundle_outcrops(str(tmp_path), area, dem) is None and not csv.exists()


def test_the_plugin_imports_outcrops_with_their_angles_and_leaves_them_seated():
    src = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain",
                            "BB_Features.c"), encoding="utf-8").read()
    files = re.search(r"array<string> files = \{([^}]*)\}", src).group(1)
    assert '"outcrops"' in files
    assert "Seat().Axes(yaw, Math.Tan(nums[5] * Math.DEG2RAD), Math.Tan(nums[4] * Math.DEG2RAD))" in src
    settle = src[src.index("int SettleObjects("):src.index("//! Give the world everything")]
    assert 'StartsWith("BB_Obj_outcrops_")' in settle


# --------------------------------------------------------------------------- #
# fixes after review: memory, windows, widths, validation, spacing, reports
# --------------------------------------------------------------------------- #
def test_noise_at_one_cell_is_the_full_maps_noise_at_that_cell():
    big = _area(120)
    full = H.world_noise(big, 10.0, 5)
    x, y = _xy(big)
    for r, c in ((0, 0), (37, 91), (119, 5)):
        one = H.world_noise(big, 10.0, 5, window=(r, r + 1, c, c + 1))
        assert one.shape == (1, 1) and one[0, 0] == full[r, c]
        assert H.noise_at(x[r, c], y[r, c], 10.0, 5) == full[r, c]


def test_zone_window_covers_the_zone_and_nothing_far_from_it():
    area = _area()
    zones = H.headland_zones({"headlands": [ZONE]})
    r0, r1, c0, c1 = H.zone_window(area, zones)
    assert (r0, r1, c0, c1) == (20, 180, 20, 180)           # 200 +/- 160 m on 2 m cells
    assert H.zone_window(area, zones, 1000.0) == (0, 200, 0, 200)   # clipped to the grid
    far = H.headland_zones({"headlands": [{"center": [X0 + 5000, Y0], "radius_m": 50}]})
    assert H.zone_window(area, far) is None
    assert not H.headland_rock(area, far, np.full(area.shape, 60.0), None,
                               np.ones(area.shape, bool)).any()


def test_a_window_that_cuts_a_zone_gives_the_full_maps_strength_and_rock():
    # the reviewer's case: a 1200 m map and a window whose west edge is 204 m in
    zone = {"name": "point_sur", "center": [X0 + 600, Y0 + 600], "radius_m": 420}
    zones = H.headland_zones({"headlands": [zone]})
    full = _area(600)
    win = _area(498, x0=X0 + 204, y0=Y0)
    wf, _ = H.headland_strength(full, zones)
    ww, _ = H.headland_strength(win, zones)
    sub = (slice(600 - 498, 600), slice(102, 600))
    assert np.allclose(wf[sub], ww, atol=1e-6)
    x, y = _xy(full)
    dem = (((x - X0) * 0.7 + (y - Y0) * 0.2) + 6 * np.sin((x - X0) / 30.0)).astype("float32")
    land = np.ones(full.shape, bool)
    rf = H.headland_rock(full, zones, _slope(dem), dem, land)
    rw = H.headland_rock(win, zones, _slope(dem[sub]), dem[sub], land[sub])
    inner = (slice(10, None), slice(10, None))          # away from the window's own edge
    assert rf[sub].any() and (rf[sub][inner] == rw[inner]).all()


def test_polygon_zones_fade_from_their_edge():
    area = _area()
    poly = {"polygon": [[X0 + 40, Y0 + 40], [X0 + 360, Y0 + 40], [X0 + 360, Y0 + 360],
                        [X0 + 40, Y0 + 360]], "fade_m": 50}
    w, _ = H.headland_strength(area, H.headland_zones({"headlands": [poly]}))
    x, y = _xy(area)
    d = np.minimum.reduce([x - X0 - 40, X0 + 360 - x, y - Y0 - 40, Y0 + 360 - y])
    inside = d > 0
    assert np.allclose(w[inside], np.clip(d[inside] / 50.0, 0, 1), atol=1e-5)
    assert (w[~inside] == 0).all()


def test_the_headland_rules_use_little_memory_on_a_big_grid():
    import tracemalloc
    area = _area(3000)                                  # 9 M cells, a zone of 160 m
    zones = H.headland_zones({"headlands": [ZONE]})
    slope = np.full(area.shape, 20.0, "float32")
    land = np.ones(area.shape, bool)
    masks = {"dry_grass": np.zeros(area.shape, np.uint8)}
    masks["dry_grass"][:200, :200] = 255
    slope[:200, :200] = 35.0                            # steep bare grass: candidates
    ndvi = np.zeros(area.shape, "float32")
    tracemalloc.start()
    H.headland_rock(area, zones, slope, slope, land)
    rock_peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.reset_peak()
    assert H.rocky_grass(area, masks, slope, ndvi)[:200, :200].all()
    grass_peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    cells = area.rows * area.cols
    assert rock_peak < 2 * cells               # the full-size answer (1 byte a cell) and the window
    assert grass_peak < 8 * cells              # bool masks and one float32 slope copy, no float64 grid


def test_open_width_is_the_same_width_in_metres_on_1_and_2_m_cells():
    for cell in (1.0, 2.0):
        for width_m, kept in ((4.0, False), (6.0, True), (8.0, True)):
            m = np.zeros((80, 80), bool)
            n = int(round(width_m / cell))
            m[10:70, 20:20 + n] = True
            got = H.open_width(m, H.HEADLAND_MIN_WIDTH_M, cell)
            assert got.any() == kept and (not kept or (got == m).all()), (cell, width_m)


def test_bad_headlands_and_outcrop_settings_stop_the_profile_load(tmp_path):
    from biome_brain.profile import ProfileError
    text = ("profile: t\nsources: {}\nbiomes:\n  annual_grassland: {kind: grass, weight: 0.0, "
            "when: null}\nfallback: {biome: annual_grassland}\noutput: %s\n")

    def load(output):
        p = tmp_path / "p.yaml"
        p.write_text(text % output)
        return load_profile(str(p))

    good = load("{headlands: [{center: [1, 2], radius_m: 50, rock_slope_deg: 30, fade_m: 20}], "
                "objects: {outcrops: {enabled: true, max: 900}}}")
    assert O.outcrop_setting(good)["max"] == 900
    load("{objects: {outcrops: true}}")
    for bad in ("{headlands: [{center: [1, 2]}]}", "{headlands: [{polygon: [[0, 0], [1, 1]]}]}",
                "{headlands: [x]}", "{headlands: 5}", "{headlands: [{center: [a, b], radius_m: 5}]}",
                "{headlands: [{center: [1, 2], radius_m: 5, rock_slope_deg: 95}]}",
                "{headlands: [{center: [1, 2], radius_m: 5, fade_m: 0}]}",
                "{objects: {outcrops: {enabled: true, max: '1,500'}}}",
                "{objects: {outcrops: {enabled: true, max: -1}}}",
                "{objects: {outcrops: {enabled: true, max: 1.5}}}",
                "{objects: {outcrops: {enabled: yes please}}}",
                "{objects: {outcrops: [1]}}"):
        with pytest.raises(ProfileError):
            load(bad)


def test_a_groups_small_rocks_do_not_stand_inside_each_other_or_the_outcrop():
    area = _area()
    x, y = _xy(area)
    d = np.hypot(x - ZONE["center"][0], y - ZONE["center"][1])
    dem = (60.0 - 0.45 * d).clip(-5, None).astype("float32")
    rock = (d < 120) & (dem > 1)
    rows, _ = O.place_outcrops(dem, area, rock=rock, zones=H.headland_zones({"headlands": [ZONE]}),
                               sea_level=0.0)
    coast_area, coast = _coast()
    shore, _ = O.place_outcrops(coast, coast_area, sea_level=0.0)
    for group in (rows, shore):
        for i, a in enumerate(group):
            ra = O.OUTCROP_MODELS[a["key"]][1] * a["scale"]
            for b in group[i + 1:]:
                rb = O.OUTCROP_MODELS[b["key"]][1] * b["scale"]
                dd = math.hypot(a["x"] - b["x"], a["z"] - b["z"])
                big_a, big_b = a["key"].startswith(O.BIG), b["key"].startswith(O.BIG)
                if big_a and big_b:
                    continue                            # outcrops of two groups: 22 m apart
                if big_a or big_b:
                    assert dd >= O.ANCHOR_CLEAR_SHARE * (ra if big_a else rb) - 1e-6
                else:
                    assert dd >= O.SMALL_GAP_SHARE * (ra + rb) - 1e-6


def test_the_import_guide_lists_outcrops(tmp_path):
    from biome_brain.enfusion_import import _present
    (tmp_path / "objects").mkdir()
    assert not any(lbl == "Coast rocks" for lbl, _p, _d in _present(str(tmp_path)))
    (tmp_path / "objects" / O.CSV_FILE).write_text("")
    (tmp_path / "report.json").write_text(json.dumps({"objects": {"outcrops": {"pieces": 855}}}))
    got = {lbl: d for lbl, _p, d in _present(str(tmp_path))}
    assert got["Coast rocks"] == "objects/outcrops.csv (855 static rocks)"


def test_a_repick_with_outcrops_off_drops_their_report_and_manifest_row(tmp_path):
    from biome_brain import objects as OB
    rep = {"objects": {"counts": {}, "outcrops": {"pieces": 855, "groups": {}}}}
    (tmp_path / "report.json").write_text(json.dumps(rep))
    (tmp_path / "manifest.json").write_text(json.dumps({"layers": [
        {"layer": "outcrops", "file": "objects/outcrops.csv", "count": 855}]}))
    OB._update_bundle_report(str(tmp_path), {"counts": {}})
    assert "outcrops" not in json.loads((tmp_path / "report.json").read_text())["objects"]
    man = json.loads((tmp_path / "manifest.json").read_text())
    assert not any(r.get("layer") == "outcrops" for r in man["layers"])
    # on: the row stays
    OB._update_bundle_report(str(tmp_path), {"counts": {}, "outcrops": {"pieces": 12, "groups": {}}})
    assert json.loads((tmp_path / "report.json").read_text())["objects"]["outcrops"]["pieces"] == 12
