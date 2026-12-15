"""What roads are made of (roadsurface.py): the tags, where they come from, the
neighbours, and what the splines, lines and beds make of it. Offline."""

import io
import json
import os
import re
import urllib.error

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from affine import Affine                                   # noqa: E402
from shapely.geometry import LineString                     # noqa: E402

from biome_brain import roadlayer as rl, roadshape as sh, roadsurface as rs  # noqa: E402
from biome_brain.area import TerrainArea                     # noqa: E402

E0, N0, SIZE = 600000.0, 4019000.0, 400


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _roads(rows):
    """rows: [(highway, [(x, z)], {columns})]"""
    keys = sorted({k for r in rows for k in r[2]})
    return gpd.GeoDataFrame({"highway": [r[0] for r in rows],
                             **{k: [r[2].get(k) for r in rows] for k in keys}},
                            geometry=[LineString([(E0 + x, N0 + z) for x, z in r[1]]) for r in rows],
                            crs="EPSG:32610")


def _words(rows, **kw):
    g = rs.resolve(_roads(rows), _area(), **{"own_tags": True, **kw})
    return list(g["highway"]), list(g["surface_from"])


# --- the words ------------------------------------------------------------- #
@pytest.mark.parametrize("tags, group", [
    ({"surface": "asphalt"}, "paved"), ({"surface": "concrete:plates"}, "paved"),
    ({"surface": "unpaved"}, "dirt"), ({"surface": "Ground"}, "dirt"), ({"surface": "sand"}, "dirt"),
    ({"surface": "fine_gravel"}, "gravel"), ({"surface": "compacted;gravel"}, "gravel"),
    ({"surface": "grass"}, "grass"), ({"tracktype": "grade2"}, "gravel"),
    ({"tracktype": "grade1"}, None),                 # paved or hard gravel: it does not say
    ({"smoothness": "horrible"}, "dirt"), ({"smoothness": "bad"}, None),
    ({"surface": "asphalt", "smoothness": "horrible"}, "paved"),
    ({"surface": "<script>"}, None), ({}, None)])
def test_surface_group(tags, group):
    assert rs.surface_group(tags) == group


def test_width_and_lanes():
    assert rs.width_m({"width": "5.5 m"}) == 5.5 and rs.width_m({"width": "4,5"}) == 4.5
    assert rs.width_m({"width": "16'"}) == pytest.approx(4.88, abs=0.01)
    assert rs.width_m({"width": "wide"}) is None and rs.width_m({"width": "900"}) is None
    assert rs.lanes_of({"lanes": "2"}) == 2 and rs.lanes_of({"lanes": "1.5"}) is None


def test_the_word_behind_a_class():
    t = rl.tag_for_highway("unclassified:dirt:5.5")
    assert (t["prefab"], t["surface"], t["width"]) == ("RG_Road_Forest_01", "dirt", 5.5)
    assert rl.road_generator("unclassified:dirt:5.5", rl.road_stripes(None)) == ("RG_Road_Forest_01", 5.5)
    assert rl.road_width("unclassified:dirt:5.5") == 5.5
    assert rl.drawn_half_width("unclassified:dirt:5.5") == 2.75
    # asphalt without lines: a bare texture at the class's width
    assert rl.road_generator("residential:paved", rl.road_stripes(None)) == ("RG_Road_Asphalt_E_01", 7.0)
    # a paved drive: 4 m of asphalt to see
    p, w = rl.road_generator("service:paved:4", rl.road_stripes(None))
    assert p == "RG_Road_Asphalt_E_01_Narrow" and w * rl.ASPHALT_SHARE == pytest.approx(4, abs=0.05)
    # nothing but the words known here is taken from the value
    assert rl.tag_for_highway("residential:lava:9") == rl.tag_for_highway("residential")
    assert rl.tag_for_highway("residential:dirt:wide")["width"] == 5.0
    assert rl.base_class("track_grade2:paved:4") == "track_grade2"


