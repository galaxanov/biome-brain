"""objects.py after review: the mapping file, the budget, poles, sites, roads,
re-picks and the files the Workbench build reads."""

import json
import os
import re

import numpy as np
import pytest

gpd = pytest.importorskip("geopandas")

from shapely.geometry import LineString, Point, box               # noqa: E402

from biome_brain import objects, stockmodels                      # noqa: E402
from biome_brain.objects import (building_instances, line_instances,   # noqa: E402
                                 power_instances, site_instances, walk_pieces)

from test_objects import (E0, N0, _Prof, _area, _bundle, _fake_osm,   # noqa: E402
                          _gdf, _layers, _model, _rect, _reg, _rows)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _roads(*lines):
    return objects._Roads([(LineString(pts), hw) for pts, hw in lines])


# --------------------------------------------------------------------------- #
# the mapping file
# --------------------------------------------------------------------------- #
def test_a_typo_in_the_mapping_stops_the_export_and_keeps_the_file(tmp_path, monkeypatch, capsys):
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    path = b / "objects" / objects.MAPPING_FILE
    text = path.read_text()
    m = json.loads(text)
    m["fence"] = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 5.0}
    broken = json.dumps(m, indent=2).replace('"spacing_m": 5.0', '"spacing_m": 5.0,')
    path.write_text(broken)
    fences = (b / "objects" / "fences.csv").read_text()
    with pytest.raises(objects.MappingError):
        objects.resolve_mapping(str(b / "objects"))
    from biome_brain.cli import main
    capsys.readouterr()
    try:                    # the build lock turns the SystemExit into exit code 1
        rc, msg = main(["objects", str(b)]), capsys.readouterr().err
    except SystemExit as e:
        rc, msg = e.code, str(e.code)
    assert rc not in (0, None)
    assert "cannot be read" in msg and "line" in msg
    # nothing written over the user's file or the CSVs
    assert path.read_text() == broken
    assert (b / "objects" / "fences.csv").read_text() == fences
    with pytest.raises(objects.MappingError):
        objects.export_objects(_reg(area), area, _Prof(), str(b / "objects"), source="osm")
    assert path.read_text() == broken


def test_a_setting_the_profile_drops_goes_back_to_the_default(tmp_path, monkeypatch):
    area = _area(1000)
    _fake_osm(monkeypatch, _layers())
    out = str(tmp_path / "objects")
    custom = {"prefab": "{1111111111111111}Prefabs/Profile/Fence.et", "spacing_m": 5.0}
    rep = objects.export_objects(_reg(area), area,
                                 _Prof({"power_wires": True, "mapping": {"fence": custom}}),
                                 out, source="osm")
    assert rep["counts"]["powerline"] == 0
    assert {p for p, _v in _rows(os.path.join(out, "fences.csv"))} == {custom["prefab"]}
    rep = objects.export_objects(_reg(area), area, _Prof(), out, source="osm")
    assert rep["counts"]["powerline"] == 7 and rep.get("wires", 0) == 0
    assert not (tmp_path / objects.POWER_LAYER).exists()
    m = json.load(open(os.path.join(out, objects.MAPPING_FILE)))
    assert m["fence"] == objects.default_mapping()["fence"]
    assert m["_settings"]["power_wires"] is False
    # a user edit made on top of a profile value stays
    m["wall"] = {"prefab": "{2222222222222222}Prefabs/My/Wall.et", "spacing_m": 3.0}
    json.dump(m, open(os.path.join(out, objects.MAPPING_FILE), "w"))
    objects.export_objects(_reg(area), area, _Prof({"mapping": {"fence": custom}}), out,
                           source="osm")
    objects.export_objects(_reg(area), area, _Prof(), out, source="osm")
    m = json.load(open(os.path.join(out, objects.MAPPING_FILE)))
    assert m["wall"]["prefab"] == "{2222222222222222}Prefabs/My/Wall.et"
    assert m["fence"] == objects.default_mapping()["fence"]


