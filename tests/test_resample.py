"""Feature-preserving downsample: cliffs survive, flats stay smooth."""

import os
import tempfile

import numpy as np
import pytest
import rasterio
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject

from biome_brain.resample import feature_preserving_downsample


def _write(arr, path, cell=1.0, nodata=-999999.0):
    h, w = arr.shape
    tf = Affine.translation(0, h * cell) * Affine.scale(cell, -cell)
    meta = dict(driver="GTiff", height=h, width=w, count=1, dtype="float32",
                crs="EPSG:32610", transform=tf, nodata=nodata)
    with rasterio.open(path, "w", **meta) as d:
        d.write(arr.astype("float32"), 1)


def _bilinear(src, cell_m):
    with rasterio.open(src) as s:
        h = round(s.height * abs(s.transform.e) / cell_m)
        w = round(s.width * abs(s.transform.a) / cell_m)
        out = np.full((h, w), -999999.0, "float32")
        reproject(rasterio.band(s, 1), out, src_transform=s.transform, src_crs=s.crs,
                  dst_transform=Affine.translation(0, h * cell_m) * Affine.scale(cell_m, -cell_m),
                  dst_crs=s.crs, resampling=Resampling.bilinear)
    return out


@pytest.fixture
def cliff_dem(tmp_path):
    a = np.zeros((64, 64), dtype="float32")
    a[:, 32:] = 20.0                       # 20 m vertical cliff down the middle
    src = str(tmp_path / "src.tif")
    _write(a, src)
    return src


def test_cliff_survives_better_than_bilinear(cliff_dem, tmp_path):
    out = feature_preserving_downsample(cliff_dem, (0, 0, 64, 64), 2.0,
                                        str(tmp_path / "f.tif"))
    with rasterio.open(out) as s:
        feat = s.read(1)
    bil = _bilinear(cliff_dem, 2.0)
    step_feat = float(np.max(np.abs(np.diff(feat, axis=1))))
    step_bil = float(np.max(np.abs(np.diff(bil, axis=1))))
    # Feature-preserving keeps ~the full 20 m break; bilinear rounds it off.
    assert step_feat > step_bil + 2.0
    assert step_feat >= 19.0


def test_flat_ground_stays_flat(tmp_path):
    a = np.full((64, 64), 5.0, dtype="float32")
    src = str(tmp_path / "flat.tif")
    _write(a, src)
    out = feature_preserving_downsample(src, (0, 0, 64, 64), 2.0, str(tmp_path / "o.tif"))
    with rasterio.open(out) as s:
        v = s.read(1)
    assert np.allclose(v, 5.0, atol=1e-3)


def test_no_op_when_cell_not_coarser(tmp_path):
    # cell <= source res: behaves as a plain average, no break logic.
    a = np.zeros((16, 16), dtype="float32")
    a[:, 8:] = 10.0
    src = str(tmp_path / "s.tif")
    _write(a, src, cell=2.0)
    out = feature_preserving_downsample(src, (0, 0, 32, 32), 2.0, str(tmp_path / "o.tif"))
    with rasterio.open(out) as s:
        assert s.read(1).shape == (16, 16)


def test_nodata_preserved(tmp_path):
    a = np.zeros((64, 64), dtype="float32")
    a[:16, :16] = -999999.0               # a nodata corner
    a[:, 32:] = 15.0
    src = str(tmp_path / "nd.tif")
    _write(a, src)
    out = feature_preserving_downsample(src, (0, 0, 64, 64), 2.0, str(tmp_path / "o.tif"))
    with rasterio.open(out) as s:
        v = s.read(1)
    assert (v == -999999.0).any()         # the nodata corner is still nodata
