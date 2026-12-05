"""Fetch mode can pick vector sources (Geofabrik / TIGER), via the same
_apply_overrides the My-data path uses. No network."""

from biome_brain.webgui import jobs


class _Prof:
    def __init__(self):
        self.sources = {}


def test_geofabrik_roads_and_osm():
    p = _Prof()
    jobs._apply_overrides(p, {"roads": {"source": "geofabrik"},
                              "osm": {"source": "geofabrik"}})
    assert p.sources["roads"] == {"source": "geofabrik"}
    assert p.sources["osm"]["source"] == "geofabrik"
    assert p.sources["osm"]["layers"] == ["water", "building"]


def test_tiger_roads_with_counties():
    p = _Prof()
    jobs._apply_overrides(p, {"roads": {"source": "tiger",
                                        "tiger_counties": "06053, 06069",
                                        "tiger_year": "2023"}})
    rd = p.sources["roads"]
    assert rd["source"] == "tiger"
    assert rd["tiger"]["counties"] == ["06053", "06069"]
    assert rd["tiger"]["year"] == 2023


def test_empty_overrides_keep_profile_default():
    p = _Prof()
    jobs._apply_overrides(p, {"roads": {}, "osm": {}})
    assert p.sources == {}
