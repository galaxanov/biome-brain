"""Look tiles: the tiles file, viewpoint frames, the memory guard and the
bundle crop (looktiles.py)."""
import json
import os

import numpy as np
import pytest

from biome_brain import looktiles as lt


def test_tiles_file_is_sound():
    cfg = lt.load_tiles()
    s = cfg["tile_m"]
    assert s == 1024
    names = [t["name"] for t in cfg["tiles"]]
    assert names == ["terrace", "dunes", "rock", "highway", "gully"]
    cell = cfg["map"]["cell_m"]
    for t in cfg["tiles"]:
        x0, z0 = t["map_sw"]
        # on the map's grid and inside the map
        assert x0 % 64 == 0 and z0 % 64 == 0
        assert 0 <= x0 and x0 + s <= cfg["map"]["size_m"]
        assert 0 <= z0 and z0 + s <= cfg["map"]["size_m"]
        assert 4 <= len(t["viewpoints"]) <= 6
        heights = [v["height"] for v in t["viewpoints"]]
        assert any(h < 3 for h in heights) and 25 in heights
        for v in t["viewpoints"]:
            assert 0 <= v["x"] <= s and 0 <= v["z"] <= s
        e0, n0, e1, n1 = lt.tile_window(cfg, t)
        assert e1 - e0 == s and n1 - n0 == s
        assert (e0 - cfg["map"]["utm_sw"][0]) % cell == 0


def test_viewpoint_frames_are_the_same_place():
    cfg = lt.load_tiles()
    t = lt.get_tile(cfg, "dunes")
    a = lt.viewpoints(cfg, t, "tile")["viewpoints"]
    b = lt.viewpoints(cfg, t, "map")["viewpoints"]
    for u, v in zip(a, b):
        assert v["x"] - u["x"] == pytest.approx(t["map_sw"][0])
        assert v["z"] - u["z"] == pytest.approx(t["map_sw"][1])
        assert u["yaw"] == v["yaw"] and u["height"] == v["height"]
    # the judges' view f16 sits where the 5 km view file has it
    f16 = [v for v in b if v["name"].startswith("f16")][0]
    assert (f16["x"], f16["z"]) == (900, 2300)


def test_tile_window_margin():
    cfg = lt.load_tiles()
    t = lt.get_tile(cfg, "rock")
    e0, n0, e1, n1 = lt.tile_window(cfg, t, 128)
    assert (e1 - e0, n1 - n0) == (1024 + 256, 1024 + 256)
    assert e0 == 598224 + 0 - 128


def test_memory_guard():
    # 32 GB PC keeping 20% free: at most 25.6 GB in use
    assert lt.may_start(4, 32, 12)            # 12 - 4 = 8 >= 6.4
    assert not lt.may_start(4, 32, 10)        # 10 - 4 = 6 < 6.4
    assert lt.may_start(4, 0, 0)              # unknown memory: no guard


def test_clip_line_splits_and_interpolates():
    pts = [(-10, 0, 5), (10, 10, 5), (10, 20, 30), (30, 30, 30)]
    parts = lt._clip_line(pts, 0, 0, 20, 20)
    assert len(parts) == 1
    p = parts[0]
    assert p[0] == pytest.approx((0, 5, 5))
    assert p[-1] == pytest.approx((10, 16, 20))
    # leaves and comes back: two parts
    pts = [(5, 0, 5), (150, 0, 5), (150, 0, 50), (5, 0, 50)]
    assert len(lt._clip_line(pts, 0, 0, 100, 100)) == 2
    # a piece under 20 m is left out; an old point under 2 m from the edge goes
    assert lt._clip_line([(90, 0, 5), (150, 0, 5)], 0, 0, 100, 100) == []
    p = lt._clip_line([(50, 0, 5), (99, 0, 5), (150, 0, 5)], 0, 0, 100, 100)[0]
    assert len(p) == 2 and p[-1][0] == pytest.approx(100)


