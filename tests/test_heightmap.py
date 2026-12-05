"""heightmap.asc is a built-in export: a uniform Esri ASCII grid for Enfusion
World Editor import, north-first rows, nodata as -9999. Offline."""

import numpy as np
import pytest

from biome_brain.rio import write_heightmap

rasterio = pytest.importorskip("rasterio")
from affine import Affine                                  # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402


def _area(rows, cols, cell=2.0, left=1000.0, top=2000.0):
    # top-left origin, negative y-step: row 0 is the north row
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=Affine(cell, 0, left, 0, -cell, top),
                       cell_m=cell, rows=rows, cols=cols, nodata=-999999.0)


def _read_header(path):
    hdr = {}
    with open(path) as f:
        for _ in range(6):
            k, v = f.readline().split()
            hdr[k.lower()] = v
        data = np.loadtxt(f)
    return hdr, data


def test_header_and_grid(tmp_path):
    area = _area(4, 3)
    dem = np.arange(12, dtype="float32").reshape(4, 3)   # row 0 = north
    p = tmp_path / "heightmap.asc"
    write_heightmap(dem, area, str(p))
    hdr, data = _read_header(str(p))
    assert hdr["ncols"] == "3" and hdr["nrows"] == "4"
    assert float(hdr["cellsize"]) == 2.0
    assert float(hdr["xllcorner"]) == 1000.0
    assert float(hdr["yllcorner"]) == 2000.0 - 4 * 2.0      # bottom edge
    assert int(float(hdr["nodata_value"])) == -9999
    # first data row is the north row (dem[0]), values preserved
    assert list(data[0]) == [0.0, 1.0, 2.0]
    assert list(data[-1]) == [9.0, 10.0, 11.0]


def test_nodata_and_nan_become_sentinel(tmp_path):
    area = _area(2, 2)
    dem = np.array([[5.0, area.nodata], [np.nan, 7.0]], dtype="float32")
    p = tmp_path / "h.asc"
    write_heightmap(dem, area, str(p))
    _, data = _read_header(str(p))
    assert data[0, 0] == 5.0 and data[1, 1] == 7.0
    assert data[0, 1] == -9999.0            # DEM nodata -> sentinel
    assert data[1, 0] == -9999.0            # NaN -> sentinel


def test_writes_geotiff_copy(tmp_path):
    area = _area(3, 3)
    dem = np.ones((3, 3), "float32") * 12.5
    asc = tmp_path / "heightmap.asc"
    tif = tmp_path / "heightmap.tif"
    write_heightmap(dem, area, str(asc), tif_path=str(tif))
    assert tif.exists()
    with rasterio.open(str(tif)) as d:
        assert d.width == 3 and d.height == 3
        assert np.allclose(d.read(1), 12.5)


def test_asc_from_tif_streaming_matches(tmp_path):
    """run-full path: stream a heightmap GeoTIFF to .asc, small block size so the
    multi-strip loop is exercised; result matches a one-shot write_heightmap."""
    from biome_brain.rio import write_asc_from_tif, write_gtiff
    area = _area(5, 4)
    dem = np.arange(20, dtype="float32").reshape(5, 4)
    dem[2, 1] = area.nodata                      # a nodata cell -> sentinel
    tif = tmp_path / "heightmap.tif"
    write_gtiff(str(tif), dem, area, nodata=area.nodata, dtype="float32")
    asc = tmp_path / "heightmap.asc"
    write_asc_from_tif(str(tif), str(asc), block_rows=2)
    hdr, data = _read_header(str(asc))
    assert hdr["ncols"] == "4" and hdr["nrows"] == "5"
    assert float(hdr["cellsize"]) == 2.0
    assert data[0, 0] == 0.0 and data[4, 3] == 19.0
    assert data[2, 1] == -9999.0                 # nodata -> sentinel