def test_kind_and_rank():
    assert sh.kind_of("unclassified:dirt:5.5") == "lane" and sh.kind_of("unclassified") == "minor"
    assert sh.kind_of("primary:gravel:7") == "minor" and sh.kind_of("track:dirt:5.5") == "lane"
    assert sh.kind_of("residential:paved") == "minor"
    # a dirt road gives way to every paved street, not to a driveway
    assert sh.rank_of("living_street") < sh.rank_of("primary:dirt:7") \
        < sh.rank_of("unclassified:dirt:5.5") < sh.rank_of("service")
    assert sh.rank_of("residential:paved") == sh.rank_of("residential")


# --- roads ------------------------------------------------------------------ #
def test_the_tag_goes_before_the_class():
    words, where = _words([
        ("unclassified", [(0, 0), (100, 0)], {"surface": "unpaved"}),
        ("unclassified", [(0, 50), (100, 50)], {"surface": "asphalt"}),
        ("unclassified", [(0, 100), (100, 100)], {}),
        ("residential", [(0, 150), (100, 150)], {"surface": "gravel", "width": "4"}),
        ("service", [(0, 200), (100, 200)], {"surface": "concrete"}),
        ("service", [(0, 250), (100, 250)], {"surface": "dirt"}),
        ("tertiary", [(0, 300), (100, 300)], {"surface": "asphalt", "lanes": "1"}),
        ("primary", [(0, 350), (100, 350)], {"surface": "asphalt", "lane_markings": "no"}),
        ("footway", [(0, 390), (100, 390)], {"surface": "asphalt"})])
    assert words == ["unclassified:dirt:5.5", "unclassified", "unclassified", "residential:gravel:4",
                     "service:paved:4", "service", "tertiary:paved", "primary", "footway"]
    assert where == ["source", "source", "class", "source", "source", "source", "source", "source",
                     "class"]


def test_untagged_pieces_follow_the_road_of_their_name():
    old = {"name": "Old Coast Road"}
    words, where = _words([
        ("unclassified", [(0, 0), (100, 0)], {**old, "surface": "unpaved"}),
        ("residential", [(100, 0), (150, 0)], old),                   # between two unpaved ones
        ("track", [(150, 0), (200, 0)], {**old, "surface": "dirt"}),
        ("track", [(200, 0), (300, 0)], old),                         # its end is open
        ("service", [(250, 0), (250, 60)], {**old, "surface": "paved"}),   # a drive of its name
        ("residential", [(0, 0), (0, 80)], {"name": "Oak Street"}),   # another road
        ("residential", [(200, 300), (300, 300)], old)])              # its name, but not joined
    assert words == ["unclassified:dirt:5.5", "residential:dirt:5.5", "track:dirt:5.5",
                     "track:dirt:5.5", "service:paved:4", "residential", "residential"]
    assert where == ["source", "neighbour", "source", "neighbour", "source", "class", "class"]


def test_a_lane_or_track_does_not_make_a_street_unpaved():
    """Val Verde Drive, Carmel: the street is paved, the service lane behind it is not."""
    r = {"name": "Val Verde Drive"}
    for low, tag in (("service", "compacted"), ("track", "dirt")):
        words, where = _words([
            ("residential", [(0, 0), (240, 0)], r), ("residential", [(240, 0), (630, 0)], r),
            (low, [(630, 0), (750, 0)], {**r, "surface": tag}),
            ("service", [(750, 0), (800, 0)], r)])
        assert words[:2] == ["residential"] * 2 and where[:2] == ["class"] * 2
        assert where[3] == "neighbour"                                # a lane follows a lane


