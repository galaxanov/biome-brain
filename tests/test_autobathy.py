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


def _no_cudem(monkeypatch):
    """Force the CUDEM step to find no coverage, so the test exercises the GEBCO
    fallback path offline (no remote VRT read)."""
    monkeypatch.setattr(build_dem, "fetch_cudem_grid",
                        lambda area, **k: (None, None))


def test_fills_ocean_from_gebco(tmp_path, monkeypatch):
    # left 60 cols ocean (nodata, border-connected, > min area), right 40 land
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    _write_dem(dem, arr)
    calls = _mock_gebco(monkeypatch, dem, value=-10.0)
    _no_cudem(monkeypatch)

    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0, naturalize=False,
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
    _no_cudem(monkeypatch)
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
    _no_cudem(monkeypatch)
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    with rasterio.open(out) as d:
        v = d.read(1)
    assert np.all(v[:, :60] <= 0.0)            # never above the surface


def test_fetch_cudem_cache_round_trip(tmp_path):
    # Seed the cache the way fetch_cudem_grid writes it, then confirm a hit reads
    # back the values + valid mask with no network.
    arr = np.full((20, 20), 5.0, "float32")
    area = _write_dem(str(tmp_path / "d.tif"), arr)
    cud = np.full(area.shape, -99999.0, "float32")
    cud[:, :8] = -7.0                                   # a surveyed ocean strip
    key = build_dem._grid_key(area)
    cache = tmp_path / "cache"
    cache.mkdir()
    write_gtiff(str(cache / f"cudem_{key}.tif"), cud, area,
                nodata=-99999.0, dtype="float32")
    vals, valid = build_dem.fetch_cudem_grid(area, cache_dir=str(cache))
    assert valid is not None
    assert valid[:, :8].all() and not valid[:, 8:].any()
    assert np.allclose(vals[valid], -7.0)


def test_fetch_cudem_none_on_failure(tmp_path):
    # A bad VRT path (no network coverage) returns (None, None), offline-safe.
    arr = np.full((16, 16), 5.0, "float32")
    area = _write_dem(str(tmp_path / "d.tif"), arr)
    vals, valid = build_dem.fetch_cudem_grid(
        area, cache_dir=str(tmp_path / "c"),
        vrt="/vsicurl/https://example.invalid/nope.vrt", log=lambda *a: None)
    assert vals is None and valid is None


def test_cudem_preferred_and_refines_coast(tmp_path, monkeypatch):
    # Land mask: left 60 cols ocean (nodata). CUDEM covers the whole grid and
    # calls the left 50 cols ocean (-8 m) and the rest land. CUDEM must drive
    # both the fill value AND the shoreline (col 50-59, land-mask ocean but CUDEM
    # land, stay at the land DEM; GEBCO must not be called since CUDEM covers all).
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    area = _write_dem(dem, arr)
    calls = _mock_gebco(monkeypatch, dem, value=-10.0)
    cud = np.full(area.shape, 3.0, "float32")           # mostly land (+3)
    cud[:, :50] = -8.0                                   # surveyed ocean
    valid = np.ones(area.shape, bool)
    monkeypatch.setattr(build_dem, "fetch_cudem_grid",
                        lambda a, **k: (cud, valid))
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0,
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    with rasterio.open(out) as d:
        v = d.read(1)
    assert np.allclose(v[:, :50], -8.0)                 # CUDEM seabed, not GEBCO
    assert calls["n"] == 0                              # CUDEM covered all ocean
    # cols 50-59: land-mask called them ocean but CUDEM says land, and the land
    # DEM was nodata there, so CUDEM's land value fills the hole (no gap).
    assert np.allclose(v[:, 50:60], 3.0)
    assert np.allclose(v[:, 60:], 5.0)                  # real land untouched


def test_cudem_then_gebco_for_gaps(tmp_path, monkeypatch):
    # CUDEM covers only the left 30 cols; GEBCO fills the remaining ocean (30-59).
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    area = _write_dem(dem, arr)
    calls = _mock_gebco(monkeypatch, dem, value=-10.0)
    cud = np.full(area.shape, -99999.0, "float32")
    cud[:, :30] = -6.0
    valid = np.zeros(area.shape, bool); valid[:, :30] = True
    monkeypatch.setattr(build_dem, "fetch_cudem_grid",
                        lambda a, **k: (cud, valid))
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0, naturalize=False,
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    with rasterio.open(out) as d:
        v = d.read(1)
    assert np.allclose(v[:, :30], -6.0)                 # CUDEM where surveyed
    assert np.allclose(v[:, 30:60], -10.0)              # GEBCO filled the gap
    assert calls["n"] == 1                              # GEBCO was needed


