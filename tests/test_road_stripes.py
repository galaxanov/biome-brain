"""Painted road lines (roadlayer: ROAD_STRIPES, road_markings.layer): the
striped classes, the line splines beside each road, where they stop, the
profile override, and the plugin side that reads them. Offline."""

import json
import math
import os
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from affine import Affine                                   # noqa: E402
from shapely.geometry import LineString, Point              # noqa: E402

from biome_brain import roadlayer                            # noqa: E402
from biome_brain.area import TerrainArea                     # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
E0, N0, SIZE = 600000.0, 4019000.0, 400
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain")


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _write(tmp_path, rows, **kw):
    """rows: [(highway, [(x, z) local metres], extra columns)]; returns
    (report, roads.layer text, {name: (head, [(x, z), ...])} of the lines)."""
    cols = {"highway": [r[0] for r in rows]}
    for key in {k for r in rows for k in (r[2] if len(r) > 2 else {})}:
        cols[key] = [(r[2] if len(r) > 2 else {}).get(key) for r in rows]
    g = gpd.GeoDataFrame(cols, geometry=[LineString([(E0 + x, N0 + z) for x, z in r[1]])
                                         for r in rows], crs="EPSG:32610")
    dem = np.full((SIZE, SIZE), 50.0, "float32")
    rep = roadlayer.write_roads_layer(g, _area(), dem, str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(tmp_path / "objects" / "roads_reference.csv"),
                                      guardrails=False, **kw)
    return rep, (tmp_path / "roads.layer").read_text(), _lines(tmp_path / roadlayer.MARKINGS_FILE)


def _lines(path):
    out = {}
    text = open(path).read()
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text)[1:]:
        head = block.split("\n", 1)[0]
        o = [float(v) for v in re.search(r"coords ([-\d. ]+)", block).group(1).split()]
        pts = [(o[0] + float(a), o[2] + float(c)) for a, _b, c in
               (ln.split()[1:4] for ln in block.splitlines() if ln.strip().startswith("Position "))]
        out[head.split()[1]] = (head, pts)
    return out


def _kind(lines, kind):
    return {n: v for n, v in lines.items() if re.search(rf"_{kind}\d+$", n)}


STRAIGHT = [(0.0, 200.0), (250.0, 200.0)]          # west -> east, from the map edge


def test_the_stripe_table_and_its_profile_override():
    t = roadlayer.road_stripes(None)
    assert t["primary"]["centre"] == "double_yellow" and t["primary"]["edges"] == "white"
    assert t["primary"]["road"] == "RG_Road_Asphalt_E_01" and t["primary"]["road_width_m"] == 10
    assert "residential" not in t                     # bare RG_Road_Asphalt_E_01
    t = roadlayer.road_stripes({"primary": False, "tertiary": {"edges": "white"},
                                "unclassified": {"centre": "yellow"}})
    assert "primary" not in t and t["tertiary"] == {"centre": "yellow", "edges": "white"}
    assert t["unclassified"] == {"centre": "yellow", "edges": "none"}
    assert roadlayer.road_stripes(False) == {} and roadlayer.road_stripes("none") == {}
    for bad in ({"primary": {"centre": "purple"}}, {"primary": {"edges": "yellow"}},
                {"primary": {"colour": "x"}}, {"primary": {"road": "RG_Nope"}},
                {"primary": {"road_width_m": 100}}, {"primary": "yes"}, ["primary"]):
        with pytest.raises(ValueError):
            roadlayer.road_stripes(bad)


def test_a_bad_road_stripes_setting_stops_the_profile_load(tmp_path):
    from biome_brain.profile import ProfileError, load_profile
    src = open(os.path.join(ROOT, "profiles", "ca-central-coast.yaml"), encoding="utf-8").read()
    p = tmp_path / "p.yaml"
    p.write_text(src.replace("\noutput:", "\noutput:\n  road_stripes: {primary: {centre: dotted}}", 1),
                 encoding="utf-8")
    assert "road_stripes" in p.read_text(encoding="utf-8")
    with pytest.raises(ProfileError, match="road_stripes"):
        load_profile(str(p))


