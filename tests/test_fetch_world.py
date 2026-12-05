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
