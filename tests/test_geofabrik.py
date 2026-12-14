"""Geofabrik region resolution + extract plumbing — offline.

No network: resolve_region runs on a synthetic index; layer_path and the
zip-slip guard run on temp files.
"""

from __future__ import annotations

import io
import os
import zipfile

import pytest

shapely = pytest.importorskip("shapely")
from shapely.geometry import box, mapping                 # noqa: E402

from biome_brain import geofabrik as G                    # noqa: E402


def _feat(rid, poly, *, shp=True):
    urls = {"pbf": f"https://x/{rid}.osm.pbf"}
    if shp:
        urls["shp"] = f"https://x/{rid}-free.shp.zip"
    return {"type": "Feature", "geometry": mapping(poly),
            "properties": {"id": rid, "urls": urls}}


def _index(features):
    return {"type": "FeatureCollection", "features": features}


# AOI is a small box well inside all three nested regions.
AOI = (10.0, 10.0, 10.2, 10.2)        # (W, S, E, N)


def test_resolve_picks_smallest_covering_region():
    idx = _index([
        _feat("world",  box(-180, -90, 180, 90)),
        _feat("state",  box(0, 0, 20, 20)),
        _feat("county", box(9, 9, 11, 11)),            # smallest that covers AOI
        _feat("elsewhere", box(50, 50, 60, 60)),
    ])
    rid, url = G.resolve_region(AOI, idx, need="shp")
    assert rid == "county"
    assert url.endswith("county-free.shp.zip")


def test_resolve_skips_region_without_shp():
    # The smallest region lacks a shapefile download -> fall back to the next.
    idx = _index([
        _feat("state",  box(0, 0, 20, 20)),
        _feat("county", box(9, 9, 11, 11), shp=False),
    ])
    rid, _ = G.resolve_region(AOI, idx, need="shp")
    assert rid == "state"


def test_resolve_falls_back_to_centre_with_warning(capsys):
    # No region fully covers the AOI, but one covers its centre.
    aoi = (9.5, 9.5, 11.5, 11.5)                        # straddles county's east edge
    idx = _index([_feat("county", box(8, 8, 11, 12))])  # covers centre, not full AOI
    rid, _ = G.resolve_region(aoi, idx, need="shp")
    assert rid == "county"
    assert "WARNING" in capsys.readouterr().out


def test_resolve_raises_when_nothing_covers():
    idx = _index([_feat("elsewhere", box(50, 50, 60, 60))])
    with pytest.raises(LookupError):
        G.resolve_region(AOI, idx, need="shp")


def test_layer_path_maps_kinds(tmp_path):
    (tmp_path / "gis_osm_water_a_free_1.shp").write_text("")
    (tmp_path / "gis_osm_roads_free_1.shp").write_text("")
    assert G.layer_path(str(tmp_path), "water").endswith("water_a_free_1.shp")
    assert G.layer_path(str(tmp_path), "roads").endswith("roads_free_1.shp")
    assert G.layer_path(str(tmp_path), "building") is None      # not present
    assert G.layer_path(str(tmp_path), "bogus") is None         # unknown kind


def test_safe_extract_blocks_zip_slip(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../escape.txt", "x")
    buf.seek(0)
    with zipfile.ZipFile(buf) as z:
        with pytest.raises(ValueError):
            G._safe_extract(z, str(tmp_path / "out"))


def test_safe_extract_allows_normal_members(tmp_path):
    dest = tmp_path / "out"
    os.makedirs(dest)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("gis_osm_water_a_free_1.shp", "x")
    buf.seek(0)
    with zipfile.ZipFile(buf) as z:
        G._safe_extract(z, str(dest))
    assert (dest / "gis_osm_water_a_free_1.shp").exists()


def test_local_clip_caches_the_window_as_a_geopackage(tmp_path):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import LineString
    from biome_brain import geofabrik
    shp = tmp_path / "gis_osm_roads_free_1.shp"
    g = gpd.GeoDataFrame({"fclass": ["primary", "track", "path"]},
                         geometry=[LineString([(-121.9, 36.3), (-121.8, 36.31)]),
                                   LineString([(-121.7, 36.2), (-121.6, 36.25)]),
                                   LineString([(-119.0, 35.0), (-118.9, 35.1)])],   # far away
                         crs="EPSG:4326")
    g.to_file(str(shp))
    bbox = (-121.95, 36.15, -121.55, 36.45)
    clip = geofabrik.local_clip(str(shp), bbox)
    assert clip.endswith(".gpkg") and "_clips" in clip
    got = gpd.read_file(clip)
    assert sorted(got["fclass"]) == ["primary", "track"]        # the far line is not in the cell
    assert geofabrik.local_clip(str(shp), bbox) == clip          # reused
    other = tmp_path / "roads.shp"
    g.to_file(str(other))
    assert geofabrik.local_clip(str(other), bbox) == str(other)  # not a Geofabrik layer