def test_highway_one_is_wider_e01_with_a_double_yellow_and_white_edges(tmp_path):
    rep, text, lines = _write(tmp_path, [("primary", STRAIGHT)])
    head = text.split("SplineShapeEntity Road_1 ", 1)[1].split("\n", 1)[0]
    # `width:` before `fq:` (the plugin reads the prefab to the line's end)
    assert "| prefab: RG_Road_Asphalt_E_01 | width: 10 | fq: {02AF8C5A31EC3A53}" in head
    assert sorted(re.sub(r"\d+$", "", n.split("_", 2)[2]) for n in lines) == \
        ["centre_l", "centre_r", "edge_l", "edge_r"]
    assert rep["markings"] == {"roads": 1, "lines": 4, "length_m": pytest.approx(4 * 248, abs=1)}
    off = {}
    for name, (h, pts) in lines.items():
        assert name.startswith("Road_1_")                   # BB_Road_ in the world: the remover's prefix
        z = {round(p[1] - 200.0, 3) for p in pts}
        assert len(z) == 1
        off[name.split("_", 2)[2][:-1]] = (z.pop(), h)
        # whole length: from the map edge to the road's dead end, 2 m short
        assert pts[0][0] == pytest.approx(0) and pts[-1][0] == pytest.approx(248)
    assert off["centre_l"][0] == pytest.approx(0.12) and off["centre_r"][0] == pytest.approx(-0.12)
    assert off["edge_l"][0] == pytest.approx(3.675) and off["edge_r"][0] == pytest.approx(-3.675)
    assert "paint: yellow | prefab: RG_Runway_Line50_01_Yellow | width: 0.12 | " \
           "fq: {C7A5A7BD517534DA}PrefabLibrary/DefaultLibrary/Generators/Decals/Runway/" \
           "RG_Runway_Line50_01_Yellow.et" in off["centre_l"][1]
    assert "paint: white | prefab: RG_Runway_Line50_01 | width: 0.15 | " \
           "fq: {84A7EE8056C08185}" in off["edge_r"][1]
    # the edge lines lie on the asphalt one sees (10 m generator, 0.885 of it)
    assert 3.675 + 0.075 < 10 * roadlayer.ASPHALT_SHARE / 2 - 0.29
    ref = (tmp_path / "objects" / "roads_reference.csv").read_text().splitlines()
    assert ref[0].endswith(",generator_width_m,markings,bridge")
    assert ref[1].endswith(",10,centre_l+centre_r+edge_l+edge_r,0")


def test_line_splines_keep_the_spline_spacing_rule_on_curves(tmp_path):
    # a 60 m radius bend (rounded corners and simplification make it a polyline)
    arc = [(200 + 60 * math.cos(a), 120 + 60 * math.sin(a))
           for a in np.linspace(-math.pi / 2, math.pi / 2, 40)]
    _rep, _text, lines = _write(tmp_path, [("primary", arc)])
    road = None
    for name, (_h, pts) in lines.items():
        p = np.array(pts)
        seg = np.hypot(*np.diff(p, axis=0).T)
        assert seg.min() >= roadlayer.SPLINE_SEG_MIN_M - 1e-3
        assert seg.max() <= roadlayer.SPLINE_SEG_MAX_M + 1e-3
        r = np.hypot(p[:, 0] - 200, p[:, 1] - 120)
        want = {"edge_l": 60 - 3.675, "edge_r": 60 + 3.675,
                "centre_l": 60 - 0.12, "centre_r": 60 + 0.12}[name.split("_", 2)[2][:-1]]
        # each point on its offset from the road (the road itself a polyline in the arc)
        assert np.abs(r - want).max() < 0.4, name
        road = road or name
    assert road


