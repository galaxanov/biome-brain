"""Scattered trees: lidar crowns outside the forests, groves as forest, one tree
total. Offline and synthetic: a 400 m map with a 1 m canopy-height raster.

What stands where is checked against the files as written (the outlines file
parsed here, the rows of trees.csv), not against the grids the code used.
"""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
pytest.importorskip("PIL")
pytest.importorskip("scipy")
from rasterio.transform import from_origin                 # noqa: E402
from shapely.geometry import Point, Polygon, box           # noqa: E402

from biome_brain import bundle_trees as BT                 # noqa: E402
from biome_brain import enfusion as E                      # noqa: E402
from biome_brain.forestmerge import merge_forests          # noqa: E402
from biome_brain.profile import ProfileError, load_profile  # noqa: E402

LEFT, BOTTOM, SIZE = 600000.0, 4000000.0, 400
BOUNDS = [LEFT, BOTTOM, LEFT + SIZE, BOTTOM + SIZE]
CRS = "EPSG:32610"


# -- a canopy-height raster drawn by hand -------------------------------------

class Canopy:
    """Heights in metres on 1 m cells, local metres (x east, z north)."""

    def __init__(self, size_x=SIZE, size_z=SIZE):
        self.h = np.zeros((size_z, size_x), "float32")
        self.unseen = np.zeros((size_z, size_x), bool)

    def _rows(self, z0, z1):
        n = self.h.shape[0]
        return slice(n - int(z1), n - int(z0))

    def block(self, x0, z0, x1, z1, top=15.0):
        self.h[self._rows(z0, z1), int(x0):int(x1)] = top
        return self

    def crown(self, x, z, radius=4.0, top=10.0):
        """A round crown, highest in the cell whose corner is (x, z)."""
        n = self.h.shape[0]
        rr, cc = np.mgrid[0:n, 0:self.h.shape[1]]
        d = np.hypot(cc + 0.5 - (x + 0.5), (n - rr - 0.5) - (z + 0.5))
        dome = top * (1 - 0.5 * (d / radius) ** 2)
        self.h = np.where(d <= radius, np.maximum(self.h, dome), self.h).astype("float32")
        return self

    def no_survey(self, x0, z0, x1, z1):
        self.unseen[self._rows(z0, z1), int(x0):int(x1)] = True
        return self

    def write(self, path, left=LEFT, bottom=BOTTOM):
        a = np.where(self.unseen, 255, np.clip(np.rint(self.h * 2), 0, 254)).astype("uint8")
        rows, cols = a.shape
        with rasterio.open(path, "w", driver="GTiff", width=cols, height=rows, count=1,
                           dtype="uint8", crs=CRS, nodata=255,
                           transform=from_origin(left, bottom + rows, 1, 1)) as ds:
            ds.write(a, 1)
        return str(path)


def _tops(chm, bounds=None, **kw):
    x, z, score, height = BT.lidar_tree_tops(chm, bounds or BOUNDS, **kw)
    return sorted(zip(x.tolist(), z.tolist()))


def _closest_pair(points) -> float:
    from scipy.spatial import cKDTree
    pts = np.asarray(points, "float64").reshape(-1, 2)
    if len(pts) < 2:
        return float("inf")
    return float(cKDTree(pts).query(pts, k=2)[0][:, 1].min())


# -- the tree finder -----------------------------------------------------------

def test_one_top_per_crown_and_never_two_within_the_gap(tmp_path):
    c = Canopy()
    crowns = [(50, 50), (120, 60), (200, 300), (59, 50)]       # the last two 9 m apart
    for x, z in crowns:
        c.crown(x, z)
    c.block(300, 300, 320, 320)                                # a flat-topped stand: all ties
    tops = _tops(c.write(tmp_path / "chm.tif"))
    for x, z in crowns:
        near = [t for t in tops if abs(t[0] - x - 0.5) <= 1 and abs(t[1] - z - 0.5) <= 1]
        assert len(near) == 1, (x, z, near)
    on_stand = [t for t in tops if 300 <= t[0] <= 320 and 300 <= t[1] <= 320]
    assert 2 <= len(on_stand) <= 25                            # on its flat middle, 4 m apart or more
    assert len(tops) == len(crowns) + len(on_stand)
    assert _closest_pair(tops) >= BT.LONE_TREE_GAP_M


def test_strips_and_a_window_of_a_bigger_map_find_the_same_tops(tmp_path):
    c = Canopy()
    rng = np.random.default_rng(3)
    for x, z in rng.uniform(10, 390, (60, 2)):
        c.crown(int(x), int(z), radius=float(rng.uniform(3, 6)), top=float(rng.uniform(6, 20)))
    c.block(100, 190, 160, 215)                                # a stand across the strip edges
    chm = c.write(tmp_path / "chm.tif")
    whole = _tops(chm)
    assert len(whole) > 40
    assert _tops(chm, strip_rows=16) == whole
    assert _tops(chm, strip_rows=37) == whole
    # the window build of the middle of the map: same trees, in its own metres
    sub = [LEFT + 100, BOTTOM + 150, LEFT + 300, BOTTOM + 250]
    inside = sorted((x - 100, z - 150) for x, z in whole if 100 <= x < 300 and 150 <= z < 250)
    assert _tops(chm, sub) == inside


def test_wires_poles_and_brush_are_not_trees(tmp_path):
    c = Canopy()
    c.block(20, 200, 120, 201, top=12.0)                       # a power line, 1 m wide
    c.block(200, 200, 201, 201, top=12.0)                      # a pole
    c.block(200, 20, 280, 100, top=4.0)                        # head-high chaparral ...
    for x, z in ((220, 40), (240, 60), (260, 80)):
        c.crown(x, z, radius=3.0, top=5.5)                     # ... and its high spots
    c.block(300, 300, 380, 380, top=0.5)                       # knee-high scrub ...
    c.crown(340, 340, radius=3.5, top=7.0)                     # ... with a small oak in it
    tops = _tops(c.write(tmp_path / "chm.tif"))
    assert len(tops) == 1
    assert abs(tops[0][0] - 340.5) <= 1 and abs(tops[0][1] - 340.5) <= 1


def test_unsurveyed_cells_hold_no_top(tmp_path):
    c = Canopy().crown(100, 100).crown(300, 300)
    c.no_survey(280, 280, 320, 320)
    assert _tops(c.write(tmp_path / "chm.tif")) == [(100.5, 100.5)]


# -- groves --------------------------------------------------------------------

def _merge(veg_rows, groves, **kw):
    """merge_forests on a 400 m map; veg_rows: (forest_type, biome, local box)."""
    veg = gpd.GeoDataFrame(
        {"forest_type": [r[0] for r in veg_rows], "density_class": [3] * len(veg_rows),
         "biome": [r[1] for r in veg_rows]},
        geometry=[box(LEFT + b[0], BOTTOM + b[1], LEFT + b[2], BOTTOM + b[3])
                  for _, _, b in veg_rows], crs=CRS)
    share: list = []
    out = merge_forests(veg, BOUNDS, class_scale=E.DENSITY_CLASS_SCALE,
                        tree_types=E.TREE_FOREST_TYPES, fold_m2=E.VEG_FOLD_M2,
                        min_area_m2=E.VEG_MIN_AREA_M2, min_clearing_m2=E.VEG_MIN_CLEARING_M2,
                        groves=groves, grove_min_m2=E.GROVE_MIN_M2, grove_share=share, **kw)
    return [(ft, biome, piece, g) for (ft, _dc, _s, biome, piece), g in zip(out, share)]


