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


def test_satmap_grid_native_res():
    # 2 m heightmap grid over a 2048 m window -> 1024 cells. satmap_grid should
    # refine to ~0.6 m cells (NAIP native), same bounds, longest side <= max_px.
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 600000, 0, -2, 4020000),
                       cell_m=2.0, rows=1024, cols=1024, nodata=-999999.0)
    sat = imagery.satmap_grid(area)
    l0, b0, r0, t0 = area.bounds
    l1, b1, r1, t1 = sat.bounds
    assert (l1, t1) == (l0, t0)                  # origin (NW) is exact
    assert abs(r1 - r0) <= sat.cell_m            # far edge snaps within one cell
    assert abs(b1 - b0) <= sat.cell_m
    assert abs(sat.cell_m - 0.6) < 1e-9          # NAIP native cell
    assert sat.cols == round(2048 / 0.6) == sat.rows
    assert sat.cols > area.cols                  # finer than the heightmap grid


def test_satmap_grid_caps_at_max_px():
    # A huge window must clamp to max_px on the longest side, not explode memory.
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 600000, 0, -2, 4100000),
                       cell_m=2.0, rows=40000, cols=40000, nodata=-999999.0)
    sat = imagery.satmap_grid(area, max_px=8192)
    assert max(sat.rows, sat.cols) <= 8192
    assert sat.cell_m > 0.6                      # forced coarser than native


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
