"""My-data auto sea-floor: when a coastal DEM has ocean but no bathy tile, drop
a coarse GEBCO sea floor under the waterline. Offline (the GEBCO fetch is
mocked); inland DEMs are a no-op and never fetch."""

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from affine import Affine                                  # noqa: E402

from biome_brain import build_dem, fetch_world as fw       # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.rio import write_gtiff                     # noqa: E402

NOD = -999999.0


def _write_dem(path, arr, cell=2.0):
    rows, cols = arr.shape
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=Affine(cell, 0, 500000, 0, -cell, 4000000),
                       cell_m=cell, rows=rows, cols=cols, nodata=NOD)
    write_gtiff(path, arr.astype("float32"), area, nodata=NOD, dtype="float32")
    return area


def _mock_gebco(monkeypatch, src_dem_path, value=-10.0):
    calls = {"n": 0}

    def fake(lat, lon, size_m, cell_m, out_path, *, cache_dir, log=print):
        calls["n"] += 1
        with rasterio.open(src_dem_path) as s:
            prof = s.profile
        prof.update(dtype="float32", nodata=-32768.0, count=1)
        import os
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with rasterio.open(out_path, "w", **prof) as d:
            d.write(np.full((prof["height"], prof["width"]), value, "float32"), 1)
        return {"path": out_path}

    monkeypatch.setattr(fw, "fetch_dem", fake)
    return calls


def test_fills_ocean_from_gebco(tmp_path, monkeypatch):
    # left 60 cols ocean (nodata, border-connected, > min area), right 40 land
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    _write_dem(dem, arr)
    calls = _mock_gebco(monkeypatch, dem, value=-10.0)

    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0,
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    assert calls["n"] == 1
    with rasterio.open(out) as d:
        v = d.read(1)
    assert np.allclose(v[:, :60], -10.0)       # ocean got the seabed
    assert np.allclose(v[:, 60:], 5.0)         # land untouched


def test_inland_is_noop_and_offline(tmp_path, monkeypatch):
    arr = np.full((100, 100), 5.0, "float32")  # all land, no ocean
    dem = str(tmp_path / "inland.tif")
    _write_dem(dem, arr)
    calls = _mock_gebco(monkeypatch, dem)
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0,
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    assert out == dem                          # returns input unchanged
    assert calls["n"] == 0                     # never fetched


def test_ocean_fill_clamped_below_surface(tmp_path, monkeypatch):
    # GEBCO returns a slightly positive shelf; ocean must still clamp to <= 0
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    _write_dem(dem, arr)
    _mock_gebco(monkeypatch, dem, value=2.5)   # positive shelf
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    with rasterio.open(out) as d:
        v = d.read(1)
    assert np.all(v[:, :60] <= 0.0)            # never above the surface