def _mini_bundle(d, n=8, cell=2.0):
    os.makedirs(os.path.join(d, "handoff"))
    os.makedirs(os.path.join(d, "objects"))
    h = np.arange(n * n, dtype=float).reshape(n, n)     # row 0 = north
    with open(os.path.join(d, "heightmap.asc"), "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 1000.0\nyllcorner 2000.0\ncellsize {cell}\nNODATA_value -9999\n")
        for r in h:
            f.write(" ".join(f"{v:.2f}" for v in r) + "\n")
    from PIL import Image
    m = np.zeros((n, n), np.uint8)
    m[0, 0] = 255                                           # NW corner cell
    Image.fromarray(m).save(os.path.join(d, "handoff", "surface_sand.png"))
    json.dump({"layers": []}, open(os.path.join(d, "handoff", "surface_layers.json"), "w"))
    with open(os.path.join(d, "objects", "trees.csv"), "w") as f:
        f.write('"A" 1.000 5.000 1.000 0 0 0 1\n"B" 9.000 5.000 9.000 0 0 0 1\n')
    with open(os.path.join(d, "handoff", "vegetation_outlines.txt"), "w") as f:
        f.write("# outlines\nAREA mixed 2 oak - 0.5\n0 0\n16 0\n16 16\n0 16\nEND\n")
    with open(os.path.join(d, "roads.layer"), "w") as f:
        f.write("// roads\n\nSplineShapeEntity Road_1 { // track | prefab: X\n coords 0.000 1.000 4.000\n Points {\n"
                "  ShapePoint sp_0 {\n   Position 0.000 0.000 0.000\n  }\n"
                "  ShapePoint sp_1 {\n   Position 16.000 2.000 0.000\n  }\n }\n}\n")
    json.dump({"grid": {"rows": n, "cols": n, "cell_m": cell, "bounds": [1000, 2000, 1000 + n * cell, 2000 + n * cell]},
               "local_origin": {"easting": 1000, "northing": 2000}, "environment": "ca-coast"},
              open(os.path.join(d, "manifest.json"), "w"))
    return h


def test_crop_bundle(tmp_path):
    src = str(tmp_path / "src")
    h = _mini_bundle(src)
    dst = str(tmp_path / "dst")
    rep = lt.crop_bundle(src, 8.0, 8.0, 8.0, dst)            # the NE quarter: cols 4-7, rows 0-3
    a = np.loadtxt(os.path.join(dst, "heightmap.asc"), skiprows=6)
    assert np.array_equal(a, h[0:4, 4:8])
    hdr = open(os.path.join(dst, "heightmap.asc")).read().split("\n")[:6]
    assert "1008.0000" in hdr[2] and "2008.0000" in hdr[3]
    from PIL import Image
    m = np.asarray(Image.open(os.path.join(dst, "handoff", "surface_sand.png")))
    assert m.shape == (4, 4) and m.max() == 0               # the painted cell was in the NW quarter
    rows = open(os.path.join(dst, "objects", "trees.csv")).read().split("\n")
    assert rows[0].startswith('"B" 1.000 5.000 1.000')
    assert rep["objects"]["trees.csv"] == (1, 2)
    vo = open(os.path.join(dst, "handoff", "vegetation_outlines.txt")).read()
    assert vo.count("AREA") == 1 and "8.00 8.00" in vo and "0.00 0.00" in vo
    road = open(os.path.join(dst, "roads.layer")).read()
    assert "coords -0.000" not in road and "coords 0.000 1.500 -4.000" not in road
    assert road.count("SplineShapeEntity") == 0             # the road runs at z = 4, south of the square
    man = json.load(open(os.path.join(dst, "manifest.json")))
    assert man["grid"]["cols"] == 4 and man["grid"]["bounds"][:2] == [1008, 2008]
    assert man["environment"] == "ca-coast"


def test_fidelity_of_a_crop_with_itself(tmp_path):
    src = str(tmp_path / "src")
    _mini_bundle(src)
    a = str(tmp_path / "a")
    lt.crop_bundle(src, 0.0, 0.0, 8.0, a)
    res = lt.fidelity(a, src, 0.0, 0.0, scratch=str(tmp_path / "ref"))
    assert res["rasters"]["heightmap.asc"]["identical_pct"] == 100.0
    assert res["masks"]["surface_sand.png"]["identical_pct"] == 100.0
    assert res["objects"]["trees.csv"]["matched_pct"] == 100.0
    assert res["forests"]["mixed"]["iou"] == 1.0
    assert "heightmap.asc" in lt.fidelity_table(res)