def _cells(*boxes):
    """A grove grid (2 m cells, row 0 north) with these local boxes set."""
    g = np.zeros((SIZE // 2, SIZE // 2), bool)
    for x0, z0, x1, z1 in boxes:
        g[(SIZE - z1) // 2:(SIZE - z0) // 2, x0 // 2:x1 // 2] = True
    return g


def _at(pieces, x, z):
    p = Point(LEFT + x, BOTTOM + z)
    return [(ft, biome, g) for ft, biome, piece, g in pieces if piece.contains(p)]


VEG = [("redwood", "redwood", (0, 0, 150, 400)),               # 6 ha
       ("deciduous", "oak_woodland", (150, 0, 200, 150)),      # 0.75 ha, the widest broadleaf
       ("deciduous", "tanoak", (150, 150, 200, 200)),          # 0.25 ha
       ("scrub", "chaparral", (220, 0, 400, 180))]


def test_a_grove_standing_alone_is_the_most_widespread_broadleaf():
    pieces = _merge(VEG, _cells((300, 300, 340, 330)))         # 1,200 m2 of open ground
    assert [(ft, biome) for ft, biome, _ in _at(pieces, 320, 315)] == [("deciduous", "oak_woodland")]
    assert _at(pieces, 320, 315)[0][2] == pytest.approx(1.0, abs=0.05)   # all of it grove
    assert _at(pieces, 280, 315) == []                         # the ground beside it stays open


def test_a_grove_touching_a_forest_joins_it():
    with_grove = _merge(VEG, _cells((150, 250, 190, 290)))     # against the redwoods' east edge
    without = _merge(VEG, None)
    hit = _at(with_grove, 170, 270)
    assert [(ft, biome) for ft, biome, _ in hit] == [("redwood", "redwood")]
    assert 0.0 < hit[0][2] < 0.1                               # a small part of a big forest
    assert _at(with_grove, 75, 270) == hit                     # one area with the redwoods
    assert len(with_grove) == len(without)                     # no area more


def test_a_grove_beside_an_oak_patch_folded_into_redwood_is_an_oak_grove():
    # the 0.75 ha oak patch is planted by the redwood generator around it (the
    # fold of small patches), but a grove that touches it is oak-height trees
    # on open ground: broadleaf, not a tall redwood stand
    without = _merge(VEG, None)
    assert [ft for ft, _, _ in _at(without, 175, 75)] == ["redwood"]
    pieces = _merge(VEG, _cells((200, 40, 240, 80)))           # 1,600 m2 on the scrub beside it
    assert [(ft, biome) for ft, biome, _ in _at(pieces, 220, 60)] == [("deciduous", "oak_woodland")]
    assert _at(pieces, 220, 60)[0][2] == pytest.approx(1.0, abs=0.05)
    assert [ft for ft, _, _ in _at(pieces, 175, 75)] == ["redwood"]     # the patch itself as before


def test_a_small_clump_is_no_grove_and_tree_cover_beats_scrub():
    pieces = _merge(VEG, _cells((300, 300, 330, 330),          # 900 m2: lone trees instead
                                (150, 300, 180, 330),          # 900 m2 against the redwoods
                                (280, 60, 320, 100)))          # 1,600 m2 inside the scrub
    assert _at(pieces, 315, 315) == []
    assert _at(pieces, 165, 315) == []                         # the forest does not grow by it
    assert [ft for ft, _, _ in _at(pieces, 300, 80)] == ["deciduous"]
    assert [ft for ft, _, _ in _at(pieces, 240, 80)] == ["scrub"]      # the scrub around it stays


def test_tree_cover_inside_a_forest_is_not_a_grove():
    with_grove = _merge(VEG, _cells((40, 100, 100, 200)))      # in the middle of the redwoods
    assert [g for _, _, _, g in with_grove] == [0.0] * len(with_grove)
    assert [(ft, biome) for ft, biome, _, _ in with_grove] == \
        [(ft, biome) for ft, biome, _, _ in _merge(VEG, None)]


def test_a_map_without_tree_forest_still_gets_its_groves():
    pieces = _merge([("scrub", "chaparral", (0, 0, 400, 400))], _cells((100, 100, 160, 160)))
    assert [ft for ft, _, _ in _at(pieces, 130, 130)] == ["deciduous"]


# -- a built bundle --------------------------------------------------------------

GOOD = [(240, 240), (350, 230), (230, 380), (300, 262)]        # crowns that should get a tree
ROAD_X = 210.0                                                 # a road running north
BAD = {"road": (210, 300), "water": (370, 290), "building": (245, 325),
       "bare": (385, 240), "cliff": (340, 385), "unsurveyed": (390, 190)}
SMALL = ("bare", "cliff")                                      # low crowns, 6 m wide and 8 m tall
# big crowns (8 m wide, 12 m tall): trees whatever the air photo says of the
# ground, also on steep ground that is green; not on a rock face that is not
BIG = {"bare": (376, 249), "steep": (346, 368)}
BIG_ON_ROCK = (336, 394)


def _bundle(tmp_path, groves=True, mapped_tree=None, more_crowns=()):
    """A bundle as a build with --features --roads leaves it, before the forest
    and tree step: 400 m, flat at 10 m, 2 m cells."""
    from PIL import Image
    b = tmp_path / "bundle"
    hoff, obj = b / "handoff", b / "objects"
    hoff.mkdir(parents=True)
    obj.mkdir()
    n = SIZE // 2
    (b / "manifest.json").write_text(json.dumps({
        "crs": CRS, "sea_level_m": 0.0,
        "grid": {"bounds": BOUNDS, "cell_m": 2.0, "rows": n, "cols": n}}))
    ground = np.full((n, n), 10.0, "float32")
    ground[0:20, 165:176] += (np.arange(11) * 2.0 * np.tan(np.radians(62)))[None, :]   # a rock face
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", width=n, height=n, count=1,
                       dtype="float32", crs=CRS,
                       transform=from_origin(LEFT, BOTTOM + SIZE, 2, 2)) as ds:
        ds.write(ground, 1)
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2\nNODATA_value -9999\n")
        for row in ground:
            f.write(" ".join(f"{v:.2f}" for v in row) + "\n")

    veg = [("coniferous", "pine", (0, 0, 150, 400)), ("deciduous", "oak", (150, 0, 200, 100)),
           ("scrub", "chaparral", (220, 0, 400, 180))]
    gpd.GeoDataFrame(
        {"forest_type": [v[0] for v in veg], "density_class": [3] * len(veg),
         "biome": [v[1] for v in veg]},
        geometry=[box(LEFT + v[2][0], BOTTOM + v[2][1], LEFT + v[2][2], BOTTOM + v[2][3])
                  for v in veg], crs=CRS).to_file(hoff / "biome_forests.geojson", driver="GeoJSON")

    c = Canopy()
    c.block(0, 0, 150, 400, top=24.0).block(150, 0, 200, 100)  # closed canopy; the pines are tall
    if groves:
        c.block(300, 300, 340, 340)                            # a wood on open ground
        c.block(260, 60, 300, 100)                             # a wood in the scrub
        c.block(150, 200, 190, 240)                            # one against the pines
    c.block(250, 150 + 40, 270, 150 + 60)                      # 400 m2: too small for a grove
    for x, z in GOOD + list(more_crowns):
        c.crown(x, z)
    for why, (x, z) in BAD.items():
        c.crown(x, z, **({"radius": 3.0, "top": 8.0} if why in SMALL else {}))
    for x, z in list(BIG.values()) + [BIG_ON_ROCK]:
        c.crown(x, z, radius=4.0, top=12.0)
    c.block(225, 350, 290, 351, top=12.0)                      # a power line
    c.no_survey(380, 180, 400, 200)
    chm = c.write(tmp_path / "chm.tif")

    (b / "roads.layer").write_text(
        "SplineShapeEntity Road_1 { // trunk | prefab: RG_Road_Asphalt_E_02\n"
        f" coords {ROAD_X:.3f} 0.000 190.000\n Points {{\n"
        "  ShapePoint sp_0 {\n   Position 0.000 0.000 0.000\n  }\n"
        "  ShapePoint sp_1 {\n   Position 0.000 0.000 210.000\n  }\n }\n}\n")

    def mask(x0, z0, x1, z1, inside=255, outside=0):
        a = np.full((n, n), outside, "uint8")
        a[(SIZE - z1) // 2:(SIZE - z0) // 2, x0 // 2:x1 // 2] = inside
        return Image.fromarray(a)
    mask(360, 280, 380, 300).save(hoff / "surface_riverbed.png")
    mask(240, 320, 250, 330).save(hoff / "buildings_mask.png")
    ndvi = np.asarray(mask(370, 225, 400, 255, inside=90, outside=200)).copy()  # bare in the green
    ndvi[0:6, 163:173] = 90                                    # and the north of the rock face
    Image.fromarray(ndvi).save(hoff / "ndvi.png")

    (obj / "trees_osm.csv").write_text(
        "" if mapped_tree is None else
        '"PLACEHOLDER_TREE" %.3f 10.000 %.3f 0.000 0 0 1\n' % mapped_tree)
    bushes = [(280.0, 80.0), (GOOD[0][0] + 1.5, GOOD[0][1] + 0.5), (390.0, 20.0)]
    (obj / "scrub.csv").write_text("".join(
        '"PLACEHOLDER_BUSH_A" %.3f 10.000 %.3f 0.000 0 0 1\n' % xz for xz in bushes))
    return str(b), chm


def _build(bundle, chm, scattered=300.0):
    """The step as `run` and `bundle-full` call it."""
    return E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS, canopy=chm,
                                              land_km2=0.16, scattered=scattered)


def test_trees_per_crown_plants_by_the_crown_tops_not_the_cover(tmp_path):
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm, scattered=None)
    cover = _planted(bundle)
    p = os.path.join(bundle, "handoff", "forest_inputs.json")
    d = json.load(open(p))
    json.dump({**d, "trees_per_crown": 2.0}, open(p, "w"))
    _build(bundle, chm, scattered=None)          # a rewrite keeps it
    assert json.load(open(p))["trees_per_crown"] == 2.0
    x, z, *_ = BT.lidar_tree_tops(chm, BOUNDS)
    blocks = [{"poly": box(BOUNDS[0] + 5, BOUNDS[1] + 5, BOUNDS[2] - 5, BOUNDS[3] - 5)}]
    blocks[0]["area"] = blocks[0]["poly"].area
    inside = ((x > 5) & (x < 395) & (z > 5) & (z < 395)).sum()
    want = min(1.0, 2.0 * inside / (blocks[0]["area"] / 1e4 * 500))
    assert abs(E.crown_shares(blocks, chm, 2.0)[0] - want) < 0.01
    assert 0 < _planted(bundle) < cover


def test_trees_per_crown_by_forest_type(tmp_path):
    bundle, chm = _bundle(tmp_path)
    want = {"coniferous": 3, "default": 1}
    assert E.trees_per_crown({"trees_per_crown": want}) == {"coniferous": 3.0, "default": 1.0}
    poly = box(BOUNDS[0] + 5, BOUNDS[1] + 5, BOUNDS[2] - 5, BOUNDS[3] - 5)
    blocks = [{"type": t, "poly": poly, "area": poly.area, "share": 0.7}
              for t in ("coniferous", "riparian")]
    one = E.crown_shares(blocks, chm, 1.0)[0]
    assert E.crown_shares(blocks, chm, want) == pytest.approx([3 * one, one])
    assert E.crown_shares(blocks, chm, {"coniferous": 3}) == [pytest.approx(3 * one), None]
    cover = E.forest_shares(blocks, chm)[0]                      # the type left out: its cover
    mixed = E.forest_shares(blocks, chm, {"coniferous": 3})[0]
    assert mixed[1] == cover[1] and mixed[0][1] != cover[0][1]


@pytest.mark.parametrize("bad", [0, -1, True, "3", 51, [2], {}, {"pine": 3}, {"default": 0},
                                 {"coniferous": True}])
def test_a_wrong_trees_per_crown_is_refused(bad):
    with pytest.raises(ValueError):
        E.trees_per_crown({"trees_per_crown": bad})
    assert E.trees_per_crown({}) is None


def _areas(bundle):
    """handoff/vegetation_outlines.txt, parsed here: (type, biome, scale, polygon)."""
    out, cur = [], None
    with open(os.path.join(bundle, "handoff", "vegetation_outlines.txt")) as f:
        for line in f:
            w = line.split()
            if not w or w[0].startswith("#"):
                continue
            if w[0] == "AREA":
                cur = (w[1], w[3], float(w[5]), [])
            elif w[0] == "END":
                out.append((cur[0], cur[1], cur[2], Polygon(cur[3])))
            else:
                cur[3].append((float(w[0]), float(w[1])))
    return out


def _rows(bundle, name):
    """An objects CSV as (x, z, scale) rows."""
    out = []
    with open(os.path.join(bundle, "objects", name)) as f:
        for line in f:
            if line.startswith('"'):
                v = line.rsplit('"', 1)[1].split()
                out.append((float(v[0]), float(v[2]), float(v[6])))
    return out


def _planted(bundle) -> float:
    """The forest trees of a bundle, counted from the outlines file alone: area
    x trees per ha x the written scale, one rule for every tree area."""
    return sum(p.area / 10_000 * E.forest_yield(ft) * scale
               for ft, _, scale, p in _areas(bundle) if ft != "scrub")


def _budget(bundle):
    with open(os.path.join(bundle, "handoff", "tree_budget.json")) as f:
        return json.load(f)


def _snapshot(bundle):
    names = ("objects/trees.csv", "objects/scrub.csv", "objects/scrub_all.csv",
             "handoff/vegetation_outlines.txt", "handoff/tree_budget.json")
    out = {}
    for name in names:
        with open(os.path.join(bundle, name), "rb") as f:
            out[name] = f.read()
    return out


def test_lone_trees_stand_on_crowns_outside_the_forests_only(tmp_path):
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)
    trees = _rows(bundle, "trees.csv")
    areas = _areas(bundle)
    forests = [p for ft, _, _, p in areas if ft != "scrub"]
    assert trees and forests
    for x, z in GOOD:                                          # one tree on each good crown
        assert sum(abs(tx - x - 0.5) <= 1 and abs(tz - z - 0.5) <= 1 for tx, tz, _ in trees) == 1
    for why, (x, z) in list(BAD.items()) + [("rock", BIG_ON_ROCK)]:   # none anywhere near a bad one
        assert not any(np.hypot(tx - x, tz - z) < 4 for tx, tz, _ in trees), why
    for why, (x, z) in BIG.items():                            # a big crown is a tree all the same
        assert sum(abs(tx - x - 0.5) <= 1 and abs(tz - z - 0.5) <= 1 for tx, tz, _ in trees) == 1, why
    assert _budget(bundle)["lone"]["big_crowns_on_bare_or_steep"] == 2
    for tx, tz, scale in trees:
        p = Point(tx, tz)
        assert not any(f.contains(p) for f in forests)         # the generators plant those
        assert abs(tx - ROAD_X) > 4.0 or tz < 190
        assert not (225 <= tx <= 290 and 346 <= tz <= 355)     # the power line
        assert not (380 <= tx <= 400 and 180 <= tz <= 200)     # no survey, no tree
        assert 0.7 <= scale <= 1.4
    assert _closest_pair([t[:2] for t in trees]) >= BT.LONE_TREE_GAP_M
    # the clump too small for a grove gets lone trees instead
    assert sum(250 <= tx <= 270 and 190 <= tz <= 210 for tx, tz, _ in trees) >= 2
    dropped = _budget(bundle)["lone"]["dropped"]
    for why in ("in a forest area", "on a road", "in water", "on a rock face", "on bare ground",
                "on or against a building"):
        assert dropped[why] >= 1, why
    # row format as before: "prefab" x y z yaw 0 0 scale, on the ground
    with open(os.path.join(bundle, "objects", "trees.csv")) as f:
        first = f.readline().split()
    assert first[0] == '"PLACEHOLDER_TREE"' and first[2] == "10.000" and first[5:7] == ["0", "0"]
    assert len(first) == 8


