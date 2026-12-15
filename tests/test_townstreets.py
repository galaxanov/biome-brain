"""The planted median of a divided town street (townstreets.py)."""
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
    town = {"mask": ones, "ground": {"asphalt": ones}, "median": median}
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
