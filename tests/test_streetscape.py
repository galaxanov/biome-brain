"""Town streets (streetscape.py) and the frozen OSM snapshot (osm.snapshot_*):
garden boundaries on the street side of residential lots, street furniture
only downtown, and the profiles without these switches unchanged."""
import json
import os
import sys

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from affine import Affine
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from biome_brain import objects, osm, streetscape                 # noqa: E402
from biome_brain.area import TerrainArea                           # noqa: E402
from biome_brain.profile import load_profile                       # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 400


def _area(size=SIZE):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + size),
                       cell_m=1.0, rows=size, cols=size, nodata=-999999.0)


def _reg(area):
    return {"dem": np.full(area.shape, 12.0, "float32"), "land": np.ones(area.shape, bool)}


class _P:
    def __init__(self, output=None, sources=None):
        self.output = output or {}
        self.sources = sources or {}


# ---------------------------------------------------------------------------
# profiles: only carmel has the switches
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["point-sur-20k", "big-sur", "ca-central-coast"])
def test_other_profiles_have_no_streetscape_and_no_snapshot(name):
    p = load_profile(os.path.join(ROOT, "profiles", f"{name}.yaml"))
    assert streetscape.settings(p) is None
    assert osm.snapshot_setting(p) is None


def test_carmel_profile_turns_both_on():
    path = os.path.join(ROOT, "profiles", "carmel.yaml")
    if not os.path.exists(path):
        pytest.skip("carmel.yaml not in this checkout")
    p = load_profile(path)
    cfg = streetscape.settings(p)
    assert cfg and cfg["median_roads"] == ["Ocean Avenue"] and cfg["commercial_exclude"] == ["5W"]
    snap = p.sources["osm"]["snapshot"]
    assert snap["path"].endswith(".gpkg") and len(snap["bbox"]) == 4


def test_settings_switch():
    assert streetscape.settings(_P()) is None
    assert streetscape.settings(_P({"objects": True})) is None
    assert streetscape.settings(_P({"objects": {"streetscape": {"enabled": False}}})) is None
    s = streetscape.settings(_P({"objects": {"streetscape": True}}))
    assert s["mix"] == streetscape.DEFAULT_MIX and s["lamps"] is True


def test_pick_kind_is_stable_and_follows_the_mix():
    mix = {"stone_wall": 0.5, "hedge": 0.5}
    kinds = [streetscape.pick_kind(f"apn{i}", mix) for i in range(2000)]
    assert kinds == [streetscape.pick_kind(f"apn{i}", mix) for i in range(2000)]
    share = kinds.count("stone_wall") / len(kinds)
    assert 0.45 < share < 0.55
    assert {streetscape.pick_kind(i, {"open": 1.0}) for i in range(50)} == {"open"}


# ---------------------------------------------------------------------------
# the frozen snapshot
# ---------------------------------------------------------------------------
def _snapshot(tmp_path):
    """A two-layer GeoPackage in EPSG:4326 over the test area."""
    area = _area()
    from pyproj import Transformer
    t = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)

    def ll(e, n):
        return t.transform(E0 + e, N0 + n)
    path = str(tmp_path / "snap.gpkg")
    barriers = gpd.GeoDataFrame(
        {"osm_type": ["way", "way", "way"], "osm_id": [1, 2, 3],
         "barrier": ["fence", "wall", "hedge"]},
        geometry=[LineString([ll(50, 50), ll(150, 50)]), LineString([ll(50, 80), ll(150, 80)]),
                  LineString([ll(50, 120), ll(90, 120)])], crs="EPSG:4326")
    trees = gpd.GeoDataFrame(
        {"osm_type": ["node", "node", "node"], "osm_id": [10, 11, 12],
         "natural": ["tree", "tree", None], "highway": [None, None, "street_lamp"],
         "tower_type": [None, None, None]},
        geometry=[Point(ll(200, 200)), Point(ll(5000, 5000)), Point(ll(210, 210))],
        crs="EPSG:4326")
    barriers.to_file(path, layer="barriers", driver="GPKG")
    trees.to_file(path, layer="trees", driver="GPKG")
    return area, path


