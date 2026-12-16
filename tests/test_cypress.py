"""Cypress rows by the sea (cypress.py) and the tiled photo (phototiles.py):
a small coast, 300 x 300 cells of 2 m. The sea is the west 160 m, a terrace at
20 m the rest."""
import json
import os

import numpy as np
import pytest
import rasterio
import rasterio.crs
from PIL import Image
from rasterio.transform import from_origin

from biome_brain import bundle_trees as BT
from biome_brain import cypress as C
from biome_brain import enfusion as E
from biome_brain import groundedges as GE
from biome_brain.area import TerrainArea
from biome_brain.objects import write_object_csv
from biome_brain.phototiles import PhotoTiles

N, CELL, SIZE, SHORE = 300, 2.0, 600, 160
LEFT, BOTTOM = 598000.0, 4027000.0
CRS = rasterio.crs.CRS.from_epsg(26910)
FIELD, CYPRESS, WILLOW = (120, 135, 90), (48, 58, 45), (68, 95, 60)


def _area():
    return TerrainArea(crs=CRS, transform=from_origin(LEFT, BOTTOM + SIZE, CELL, CELL),
                       cell_m=CELL, rows=N, cols=N)


ROW = [(300.5, 100.5 + 8 * k, 16.0) for k in range(12)]          # x, z, height: a windbreak
WET = [(250.5 + 8 * k, 400.5, 14.0) for k in range(10)]          # willows, as near to the sea
FAR = [(560.5, 100.5 + 8 * k, 16.0) for k in range(12)]          # 400 m from the sea
ONE = [(220.5, 300.5, 12.0)]                                     # a single dark crown


def _bundle(tmp_path, *, floor="sage_scrub", sea=0.6):
    area = _area()
    b = tmp_path / "b"
    (b / "handoff").mkdir(parents=True)
    (b / "objects").mkdir()
    dem = np.full(area.shape, 20.0, "float32")
    dem[:, :SHORE // 2] = sea
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", height=N, width=N, count=1,
                       dtype="float32", crs=CRS, transform=area.transform) as ds:
        ds.write(dem, 1)
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {N}\nnrows {N}\nxllcorner {LEFT}\nyllcorner {BOTTOM}\ncellsize 2\n"
                "NODATA_value -9999\n")
        np.savetxt(f, dem, fmt="%.2f")
    photo = np.zeros((SIZE, SIZE, 3), "uint8") + np.array(FIELD, "uint8")
    chm = np.zeros((SIZE, SIZE), "float32")
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]
    for trees, rgb in ((ROW, CYPRESS), (WET, WILLOW), (FAR, CYPRESS), (ONE, CYPRESS)):
        for x, z, h in trees:
            d = np.hypot(xx + 0.5 - x, SIZE - yy - 0.5 - z)
            chm = np.maximum(chm, np.where(d < 4.5, h * (1 - (d / 9.0) ** 2), 0))
            photo[d < 4.5] = rgb
    Image.fromarray(photo).save(b / "satellite_map.png")
    canopy = str(tmp_path / "chm.tif")
    with rasterio.open(canopy, "w", driver="GTiff", height=SIZE, width=SIZE, count=1, dtype="uint8",
                       crs=CRS, transform=from_origin(LEFT, BOTTOM + SIZE, 1.0, 1.0), nodata=255) as ds:
        ds.write(np.round(chm * 2).astype("uint8"), 1)
    masks = {"grass": np.ones(area.shape, bool), floor: np.ones(area.shape, bool)}
    for n, m in masks.items():
        Image.fromarray(np.where(m, 255, 0).astype("uint8"), mode="L").save(b / "handoff" / f"surface_{n}.png")
    (b / "handoff" / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(masks)))
    (b / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:26910", "sea_level_m": 0.0,
        "grid": {"rows": N, "cols": N, "cell_m": CELL, "bounds": list(area.bounds)}}))
    E._record_forest_inputs(str(b / "handoff"), canopy, 0.2)
    return str(b), area, canopy


def _find(bundle, area, canopy, **s):
    return C.find(bundle, area, canopy, {**C.DEFAULTS, **s})


def _near(trees, places, reach=2.5):
    t = np.array(trees, float).reshape(-1, 3)
    return sum(bool(len(t)) and np.hypot(t[:, 0] - x, t[:, 1] - z).min() <= reach for x, z, _h in places)


