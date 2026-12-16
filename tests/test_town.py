"""town.py: the building pick of a town profile (output.objects.town, Carmel).
Every other profile keeps the size-bucket pick of objects.building_instances."""

import json
import math
import os

import numpy as np
import pytest

gpd = pytest.importorskip("geopandas")

from shapely.geometry import LineString, Polygon, box                 # noqa: E402

from biome_brain import objects, stockmodels, town                     # noqa: E402
from biome_brain.objects import building_instances                     # noqa: E402

from test_objects import CRS, E0, N0, _area, _gdf, _rect, _reg       # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _town_mapping(**settings):
    m = objects.default_mapping()
    part = {"mapping": {}, "settings": {"town": True, **settings}}
    objects._town_entries(m, part)
    m["_settings"].update(part["settings"])
    return m


def _fill(row):
    return row["rect"].intersection(row["outline"]).area / row["outline"].area


def _houses(n=40, size=(14.0, 10.0)):
    polys = [_rect(E0 + 60 + 40 * (i % 10), N0 + 60 + 40 * (i // 10), *size,
                   bearing=30.0 * (i % 4)) for i in range(n)]
    return _gdf(polys, building=["house"] * n, role=["house"] * n, height_m=[None] * n)


# --------------------------------------------------------------------------- #
# roles
# --------------------------------------------------------------------------- #
def test_roles_from_tags_subtype_and_parcel():
    r = town.role_of
    assert r({"building": "house"}, area_m2=150) == "house"
    assert r({"building": "garage"}, area_m2=40) == "outbuilding"
    assert r({"building": "yes", "shop": "clothes"}, area_m2=150) == "shop"
    assert r({"amenity": "restaurant"}, area_m2=150) == "shop"
    assert r({"building": "retail"}, area_m2=150) == "shop"
    assert r({"amenity": "place_of_worship"}, area_m2=400) == "church"
    assert r({"amenity": "place_of_worship"}, area_m2=40) == "chapel"
    assert r({"tourism": "hotel"}, area_m2=400) == "hotel"
    assert r({"amenity": "fire_station"}, area_m2=400) == "fire"
    assert r({}, area_m2=150, subtype="commercial") == "shop"
    assert r({}, area_m2=150, parcel="5N") == "hotel"
    assert r({}, area_m2=150, parcel="5C") == "shop"
    assert r({}, area_m2=150, parcel="7D") == "church"
    assert r({}, area_m2=150, subtype="residential") == "house"
    assert r({}, area_m2=150) is None                     # nothing tells: the caller decides


def _gpkg(path, layer, gdf):
    gdf.to_file(path, layer=layer, driver="GPKG")
    return {"path": str(path), "layer": layer}


def test_load_buildings_roles_lots_and_downtown(tmp_path):
    area = _area(1000)
    big = _rect(E0 + 200, N0 + 200, 16.0, 10.0, bearing=0.0)        # a house on its lot
    shed = _rect(E0 + 200, N0 + 220, 6.0, 5.0, bearing=0.0)         # ... and its studio
    tiny = _rect(E0 + 400, N0 + 400, 5.0, 4.0, bearing=0.0)         # a lone tiny outline
    shop = _rect(E0 + 600, N0 + 600, 20.0, 12.0, bearing=0.0)       # untagged, downtown
    hotel = _rect(E0 + 640, N0 + 600, 20.0, 12.0, bearing=0.0)      # tagged hotel downtown
    foot = _gdf([big, shed, tiny, shop, hotel], building=["house", "yes", None, "yes", "yes"],
                record_id=[None] * 5, height=[6.0, None, None, 8.0, None])
    tags = _gdf([hotel.buffer(0.5)], osm_type=["way"], osm_id=[1], building=["hotel"],
                tourism=["hotel"])
    parcels = _gdf([box(E0 + 180, N0 + 180, E0 + 230, N0 + 240)], Land_Use_Code=["1A"])
    cfg = {"file": _gpkg(tmp_path / "b.gpkg", "buildings", foot),
           "osm_tags": _gpkg(tmp_path / "o.gpkg", "buildings", tags),
           "parcels": {**_gpkg(tmp_path / "p.gpkg", "parcels", parcels), "field": "Land_Use_Code"},
           "downtown": {"polygon": [[E0 + 550, N0 + 550], [E0 + 700, N0 + 550],
                                    [E0 + 700, N0 + 650], [E0 + 550, N0 + 650]]}}
    g = town.load_buildings(area, cfg)
    assert list(g["role"]) == ["house", "outbuilding", "outbuilding", "shop", "hotel"]
    assert list(g["height_m"])[0] == 6.0 and list(g["height_m"])[3] == 8.0


def test_a_bad_downtown_entry_stops_the_load():
    area = _area(1000)
    with pytest.raises(ValueError):
        town._zones({"polygon": [[0, 0], [1, 1]]}, area)
    with pytest.raises(ValueError):
        town._zones({"polygon": [[0, 0], [10, 0], [10, 10]], "role": "castle"}, area)


# --------------------------------------------------------------------------- #
# the pick
# --------------------------------------------------------------------------- #
def test_every_town_house_gets_a_house_that_fills_its_outline():
    area = _area(1000)
    m = _town_mapping(building_entity_budget="none")
    notes, dropped = {}, {}
    rows = building_instances(_houses(), area, _reg(area), m, notes=notes, dropped=dropped,
                              budget="none")
    assert len(rows) == 40 and not dropped
    for r in rows:
        assert stockmodels.TOWN_MODELS[r["prefab"]]["house"]       # a house, never a barn
    assert np.median([_fill(r) for r in rows if r["part"] == 1]) > 0.7


def test_town_kinds_follow_the_role():
    area = _area(1000)
    polys = [_rect(E0 + 100 + 60 * i, N0 + 300, 18.0, 14.0, bearing=0.0) for i in range(6)]
    roles = ["shop", "shop", "church", "civic", "outbuilding", "house"]
    g = _gdf(polys, building=[None] * 6, role=roles, height_m=[None] * 6)
    rows = building_instances(g, area, _reg(area), _town_mapping(), budget="none")
    first = {r["role"]: stockmodels.TOWN_MODELS[r["prefab"]]["kind"] for r in rows if r["part"] == 1}
    assert first["shop"] in ("shop", "house2")
    assert first["church"] in ("church", "chapel")
    assert first["civic"] in ("civic", "shop", "house2")
    assert first["house"] in ("house", "house2")


def test_no_two_town_models_share_ground_and_none_stands_on_the_road():
    area = _area(1000)
    # outlines 1 m apart in a row, a road along their front
    polys = [_rect(E0 + 100 + 15 * i, N0 + 500, 14.0, 10.0, bearing=0.0) for i in range(20)]
    g = _gdf(polys, building=["house"] * 20, role=["house"] * 20, height_m=[None] * 20)
    road = objects._Roads([(LineString([(E0 + 50, N0 + 488), (E0 + 450, N0 + 488)]),
                            "residential")])
    rows = building_instances(g, area, _reg(area), _town_mapping(), roads=road, budget="none")
    rects = [r["rect"] for r in rows]
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            assert rects[i].intersection(rects[j]).area <= objects.OVERLAP_MAX_M2 + 1e-6
    corridor = road.corridor(box(E0, N0, E0 + 1000, N0 + 1000), vehicles=True)
    for r in rows:
        assert r["rect"].intersection(corridor).area <= \
            r["outline"].intersection(corridor).area + objects.OVERLAP_MAX_M2 + 1e-6


def test_on_a_slope_no_town_model_floats():
    area = _area(1000)
    rows_, cols_ = area.shape
    # 15% slope rising to the north
    dem = (np.arange(rows_, dtype="float32")[::-1, None] * 0.15).repeat(cols_, axis=1)
    notes = {}
    rows = building_instances(_houses(), area, {"dem": dem}, _town_mapping(), notes=notes,
                              budget="none")
    assert rows and all(r["float_m"] <= town.FLOAT_MAX_M for r in rows)
    # the uphill corners are buried no deeper than the pick allows, as a rule
    assert np.median([r["bury_m"] for r in rows]) <= town.BURY_MAX_M


def test_two_narrow_shops_side_by_side_take_one_shop(tmp_path):
    area = _area(1000)
    a = _rect(E0 + 500, N0 + 500, 22.0, 7.0, bearing=0.0)
    b = _rect(E0 + 507.2, N0 + 500, 22.0, 7.0, bearing=0.0)
    g = _gdf([a, b], building=[None, None], role=["shop", "shop"], height_m=[None, None])
    notes = {}
    rows = building_instances(g, area, _reg(area), _town_mapping(), notes=notes, budget="none")
    first = [r for r in rows if r["part"] == 1]
    assert notes.get("merged") == 1 and len(first) == 1
    assert stockmodels.TOWN_MODELS[first[0]["prefab"]]["kind"] in ("shop", "house2")
    # both outlines are marked placed in buildings.geojson
    path = objects.write_objects_geojson(g, rows, str(tmp_path / "buildings.geojson"))
    feats = json.load(open(path))["features"]
    assert [f["properties"]["placed"] for f in feats] == [True, True]
    assert {f["properties"]["role"] for f in feats} == {"shop"}


def test_a_shop_stands_at_its_street_side():
    area = _area(1000)
    lot = _rect(E0 + 500, N0 + 500, 30.0, 20.0, bearing=0.0)        # 30 m deep, 20 m wide
    road = objects._Roads([(LineString([(E0 + 400, N0 + 480), (E0 + 600, N0 + 480)]),
                            "residential")])
    g = _gdf([lot], building=[None], role=["shop"], height_m=[None])
    notes = {}
    rows = building_instances(g, area, _reg(area), _town_mapping(), roads=road, notes=notes,
                              budget="none")
    r = rows[0]
    assert notes.get("front") == 1
    # the model's south edge is on the outline's south (street) side
    assert r["rect"].bounds[1] == pytest.approx(N0 + 485.0, abs=0.3)


def test_no_budget_keeps_every_full_model_and_a_budget_drops_the_smallest():
    area = _area(1000)
    g = _houses()
    full = building_instances(g, area, _reg(area), _town_mapping(), budget="none")
    total = sum(r["nested"] for r in full)
    dropped = {}
    cut = building_instances(g, area, _reg(area), _town_mapping(), budget=total // 2,
                             dropped=dropped)
    assert sum(r["nested"] for r in cut) <= total // 2
    assert dropped["over_budget"] > 0


def test_a_town_has_no_entity_budget_unless_one_is_set():
    assert objects.limit_of(_town_mapping(), "building_entities") is None
    for v in ("none", "None", "off", "unlimited"):
        assert objects.limit_of(_town_mapping(building_entity_budget=v), "building_entities") is None
    assert objects.limit_of(_town_mapping(building_entity_budget=1234), "building_entities") == 1234


def test_town_and_limits_settings_live_side_by_side(tmp_path):
    cfg = {"town": True, "limits": {"building_entities": 700, "sites": 3}}
    m = objects.resolve_mapping(str(tmp_path), cfg)
    objects.write_mapping(m, str(tmp_path / objects.MAPPING_FILE))
    again = objects.resolve_mapping(str(tmp_path))          # a re-pick: no profile at hand
    assert again["_settings"]["town"] is True and "town_house" in again
    assert objects.mapping_limits(again) == {"building_entities": 700, "sites": 3}


def test_no_budget_without_a_town_keeps_the_size_bucket_pick_unthinned():
    area = _area(1000)
    polys = [_rect(E0 + 50 + 30 * (i % 30), N0 + 50 + 30 * (i // 30), 14.0, 9.0)
             for i in range(300)]
    g = _gdf(polys, building=["house"] * 300)
    notes = {}
    rows = building_instances(g, area, _reg(area), budget="none", notes=notes)
    assert len(rows) == 300 and "plainer" not in notes


# --------------------------------------------------------------------------- #
# every other profile is as it was
# --------------------------------------------------------------------------- #
def test_without_town_the_pick_ignores_role_and_height_columns():
    area = _area(1000)
    polys = [_rect(E0 + 60 + 40 * (i % 10), N0 + 60 + 40 * (i // 10), 6 + i % 20, 5 + i % 7,
                   bearing=17.0 * i) for i in range(60)]
    plain = _gdf(polys, building=["house", "yes", None] * 20)
    extra = _gdf(polys, building=["house", "yes", None] * 20, role=["shop"] * 60,
                 height_m=[9.0] * 60)
    a = building_instances(plain, area, _reg(area))
    b = building_instances(extra, area, _reg(area))
    assert [(r["prefab"], r["x"], r["z"], r["yaw"]) for r in a] == \
        [(r["prefab"], r["x"], r["z"], r["yaw"]) for r in b]
    assert all("role" not in r for r in a)


def test_a_profile_without_town_writes_no_town_keys(tmp_path):
    m = objects.resolve_mapping(str(tmp_path), {"building_entity_budget": 60000})
    assert not any(k.startswith("town_") for k in m)
    objects.write_mapping(m, str(tmp_path / objects.MAPPING_FILE))
    data = json.load(open(tmp_path / objects.MAPPING_FILE))
    assert not any(k.startswith("town_") for k in data)
    m = objects.resolve_mapping(str(tmp_path), {"town": True})
    assert m["_settings"]["town"] is True and "town_house" in m


@pytest.mark.parametrize("name", ["point-sur-20k", "big-sur"])
def test_shipped_profiles_other_than_carmel_set_no_town(name):
    from biome_brain.profile import load_profile
    p = load_profile(os.path.join(ROOT, "profiles", f"{name}.yaml"))
    o = p.output.get("objects")
    assert not (isinstance(o, dict) and o.get("town"))
    assert "buildings" not in (p.sources or {})


def test_every_town_model_is_known_and_sized():
    for res, info in stockmodels.TOWN_MODELS.items():
        assert res.startswith("{") and res.endswith(".et")
        assert info["kind"] in stockmodels.TOWN_KINDS
        assert info["long"] >= info["short"] > 0 and info["base"] < 0 < info["top"]
    for kind in stockmodels.TOWN_KINDS:
        assert stockmodels.town_models_of(kind)


# --------------------------------------------------------------------------- #
# large outlines: wing by wing
def _place(polys, role, roads=None, **kw):
    g = _gdf(polys, building=["yes"] * len(polys), role=[role] * len(polys),
             height_m=[None] * len(polys))
    area = _area()
    return building_instances(g, area, _reg(area), _town_mapping(), roads=roads,
                              budget="none", **kw)


def _court(x=E0 + 250, y=N0 + 250, size=70.0, wing=16.0):
    return box(x, y, x + size, y + size).difference(
        box(x + wing, y + wing, x + size - wing, y + size - wing))


def test_an_inn_round_a_court_is_filled_wing_by_wing():
    inn = _court()
    notes = {}
    rows = _place([inn], "hotel", notes=notes)
    assert notes["filled"] == 1 and notes["wings"] == len(rows) >= 5
    assert [r["part"] for r in rows] == list(range(1, len(rows) + 1))
    import shapely
    union = shapely.unary_union([r["rect"] for r in rows])
    assert union.intersection(inn).area > 0.6 * inn.area
    for i, r in enumerate(rows):
        assert r["model_kind"] in ("house", "house2", "hotel")
        assert r["rect"].difference(inn).area <= town.LARGE_SPILL * r["rect"].area + 1.0
        for q in rows[:i]:
            assert r["rect"].intersection(q["rect"]).area <= town.OVERLAP_MAX_M2 + 1e-6


def test_wings_keep_off_roads_and_neighbours():
    inn = _court()
    house = box(E0 + 322, N0 + 250, E0 + 334, N0 + 262)
    roads = objects._Roads([(LineString([(E0 + 200, N0 + 246), (E0 + 400, N0 + 246)]),
                             "residential")])
    rows = _place([inn, house], "hotel", roads=roads)
    corridor = roads.corridor(inn.buffer(25.0), vehicles=True)
    wings = [r for r in rows if r["outline"].equals(inn)]
    assert len(wings) >= 4
    for r in wings:
        assert r["rect"].intersection(corridor).area <= town.OVERLAP_MAX_M2
        assert r["rect"].intersection(house).area <= town.OVERLAP_MAX_M2


def test_a_shop_outline_prefers_shops_and_takes_no_small_cabins():
    mall = box(E0 + 200, N0 + 200, E0 + 290, N0 + 260)
    rows = _place([mall], "shop")
    kinds = [r["model_kind"] for r in rows]
    assert kinds[0] == "shop" and kinds.count("shop") >= len(kinds) / 2
    assert min(r["rect"].area for r in rows) >= 100.0


def test_outlines_one_model_covers_are_left_to_the_usual_pick():
    notes = {}
    rows = _place([box(E0 + 200, N0 + 200, E0 + 226, N0 + 222)], "house", notes=notes)
    assert len(rows) <= 2 and "filled" not in notes
    small = _court(size=20.0, wing=3.0)                    # under LARGE_M2
    notes = {}
    _place([small], "house", notes=notes)
    assert "filled" not in notes


def test_a_hand_placed_building_takes_every_wing_of_its_outline(tmp_path):
    # a small court, its south wing built by hand: the generated north wing,
    # which the hand-placed model does not touch, goes as well
    area, inn = _area(), _court(size=44.0, wing=14.0)
    g = _gdf([inn], building=["hotel"], role=["hotel"], height_m=[None])
    empty = _gdf([], kind=[])
    src = {"buildings": g, **{k: empty for k in ("fence", "wall", "powerline", "powertower",
                                                 "site")}}

    def build(folder, sites):
        out = tmp_path / folder / "objects"
        out.mkdir(parents=True)
        rep = objects.place_objects(src, area, _reg(area), _town_mapping(limits="none"),
                                    str(out), handplaced=sites)
        return rep, [float(line[line.rindex('"') + 1:].split()[2]) + N0
                     for line in open(out / "buildings.csv", encoding="utf-8")]

    rep, north = build("a", {})
    assert rep["counts"]["buildings"] >= 3 and rep["town"]["further_models"] >= 1
    assert max(north) > N0 + 275
    office = next(m for m in stockmodels.town_models_of("shop") if "Office_E_06" in m)
    site = ("prefab,easting,northing,height,yaw,scale,note\n"
            f'"{office}",{E0 + 272},{N0 + 259},ground,0,1,\n')
    rep, north = build("b", {"inn": site})
    assert rep["handplaced"]["rows"] == 1
    assert rep["dropped"]["under_handplaced"] >= 3
    assert north == []
