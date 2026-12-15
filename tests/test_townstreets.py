"""The planted median of a divided town street and its sidewalks (townstreets.py)."""
import geopandas as gpd
import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

from biome_brain import townstreets as TS
from biome_brain.area import TerrainArea

CRS = "EPSG:26910"
X, Y = 596000.0, 4046000.0


def _area(n=100, cell=2.0):
    return TerrainArea(crs=CRS, transform=from_origin(X, Y + n * cell, cell, cell), cell_m=cell,
                       rows=n, cols=n)


def _roads(*rows):
    """rows: (highway, name, oneway, [(x, y), ...] from X, Y)"""
    return gpd.GeoDataFrame(
        {"highway": [r[0] for r in rows], "name": [r[1] for r in rows],
         "oneway": [r[2] for r in rows]},
        geometry=[LineString([(X + a, Y + b) for a, b in r[3]]) for r in rows], crs=CRS)


OCEAN = (("secondary", "Main Street", "F", [(10, 100), (190, 100)]),
         ("secondary", "Main Street", "T", [(10, 111.2), (190, 111.2)]))


def _cells(mask, area, box_m):
    """The share of the cells of a box (metres from X, Y) that are set."""
    x0, y0, x1, y1 = box_m
    c = area.cell_m
    return mask[int(area.rows - y1 / c):int(area.rows - y0 / c), int(x0 / c):int(x1 / c)].mean()


def test_the_strip_between_two_carriageways_is_the_median():
    areas = TS.median_areas(_roads(*OCEAN, ("residential", "Side", "B", [(80, 20), (80, 190)])))
    assert len(areas) == 2                         # one each side of the crossing street
    core = areas[0][0].union(areas[1][0])
    _x0, y0, _x1, y1 = core.bounds
    assert 103.4 < y0 - Y < 103.7 and 107.5 < y1 - Y < 107.8        # asphalt to asphalt: 4.1 m
    assert not core.intersects(box(X + 78, Y, X + 82, Y + 200))     # the crossing stays asphalt
    for p, wide in areas:
        assert wide.area > 1.4 * p.area            # the paint runs on under the asphalt


def test_a_carriageway_joined_to_the_two_way_street_still_has_its_median():
    """roadshape.py joins the ways of a street: one carriageway is then part of
    a two-way line."""
    joined = ("secondary", "Main Street", "B", [(10, 100), (120, 100), (140, 105.6), (190, 105.6)])
    other = ("secondary", "Main Street", "F", [(10, 111.2), (120, 111.2), (140, 105.6)])
    areas = TS.median_areas(_roads(joined, other))
    assert len(areas) == 1 and 100 * 4 < areas[0][0].area < 130 * 4.2
    hairpin = ("secondary", "Main Street", "B", [(10, 20), (60, 20), (60, 35), (10, 35)])
    assert TS.median_areas(_roads(hairpin, ("secondary", "Main Street", "F",
                                            [(10, 180), (90, 180)]))) == []


def test_no_median_without_a_divided_road():
    one = _roads(OCEAN[0])
    two_names = _roads(OCEAN[0], ("secondary", "Other Street", "T", [(10, 111.2), (190, 111.2)]))
    two_way = _roads(*((c, n, "B", p) for c, n, _o, p in OCEAN))
    far = _roads(OCEAN[0], ("secondary", "Main Street", "T", [(10, 150), (190, 150)]))
    close = _roads(OCEAN[0], ("secondary", "Main Street", "T", [(10, 107.5), (190, 107.5)]))
    for roads in (one, two_names, two_way, far, close, one.drop(columns="oneway"), None):
        assert TS.median_areas(roads) == []


def test_a_median_without_plants_stays_paved():
    area = _area()
    areas = TS.median_areas(_roads(*OCEAN))
    strip = (20, 104, 180, 108)
    assert _cells(TS.planted_median(areas, area), area, strip) == 1.0        # nothing known
    bare = np.full(area.shape, -0.1, "float32")
    assert not TS.planted_median(areas, area, ndvi=bare).any()
    trees = np.zeros(area.shape, "float32")
    trees[:, ::3] = 9.0                                                      # a tree here and there
    assert _cells(TS.planted_median(areas, area, ndvi=bare, chm=trees), area, strip) == 1.0


def test_the_median_is_mulch_on_a_paved_shopping_street():
    from biome_brain import enfusion as E
    area = _area(60)
    ones = np.ones(area.shape, bool)
    median = np.zeros(area.shape, bool)
    median[30:33] = True
    bed = np.zeros(area.shape, bool)
    bed[27:31] = True
    reg = {"land": ones, "slope_deg": np.zeros(area.shape), "road_bed": bed}
    shops = ones.copy()
    shops[:30] = False
    town = {"mask": ones, "ground": {"asphalt": shops, "dirt": ~shops}, "median": median}
    m = E.build_surface_masks(np.zeros(area.shape, "uint8"), reg, area, [], town=town)
    assert (m[TS.MEDIAN_SURFACE] > 0).sum() == median.sum()
    assert (m["asphalt"][median] == 0).all() and (m["road_bed"][median] == 0).all()
    assert (m["road_bed"][27:30] > 0).all()


def test_only_a_town_profile_looks_for_medians():
    reg = {}
    TS.street_ground(reg, _roads(*OCEAN), {}, _area())
    assert reg == {}
    TS.street_ground(reg, _roads(*OCEAN), {"town_green": {}}, _area())
    assert len(reg["medians"]) == 1


# --- sidewalks ---------------------------------------------------------------

