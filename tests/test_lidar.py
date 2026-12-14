"""Canopy height from EPT lidar: octree walk and the canopy raster."""

from __future__ import annotations

import io

import numpy as np
import pytest

laspy = pytest.importorskip("laspy")
pytest.importorskip("lazrs")

from rasterio.crs import CRS                              # noqa: E402
from rasterio.transform import from_origin                # noqa: E402

from biome_brain import lidar                             # noqa: E402
from biome_brain.area import TerrainArea                  # noqa: E402

INFO = {"bounds": [0, 0, 0, 1024, 1024, 1024], "span": 128}
HIER = {"0-0-0-0": 10, "1-0-0-0": 5, "1-1-0-0": -1}
SUB = {"1-1-0-0": 3, "2-2-0-0": 2, "2-3-0-0": 2}


def _json(url):
    if url.endswith("ept.json"):
        return INFO
    if url.endswith("ept-hierarchy/0-0-0-0.json"):
        return HIER
    if url.endswith("ept-hierarchy/1-1-0-0.json"):
        return SUB
    raise AssertionError(url)


def test_ept_walk_keeps_nodes_on_the_map_down_to_the_depth():
    nodes, _ = lidar.ept_nodes("P", (0, 0, 600, 600), 1, fetch=_json)
    assert {k for k, _ in nodes} == {"0-0-0-0", "1-0-0-0", "1-1-0-0"}
    nodes, _ = lidar.ept_nodes("P", (0, 0, 600, 600), 2, fetch=_json)
    keys = {k for k, _ in nodes}
    assert "2-2-0-0" in keys and "2-3-0-0" not in keys      # 2-3 starts at x 768


def _laz(points):
    h = laspy.LasHeader(point_format=6, version="1.4")
    h.scales = [0.01, 0.01, 0.01]
    h.offsets = [0, 0, 0]
    las = laspy.LasData(h)
    a = np.array(points, dtype=float)
    las.x, las.y, las.z = a[:, 0], a[:, 1], a[:, 2]
    las.classification = a[:, 3].astype(np.uint8)
    buf = io.BytesIO()
    las.write(buf, do_compress=True)
    return buf.getvalue()


def test_canopy_height_keeps_tree_tops_not_buildings_or_noise():
    # a 10 x 10 m grid in web mercator, so no reprojection: (col + .5, 10 - row - .5)
    area = TerrainArea(crs=CRS.from_epsg(3857), transform=from_origin(0, 10, 1, 1),
                       cell_m=1.0, rows=10, cols=10)
    def at(r, c, z, cls):
        return (c + 0.5, 10 - r - 0.5, z, cls)
    pts = [at(r, c, 133.0, 2) for r in range(10) for c in range(10)]   # ground, +33 m datum
    pts += [at(2, 3, 148.0, 1), at(2, 3, 140.0, 5)]                    # a 15 m tree
    pts += [at(5, 5, 150.0, 6), at(8, 8, 400.0, 7)]                     # building, noise
    pts += [at(r, c, 143.0, 4) for r in (6, 7, 8) for c in (1, 2, 3) if (r, c) != (7, 2)]
    data = _laz(pts)
    info = {"bounds": [0, 0, 0, 16, 16, 16], "span": 128}
    dem = np.full((10, 10), 100.0, np.float32)
    dem[0, 9] = -999999.0
    chm, rep = lidar.canopy_height(
        dem, area, ["P"], max_depth=0, workers=2, dem_nodata=-999999.0,
        fetch_json=lambda u: info if u.endswith("ept.json") else {"0-0-0-0": len(pts)},
        fetch_node=lambda u: data, progress=lambda *_: None)
    m = lidar.chm_metres(chm)
    assert rep["datum_offset_m"] == pytest.approx(33.0, abs=0.01)
    assert m[2, 3] == pytest.approx(15.0)
    assert m[5, 5] == 0.0 and m[8, 8] == 0.0                  # not canopy
    assert m[7, 2] == pytest.approx(10.0)                     # a pit the thin cloud missed
    assert m[2, 4] == 0.0                                     # one crown does not spread
    assert chm[0, 9] == lidar.CHM_NODATA


def test_canopy_height_on_a_2m_grid_and_unsurveyed_land():
    # 40 x 40 m at 2 m: a tree at (31 m E, 9 m N), returns only on the east
    # half; the west half of the land has no survey and reads unknown, not 0 %
    area = TerrainArea(crs=CRS.from_epsg(3857), transform=from_origin(0, 40, 2, 2),
                       cell_m=2.0, rows=20, cols=20)
    pts = [(x + 0.5, y + 0.5, 133.0, 2) for x in range(20, 40, 2) for y in range(0, 40, 2)]
    pts += [(31.0, 9.0, 150.0, 1)]                                     # a 17 m tree
    data = _laz(pts)
    info = {"bounds": [0, 0, 0, 64, 64, 64], "span": 128}
    dem = np.full((20, 20), 100.0, np.float32)
    chm, rep = lidar.canopy_height(
        dem, area, ["P"], max_depth=0, workers=2,
        fetch_json=lambda u: info if u.endswith("ept.json") else {"0-0-0-0": len(pts)},
        fetch_node=lambda u: data, progress=lambda *_: None)
    m = lidar.chm_metres(chm)
    assert m[15, 15] == pytest.approx(17.0)          # row (40-9)//2, col 31//2
    assert (chm[:, :8] == lidar.CHM_NODATA).all()     # west half: no returns at all
    assert (chm[:, 12:] != lidar.CHM_NODATA).all()
    assert rep["unsurveyed_land_cells"] >= 8 * 20


def test_get_retries_a_reset_connection(monkeypatch):
    import urllib.error
    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"laz"

    def urlopen(req, timeout):
        calls.append(req)
        if len(calls) < 3:
            raise urllib.error.URLError(ConnectionResetError(10054, "reset"))
        return Resp()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert lidar._get("https://example.invalid/n.laz") == b"laz" and len(calls) == 3
