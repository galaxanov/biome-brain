"""osm.load_features_file: load water/building layers from a LOCAL extract
(Geofabrik-style .gpkg) instead of live Overpass. Covers layer selection,
reprojection, geom-type filtering, and AOI clipping.
"""

from __future__ import annotations

import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from shapely.geometry import Polygon, LineString                  # noqa: E402
from rasterio.transform import from_origin                        # noqa: E402

from biome_brain.area import TerrainArea                          # noqa: E402
from biome_brain import osm                                       # noqa: E402


def _area(rows=200, cols=200, cell=1.0, e0=600000.0, n1=4018200.0):
    # a UTM 10N patch near Point Sur so WGS84 bbox filtering is realistic
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(e0, n1, cell, cell), cell_m=cell,
                       rows=rows, cols=cols, nodata=-999999.0)


def _poly(e, n, s=40.0):
    return Polygon([(e, n), (e + s, n), (e + s, n + s), (e, n + s)])


def _write_gpkg(path, area):
    """A two-layer GPKG in WGS84: 'water_a' polygons + 'roads' lines."""
    water = gpd.GeoDataFrame(
        {"fclass": ["water", "reservoir"],
         "geometry": [_poly(600050, 4018050), _poly(700000, 4100000)]},  # 2nd far outside
        geometry="geometry", crs="EPSG:26910").to_crs("EPSG:4326")
    water.to_file(path, layer="water_a", driver="GPKG")
    lines = gpd.GeoDataFrame(
        {"geometry": [LineString([(600050, 4018050), (600150, 4018150)])]},
        geometry="geometry", crs="EPSG:26910").to_crs("EPSG:4326")
    lines.to_file(path, layer="roads", driver="GPKG")


def test_load_gpkg_layer_reprojects_filters_clips(tmp_path):
    area = _area()
    p = tmp_path / "extract.gpkg"
    _write_gpkg(p, area)
    g = osm.load_features_file(area, str(p), layer="water_a", keep_geom="polygon")
    assert g.crs.to_epsg() == 26910            # reprojected to the grid CRS
    assert len(g) == 1                         # the far reservoir is clipped away
    assert set(g.geom_type) <= {"Polygon", "MultiPolygon"}


def test_keep_geom_line_drops_polygons(tmp_path):
    area = _area()
    p = tmp_path / "extract.gpkg"
    _write_gpkg(p, area)
    # the water layer is polygons; asking for lines yields nothing
    g = osm.load_features_file(area, str(p), layer="water_a", keep_geom="line")
    assert len(g) == 0


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        osm.load_features_file(_area(), str(tmp_path / "nope.gpkg"), layer="water_a")
