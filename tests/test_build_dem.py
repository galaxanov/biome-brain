"""Topo-bathy merge tests (synthetic + optional real window)."""

from __future__ import annotations

import os

import numpy as np
import pytest

WINDOW = "data/point-sur/window/pointsur_8x4km.tif"


def _write(path, arr, nodata, epsg=26910, origin=(600000, 4020000), cell=1.0):
    import rasterio
    from rasterio.transform import from_origin
    prof = dict(driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                dtype="float32", crs=f"EPSG:{epsg}",
                transform=from_origin(origin[0], origin[1], cell, cell), nodata=nodata)
    with rasterio.open(path, "w", **prof) as d:
        d.write(arr.astype("float32"), 1)


def test_merge_fills_ocean_and_preserves_land(tmp_path):
    from biome_brain.build_dem import merge_topobathy
    rows = cols = 20
    land = np.fromfunction(lambda r, c: 10.0 + r, (rows, cols), dtype="float32")
    land[:, :6] = -999999.0                      # left 6 cols = ocean nodata
    bathy = np.full((rows, cols), -12.0, "float32")   # same grid, constant -12 m
    lp, bp = tmp_path / "land.tif", tmp_path / "bathy.tif"
    out = tmp_path / "merged.tif"
    _write(lp, land, -999999.0)
    _write(bp, bathy, None)

    rep = merge_topobathy(str(lp), [str(bp)], str(out), export_crs=None, report=False)

    import rasterio
    with rasterio.open(out) as d:
        m = d.read(1)
        assert d.nodata is None
    assert np.isfinite(m).all()                  # no holes
    assert not (m == -999999.0).any()            # sentinel gone
    land_mask = land != -999999.0
    np.testing.assert_allclose(m[land_mask], land[land_mask], atol=1e-3)  # land preserved
    ocean = ~land_mask
    assert (m[ocean] < 0).all()                  # ocean filled negative
    assert rep["holes_nearest_filled"] == 0


def test_coastal_bathy_gap_fills_negative_not_land(tmp_path):
    """A bathy source with a near-shore nodata gap must NOT fill ocean holes with
    positive land elevation (that would be a positive sea floor + a shoreline wall)."""
    from biome_brain.build_dem import merge_topobathy
    rows, cols = 20, 20
    land = np.full((rows, cols), 50.0, "float32")   # high land
    land[:, :8] = -999999.0                          # cols 0-7 = ocean
    bathy = np.full((rows, cols), -9999.0, "float32")  # nodata everywhere...
    bathy[:, :3] = -20.0                              # ...except far ocean cols 0-2
    lp, bp, out = tmp_path / "l.tif", tmp_path / "b.tif", tmp_path / "m.tif"
    _write(lp, land, -999999.0)
    _write(bp, bathy, -9999.0)                        # declared nodata

    merge_topobathy(str(lp), [str(bp)], str(out), export_crs=None, report=False)
    import rasterio
    with rasterio.open(out) as d:
        m = d.read(1)
    ocean = land == -999999.0
    assert np.isfinite(m).all()
    assert (m[ocean] <= 0).all(), "ocean cell got a positive (land) value"
    gap = np.zeros_like(ocean)
    gap[:, 3:8] = True                               # the near-shore bathy gap
    assert (m[gap] < -1).all(), "near-shore gap filled from land, not nearest bathy"


def test_blend_does_not_lower_land(tmp_path):
    """Shoreline blend must lift the seabed, never pull land below sea level."""
    from biome_brain.build_dem import merge_topobathy
    land = np.full((20, 20), 30.0, "float32")   # steep +30 m coast
    land[:, :9] = -999999.0                      # ocean cols 0-8
    bathy = np.full((20, 20), -25.0, "float32")
    lp, bp, out = tmp_path / "l.tif", tmp_path / "b.tif", tmp_path / "m.tif"
    _write(lp, land, -999999.0)
    _write(bp, bathy, None)
    merge_topobathy(str(lp), [str(bp)], str(out), export_crs=None, blend_m=5, report=False)
    import rasterio
    with rasterio.open(out) as d:
        m = d.read(1)
    land_mask = land == 30.0
    np.testing.assert_allclose(m[land_mask], 30.0, atol=1e-3)   # land untouched
    assert (m[~land_mask] <= 0).all()                           # ocean stays <= 0
    # near-shore ocean lifted toward 0 (less deep than raw -25)
    assert m[:, 8].max() > -25.0


def test_depth_clamp(tmp_path):
    from biome_brain.build_dem import merge_topobathy
    land = np.full((10, 10), 5.0, "float32")
    land[:, :5] = -999999.0
    bathy = np.full((10, 10), -800.0, "float32")
    lp, bp, out = tmp_path / "l.tif", tmp_path / "b.tif", tmp_path / "m.tif"
    _write(lp, land, -999999.0)
    _write(bp, bathy, None)
    merge_topobathy(str(lp), [str(bp)], str(out), export_crs=None, min_depth_m=-200.0, report=False)
    import rasterio
    with rasterio.open(out) as d:
        assert d.read(1).min() >= -200.0 - 1e-3   # clamped


@pytest.mark.skipif(not os.path.exists(WINDOW), reason="Point Sur window DEM not present")
def test_real_window_merge_is_enfusion_ready(tmp_path):
    from biome_brain.build_dem import merge_topobathy
    crm = ("/Volumes/Harrison/Claude Projects/arma-bigsur-map/gis/source_raw/"
           "bathy/crm_vol6_bigsur.tif")
    if not os.path.exists(crm):
        pytest.skip("CRM bathy not present")
    out = tmp_path / "topobathy.tif"
    rep = merge_topobathy(WINDOW, [crm], str(out), export_crs="EPSG:32610",
                          blend_m=150, report=False)
    import rasterio
    with rasterio.open(out) as d:
        assert d.crs.to_epsg() == 32610           # generator CRS
        assert d.nodata is None                   # no nodata
        arr = d.read(1)
    assert np.isfinite(arr).all()                 # hole-free
    assert arr.min() < 0 < arr.max()              # topo + bathy
    assert rep["shoreline_ring_m"]["median"] > -20   # blended seam, not a wall