def test_lines_open_at_junctions_and_run_on_into_the_next_way(tmp_path):
    rows = [("primary", [(0.0, 200.0), (250.0, 200.0)]),
            ("residential", [(150.0, 200.0), (150.0, 300.0)]),       # joins from the north (left)
            ("tertiary", [(220.0, 100.0), (220.0, 300.0)]),          # crosses
            ("primary", [(250.0, 200.0), (330.0, 260.0), (340.0, 330.0)]),   # the next way
            ("path", [(100.0, 150.0), (100.0, 250.0)])]              # a foot path: no gap
    _rep, _t, lines = _write(tmp_path, rows)

    def runs(kind, road="Road_1"):
        return sorted((round(p[0][0], 1), round(p[-1][0], 1))
                      for n, (_h, p) in _kind(lines, kind).items() if n.startswith(road + "_"))
    # the side road opens the north edge line only, by the asphalt the game
    # draws (7 m RoadWidth: 3.1 m half) + 2 m each side
    assert runs("edge_l") == [(0, 144.9), (155.1, 214.9), (225.1, pytest.approx(248.8, abs=0.1))]
    assert runs("edge_r")[0] == (0, 214.9)
    # the crossing road (3.1 m + 2 m) opens every line; the centre runs past the side road
    assert runs("centre_l") == [(0, 214.9), (225.1, 250.0)]
    # the tertiary's own centre line opens across the primary (4.4 m + 2 m)
    tert = sorted((round(p[0][1]), round(p[-1][1])) for n, (_h, p) in _kind(lines, "centre").items())
    assert tert == [(102, 194), (206, 298)]                   # dead ends: 2 m short
    # the next way's lines start where this way's end, mitred at the bend
    for kind in ("edge_l", "edge_r", "centre_l", "centre_r"):
        a = [p for n, (_h, p) in _kind(lines, kind).items() if n.startswith("Road_1_")]
        b = [p for n, (_h, p) in _kind(lines, kind).items() if n.startswith("Road_4_")]
        end = max(a, key=lambda p: p[-1][0])[-1]
        assert Point(end).distance(Point(b[0][0])) < 1e-3, kind
        # and the next way's dead end stops 2 m short (beside the road's end)
        assert 1.9 < Point(b[0][-1]).distance(Point(340, 330)) < 4.3


def test_one_way_carriageways_get_no_centre_line_and_a_yellow_left_edge(tmp_path):
    _rep, _t, lines = _write(tmp_path, [("primary", STRAIGHT, {"oneway": "yes"})])
    assert not _kind(lines, "centre_l") and not _kind(lines, "centre")
    (h, _p), = _kind(lines, "edge_l").values()
    assert "paint: yellow" in h
    _rep, _t, lines = _write(tmp_path, [("primary", STRAIGHT, {"oneway": "B"})])   # Geofabrik: both ways
    assert _kind(lines, "centre_l")


def test_stripes_off_writes_an_empty_markings_file_and_the_old_road(tmp_path):
    (tmp_path / roadlayer.MARKINGS_FILE).write_text("SplineShapeEntity Road_9_edge_l1 {}\n")
    rep, text, lines = _write(tmp_path, [("primary", STRAIGHT)], stripes=False)
    assert lines == {} and rep["markings"]["lines"] == 0
    assert "| prefab: RG_Road_Asphalt_E_02 | fq:" in text and "width:" not in text
    # secondary and tertiary: centre lines only, on their own generator
    rep, text, lines = _write(tmp_path, [("secondary", STRAIGHT), ("tertiary", [(0, 100), (250, 100)])])
    assert {n.split("_", 2)[2][:-1] for n in lines} == {"centre_l", "centre_r", "centre"}
    # drawn narrower than the stock 12 m (roadlayer.ROAD_WIDTH_M)
    assert "prefab: RG_Road_Asphalt_E_01 | width: 8 | fq:" in text
    assert "prefab: RG_Road_Asphalt_E_01 | width: 7 | fq:" in text


def test_road_markings_is_cleared_with_the_old_layers(tmp_path):
    from biome_brain.enfusion import remove_old_layers
    (tmp_path / roadlayer.MARKINGS_FILE).write_text("x")
    remove_old_layers(str(tmp_path))
    assert not (tmp_path / roadlayer.MARKINGS_FILE).exists()


