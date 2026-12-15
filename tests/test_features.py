"""Water / rivers / named locations / lone-tree export tests — offline.

OSM access is monkeypatched to synthetic GeoDataFrames, so these never touch
the network. The satellite lone-tree detector runs on a synthetic NDVI grid.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from rasterio.transform import from_origin                        # noqa: E402
from shapely.geometry import Point, LineString, Polygon           # noqa: E402

from biome_brain import features as F                             # noqa: E402
from biome_brain import osm                                       # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402


def _area(n=20, cell=10.0):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=from_origin(500000, 4000000 + n * cell, cell, cell),
                       cell_m=cell, rows=n, cols=n)


def _reg(n=20):
    return {"dem": np.full((n, n), 30.0, "float32"), "land": np.ones((n, n), bool)}


class _Prof:
    output = {}
    biomes = []


def _patch_osm(monkeypatch, area):
    left, bottom, right, top = area.bounds
    cx, cy = (left + right) / 2, (bottom + top) / 2

    def fake(a, tags, *, name, **kw):
        if name == "water_poly":
            p = Polygon([(left + 30, bottom + 30), (left + 70, bottom + 30),
                         (left + 70, bottom + 70), (left + 30, bottom + 70)])
            return gpd.GeoDataFrame({"name": ["Mill Pond"], "natural": ["water"]},
                                    geometry=[p], crs=area.crs)
        if name == "waterways":
            ln = LineString([(left + 10, bottom + 10), (left + 150, bottom + 120)])
            return gpd.GeoDataFrame({"name": ["Carmel R"], "waterway": ["river"]},
                                    geometry=[ln], crs=area.crs)
        if name == "places":
            # third row is unnamed -> must be dropped; second uses natural, not place
            return gpd.GeoDataFrame(
                {"name": ["Hamletville", "Mt Pezo", None],
                 "place": ["hamlet", None, None], "natural": [None, "peak", None]},
                geometry=[Point(cx, cy), Point(left + 20, top - 20),
                          Point(left + 5, bottom + 5)], crs=area.crs)
        if name == "trees":
            return gpd.GeoDataFrame({"natural": ["tree", "tree"]},
                                    geometry=[Point(cx, cy), Point(cx + 15, cy)],
                                    crs=area.crs)
        if name == "tree_rows":
            ln = LineString([(left + 40, top - 40), (left + 40, top - 120)])
            return gpd.GeoDataFrame({"natural": ["tree_row"]}, geometry=[ln],
                                    crs=area.crs)
        return gpd.GeoDataFrame(geometry=[], crs=area.crs)

    monkeypatch.setattr(osm, "fetch_features", fake)


def test_clean_handles_nan_and_blank():
    assert F._clean(None) is None
    assert F._clean(float("nan")) is None
    assert F._clean("  ") is None
    assert F._clean(" Oak ") == "Oak"


def test_export_water_and_rivers(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    rep = F.export_water(area, str(tmp_path))
    assert rep["counts"]["water_polygons"] == 1
    assert rep["counts"]["waterways"] == 1
    assert (tmp_path / "water.geojson").exists()
    assert (tmp_path / "rivers.geojson").exists()


def test_export_locations_drops_unnamed_and_uses_natural(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    rep = F.export_locations(_reg(), area, str(tmp_path))
    assert rep["counts"]["locations"] == 2          # unnamed row dropped
    lines = (tmp_path / "locations.csv").read_text().splitlines()
    assert lines[0] == "name,type,world_x,world_z,world_y"
    assert len(lines) == 3                           # header + 2
    assert "peak" in lines[2]                        # natural used, not "nan"
    assert "nan" not in (tmp_path / "locations.csv").read_text()


def test_export_trees_osm_only(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    rep = F.export_trees(_reg(), area, str(tmp_path), profile=_Prof())
    assert rep["sources"]["osm_points"] == 2
    assert rep["sources"]["osm_rows"] >= 9           # ~80 m row at 8 m spacing
    assert rep["sources"]["satellite_canopy"] == 0   # no NDVI supplied
    assert (tmp_path / "trees.csv").exists()


def test_detect_canopy_trees_isolates_lone_tree():
    area = _area()
    reg = _reg()
    ndvi = np.full((20, 20), 0.1, "float32")
    ndvi[5:7, 5:7] = 0.7            # a 20x20 m blob (400 m2) -> one lone tree
    ndvi[10:18, 10:18] = 0.8        # an 80x80 m stand (6400 m2) -> real forest, skip
    biome_id = np.full((20, 20), 5, int)   # all non-woody (grass)
    trees = F.detect_canopy_trees(ndvi, biome_id, area, reg, woody_codes=set())
    assert len(trees) == 1                  # big stand excluded by max_blob_m2
    assert trees[0]["kind"] == "tree"


def test_detect_canopy_trees_skips_woody_biome():
    area = _area()
    reg = _reg()
    ndvi = np.full((20, 20), 0.8, "float32")
    biome_id = np.full((20, 20), 1, int)   # all woody -> already mapped forest
    trees = F.detect_canopy_trees(ndvi, biome_id, area, reg, woody_codes={1})
    assert trees == []


def _crown_scene(n=80):
    """1 m grid: bright green field, one dark tree (darker core), one evenly dark
    marsh, one dark green patch at sea (kelp)."""
    ndvi = np.full((n, n), 0.3, "float32")
    rgb = np.full((n, n, 3), 140, "uint8")                   # meadow
    yy, xx = np.mgrid[:n, :n]
    tree = (yy - 20) ** 2 + (xx - 20) ** 2 <= 16              # r = 4 m crown
    rgb[tree] = 95
    rgb[(yy - 20) ** 2 + (xx - 20) ** 2 <= 4] = 60            # dense core / shadow
    rgb[50:70, 10:30] = 101                                   # marsh: dark but even
    rgb[50:58, 55:63] = 50                                    # kelp, deep dark
    land = np.ones((n, n), bool)
    land[45:, 45:] = False                                    # the sea corner
    return ndvi, rgb, land


def test_find_tree_crowns_keeps_tree_drops_marsh_and_kelp():
    ndvi, rgb, land = _crown_scene()
    rows, cols, rad = F.find_tree_crowns(ndvi, rgb, land, 1.0, dark_max=110)
    assert len(rows) == 1
    assert abs(rows[0] - 20) <= 1 and abs(cols[0] - 20) <= 1
    assert rad[0] > 1.5


def test_find_tree_crowns_respects_forest_outlines():
    ndvi, rgb, land = _crown_scene()
    excl = np.zeros(land.shape, bool)
    excl[10:30, 10:30] = True                                 # forest generator area
    rows, _c, _r = F.find_tree_crowns(ndvi, rgb, land, 1.0, dark_max=110, exclude=excl)
    assert len(rows) == 0


def test_detect_canopy_trees_with_colour_places_crowns():
    ndvi, rgb, land = _crown_scene()
    rgb[50:70, 10:30] = 140        # no marsh: this checks the wiring, not the filter
    area = _area(n=80, cell=1.0)
    reg = {"dem": np.full((80, 80), 12.0, "float32"), "land": land}
    biome_id = np.full((80, 80), 5, int)
    trees = F.detect_canopy_trees(ndvi, biome_id, area, reg, woody_codes={5}, rgb=rgb)
    assert len(trees) == 1                  # woody_codes only gate the no-colour path
    t = trees[0]
    assert abs(t["x"] - 20.5) <= 1.5 and abs(t["z"] - (80 - 20.5)) <= 1.5
    assert t["y"] == 12.0 and 0.7 <= t["scale"] <= 1.4


def test_detect_canopy_trees_needs_ndvi():
    area = _area()
    assert F.detect_canopy_trees(None, np.zeros((20, 20), int), area, _reg(),
                                 woody_codes=set()) == []


def test_export_features_combines_all(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    ndvi = np.full((20, 20), 0.1, "float32")
    ndvi[5:7, 5:7] = 0.7
    biome_id = np.full((20, 20), 5, int)
    rep = F.export_features(_reg(), area, _Prof(), str(tmp_path),
                            ndvi=ndvi, biome_id=biome_id)
    c = rep["counts"]
    assert c["water_polygons"] == 1 and c["waterways"] == 1
    assert c["locations"] == 2
    assert rep["tree_sources"]["satellite_canopy"] == 1
    for f in ("water.geojson", "rivers.geojson", "locations.geojson",
              "locations.csv", "trees.csv"):
        assert (tmp_path / f).exists()


def test_drop_near_removes_crowns_on_mapped_trees():
    osm = [{"x": 10.0, "z": 10.0}]
    found = [{"x": 11.0, "z": 10.5}, {"x": 30.0, "z": 10.0}]
    assert F.drop_near(found, osm) == [{"x": 30.0, "z": 10.0}]
    assert F.drop_near(found, []) == found


def test_export_trees_writes_osm_only_file(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    F.export_trees(_reg(), area, str(tmp_path), profile=_Prof())
    osm_rows = (tmp_path / "trees_osm.csv").read_text().splitlines()
    all_rows = (tmp_path / "trees.csv").read_text().splitlines()
    assert osm_rows and osm_rows == all_rows        # no imagery: the same trees


def test_net_uses_certifi_unless_ssl_cert_file(monkeypatch):
    from biome_brain import net
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(net, "_ctx", None)
    assert net._certifi_context() is not None
    monkeypatch.setenv("SSL_CERT_FILE", "x.pem")
    monkeypatch.setattr(net, "_ctx", None)
    assert net._certifi_context() is None


def test_scrub_instances_fill_scrub_cells_by_density():
    import numpy as np
    from types import SimpleNamespace
    from biome_brain.features import scrub_instances
    area = SimpleNamespace(cell_m=1.0, rows=60, cols=120)
    biome = np.zeros((60, 120), "int32")
    biome[:, :60] = 3                    # scrub on the west half
    biome[:, 60:] = 4                    # forest on the east half
    dclass = np.full((60, 120), 1, "uint8")
    dclass[:30, :] = 3                   # north rows dense
    slope = np.zeros((60, 120), "float32")
    slope[:, :10] = 80                   # a cliff strip
    reg = {"land": np.ones((60, 120), bool), "slope_deg": slope,
           "dem": np.full((60, 120), 12.0, "float32")}
    out = scrub_instances(biome, dclass, area, reg, {3})
    assert out
    xs = np.array([b["x"] for b in out]); zs = np.array([b["z"] for b in out])
    assert xs.min() >= 10 and xs.max() < 60       # scrub only, not on the cliff
    north = (zs >= 30).sum(); south = (zs < 30).sum()
    assert north > 1.5 * south                       # dense spacing 2.5 m vs sparse 3.5 m
    assert all(b["prefab"].startswith("PLACEHOLDER_BUSH_") for b in out)
    assert all(b["y"] == 12.0 for b in out)
    assert scrub_instances(biome, dclass, area, reg, set()) == []


def test_open_ground_gets_a_light_bush_scatter():
    import numpy as np
    from types import SimpleNamespace
    from biome_brain.features import open_ground_instances
    area = SimpleNamespace(cell_m=1.0, rows=200, cols=200)
    biomes = [SimpleNamespace(code=1, kind="grass", key="annual_grassland"),
              SimpleNamespace(code=2, kind="forest", key="redwood")]
    bid = np.zeros((200, 200), "uint8")
    bid[:, 100:] = 1                                 # grassland east, no biome west
    bid[:50, 100:] = 2                               # a forest corner: no bushes
    hard = np.zeros((200, 200), bool); hard[:, 150:152] = True   # a road
    reg = {"land": np.ones((200, 200), bool), "dem": np.full((200, 200), 8.0, "float32"),
           "dist_coast_m": np.full((200, 200), 200.0, "float32"),
           "elev": np.full((200, 200), 8.0, "float32"), "hard_clear": hard}
    dunes, grass = open_ground_instances(bid, area, reg, biomes)
    assert dunes and grass
    assert all(b["x"] < 100 for b in dunes)
    assert all(b["x"] >= 100 and not 150 <= b["x"] < 152 for b in grass)
    assert all(b["z"] < 150 for b in grass)          # z north: the forest is the top rows
    assert len(dunes) > len(grass)                   # dunes 7 m apart, grassland 16 m


def test_bushes_keep_off_trails_and_road_beds():
    # trails are only in understory_clear (hard_clear is canopy cuts): bushes
    # planted on a footway grew through the trail mesh
    import numpy as np
    from types import SimpleNamespace
    from biome_brain.features import scrub_instances
    area = SimpleNamespace(cell_m=1.0, rows=40, cols=60)
    biome = np.full((40, 60), 3, "int32")
    under = np.zeros((40, 60), bool); under[:, 20:23] = True    # a footway
    bed = np.zeros((40, 60), bool); bed[:, 40:44] = True        # a service road
    reg = {"land": np.ones((40, 60), bool), "slope_deg": np.zeros((40, 60), "float32"),
           "dem": np.full((40, 60), 5.0, "float32"), "understory_clear": under,
           "road_bed": bed}
    out = scrub_instances(biome, np.full((40, 60), 3, "uint8"), area, reg, {3})
    xs = np.array([b["x"] for b in out])
    assert len(xs) and not ((xs >= 20) & (xs < 23)).any() and not ((xs >= 40) & (xs < 44)).any()


def test_scrub_fill_thins_evenly_past_the_bush_budget():
    # Big Sur village asked for 374,000 bushes and ran Workbench out of memory:
    # past the budget the spacing widens, and dense ground stays denser
    import numpy as np
    from types import SimpleNamespace
    from biome_brain.features import scrub_instances
    area = SimpleNamespace(cell_m=1.0, rows=200, cols=200)
    biome = np.full((200, 200), 3, "int32")
    dclass = np.full((200, 200), 1, "uint8"); dclass[:100, :] = 3   # north dense
    reg = {"land": np.ones((200, 200), bool), "slope_deg": np.zeros((200, 200), "float32"),
           "dem": np.zeros((200, 200), "float32")}
    full = scrub_instances(biome, dclass, area, reg, {3})
    assert len(scrub_instances(biome, dclass, area, reg, {3}, max_count=0)) == 0
    capped = scrub_instances(biome, dclass, area, reg, {3}, max_count=2000)
    assert len(full) > 6000 and len(capped) <= 2000 and len(capped) > 1600
    zs = np.array([b["z"] for b in capped])
    assert (zs >= 100).sum() > 1.5 * (zs < 100).sum()
    xs = np.array([b["x"] for b in capped])
    # spread over the whole map, not clipped to one corner
    assert xs.min() < 20 and xs.max() > 180 and zs.min() < 20 and zs.max() > 180


def test_chaparral_takes_wide_mounds_and_keeps_the_shared_cap():
    # Chaparral is a closed thicket: big mounded bushes, spaced to their size,
    # so the same bush budget covers far more ground than the small ones
    import numpy as np
    from types import SimpleNamespace
    from biome_brain.features import scrub_instances, scrub_style, _scrub_codes
    assert scrub_style("mixed_chaparral") == "chaparral"
    assert scrub_style("coastal_sage_scrub") == "coastal"
    assert scrub_style("north_coastal_scrub") == "coastal"
    assert scrub_style("sagebrush_steppe") == "scrub"
    biomes = [SimpleNamespace(code=3, kind="scrub", key="mixed_chaparral", claims={}),
              SimpleNamespace(code=5, kind="scrub", key="creosote_bush_scrub", claims={})]
    assert _scrub_codes(biomes) == {3: "chaparral", 5: "scrub"}
    area = SimpleNamespace(cell_m=1.0, rows=200, cols=200)
    biome = np.full((200, 200), 3, "int32"); biome[:, 100:] = 5    # chaparral west, desert east
    reg = {"land": np.ones((200, 200), bool), "slope_deg": np.zeros((200, 200), "float32"),
           "dem": np.zeros((200, 200), "float32")}
    out = scrub_instances(biome, None, area, reg, {3: "chaparral", 5: "scrub"})
    west = [b for b in out if b["x"] < 100]; east = [b for b in out if b["x"] >= 100]
    assert all(b["prefab"].startswith("PLACEHOLDER_CHAPARRAL_") for b in west)
    assert all(b["prefab"].startswith("PLACEHOLDER_BUSH_") for b in east)
    assert all(0.85 <= b["scale"] <= 1.25 for b in west)
    assert len(east) > 4 * len(west)               # 2.2 m vs 5.5 m apart
    capped = scrub_instances(biome, None, area, reg, {3: "chaparral", 5: "scrub"},
                             max_count=1500)
    cw = sum(b["x"] < 100 for b in capped); ce = len(capped) - cw
    assert len(capped) <= 1500 and ce > 4 * cw     # one factor thins both styles


@pytest.mark.parametrize("cell", [1.0, 2.0])
@pytest.mark.parametrize("crown_m", [5, 6, 8])
def test_find_tree_crowns_sees_small_crowns_on_2m_cells(cell, crown_m):
    """36 lone dark crowns on pale grass, imaged as the mean of 0.5 m pixels."""
    fine = int(240 / 0.5)
    yy, xx = np.mgrid[0:fine, 0:fine] * 0.5 + 0.25
    lum = np.full((fine, fine), 160.0)
    rng = np.random.default_rng(1)
    for i in range(6):
        for j in range(6):
            cy, cx = 20 + 40 * i + rng.uniform(-3, 3), 20 + 40 * j + rng.uniform(-3, 3)
            lum[(yy - cy) ** 2 + (xx - cx) ** 2 <= (crown_m / 2) ** 2] = 60.0
    k = int(cell / 0.5)
    n = fine // k
    lum = lum.reshape(n, k, n, k).mean((1, 3))
    rgb = np.repeat(lum[..., None], 3, axis=2).astype("uint8")
    ndvi = np.where(lum < 130, 0.6, 0.05)
    rows, cols, _r = F.find_tree_crowns(ndvi, rgb, np.ones((n, n), bool), cell, dark_max=120)
    assert len(rows) == 36


def test_export_scrub_caps_every_bush_and_favours_the_scrub_fill(tmp_path, monkeypatch):
    def rows(kind, n):
        return [{"prefab": kind, "kind": "scrub", "x": float(i), "z": 0.0, "y": 0.0,
                 "yaw": 0.0, "scale": 1.0} for i in range(n)]

    asked = {}

    def fake_scrub(*a, max_count, **kw):
        asked["max"] = max_count
        return rows("scrub", max_count)

    monkeypatch.setattr(F, "scrub_instances", fake_scrub)
    monkeypatch.setattr(F, "open_ground_instances",
                        lambda *a, **kw: (rows("dune", 300), rows("grass", 2700)))
    monkeypatch.setattr(F, "_scrub_codes", lambda biomes: {})
    monkeypatch.setattr(F, "write_object_csv", lambda out, path: path)
    profile = type("P", (), {"biomes": []})()
    rep = F.export_scrub({}, None, str(tmp_path), profile=profile, biome_id=1, max_count=1000)
    assert rep["counts"] == {"scrub_bushes": 900, "dune_bushes": 10, "grassland_bushes": 90}


def test_satellite_trees_stay_off_the_road_bed():
    from affine import Affine
    ndvi, rgb, land = _crown_scene()
    area = type("A", (), {"cell_m": 1.0, "rows": land.shape[0], "cols": land.shape[1],
                          "bounds": (0.0, 0.0, land.shape[1] * 1.0, land.shape[0] * 1.0),
                          "transform": Affine(1, 0, 0, 0, -1, land.shape[0])})()
    biome = np.ones(land.shape, "uint8")
    road = np.zeros(land.shape, bool)
    road[:, 18:23] = True                                   # across the crown at col 20
    seen = {}
    real = F.find_tree_crowns

    def spy(*a, **kw):
        seen["exclude"] = kw["exclude"]
        out = real(*a, **kw)
        seen["cols"] = out[1]
        return out

    F.find_tree_crowns = spy
    try:
        F.detect_canopy_trees(ndvi, biome, area, {"land": land, "road_bed": road}, set(), rgb=rgb)
    finally:
        F.find_tree_crowns = real
    assert seen["exclude"][:, 17:24].all()                  # the bed plus a cell each side
    assert not seen["exclude"][:, :16].any()
    assert not any(17 <= c <= 23 for c in seen["cols"])


def test_ndvi_only_trees_stay_off_the_road_bed_too():
    """Without true colour each small green blob is a tree: none on a road."""
    from affine import Affine
    n = 40
    area = type("A", (), {"cell_m": 1.0, "rows": n, "cols": n, "bounds": (0.0, 0.0, n, n),
                          "transform": Affine(1, 0, 0, 0, -1, n)})()
    ndvi = np.zeros((n, n), "float32")
    ndvi[5:9, 5:9] = 0.8                                    # a tree in a field
    ndvi[20:24, 18:22] = 0.8                                # green on the road
    road = np.zeros((n, n), bool)
    road[:, 17:23] = True
    biome = np.ones((n, n), "uint8")
    got = F.detect_canopy_trees(ndvi, biome, area, {"road_bed": road}, set())
    assert len(got) == 1 and got[0]["x"] < 10


def test_lone_trees_capped_per_map_mapped_trees_first():
    # 2 m crown detection finds ~16,000 lone trees on the 20 km map; every one
    # is an entity each client loads: a limit (off by default) thins them evenly
    mapped = [{"x": float(i), "z": 0.0} for i in range(100)]
    found = [{"x": float(i % 200) * 10, "z": float(i // 200) * 10} for i in range(16_000)]
    keep, sat = F.cap_lone_trees(mapped, found, max_count=6_000)
    assert keep == mapped and len(sat) == 5_900
    zs = np.array([t["z"] for t in sat])
    assert zs.min() < 50 and zs.max() > 750          # thinned evenly, not cut off
    keep, sat = F.cap_lone_trees(mapped, found[:10], max_count=6_000)
    assert keep == mapped and sat == found[:10]      # under the cap: untouched
    # mapped trees always stay, also when they alone pass the cap (they count
    # as lone trees and the forests give up their share): only found ones go
    keep, sat = F.cap_lone_trees(mapped, found, max_count=50)
    assert keep == mapped and sat == []
    keep, sat = F.cap_lone_trees(mapped, found, max_count=0)
    assert keep == mapped and sat == []
    assert F.cap_lone_trees(mapped, found) == (mapped, found)      # no limit by default


def test_export_trees_keeps_every_mapped_tree_under_any_cap(tmp_path, monkeypatch):
    # output.scattered_trees: 0 (or any number under the mapped trees) must not
    # delete OpenStreetMap trees from trees_osm.csv: the tree step keeps them
    area = _area()
    _patch_osm(monkeypatch, area)
    full = F.export_trees(_reg(), area, str(tmp_path / "a"), profile=_Prof())
    n = full["counts"]["trees"]
    assert n >= 11
    for cap in (0, 3, 6_000):
        for lidar in (False, True):
            out = tmp_path / f"c{cap}{lidar}"
            rep = F.export_trees(_reg(), area, str(out), profile=_Prof(), max_count=cap,
                                 lidar=lidar)
            assert rep["counts"]["trees"] == n
            assert len((out / "trees_osm.csv").read_text().splitlines()) == n
            assert (out / "trees_osm.csv").read_text() == (tmp_path / "a" / "trees_osm.csv").read_text()


def test_export_trees_caps_the_found_trees_not_the_mapped(tmp_path, monkeypatch):
    area = _area()
    _patch_osm(monkeypatch, area)
    found = [{"prefab": "PLACEHOLDER_TREE", "kind": "tree", "x": 5.0 + (i % 20) * 9.0,
              "z": 150.0 + (i // 20) * 4.5, "y": 30.0, "yaw": 0.0, "scale": 1.0}
             for i in range(200)]
    monkeypatch.setattr(F, "detect_canopy_trees", lambda *a, **k: list(found))
    ndvi = np.full((20, 20), 0.6, "float32")
    biome = np.ones((20, 20), "uint8")
    mapped = len((lambda p: (F.export_trees(_reg(), area, str(p), profile=_Prof()),
                             (p / "trees_osm.csv").read_text().splitlines())[1])(tmp_path / "m"))
    rep = F.export_trees(_reg(), area, str(tmp_path / "x"), profile=_Prof(), ndvi=ndvi,
                         biome_id=biome, max_count=mapped + 50)
    assert rep["sources"]["satellite_canopy"] == 50
    assert rep["sources"]["satellite_canopy_found"] > 50
    assert rep["counts"]["trees"] == mapped + 50
    # with a lidar canopy the imagery finder is not run at all
    rep = F.export_trees(_reg(), area, str(tmp_path / "y"), profile=_Prof(), ndvi=ndvi,
                         biome_id=biome, max_count=mapped + 50, lidar=True)
    assert rep["sources"]["satellite_canopy"] == 0 and rep["counts"]["trees"] == mapped


def test_export_features_caps_trees_at_the_profiles_scattered_number(tmp_path, monkeypatch):
    # the build side of output.scattered_trees: the feature export passes it on
    area = _area()
    seen = {}

    def fake_trees(reg, area, out_dir, **kw):
        seen.update(kw)
        open(os.path.join(out_dir, "trees.csv"), "w").close()
        return {"counts": {"trees": 0}, "files": {"trees_csv": os.path.join(out_dir, "trees.csv")},
                "sources": {"osm_points": 0, "osm_rows": 0, "satellite_canopy": 0}}

    monkeypatch.setattr(F, "export_trees", fake_trees)
    monkeypatch.setattr(F, "_extract_dir", lambda *a, **k: None)
    monkeypatch.setattr(F, "export_water", lambda *a, **k: {
        "counts": {"water_polygons": 0, "waterways": 0}, "files": {}})
    monkeypatch.setattr(F, "export_locations", lambda *a, **k: {
        "counts": {"locations": 0}, "files": {}})

    class P(_Prof):
        sources = {}
        raw = {}
        output = {"scattered_trees": 50}
    F.export_features(_reg(), area, P(), str(tmp_path / "a"))
    assert seen["max_count"] == 50 and seen["lidar"] is False

    class Q(_Prof):
        sources = {}
        raw = {}
    F.export_features(_reg(), area, Q(), str(tmp_path / "b"))
    assert seen["max_count"] is None                     # no limit unless one is set

    class T(Q):                                          # a tree total: a tenth of it
        output = {"limits": {"trees": 60_000}}
    F.export_features(_reg(), area, T(), str(tmp_path / "t"))
    assert seen["max_count"] == 6_000

    class Gone(P):                                       # its lidar raster is not on this PC:
        sources = {"canopy": {"path": str(tmp_path / "missing.tif")}}
        output = {"scattered_trees": 120_000}
    F.export_features(_reg(), area, Gone(), str(tmp_path / "c"))
    assert seen["max_count"] is None and seen["lidar"] is False    # the number is left aside


def test_trees_command_without_lidar_caps_at_the_bundles_scattered_number(tmp_path, monkeypatch):
    import json
    from PIL import Image
    from biome_brain import bundle_trees as BT
    rows = cols = 100
    (tmp_path / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:32610", "sea_level_m": 0.0,
        "grid": {"bounds": [600000, 4000000, 600200, 4000200], "cell_m": 2.0,
                 "rows": rows, "cols": cols}}))
    with open(tmp_path / "heightmap.asc", "w") as f:
        f.write(f"ncols {cols}\nnrows {rows}\nxllcorner 0\nyllcorner 0\n"
                "cellsize 2\nNODATA_value -9999\n")
        for _ in range(rows):
            f.write(" ".join(["10"] * cols) + "\n")
    Image.new("RGB", (cols, rows), (40, 80, 40)).save(tmp_path / "satellite_map.png")
    (tmp_path / "handoff").mkdir()
    (tmp_path / "handoff" / "forest_inputs.json").write_text(json.dumps(
        {"canopy": None, "land_km2": 0.04, "scattered": 50}))
    (tmp_path / "objects").mkdir()
    (tmp_path / "objects" / "trees_osm.csv").write_text(
        '"PLACEHOLDER_TREE" 11.000 10.000 11.000 0.000 0 0 1\n')
    tif = tmp_path / "ndvi.tif"
    with rasterio.open(tif, "w", driver="GTiff", width=cols, height=rows, count=1,
                       dtype="float32", crs="EPSG:32610",
                       transform=from_origin(600000, 4000200, 2, 2)) as dst:
        dst.write(np.full((1, rows, cols), 0.7, "float32"))

    def fake_crowns(ndvi, rgb, land, cell_m, *, exclude=None, dark_max=None):
        r, c = np.nonzero(land[::5, ::5])
        return r * 5, c * 5, np.full(len(r), 2.0)       # 400 crowns

    monkeypatch.setattr(BT, "find_tree_crowns", fake_crowns)
    rep = BT.refresh_bundle_trees(str(tmp_path), ndvi_path=str(tif))
    assert rep["osm"] == 1 and rep["total"] == 50      # the bundle's number, mapped tree in it
    assert len(BT._read_rows(str(tmp_path / "objects" / "trees.csv"))) == 50
    rep = BT.refresh_bundle_trees(str(tmp_path), ndvi_path=str(tif), scattered=20)
    assert rep["total"] == 20
    rep = BT.refresh_bundle_trees(str(tmp_path), ndvi_path=str(tif), scattered=0)
    assert rep["total"] == rep["osm"] == 1             # the mapped tree stays


def test_bundle_trees_stay_off_roads(tmp_path, monkeypatch):
    # `biome-brain trees` re-finds crowns from imagery: it must keep them off
    # the road bed and the roads.layer corridors, as the pipeline export does
    import json
    from PIL import Image
    from biome_brain import bundle_trees as BT
    rows = cols = 100                                   # 200 m at 2 m cells
    (tmp_path / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:32610", "sea_level_m": 0.0,
        "grid": {"bounds": [600000, 4000000, 600200, 4000200], "cell_m": 2.0,
                 "rows": rows, "cols": cols}}))
    with open(tmp_path / "heightmap.asc", "w") as f:
        f.write(f"ncols {cols}\nnrows {rows}\nxllcorner 0\nyllcorner 0\n"
                "cellsize 2\nNODATA_value -9999\n")
        for _ in range(rows):
            f.write(" ".join(["10"] * cols) + "\n")
    Image.new("RGB", (cols, rows), (40, 80, 40)).save(tmp_path / "satellite_map.png")
    (tmp_path / "handoff").mkdir()
    bed = np.zeros((rows, cols), "uint8"); bed[:, 20] = 255     # a N-S track at x 40 m
    Image.fromarray(bed).save(tmp_path / "handoff" / "surface_road_bed.png")
    (tmp_path / "roads.layer").write_text(                       # E-W road at z = 100 m
        "SplineShapeEntity Road_1 { // trunk | prefab: RG_Road_Asphalt_E_02\n"
        " coords 0.000 0.000 100.000\n Points {\n"
        "  ShapePoint sp_0 {\n   Position 0.000 0.000 0.000\n  }\n"
        "  ShapePoint sp_1 {\n   Position 200.000 0.000 0.000\n  }\n }\n}\n")
    tif = tmp_path / "ndvi.tif"
    with rasterio.open(tif, "w", driver="GTiff", width=cols, height=rows, count=1,
                       dtype="float32", crs="EPSG:32610",
                       transform=from_origin(600000, 4000200, 2, 2)) as dst:
        dst.write(np.full((1, rows, cols), 0.7, "float32"))
    seen = {}

    def fake_crowns(ndvi, rgb, land, cell_m, *, exclude=None, dark_max=None):
        seen["exclude"] = exclude
        r, c = np.nonzero(land & ~(exclude if exclude is not None else False))
        return r, c, np.full(len(r), 2.0)

    monkeypatch.setattr(BT, "find_tree_crowns", fake_crowns)
    BT.refresh_bundle_trees(str(tmp_path), ndvi_path=str(tif))
    ex = seen["exclude"]
    assert ex[:, 19:22].all()                          # road bed, grown one cell
    assert ex[rows - 1 - 50, :].all()                  # roads.layer, row of z = 100 m
    assert not ex[10, 60]                              # open ground stays open
    trees = BT._read_rows(str(tmp_path / "objects" / "trees.csv"))
    assert trees
    assert not any(abs(t["z"] - 100.0) < 4.0 or abs(t["x"] - 41.0) < 2.0 for t in trees)


def _geofabrik_dir(tmp_path, area):
    """A tiny Geofabrik-style extract (EPSG:4326 shapefiles) inside `area`."""
    d = tmp_path / "norcal"
    d.mkdir()
    left, bottom, right, top = area.bounds
    cx, cy = (left + right) / 2, (bottom + top) / 2

    def save(name, rows, geoms):
        g = gpd.GeoDataFrame(rows, geometry=geoms, crs=area.crs).to_crs("EPSG:4326")
        g.to_file(str(d / f"{name}.shp"))
    save("gis_osm_waterways_free_1",
         {"osm_id": ["1", "2", "3"], "fclass": ["river", "stream", "drain"],
          "name": ["Big River", None, None]},
         [LineString([(left + 5, cy), (right - 5, cy)]),
          LineString([(cx, bottom + 5), (cx, top - 5)]),
          LineString([(left + 5, bottom + 5), (right - 5, bottom + 6)])])
    save("gis_osm_water_a_free_1",
         {"osm_id": ["4", "5"], "fclass": ["reservoir", "wetland"], "name": ["Lake", None]},
         [Point(cx, cy).buffer(20), Point(cx + 40, cy + 40).buffer(10)])
    save("gis_osm_places_free_1",
         {"osm_id": ["6"], "fclass": ["hamlet"], "name": ["Village"]}, [Point(cx, cy)])
    save("gis_osm_natural_free_1",
         {"osm_id": ["7", "8"], "fclass": ["tree", "peak"], "name": [None, "Pico"]},
         [Point(cx + 10, cy), Point(cx - 10, cy)])
    return str(d)


def test_features_read_the_geofabrik_extract_offline(tmp_path, monkeypatch):
    area = _area(n=20, cell=10.0)
    shp = _geofabrik_dir(tmp_path, area)
    monkeypatch.setattr(osm, "_fetch_overpass",
                        lambda *a, **k: pytest.fail("Overpass called with an extract"))
    ways = F._fetch(area, F.WATERWAY_TAGS, "waterways", cache_dir=str(tmp_path / "c"),
                    keep_geom="line", shp_dir=shp)
    assert sorted(ways["waterway"]) == ["drain", "river", "stream"]
    water = F._fetch(area, F.WATER_POLY_TAGS, "water_poly", cache_dir=str(tmp_path / "c"),
                     keep_geom="polygon", shp_dir=shp)
    assert list(water["landuse"]) == ["reservoir"] and list(water["natural"]) == ["water"]
    places = F._fetch(area, F.PLACE_TAGS, "places", shp_dir=shp)
    assert sorted(zip(places["place"].fillna(""), places["natural"].fillna(""))) == \
        [("", "peak"), ("hamlet", "")]
    trees = F._fetch(area, F.TREE_POINT_TAGS, "trees", shp_dir=shp)
    assert list(trees["natural"]) == ["tree"]
    rows = F._fetch(area, F.TREE_ROW_TAGS, "tree_rows", keep_geom="line", shp_dir=shp)
    assert len(rows) == 0                       # not in the extract: empty, still offline


def test_a_fresh_overpass_cache_still_wins_over_the_extract(tmp_path, monkeypatch):
    # a map built from Overpass before keeps the same input on a rebuild
    area = _area(n=20, cell=10.0)
    shp = _geofabrik_dir(tmp_path, area)
    cache = str(tmp_path / "c")
    left, bottom, right, top = area.bounds
    cached = gpd.GeoDataFrame({"waterway": ["canal"]},
                              geometry=[LineString([(left + 1, bottom + 1), (right - 1, top - 1)])],
                              crs=area.crs)
    monkeypatch.setattr(osm, "_fetch_overpass", lambda *a, **k: cached.to_crs("EPSG:4326"))
    osm.fetch_features(area, F.WATERWAY_TAGS, name="waterways", cache_dir=cache)
    monkeypatch.setattr(osm, "_fetch_overpass", lambda *a, **k: pytest.fail("no refetch"))
    ways = F._fetch(area, F.WATERWAY_TAGS, "waterways", cache_dir=cache, keep_geom="line",
                    shp_dir=shp)
    assert list(ways["waterway"]) == ["canal"]
