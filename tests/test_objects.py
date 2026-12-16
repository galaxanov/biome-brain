"""objects.py: models chosen per building, pieces along fences and walls, power
poles, sites, the editable mapping, and rows that stay on the map."""

import json
import math
import os
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box      # noqa: E402

from biome_brain import objects, stockmodels                      # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402
from biome_brain.objects import (building_instances, line_instances,   # noqa: E402
                                 linear_instances, point_instances,
                                 pole_stations, power_instances,
                                 site_instances, walk_pieces)

CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0       # SW corner of the test maps


def _area(size=1000, left=E0, bottom=N0):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, left, 0, -1.0, bottom + size),
                       cell_m=1.0, rows=size, cols=size, nodata=-999999.0)


def _reg(area, dem=None):
    return {"dem": np.full(area.shape, 12.0, "float32") if dem is None else dem,
            "land": np.ones(area.shape, bool)}


def _gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols, geometry=list(geoms), crs=CRS)


def _rect(cx, cy, long_m, short_m, bearing=90.0):
    """A footprint long_m x short_m centred on (cx, cy), long side on `bearing`."""
    b = math.radians(bearing)
    ux, uy, vx, vy = math.sin(b), math.cos(b), math.cos(b), -math.sin(b)
    return Polygon([(cx + a * long_m * ux + c * short_m * vx, cy + a * long_m * uy + c * short_m * vy)
                    for a, c in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))])


def _one_model(resource):
    """A mapping whose every bucket holds just this model."""
    m = objects.default_mapping()
    for _hi, key in objects.SIZE_BUCKETS:
        m[key] = {"prefab": [resource], "yaw_offset": 0.0, "scale": 1.0}
    return m


def _model(name):
    return next(r for r in stockmodels.BUILDING_MODELS if stockmodels.short_name(r) == name)


def _rows_text(text):
    out = []
    for line in text.splitlines():
        q = line.index('"', 1)
        out.append((line[1:q], [float(t) for t in line[q + 1:].split()]))
    return out


def _rows(path):
    with open(path) as f:
        return _rows_text(f.read())


# --------------------------------------------------------------------------- #
# the shipped models
# --------------------------------------------------------------------------- #
def test_every_default_model_is_a_full_resource_name():
    names = stockmodels.all_resources()
    assert len(names) > 60
    for n in names:
        assert re.match(r"^\{[0-9A-F]{16}\}Prefabs/.+\.et$", n), n
    # and the mapping an export writes holds no placeholder for man-made classes
    m = objects.default_mapping()
    for key in ("shed", "small", "medium", "large", "fence", "wall", "guardrail",
                "power_pole", "power_pole_minor", "power_tower", "lighthouse"):
        assert objects._models(m[key])
        for p in objects._models(m[key]):
            assert p in names, (key, p)
    # nothing military, Soviet or town-block in the building lists
    for r in stockmodels.BUILDING_MODELS:
        assert not re.search(r"USSR|Military|Town|Church|Pub", r), r


def test_default_building_lists_follow_the_models_own_size():
    m = objects.default_mapping()
    for _hi, key in objects.SIZE_BUCKETS:
        for p in m[key]["prefab"]:
            info = stockmodels.BUILDING_MODELS[p]
            assert objects._bucket_for(info["long"] * info["short"]) == key


# --------------------------------------------------------------------------- #
# pieces along a line
# --------------------------------------------------------------------------- #
def test_pieces_cover_a_straight_line_exactly():
    got = walk_pieces([(0, 0), (30, 0)], [6, 6, 3])
    assert [round(p[0], 3) for p in got] == [0, 6, 12, 18, 24]
    assert all(p[3] == 6 and abs(p[2] - 90.0) < 1e-6 for p in got)


def test_pieces_stop_at_a_corner_and_never_overshoot():
    # 14 m east, a square corner, 9 m north
    got = walk_pieces([(0, 0), (14, 0), (14, 9)], [6, 3])
    east = [p for p in got if abs(p[2] - 90) < 1]
    north = [p for p in got if abs(p[2]) < 1]
    assert len(east) + len(north) == len(got)
    # 6 + 6, then the last 2 m closed by a 3 m piece: the 1 m surplus taken
    # up by 0.3 m at each joint and 0.2 m past each end, nothing doubled
    assert sorted(round(p[0], 3) for p in east) == [-0.2, 5.5, 11.2]
    assert max(p[0] + p[3] for p in east) <= 14 + objects.PIECE_OVERHANG * 3 + 1e-6
    assert sorted(round(p[1], 3) for p in north) == [0, 6]
    assert max(p[1] + p[3] for p in north) <= 9 + 1e-6


def test_long_pieces_on_an_even_slope_short_ones_over_a_hump():
    flat = walk_pieces([(0, 0), (24, 0)], [6, 3], height_at=lambda e, n: 0.0, tol=0.3)
    # a piece lies along the slope (BB_Seat.c), so an even one takes long pieces
    slope = walk_pieces([(0, 0), (24, 0)], [6, 3], height_at=lambda e, n: 0.2 * e, tol=0.3)
    humps = walk_pieces([(0, 0), (24, 0)], [6, 3], height_at=lambda e, n: abs((e % 6) - 3), tol=0.3)
    assert [p[3] for p in flat] == [p[3] for p in slope] == [6, 6, 6, 6]
    assert {p[3] for p in humps} == {3}
    # each covers its length times the cosine of the slope: more pieces, no gap
    steep = walk_pieces([(0, 0, 0.0), (24, 0, 18.0)], [6, 3], tol=0.3)
    assert len(steep) == 6 and steep[1][0] - steep[0][0] == pytest.approx(6 * 0.8, abs=0.31)


def test_a_run_shorter_than_a_piece_gets_one_centred():
    (e, n, brg, ln), = walk_pieces([(0, 0), (2, 0)], [6, 3])
    assert ln == 3 and abs(e - (-0.5)) < 1e-6 and abs(brg - 90) < 1e-6
    assert walk_pieces([(0, 0), (1, 0)], [6, 3]) == []          # under MIN_RUN_M