def test_snapshot_answers_tag_queries(tmp_path):
    area, path = _snapshot(tmp_path)
    b = osm.snapshot_features(path, area, {"barrier": ["fence", "wall"]}, keep_geom="line")
    assert sorted(b["barrier"]) == ["fence", "wall"]
    t = osm.snapshot_features(path, area, {"natural": "tree"})
    assert len(t) == 1                               # the one off the map is clipped
    lamps = osm.snapshot_features(path, area, {"highway": ["street_lamp"]})
    assert len(lamps) == 1
    # a key the snapshot does not hold: it cannot answer
    assert osm.snapshot_features(path, area, {"power": ["line"]}) is None
    # `tower_type` is also offered as `tower:type`
    assert "tower:type" in t.columns


def test_fetch_osm_takes_the_snapshot_without_network(tmp_path, monkeypatch):
    area, path = _snapshot(tmp_path)

    def boom(*a, **k):
        raise AssertionError("Overpass asked")
    monkeypatch.setattr(osm, "fetch_features", boom)
    g = objects._fetch_osm(area, {"barrier": ["fence", "wall"]}, "barriers",
                           keep_geom="line", use_osm=False, snap=path)
    assert len(g) == 2
    # without a snapshot and with use_osm off: no source
    assert objects._fetch_osm(area, {"barrier": ["fence"]}, "barriers", use_osm=False) is None


def test_snapshot_setting_paths_and_bbox(tmp_path):
    area, path = _snapshot(tmp_path)
    assert osm.snapshot_setting(_P(sources={"osm": {"snapshot": path}}), area) == path
    w, s, e, n = area.wgs84_bbox()
    ok = {"osm": {"snapshot": {"path": path, "bbox": [w, s, e, n]}}}
    assert osm.snapshot_setting(_P(sources=ok), area) == path
    far = {"osm": {"snapshot": {"path": path, "bbox": [w + 1, s + 1, e + 1, n + 1]}}}
    assert osm.snapshot_setting(_P(sources=far), area) is None
    gone = {"osm": {"snapshot": str(tmp_path / "missing.gpkg")}}
    assert osm.snapshot_setting(_P(sources=gone), area) is None


def test_overpass_wait_note_prints(capsys, monkeypatch):
    monkeypatch.setattr(osm, "WAIT_NOTE_S", 0.05)
    import time
    with osm._WaitNote("trees", "https://example.invalid/api"):
        time.sleep(0.2)
    out = capsys.readouterr().out
    assert "asking Overpass for 'trees'" in out and "still waiting" in out


# ---------------------------------------------------------------------------
# garden boundaries
# ---------------------------------------------------------------------------
def _street_and_lots():
    """An east-west street at N0+200 (right of way 12 m) and four 15 x 30 m
    lots on its north side, one house in each."""
    road = [(LineString([(E0 + 20, N0 + 200), (E0 + 380, N0 + 200)]), "residential")]
    lots, houses = [], []
    for i in range(4):
        x = E0 + 100 + i * 15
        lots.append(box(x, N0 + 206, x + 15, N0 + 236))
        houses.append(box(x + 3, N0 + 212, x + 12, N0 + 224))
    parcels = gpd.GeoDataFrame({"APN": [f"A{i}" for i in range(4)],
                                "Land_Use_Code": ["1A"] * 4}, geometry=lots, crs=CRS)
    return road, parcels, houses


def test_front_lines_run_along_the_street_side_only():
    road, parcels, houses = _street_and_lots()
    notes = {}
    lines = streetscape.front_lines(parcels, road, buildings=houses,
                                    mix={"stone_wall": 1.0}, key_field="APN", notes=notes)
    assert lines and {k for _l, k in lines} == {"stone_wall"}
    for ln, _k in lines:
        ys = [y for _x, y in ln.coords]
        # on the lot's south edge, INSET_M inside it; never the sides or back
        assert all(abs(y - (N0 + 206 + streetscape.INSET_M)) < 0.05 for y in ys)
    total = sum(ln.length for ln, _k in lines)
    # each 15 m front loses a driveway gap and a gate
    assert 4 * (15 - streetscape.DRIVEWAY_M - streetscape.GATE_M) - 4 < total < 4 * 15
    assert notes["driveways_made"] == 4