def _shops(tmp_path, *boxes):
    path = str(tmp_path / "osm.gpkg")
    gpd.GeoDataFrame({"landuse": ["commercial"] * len(boxes)},
                     geometry=[box(X + a, Y + b, X + c, Y + d) for a, b, c, d in boxes],
                     crs=CRS).to_file(path, layer="landuse", driver="GPKG")
    return {"town_green": {"paved": {"path": path}}}


def _walks(*rows):
    """rows: (highway, surface, footway tag, points)"""
    g = _roads(*((hw, "", "B", p) for hw, _s, _w, p in rows))
    g["surface_tag"] = [r[1] for r in rows]
    g["walk_tag"] = [r[2] for r in rows]
    return g


def test_sidewalks_are_paved_by_their_tags_or_the_shops_around_them(tmp_path):
    out = _shops(tmp_path, (0, 0, 60, 60))
    rows = [("footway", "", "sidewalk", [(100, 100), (150, 100)]),
            ("footway", "paving_stones", "", [(100, 110), (150, 110)]),
            ("footway", "", "", [(5, 20), (55, 20)]),              # among the shops
            ("footway", "", "", [(100, 130), (150, 130)]),         # a path elsewhere
            ("path", "dirt", "", [(5, 40), (55, 40)]),             # says it is dirt
            ("footway", "ground", "sidewalk", [(100, 150), (150, 150)]),
            ("residential", "", "", [(5, 70), (195, 70)])]
    got = TS.pave_walks(_walks(*rows), _area(), out)
    assert got["highway"].tolist() == ["footway:paved"] * 3 + ["footway", "path", "footway",
                                                              "residential"]
    # no street gets a sidewalk nobody mapped, and no profile without a town any
    assert len(got) == len(rows)
    assert TS.pave_walks(_walks(*rows), _area(), {})["highway"].tolist() == [r[0] for r in rows]


def test_a_sidewalk_stops_at_the_asphalt_it_crosses(tmp_path):
    out = _shops(tmp_path, (0, 0, 10, 10))
    rows = [("footway", "", "sidewalk", [(10, 50), (190, 50)]),
            ("footway", "", "crossing", [(100, 60), (106, 60)]),
            ("residential", "", "", [(103, 10), (103, 190)]),
            ("service", "", "", [(50, 10), (50, 190)])]
    got = TS.pave_walks(_walks(*rows), _area(), out)
    parts = sorted((g.bounds[0] - X, g.bounds[2] - X) for g, hw in zip(got.geometry, got["highway"])
                   if hw == "footway:paved")
    assert len(parts) == 2                          # the crossing is the street's asphalt
    assert parts[0][0] == 10 and 99.5 < parts[0][1] < 100.5
    assert 105.5 < parts[1][0] < 106.5 and parts[1][1] == 190


def test_a_paved_walk_is_drawn_as_concrete_slabs(tmp_path):
    from biome_brain import roadlayer as RL
    area = _area()
    roads = _roads(("footway:paved", "", "B", [(10, 50), (25, 50)]),
                   ("footway", "", "B", [(10, 80), (25, 80)]),      # a dirt trail stub: left out
                   ("footway", "", "B", [(10, 90), (80, 90)]))
    path = str(tmp_path / "roads.layer")
    rep = RL.write_roads_layer(roads, area, np.zeros(area.shape, "float32"), path)
    heads = [h for h, _p in RL._layer_splines(path)]
    assert len(heads) == 2 and rep["counts"]["trails"] == 2
    assert "prefab: RG_ConcretePanelRow_01_A | width: 2.25 | fq: {FBD760529B765632}" \
           "PrefabLibrary/DefaultLibrary/Generators/Decals/ConcretePanels/" in heads[0]
    assert "RG_TrailDirt_01" in heads[1]
    assert TS.is_paved_walk("footway:paved") and not TS.is_paved_walk("residential:paved")


def test_no_soil_shows_along_a_paved_walk():
    from biome_brain import enfusion as E
    area = _area(60)
    ones = np.ones(area.shape, bool)
    walk = TS.walk_mask(_roads(("footway:paved", "", "B", [(0, 61), (120, 61)])), area)
    assert walk[29].all() and not walk[:27].any()
    bed = np.zeros(area.shape, bool)
    bed[10:14] = True                                # a street among the houses
    bed[28:31] = True
    reg = {"land": ones, "slope_deg": np.zeros(area.shape), "road_bed": bed}
    m = E.build_surface_masks(np.zeros(area.shape, "uint8"), reg, area, [],
                              town={"mask": ones, "ground": {"dirt": ones}, "walks": walk})
    assert (m["asphalt"][walk] > 0).all() and (m["road_bed"][walk] == 0).all()
    assert (m["road_bed"][10:14] > 0).all()


def test_the_sidewalk_tag_is_read_from_the_tags_file(tmp_path):
    from biome_brain import roadsurface as RS
    roads = _roads(("footway", "", "B", [(10, 50), (60, 50)]),
                   ("residential", "", "B", [(10, 70), (60, 70)]))
    roads["osm_id"] = ["11", "12"]
    tags = roads.copy()
    tags["footway"] = ["sidewalk", None]
    path = str(tmp_path / "tags.gpkg")
    tags.to_crs(4326).to_file(path, layer="roads", driver="GPKG")
    got = RS.resolve(roads, _area(), {"tags_file": {"path": path, "layer": "roads"},
                                      "surface_lookup": False})
    assert got["walk_tag"].tolist() == ["sidewalk", ""]
    assert got["highway"].tolist() == ["footway", "residential"]