def test_long_pieces_do_not_cut_across_a_bend():
    # a 30 m radius quarter circle sampled every 2 m
    pts = [(30 * math.sin(a), 30 * (1 - math.cos(a))) for a in np.arange(0, math.pi / 2, 2 / 30)]
    free = walk_pieces(pts, [12, 6, 3], corner_deg=20)
    tight = walk_pieces(pts, [12, 6, 3], corner_deg=20, max_sag=0.3)
    assert max(p[3] for p in free) == 12
    assert max(p[3] for p in tight) == 6      # a 12 m chord bows 0.6 m off the arc


def test_fence_rows_use_the_piece_models_and_stay_on_the_map():
    area = _area(100)
    reg = _reg(area)
    # OSM is fetched by a lat/lon box larger than the map square, so a fence
    # past the edge arrives; Workbench has no ground for it
    fence = _gdf([LineString([(E0 + 50, N0 + 50), (E0 + 250, N0 + 50)])])
    entry = objects.default_mapping()["fence"]
    rows = line_instances(fence, area, reg, entry, kind="fence")
    assert rows and max(r["x"] + r["length_m"] for r in rows) <= 100.0 + 1e-6
    # 50 m of level fence: eight 6 m pieces and the end closed by a 3 m one
    assert sorted(r["length_m"] for r in rows) == [3.0] + [6.0] * 8
    by_len = dict(zip(entry["prefab"], entry["lengths_m"]))
    assert all(by_len[r["prefab"]] == r["length_m"] for r in rows)
    # the piece runs along its +X, which points at bearing yaw + 90
    assert all(abs((r["yaw"] + 90) % 360 - 90) < 1e-6 for r in rows)


def test_one_model_with_a_spacing_still_works():
    area = _area(100)
    fence = _gdf([LineString([(E0 + 10, N0 + 50), (E0 + 30, N0 + 50)])])
    entry = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 4, "yaw_offset": 90}
    rows = line_instances(fence, area, _reg(area), entry, kind="fence")
    assert [r["x"] for r in rows] == [10, 14, 18, 22, 26]
    assert all(r["yaw"] == 180.0 for r in rows)


def test_fence_cap_keeps_the_fences_near_buildings():
    area = _area(1000)
    reg = _reg(area)
    near = LineString([(E0 + 100, N0 + 100), (E0 + 160, N0 + 100)])     # 10 pieces
    far = LineString([(E0 + 700, N0 + 700), (E0 + 790, N0 + 700)])      # 15 pieces
    entry = dict(objects.default_mapping()["fence"], max=12)
    rows = line_instances(_gdf([far, near]), area, reg, entry, kind="fence",
                          near=[(E0 + 110, N0 + 110)])
    assert len(rows) == 10 and max(r["x"] for r in rows) < 200
    assert line_instances(_gdf([far, near]), area, reg, dict(entry, max=0), kind="fence") == []


def test_tree_rows_and_points_still_stamp():
    # features.py plants mapped tree rows and single trees with these
    area = _area(100)
    reg = _reg(area)
    row = _gdf([LineString([(E0 + 50, N0 + 50), (E0 + 250, N0 + 50)])])
    rows = linear_instances(row, area, reg, kind="tree", prefab="T", spacing=3.0)
    assert rows and max(r["x"] for r in rows) <= 100.0
    pts = _gdf([Point(E0 + 10, N0 + 10), Point(E0 - 10, N0 + 10)])
    assert len(point_instances(pts, area, reg, kind="tree", prefab="T")) == 1


# --------------------------------------------------------------------------- #
# power
# --------------------------------------------------------------------------- #
def test_mapped_poles_keep_their_place_and_gaps_are_filled():
    line = LineString([(0, 0), (400, 0)])
    st = pole_stations(line, [100.0, 300.0], 50.0)
    assert 100.0 in st and 300.0 in st
    assert st == sorted(st) and len(set(round(d, 2) for d in st)) == len(st)
    assert st == [0, 50, 100, 150, 200, 250, 300, 350, 400]
    # a line drawn 10 m past its last pole gets no extra pole at its very end
    assert pole_stations(LineString([(0, 0), (310, 0)]), [100.0, 300.0], 50.0)[-1] == 300.0


def test_a_line_with_no_mapped_pole_gets_ends_and_corners():
    line = LineString([(0, 0), (120, 0), (120, 80)])
    st = pole_stations(line, [], 50.0)
    assert st[0] == 0 and st[-1] == 200 and 120.0 in st
    assert st == [0, 60, 120, 160, 200]


def test_poles_on_a_line_are_not_doubled_and_loose_ones_go_to_powertowers():
    area = _area(1000)
    reg = _reg(area)
    line = LineString([(E0 + 100, N0 + 500), (E0 + 500, N0 + 500)])
    minor = LineString([(E0 + 100, N0 + 700), (E0 + 170, N0 + 700)])
    lines = _gdf([line, minor], kind=["line", "minor_line"])
    nodes = _gdf([Point(E0 + 200, N0 + 500), Point(E0 + 400, N0 + 500.5),   # on the line
                  Point(E0 + 800, N0 + 800)],                             # on no line
                 kind=["pole", "pole", "tower"])
    m = objects.default_mapping()
    on_line, loose, splines = power_instances(lines, nodes, area, reg, m)
    xs = sorted(round(r["x"]) for r in on_line if r["prefab"] == m["power_pole"]["prefab"])
    assert xs == [100, 150, 200, 250, 300, 350, 400, 450, 500]       # each once
    assert sum(r["prefab"] == m["power_pole_minor"]["prefab"] for r in on_line) == 3
    assert [(round(r["x"]), r["prefab"]) for r in loose] == [(800, m["power_tower"]["prefab"])]
    assert all(r["kind"] == "powertower" for r in loose)
    # a pole's cross-arm lies across the line: wires run along the model's +Z
    assert all(abs(r["yaw"] - 90.0) < 1e-6 for r in on_line)
    assert {s["key"] for s in splines} == {"power_pole", "power_pole_minor"}


