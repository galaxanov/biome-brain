"""Pluggable road source (roads.py): MTFCC mapping + the map-agnostic `file`
backend. The `tiger` and `overpass` backends hit the network, so they are not
exercised here; the shared normalisation path (_finish) is covered via `file`.
"""

from __future__ import annotations

import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from shapely.geometry import LineString                            # noqa: E402
from rasterio.transform import from_origin                         # noqa: E402

from biome_brain.area import TerrainArea                           # noqa: E402
from biome_brain import roads                                      # noqa: E402


def _area(rows=100, cols=100, cell=1.0, e0=0.0, n1=None):
    n1 = n1 if n1 is not None else rows * cell
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(e0, n1, cell, cell), cell_m=cell,
                       rows=rows, cols=cols, nodata=-999999.0)


class _Prof:
    """Minimal stand-in for Profile: only .sources is read by load_roads."""
    def __init__(self, sources):
        self.sources = sources


# --------------------------------------------------------------------------- #
def test_mtfcc_mapping_hits_real_osm_vocab():
    from biome_brain.exclude import DEFAULT_ROAD_M, TRAIL_HIGHWAYS
    # the state-highway class (CA-1 through Big Sur) must resolve to a drivable road
    assert roads.MTFCC_HIGHWAY["S1200"] == "secondary"
    assert roads.MTFCC_HIGHWAY["S1100"] == "motorway"
    # every mapped value must be a highway the carve logic recognises, else the
    # width lookup silently falls back to default and the mapping is pointless.
    known = set(DEFAULT_ROAD_M) | set(TRAIL_HIGHWAYS)
    for code, hw in roads.MTFCC_HIGHWAY.items():
        assert hw in known, f"{code}->{hw} unknown to exclude.py"


def test_no_source_returns_empty():
    g = roads.load_roads(_Prof({}), _area())
    assert len(g) == 0
    assert "highway" in g.columns


def test_overpass_skipped_when_osm_off():
    # use_osm=False must not touch the network for the overpass backend
    prof = _Prof({"roads": {"source": "overpass"}})
    g = roads.load_roads(prof, _area(), use_osm=False)
    assert len(g) == 0


def test_unknown_source_raises():
    with pytest.raises(ValueError):
        roads.load_roads(_Prof({"roads": {"source": "nope"}}), _area())


def _write_lines(path, crs, records):
    gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    gdf.to_file(path, driver="GeoJSON")


def test_file_backend_default_fclass(tmp_path):
    """Geofabrik-style extract: fclass column copied straight to `highway`."""
    p = tmp_path / "roads.geojson"
    _write_lines(p, "EPSG:26910", [
        {"fclass": "secondary", "geometry": LineString([(10, 10), (90, 90)])},
        {"fclass": "track", "geometry": LineString([(20, 80), (80, 20)])},
    ])
    prof = _Prof({"roads": {"source": "file", "file": {"path": str(p)}}})
    g = roads.load_roads(prof, _area())
    assert len(g) == 2
    assert set(g["highway"]) == {"secondary", "track"}


def test_file_backend_class_map_and_clip(tmp_path):
    """class_map renames source values; lines outside the AOI are clipped out."""
    p = tmp_path / "roads.geojson"
    _write_lines(p, "EPSG:26910", [
        {"roadtype": "HW", "geometry": LineString([(10, 10), (90, 90)])},   # inside
        {"roadtype": "HW", "geometry": LineString([(500, 500), (600, 600)])},  # outside
    ])
    prof = _Prof({"roads": {"source": "file",
                            "file": {"path": str(p), "class_field": "roadtype",
                                     "class_map": {"HW": "primary"}}}})
    g = roads.load_roads(prof, _area())
    assert len(g) == 1                     # the far line is clipped away
    assert list(g["highway"]) == ["primary"]


