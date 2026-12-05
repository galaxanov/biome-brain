"""Fetch-mode DEM source selection (fetch_dem_auto).

No network: the two leaf fetchers are monkeypatched so we only assert which
source is tried, and in what order, for each `res` value.
"""

from biome_brain import fetch_world as fw


def _record(monkeypatch, *, dep_returns=None):
    """Patch the leaf fetchers to record calls. 3DEP returns None (no coverage)
    unless `dep_returns` maps a res -> dict to simulate a hit."""
    calls = []
    dep_returns = dep_returns or {}

    def fake_3dep(lat, lon, size_m, cell_m, out_path, *, cache_dir, res=1, log=print):
        calls.append(("3dep", res))
        return dep_returns.get(res)

    def fake_srtm(lat, lon, size_m, cell_m, out_path, *, cache_dir, log=print):
        calls.append(("srtm", 30))
        return {"path": out_path, "source": "srtm-30m"}

    monkeypatch.setattr(fw, "fetch_dem_3dep", fake_3dep)
    monkeypatch.setattr(fw, "fetch_dem", fake_srtm)
    return calls


def _run(res):
    return fw.fetch_dem_auto(36.0, -121.0, 2048, 2.0, "/tmp/out.tif",
                             cache_dir="/tmp/cache", res=res)


def test_auto_tries_1m_then_10m_then_srtm(monkeypatch):
    calls = _record(monkeypatch)
    _run("auto")
    assert calls == [("3dep", 1), ("3dep", 10), ("srtm", 30)]


def test_res_1_falls_back_to_srtm_when_no_lidar(monkeypatch):
    calls = _record(monkeypatch)
    _run(1)
    assert calls == [("3dep", 1), ("srtm", 30)]


def test_res_10_falls_back_to_srtm(monkeypatch):
    calls = _record(monkeypatch)
    _run(10)
    assert calls == [("3dep", 10), ("srtm", 30)]


def test_res_30_uses_srtm_only(monkeypatch):
    calls = _record(monkeypatch)
    _run(30)
    assert calls == [("srtm", 30)]


def test_string_res_is_coerced(monkeypatch):
    calls = _record(monkeypatch)
    _run("1")
    assert calls == [("3dep", 1), ("srtm", 30)]


def test_unrecognised_res_behaves_as_auto(monkeypatch):
    calls = _record(monkeypatch)
    _run("bogus")
    assert calls == [("3dep", 1), ("3dep", 10), ("srtm", 30)]


def test_first_lidar_hit_short_circuits(monkeypatch):
    # 1 m lidar is present: never try 10 m or SRTM.
    calls = _record(monkeypatch, dep_returns={1: {"path": "/tmp/out.tif",
                                                  "source": "3dep-1m"}})
    info = _run("auto")
    assert calls == [("3dep", 1)]
    assert info["source"] == "3dep-1m"


# --- ocean fill (3DEP land + SRTM/GEBCO bathy underneath) --------------------

def test_fill_ocean_from_merges_land_and_bathy(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import Affine

    NOD = -999999.0
    tf = Affine.translation(0, 32) * Affine.scale(1, -1)

    def _w(arr, name):
        p = str(tmp_path / name)
        with rasterio.open(p, "w", driver="GTiff", height=32, width=32, count=1,
                           dtype="float32", crs="EPSG:32610", transform=tf,
                           nodata=NOD) as d:
            d.write(arr.astype("float32"), 1)
        return p

    # topo: 3DEP. Left half = land (10 m), right half = ocean (nodata).
    topo = np.full((32, 32), 10.0, dtype="float32")
    topo[:, 16:] = NOD
    # base: SRTM/GEBCO. Right half = sea floor (-40 m); left half land (9 m).
    base = np.full((32, 32), 9.0, dtype="float32")
    base[:, 16:] = -40.0

    out = fw.fill_ocean_from(_w(topo, "topo.tif"), _w(base, "base.tif"),
                             str(tmp_path / "merged.tif"))
    with rasterio.open(out) as s:
        m = s.read(1)
    # Land kept from 3DEP (10, not base's 9); ocean filled from base (-40).
    assert np.allclose(m[:, :16], 10.0)
    assert np.allclose(m[:, 16:], -40.0)
    assert not (m == NOD).any()            # no holes left


def test_fill_ocean_from_grid_mismatch_is_safe(tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import Affine

    def _w(h, w, name):
        p = str(tmp_path / name)
        tf = Affine.translation(0, h) * Affine.scale(1, -1)
        with rasterio.open(p, "w", driver="GTiff", height=h, width=w, count=1,
                           dtype="float32", crs="EPSG:32610", transform=tf,
                           nodata=-999999.0) as d:
            d.write(np.zeros((h, w), "float32"), 1)
        return p

    topo = _w(32, 32, "t.tif")
    base = _w(16, 16, "b.tif")             # different shape
    out = fw.fill_ocean_from(topo, base, str(tmp_path / "o.tif"))
    assert out == topo                     # returns topo unchanged, no crash
