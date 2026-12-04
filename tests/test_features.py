"""Water / rivers / named locations / lone-tree export tests — offline.

OSM access is monkeypatched to synthetic GeoDataFrames, so these never touch
the network. The satellite lone-tree detector runs on a synthetic NDVI grid.
"""

from __future__ import annotations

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
