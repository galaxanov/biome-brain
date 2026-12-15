"""Town ground, trees and garden shrubs (profile output.town_green, towngreen.py).

Only a profile that sets output.town_green (Carmel) is touched: every shipped
profile without it, Point Sur's among them, builds as before. Offline and
synthetic: the 400 m bundle of test_scattered_trees with a town drawn in it.
"""

from __future__ import annotations

import glob
import json
import os
from types import SimpleNamespace as B

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
pytest.importorskip("PIL")
pytest.importorskip("scipy")
from rasterio.transform import from_origin                 # noqa: E402
from shapely.geometry import Point, box                    # noqa: E402

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import towngreen as TG                    # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import ProfileError, load_profile  # noqa: E402

import test_scattered_trees as ST                          # noqa: E402

HERE = os.path.dirname(__file__)
PROFILES = os.path.join(HERE, "..", "profiles")


# -- settings ------------------------------------------------------------------

def test_town_green_is_off_unless_a_profile_sets_it():
    assert TG.town_settings({}) is None
    assert TG.town_settings({"town_green": {"enabled": False}}) is None
    s = TG.town_settings({"town_green": True})
    assert s["trees"] == "all" and s["ground"] and s["bushes"] and s["paved"] is None
    for bad in ({"reach_m": 0}, {"trees": "some"}, {"bushes": "yes"}, {"paved": 3},
                {"canopy_fill_m": -1}, {"tree_species": "oak"}, {"colour": 1}):
        with pytest.raises(ValueError):
            TG.town_settings({"town_green": bad})


def test_no_shipped_profile_but_carmel_has_a_town(tmp_path):
    names = []
    for path in sorted(glob.glob(os.path.join(PROFILES, "*.yaml"))):
        p = load_profile(path)
        if TG.town_settings(p.output) is not None:
            names.append(p.name)
    assert set(names) <= {"carmel"}
    for name in ("point-sur-20k", "big-sur"):
        assert TG.town_settings(load_profile(os.path.join(PROFILES, f"{name}.yaml")).output) is None


def test_a_bad_town_green_stops_the_profile_load(tmp_path):
    src = open(os.path.join(PROFILES, "big-sur.yaml"), encoding="utf-8").read()
    p = tmp_path / "t.yaml"
    p.write_text(src + "\n  town_green: {trees: some}\n", encoding="utf-8")
    with pytest.raises(ProfileError, match="town_green"):
        load_profile(str(p))


def test_forest_inputs_without_a_town_are_written_as_before(tmp_path):
    # Point Sur and every profile without output.town_green: the same file
    E._record_forest_inputs(str(tmp_path), None, 1.5, 2.0, 0.5)
    assert json.load(open(tmp_path / E.FOREST_INPUTS)) == {
        "canopy": None, "land_km2": 1.5, "scattered": 2.0, "sea_level_m": 0.5, "limits": {}}


# -- the town and its ground ----------------------------------------------------

def _area(cell=2.0, n=100):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, n * cell, cell, cell), cell_m=cell, rows=n, cols=n)


def test_the_town_is_the_land_near_buildings_with_its_gaps_closed():
    n = 100
    b = np.zeros((n, n), bool)
    b[20:23, 20:23] = True
    b[20:23, 45:48] = True                     # 44 m apart: the gap between is town
    b[80:82, 80:82] = True
    land = np.ones((n, n), bool)
    land[:, 95:] = False
    t = TG.town_mask(b, land, 2.0, 20.0)
    assert t[21, 21] and t[21, 34] and t[21, 46]
    assert t[21, 31:40].all()                  # between the two houses
    assert not t[50, 50]                       # far from every house
    assert t[81, 92] and not t[81, 96:].any()  # never the sea
    assert not TG.town_mask(np.zeros((n, n), bool), land, 2.0).any()


