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


def test_satmap_grid_default_is_one_metre():
    # by default the satellite map is 1 m: 256 px per 256 m terrain tile
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 600000, 0, -2, 4020000),
                       cell_m=2.0, rows=1024, cols=1024, nodata=-999999.0)
    sat = imagery.satmap_grid(area)
    assert sat.cell_m == 1.0 and sat.cols == sat.rows == 2048
    big = TerrainArea(crs=area.crs, transform=area.transform, cell_m=2.0,
                      rows=10240, cols=10240, nodata=-999999.0)
    assert imagery.satmap_grid(big).cols == 20480          # 20 km map: 20480 px


def test_satmap_grid_native_res():
    # 2 m heightmap grid over a 2048 m window -> 1024 cells. Asked for finer
    # than NAIP, satmap_grid stops at ~0.6 m (NAIP native), same bounds.
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 600000, 0, -2, 4020000),
                       cell_m=2.0, rows=1024, cols=1024, nodata=-999999.0)
    sat = imagery.satmap_grid(area, m_per_px=0.1)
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


def test_satmap_file_is_resampled_onto_the_satmap_grid(tmp_path):
    # a QGIS export at 0.5 m in another CRS (UTM 10N NAD83 vs WGS84 UTM) lands
    # on the 1 m grid, averaged; outside its footprint stays black
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1, 0, 600000, 0, -1, 4020100),
                       cell_m=1.0, rows=100, cols=100, nodata=-999999.0)
    src = tmp_path / "qgis.tif"
    img = np.zeros((3, 200, 100), "uint8")
    img[0], img[1], img[2] = 200, 100, 50
    with rasterio.open(str(src), "w", driver="GTiff", width=100, height=200, count=3,
                       dtype="uint8", crs="EPSG:26910",
                       transform=Affine(0.5, 0, 600000, 0, -0.5, 4020100)) as ds:
        ds.write(img)                                   # covers the west half only
    rgb = imagery.satellite_rgb_from_file(area, str(src))
    assert rgb.shape == (100, 100, 3)
    assert tuple(rgb[50, 10]) == (200, 100, 50)
    assert not rgb[50, 90].any()
    png = tmp_path / "satellite_map.png"
    rep = imagery.write_satmap_file(str(src), area, str(png))
    assert rep["source"] == "qgis.tif" and png.exists()
    far = TerrainArea(crs=area.crs, transform=Affine(1, 0, 700000, 0, -1, 4020100),
                      cell_m=1.0, rows=10, cols=10, nodata=-999999.0)
    assert imagery.satellite_rgb_from_file(far, str(src)) is None


def test_satellite_rgb_mosaics_tiles_onto_their_windows(tmp_path, monkeypatch):
    # two NAIP-like tiles (EPSG:26910, 0.5 m): each lands only where it covers
    # the grid, the first in search order (newest) wins where they overlap
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=Affine(1, 0, 600000, 0, -1, 4020100),
                       cell_m=1.0, rows=100, cols=100, nodata=-999999.0)

    def tile(name, x0, colour):
        p = tmp_path / name
        img = np.zeros((4, 200, 120), "uint8")
        for i, c in enumerate(colour):
            img[i] = c
        img[3] = 90
        with rasterio.open(str(p), "w", driver="GTiff", width=120, height=200, count=4,
                           dtype="uint8", crs="EPSG:26910",
                           transform=Affine(0.5, 0, x0, 0, -0.5, 4020100)) as ds:
            ds.write(img)
        return str(p)
    a = tile("a.tif", 600000, (200, 100, 50))       # x 0-60 m
    b = tile("b.tif", 600040, (10, 20, 30))         # x 40-100 m
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *k, **kw: [a, b])
    monkeypatch.setattr(imagery, "sign_href", lambda href, **kw: href)
    rgb = imagery.satellite_rgb(area)
    assert tuple(rgb[50, 10]) == (200, 100, 50)
    assert tuple(rgb[50, 50]) == (200, 100, 50)     # overlap: the first tile
    assert tuple(rgb[50, 90]) == (10, 20, 30)


def test_ndvi_grid_mosaics_tiles_onto_their_windows(tmp_path, monkeypatch):
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=Affine(2, 0, 600000, 0, -2, 4020100),
                       cell_m=2.0, rows=50, cols=50, nodata=-999999.0)
    p = tmp_path / "n.tif"
    img = np.zeros((4, 200, 120), "uint8")
    img[0], img[1], img[2], img[3] = 40, 60, 50, 160          # vegetation: NDVI 0.6
    with rasterio.open(str(p), "w", driver="GTiff", width=120, height=200, count=4,
                       dtype="uint8", crs="EPSG:26910",
                       transform=Affine(0.5, 0, 600000, 0, -0.5, 4020100)) as ds:
        ds.write(img)                                          # x 0-60 m of 100
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *k, **kw: [str(p)])
    monkeypatch.setattr(imagery, "sign_href", lambda href, **kw: href)
    nd = imagery.ndvi_grid(area)
    assert abs(nd[25, 5] - 0.6) < 1e-3
    assert np.isnan(nd[25, 45])


def test_naip_cache_is_not_reused_for_another_year(tmp_path, monkeypatch):
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=Affine(1, 0, 600000, 0, -1, 4020100),
                       cell_m=1.0, rows=20, cols=20, nodata=-999999.0)

    def tile(colour):
        p = tmp_path / f"t{colour}.tif"
        img = np.full((4, 40, 40), colour, "uint8")
        with rasterio.open(str(p), "w", driver="GTiff", width=40, height=40, count=4,
                           dtype="uint8", crs="EPSG:26910",
                           transform=Affine(0.5, 0, 600000, 0, -0.5, 4020100)) as ds:
            ds.write(img)
        return str(p)
    monkeypatch.setattr(imagery, "sign_href", lambda href, **kw: href)
    cache = str(tmp_path / "cache")
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *k, **kw: [tile(100)])
    assert imagery.satellite_rgb(area, cache_dir=cache, year=2022)[5, 5, 0] == 100
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *k, **kw: [tile(150)])
    assert imagery.satellite_rgb(area, cache_dir=cache, year=2022)[5, 5, 0] == 100   # cached
    assert imagery.satellite_rgb(area, cache_dir=cache, year=2024)[5, 5, 0] == 150   # other year