def test_groves_become_forest_areas_of_the_bundle(tmp_path):
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)
    areas = _areas(bundle)

    def at(x, z):
        return [(ft, biome) for ft, biome, _, p in areas if p.contains(Point(x, z))]
    assert at(320, 320) == [("deciduous", "oak")]              # the wood on open ground
    assert at(280, 80) == [("deciduous", "oak")]               # the wood in the scrub: trees win
    assert at(240, 30) == [("scrub", "chaparral")]
    assert at(170, 220) == [("coniferous", "pine")]            # the one against the pines
    assert at(260, 200) == []                                  # 400 m2 is no grove
    rep = _budget(bundle)
    assert rep["grove_areas"] == 2 and rep["grove_trees"] > 0
    # a bush inside a new forest area, and one under a lone tree, are gone
    bushes = [(x, z) for x, z, _ in _rows(bundle, "scrub.csv")]
    assert bushes == [(390.0, 20.0)]
    assert len(_rows(bundle, "scrub_all.csv")) == 3            # the export's bushes are kept


def test_forests_and_lone_trees_add_up_to_the_one_total(tmp_path):
    in_the_scrub = [(x, z) for x in range(230, 395, 16) for z in range(20, 175, 16)]
    bundle, chm = _bundle(tmp_path, groves=False, more_crowns=in_the_scrub)
    _build(bundle, chm)
    rep = _budget(bundle)
    total = E.FOREST_TREES_PER_KM2_MAX * 0.16
    assert rep["total"] == total == 960
    lone = len(_rows(bundle, "trees.csv"))
    assert lone == rep["lone_trees"] >= len(in_the_scrub) > 0.1 * total
    # the forests, counted from the file: area x trees per ha x the written scale
    planted = _planted(bundle)
    assert planted + lone == pytest.approx(total, rel=0.01)
    assert planted + lone <= total                             # never over, by rounding either
    assert rep["forest_trees"] == pytest.approx(planted, abs=1)
    # with groves: they are paid from the scattered budget, and the sum stays,
    # counted from the files as above (a grove is counted like any forest)
    bundle2, chm2 = _bundle(tmp_path / "g")
    _build(bundle2, chm2)
    rep2 = _budget(bundle2)
    assert rep2["grove_areas"] == 2
    assert _planted(bundle2) + len(_rows(bundle2, "trees.csv")) == pytest.approx(total, rel=0.01)
    assert rep2["forest_trees"] == pytest.approx(_planted(bundle2), abs=1)
    assert rep2["forest_trees"] + rep2["lone_trees"] <= total
    assert rep2["grove_trees"] + rep2["lone_trees"] <= rep2["scattered_budget"] + 1