def test_town_ground_gives_each_town_cell_one_surface():
    n = 50
    town = np.zeros((n, n), bool)
    town[5:45, 5:45] = True
    bld = np.zeros((n, n), bool); bld[10:15, 10:15] = True
    chm = np.zeros((n, n), "float32"); chm[20:30, 20:30] = 12.0       # a crown
    chm[35:40, 10:15] = 1.5                                            # a garden shrub
    ndvi = np.full((n, n), 0.05, "float32")                            # bare soil
    ndvi[20:40, 30:45] = 0.4                                           # a lawn
    ndvi[35:40, 10:15] = 0.3
    paved = np.zeros((n, n), bool); paved[5:10, 30:45] = True; paved[20:25, 35:40] = True
    g = TG.town_ground(town, buildings=bld, chm=chm, ndvi=ndvi, paved=paved)
    total = sum(v.astype(int) for v in g.values())
    assert (total[town] == 1).all() and (total[~town] == 0).all()
    assert g["dirt"][10:15, 10:15].all()                               # under the house
    assert g["pine_floor"][20:30, 20:30].all()                         # under the crown
    assert g["grass"][30:40, 30:45].all() and g["grass"][35:40, 10:15].all()
    assert g["asphalt"][5:10, 30:45].all()                             # the parking lot
    assert g["grass"][20:25, 35:40].all()                              # a lawn in it stays
    assert g["dirt"][40:45, 20:30].all()                               # bare ground
    # with the satellite map: pale bare ground is a driveway (gravel), and bare
    # yard within TOWN_LITTER_M of a crown is under the trees (litter)
    bright = np.full((n, n), 120.0, "float32"); bright[40:45, 35:45] = 220.0
    g = TG.town_ground(town, buildings=bld, chm=chm, ndvi=ndvi, paved=paved, bright=bright)
    total = sum(v.astype(int) for v in g.values())
    assert (total[town] == 1).all()
    assert g["gravel"][41:44, 36:44].all() and not g["gravel"][20:30, 20:30].any()
    assert g["pine_floor"][30:32, 20:30].all()                         # 2-4 m from the crown
    assert g["dirt"][40:45, 20:30].all()                               # 20 m away: soil


_BIOMES = [B(code=1, key="closed_cone_pine_cypress", kind="forest"),
           B(code=3, key="annual_grassland", kind="grass")]


def test_the_town_leaves_the_golden_grass_and_forest_floor_but_the_beach_stays():
    n = 100
    bid = np.full((n, n), 3, np.uint8); bid[:, 50:] = 1
    bid[:, :8] = 0
    dc = np.tile(np.arange(n, dtype="float32") * 2.0, (n, 1))          # the sea to the west
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "dist_coast_m": dc, "elev": np.full((n, n), 5.0, "float32")}
    ndvi = np.full((n, n), 0.1, "float32")
    plain = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    assert E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, town=None).keys() == plain.keys()
    town = np.zeros((n, n), bool); town[20:80, :80] = True
    ground = TG.town_ground(town, ndvi=ndvi)
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi,
                              town={"mask": town, "ground": ground})
    inside = town.copy(); inside[:, :8] = False
    for name in ("dry_grass", "dry_grass_green", "dry_grass_bare", "pine_floor"):
        if name in m:
            assert not (m[name][inside] > 0).any(), name
    assert (m["dirt"][inside] > 0).all()                               # bare ground: NDVI 0.1
    assert (m["sand"][20:80, :3] > 0).all()                            # the beach is the beach
    assert (m["dry_grass"][:15, 10:45] > 0).all()                      # outside: as before
    for name in plain:
        if name != "sand":
            assert ((m[name] > 0)[~town] == (plain[name] > 0)[~town]).all(), name