@pytest.mark.parametrize("sea", [0.6, 1.1, -20.0])
def test_a_dark_row_by_the_sea_is_found_and_nothing_else(tmp_path, sea):
    got = _find(*_bundle(tmp_path, sea=sea))
    assert _near(got, ROW) == len(ROW) and len(got) <= len(ROW) + 2
    assert _near(got, WET) == _near(got, FAR) == _near(got, ONE) == 0
    assert all(abs(h - 16) <= 1 for _x, _z, h in got)


def test_the_closed_dark_roof_round_a_stand_is_filled(tmp_path):
    b, area, canopy = _bundle(tmp_path)
    photo = np.array(Image.open(os.path.join(b, "satellite_map.png")))
    with rasterio.open(canopy, "r+") as ds:
        chm = ds.read(1)

        def roof(x0, x1, z0, z1, rgb):      # a wind-shorn roof of 5 m, without a top
            at = np.s_[SIZE - z1:SIZE - z0, x0:x1]
            chm[at] = np.maximum(chm[at], 10)
            photo[at] = rgb
        roof(302, 318, 100, 190, CYPRESS)   # beside the row, dark
        roof(318, 324, 100, 190, WILLOW)    # joins it, but is not dark
        roof(330, 345, 100, 190, CYPRESS)   # dark, but out of reach
        roof(240, 270, 250, 280, CYPRESS)   # dark, on its own, no top near
        ds.write(chm, 1)
    Image.fromarray(photo).save(os.path.join(b, "satellite_map.png"))
    t = np.array(_find(b, area, canopy))
    assert _near(t, ROW) == len(ROW)
    roofed = t[(t[:, 0] > 306) & (t[:, 0] < 318)]
    assert len(roofed) >= 20 and np.all(np.abs(roofed[:, 2] - 5) <= 1)
    assert not (t[:, 0] > 319).any() and not (t[:, 1] > 200).any()
    d = np.hypot(*(t[:, None, :2] - t[None, :, :2]).transpose(2, 0, 1)) + np.eye(len(t)) * 99
    assert d.min() >= C.GAP_MIN_M - 0.1


@pytest.mark.parametrize("floor, rgb, some", [
    ("pine_floor", (90, 95, 80), True), ("sage_scrub", (90, 95, 80), False), ("pine_floor", (165, 150, 130), False)])
def test_where_the_map_says_cypress_the_roof_may_be_lighter(tmp_path, floor, rgb, some):
    b, area, canopy = _bundle(tmp_path, floor=floor)
    photo = np.array(Image.open(os.path.join(b, "satellite_map.png")))
    with rasterio.open(canopy, "r+") as ds:
        chm = ds.read(1)
        at = np.s_[SIZE - 190:SIZE - 100, 302:340]
        chm[at], photo[at] = np.maximum(chm[at], 10), rgb
        ds.write(chm, 1)
    Image.fromarray(photo).save(os.path.join(b, "satellite_map.png"))
    t = np.array(_find(b, area, canopy))
    assert (t[:, 0] > 330).any() == some


def test_mapped_redwood_stays_redwood(tmp_path):
    assert _find(*_bundle(tmp_path, floor="redwood_floor")) == []


def test_a_bridge_and_its_shadow_are_no_trees(tmp_path, monkeypatch):
    from shapely.geometry import LineString
    from biome_brain import roadlayer
    b = _bundle(tmp_path)
    (tmp_path / "b" / "roads.layer").write_text("")
    for bridge in (False, True):
        monkeypatch.setattr(roadlayer, "culvert_roads", lambda *_a: [
            {"line": LineString([(305, 60), (305, 220)]), "bridge": bridge}])
        assert (_near(_find(*b), ROW) == 0) == bridge


def test_a_eucalyptus_grove_is_too_tall(tmp_path, monkeypatch):
    b = _bundle(tmp_path)
    monkeypatch.setattr(C, "TOP_M", 15.0)                # the row is 16 m tall
    assert _near(_find(*b), ROW) == 0