def test_a_grove_is_planted_and_counted_like_a_forest_of_the_same_cover(tmp_path):
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)
    areas = _areas(bundle)

    def one(x, z):
        hit = [(scale, p) for ft, _, scale, p in areas if ft != "scrub" and p.contains(Point(x, z))]
        assert len(hit) == 1
        return hit[0]
    pine_scale, _ = one(75, 200)                               # closed canopy, 6 ha
    grove_scale, grove = one(320, 320)                         # closed canopy, 0.16 ha, alone
    assert grove.area == pytest.approx(1600, rel=0.1)
    per_ha = E.FOREST_YIELD_PER_HA                             # same cover, as many trees
    assert grove_scale * per_ha["deciduous"] == pytest.approx(pine_scale * per_ha["coniferous"], rel=0.05)
    # the report's grove trees are those two small woods and the one that joined
    # the pines, by area: no more
    by_area = 3 * 1600 / 10_000 * per_ha["deciduous"] * grove_scale
    assert _budget(bundle)["grove_trees"] == pytest.approx(by_area, rel=0.1)


def test_a_small_scattered_budget_caps_the_lone_trees_and_the_forests_take_the_rest(tmp_path):
    bundle, chm = _bundle(tmp_path, groves=False)
    _build(bundle, chm, scattered=5)
    rep = _budget(bundle)
    assert rep["lone_trees"] == len(_rows(bundle, "trees.csv")) == 5
    assert rep["lone"]["candidates"] > 5
    assert rep["forest_trees"] + 5 == pytest.approx(960, rel=0.01)
    _build(bundle, chm, scattered=0)                           # none at all
    assert _rows(bundle, "trees.csv") == []
    assert _budget(bundle)["forest_trees"] == pytest.approx(960, rel=0.01)
    _build(bundle, chm, scattered=10 ** 9)                     # more than the map holds: the total
    rep = _budget(bundle)
    assert rep["scattered_budget"] == 960
    assert rep["forest_trees"] + rep["lone_trees"] <= 960 * 1.01


def test_groves_are_paid_from_the_scattered_budget_before_the_lone_trees(tmp_path):
    crowns = [(x, z) for x in range(310, 395, 16) for z in range(20, 175, 16)]
    bundle, chm = _bundle(tmp_path, more_crowns=crowns)
    _build(bundle, chm, scattered=100)
    rep = _budget(bundle)
    assert rep["grove_trees"] > 50
    assert 0 < rep["lone_trees"] == rep["lone"]["budget"] < rep["lone"]["candidates"]
    # groves and lone trees together are the scattered trees: 100, no more
    assert rep["grove_trees"] + rep["lone_trees"] == pytest.approx(100, abs=3)
    assert _planted(bundle) + rep["lone_trees"] == pytest.approx(960, rel=0.01)
    assert rep["notes"] == []
    # room for every crown: what the crowns do not use goes back to the forests
    _build(bundle, chm, scattered=600)
    rep = _budget(bundle)
    assert rep["lone_trees"] == rep["lone"]["candidates"] >= len(crowns)
    assert rep["grove_trees"] + rep["lone_trees"] < 600
    assert _planted(bundle) + rep["lone_trees"] == pytest.approx(960, rel=0.01)


def test_no_scattered_trees_means_no_groves_and_too_few_is_said(tmp_path):
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm, scattered=0)                           # 0 turns the groves off too
    rep = _budget(bundle)
    assert rep["grove_trees"] == 0 and rep["grove_areas"] == 0 and rep["lone_trees"] == 0
    at = lambda x, z: [ft for ft, _, _, p in _areas(bundle) if p.contains(Point(x, z))]  # noqa: E731
    assert at(320, 320) == [] and at(280, 80) == ["scrub"]     # open ground and scrub, as mapped
    assert _planted(bundle) == pytest.approx(960, rel=0.01)
    # a number the groves alone pass: they are planted, no lone tree is, the
    # map total holds, and the report says so
    _build(bundle, chm, scattered=20)
    rep = _budget(bundle)
    assert rep["grove_trees"] > 20 and rep["lone_trees"] == 0
    assert any("groves alone" in n for n in rep["notes"])
    assert _planted(bundle) == pytest.approx(960, rel=0.01) and _planted(bundle) <= 960


def test_lone_trees_never_take_what_the_thinnest_forest_needs(tmp_path):
    # a forest area is never thinned under FOREST_MIN_SCALE; with a scattered
    # number near the total the lone trees used to push the map over it
    crowns = [(x, z) for x in range(228, 395, 12) for z in range(16, 176, 12)]
    bundle, chm = _bundle(tmp_path, groves=False, more_crowns=crowns)
    total = E.FOREST_TREES_PER_KM2_MAX * 0.02                  # 120 trees
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS, canopy=chm,
                                       land_km2=0.02, scattered=10 ** 9)
    rep = _budget(bundle)
    lone = len(_rows(bundle, "trees.csv"))
    assert rep["total"] == rep["scattered_budget"] == total
    assert rep["lone"]["candidates"] > total                   # crowns enough to take it all
    floor = sum(p.area / 10_000 * E.forest_yield(ft) * E.FOREST_MIN_SCALE
                for ft, _, _, p in _areas(bundle) if ft != "scrub")
    assert floor > 50
    assert 0 < lone <= total - floor
    assert _planted(bundle) + lone <= total
    assert _planted(bundle) + lone == pytest.approx(total, rel=0.02)
    assert any("more than the map's tree total" in n for n in rep["notes"])
    assert any("lone trees are held" in n for n in rep["notes"])


def test_mapped_trees_stay_count_as_lone_and_keep_lidar_trees_off(tmp_path):
    bundle, chm = _bundle(tmp_path, groves=False, mapped_tree=(GOOD[1][0] + 2.0, GOOD[1][1] + 0.5))
    _build(bundle, chm)
    trees = _rows(bundle, "trees.csv")
    assert trees[0][:2] == (GOOD[1][0] + 2.0, GOOD[1][1] + 0.5)    # first, as mapped
    assert sum(np.hypot(x - GOOD[1][0], z - GOOD[1][1]) < 6 for x, z, _ in trees) == 1
    rep = _budget(bundle)
    assert rep["lone"]["osm"] == 1 and rep["lone_trees"] == len(trees)
    assert rep["lone"]["osm_in_forest"] == 0
    _build(bundle, chm, scattered=0)                           # the mapped tree stays under any cap
    assert [t[:2] for t in _rows(bundle, "trees.csv")] == [trees[0][:2]]
    assert _budget(bundle)["forest_trees"] + 1 == pytest.approx(960, rel=0.01)


