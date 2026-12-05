"""The preview PNG paints building footprints as a solid overlay so they
read on any biome. No network."""

import numpy as np
from PIL import Image

from biome_brain.export import write_preview_png, BUILDING_RGB


def _make(tmp_path, buildings):
    h, w = 8, 8
    dem = np.full((h, w), 100.0, "float32")
    land = np.ones((h, w), bool)
    biome_id = np.ones((h, w), np.uint8)          # one biome, code 1
    colormap = {1: (20, 120, 40, 255)}
    p = tmp_path / "preview.png"
    write_preview_png(dem, land, biome_id, colormap, 2.0, str(p),
                      buildings=buildings)
    return np.asarray(Image.open(p).convert("RGB"))


def test_buildings_overlaid(tmp_path):
    bld = np.zeros((8, 8), bool)
    bld[2:4, 2:4] = True
    arr = _make(tmp_path, bld)
    assert tuple(arr[2, 2]) == BUILDING_RGB          # footprint is the overlay color
    assert tuple(arr[0, 0]) != BUILDING_RGB          # plain biome is not


def test_no_buildings_no_overlay(tmp_path):
    arr = _make(tmp_path, None)
    assert not np.any(np.all(arr == np.array(BUILDING_RGB), axis=-1))


def test_empty_mask_no_overlay(tmp_path):
    arr = _make(tmp_path, np.zeros((8, 8), bool))
    assert not np.any(np.all(arr == np.array(BUILDING_RGB), axis=-1))


def test_build_exclude_collects_building_mask():
    """build_exclude hands back the building footprint mask via `collect`,
    so the pipeline can overlay it on the preview."""
    from affine import Affine
    import geopandas as gpd
    from rasterio.crs import CRS
    from shapely.geometry import box
    from biome_brain.area import TerrainArea
    from biome_brain import exclude

    rows = cols = 32
    area = TerrainArea(crs=CRS.from_epsg(26910),
                       transform=Affine(1, 0, 0, 0, -1, rows),
                       cell_m=1.0, rows=rows, cols=cols, nodata=-999999.0)
    # Supply every carve layer so build_exclude makes no network call. Only the
    # building layer has a feature: an 8x8 m footprint inside the area bounds.
    empty = gpd.GeoDataFrame({"geometry": []}, crs=area.crs)
    feats = {k: empty for k in ("highway", "railway", "cutline", "water")}
    feats["building"] = gpd.GeoDataFrame({"geometry": [box(8, 8, 16, 16)]},
                                         crs=area.crs)
    collect = {}
    exclude.build_exclude(area, None, features=feats, collect=collect)
    assert "building" in collect
    assert collect["building"].shape == (rows, cols)
    assert collect["building"].sum() == 64