def test_the_mapping_file_has_no_long_line_and_says_what_takes_a_list(tmp_path):
    path = objects.write_mapping(objects.resolve_mapping(str(tmp_path)),
                                 str(tmp_path / objects.MAPPING_FILE))
    lines = open(path, encoding="utf-8").read().splitlines()
    assert max(len(ln) for ln in lines) < 260     # the plugin reads it line by line
    text = " ".join(objects.MAPPING_NOTES.values())
    assert "bush_" in text and "rock_" in text and "one name" in text
    assert "biome-brain objects" in text


def test_the_mapping_used_is_recorded_for_the_build_script(tmp_path, monkeypatch):
    import hashlib
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    o = b / "objects"
    digest = (o / objects.MAPPING_USED_FILE).read_text().strip()
    assert digest == hashlib.sha256((o / objects.MAPPING_FILE).read_bytes()).hexdigest().upper()
    ps1 = open(os.path.join(ROOT, "enfusion", "tools", "Build-EnfusionMap.ps1"),
               encoding="utf-8").read()
    assert objects.MAPPING_USED_FILE in ps1 and "biome-brain objects" in ps1


# --------------------------------------------------------------------------- #
# --no-osm and caps
# --------------------------------------------------------------------------- #
def test_no_osm_keeps_what_the_last_export_read(tmp_path, monkeypatch):
    area = _area(1000)
    _fake_osm(monkeypatch, _layers())
    out = str(tmp_path / "objects")
    first = objects.export_objects(_reg(area), area, _Prof(), out, source="osm")
    calls = []
    _fake_osm(monkeypatch, _layers(), calls)
    again = objects.export_objects(_reg(area), area, _Prof(), out, source="osm", use_osm=False)
    assert calls == []
    for cls in ("fence", "wall", "powerline", "powertower", "sites", "buildings"):
        assert again["counts"][cls] == first["counts"][cls], cls


def test_a_fence_entry_without_max_takes_the_limit_of_the_settings():
    area = _area(1000)
    lines = _gdf([LineString([(E0 + 10, N0 + 10 + 10 * i), (E0 + 25, N0 + 10 + 10 * i)])
                  for i in range(10)])                  # 5 pieces each, 50 in all
    src = {"fence": lines, "wall": lines.iloc[0:0], "buildings": None, "site": None,
           "powerline": None, "powertower": None}
    m = objects.default_mapping()
    m["fence"] = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 3.0}
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        rep = objects.place_objects(src, area, _reg(area), objects.Mapping(m), d)
        assert rep["counts"]["fence"] == 50                  # no limit by default
        m["_settings"]["limits"] = {"fences": 20}
        rep = objects.place_objects(src, area, _reg(area), objects.Mapping(m), d)
        assert 0 < rep["counts"]["fence"] <= 20
        m["fence"]["max"] = "none"                           # the class's own setting wins
        rep = objects.place_objects(src, area, _reg(area), objects.Mapping(m), d)
        assert rep["counts"]["fence"] == 50