def test_a_line_with_a_mapped_tower_uses_the_tower_model():
    area = _area(1000)
    lines = _gdf([LineString([(E0 + 100, N0 + 500), (E0 + 500, N0 + 500)])], kind=["line"])
    nodes = _gdf([Point(E0 + 300, N0 + 500)], kind=["tower"])
    m = objects.default_mapping()
    rows, loose, _s = power_instances(lines, nodes, area, _reg(area), m)
    assert not loose and {r["prefab"] for r in rows} == {m["power_tower"]["prefab"]}
    assert sorted(round(r["x"]) for r in rows) == [100, 200, 300, 400, 500]   # 80 m spans


def test_pole_cap_widens_the_spans():
    area = _area(1000)
    lines = _gdf([LineString([(E0 + 100, N0 + 500), (E0 + 900, N0 + 500)])], kind=["line"])
    m = objects.default_mapping()
    rows, _l, _s = power_instances(lines, None, area, _reg(area), m, cap=10)
    assert 2 <= len(rows) <= 10


# --------------------------------------------------------------------------- #
# buildings
# --------------------------------------------------------------------------- #
def test_buildings_past_the_map_edge_are_dropped():
    area = _area(100)
    houses = _gdf([box(E0 + 40, N0 + 40, E0 + 50, N0 + 50),
                   box(E0 + 140, N0 + 40, E0 + 150, N0 + 50)])
    assert len(building_instances(houses, area, _reg(area))) == 1