def test_readers_of_roads_layer_still_see_only_roads(tmp_path):
    _write(tmp_path, [("primary", STRAIGHT)])
    heads = [h for h, _p in roadlayer._layer_splines(str(tmp_path / "roads.layer"))]
    assert len(heads) == 1 and heads[0].startswith("SplineShapeEntity Road_1 ")
    # the corridor is the class width (8 m), as before the stripes
    c = roadlayer.road_corridors(str(tmp_path / "roads.layer"), margin_m=0.0)
    assert c.area == pytest.approx(250 * 8 + math.pi * 16, rel=0.002)   # with its round caps


def test_a_rebuild_writes_the_same_files(tmp_path):
    rows = [("primary", [(0.0, 200.0), (130.0, 215.0), (250.0, 200.0)]),
            ("residential", [(150.0, 212.0), (150.0, 300.0)])]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _write(tmp_path / "a", rows)
    _write(tmp_path / "b", rows)
    for name in ("roads.layer", roadlayer.MARKINGS_FILE, "objects/roads_reference.csv"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_every_generator_named_is_a_stock_resource():
    stock = json.load(open(os.path.join(HERE, "stock_resources.json"), encoding="utf-8"))
    for name in roadlayer.PREFAB_GUIDS:
        fq = roadlayer.fully_qualified_road_prefab(name)
        guid, path = fq[1:17], fq[18:]
        if "/BiomeBrain/" in path:             # our own: the addon's .meta holds the GUID
            meta = os.path.join(HERE, "..", "enfusion", "addon", path + ".meta")
            assert f'Name "{{{guid}}}{path}"' in open(meta, encoding="utf-8").read(), name
            continue
        assert stock.get(path) == guid, name
    for name in roadlayer.LINE_PAINT.values():
        fq = roadlayer.fully_qualified_line_prefab(name)
        assert stock.get(fq[18:]) == fq[1:17], name
    for spec in roadlayer.ROAD_STRIPES.values():
        assert spec.get("road") is None or spec["road"] in roadlayer.KNOWN_ROAD_PREFABS


def test_the_plugin_imports_the_lines_with_their_width():
    src = open(os.path.join(PLUGIN, "BB_Features.c"), encoding="utf-8").read()
    plugin = open(os.path.join(PLUGIN, "BB_ImportBundlePlugin.c"), encoding="utf-8").read()
    # the lines after the roads (whose import deletes the old lines: BB_Road_*)
    i = plugin.index('features.ImportRoads(dir + "/roads.layer", layerId);')
    j = plugin.index('features.ImportRoadMarkings(dir + "/road_markings.layer", layerId);')
    assert i < j
    body = src[src.index("bool ImportRoadMarkings("):src.index("protected void ReadRoadSplines(")]
    assert "DeleteByPrefix" not in body
    # width: only before fq: (fq runs to the line's end), and RoadWidth on the generator
    assert 'int wi = t.IndexOf("width: ");' in src and "wi < fq" in src
    assert 'SetVariableValue(gen, null, "RoadWidth", w)' in src
    assert src.count("CreateRoad(name, prefab, width, origin, pts, layerId, generators, flush)") == 2


def test_a_crossing_road_split_at_the_highway_opens_the_centre_too(tmp_path):
    rows = [("primary", STRAIGHT),
            ("service", [(120.0, 200.0), (120.0, 260.0)]),      # north half of the crossing
            ("service", [(120.0, 200.0), (121.0, 140.0)]),      # south half, its own way
            ("service", [(60.0, 200.0), (60.0, 260.0)])]        # a lone side road
    _rep, _t, lines = _write(tmp_path, rows)
    cl = sorted((round(p[0][0]), round(p[-1][0])) for _h, p in _kind(lines, "centre_l").values())
    # 1.75 m + 2 m each side of x = 120; the lone side road leaves the centre alone
    assert cl == [(0, 116), (124, 248)]
    el = sorted((round(p[0][0]), round(p[-1][0])) for _h, p in _kind(lines, "edge_l").values())
    assert el == [(0, 56), (64, 116), (124, 248)]


def test_a_side_road_at_the_node_where_the_highway_is_split_is_a_junction(tmp_path):
    # OSM splits Highway 1 at junction nodes: the tertiary teeing in at the
    # split is a junction, the next primary way (straight on) the same road
    rows = [("primary", [(0.0, 200.0), (200.0, 200.0)]),
            ("primary", [(200.0, 200.0), (400.0, 200.0)]),
            ("tertiary", [(200.0, 50.0), (200.0, 200.0)])]
    _rep, _t, lines = _write(tmp_path, rows)
    half = roadlayer.drawn_half_width("tertiary") + roadlayer.JUNCTION_MARGIN_M
    er = sorted((round(p[0][0], 1), round(p[-1][0], 1)) for _h, p in _kind(lines, "edge_r").values())
    assert er == [(0.0, round(200 - half, 1)), (round(200 + half, 1), 400.0)]
    # the north edge and the centre run through, the two ways' lines meet
    el = sorted((round(p[0][0], 1), round(p[-1][0], 1)) for _h, p in _kind(lines, "edge_l").values())
    assert el == [(0.0, 200.0), (200.0, 400.0)]
    # the tertiary's centre line stops short of the highway's asphalt
    (_h, p), = _kind(lines, "centre").values()
    assert max(p[0][1], p[-1][1]) < 200 - roadlayer.drawn_half_width("primary")


def test_a_slanting_side_road_opens_the_edge_where_it_crosses_it(tmp_path):
    # residential leaving at 30 degrees to the north-west: it crosses the
    # north edge line (3.68 m out) 6.4 m west of the junction point
    import math as m
    a = m.radians(30)
    rows = [("primary", STRAIGHT),
            ("residential", [(150.0, 200.0), (150.0 - 60 * m.cos(a), 200.0 + 60 * m.sin(a))])]
    _rep, _t, lines = _write(tmp_path, rows)
    el = sorted((p[0][0], p[-1][0]) for _h, p in _kind(lines, "edge_l").values())
    (_h, pl), = [v for v in _kind(lines, "edge_l").values()][:1]
    off = abs(pl[0][1] - 200.0)
    cross = 150.0 - off / m.tan(a)
    reach = (roadlayer.drawn_half_width("residential") + roadlayer.JUNCTION_MARGIN_M) / 0.5
    assert el[0][1] == pytest.approx(cross - reach, abs=0.2)
    assert el[1][0] == pytest.approx(cross + reach, abs=0.2)
    # no line comes within the side road's asphalt of its centreline
    side = LineString(rows[1][1])
    for _h, p in _kind(lines, "edge_l").values():
        assert LineString(p).distance(side) > roadlayer.drawn_half_width("residential")


def test_a_reversed_one_way_has_its_yellow_edge_on_the_right_of_the_spline(tmp_path):
    for v, yellow in (("-1", "edge_r"), ("T", "edge_r"), ("yes", "edge_l"), ("F", "edge_l")):
        _rep, _t, lines = _write(tmp_path, [("primary", STRAIGHT, {"oneway": v})])
        heads = {k: h for k in ("edge_l", "edge_r") for h, _p in _kind(lines, k).values()}
        assert "paint: yellow" in heads[yellow], v
        other = "edge_l" if yellow == "edge_r" else "edge_r"
        assert "paint: white" in heads[other], v


def test_a_road_on_a_bridge_over_the_highway_opens_no_line(tmp_path):
    rows = [("primary", STRAIGHT),
            ("tertiary", [(120.0, 100.0), (120.0, 300.0)], {"bridge": "T"})]
    _rep, _t, lines = _write(tmp_path, rows)
    for kind in ("edge_l", "edge_r", "centre_l", "centre_r"):
        assert len(_kind(lines, kind)) == 1, kind
    rows[1] = ("tertiary", [(120.0, 100.0), (120.0, 300.0)], {"layer": "-1"})
    _rep, _t, lines = _write(tmp_path, rows)
    assert len(_kind(lines, "edge_l")) == 1


def test_road_stripes_overrides_are_checked(tmp_path):
    for bad in ({"primay": {"centre": "yellow"}},                    # a typo
                {"primary": {"road": "RG_Road_Dirt_01"}}):           # lines on dirt
        with pytest.raises(ValueError):
            roadlayer.road_stripes(bad)
    t = roadlayer.road_stripes({"primary": {"edges": False}})
    assert t["primary"]["edges"] == "none"
    with pytest.raises(ValueError):           # YAML "no" is False; the string "no" is not a word
        roadlayer.road_stripes({"primary": {"centre": "no"}})


def test_side_roads_are_drawn_narrower_than_highway_one():
    hw1 = roadlayer.drawn_half_width("primary")
    for hw in ("secondary", "tertiary", "residential", "unclassified"):
        assert roadlayer.drawn_half_width(hw) < hw1, hw
        assert roadlayer.drawn_half_width(hw) >= roadlayer.tag_for_highway(hw)["width"] / 2


def test_a_dashed_side_road_stops_at_the_highways_asphalt_edge(tmp_path):
    # E_01_DashedLine carries its own white lines: run on to the highway's
    # centreline they were painted across its lane
    rows = [("primary", STRAIGHT),
            ("residential:lined", [(150.0, 200.0), (150.0, 300.0)]),      # square on
            ("unclassified:lined", [(60.0, 200.0), (60.0 - 60.0, 260.0)]), # 45 degrees
            ("tertiary", [(220.0, 200.0), (220.0, 120.0)])]                # plain E_01: runs on
    _rep, text, _lines = _write(tmp_path, rows)
    roads = {h.split()[1]: p for h, p in roadlayer._layer_splines(str(tmp_path / "roads.layer"))}
    edge = roadlayer.drawn_half_width("primary") - roadlayer.SIDE_END_OVERLAP_M
    res = roads["Road_2"]
    assert min(z for _x, z in res) == pytest.approx(200 + edge, abs=0.05)
    unc = roads["Road_3"]
    near = min(unc, key=lambda p: p[1])
    assert near[1] - 200 == pytest.approx(edge, abs=0.3)        # the edge, along a 45 degree road
    assert max(z for _x, z in roads["Road_4"]) == pytest.approx(200.0, abs=0.05)


def test_a_road_that_goes_on_or_ends_on_asphalt_has_no_faded_end(tmp_path):
    """Two ways of Highway 1 that meet, and a paved lane on it, left strips of
    dirt across the road: the stock asphalt fades out over its last 4 m."""
    _rep, text, _l = _write(tmp_path, [
        ("primary", [(50, 200), (200, 200)]), ("primary", [(200, 200), (350, 205)]),
        ("residential", [(120, 200), (120, 300)]), ("track", [(280, 203), (280, 300)])])
    flush = {}
    for head, body in re.findall(r"(?m)^SplineShapeEntity \S+ .*?// ([^\n]*)\n(.*?)^}", text, re.S):
        x = float(re.search(r"coords ([-\d.]+)", body).group(1))
        m = re.search(r"\| flush: (\S+) \|", head)
        flush[head.split()[0], round(x, -1)] = m and m.group(1)
    assert flush["primary", 50.0] == "end" and flush["primary", 200.0] == "start"
    assert flush["residential", 120.0] == "start" and flush["track", 280.0] is None


def test_the_parts_of_a_long_road_run_into_each_other():
    part = lambda a, b: {"pts": [{"x": float(x), "y": 0.0, "z": 0.0} for x in range(a, b, 5)],   # noqa: E731
                         "deck": False, "prefab": "RG_TrailGravel_01", "paved": False,
                         "half": 1.5, "flush": [False, False]}
    d = [part(0, 101), part(100, 201)]
    roadlayer.flush_ends(d)
    assert [x["flush"] for x in d] == [[False, True], [True, False]]


def test_a_slanting_side_road_keeps_no_fade_at_the_highway(tmp_path):
    _rep, text, _l = _write(tmp_path, [("primary", [(50, 200), (350, 200)]),
                                       ("residential", [(150, 200), (250, 300)])])
    head = [ln for ln in text.splitlines() if "// residential" in ln]
    assert len(head) == 1 and "| flush: start |" in head[0]