def test_file_backend_reprojects(tmp_path):
    """A WGS84 source is reprojected to the grid CRS before clipping."""
    # UTM 10N easting 600000 / northing 4018000 ~= Point Sur; put the grid there.
    area = _area(rows=200, cols=200, cell=1.0, e0=600000.0, n1=4018200.0)
    import geopandas as _gpd
    # a line defined in grid CRS, then shipped as WGS84 so load_roads must convert
    line = _gpd.GeoDataFrame(
        {"fclass": ["residential"],
         "geometry": [LineString([(600050, 4018050), (600150, 4018150)])]},
        geometry="geometry", crs="EPSG:26910").to_crs("EPSG:4326")
    p = tmp_path / "wgs.geojson"
    line.to_file(p, driver="GeoJSON")
    prof = _Prof({"roads": {"source": "file", "file": {"path": str(p)}}})
    g = roads.load_roads(prof, area)
    assert len(g) == 1
    assert g.crs.to_epsg() == 26910


def test_file_backend_multilayer_gpkg_layer(tmp_path):
    """A multi-layer GeoPackage needs the layer named, or read_file returns the
    first (wrong) layer. Mirrors a Geofabrik extract: a decoy points layer sits
    before the roads layer."""
    from shapely.geometry import Point
    p = tmp_path / "extract.gpkg"
    # decoy layer first (points, not roads) — would be read by default
    gpd.GeoDataFrame({"fclass": ["parking"], "geometry": [Point(50, 50)]},
                     geometry="geometry", crs="EPSG:26910").to_file(
        p, layer="gis_osm_traffic_free", driver="GPKG")
    # the real roads layer, added second
    gpd.GeoDataFrame(
        {"fclass": ["secondary", "track"],
         "geometry": [LineString([(10, 10), (90, 90)]),
                      LineString([(20, 80), (80, 20)])]},
        geometry="geometry", crs="EPSG:26910").to_file(
        p, layer="gis_osm_roads_free", driver="GPKG")
    prof = _Prof({"roads": {"source": "file",
                            "file": {"path": str(p),
                                     "layer": "gis_osm_roads_free"}}})
    g = roads.load_roads(prof, _area())
    assert len(g) == 2                      # 0 without the layer key (reads points)
    assert set(g["highway"]) == {"secondary", "track"}


def test_file_backend_keeps_the_bridge_column(tmp_path):
    """Geofabrik marks bridges T/F; guard rails stop at them (guardrails.py)."""
    p = tmp_path / "roads.geojson"
    _write_lines(p, "EPSG:26910", [
        {"fclass": "primary", "bridge": "T", "geometry": LineString([(10, 10), (90, 90)])},
        {"fclass": "primary", "bridge": "F", "geometry": LineString([(20, 80), (80, 20)])},
    ])
    prof = _Prof({"roads": {"source": "file", "file": {"path": str(p)}}})
    g = roads.load_roads(prof, _area())
    assert sorted(g["bridge"]) == ["F", "T"]


# --- roads drawn by hand (sources.roads.drawn) ---
STRIP = {"highway": "service:paved:7", "line": [[598410, 4025810], [598440, 4025810]], "instead_of": [7]}


def test_a_drawn_road_takes_the_place_of_the_ways_it_names(tmp_path):
    from shapely.geometry import LineString
    area = _area(e0=598400.0, n1=4025900.0)
    path = tmp_path / "r.gpkg"
    _write_lines(str(path), "EPSG:26910", [
        {"fclass": "service", "osm_id": "7", "geometry": LineString([(598410, 4025820), (598450, 4025820)])},
        {"fclass": "primary", "osm_id": "8", "geometry": LineString([(598410, 4025840), (598450, 4025840)])}])
    far = {"highway": "service", "line": [[500000, 4000000], [500010, 4000000]]}
    cfg = {"source": "file", "file": {"path": str(path)}, "surface_lookup": False, "drawn": [STRIP, far]}
    g = roads.load_roads(_Prof({"roads": cfg}), area, use_osm=False)
    assert sorted(g["highway"]) == ["primary", "service:paved:7"]
    assert g[g["highway"] != "primary"].geometry.iloc[0].length == 30


@pytest.mark.parametrize("bad", [
    {"highway": "lane"}, {"highway": "service:tarmac:7"}, {"highway": "service:paved:70"},
    {"highway": "service:paved:wide"}, {"line": [[1, 2]]}, {"line": [[10, 20], [30, 40]]}, {"line": "x"},
    {"instead_of": ["way"]}, {"width": 7}])
def test_a_wrong_drawn_road_is_named(bad):
    with pytest.raises(ValueError, match=r"drawn\[0\]"):
        roads.drawn_roads({"drawn": [{**STRIP, **bad}]})