def test_local_roads_of_one_name_share_their_dirt_and_tracks_follow_them():
    """The Old Coast Road (a residential piece and tracks between unclassified ones)
    and Clear Ridge Road (unclassified pieces that join residential ones)."""
    r = {"name": "Coast Road"}
    words, where = _words([
        ("unclassified", [(0, 0), (900, 0)], {**r, "surface": "dirt"}),
        ("residential", [(900, 0), (1500, 0)], r), ("track", [(1500, 0), (3400, 0)], r),
        ("track", [(3400, 0), (3470, 0)], r),
        ("unclassified", [(3470, 0), (5000, 0)], {**r, "surface": "unpaved"})])
    assert where == ["source"] + ["neighbour"] * 3 + ["source"]
    assert all(":dirt" in w for w in words)
    words, where = _words([
        ("residential", [(0, 0), (900, 0)], {**r, "surface": "dirt"}),
        ("unclassified", [(900, 0), (1500, 0)], r),
        ("tertiary", [(0, 0), (0, 500)], r)])                         # a through road keeps its asphalt
    assert words[1] == "unclassified:dirt:5.5" and words[2] == "tertiary"


def test_pieces_between_asphalt_and_dirt_stay_with_their_class():
    r = {"name": "Mill Road"}
    words, where = _words([
        ("unclassified", [(0, 0), (100, 0)], {**r, "surface": "asphalt"}),
        ("unclassified", [(100, 0), (200, 0)], r),
        ("unclassified", [(200, 0), (300, 0)], {**r, "surface": "gravel"})])
    assert words[1] == "unclassified" and where[1] == "class"


# --- where the tags come from ------------------------------------------------ #
def _ids(n=3):
    return _roads([("unclassified", [(0, 50 * i), (100 + i, 50 * i)], {"osm_id": str(10 + i)})
                   for i in range(n)])


def test_lookup_asks_overpass_once_then_reads_the_cache(tmp_path, monkeypatch):
    asked = []

    def reply(url, *, data=None, timeout):
        asked.append((url, data))
        return {"elements": [{"type": "way", "id": 11, "tags": {"surface": "dirt", "name": "x"}}]}
    monkeypatch.setattr(rs, "_fetch_json", reply)
    g = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path))
    assert list(g["highway"]) == ["unclassified", "unclassified:dirt:5.5", "unclassified"]
    assert list(g["surface_from"]) == ["class", "lookup", "class"]
    assert len(asked) == 1 and b"out+tags" in asked[0][1]
    kept = json.load(open(tmp_path / rs.CACHE_FILE))["ways"]
    assert kept["11"][1] == {"surface": "dirt"} and kept["10"][1] == {}
    g2 = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path), use_osm=False)
    assert list(g2["highway"]) == list(g["highway"]) and len(asked) == 1


def test_lookup_falls_back_to_the_osm_api_within_its_limit(monkeypatch):
    asked = []

    def reply(url, *, data=None, timeout):
        if "interpreter" in url:
            raise OSError("no mirror")
        ids = url.split("=")[1].split(",")
        asked.append(len(ids))
        if "7" in ids:
            raise urllib.error.HTTPError(url, 404, "gone", {}, io.BytesIO(b""))
        return {"elements": [{"type": "way", "id": int(i), "tags": {"surface": "dirt"}} for i in ids]}
    monkeypatch.setattr(rs, "_fetch_json", reply)
    monkeypatch.setattr(rs, "API_PAUSE_S", 0)
    monkeypatch.setattr(rs, "API_BATCH", 4)
    got = rs.from_osm_api([str(i) for i in range(1, 9)])
    assert got["7"] == {} and got["8"] == {"surface": "dirt"} and len(got) == 8
    asked.clear()
    assert len(rs.from_osm_api([str(i) for i in range(100, 1100)])) == 4 * rs.API_REQUESTS
    assert len(asked) == rs.API_REQUESTS


def _osm_way(i, between=None):
    return {"dataset": "OpenStreetMap", "record_id": f"w{i}@3", "between": between}


