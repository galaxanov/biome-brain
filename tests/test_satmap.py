"""Color satellite map (NAIP true colour) export. The live NAIP read is
integration; here we cover the no-imagery path and the cache round-trip offline."""

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from affine import Affine                                  # noqa: E402

from biome_brain import imagery, rio                        # noqa: E402
from biome_brain.area import TerrainArea                    # noqa: E402


def _area(rows=6, cols=5):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 600000, 0, -2, 4018000),
                       cell_m=2.0, rows=rows, cols=cols, nodata=-999999.0)


def test_none_when_no_naip(tmp_path, monkeypatch):
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *a, **k: [])
    assert imagery.satellite_rgb(_area(), cache_dir=str(tmp_path)) is None


def test_cache_round_trip(tmp_path, monkeypatch):
    area = _area()
    # seed the cache the way satellite_rgb writes it: a 3-band uint8 GeoTIFF
    rgb = (np.dstack([np.full(area.shape, 10, "uint8"),
                      np.full(area.shape, 20, "uint8"),
                      np.full(area.shape, 30, "uint8")]))
    prof = rio.base_profile(area, "uint8", nodata=None, count=3)
    cpath = tmp_path / f"sat_{imagery._grid_hash(area)}.tif"
    with rasterio.open(str(cpath), "w", **prof) as ds:
        for bi in range(3):
            ds.write(rgb[:, :, bi], bi + 1)
    # a cache hit must not touch the network
    monkeypatch.setattr(imagery, "stac_search_naip",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    out = imagery.satellite_rgb(area, cache_dir=str(tmp_path))
    assert out.shape == (area.rows, area.cols, 3)
    assert out.dtype == np.uint8
    assert np.array_equal(out, rgb)