def test_a_model_is_never_much_bigger_than_its_footprint():
    area = _area(1000)
    rng = np.random.default_rng(3)
    polys = [_rect(E0 + 100 + 80 * (i % 10), N0 + 100 + 80 * (i // 10),
                   float(rng.uniform(4, 60)), float(rng.uniform(3, 25)),
                   float(rng.uniform(0, 180))) for i in range(100)]
    rows = building_instances(_gdf(polys), area, _reg(area))
    assert len(rows) == 100
    for r in rows:
        long_m, short_m, _b = objects._footprint_dims(r["poly"])
        info = stockmodels.BUILDING_MODELS[r["prefab"]]
        fits_any = any(v["long"] <= long_m * objects.FIT_GROW + objects.FIT_PAD_M
                       and v["short"] <= short_m * objects.FIT_GROW + objects.FIT_PAD_M
                       for v in stockmodels.BUILDING_MODELS.values())
        if fits_any:
            assert info["long"] <= long_m * objects.FIT_GROW + objects.FIT_PAD_M + 1e-6
            assert info["short"] <= short_m * objects.FIT_GROW + objects.FIT_PAD_M + 1e-6
    # and there is variety: many models, not one per size class
    assert len({r["prefab"] for r in rows}) >= 15


def test_a_window_and_the_full_map_pick_the_same_house():
    full = _area(1000)
    window = _area(200, left=E0 + 300, bottom=N0 + 400)
    polys = [_rect(E0 + 350 + 30 * i, N0 + 450 + 20 * i, 14 + i, 8, 30 * i) for i in range(5)]
    a = building_instances(_gdf(polys), full, _reg(full))
    b = building_instances(_gdf(polys), window, _reg(window))
    assert len(a) == len(b) == 5
    for ra, rb in zip(a, b):
        assert ra["prefab"] == rb["prefab"] and ra["yaw"] == rb["yaw"]
        assert abs((ra["x"] + E0) - (rb["x"] + E0 + 300)) < 1e-6      # the same spot on the ground
        assert abs((ra["z"] + N0) - (rb["z"] + N0 + 400)) < 1e-6


def test_yaw_follows_the_models_long_axis():
    area = _area(200)
    fp = _gdf([_rect(E0 + 100, N0 + 100, 14.0, 8.0, bearing=90.0)])     # long side east-west
    # long on the model's X: +X must point east or west, so yaw is 0 or 180
    x_long = building_instances(fp, area, _reg(area), _one_model(_model("House_Wooden_E_1I01")))[0]
    assert stockmodels.BUILDING_MODELS[x_long["prefab"]]["axis"] == "x"
    assert round(x_long["yaw"]) % 180 == 0
    # long on the model's Z: +Z (north at yaw 0) must point east or west
    z_long = building_instances(fp, area, _reg(area), _one_model(_model("Garage_E_01")))[0]
    assert stockmodels.BUILDING_MODELS[z_long["prefab"]]["axis"] == "z"
    assert round(z_long["yaw"]) % 180 == 90


def test_the_pivot_is_shifted_so_the_model_sits_on_the_footprint():
    area = _area(200)
    res = _model("FarmHouse_E_1L01")                 # its middle is 2.2 m off its pivot
    info = stockmodels.BUILDING_MODELS[res]
    fp = _gdf([_rect(E0 + 100, N0 + 100, 21.0, 16.0, bearing=35.0)])
    r = building_instances(fp, area, _reg(area), _one_model(res))[0]
    yaw = math.radians(r["yaw"])
    # the model's middle: pivot + offset turned by yaw (+X east, +Z north at yaw 0)
    mx = r["x"] + info["ox"] * math.cos(yaw) + info["oz"] * math.sin(yaw)
    mz = r["z"] - info["ox"] * math.sin(yaw) + info["oz"] * math.cos(yaw)
    assert abs(mx - 100) < 1e-6 and abs(mz - 100) < 1e-6
    assert math.hypot(r["x"] - 100, r["z"] - 100) > 2.0


def test_a_single_string_and_an_unknown_model_still_work():
    area = _area(200)
    fp = _gdf([_rect(E0 + 100, N0 + 100, 14.0, 8.0, bearing=40.0)])
    m = objects.default_mapping()
    for _hi, key in objects.SIZE_BUCKETS:
        m[key] = {"prefab": "{0123456789ABCDEF}Prefabs/My/House.et", "yaw_offset": 90.0, "scale": 1.5}
    r = building_instances(fp, area, _reg(area), m)[0]
    assert r["prefab"] == "{0123456789ABCDEF}Prefabs/My/House.et"
    assert abs(r["yaw"] - 130.0) < 1e-4 and r["scale"] == 1.5
    assert abs(r["x"] - 100) < 1e-6 and abs(r["z"] - 100) < 1e-6       # pivot = the middle
    # a placeholder is passed through for the plugin to resolve, its offset too
    m["small"] = {"prefab": "PLACEHOLDER_SMALL", "yaw_offset": 90.0}
    m["shed"] = {"prefab": "PLACEHOLDER_SHED", "yaw_offset": 90.0}
    r = building_instances(fp, area, _reg(area), m)[0]
    assert r["prefab"] in ("PLACEHOLDER_SMALL", "PLACEHOLDER_SHED")
    assert abs(r["yaw"] - 40.0) < 1e-4


def test_tiny_footprints_are_left_out_and_counted():
    area = _area(200)
    fp = _gdf([box(E0 + 50, N0 + 50, E0 + 51.5, N0 + 51.5), _rect(E0 + 100, N0 + 100, 10, 6)])
    dropped = {}
    assert len(building_instances(fp, area, _reg(area), dropped=dropped)) == 1
    assert dropped == {"tiny": 1}


def test_house_tags_decide_house_or_outbuilding():
    area = _area(1000)
    polys = [_rect(E0 + 100 + 60 * i, N0 + 500, 14.0, 8.0) for i in range(12)]
    houses = building_instances(_gdf(polys, building=["house"] * 12), area, _reg(area))
    garages = building_instances(_gdf(polys, building=["garage"] * 12), area, _reg(area))
    assert all(stockmodels.BUILDING_MODELS[r["prefab"]]["house"] for r in houses)
    assert not any(stockmodels.BUILDING_MODELS[r["prefab"]]["house"] for r in garages)
    # untagged: some of each
    mixed = building_instances(_gdf(polys), area, _reg(area))
    kinds = {stockmodels.BUILDING_MODELS[r["prefab"]]["house"] for r in mixed}
    assert kinds == {True, False}


def test_a_smaller_model_on_a_steep_slope():
    area = _area(200)
    fp = _gdf([_rect(E0 + 100, N0 + 100, 22.0, 16.0)], building=["house"])
    level = building_instances(fp, area, _reg(area))[0]
    # 30 % slope across the map: 6.6 m of rise under a 22 m house
    ramp = np.tile((np.arange(200) * 0.3).astype("float32"), (200, 1))
    steep = building_instances(fp, area, _reg(area, ramp))[0]
    assert steep["long_m"] * steep["short_m"] < level["long_m"] * level["short_m"]
    rise = objects._relief(_reg(area, ramp), area, E0 + 100, N0 + 100, 90.0,
                           steep["long_m"], steep["short_m"])
    assert rise <= 6.6
    # smaller, but never a garden shed on a house outline
    assert steep["long_m"] * steep["short_m"] >= objects.FIT_MIN_FILL_LOW * 22 * 16 - 1e-6


def test_the_entity_budget_swaps_in_plain_models_then_drops_outbuildings():
    area = _area(1000)
    polys = [_rect(E0 + 100 + 60 * (i % 10), N0 + 100 + 60 * (i // 10), 15.0, 9.0)
             for i in range(40)]
    fp = _gdf(polys, building=["house"] * 40)
    free = building_instances(fp, area, _reg(area))
    assert sum(r["nested"] for r in free) > 2000
    dropped = {}
    lean = building_instances(fp, area, _reg(area), budget=600, dropped=dropped)
    assert sum(r["nested"] for r in lean) <= 600
    assert len(lean) == 40 and not dropped          # plainer models were enough
    tight = building_instances(fp, area, _reg(area), budget=10, dropped=dropped)
    assert sum(r["nested"] for r in tight) <= 10 and dropped["over_budget"] == 40 - len(tight)


def test_buildings_geojson_rows_carry_their_own_placement(tmp_path):
    area = _area(200)
    # an off-map footprint and a tiny one sit between the placed ones: the
    # old writer paired rows by position and gave buildings each other's data
    polys = [_rect(E0 + 40, N0 + 40, 12, 7), _rect(E0 + 400, N0 + 40, 12, 7),
             box(E0 + 80, N0 + 80, E0 + 81, N0 + 81), _rect(E0 + 150, N0 + 150, 30, 12, 20)]
    fp = objects._footprints(_gdf(polys), area)
    assert len(fp) == 3                                     # the off-map one is gone
    rows = building_instances(fp, area, _reg(area))
    path = objects.write_objects_geojson(fp, rows, str(tmp_path / "buildings.geojson"))
    g = gpd.read_file(path).to_crs(CRS)
    assert list(g["placed"]) == [True, False, True]
    for _, f in g[g["placed"]].iterrows():
        c = f.geometry.centroid
        r = min(rows, key=lambda r: math.hypot(r["centre"][0] - c.x, r["centre"][1] - c.y))
        assert f["model"] == r["model"]
        assert abs(f["world_x"] - r["x"]) < 0.01 and abs(f["world_z"] - r["z"]) < 0.01
        assert abs(f["area_m2"] - f.geometry.area) < 1.0


# --------------------------------------------------------------------------- #
# sites
# --------------------------------------------------------------------------- #
def _circle(cx, cy, d):
    return Point(cx, cy).buffer(d / 2.0, quad_segs=8)


def test_sites_models_and_the_outline_under_a_structure():
    area = _area(1000)
    reg = _reg(area)
    light = box(E0 + 100, N0 + 100, E0 + 108, N0 + 108)
    hut = box(E0 + 300, N0 + 300, E0 + 310, N0 + 308)
    sites = _gdf(
        [light, Point(E0 + 104, N0 + 104),                    # the lighthouse, drawn twice
         _circle(E0 + 200, N0 + 200, 2.5), _circle(E0 + 204, N0 + 200, 3.0),   # 1.25 m apart
         _circle(E0 + 220, N0 + 200, 6.0),
         _circle(E0 + 260, N0 + 200, 14.0), Point(E0 + 265, N0 + 230),
         Point(E0 + 305, N0 + 304),                           # toilets inside the hut
         Point(E0 + 400, N0 + 400), Point(E0 + 500, N0 + 500),
         LineString([(E0 + 600, N0 + 600), (E0 + 700, N0 + 600)])],
        kind=["lighthouse", "lighthouse", "storage_tank", "storage_tank", "storage_tank",
              "storage_tank", "storage_tank", "toilet", "toilet", "camp_site", "guard_rail"])
    m = objects.default_mapping()
    footprints = _gdf([light, hut])
    rows, structures = site_instances(sites, area, reg, m, buildings=footprints.geometry)
    got = [r["site"] for r in rows]
    assert got.count("lighthouse") == 1
    assert sorted(k for k in got if k.startswith("storage_tank")) == [
        "storage_tank", "storage_tank_large", "storage_tank_small", "storage_tank_small",
        "storage_tank_small"]                                 # two side by side stay two
    assert got.count("toilet") == 1                           # not the one in the hut
    # a table, and no campfire: the game's only one burns from the start
    assert got.count("picnic_table") == 1 and got.count("fireplace") == 0
    assert "fireplace" not in m
    assert all(r["prefab"] == m[r["site"]]["prefab"] and r["kind"] == "sites" for r in rows)
    # whoever wants the fire maps it
    lit = dict(m, fireplace={"prefab": stockmodels.FIREPLACE_LIT})
    rows2, _s = site_instances(sites, area, reg, lit, buildings=footprints.geometry)
    table = next(r for r in rows2 if r["site"] == "picnic_table")
    fire = next(r for r in rows2 if r["site"] == "fireplace")
    assert abs(math.hypot(table["x"] - fire["x"], table["z"] - fire["z"]) - 2.5) < 1e-6
    # the lighthouse outline gets no house; the hut does
    import shapely
    b = building_instances(footprints, area, reg, m, exclude=shapely.unary_union(structures))
    assert len(b) == 1 and abs(b[0]["centre"][0] - (E0 + 305)) < 1


def test_a_camp_ground_gets_a_table_per_600_m2():
    area = _area(1000)
    sites = _gdf([box(E0 + 100, N0 + 100, E0 + 160, N0 + 140),      # 2,400 m2
                  box(E0 + 400, N0 + 400, E0 + 600, N0 + 600)],     # 40,000 m2
                 kind=["camp_site", "camp_site"])
    rows, _s = site_instances(sites, area, _reg(area), objects.default_mapping())
    small = [r for r in rows if r["x"] < 200 and r["site"] == "picnic_table"]
    big = [r for r in rows if r["x"] > 300 and r["site"] == "picnic_table"]
    assert len(small) == 4 and len(big) > 40               # as many as stand clear, up to 67
    m = objects.default_mapping()
    m["_settings"]["limits"] = {"camp_tables": 10}
    few, _s = site_instances(sites, area, _reg(area), m)
    assert sum(r["x"] > 300 and r["site"] == "picnic_table" for r in few) == 10
    again, _s = site_instances(sites, area, _reg(area), objects.default_mapping())
    assert [(r["x"], r["z"]) for r in rows] == [(r["x"], r["z"]) for r in again]


def test_site_kinds_from_osm_tags():
    k = objects._site_kind
    assert k({"man_made": "tower"}) == "mast"
    assert k({"man_made": "tower", "tower:type": "communication"}) == "mast"
    assert k({"man_made": "tower", "tower:type": "observation"}) is None
    assert k({"man_made": "storage_tank"}) == "storage_tank"
    assert k({"amenity": "toilets"}) == "toilet"
    assert k({"tourism": "camp_site", "man_made": float("nan")}) == "camp_site"
    assert k({"barrier": "guard_rail"}) == "guard_rail"
    assert k({"tourism": "viewpoint"}) is None


# --------------------------------------------------------------------------- #
# the mapping file
# --------------------------------------------------------------------------- #
def test_mapping_keeps_user_edits_and_follows_new_defaults(tmp_path, monkeypatch):
    d = str(tmp_path)
    first = objects.resolve_mapping(d)
    assert first == objects.default_mapping()
    objects.write_mapping(first, os.path.join(d, objects.MAPPING_FILE))
    # the user swaps the fence; everything else is untouched
    m = json.load(open(os.path.join(d, objects.MAPPING_FILE)))
    m["fence"] = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 4.0}
    m["_settings"]["power_wires"] = True
    json.dump(m, open(os.path.join(d, objects.MAPPING_FILE), "w"))
    # ... and a later version ships another wall
    new_wall = {"prefab": ["{FEDCBA9876543210}Prefabs/New/Wall.et"], "lengths_m": [5.0]}
    real = objects.default_mapping

    def newer():
        out = real()
        out["wall"] = dict(new_wall)
        return out
    monkeypatch.setattr(objects, "default_mapping", newer)
    got = objects.resolve_mapping(d)
    assert got["fence"] == m["fence"]                 # the edit stays
    assert got["wall"] == new_wall                    # an untouched entry follows the new default
    assert got["_settings"]["power_wires"] is True
    # the profile's mapping wins over both
    prof = {"mapping": {"fence": {"prefab": "{1111111111111111}Prefabs/Profile/Fence.et"}}}
    assert objects.resolve_mapping(d, prof)["fence"] == prof["mapping"]["fence"]


def test_mapping_from_an_older_export_keeps_filled_entries_and_old_keys(tmp_path):
    old = {"_note": "x",
           "small": {"prefab": "PLACEHOLDER_SMALL", "yaw_offset": 0.0, "scale": 1.0},
           "fence": {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 2.5},
           "powerline": {"prefab": "{2222222222222222}Prefabs/My/Pole.et", "spacing_m": 60.0},
           "powertower": {"prefab": "PLACEHOLDER_POWER_TOWER"}}
    json.dump(old, open(tmp_path / objects.MAPPING_FILE, "w"))
    got = objects.resolve_mapping(str(tmp_path))
    d = objects.default_mapping()
    assert got["small"] == d["small"]                         # a placeholder: today's models
    assert got["fence"] == old["fence"]
    # the old key 'powerline' never reached the plugin (it looked up 'power_pole')
    assert got["power_pole"] == old["powerline"] and "powerline" not in got
    assert got["power_tower"] == d["power_tower"]


# --------------------------------------------------------------------------- #
# the whole export
# --------------------------------------------------------------------------- #
class _Prof:
    name = "t"
    sources: dict = {}

    def __init__(self, objects_cfg=None):
        self.output = {"objects": objects_cfg} if objects_cfg is not None else {}


def _fake_osm(monkeypatch, layers, calls=None):
    """Answer osm.fetch_features from `layers` (name -> gdf); a missing name fails."""
    from biome_brain import osm

    def fetch(area, tags, *, name, cache_dir=None, ttl_days=30, keep_geom=None):
        if calls is not None:
            calls.append(name)
        if name not in layers:
            raise RuntimeError(f"OSM download of '{name}' failed")
        return osm._postprocess(layers[name], area, keep_geom)
    monkeypatch.setattr(osm, "fetch_features", fetch)


def _layers():
    return {
        "buildings": _gdf([_rect(E0 + 100, N0 + 100, 14, 8), _rect(E0 + 300, N0 + 300, 6, 4),
                           box(E0 + 500, N0 + 500, E0 + 508, N0 + 508)],
                          building=["house", "shed", "yes"]),
        "barriers": _gdf([LineString([(E0 + 50, N0 + 50), (E0 + 110, N0 + 50)]),
                          LineString([(E0 + 50, N0 + 70), (E0 + 74, N0 + 70)])],
                         barrier=["fence", "wall"]),
        "powerlines": _gdf([LineString([(E0 + 100, N0 + 800), (E0 + 400, N0 + 800)])],
                           power=["line"]),
        "powertowers": _gdf([Point(E0 + 200, N0 + 800), Point(E0 + 700, N0 + 700)],
                            power=["pole", "pole"]),
        "sites": _gdf([Point(E0 + 504, N0 + 504), Point(E0 + 600, N0 + 600)],
                      man_made=["lighthouse", None], tourism=[None, "camp_site"]),
    }


def test_export_writes_every_class_with_real_models(tmp_path, monkeypatch):
    area = _area(1000)
    _fake_osm(monkeypatch, _layers())
    out = str(tmp_path / "objects")
    rep = objects.export_objects(_reg(area), area, _Prof(), out, source="osm")
    c = rep["counts"]
    assert c == {"sites": 2, "buildings": 2, "fence": 10, "wall": 3,
                 "powerline": 7, "powertower": 1}
    assert rep["placeholders"] == 0 and rep["source_used"] == "osm" and rep["kept"] == []
    assert rep["dropped"] == {"under_a_site": 1}              # the outline under the lighthouse
    assert sum(rep["models"].values()) == 2 and rep["nested_entities"] > 0
    for name in ("buildings", "fences", "walls", "powerlines", "powertowers", "sites"):
        for prefab, v in _rows(os.path.join(out, name + ".csv")):
            assert re.match(r"^\{[0-9A-F]{16}\}Prefabs/.+\.et$", prefab), (name, prefab)
            assert 0 <= v[0] <= 1000 and 0 <= v[2] <= 1000
    # what was read is kept beside the CSVs, class by class
    v = gpd.read_file(os.path.join(out, "vectors.geojson"))
    assert sorted(set(v["obj_class"])) == ["fence", "powerline", "powertower", "site", "wall"]
    assert os.path.exists(os.path.join(out, objects.MAPPING_DEFAULTS_FILE))
    assert not os.path.exists(tmp_path / objects.POWER_LAYER)


def test_a_failed_download_leaves_the_class_as_it_was(tmp_path, monkeypatch):
    area = _area(1000)
    out = str(tmp_path / "objects")
    _fake_osm(monkeypatch, _layers())
    objects.export_objects(_reg(area), area, _Prof(), out, source="osm")
    fences = _rows(os.path.join(out, "fences.csv"))
    vectors = gpd.read_file(os.path.join(out, "vectors.geojson"))
    # Overpass is down for barriers and power; nothing is cached
    layers = _layers()
    for name in ("barriers", "powerlines"):
        del layers[name]
    _fake_osm(monkeypatch, layers)
    rep = objects.export_objects(_reg(area), area, _Prof(), out, source="osm")   # no raise
    # the fences are laid again from the lines the last export kept
    again = _rows(os.path.join(out, "fences.csv"))
    assert [p for p, _v in again] == [p for p, _v in fences]
    assert rep["counts"]["fence"] == 10 and rep["counts"]["powerline"] == 7
    kept = gpd.read_file(os.path.join(out, "vectors.geojson"))
    assert sorted(kept["obj_class"]) == sorted(vectors["obj_class"])


def test_a_failed_download_with_nothing_to_fall_back_on_keeps_the_csv(tmp_path, monkeypatch):
    area = _area(1000)
    out = tmp_path / "objects"
    out.mkdir()
    (out / "fences.csv").write_text('"OLD" 1 2 3 0 0 0 1\n')
    layers = _layers()
    del layers["barriers"]
    _fake_osm(monkeypatch, layers)
    rep = objects.export_objects(_reg(area), area, _Prof(), str(out), source="osm")
    assert (out / "fences.csv").read_text() == '"OLD" 1 2 3 0 0 0 1\n'
    assert rep["counts"]["fence"] == 1 and "fence" in rep["kept"] and "wall" in rep["kept"]
    assert rep["counts"]["buildings"] == 2


def test_a_failed_download_reads_the_old_cache(tmp_path, monkeypatch):
    from biome_brain import osm
    area = _area(1000)
    cache = tmp_path / "cache"
    cache.mkdir()
    tags = {"barrier": ["fence", "wall"]}
    _layers()["barriers"].to_file(osm._cache_path(str(cache), "barriers", area, tags), driver="GPKG")
    layers = _layers()
    del layers["barriers"]
    _fake_osm(monkeypatch, layers)            # the fetch itself fails (an expired cache)
    out = str(tmp_path / "objects")
    rep = objects.export_objects(_reg(area), area, _Prof(), out, source="osm",
                                 cache_dir=str(cache))
    assert rep["counts"]["fence"] == 10 and rep["counts"]["wall"] == 3 and rep["kept"] == []


def test_no_osm_reads_no_osm(tmp_path, monkeypatch):
    area = _area(1000)
    calls = []
    _fake_osm(monkeypatch, _layers(), calls)
    rep = objects.export_objects(_reg(area), area, _Prof(), str(tmp_path / "o"),
                                 source="osm", use_osm=False)
    assert calls == [] and sum(rep["counts"].values()) == 0


def test_sites_fall_back_to_the_geofabrik_extract(tmp_path, monkeypatch):
    area = _area(1000)
    shp = tmp_path / "extract"
    shp.mkdir()
    pts = _gdf([Point(E0 + 600, N0 + 600), Point(E0 + 650, N0 + 650), Point(E0 + 700, N0 + 700)],
               fclass=["lighthouse", "bench", "toilet"]).to_crs("EPSG:4326")
    pts.to_file(shp / "gis_osm_pois_free_1.shp")
    monkeypatch.setattr(objects, "_fetch_osm", lambda *a, **k: None)       # Overpass is down
    monkeypatch.setattr("biome_brain.geofabrik.local_clip", lambda path, bbox: path)
    got = objects._load_sites(area, shp_dir=str(shp))
    assert sorted(got["kind"]) == ["lighthouse", "toilet"]
    assert objects._load_sites(area, shp_dir=None) is None


def test_power_wires_write_a_layer_instead_of_pole_rows(tmp_path, monkeypatch):
    area = _area(1000)
    _fake_osm(monkeypatch, _layers())
    out = str(tmp_path / "objects")
    rep = objects.export_objects(_reg(area), area, _Prof({"power_wires": True}), out, source="osm")
    layer = (tmp_path / objects.POWER_LAYER).read_text()
    gen = stockmodels.POWER["power_pole"][2]
    assert rep["wires"] == 1 and rep["counts"]["powerline"] == 0
    assert layer.count("SplineShapeEntity Road_Power_") == 1
    # the plugin reads the generator as everything after "fq: " on the line
    head = next(l for l in layer.splitlines() if l.startswith("SplineShapeEntity"))
    assert head.endswith("fq: " + gen)
    assert "coords 100.000 12.000 800.000" in layer
    # the spline's points are close enough that it cannot bow off the line
    xs = [float(l.split()[1]) for l in layer.splitlines() if l.strip().startswith("Position")]
    assert xs[0] == 0 and xs[-1] == 300 and max(np.diff(xs)) <= objects.POWER_SPLINE_SEG_M
    assert rep["counts"]["powertower"] == 1                   # the loose pole is still a row
    # wires off again: the layer goes, the poles come back
    rep = objects.export_objects(_reg(area), area, _Prof({"power_wires": False}), out, source="osm")
    assert not (tmp_path / objects.POWER_LAYER).exists() and rep["counts"]["powerline"] == 7


def _bundle(tmp_path, area, monkeypatch):
    """A small built bundle: manifest, heightmap.asc and an object export."""
    b = tmp_path / "bundle"
    (b / "objects").mkdir(parents=True)
    left, bottom, right, top = area.bounds
    json.dump({"crs": CRS, "grid": {"bounds": [left, bottom, right, top], "cell_m": 1.0,
                                    "rows": area.rows, "cols": area.cols}},
              open(b / "manifest.json", "w"))
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {area.cols}\nnrows {area.rows}\nxllcorner {left}\nyllcorner {bottom}\n"
                "cellsize 1\nNODATA_value -9999\n")
        np.savetxt(f, np.full(area.shape, 12.0), fmt="%g")
    _fake_osm(monkeypatch, _layers())
    objects.export_objects(_reg(area), area, _Prof(), str(b / "objects"), source="osm")
    return b


def test_objects_command_repicks_after_a_mapping_edit(tmp_path, monkeypatch):
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    names = ("buildings.csv", "fences.csv", "powerlines.csv", "sites.csv")
    before = {n: _rows(str(b / "objects" / n)) for n in names}
    from biome_brain import osm
    monkeypatch.setattr(osm, "fetch_features", None)          # a re-pick downloads nothing
    rep = objects.refresh_bundle_objects(str(b))
    # nothing edited: the same rows again (GeoJSON holds positions to a few cm)
    for n in names:
        a, c = before[n], _rows(str(b / "objects" / n))
        assert [p for p, _v in a] == [p for p, _v in c], n
        for (_p, v), (_q, w) in zip(a, c):
            assert all(abs(x - y) < 0.01 for x, y in zip(v[:3], w[:3])), n
            assert abs((v[3] - w[3] + 180) % 360 - 180) < 0.01, n        # yaw: 0 is 360
    assert rep["counts"]["fence"] == 10
    # the user picks one fence model with its own length, and a house
    path = b / "objects" / objects.MAPPING_FILE
    m = json.load(open(path))
    m["fence"] = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 5.0,
                  "yaw_offset": 270.0}
    m["shed"] = m["small"] = {"prefab": [_model("Barn_E_02")]}
    json.dump(m, open(path, "w"))
    from biome_brain.cli import main
    assert main(["objects", str(b)]) == 0
    fences = _rows(str(b / "objects" / "fences.csv"))
    assert len(fences) == 12 and {p for p, _v in fences} == {m["fence"]["prefab"]}
    assert {p for p, _v in _rows(str(b / "objects" / "buildings.csv"))} == {_model("Barn_E_02")}
    # the edit survives the re-pick
    assert json.load(open(path))["fence"] == m["fence"]