def test_seabed_from_dem_explicit_ocean_grades(tmp_path, monkeypatch):
    # The `run` pipeline hands seabed_from_dem a DEM that is already FINITE
    # everywhere (ocean is a flat nearest-land smear, not nodata) plus its own
    # ocean mask. seabed_from_dem must still replace that flat ocean with a
    # graded shelf below sea level, and leave land alone.
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = 0.6                       # flat ocean fill, finite (not NOD)
    area = _write_dem(str(tmp_path / "d.tif"), arr)
    ocean = np.zeros((100, 100), bool)
    ocean[:, :60] = True
    _no_cudem(monkeypatch)
    _mock_gebco(monkeypatch, str(tmp_path / "d.tif"), value=-20.0)

    out, filled = build_dem.seabed_from_dem(
        area, arr, NOD, ocean=ocean, cache_dir=str(tmp_path / "c"),
        log=lambda *a: None)
    assert filled[:, :60].all()                  # every ocean cell got a seabed
    assert np.allclose(out[:, 60:], 5.0)         # land untouched
    assert np.all(out[ocean] <= 0.0)             # ocean never above the surface
    near = out[:, 55:60].mean()                  # just offshore of the coast
    far = out[:, :5].mean()                      # farthest from shore
    assert near > far                            # deepens with distance
    assert out[ocean].std() > 1.0                # graded, not a flat plateau


def test_seabed_from_dem_inland_is_offline_noop(tmp_path, monkeypatch):
    # No ocean -> no fetch, empty filled mask (inland maps stay offline).
    arr = np.full((40, 40), 5.0, "float32")
    area = _write_dem(str(tmp_path / "d.tif"), arr)
    calls = _mock_gebco(monkeypatch, str(tmp_path / "d.tif"))
    _no_cudem(monkeypatch)
    out, filled = build_dem.seabed_from_dem(
        area, arr, NOD, ocean=np.zeros((40, 40), bool),
        cache_dir=str(tmp_path / "c"), log=lambda *a: None)
    assert not filled.any()
    assert calls["n"] == 0
    assert np.allclose(out, 5.0)


def test_shelf_deepens_smoothly_from_the_beach():
    # 1-D coast: land on the right (cols 200+), ocean to the left, flat -30 m
    # plateau (coarse GEBCO). The shelf must start at ~0 m at the beach, get
    # deeper every step offshore, be steepest at the beach, and reach the deep
    # value near the far edge, not a near-flat shelf at the foot of the coast.
    cell = 10.0
    out = np.full((5, 240), 5.0, "float32")
    ocean = np.zeros(out.shape, bool)
    ocean[:, :200] = True
    out[ocean] = -30.0
    res = build_dem._shelf_from_shore(out, ocean, ocean, cell, log=lambda *a: None)
    row = res[2, :200][::-1]                     # index 0 = first cell off the beach
    assert -2.0 < row[0] <= 0.0                  # starts at the beach
    assert np.all(np.diff(row) <= 1e-4)          # never gets shallower offshore
    steps = -np.diff(row)
    assert steps[:10].mean() > 3 * steps[-10:].mean()   # steepest near the beach
    assert row[25] < -10.0                       # 250 m out: well off the bottom of the cliff
    assert row[-1] < -28.0                       # reaches the deep value offshore
    assert np.allclose(res[~ocean], 5.0)         # land untouched


def test_naturalize_makes_a_gradual_shelf(tmp_path, monkeypatch):
    # Land = right 40 cols; ocean = left 60 cols, filled flat by GEBCO (-20).
    # Naturalize must turn the flat plateau into a shelf that deepens with
    # distance from the shore (col 60): shallow near shore, deeper far out, and
    # no single flat value.
    arr = np.full((100, 100), 5.0, "float32")
    arr[:, :60] = NOD
    dem = str(tmp_path / "land.tif")
    _write_dem(dem, arr)
    _mock_gebco(monkeypatch, dem, value=-20.0)
    _no_cudem(monkeypatch)
    out = build_dem.autofill_ocean_gebco(dem, str(tmp_path / "out.tif"),
                                         sea_level_m=0.0, naturalize=True,
                                         cache_dir=str(tmp_path / "cache"),
                                         log=lambda *a: None)
    with rasterio.open(out) as d:
        v = d.read(1)
    near = v[:, 55:60].mean()        # just offshore of the coast at col 60
    far = v[:, :5].mean()            # farthest from shore
    assert near > far                # deepens with distance (near is shallower)
    assert near > -5.0               # a gentle nearshore shelf, not a cliff
    assert v[:, :60].std() > 1.0     # graded, not a flat plateau
    assert np.all(v[:, :60] <= 0.0)  # never above the surface
    assert np.allclose(v[:, 60:], 5.0)  # land untouched