def test_site_cap():
    area = _area(1000)
    pts = [Point(E0 + 20 + 15 * (i % 50), N0 + 20 + 15 * (i // 50)) for i in range(120)]
    rows, _s = site_instances(_gdf(pts, kind=["picnic_table"] * 120), area, _reg(area),
                              objects.default_mapping(), cap=50)
    assert len(rows) == 50
    m = objects.default_mapping()
    rows, _s = site_instances(_gdf(pts, kind=["picnic_table"] * 120), area, _reg(area), m)
    assert len(rows) == 120
    m["_settings"]["limits"] = {"sites": 30}
    rows, _s = site_instances(_gdf(pts, kind=["picnic_table"] * 120), area, _reg(area), m)
    assert len(rows) == 30


# --------------------------------------------------------------------------- #
# buildings
# --------------------------------------------------------------------------- #
def test_over_budget_a_town_keeps_houses_with_walls(capsys):
    area = _area(1000)
    polys = [_rect(E0 + 50 + 30 * (i % 30), N0 + 50 + 30 * (i // 30), 14.0, 9.0)
             for i in range(300)]
    fp = _gdf(polys, building=["house"] * 300)
    notes, dropped = {}, {}
    rows = building_instances(fp, area, _reg(area), budget=300 * 30, notes=notes,
                              dropped=dropped)
    info = [stockmodels.BUILDING_MODELS[r["prefab"]] for r in rows]
    assert sum(r["nested"] for r in rows) <= 300 * 30
    assert all(i["house"] for i in info)                    # a house stays a house
    assert not any(i["open"] for i in info)                 # never a roof without walls
    assert notes["plainer"] > 0
    # even when only the plainest of any kind fits, no open shed
    rows = building_instances(fp, area, _reg(area), budget=300 * 5, notes=notes)
    assert not any(stockmodels.BUILDING_MODELS[r["prefab"]]["open"] for r in rows)


def test_the_export_says_when_buildings_got_plainer(tmp_path, monkeypatch, capsys):
    area = _area(1000)
    _fake_osm(monkeypatch, _layers())
    objects.export_objects(_reg(area), area, _Prof({"building_entity_budget": 5}),
                           str(tmp_path / "o"), source="osm")
    out = capsys.readouterr().out
    assert "building_entities limit" in out and "plainer" in out


def test_a_model_takes_most_of_its_outline():
    # a mapping with one fitting model and one far smaller: the small one
    # (under FIT_MIN_FILL of the outline) is never taken
    big, small = _model("Barn_E_02"), _model("Shed_01")
    bi, si = stockmodels.BUILDING_MODELS[big], stockmodels.BUILDING_MODELS[small]
    assert si["long"] * si["short"] < objects.FIT_MIN_FILL * bi["long"] * bi["short"]
    m = objects.default_mapping()
    for _hi, key in objects.SIZE_BUCKETS:
        m[key] = {"prefab": [big, small]}
    area = _area(1000)
    polys = [_rect(E0 + 50 + 60 * i, N0 + 300, bi["long"], bi["short"]) for i in range(12)]
    rows = building_instances(_gdf(polys, building=["barn"] * 12), area, _reg(area), m)
    assert {r["prefab"] for r in rows} == {big}


def test_a_model_that_would_stand_on_the_road_is_fitted_inside_its_outline():
    area = _area(1000)
    house = _rect(E0 + 500, N0 + 500, 10.0, 7.0)
    # a road 1 m off the outline's long side
    road = _roads(([(E0 + 400, N0 + 505.5), (E0 + 600, N0 + 505.5)], "residential"))
    m = objects.default_mapping()
    notes = {}
    free = building_instances(_gdf([house], building=["house"]), area, _reg(area), m)
    fitted = building_instances(_gdf([house], building=["house"]), area, _reg(area), m,
                                roads=road, notes=notes)
    fi = stockmodels.BUILDING_MODELS[fitted[0]["prefab"]]
    assert fi["short"] <= 7.0 + 1e-6 and fi["long"] <= 10.0 + 1e-6
    free_i = stockmodels.BUILDING_MODELS[free[0]["prefab"]]
    if free_i["short"] > 7.0 + 2 * objects.OVERLAP_MAX_M2:
        assert notes.get("refitted") == 1


# --------------------------------------------------------------------------- #
# pieces along a line
# --------------------------------------------------------------------------- #
def _overlaps(got):
    """Largest length two consecutive pieces of one straight run share."""
    worst = 0.0
    for a, b in zip(got, got[1:]):
        if abs(a[2] - b[2]) > 1:
            continue
        end = a[0] + a[3] if abs(a[2] - 90) < 1 else a[1] + a[3]
        start = b[0] if abs(a[2] - 90) < 1 else b[1]
        worst = max(worst, end - start)
    return worst


def test_the_last_piece_is_not_laid_on_the_one_before():
    for total in (6.4, 7.0, 13.0, 25.5, 31.0):
        got = walk_pieces([(0, 0), (total, 0)], [6, 3])
        assert _overlaps(got) <= objects.PIECE_OVERLAP_M + 1e-6, total
        assert min(p[0] for p in got) >= -objects.PIECE_OVERHANG * 3 - 1e-6
        assert max(p[0] + p[3] for p in got) <= total + objects.PIECE_OVERHANG * 3 + 1e-6
    # a gap too wide to close without doubling stays open, half at each end
    got = walk_pieces([(0, 0), (7.5, 0)], [6])
    assert len(got) == 1 and abs(got[0][0] - 0.75) < 1e-6


def test_a_short_zigzag_is_not_rebuilt_from_big_blocks():
    assert walk_pieces([(0, 0), (2.0, 0)], [8, 4]) == []
    got = walk_pieces([(0, 0), (3.6, 0)], [4])            # nearly a piece: one, centred
    assert len(got) == 1 and abs(got[0][0] + 0.2) < 1e-6


def test_fences_open_where_they_cross_a_road():
    area = _area(1000)
    fence = _gdf([LineString([(E0 + 100, N0 + 500), (E0 + 200, N0 + 500)])])
    road = _roads(([(E0 + 150, N0 + 400), (E0 + 150, N0 + 600)], "residential"))
    beside = _roads(([(E0 + 100, N0 + 505), (E0 + 200, N0 + 505)], "residential"))
    entry = objects.default_mapping()["fence"]
    notes = {}
    got = line_instances(fence, area, _reg(area), entry, kind="fence", roads=road, notes=notes)
    from biome_brain.roadlayer import tag_for_highway
    half = float(tag_for_highway("residential")["width"]) / 2.0 + objects.ROAD_GAP_M
    for r in got:
        a, b = r["x"], r["x"] + r["length_m"]
        assert b <= 150 - half + 1e-6 or a >= 150 + half - 1e-6, (a, b)
    assert notes["road_gaps"] == 1
    # a fence along a road is not cut
    plain = line_instances(fence, area, _reg(area), entry, kind="fence")
    along = line_instances(fence, area, _reg(area), entry, kind="fence", roads=beside)
    assert len(along) == len(plain)


# --------------------------------------------------------------------------- #
# power
# --------------------------------------------------------------------------- #
def test_a_line_mapped_as_several_ways_gets_one_pole_per_spot():
    area = _area(1000)
    a = LineString([(E0 + 100, N0 + 500), (E0 + 300, N0 + 500)])
    b = LineString([(E0 + 300, N0 + 500), (E0 + 500, N0 + 500)])
    branch = LineString([(E0 + 300, N0 + 500), (E0 + 300, N0 + 700)])      # a T at the joint
    nodes = _gdf([Point(E0 + 300, N0 + 500)], kind=["pole"])
    for n in (None, nodes):
        rows, loose, _s = power_instances(_gdf([a, b, branch], kind=["line"] * 3), n, area,
                                          _reg(area), objects.default_mapping())
        pts = [(r["x"], r["z"]) for r in rows]
        for i, p in enumerate(pts):
            for q in pts[i + 1:]:
                assert np.hypot(p[0] - q[0], p[1] - q[1]) >= objects.POLE_SAME_M
        assert not loose


def test_the_pole_cap_holds_where_every_pole_is_mapped():
    area = _area(1000)
    lines, nodes = [], []
    for k in range(10):
        y = N0 + 50 + 90 * k
        lines.append(LineString([(E0 + 10, y), (E0 + 990, y)]))
        nodes += [Point(E0 + 10 + 20 * i, y) for i in range(50)]
    nodes += [Point(E0 + 5 + 3 * i, N0 + 995) for i in range(300)]              # on no line
    m = objects.default_mapping()
    notes = {}
    rows, loose, _s = power_instances(_gdf(lines, kind=["line"] * 10),
                                      _gdf(nodes, kind=["pole"] * len(nodes)),
                                      area, _reg(area), m, cap=100, notes=notes)
    assert len(rows) + len(loose) <= 100 and len(loose) > 0 and len(rows) > 0
    assert notes["left_out"] == 800 - len(rows) - len(loose)
    # the power_pole entry's "max" is the default cap
    m["power_pole"]["max"] = 40
    rows, loose, _s = power_instances(_gdf(lines, kind=["line"] * 10),
                                      _gdf(nodes, kind=["pole"] * len(nodes)),
                                      area, _reg(area), m)
    assert len(rows) + len(loose) <= 40


def test_a_filled_in_pole_slides_off_the_road():
    area = _area(1000)
    line = _gdf([LineString([(E0 + 100, N0 + 500), (E0 + 500, N0 + 500)])], kind=["line"])
    road = _roads(([(E0 + 200, N0 + 400), (E0 + 200, N0 + 600)], "primary"))
    notes = {}
    rows, _l, _s = power_instances(line, None, area, _reg(area), objects.default_mapping(),
                                   roads=road, notes=notes)
    for r in rows:
        assert road.clear(r["x"] + E0, r["z"] + N0, objects.POLE_ROAD_GAP_M)
    assert notes["moved_off_road"] == 1


# --------------------------------------------------------------------------- #
# sites
# --------------------------------------------------------------------------- #
def test_water_tanks_in_pairs_are_tanks_not_towers():
    area = _area(1000)
    row = lambda **t: t                                       # noqa: E731
    assert objects._site_kind(row(man_made="water_tower")) == "water_tank"
    assert objects._site_kind(row(man_made="water_tower", height="30")) == "water_tower"
    # two ground tanks 7.8 m across, 8.9 m apart, and the same pair again as points
    a = Point(E0 + 300, N0 + 300).buffer(3.9)
    b = Point(E0 + 308.9, N0 + 300).buffer(3.9)
    pts = [Point(E0 + 500, N0 + 500), Point(E0 + 506.1, N0 + 500)]
    sites = _gdf([a, b] + pts, kind=["water_tank"] * 4)
    rows, _s = site_instances(sites, area, _reg(area), objects.default_mapping())
    assert not any(r["site"] == "water_tower" for r in rows)
    assert sum(r["x"] < 400 for r in rows) == 2               # two outlines: two tanks
    # two points 6.1 m apart: the middle tank is 4.6 m wide, so both fit
    assert sum(r["x"] > 400 for r in rows) == 2
    # two towers 6 m apart are one tower mapped twice (the model is 7.8 m wide)
    towers = _gdf([Point(E0 + 700, N0 + 700), Point(E0 + 706, N0 + 700)],
                  kind=["water_tower"] * 2)
    rows, _s = site_instances(towers, area, _reg(area), objects.default_mapping())
    assert len(rows) == 1


def test_a_tank_point_in_a_building_takes_the_outline_size():
    area = _area(1000)
    hut = box(E0 + 300, N0 + 300, E0 + 306.4, N0 + 306.4)          # 41 m2
    sites = _gdf([Point(E0 + 303, N0 + 303)], kind=["storage_tank"])
    rows, structures = site_instances(sites, area, _reg(area), objects.default_mapping(),
                                      buildings=_gdf([hut]).geometry)
    assert [r["site"] for r in rows] == ["storage_tank"]            # not the 1.4 m one
    assert structures[0].equals(hut)


def test_camp_tables_keep_off_roads_water_and_steep_ground():
    area = _area(1000)
    m = objects.default_mapping()
    road = _roads(([(E0 + 100, N0 + 300), (E0 + 900, N0 + 300)], "service"))
    notes = {}
    # a camp site mapped on the road: moved to the side
    rows, _s = site_instances(_gdf([Point(E0 + 500, N0 + 300)], kind=["camp_site"]), area,
                              _reg(area), m, roads=road, notes=notes)
    assert len(rows) == 1 and road.clear(rows[0]["x"] + E0, rows[0]["z"] + N0,
                                         objects.CAMP_ROAD_GAP_M)
    assert notes["camp_moved"] == 1
    # a camp ground on a stream: no table within CAMP_WATER_GAP_M of it
    stream = LineString([(E0 + 600, N0 + 500), (E0 + 700, N0 + 600)])
    ground = box(E0 + 600, N0 + 500, E0 + 700, N0 + 600)
    rows, _s = site_instances(_gdf([ground], kind=["camp_site"]), area, _reg(area), m,
                              waters=stream)
    assert rows and all(stream.distance(Point(r["x"] + E0, r["z"] + N0))
                        >= objects.CAMP_WATER_GAP_M for r in rows)
    # on a 50 % slope nothing is placed
    ramp = np.tile((np.arange(1000) * 0.5).astype("float32"), (1000, 1))
    notes = {}
    rows, _s = site_instances(_gdf([Point(E0 + 500, N0 + 500)], kind=["camp_site"]), area,
                              _reg(area, ramp), m, notes=notes)
    assert rows == [] and notes["camp_left_out"] == 1


# --------------------------------------------------------------------------- #
# re-picks and the files the build reads
# --------------------------------------------------------------------------- #
def test_a_repick_with_nothing_changed_touches_no_file(tmp_path, monkeypatch):
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    json.dump({"objects": {"counts": {"fence": 1}, "source": "osm", "source_used": "osm"}},
              open(b / "report.json", "w"))
    objects.refresh_bundle_objects(str(b))                  # first re-pick: counts fixed
    files = [p for p in (b / "objects").iterdir()] + [b / "report.json", b / "manifest.json"]
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}
    T = 1_500_000_000 * 10**9
    os.utime(b / "objects" / "fences.csv", ns=(T, T))       # an old time it must keep
    before[b / "objects" / "fences.csv"] = (T, before[b / "objects" / "fences.csv"][1])
    objects.refresh_bundle_objects(str(b))
    for p in files:
        assert (p.stat().st_mtime_ns, p.read_bytes()) == before[p], p.name


def test_an_export_and_a_repick_give_the_same_rows(tmp_path, monkeypatch):
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    o = b / "objects"
    csvs = {p.name: p.read_bytes() for p in o.iterdir() if p.suffix == ".csv"}
    objects.refresh_bundle_objects(str(b))
    for name, data in csvs.items():
        assert (o / name).read_bytes() == data, name


def test_a_repick_updates_the_report_and_the_manifest(tmp_path, monkeypatch):
    area = _area(1000)
    b = _bundle(tmp_path, area, monkeypatch)
    man = json.load(open(b / "manifest.json"))
    man["layers"] = [{"layer": "vegetation", "count": 3},
                     {"layer": "fences", "file": "objects/fences.csv", "count": 1940}]
    json.dump(man, open(b / "manifest.json", "w"))
    json.dump({"handoff": {"vegetation_polygons": 3},
               "objects": {"counts": {"fence": 1940}, "source": "osm", "source_used": "osm"}},
              open(b / "report.json", "w"))
    objects.refresh_bundle_objects(str(b))
    rep = json.load(open(b / "report.json"))
    assert rep["objects"]["counts"]["fence"] == 10 and rep["objects"]["source_used"] == "osm"
    assert "nested_entities" in rep["objects"]
    layers = {r["layer"]: r for r in json.load(open(b / "manifest.json"))["layers"]}
    assert layers["fences"]["count"] == 10 and layers["vegetation"]["count"] == 3
    assert layers["sites"]["count"] == 2


def test_the_plugin_imports_the_new_csvs():
    src = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain",
                            "BB_Features.c"), encoding="utf-8").read()
    files = re.search(r"array<string> files = \{([^}]*)\}", src).group(1)
    assert '"guardrails"' in files and '"sites"' in files


@pytest.mark.parametrize("module", ["pipeline", "bundle_full"])
def test_no_osm_reaches_the_object_export(module):
    src = open(os.path.join(ROOT, "src", "biome_brain", module + ".py"), encoding="utf-8").read()
    call = re.search(r"gather_objects\((.*?)\)\n", src, re.S).group(1)
    assert "use_osm=use_osm" in call