def test_overture_buildings_carry_their_class(monkeypatch):
    """The Overture query also reads `class` (house, garage, barn ...), so the
    house / outbuilding choice works there too. duckdb is faked: no network."""
    import sys
    import types
    area = _area(1000)
    polys = gpd.GeoSeries([_rect(E0 + 100, N0 + 100, 14, 8), _rect(E0 + 300, N0 + 300, 14, 8),
                           _rect(E0 + 5000, N0 + 300, 14, 8)], crs=CRS).to_crs("EPSG:4326")
    asked = []

    class _Con:
        def execute(self, sql, params=None):
            asked.append(sql)
            return self

        def fetchall(self):
            if "duckdb_extensions" in asked[-1]:
                return [("spatial",), ("httpfs",)]      # installed: nothing to download
            return [(g.wkb, c) for g, c in zip(polys, ["house", None, "garage"])]
    monkeypatch.setitem(sys.modules, "duckdb", types.SimpleNamespace(connect=lambda: _Con()))
    g = objects._load_overture_buildings(area)
    assert '"class"' in asked[-1]
    assert len(g) == 2                                   # the one off the map is clipped
    assert g["building"].iloc[0] == "house" and not isinstance(g["building"].iloc[1], str)
    rows = building_instances(g, area, _reg(area))
    assert len(rows) == 2 and stockmodels.BUILDING_MODELS[rows[0]["prefab"]]["house"]