def test_front_lines_open_lots_and_mapped_driveways():
    road, parcels, houses = _street_and_lots()
    assert streetscape.front_lines(parcels, road, mix={"open": 1.0}) == []
    drive = [LineString([(E0 + 107, N0 + 190), (E0 + 107, N0 + 215)])]
    notes = {}
    lines = streetscape.front_lines(parcels.iloc[:1], road, driveways=drive,
                                    mix={"picket": 1.0}, key_field="APN", notes=notes)
    assert "driveways_made" not in notes             # the mapped one is used
    assert not any(ln.distance(Point(E0 + 107, N0 + 206.4)) < 1.0 for ln, _k in lines)


def test_front_lines_need_a_street_not_a_neighbour():
    # a lot behind another one (its south edge borders a lot, not the street)
    road, parcels, _h = _street_and_lots()
    back = gpd.GeoDataFrame({"APN": ["B"], "Land_Use_Code": ["1"]},
                            geometry=[box(E0 + 100, N0 + 236, E0 + 115, N0 + 266)], crs=CRS)
    allp = list(parcels.geometry) + list(back.geometry)
    assert streetscape.front_lines(back, road, all_lots=allp, mix={"hedge": 1.0}) == []


# ---------------------------------------------------------------------------
# street furniture
# ---------------------------------------------------------------------------
def _town():
    """Two parallel streets: a downtown one (commercial lots along it, big
    enough to count) and a residential one."""
    named = [(LineString([(E0 + 20, N0 + 100), (E0 + 380, N0 + 100)]), "secondary", "Main", False),
             (LineString([(E0 + 20, N0 + 300), (E0 + 380, N0 + 300)]), "residential", "Elm", False)]
    lots, codes = [], []
    for i in range(12):
        x = E0 + 40 + i * 25
        lots += [box(x, N0 + 107, x + 25, N0 + 160), box(x, N0 + 40, x + 25, N0 + 93)]
        codes += ["5A", "5A"]
        lots += [box(x, N0 + 307, x + 25, N0 + 340)]
        codes += ["1A"]
    parcels = gpd.GeoDataFrame({"Land_Use_Code": codes}, geometry=lots, crs=CRS)
    return named, parcels


def _cfg(**kw):
    s = streetscape.settings(_P({"objects": {"streetscape": True}}))
    s.update(kw)
    return s


def test_lamps_only_downtown():
    named, parcels = _town()
    notes = {}
    pts = streetscape.furniture(_area(), _cfg(), parcels=parcels, named_roads=named,
                                roads_clear=None, buildings=[], notes=notes)
    lamps = [(x, y) for x, y, k, _w in pts if k == "street_lamp"]
    assert lamps and all(abs(y - (N0 + 100)) < 10 for _x, y in lamps)
    assert notes["street_lamps"] == len(lamps)
    # spacing on each side about LAMP_SIDE_STREET_M (Main is not a median road)
    north = sorted(x for x, y in lamps if y > N0 + 100)
    gaps = np.diff(north)
    assert np.all(np.abs(gaps - streetscape.LAMP_SIDE_STREET_M) < 1.0)


def test_no_lamps_when_commercial_is_excluded_or_small():
    named, parcels = _town()
    pts = streetscape.furniture(_area(), _cfg(commercial_exclude=["5A"]), parcels=parcels,
                                named_roads=named, roads_clear=None, buildings=[])
    assert not [p for p in pts if p[2] == "street_lamp"]
    small = parcels[parcels["Land_Use_Code"] == "1A"].copy()
    small = gpd.GeoDataFrame({"Land_Use_Code": ["1A"] * len(small) + ["5A"]},
                             geometry=list(small.geometry) + [box(E0 + 50, N0 + 107, E0 + 70, N0 + 127)],
                             crs=CRS)
    pts = streetscape.furniture(_area(), _cfg(), parcels=small, named_roads=named,
                                roads_clear=None, buildings=[])
    assert not [p for p in pts if p[2] == "street_lamp"]