def test_a_mapped_tree_inside_a_forest_stays_and_is_reported(tmp_path):
    # someone mapped that tree: it is kept where it is, counted as a lone tree
    # (so the total holds), and the report says how many stand in a forest area
    bundle, chm = _bundle(tmp_path, groves=False, mapped_tree=(50.0, 50.0))
    _build(bundle, chm)
    trees = _rows(bundle, "trees.csv")
    assert trees[0][:2] == (50.0, 50.0)
    rep = _budget(bundle)
    assert rep["lone"]["osm"] == 1 and rep["lone"]["osm_in_forest"] == 1
    forests = [p for ft, _, _, p in _areas(bundle) if ft != "scrub"]
    inside = [t for t in trees if any(f.contains(Point(t[0], t[1])) for f in forests)]
    assert inside == [trees[0]]                                # the lidar trees never are
    assert _planted(bundle) + len(trees) == pytest.approx(960, rel=0.01)


def test_every_command_gives_the_same_forests_and_trees(tmp_path, capsys):
    from biome_brain import cli
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm, scattered=250.0)                       # `run` and `bundle-full` end here
    built = _snapshot(bundle)
    assert json.loads(built["handoff/tree_budget.json"])["scattered_budget"] == 250
    assert cli.main(["enfusion", bundle, "--write"]) == 0
    assert _snapshot(bundle) == built
    assert cli.main(["trees", bundle]) == 0
    assert _snapshot(bundle) == built
    assert cli.main(["trees", bundle]) == 0                    # and again: nothing stacks
    assert _snapshot(bundle) == built
    # a new number through one command is what the other then keeps. The number:
    # room for about half the lone trees once the groves have taken their part
    # (they plant in step with the forests, which get what the scattered leave)
    rep = json.loads(built["handoff/tree_budget.json"])
    total, n = rep["total"], rep["lone_trees"]
    per_forest_tree = (250 - rep["lone"]["budget"]) / (total - 250)
    fewer_n = (n / 2 + per_forest_tree * total) / (1 + per_forest_tree)
    assert cli.main(["trees", bundle, "--scattered", "%.2f" % fewer_n]) == 0
    fewer = _snapshot(bundle)
    assert fewer != built
    assert 0 < len(_rows(bundle, "trees.csv")) < n
    assert cli.main(["enfusion", bundle, "--write"]) == 0
    assert _snapshot(bundle) == fewer
    assert cli.main(["enfusion", bundle, "--write", "--scattered", "250"]) == 0
    assert _snapshot(bundle) == built
    capsys.readouterr()


def test_a_build_without_features_has_no_lone_trees_from_any_command(tmp_path, capsys):
    from biome_brain import cli
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)                                        # a build with --features
    assert len(_rows(bundle, "trees.csv")) > 5
    # the same folder built again without the feature export: `run` and
    # `bundle-full` clear the old trees and bushes first, then run the step
    assert sorted(E.remove_old_trees(bundle)) == ["scrub.csv", "scrub_all.csv", "trees.csv",
                                                  "trees_osm.csv"]
    assert E.remove_old_trees(bundle) == []
    _build(bundle, chm)
    obj = os.path.join(bundle, "objects")
    assert sorted(os.listdir(obj)) == []                       # nothing placed, nothing left over
    rep = _budget(bundle)
    assert rep["lone_trees"] == 0 and "lone" not in rep
    assert _planted(bundle) == pytest.approx(960, rel=0.01)    # the forests get the whole total
    with open(os.path.join(bundle, "handoff", "vegetation_outlines.txt"), "rb") as f:
        built = f.read()
    # `enfusion --write` and `trees` agree with that build: no tree made up
    assert cli.main(["enfusion", bundle, "--write"]) == 0
    assert cli.main(["trees", bundle]) == 0
    assert "built without the feature export" in capsys.readouterr().out
    assert sorted(os.listdir(obj)) == []
    assert cli.main(["enfusion", bundle, "--write"]) == 0
    with open(os.path.join(bundle, "handoff", "vegetation_outlines.txt"), "rb") as f:
        assert f.read() == built
    assert _budget(bundle)["lone_trees"] == 0
    capsys.readouterr()


def test_both_builds_end_in_the_one_forest_and_tree_step():
    # `run` and `bundle-full` cannot run offline here: hold them to the call
    # the commands above share, with the profile's number, and to nothing else
    import inspect
    from biome_brain import bundle_full, pipeline
    for mod in (pipeline, bundle_full):
        src = inspect.getsource(mod)
        assert src.count("write_bundle_vegetation_outlines(") == 1, mod.__name__
        assert "scattered = scattered_setting(profile, list(area.bounds), notes)" in src, mod.__name__
        assert "scattered=scattered)" in src, mod.__name__
        assert 'if "features" not in report:' in src and "remove_old_trees(" in src, mod.__name__
        assert "outlines=False" in src, mod.__name__           # export_enfusion writes none itself
        assert "write_vegetation_outlines(" not in src.replace(
            "write_bundle_vegetation_outlines(", ""), mod.__name__


# -- the cap ---------------------------------------------------------------------

