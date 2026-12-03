"""ESA WorldCover land-cover slot: class remapping onto osm.CLASS_CODE, nearest
resampling, reprojection, and AOI alignment.
"""

from __future__ import annotations

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                        # noqa: E402

from biome_brain.area import TerrainArea                          # noqa: E402
from biome_brain import worldcover                                # noqa: E402
from biome_brain.osm import CLASS_CODE                            # noqa: E402


def _area(rows=40, cols=40, cell=10.0, e0=600000.0, n1=4018400.0, epsg=26910):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(epsg),
                       transform=from_origin(e0, n1, cell, cell), cell_m=cell,
                       rows=rows, cols=cols, nodata=-999999.0)


def _write_raster(path, values, area):
    with rasterio.open(path, "w", driver="GTiff", height=area.rows, width=area.cols,
                       count=1, dtype="uint8", crs=area.crs, transform=area.transform,
                       nodata=0) as dst:
        dst.write(values.astype("uint8"), 1)


def test_class_remap_same_grid(tmp_path):
    area = _area()
    v = np.zeros(area.shape, "uint8")
    v[:20, :20] = 10     # tree -> forest
    v[:20, 20:] = 20     # shrub -> scrub
    v[20:, :20] = 30     # grass -> grassland
    v[20:, 20:] = 80     # water
    p = tmp_path / "wc.tif"
    _write_raster(p, v, area)
    code = worldcover.worldcover_grid(area, str(p))
    assert code.dtype == np.uint8
    assert code[0, 0] == CLASS_CODE["forest"]
    assert code[0, -1] == CLASS_CODE["scrub"]
    assert code[-1, 0] == CLASS_CODE["grassland"]
    assert code[-1, -1] == CLASS_CODE["water"]


def test_unknown_and_nodata_become_zero(tmp_path):
    area = _area()
    v = np.full(area.shape, 0, "uint8")   # 0 = WorldCover nodata
    v[0, 0] = 200                          # not a real class
    v[1, 1] = 10                           # valid tree
    p = tmp_path / "wc.tif"
    _write_raster(p, v, area)
    code = worldcover.worldcover_grid(area, str(p))
    assert code[0, 0] == 0
    assert code[2, 2] == 0
    assert code[1, 1] == CLASS_CODE["forest"]


def test_reprojects_from_wgs84(tmp_path):
    # a uniform-class source in WGS84 covering the AOI must warp + remap cleanly
    area = _area()
    # build a small 4326 raster over the area's wgs84 bbox
    w, s, e, n = area.wgs84_bbox()
    rows = cols = 30
    tr = from_origin(w, n, (e - w) / cols, (n - s) / rows)
    src = tmp_path / "wc4326.tif"
    with rasterio.open(src, "w", driver="GTiff", height=rows, width=cols, count=1,
                       dtype="uint8", crs="EPSG:4326", transform=tr, nodata=0) as dst:
        dst.write(np.full((rows, cols), 30, "uint8"), 1)   # all grassland
    code = worldcover.worldcover_grid(area, str(src))
    # the AOI interior should be grassland (edges may miss from warp rounding)
    assert code[5:-5, 5:-5].min() == CLASS_CODE["grassland"]


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        worldcover.worldcover_grid(_area(), str(tmp_path / "nope.tif"))