def test_mapped_lamps_benches_bins_and_parking():
    named, parcels = _town()
    lot = box(E0 + 200, N0 + 200, E0 + 280, N0 + 260)      # 4,800 m2
    notes = {}
    pts = streetscape.furniture(_area(), _cfg(), parcels=None, named_roads=named,
                                roads_clear=None, buildings=[], parking=[lot],
                                benches=[Point(E0 + 50, N0 + 305)],
                                bins=[Point(E0 + 52, N0 + 305)],
                                lamps_mapped=[Point(E0 + 60, N0 + 296)], notes=notes)
    kinds = [k for _x, _y, k, _w in pts]
    assert kinds.count("street_lamp") == 1 and notes["mapped_lamps"] == 1
    assert kinds.count("bench") == 1 and kinds.count("waste_basket") == 1
    assert kinds.count("parking_lamp") >= 2
    assert all(lot.contains(Point(x, y)) for x, y, k, _w in pts if k == "parking_lamp")


def test_median_benches_between_two_carriageways():
    named = [(LineString([(E0 + 20, N0 + 200), (E0 + 380, N0 + 200)]), "secondary", "Ocean Avenue", True),
             (LineString([(E0 + 380, N0 + 212), (E0 + 20, N0 + 212)]), "secondary", "Ocean Avenue", True)]
    notes = {}
    pts = streetscape.furniture(_area(), _cfg(median_roads=["Ocean Avenue"]), parcels=None,
                                named_roads=named, roads_clear=None, buildings=[], notes=notes)
    benches = [(x, y) for x, y, k, _w in pts if k == "bench"]
    assert benches and notes["median_benches"] == len(benches)
    assert all(abs(y - (N0 + 206)) < 0.5 for _x, y in benches)
    xs = sorted(x for x, _y in benches)
    assert np.all(np.diff(xs) >= streetscape.MEDIAN_BENCH_M / 2.0)


def test_beach_benches_on_the_sea_side():
    area = _area()
    ocean = np.zeros(area.shape, bool)
    ocean[:, :150] = True                             # the sea west of E0+150
    named = [(LineString([(E0 + 200, N0 + 20), (E0 + 200, N0 + 380)]), "residential", "Scenic Road", False)]
    pts = streetscape.furniture(area, _cfg(beach_roads=["Scenic Road"]), parcels=None,
                                named_roads=named, roads_clear=None, buildings=[], ocean=ocean)
    benches = [(x, y, w) for x, y, k, w in pts if k == "bench"]
    assert benches and all(x < E0 + 200 for x, _y, _w in benches)
    assert all(abs(w - 270.0) < 1.0 for _x, _y, w in benches)      # facing west, the sea


# ---------------------------------------------------------------------------
# the export and the placement
# ---------------------------------------------------------------------------
def test_export_removes_files_when_off(tmp_path):
    odir = tmp_path / "objects"
    odir.mkdir()
    for name in (streetscape.FILE_GARDEN, streetscape.FILE_STREET):
        (odir / name).write_text("{}")
    assert streetscape.export_streetscape(str(tmp_path), _area(), _P()) is None
    assert not os.listdir(odir)


def test_place_lays_walls_fences_hedges_and_furniture():
    area = _area()
    garden = gpd.GeoDataFrame(
        {"kind": ["stone_wall", "picket", "hedge"]},
        geometry=[LineString([(E0 + 50, N0 + 50), (E0 + 90, N0 + 50)]),
                  LineString([(E0 + 50, N0 + 80), (E0 + 90, N0 + 80)]),
                  LineString([(E0 + 50, N0 + 120), (E0 + 62, N0 + 120)])], crs=CRS)
    street = gpd.GeoDataFrame({"kind": ["street_lamp", "bench"], "yaw": [90.0, 180.0]},
                              geometry=[Point(E0 + 200, N0 + 200), Point(E0 + 210, N0 + 200)],
                              crs=CRS)
    mapping = objects.Mapping(objects.default_mapping())
    notes = {}
    walls, fences, sites = streetscape.place({"garden": garden, "street": street}, area,
                                             _reg(area), mapping, None, notes)
    assert walls and all("StoneWall_02" in r["prefab"] for r in walls)
    assert sum(r.get("length_m", 0) for r in walls) == pytest.approx(40.0, abs=4.1)
    picket = [r for r in fences if "WoodenFence_01" in r["prefab"]]
    hedge = [r for r in fences if "rosa_canina" in r["prefab"]]
    assert picket and len(hedge) == pytest.approx(12 / 1.5, abs=1.5)
    # hedge bushes stand on the line, not at the piece's start
    assert all(abs(r["z"] - 120.0) < 0.01 and 50 <= r["x"] <= 62 for r in hedge)
    assert sorted(r["site"] for r in sites) == ["bench", "street_lamp"]
    assert notes["furniture"] == {"street_lamp": 1, "bench": 1}
    for key in streetscape.MAPPING:                  # every model is a stock one
        for pf in objects._models(streetscape.MAPPING[key]):
            assert pf.startswith("{") and pf.endswith(".et")