def test_a_dark_sea_cliff_grows_no_cypress(tmp_path):
    bundle, area, canopy = _bundle(tmp_path)
    with rasterio.open(f"{bundle}/heightmap.tif", "r+") as ds:
        dem = ds.read(1)
        flat = dem.copy()
        x = np.arange(N - SHORE // 2) * CELL
        ds.write(flat + np.r_[np.zeros(SHORE // 2), x * 0.7][None].astype("float32"), 1)      # 35 degrees
    assert _near(_find(bundle, area, canopy, up_m=900.0), ROW) == len(ROW)     # as dark as a cypress
    assert _near(_find(bundle, area, canopy, up_m=900.0, dark=60.0), ROW) == 0
    with rasterio.open(f"{bundle}/heightmap.tif", "r+") as ds:
        ds.write(flat + np.r_[np.zeros(SHORE // 2), x * 2.5][None].astype("float32"), 1)      # 68 degrees
    assert _find(bundle, area, canopy, up_m=900.0) == []


def test_a_pool_is_not_the_sea(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "SEA_MIN_M2", 200_000.0)
    assert _find(*_bundle(tmp_path)) == []


def test_squares_of_any_size_find_the_same_trees(tmp_path, monkeypatch):
    b = _bundle(tmp_path)
    want = _find(*b)
    monkeypatch.setattr(C, "BLOCK", 64)
    assert _find(*b) == want


def test_the_neighbours_vote():
    x = np.arange(8) * 8.0
    z, h = np.zeros(8), np.full(8, 12.0)
    dark = np.ones(8, bool)
    dark[3] = False                                  # a sunlit crown in a dark row
    assert C.stands(x, z, h, dark).all()
    assert not C.stands(x, z, h, ~dark).any()        # a shadow in a light wood
    assert not C.stands(x, z, np.full(8, 7.0), np.ones(8, bool)).any()      # brush, no tree


def test_the_ground_is_painted_and_taken_out_again(tmp_path):
    bundle, area, _c = _bundle(tmp_path)
    rep = GE.write_ground_edges(bundle, area, {"coast_cypress": True})
    assert rep is not None
    trees, mask = C.read_zone(bundle, area.shape)
    assert _near(trees, ROW) == len(ROW)
    row = [(N - 1 - int(z / CELL), int(x / CELL)) for x, z, _h in ROW]
    assert all(mask[r, c] for r, c in row) and mask.mean() < 0.05
    names = [lyr["surface"] for lyr in json.load(open(f"{bundle}/handoff/surface_layers.json"))["layers"]]
    assert names == ["grass", "sage_scrub", C.SURFACE]
    GE.write_ground_edges(bundle, area, {"coast_cypress": True})        # twice is the same
    assert C.read_zone(bundle, area.shape)[0] == trees
    GE.write_ground_edges(bundle, area, {})
    assert not os.path.exists(f"{bundle}/handoff/{C.MASK_PNG}")
    assert C.read_zone(bundle, area.shape) == ([], None)


def test_one_pine_per_crown_as_tall_as_the_crown_and_no_bush_below(tmp_path):
    bundle, area, _c = _bundle(tmp_path)
    GE.write_ground_edges(bundle, area, {"coast_cypress": True})
    trees, mask = C.read_zone(bundle, area.shape)
    other = {"prefab": "PLACEHOLDER_TREE", "x": 400.0, "y": 20.0, "z": 500.0, "yaw": 0.0, "scale": 1.0}
    write_object_csv([other], f"{bundle}/objects/trees.csv")
    bush = {"prefab": "PLACEHOLDER_BUSH_A", "y": 20.0, "yaw": 0.0, "scale": 1.0}
    write_object_csv([{**bush, "x": 301.0, "z": 120.0}, {**bush, "x": 420.0, "z": 120.0}],
                     f"{bundle}/objects/scrub.csv")
    rep = C.write_cypress_trees(bundle, area, trees, mask)
    rows = BT._read_rows(f"{bundle}/objects/trees.csv")
    assert rows[0]["prefab"] == "PLACEHOLDER_TREE" and len(rows) == rep["trees"] + 1
    assert rep["trees"] == len(trees) and rep["bushes_removed"] == 1
    high = {m[0]: m[1] for m in C.MODELS.values()}
    assert all(abs(high[r["prefab"]] * r["scale"] - 16) <= 1 for r in rows[1:])
    assert all(abs(r["y"] - 20) < 0.1 for r in rows)
    assert [b["x"] for b in BT._read_rows(f"{bundle}/objects/scrub.csv")] == [420.0]


def test_every_model_is_known_to_the_seating_step():
    from biome_brain.model_feet import FEET
    for prefab, high, _half, _low in C.MODELS.values():
        assert FEET[prefab][0] == "tree" and abs(FEET[prefab][1] - high) < 0.15


@pytest.mark.parametrize("h", [6.0, 10.0, 14.0, 20.0, 28.0])
def test_no_bough_lies_across_a_road(h):
    for d in (1.0, 2.5, 5.0, 9.0):
        for u in (0.1, 0.9):
            key, scale = C.choose(h, d, u)
            _p, _h, half, low = C.MODELS[key]
            assert low * scale >= 2.1 or half * scale <= d + 1.6
    key, scale = C.choose(h, 99.0, 0.1)
    assert key == ("tall" if h > 21.2 else "broad")       # in the open: branches to the ground
    assert abs(C.MODELS[key][1] * scale - h) <= 0.5


def test_thinning_keeps_the_tallest():
    keep = C.thin([0, 3, 20], [0, 0, 0], [10, 18, 12])
    assert keep.tolist() == [False, True, True]


@pytest.mark.parametrize("bad", ["yes", {"dark": -1}, {"dark": True}, {"tall": 3}, {"enabled": 1}])
def test_a_wrong_setting_stops_the_load(bad):
    with pytest.raises(ValueError):
        C.validate({"coast_cypress": bad})


def test_off_unless_asked_for():
    assert C.settings({}) is None and C.settings({"coast_cypress": False}) is None
    assert C.settings({"coast_cypress": {"enabled": False}}) is None
    assert C.settings({"coast_cypress": {"dark": 60}})["dark"] == 60


def test_the_tiled_photo_reads_like_the_whole_one(tmp_path):
    from scipy import ndimage
    rng = np.random.default_rng(1)
    a = rng.integers(0, 255, (700, 900, 3), "uint8")
    Image.fromarray(a).save(tmp_path / "p.png")
    row, col = rng.uniform(300, 420, 50), rng.uniform(500, 899, 50)
    p = PhotoTiles(str(tmp_path / "p.png"), row, col, 2)
    assert p.shape == a.shape and len(p.tiles) < 12
    for k in range(3):
        want = ndimage.map_coordinates(a[..., k].astype("float32"), [row, col], order=1, mode="nearest")
        assert np.allclose(p.sample(row, col)[..., k], want, atol=0.01)
    assert (p.sample(np.array([10.0]), np.array([10.0])) == 0).all()        # a tile nobody asked for


def test_the_tree_step_keeps_forests_and_other_trees_out_and_repeats(tmp_path):
    import geopandas as gpd
    from shapely import Point
    from shapely.geometry import box
    bundle, area, canopy = _bundle(tmp_path)
    gpd.GeoDataFrame({"forest_type": ["deciduous"], "density_class": [3], "biome": ["coastal_oak_woodland"]},
                     geometry=[box(LEFT + 180, BOTTOM + 60, LEFT + 420, BOTTOM + 260)], crs="EPSG:26910"
                     ).to_file(f"{bundle}/handoff/biome_forests.geojson", driver="GeoJSON")
    write_object_csv([], f"{bundle}/objects/trees_osm.csv")
    open(f"{bundle}/objects/trees_osm.csv", "a").close()
    GE.write_ground_edges(bundle, area, {"coast_cypress": True})
    E.write_bundle_vegetation_outlines(bundle)
    csv = open(f"{bundle}/objects/trees.csv").read()
    rows = BT._read_rows(f"{bundle}/objects/trees.csv")
    pines = [r for r in rows if "sylvestris" in r["prefab"]]
    assert len(pines) == len(C.read_zone(bundle, area.shape)[0])
    others = [r for r in rows if r not in pines]
    assert _near([(r["x"], r["z"], 0) for r in others], ROW, 6.0) == 0
    assert _near([(r["x"], r["z"], 0) for r in others], WET) > 0            # the willows as before
    budget = json.load(open(f"{bundle}/handoff/tree_budget.json"))
    assert budget["cypress"]["trees"] == len(pines) and budget["lone_trees"] == len(others)
    text = open(f"{bundle}/handoff/{E.VEG_OUTLINES}").read()
    assert text.strip()
    zone = C.zone_shape(C.read_zone(bundle, area.shape)[1], CELL)
    assert all(zone.covers(Point(x, z)) for x, z, _h in ROW)
    E.write_bundle_vegetation_outlines(bundle)
    assert open(f"{bundle}/objects/trees.csv").read() == csv