def _fake_duckdb(monkeypatch, answer):
    """duckdb whose query gives `answer` (rows, or an error to raise); the calls."""
    import sys
    import types
    calls = []

    class _Con:
        def execute(self, sql, params=None):
            self.sql = sql
            return self

        def fetchall(self):
            if "duckdb_extensions" in self.sql:          # they are installed
                return [("spatial",), ("httpfs",)]
            if isinstance(answer, BaseException):
                raise answer
            return answer

    def connect():
        calls.append(1)
        return _Con()
    monkeypatch.setitem(sys.modules, "duckdb", types.SimpleNamespace(connect=connect))
    return calls


def test_overture_buildings_are_kept_per_window(monkeypatch, tmp_path, capsys):
    area, cache = _area(1000), str(tmp_path / "osm")
    polys = gpd.GeoSeries([_rect(E0 + 100, N0 + 100, 14, 8), _rect(E0 + 300, N0 + 300, 14, 8)],
                          crs=CRS).to_crs("EPSG:4326")
    calls = _fake_duckdb(monkeypatch, [(g.wkb, c) for g, c in zip(polys, ["house", None])])
    load = lambda a, **k: objects.load_building_footprints(a, cache_dir=cache, use_osm=False, **k)
    first, used, notes = load(area), [], []
    again = load(area, used=used, notes=notes)                  # from the copy: no query
    assert len(calls) == 1 and used == ["overture"] and notes == []
    assert len(again) == 2 and list(again["building"])[0] == "house"
    assert [g.wkb for g in again.geometry] == [g.wkb for g in first.geometry]
    assert "NOTE" not in capsys.readouterr().out
    # a new release that cannot be read: the copy of the old one, said aloud
    monkeypatch.setattr(objects._load_overture_buildings, "__kwdefaults__",
                        {**objects._load_overture_buildings.__kwdefaults__, "release": "2027-01-20.0"})
    for error in (OSError("no network"), SystemExit(77)):
        _fake_duckdb(monkeypatch, error)
        notes = []
        assert len(load(area, notes=notes)) == 2
        assert "the copy of release 2026-11-18.0 saved earlier is used" in notes[0]
        assert "NOTE: " + notes[0] in capsys.readouterr().out
    # another window has no copy: a refused download stops, a failure falls back to OSM
    other = _area(600)
    with pytest.raises(SystemExit):
        load(other)
    _fake_duckdb(monkeypatch, OSError("no network"))
    notes, used = [], []
    monkeypatch.setattr(objects, "_load_osm_buildings", lambda *a, **k: first)
    assert len(load(other, notes=notes, used=used)) == 2
    assert used == ["osm"] and "the buildings come from OpenStreetMap" in notes[0]
    assert load(other, source="overture", notes=notes) is None and "no new buildings" in notes[1]
    # an answer with nothing in it is kept too
    calls = _fake_duckdb(monkeypatch, [])
    assert len(load(other, source="overture")) == 0 == len(load(other, source="overture"))
    assert len(calls) == 1


def test_the_export_reports_a_fall_back_to_osm(monkeypatch, tmp_path):
    from types import SimpleNamespace
    _fake_duckdb(monkeypatch, OSError("no network"))
    monkeypatch.setattr(objects, "_load_osm_buildings", lambda *a, **k: _gdf([]))
    monkeypatch.setattr(objects, "_fetch_osm", lambda *a, **k: None)
    _s, _m, meta = objects.gather_objects(_area(1000), SimpleNamespace(output={}, sources={}, name="x"),
                                          str(tmp_path / "x" / "objects"), cache_dir=str(tmp_path))
    assert meta["source_used"] == "osm" and "no network" in meta["source_notes"][0]