def test_overture_takes_the_ways_the_lookup_did_not_reach(tmp_path, monkeypatch):
    def api(url, *, data=None, timeout):
        if "interpreter" in url:
            raise OSError("no mirror")
        return {"elements": [{"type": "way", "id": int(i), "tags": {}}
                             for i in url.split("=")[1].split(",")]}
    monkeypatch.setattr(rs, "_fetch_json", api)
    monkeypatch.setattr(rs, "API_BATCH", 1)
    monkeypatch.setattr(rs, "API_REQUESTS", 1)
    monkeypatch.setattr(rs, "_overture_rows", lambda bbox: [
        ([{"value": "unpaved", "between": None}], [_osm_way(12)]),         # OSM said: no tag
        ([{"value": "paved", "between": [0, 0.2]}, {"value": "dirt", "between": [0.2, 1]}],
         [_osm_way(11)]),
        ([{"value": "gravel", "between": None}], [{"dataset": "TomTom", "record_id": "w10"}])])
    g = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path))      # the longest way is 12
    assert list(g["highway"]) == ["unclassified", "unclassified:dirt:5.5", "unclassified"]
    assert list(g["surface_from"]) == ["class", "overture", "class"]
    # and it is kept for a build without a network, with where it came from
    g = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path), use_osm=False)
    assert list(g["surface_from"]) == ["class", "overture", "class"]


def test_only_streets_that_say_so_have_painted_lines():
    words, _w = _words([
        ("residential", [(0, 0), (100, 0)], {"surface": "asphalt"}),
        ("residential", [(0, 50), (100, 50)], {"lane_markings": "yes"}),
        ("unclassified", [(0, 100), (100, 100)], {"lanes": "1"}),
        ("tertiary", [(0, 150), (100, 150)], {"lane_markings": "no"})])
    assert words == ["residential", "residential:lined", "unclassified", "tertiary:paved"]
    table = rl.road_stripes(None)
    assert rl.road_generator("residential", table) == ("RG_Road_Asphalt_E_01", 7.0)
    assert rl.road_generator("residential:lined", table) == ("RG_Road_Asphalt_E_01_DashedLine", 7.0)
    assert sh.kind_of("residential:lined") == "minor"


def test_a_road_without_lines_keeps_the_profiles_road():
    table = rl.road_stripes({"tertiary": {"centre": "yellow", "road": "RG_Road_Asphalt_E_01_Narrow",
                                          "road_width_m": 6}})
    assert rl.road_generator("tertiary:paved", table) == ("RG_Road_Asphalt_E_01_Narrow", 6.0)
    assert rl.road_generator("tertiary:dirt:5", table) == ("RG_Road_Forest_01", 5.0)
    prefab, w = rl.road_generator("tertiary:paved:4", table)       # its tagged width goes first
    assert prefab == "RG_Road_Asphalt_E_01_Narrow" and w * rl.ASPHALT_SHARE == pytest.approx(4, abs=0.05)


def test_nobody_answers(tmp_path, capsys):
    # no cache: the class rule and one note
    g = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path))
    assert list(g["highway"]) == ["unclassified"] * 3
    said = capsys.readouterr().out
    assert said.count("road surface:") == 1 and "3 of 3 roads are drawn by their class" in said
    assert not os.path.exists(tmp_path / rs.CACHE_FILE)           # a failure is never kept
    # an old cache serves however old it is
    (tmp_path / rs.CACHE_FILE).write_text(json.dumps(
        {"ways": {str(i): [1, {"surface": "unpaved"}] for i in (10, 11, 12)}}))
    g = rs.resolve(_ids(), _area(), cache_dir=str(tmp_path))
    assert list(g["highway"]) == ["unclassified:dirt:5.5"] * 3
    assert "read before are used" in capsys.readouterr().out
    (tmp_path / rs.CACHE_FILE).write_text("{broken")
    assert list(rs.resolve(_ids(), _area(), cache_dir=str(tmp_path))["highway"]) == ["unclassified"] * 3