def test_parking_lots_and_shopping_streets_are_read_from_the_snapshot(tmp_path):
    from shapely.geometry import Polygon
    a = _area()
    lu = gpd.GeoDataFrame({"landuse": ["retail", "residential"]},
                          geometry=[box(10, 10, 60, 40), box(100, 100, 190, 190)], crs="EPSG:26910")
    am = gpd.GeoDataFrame({"amenity": ["parking", "bench"]},
                          geometry=[box(120, 10, 150, 30), Polygon([(0, 150), (20, 150), (0, 170)])],
                          crs="EPSG:26910")
    f = str(tmp_path / "osm.gpkg")
    lu.to_file(f, layer="landuse")
    am.to_file(f, layer="amenity")
    p = TG.paved_mask({"path": f}, a)
    cell = lambda x, z: (int((200 - z) // 2), int(x // 2))     # 2 m cells, row 0 north
    assert p[cell(35, 25)] and p[cell(135, 20)]            # the shop street, the parking lot
    assert not p[cell(145, 145)] and not p[cell(4, 155)]   # houses, a bench
    assert TG.paved_mask(None, a) is None
    assert not TG.paved_mask({"path": str(tmp_path / "missing.gpkg")}, a).any()


# -- the trees ------------------------------------------------------------------

def test_species_and_models_are_fixed_by_place_and_fit_beside_a_house():
    h = np.array([6.0, 12.0, 18.0, 25.0, 25.0, 30.0])
    x = np.array([10.0, 20.0, 30.0, 40.0, 50.0, 60.0]); z = np.zeros(6)
    sp = TG.species_for(h, x=x, z=z)
    assert list(sp) == list(TG.species_for(h, x=x, z=z))
    assert set(sp) <= set(TG.TREE_MODELS)
    # the forest type under a tree and the sea pull its species
    many = np.full(4000, 15.0); xs = np.arange(4000.0); zs = np.zeros(4000)
    pine = TG.species_for(many, forest_type=["coniferous"] * 4000, x=xs, z=zs)
    oak = TG.species_for(many, forest_type=["deciduous"] * 4000, x=xs, z=zs)
    coast = TG.species_for(many, coast_m=np.full(4000, 100.0), x=xs, z=zs)
    assert (pine == "pine").mean() > (oak == "pine").mean()
    assert (oak == "oak").mean() > (pine == "oak").mean()
    assert (coast == "cypress").mean() > (TG.species_for(many, x=xs, z=zs) == "cypress").mean()
    names = {m[0] for ms in TG.TREE_MODELS.values() for m in ms}
    rows = TG.tree_models(h, sp, x=x, z=z)
    for (prefab, scale), height in zip(rows, h):
        assert prefab in names and prefab.startswith("{") and "Prefabs/Vegetation/Tree/" in prefab
        assert TG.TREE_SCALE[0] <= scale <= TG.TREE_SCALE[1]
    # 2.5 m from a wall a broadleaf crown is no wider than the room it has
    near = TG.tree_models(np.array([25.0]), np.array(["oak"], object),
                          building_m=np.array([2.5]), x=x[:1], z=z[:1])
    width = {m[0]: m[2] for ms in TG.TREE_MODELS.values() for m in ms}[near[0][0]]
    assert width * near[0][1] <= 2 * (2.5 + TG.CROWN_OVERHANG_M) + 1e-6


def test_every_model_named_is_in_the_games_catalogue():
    cat = os.path.join(os.path.expanduser("~"), "BiomeBrain", "bench", "prefabs.txt")
    if not os.path.exists(cat):
        pytest.skip("no prefab catalogue on this PC")
    text = open(cat, encoding="utf-8", errors="replace").read()
    for ms in list(TG.TREE_MODELS.values()) + list(TG.BUSH_MODELS.values()):
        for prefab, _h, _w in ms:
            assert prefab in text, prefab


TOWN_BOX = (100, 200, 310, 310)                 # local metres: x0, z0, x1, z1
HOUSE = (255, 255, 265, 265)


def _town_bundle(tmp_path, scattered=300.0, cfg=None):
    from PIL import Image
    bundle, chm = ST._bundle(tmp_path)
    hoff = os.path.join(bundle, "handoff")
    # crowns beside and on the house, and a garden of shrubs
    with rasterio.open(chm) as ds:
        a = ds.read(1)
        prof = ds.profile
    c = ST.Canopy()
    c.h = a.astype("float32") / 2.0
    c.unseen = a == 255
    c.crown(259, 267, radius=3.0, top=9.0)      # 1.5 m north of the wall
    c.h[c._rows(280, 290), 270:285] = np.maximum(c.h[c._rows(280, 290), 270:285], 1.5)
    with rasterio.open(chm, "w", **prof) as ds:
        ds.write(np.where(c.unseen, 255, np.clip(np.rint(c.h * 2), 0, 254)).astype("uint8"), 1)
    gpd.GeoDataFrame({"building": ["house"]},
                     geometry=[box(ST.LEFT + HOUSE[0], ST.BOTTOM + HOUSE[1],
                                   ST.LEFT + HOUSE[2], ST.BOTTOM + HOUSE[3])],
                     crs=ST.CRS).to_file(os.path.join(bundle, "objects", "buildings.geojson"),
                                         driver="GeoJSON")
    n = ST.SIZE // 2
    town = np.zeros((n, n), bool)
    x0, z0, x1, z1 = TOWN_BOX
    town[(ST.SIZE - z1) // 2:(ST.SIZE - z0) // 2, x0 // 2:x1 // 2] = True
    TG.write_town_png(hoff, town)
    s = TG.town_settings({"town_green": cfg or {}})
    E._record_forest_inputs(hoff, chm, 0.16, scattered, 0.0, town=s)
    ST._build(bundle, chm, scattered=scattered)
    return bundle, chm


def _tree_rows(bundle, name="trees.csv"):
    out = []
    with open(os.path.join(bundle, "objects", name)) as f:
        for line in f:
            if line.startswith('"'):
                q = line.index('"', 1)
                v = line[q + 1:].split()
                out.append((line[1:q], float(v[0]), float(v[2]), float(v[6])))
    return out


def test_the_town_is_cut_out_of_the_forests_and_its_crowns_are_trees(tmp_path):
    bundle, _chm = _town_bundle(tmp_path)
    town = box(*TOWN_BOX)
    for ft, _b, _s, p in ST._areas(bundle):
        assert p.intersection(town).area < 30.0, ft     # the cut, give or take a cell edge
    trees = _tree_rows(bundle)
    names = {m[0] for ms in TG.TREE_MODELS.values() for m in ms}
    house = box(*HOUSE)
    in_town = [t for t in trees if town.contains(Point(t[1], t[2]))]
    # the pines of the forest's town part stand one by one now, as stock trees
    assert sum(100 <= t[1] <= 150 for t in in_town) >= 20
    assert all(t[0] in names for t in in_town)
    for prefab, x, z, _s in trees:
        assert house.distance(Point(x, z)) >= TG.TOWN_TRUNK_CLEAR_M
    # the crown 1.5 m from the wall stands (2.5 m outside a town)
    assert any(abs(x - 259.5) <= 1 and abs(z - 267.5) <= 1 for _p, x, z, _s in trees)
    b = ST._budget(bundle)
    assert b["town_trees"] == len(in_town) and b["lone"]["town"]["trees_on_crowns"] > 0
    assert b["lone_trees"] + b["town_trees"] == len(trees)
    # the town's land is outside the map's tree total too: the forests outside
    # it keep the density they would have per km2
    x0, z0, x1, z1 = TOWN_BOX
    assert b["tree_total_land_km2"] == pytest.approx(0.16 - (x1 - x0) * (z1 - z0) / 1e6, abs=1e-3)
    # the garden shrubs join scrub.csv as stock bushes, none in the house
    bushes = [r for r in _tree_rows(bundle, "scrub.csv") if "Prefabs/Vegetation/Bush/" in r[0]]
    assert len(bushes) >= 6
    assert all(270 <= x <= 285 and 280 <= z <= 290 for _p, x, z, _s in bushes)
    assert b["lone"]["town"]["garden_bushes"] == len(bushes)


def test_town_trees_stand_whatever_the_scattered_number(tmp_path):
    bundle, _chm = _town_bundle(tmp_path, scattered=0.0)
    trees = _tree_rows(bundle)
    town = box(*TOWN_BOX)
    assert trees and all(town.contains(Point(x, z)) for _p, x, z, _s in trees)
    b = ST._budget(bundle)
    assert b["lone_trees"] == 0 and b["town_trees"] == len(trees)


def test_capped_town_trees_count_against_the_total(tmp_path):
    bundle, _chm = _town_bundle(tmp_path, scattered=0.0,
                                cfg={"trees": "capped", "bushes": False, "canopy_fill_m": 0})
    assert ST._budget(bundle)["town_trees"] == 0
    assert not [r for r in _tree_rows(bundle, "scrub.csv") if "Prefabs/Vegetation/Bush/" in r[0]]


def test_the_step_runs_the_same_every_time(tmp_path):
    bundle, chm = _town_bundle(tmp_path)
    first = ST._snapshot(bundle)
    E.write_bundle_vegetation_outlines(bundle)          # `enfusion --write`: from the bundle alone
    assert ST._snapshot(bundle) == first


def test_no_tree_bush_or_forest_in_a_pool_or_a_house_outside_the_town(tmp_path):
    from shapely import affinity, union_all
    plain, _chm = _town_bundle(tmp_path / "a")
    out = box(*TOWN_BOX)
    # a pool over half the garden, a pitch on a town pine, another in the forest
    tree = next(t for t in _tree_rows(plain) if 110 < t[1] < 150 and out.contains(Point(t[1], t[2])))
    wood = max((p for ft, _b, _s, p in ST._areas(plain) if ft != "scrub"), key=lambda p: p.area)
    spot = wood.representative_point().buffer(6)
    pools = [box(270, 280, 278, 290), Point(tree[1], tree[2]).buffer(4), spot]
    f = tmp_path / "osm.gpkg"
    gpd.GeoDataFrame({"leisure": ["swimming_pool", "pitch", "pitch"]},
                     geometry=[affinity.translate(p, ST.LEFT, ST.BOTTOM) for p in pools],
                     crs=ST.CRS).to_file(f, layer="leisure", driver="GPKG")
    bundle, _chm = _town_bundle(tmp_path / "b", cfg={"paved": {"path": str(f)}})
    pool = union_all(pools)
    rows = _tree_rows(bundle) + _tree_rows(bundle, "scrub.csv")
    assert rows and not any(pool.contains(Point(r[1], r[2])) for r in rows)
    assert any(pool.contains(Point(r[1], r[2])) for r in _tree_rows(plain, "scrub.csv"))
    assert all(p.intersection(spot).area < 0.1 * spot.area for ft, _b, _s, p in ST._areas(bundle) if ft != "scrub")

    # a building only the object export knows, in the forest outside the town
    path = os.path.join(plain, "objects", "buildings.geojson")
    g = gpd.read_file(path).to_crs(ST.CRS)
    g.loc[len(g)] = {"geometry": affinity.translate(spot, ST.LEFT, ST.BOTTOM)}
    g.to_file(path, driver="GeoJSON")
    E.write_bundle_vegetation_outlines(plain)
    assert all(p.intersection(spot).area < 0.1 * spot.area for ft, _b, _s, p in ST._areas(plain) if ft != "scrub")
