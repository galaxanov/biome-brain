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


# --- Overpass -> Geofabrik auto-fallback (pipeline._load_landcover) ----------
# When live Overpass returns no roads (a throttle, not a true empty), the
# loader switches roads + the water/building carve to Geofabrik for that run.

class _Area:
    crs = "EPSG:32610"


class _FullProf:
    def __init__(self, roads_source):
        self.sources = {"roads": {"source": roads_source}}
        self.raw = {}


def _patch_common(monkeypatch):
    """Stub every network/IO dependency of _load_landcover except roads."""
    import geopandas as gpd
    from biome_brain import exclude, geofabrik, osm
    calls = {"ensure_extract": 0}
    monkeypatch.setattr(exclude, "build_exclude",
                        lambda *a, **k: (0, 0))
    monkeypatch.setattr(osm, "load_features_file",
                        lambda *a, **k: gpd.GeoDataFrame({"geometry": []},
                                                         geometry="geometry"))

    def _ensure(*a, **k):
        calls["ensure_extract"] += 1
        return "/fake/extract"

    monkeypatch.setattr(geofabrik, "ensure_extract", _ensure)
    monkeypatch.setattr(geofabrik, "layer_path", lambda *a, **k: None)
    return calls


def test_overpass_empty_falls_back_to_geofabrik(monkeypatch):
    import geopandas as gpd
    from shapely.geometry import LineString
    from biome_brain import pipeline, roads as roads_mod

    calls = _patch_common(monkeypatch)
    seen = []

    def _load_roads(profile, area, **k):
        src = profile.sources["roads"]["source"]
        seen.append(src)
        if src == "geofabrik":
            return gpd.GeoDataFrame({"geometry": [LineString([(0, 0), (1, 1)])]},
                                    crs=area.crs)
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=area.crs)

    monkeypatch.setattr(roads_mod, "load_roads", _load_roads)

    prof = _FullProf("overpass")
    reg = {}
    pipeline._load_landcover(reg, _Area(), prof, cache_dir="/tmp/x",
                             ttl_days=30, debug=False, use_osm=True)

    assert seen == ["overpass", "geofabrik"]            # retried via Geofabrik
    assert prof.sources["roads"]["source"] == "geofabrik"
    assert calls["ensure_extract"] == 1                 # carve switched too


def test_overpass_with_roads_does_not_fall_back(monkeypatch):
    import geopandas as gpd
    from shapely.geometry import LineString
    from biome_brain import pipeline, roads as roads_mod

    calls = _patch_common(monkeypatch)
    seen = []

    def _load_roads(profile, area, **k):
        seen.append(profile.sources["roads"]["source"])
        return gpd.GeoDataFrame({"geometry": [LineString([(0, 0), (1, 1)])]},
                                crs=area.crs)

    monkeypatch.setattr(roads_mod, "load_roads", _load_roads)

    prof = _FullProf("overpass")
    pipeline._load_landcover({}, _Area(), prof, cache_dir="/tmp/x",
                             ttl_days=30, debug=False, use_osm=True)

    assert seen == ["overpass"]                         # no retry
    assert prof.sources["roads"]["source"] == "overpass"
    assert calls["ensure_extract"] == 0