def test_mapping_file_gets_the_keys_only_with_streetscape(tmp_path):
    plain = objects.Mapping(objects.default_mapping())
    objects.write_mapping(plain, str(tmp_path / "a.json"))
    a = json.load(open(tmp_path / "a.json"))
    assert not set(streetscape.MAPPING) & set(a)
    town = objects.Mapping(objects.default_mapping())
    town["garden_wall"] = streetscape.MAPPING["garden_wall"]
    objects.write_mapping(town, str(tmp_path / "b.json"))
    b = json.load(open(tmp_path / "b.json"))
    assert "garden_wall" in b


def test_lamp_stands_on_the_sidewalk_in_front_of_the_lot_line():
    from shapely import STRtree
    lots = [box(E0 - 50, N0 + 9, E0 + 50, N0 + 40), box(E0 - 50, N0 - 40, E0 + 50, N0 - 5)]
    tree = STRtree(lots)
    # a wide sidewalk (9 m to the lot, road half width 3.5): near the kerb
    assert streetscape._lamp_offset(E0, N0, 0, 1, 3.5, lots, tree) == pytest.approx(
        9 - streetscape.LAMP_KERB_BACK_M)
    # a narrow one (5 m, half width 3): just in front of the lot line
    assert streetscape._lamp_offset(E0, N0, 0, -1, 3.0, lots, tree) == pytest.approx(
        5 - streetscape.LAMP_LOT_BACK_M)
    # no lot within reach: past the road's edge
    assert streetscape._lamp_offset(E0, N0, 1, 0, 3.0, lots, tree) == pytest.approx(
        3.0 + streetscape.LAMP_OFFSET_M)


def test_lamps_may_stand_on_a_mapped_sidewalk():
    named, parcels = _town()
    walk = [(LineString([(E0 + 20, N0 + 104.8), (E0 + 380, N0 + 104.8)]), "footway"),
            (LineString([(E0 + 20, N0 + 100), (E0 + 380, N0 + 100)]), "secondary")]
    roads = objects._roads_of(walk, _area())
    pts = streetscape.furniture(_area(), _cfg(), parcels=parcels, named_roads=named,
                                roads_clear=roads, buildings=[])
    assert [p for p in pts if p[2] == "street_lamp" and p[1] > N0 + 100]


def test_median_benches_same_with_new_geometry_objects():
    """Which carriageway places a bench must not hang on object addresses
    (id()): fresh copies of the same lines, made in any order, give the same
    benches."""
    import copy

    def named():
        return [(LineString([(E0 + 20, N0 + 200), (E0 + 380, N0 + 200)]), "secondary",
                 "Ocean Avenue", True),
                (LineString([(E0 + 380, N0 + 212), (E0 + 20, N0 + 212)]), "secondary",
                 "Ocean Avenue", True)]
    runs = []
    for k in range(6):
        lines = named()
        if k % 2:          # allocate the second line first: other addresses
            lines = [lines[0]] + [(copy.deepcopy(lines[1][0]),) + lines[1][1:]]
            lines = [(copy.deepcopy(lines[0][0]),) + lines[0][1:], lines[1]]
        pts = streetscape.furniture(_area(), _cfg(median_roads=["Ocean Avenue"]), parcels=None,
                                    named_roads=lines, roads_clear=None, buildings=[], notes={})
        runs.append(sorted((round(x, 3), round(y, 3), k2) for x, y, k2, _w in pts))
    assert runs[0] and all(r == runs[0] for r in runs[1:])
