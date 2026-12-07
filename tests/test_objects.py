"""objects.py: object rows stay on the map."""

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, Point, box               # noqa: E402

from biome_brain.area import TerrainArea                          # noqa: E402
from biome_brain.objects import (building_instances, linear_instances,   # noqa: E402
                                 point_instances)


def _area():
    # a 100 m square, SW corner at (600000, 4019900)
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, 600000, 0, -1.0, 4020000),
                       cell_m=1.0, rows=100, cols=100, nodata=-999999.0)


def _reg(area):
    return {"dem": np.full(area.shape, 12.0, "float32"),
            "land": np.ones(area.shape, bool)}


def test_objects_past_the_map_edge_are_dropped():
    # OSM is fetched by a lat/lon box larger than the map square, so fences and
    # buildings past the edge arrive; Workbench has no ground for them
    area = _area()
    reg = _reg(area)
    fence = gpd.GeoDataFrame(geometry=[LineString([(600050, 4019950), (600250, 4019950)])],
                             crs="EPSG:32610")
    rows = linear_instances(fence, area, reg, kind="fence", prefab="F", spacing=3.0)
    assert rows and max(r["x"] for r in rows) <= 100.0
    houses = gpd.GeoDataFrame(geometry=[box(600040, 4019940, 600050, 4019950),
                                        box(600140, 4019940, 600150, 4019950)],
                              crs="EPSG:32610")
    assert len(building_instances(houses, area, reg)) == 1
    towers = gpd.GeoDataFrame(geometry=[Point(600010, 4019910), Point(599990, 4019910)],
                              crs="EPSG:32610")
    assert len(point_instances(towers, area, reg, kind="tower", prefab="T")) == 1
