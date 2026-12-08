"""A failed Overpass download must never be saved as "nothing here". osmnx runs
for real; only the HTTP request underneath it is faked."""

from __future__ import annotations

import time

import pytest
from affine import Affine
from rasterio.crs import CRS

from biome_brain import osm
from biome_brain.area import TerrainArea

ox = pytest.importorskip("osmnx")

AREA = TerrainArea(CRS.from_epsg(26910), Affine(2, 0, 602704, 0, -2, 4016048), 2.0, 1280, 1280)
TAGS = {"waterway": ["river"]}
EMPTY = {"elements": []}
TIMED_OUT = {"elements": [], "remark": 'runtime error: Query timed out in "query"'}


def river():
    w, s, e, n = AREA.wgs84_bbox()
    x, y = (w + e) / 2, (s + n) / 2
    return {"elements": [
        {"type": "node", "id": 1, "lon": x, "lat": y},
        {"type": "node", "id": 2, "lon": x + 0.001, "lat": y + 0.001},
        {"type": "way", "id": 3, "nodes": [1, 2], "tags": {"waterway": "river"}}]}


def error_page():
    return ox._errors.InsufficientResponseError(
        "'overpass.kumi.systems' responded: 200 OK <html>runtime error</html>")


def serve(monkeypatch, *replies):
    """Answer each request with the next reply (the last one repeats). Returns
    the list of servers asked."""
    asked = []

    def request(data):
        asked.append(ox.settings.overpass_url)
        reply = replies[min(len(asked), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(ox._overpass, "_overpass_request", request)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.delenv("BIOME_OSM_RETRIES", raising=False)
    return asked


def fetch(tmp_path):
    return osm.fetch_features(AREA, TAGS, name="waterways", cache_dir=str(tmp_path))


def test_error_page_moves_on_to_the_next_server(tmp_path, monkeypatch):
    asked = serve(monkeypatch, error_page(), river())
    assert len(fetch(tmp_path)) == 1
    assert asked == osm.OVERPASS_MIRRORS[:2]


@pytest.mark.parametrize("reply", [error_page(), TIMED_OUT, ConnectionError("unreachable")],
                         ids=["error page", "server gave up", "no connection"])
def test_failure_is_raised_and_nothing_is_saved(tmp_path, monkeypatch, reply):
    asked = serve(monkeypatch, reply)
    with pytest.raises(RuntimeError, match="download of 'waterways' failed"):
        fetch(tmp_path)
    assert len(asked) == 3
    assert list(tmp_path.iterdir()) == []


def test_a_good_empty_reply_is_remembered(tmp_path, monkeypatch):
    asked = serve(monkeypatch, EMPTY)
    assert len(fetch(tmp_path)) == 0
    assert len(fetch(tmp_path)) == 0
    assert len(asked) == 1


def test_old_empty_markers_are_not_trusted(tmp_path, monkeypatch):
    open(osm._cache_path(str(tmp_path), "waterways", AREA, TAGS) + ".empty", "w").close()
    asked = serve(monkeypatch, river())
    assert len(fetch(tmp_path)) == 1
    assert len(asked) == 1