def test_crop_png_of_a_window_cut_off_at_the_map_edge(tmp_path):
    from PIL import Image
    # 40 m wide, 48 m high, 1 px per m; the pixel value is the row from the north
    a = np.repeat(np.arange(48, dtype="uint8")[:, None], 40, axis=1)
    src, dst = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    Image.fromarray(a).save(src)
    assert lt._crop_png(src, dst, 0, 8, 32, 40, 48)
    b = np.asarray(Image.open(dst))
    assert b.shape == (32, 32) and b[0, 0] == 48 - 8 - 32 and b[-1, 0] == 48 - 8 - 1
    assert not lt._crop_png(src, dst, 0, 8, 32, 40, 40)


def test_jobs_get_their_own_seabed_cache(tmp_path):
    (tmp_path / "seabed_cache").mkdir()
    (tmp_path / "seabed_cache" / "terr_13_1_2.tif").write_bytes(b"tile")
    (tmp_path / "seabed_cache" / "gebco_autofill.tif").write_bytes(b"another build's")
    d = lt.seed_seabed_cache(str(tmp_path / "heightmap.tif"), str(tmp_path / "job"))
    assert os.listdir(d) == ["terr_13_1_2.tif"]


def test_budget_replay_scrub_and_rocks():
    """A window replays the map's thinning factors instead of its own."""
    from biome_brain import budget, features
    from biome_brain.area import TerrainArea
    from rasterio.transform import from_origin
    n = 100
    area = TerrainArea(crs="EPSG:26910", transform=from_origin(0, 2 * n, 2.0, 2.0),
                       cell_m=2.0, rows=n, cols=n)
    bid = np.ones((n, n), np.uint8)
    reg = {"land": np.ones((n, n), bool), "dem": np.zeros((n, n), "float32")}
    budget.USED.clear(); budget.REPLAY.clear()
    full = features.scrub_instances(bid, None, area, reg, {1: "scrub"}, max_count=0)
    assert budget.USED["scrub_grow"] == 1.0
    capped = features.scrub_instances(bid, None, area, reg, {1: "scrub"}, max_count=len(full) // 4)
    grow = budget.USED["scrub_grow"]
    assert grow == pytest.approx(2.0, rel=0.05)
    # the window replays the map's factor: no cap of its own, the same spacing
    budget.REPLAY["scrub_grow"] = grow
    again = features.scrub_instances(bid, None, area, reg, {1: "scrub"}, max_count=10)
    assert len(again) == pytest.approx(len(capped), rel=0.1)
    budget.USED.clear(); budget.REPLAY.clear()


def test_osm_context_serves_a_window(tmp_path, monkeypatch):
    """A window of a map reads the map's cached download, cut to the window."""
    import geopandas as gpd
    from shapely.geometry import Point
    from rasterio.transform import from_origin
    from biome_brain import osm
    from biome_brain.area import TerrainArea
    big = TerrainArea(crs="EPSG:26910", transform=from_origin(598224, 4021808, 2.0, 2.0),
                      cell_m=2.0, rows=2560, cols=2560)
    small = TerrainArea(crs="EPSG:26910", transform=from_origin(599248, 4019312, 2.0, 2.0),
                        cell_m=2.0, rows=512, cols=512)
    tags = {"barrier": ["fence"]}
    pts = gpd.GeoDataFrame({"barrier": ["fence", "fence"]},
                           geometry=[Point(599500, 4019000), Point(602000, 4021000)], crs="EPSG:26910")
    pts.to_file(osm._cache_path(str(tmp_path), "fence", big, tags), driver="GPKG")
    monkeypatch.setattr(osm, "_fetch_overpass", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked Overpass")))
    osm.CONTEXT["area"] = big
    try:
        assert osm.cache_fresh(str(tmp_path), "fence", small, tags, 30)
        g = osm.fetch_features(small, tags, name="fence", cache_dir=str(tmp_path))
        assert len(g) == 1
    finally:
        osm.CONTEXT["area"] = None
    assert not osm.cache_fresh(str(tmp_path), "fence", small, tags, 30)