def test_tags_file(tmp_path):
    snap = _ids()
    snap["surface"] = ["gravel", None, "asphalt"]
    snap.to_crs("EPSG:4326").to_file(tmp_path / "s.gpkg", layer="roads", driver="GPKG")
    g = rs.resolve(_ids(), _area(), {"tags_file": {"path": str(tmp_path / "s.gpkg"), "layer": "roads"}},
                   cache_dir=str(tmp_path))
    assert list(g["highway"]) == ["unclassified:gravel:5.5", "unclassified", "unclassified"]
    assert list(g["surface_from"]) == ["tags_file", "class", "tags_file"]


# --- roads.layer --------------------------------------------------------------- #
def _layer(tmp_path, rows):
    g = rs.resolve(_roads(rows), _area(), own_tags=True)
    cfg = sh.settings({})
    dem = np.full((SIZE, SIZE), 50.0, "float32")
    shaped = sh.shape_roads(g, _area(), dem, cfg)
    rep = rl.write_roads_layer(shaped.roads, _area(), dem, str(tmp_path / "roads.layer"),
                               ref_csv_path=str(tmp_path / "objects" / "roads_reference.csv"),
                               guardrails=False, shape=cfg)
    heads = [ln for ln in (tmp_path / "roads.layer").read_text().splitlines()
             if ln.startswith("SplineShapeEntity")]
    marks = [ln for ln in (tmp_path / rl.MARKINGS_FILE).read_text().splitlines()
             if ln.startswith("SplineShapeEntity")]
    ref = (tmp_path / "objects" / "roads_reference.csv").read_text().splitlines()
    return rep, heads, marks, ref


def test_a_dirt_road_leaves_highway_one(tmp_path):
    rows = [("primary", [(0, 200), (400, 200)], {"surface": "asphalt"}),
            ("unclassified", [(200, 200), (200, 380)], {"surface": "unpaved"})]
    rep, heads, marks, ref = _layer(tmp_path, rows)
    dirt = next(h for h in heads if "unclassified" in h)
    assert "prefab: RG_Road_Forest_01" in dirt and "| width: 5.5 |" in dirt and "flush: start" in dirt
    # only the highway is painted; its edge line opens for the dirt road on that side
    assert all("of: Road_1 " in m for m in marks)
    assert sum("edge_l" in m for m in marks) + sum("edge_r" in m for m in marks) == 3
    cols = ref[0].split(",")
    row = dict(zip(cols, next(r for r in ref if ",unclassified," in r).split(",")))
    assert (row["surface"], row["width_m"], row["surface_from"]) == ("dirt", "5.5", "source")
    assert rep["surfaces"]["drawn"]["dirt"]["roads"] == 1
    assert rep["surfaces"]["from"] == {"source": {"roads": 2, "km": 0.6}}
    # it ends under the asphalt, off the centre line
    _h, pts = next(v for v in rl._layer_splines(str(tmp_path / "roads.layer")) if "unclassified" in v[0])
    assert 200.2 <= min(z for _x, z in pts) <= 200 + 10 * rl.ASPHALT_SHARE / 2


def test_asphalt_goes_on_as_dirt_without_a_gap(tmp_path):
    r = {"name": "Mill Road"}
    _rep, heads, _m, _ref = _layer(tmp_path, [
        ("unclassified", [(50, 200), (200, 200)], {**r, "surface": "asphalt"}),
        ("unclassified", [(200, 200), (350, 200)], {**r, "surface": "dirt"})])
    assert len(heads) == 2 and all("flush:" in h for h in heads)


def test_the_bed_is_as_wide_as_the_road(tmp_path):
    from biome_brain import exclude
    got = {}
    g = rs.resolve(_roads([("unclassified", [(0, 200), (400, 200)], {"surface": "unpaved"})]), _area(),
                   own_tags=True)
    none = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:32610")
    exclude.build_exclude(_area(), {}, collect=got, features={
        "highway": g, "railway": none, "cutline": none, "water": none, "building": none})
    assert 5 <= got["road_bed"][:, 200].sum() <= 6