def _open_bundle(tmp_path, canopy: Canopy, size_x, size_z):
    b = tmp_path / "open"
    (b / "objects").mkdir(parents=True)
    (b / "handoff").mkdir()
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", width=size_x // 2,
                       height=size_z // 2, count=1, dtype="float32", crs=CRS,
                       transform=from_origin(LEFT, BOTTOM + size_z, 2, 2)) as ds:
        ds.write(np.full((size_z // 2, size_x // 2), 10.0, "float32"), 1)
    chm = canopy.write(tmp_path / "open.tif")
    area = BT.step_area(str(b), CRS, [LEFT, BOTTOM, LEFT + size_x, BOTTOM + size_z])
    return str(b), chm, area


def test_under_the_cap_every_district_keeps_its_best_trees(tmp_path):
    c = Canopy(750, 250)
    for i in range(10):                                        # west: ten tall crowns
        c.crown(20 + 22 * i, 100, top=20.0 + i)
    for i in range(10):                                        # middle: ten low ones
        c.crown(270 + 22 * i, 100, top=8.0 + 0.2 * i)
    for i in range(3):                                         # east: three
        c.crown(520 + 22 * i, 100, top=8.0 + 0.2 * i)
    bundle, chm, area = _open_bundle(tmp_path, c, 750, 250)
    rep = BT.place_lidar_trees(bundle, area, [], chm, 6)
    assert rep["lidar"] == 6 and rep["candidates"] == 23
    xs = sorted(x for x, _, _ in _rows(bundle, "trees.csv"))
    assert [int(x // 250) for x in xs] == [0, 0, 1, 1, 2, 2]   # not the six tallest, all west
    assert xs[:2] == [20 + 22 * 8 + 0.5, 20 + 22 * 9 + 0.5]    # the tallest two of the west
    rep = BT.place_lidar_trees(bundle, area, [], chm, 100)     # room for all: all placed
    assert rep["lidar"] == 23


def test_under_the_cap_open_country_trees_outlast_forest_edge_trees(tmp_path):
    c = Canopy(250, 250)
    forest = box(0, 0, 60, 250)
    for i in range(6):
        c.crown(68, 20 + 40 * i, top=25.0)                     # tall, 8 m from the forest
    for i in range(4):
        c.crown(180, 30 + 50 * i, top=8.0)                     # low, out in the open
    bundle, chm, area = _open_bundle(tmp_path, c, 250, 250)
    blocks = [{"type": "coniferous", "local": forest}]
    rep = BT.place_lidar_trees(bundle, area, blocks, chm, 4)
    assert rep["lidar"] == 4 and rep["open_country"] == 4
    assert all(x > 150 for x, _, _ in _rows(bundle, "trees.csv"))
    rep = BT.place_lidar_trees(bundle, area, blocks, chm, 7)   # then the edge trees
    assert rep["lidar"] == 7 and rep["open_country"] == 4


def test_under_the_cap_a_square_of_forest_edge_trees_keeps_its_turn(tmp_path):
    # open-country trees go first inside each square, not across the whole map:
    # a district whose lone trees all stand by a forest is not emptied
    c = Canopy(500, 250)
    for i in range(8):
        c.crown(30 + 25 * i, 120, top=9.0 + 0.1 * i)           # west square: out in the open
    forest = box(440, 0, 500, 250)
    for i in range(6):
        c.crown(430, 20 + 40 * i, top=12.0 + 0.1 * i)          # east square: 10 m from the forest
    bundle, chm, area = _open_bundle(tmp_path, c, 500, 250)
    blocks = [{"type": "coniferous", "local": forest}]
    rep = BT.place_lidar_trees(bundle, area, blocks, chm, 4)
    assert rep["lidar"] == 4 and rep["candidates"] == 14 and rep["open_country"] == 2
    xs = sorted(x for x, _, _ in _rows(bundle, "trees.csv"))
    assert [int(x // 250) for x in xs] == [0, 0, 1, 1]


def test_a_lone_tree_stands_on_the_ground_under_it(tmp_path):
    # a lidar tree is on a 1 m cell, off the centre of its 2 m terrain cell: its
    # height is read between the cells, not from the nearest one
    c = Canopy(250, 250).crown(100, 100).crown(60, 180)
    bundle, chm, area = _open_bundle(tmp_path, c, 250, 250)
    slope = (np.arange(125) * 2.0 + 1.0)[None, :] * 0.8 + np.zeros((125, 1))   # 0.8 m up per m east
    with rasterio.open(os.path.join(bundle, "heightmap.tif"), "r+") as ds:
        ds.write(slope.astype("float32"), 1)
    BT.place_lidar_trees(bundle, area, [], chm, 10)
    with open(os.path.join(bundle, "objects", "trees.csv")) as f:
        got = sorted((float(v[1]), float(v[2])) for v in (ln.split() for ln in f))
    assert [x for x, _ in got] == [60.5, 100.5]
    for x, y in got:
        assert y == pytest.approx(0.8 * x, abs=0.01)           # the nearest cell would be 0.4 m off


def test_the_road_mask_reads_a_big_maps_png(tmp_path, monkeypatch):
    # Pillow refuses a PNG of over 179 million pixels (a 27 km map at 2 m) unless
    # it is opened as this tool's own file; the road paint was not
    import PIL.Image
    bundle, chm = _bundle(tmp_path)
    bed = np.zeros((SIZE // 2, SIZE // 2), "uint8")
    bed[:, 105] = 255                                          # the road of roads.layer, painted
    PIL.Image.fromarray(bed).save(os.path.join(bundle, "handoff", "surface_road_bed.png"))
    monkeypatch.setattr(PIL.Image, "MAX_IMAGE_PIXELS", 100)    # every mask here is "too big"
    _build(bundle, chm)
    assert _budget(bundle)["lone"]["dropped"]["on a road"] >= 1
    assert PIL.Image.MAX_IMAGE_PIXELS == 100


def test_the_ground_tests_run_once_for_groves_and_lone_trees(tmp_path, monkeypatch):
    bundle, chm = _bundle(tmp_path)
    calls = []
    real = BT.tree_ground
    monkeypatch.setattr(BT, "tree_ground", lambda *a, **k: calls.append(1) or real(*a, **k))
    _build(bundle, chm)
    assert len(calls) == 1
    assert len(_rows(bundle, "trees.csv")) > 5


# -- the numbers -----------------------------------------------------------------

def test_tree_total_and_scattered_budget():
    assert E.tree_total(None) == E.FOREST_TREE_BUDGET == 60_000
    assert E.scattered_budget(60_000) == 6_000                 # a tenth, as the cap was before
    assert E.scattered_budget(60_000, 120_000) == 60_000       # never more than the map holds
    # scales are written to 3 decimals; cut off, they can only plant less
    areas = [("coniferous", 0.37, 10_000.0 * i) for i in range(1, 40)]
    for budget in (20_000, 50_000, 123_456):
        down = E.forest_density_scale(areas, budget, {}, down=True)
        assert E.expected_forest_trees(areas, down) <= budget
        assert E.expected_forest_trees(areas, down) == pytest.approx(budget, rel=0.02)
    assert E.scattered_budget(1_120_704, 120_000) == 120_000
    assert E.scattered_budget(60_000, 0) == 0
    assert E.forest_budget(60_000, 6_000) == 54_000
    assert E.forest_budget(0, 500) == 0                        # no limit stays no limit
    assert E.forest_budget(100, 500) == 1
    # the factor that makes a list of (trees at scale 1, share) plant a budget
    trees = [(1000.0, 1.0), (2000.0, 0.5)]
    assert E._density_factor(trees, 5000) == 1.0               # they fit
    f = E._density_factor(trees, 500)
    assert E._planted(trees, f) == pytest.approx(500, rel=1e-6)


def test_tree_total_with_lidar_is_per_km2_of_land(tmp_path):
    chm = Canopy(20, 20).write(tmp_path / "c.tif")
    assert E.tree_total(chm, 2.5) == 15_000
    assert E.tree_total(chm, None, [0, 0, 2000, 1000]) == 12_000
    assert E.tree_total(str(tmp_path / "missing.tif"), 2.5) == 60_000


_PROFILE = """\
profile: t
sources: {}
biomes:
  annual_grassland: {kind: grass, weight: 0.0, when: null}
fallback: {biome: annual_grassland}
output: %s
"""


def _profile(tmp_path, output):
    p = tmp_path / "p.yaml"
    p.write_text(_PROFILE % output)
    return load_profile(str(p))


def test_profile_scattered_trees_is_a_validated_number(tmp_path):
    assert E.scattered_setting(_profile(tmp_path, "{}")) is None
    assert E.scattered_setting(_profile(tmp_path, "{scattered_trees: 120000}")) == 120_000
    assert E.scattered_setting(_profile(tmp_path, "{scattered_trees: 0}")) == 0
    for bad in ("-5", "many", "true", ".nan", "[1, 2]"):
        with pytest.raises(ProfileError, match="scattered_trees"):
            _profile(tmp_path, "{scattered_trees: %s}" % bad)
    here = os.path.dirname(os.path.abspath(__file__))
    big = load_profile(os.path.join(here, "..", "profiles", "point-sur-20k.yaml"))
    assert big.output["scattered_trees"] == 120_000


def test_scattered_trees_is_a_count_not_a_share_and_finite(tmp_path, capsys):
    from biome_brain import cli
    from biome_brain.profile import scattered_count
    for bad in ("0.1", "0.5", ".inf", "-.inf", "-0.5"):
        with pytest.raises(ProfileError, match="scattered_trees"):
            _profile(tmp_path, "{scattered_trees: %s}" % bad)
    with pytest.raises(ProfileError, match="not a share"):
        _profile(tmp_path, "{scattered_trees: 0.1}")
    assert E.scattered_setting(_profile(tmp_path, "{scattered_trees: 1e6}")) == 1_000_000   # YAML text
    assert E.scattered_setting(_profile(tmp_path, "{scattered_trees: 120_000}")) == 120_000
    assert E.scattered_setting(_profile(tmp_path, "{scattered_trees: -0.0}")) == 0
    assert scattered_count("9646") == 9646 and scattered_count(1.5) == 1.5
    # the command line takes the same numbers only, and records nothing else
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)
    before = _snapshot(bundle)
    for cmd in (["trees", bundle], ["enfusion", bundle, "--write"]):
        for bad in ("-5", "nan", "inf", "0.5", "many"):
            with pytest.raises(SystemExit):
                cli.main(cmd + ["--scattered", bad])
    assert _snapshot(bundle) == before
    assert E._scattered_setting(os.path.join(bundle, "handoff")) == 300
    capsys.readouterr()


_BIG_MAP = """\
profile: t
aoi: {crs: "EPSG:32610", bounds_utm: [600000, 4000000, 620000, 4020000]}
sources: {canopy: {path: %s}}
biomes:
  annual_grassland: {kind: grass, weight: 0.0, when: null}
fallback: {biome: annual_grassland}
output: {scattered_trees: 120000}
"""


def test_a_number_for_the_whole_lidar_map_is_not_used_where_it_does_not_fit(tmp_path):
    chm = Canopy(20, 20).write(tmp_path / "c.tif").replace("\\", "/")
    whole = [600000, 4000000, 620000, 4020000]
    window = [605000, 4005000, 610000, 4009000]                # 5% of the map
    p = tmp_path / "big.yaml"
    p.write_text(_BIG_MAP % chm)
    prof = load_profile(str(p))
    assert E.scattered_setting(prof) == E.scattered_setting(prof, whole) == 120_000
    assert E.lone_tree_cap(prof, 186.8, whole) == 120_000      # of 1.12 million
    notes: list = []
    assert E.scattered_setting(prof, window, notes) is None    # a window: a tenth of its own total
    assert len(notes) == 1 and "window" in notes[0]
    assert E.lone_tree_cap(prof, 15.0, window) == 9_000        # not the window's whole 90,000
    # the same profile on a PC without the lidar raster: the 60,000-tree total,
    # and 6,000 lone trees as on any map without lidar, not all 60,000
    p.write_text(_BIG_MAP % (str(tmp_path / "missing.tif").replace("\\", "/")))
    prof = load_profile(str(p))
    notes = []
    assert E.scattered_setting(prof, whole, notes) is None
    assert len(notes) == 1 and "missing" in notes[0]
    assert E.lone_tree_cap(prof, 186.8, whole) == 6_000
    assert E.lone_tree_cap(prof, None) == 6_000


def test_lone_tree_cap_of_a_profile(tmp_path):
    assert E.lone_tree_cap(_profile(tmp_path, "{}"), None) == 6_000
    assert E.lone_tree_cap(_profile(tmp_path, "{}"), 3.0) == 6_000        # no lidar: per map
    assert E.lone_tree_cap(_profile(tmp_path, "{scattered_trees: 900}"), None) == 900
    assert E.lone_tree_cap(_profile(tmp_path, "{scattered_trees: 90000}"), None) == 60_000


# -- no lidar: as before, but one total ------------------------------------------

def test_without_lidar_the_trees_are_untouched_and_come_out_of_the_map_budget(tmp_path, capsys):
    hoff, obj = tmp_path / "handoff", tmp_path / "objects"
    hoff.mkdir()
    obj.mkdir()
    bounds = [LEFT, BOTTOM, LEFT + 2000, BOTTOM + 2000]
    gpd.GeoDataFrame({"forest_type": ["coniferous"], "density_class": [3], "biome": ["pine"]},
                     geometry=[box(LEFT, BOTTOM, LEFT + 2000, BOTTOM + 1800)],     # 360 ha
                     crs=CRS).to_file(hoff / "biome_forests.geojson", driver="GeoJSON")
    (tmp_path / "manifest.json").write_text(json.dumps({"crs": CRS, "grid": {"bounds": bounds}}))
    rows = "".join('"PLACEHOLDER_TREE" %.3f 10.000 1900.000 0.000 0 0 1\n' % (10 + 0.5 * i)
                   for i in range(3000))
    (obj / "trees.csv").write_text(rows)
    (obj / "trees_osm.csv").write_text("")
    (obj / "scrub.csv").write_text('"PLACEHOLDER_BUSH_A" 5.000 10.000 5.000 0.000 0 0 1\n')

    assert E.write_bundle_vegetation_outlines(str(tmp_path)) == 1
    assert (obj / "trees.csv").read_text() == rows              # not re-placed, not thinned
    assert not (obj / "scrub_all.csv").exists()                # bushes left alone
    assert (obj / "scrub.csv").read_text().count("\n") == 1
    rep = _budget(str(tmp_path))
    assert rep["source"] == "imagery" and "lone" not in rep and "grove_trees" not in rep
    assert rep["total"] == 60_000 and rep["scattered_budget"] == 6_000
    assert rep["lone_trees"] == 3000
    planted = sum(p.area / 10_000 * E.forest_yield(ft) * scale
                  for ft, _, scale, p in _areas(str(tmp_path)) if ft != "scrub")
    assert planted + 3000 == pytest.approx(60_000, rel=0.01)
    assert rep["notes"] == []
    # `enfusion --write --scattered N` cannot find or thin trees without lidar:
    # it says so and changes nothing (`trees --scattered N` is the command)
    from biome_brain import cli
    (tmp_path / "heightmap.asc").write_text(
        "ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1000\nNODATA_value -9999\n1 1\n1 1\n")
    before = ((hoff / "vegetation_outlines.txt").read_bytes(), (hoff / "tree_budget.json").read_bytes())
    assert cli.main(["enfusion", str(tmp_path), "--write", "--scattered", "50"]) == 1
    assert "needs a bundle built with a lidar canopy" in capsys.readouterr().out
    assert ((hoff / "vegetation_outlines.txt").read_bytes(),
            (hoff / "tree_budget.json").read_bytes()) == before
    assert E._scattered_setting(str(hoff)) is None
    # more lone trees than the total leaves room for beside the forests at
    # their lowest density: the report says the map is over its total
    (obj / "trees.csv").write_text("".join(
        '"PLACEHOLDER_TREE" %.3f 10.000 1900.000 0.000 0 0 1\n' % (10 + 0.03 * i)
        for i in range(58_000)))
    E.write_bundle_vegetation_outlines(str(tmp_path))
    rep = _budget(str(tmp_path))
    assert rep["forest_trees"] == 360 * 700 * E.FOREST_MIN_SCALE == 5_040
    assert rep["forest_trees"] + rep["lone_trees"] > 60_000
    assert len(rep["notes"]) == 1 and "more than its total" in rep["notes"][0]
    # without any lone tree the forests get the whole budget, as they always did
    (obj / "trees.csv").write_text("")
    E.write_bundle_vegetation_outlines(str(tmp_path))
    planted = sum(p.area / 10_000 * E.forest_yield(ft) * scale
                  for ft, _, scale, p in _areas(str(tmp_path)) if ft != "scrub")
    assert planted == pytest.approx(60_000, rel=0.01)
    assert _budget(str(tmp_path))["notes"] == []
    capsys.readouterr()


# -- the build's report ------------------------------------------------------------

def test_the_build_report_and_manifest_take_the_lidar_tree_counts(tmp_path):
    from biome_brain import manifest
    bundle, chm = _bundle(tmp_path)
    _build(bundle, chm)
    n = len(_rows(bundle, "trees.csv"))
    left = len(_rows(bundle, "scrub.csv"))
    assert n > 5 and left == 1
    # what the feature export reported before the step ran: mapped trees only
    report = {"features": {"counts": {"trees": 0, "scrub_bushes": 3, "water_polygons": 0,
                                      "waterways": 0, "locations": 0},
                           "tree_sources": {"osm_points": 0, "osm_rows": 0, "satellite_canopy": 0}}}
    budget = E.tree_budget_report(bundle, report)
    assert budget == _budget(bundle) and report["tree_budget"] == budget
    counts = report["features"]["counts"]
    assert counts["trees"] == n
    assert counts["scrub_bushes"] == 3 and counts["bushes_left"] == left   # 2 made way for trees
    assert report["features"]["tree_sources"]["lidar_canopy"] == n
    assert report["features"]["tree_sources"]["lidar_canopy_found"] == budget["lone"]["candidates"]
    layers, empty = manifest._layers(report)
    trees = [lyr for lyr in layers if lyr["layer"] == "trees"]
    assert trees == [{"layer": "trees", "file": "objects/trees.csv", "count": n,
                      "source": "OSM/lidar"}]
    assert "trees" not in empty
    assert E.tree_budget_report(str(tmp_path / "nowhere"), {}) == {}


# -- conifers only under tall crowns, and each type's own yield -----------------

def _redwoods(tmp_path, tops=()):
    """The bundle of _bundle with its pines mapped as redwood: tall crowns in the
    south half of them, 8 m trees in the north half, a small low patch in the south."""
    bundle, _ = _bundle(tmp_path, groves=False)
    p = os.path.join(bundle, "handoff", "biome_forests.geojson")
    veg = gpd.read_file(p)
    veg.loc[veg["forest_type"] == "coniferous", ["forest_type", "biome"]] = ["redwood", "redwood"]
    veg.to_file(p, driver="GeoJSON")
    c = Canopy()
    c.block(0, 0, 150, 200, top=10.0).block(0, 200, 150, 400, top=8.0)
    for x in range(10, 150, 12):
        for z in range(10, 200, 12):
            if not (60 < x < 100 and 60 < z < 100):            # 1,600 m2 without a tall one
                c.crown(x, z, radius=4.0, top=30.0)
    chm = c.write(tmp_path / "red.tif")
    return bundle, chm


def test_conifers_stand_only_where_the_lidar_shows_tall_crowns(tmp_path):
    bundle, chm = _redwoods(tmp_path)
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS, canopy=chm,
                                       land_km2=1.0, scattered=1000)
    areas = _areas(bundle)

    def at(x, z):
        return [ft for ft, _, _, p in areas if p.contains(Point(x, z))]
    assert at(75, 40) == ["redwood"] and at(75, 320) == ["low_oak"]
    assert at(80, 80) == ["redwood"]                           # a small gap makes no area
    assert sum(biome == "redwood" for _, biome, *_ in areas) == 2
    low = next(p for ft, _, _, p in areas if ft == "low_oak" and p.contains(Point(75, 320)))
    edge = [z for x, z in low.exterior.coords if 10 < x < 140 and z < 300]
    assert max(edge) - min(edge) > 6                           # ragged, not ruled
    # a map in strips, or the same ground in another window, splits the same way
    whole = E.low_canopy(chm, BOUNDS)
    assert (E.low_canopy(chm, BOUNDS, strip_rows=37) == whole).all()


def test_what_a_redwood_generator_cannot_plant_stands_on_the_crown_tops(tmp_path):
    bundle, chm = _redwoods(tmp_path)
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS, canopy=chm,
                                       land_km2=1.0, scattered=1000)
    rep = _budget(bundle)
    red = rep["by_type"]["redwood"]
    assert red["generator_trees"] == pytest.approx(red["ha"] * 150, rel=0.05)     # full, no more
    with open(os.path.join(bundle, "objects", "trees.csv")) as f:
        rows = [ln.split('"')[1:] for ln in f]
    spruce = [(float(r[1].split()[0]), float(r[1].split()[2]), float(r[1].split()[6]))
              for r in rows if "t_picea_abies_3" in r[0]]
    broad = [ln for ln in rows if "t_carpinus_betulus_3s" in ln[0]]
    assert len(spruce) + len(broad) == red["crown_trees"] == rep["lone"]["crown_trees"]["redwood"] > 80
    assert all(x < 150 and z < 215 for x, z, _ in spruce)
    assert sum(1.0 < s < 1.25 for *_, s in spruce) > 80        # the 30 m crowns on a 27 m model
    assert len(broad) > 100                                    # the 10 m roof between them
    # a map whose total thins the forest under its yield needs none of them
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS, canopy=chm,
                                       land_km2=0.1, scattered=10)
    assert _budget(bundle)["by_type"]["redwood"]["crown_trees"] == 0


def test_each_forest_type_is_counted_by_its_own_yield():
    areas = [("redwood", 0.3, 10_000.0), ("mixed", 0.3, 10_000.0), ("coniferous", 0.3, 10_000.0)]
    scales = E.forest_density_scale(areas, 0.0, {})
    for (ft, share, _), s in zip(areas, scales):
        assert s * E.forest_yield(ft) == pytest.approx(share * E.FOREST_TREES_PER_HA, rel=0.01)
    assert E.forest_density_scale([("redwood", 0.9, 10_000.0)], 0.0, {}) == [1.0]


def test_the_plugin_knows_every_forest_type():
    src = os.path.join(os.path.dirname(__file__), "..", "enfusion", "scripts", "WorkbenchGame",
                       "BiomeBrain", "BB_Features.c")
    text = open(src, encoding="utf-8").read()
    default = text[text.index("protected string DefaultForestPrefab"):text.index("protected array<string> Hornbeams")]
    for ft in E.TREE_FOREST_TYPES:
        assert f'forestType == "{ft}"' in default
        assert ft in E._LEAF_TYPE and ft in E.FOREST_YIELD_PER_HA


def test_deciduous_crowns_cover_what_the_lidar_shows():
    share = E.cover_share(0.31, 55.0)
    per_m2 = share * E.FOREST_TREES_PER_HA / 10_000
    assert 1 - np.exp(-per_m2 * 55.0) == pytest.approx(0.31, abs=1e-6)
    assert E.cover_share(0.0, 55.0) == 0 and E.cover_share(1.0, 55.0) <= 1


def test_a_redwood_roof_is_filled_between_its_tops(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    from scipy.spatial import cKDTree
    from shapely.geometry import box
    from biome_brain import crownfill
    chm = np.zeros((200, 200), "uint8")
    chm[20:180, 20:180] = 30                      # a flat roof of 15 m, half metres
    chm[100:140, 20:180] = 4                      # a gap with brush of 2 m
    path = str(tmp_path / "chm.tif")
    with rasterio.open(path, "w", driver="GTiff", height=200, width=200, count=1, dtype="uint8", nodata=255,
                       crs="EPSG:26910", transform=from_origin(5000, 7200, 1, 1)) as ds:
        ds.write(chm, 1)
    blocks = [{"type": "redwood", "local": box(0, 0, 100, 200)}, {"type": "mixed", "local": box(100, 0, 200, 200)}]
    x, z, h, b = crownfill.fill(path, (5000, 7000, 5200, 7200), blocks, [0], [50.0], [150.0], [20.0])
    assert len(x) > 200 and set(b) == {0} and np.all(h == 15)
    assert x.min() > 19 and x.max() < 100 and not ((z > 61) & (z < 99)).any()
    d = cKDTree(np.c_[x, z]).query(np.c_[x, z], k=2)[0][:, 1]
    assert d.min() >= 0.27 * 15 - 1e-6 and np.hypot(x - 50, z - 150).min() >= 4
    got = crownfill.tops_of(blocks, [0], [50.0, 60.0, 150.0], [150.0] * 3, [20.0, 4.0, 20.0], [-1, -1, -1])
    assert list(got) == [0, -1, -1]


def test_no_rowan_anywhere():
    """Its red berries fit no tree of the Californian coast."""
    import glob
    root = os.path.join(os.path.dirname(__file__), "..")
    files = [f for pat in ("src/biome_brain/*.py", "enfusion/scripts/**/*.c", "placements/**/*.csv", "profiles/*.yaml")
             for f in glob.glob(os.path.join(root, pat), recursive=True) if not f.endswith("model_feet.py")]
    assert len(files) > 50
    assert [f for f in files if "sorbus" in open(f, encoding="utf-8").read().lower()] == []


def test_no_forest_area_reaches_into_a_house(tmp_path):
    """The generators know no houses: the building outlines that got a model, the
    structures placed by hand and their door spaces are cut out of the areas."""
    bundle, _ = _bundle(tmp_path, groves=False)
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS)
    wood = max((a for a in _areas(bundle) if a[0] != "scrub"), key=lambda a: a[3].area)[3]
    c = wood.representative_point()
    def at(p, dx=0):
        return box(p.x + dx - 5, p.y - 4, p.x + dx + 5, p.y + 4)
    from shapely import affinity
    grid = lambda g: affinity.translate(g, BOUNDS[0], BOUNDS[1])          # noqa: E731
    house, empty, hand, door = at(c), at(c, 30), at(c, -30), at(c, -42)
    gpd.GeoDataFrame({"placed": [True, False]}, geometry=[grid(house), grid(empty)], crs=CRS).to_file(
        os.path.join(bundle, "objects", "buildings.geojson"), driver="GeoJSON")
    gpd.GeoDataFrame({"structure": [True, False], "door": [False, True]}, geometry=[grid(hand), grid(door)],
                     crs=CRS).to_file(os.path.join(bundle, "objects", "handplaced.geojson"), driver="GeoJSON")
    E.write_bundle_vegetation_outlines(bundle, crs=CRS, bounds=BOUNDS)
    import shapely
    now = shapely.union_all([a[3] for a in _areas(bundle)])
    assert now.distance(house) > 2 and now.distance(hand) > 2
    assert now.intersection(door).area < 0.5
    assert now.intersection(empty).area == pytest.approx(wood.intersection(empty).area, abs=1)
