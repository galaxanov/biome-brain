"""The notch a hand-placed model cuts into the terrain (notches.py): the sea
cave at Bixby Creek beach, docs/bixby-cave.md."""
import json
import os
import re
import types

import numpy as np
import pytest

pytest.importorskip("rasterio")
shapely = pytest.importorskip("shapely")

from biome_brain import handplaced as hp, notches, prefab_sizes     # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(REPO, "enfusion", "addon")
E0, N0, CELL = 598000.0, 4025000.0, 2.0
MODEL = "{B1B5B7A1C0DE00F1}Prefabs/Rocks/BiomeBrain/Test_01.et"
HEAD = "prefab,easting,northing,height,yaw,scale,note\n"
NOTCH = {"polygon": [[-3, 3], [3, 3], [3, -8], [-3, -8]], "sill": [0, 5], "rise": 0.05,
         "surface": "sand", "max_cell_m": 2}


def _area(e0=E0, n0=N0, rows=80, cols=100, cell=CELL):
    return types.SimpleNamespace(bounds=(e0, n0, e0 + cols * cell, n0 + rows * cell), cell_m=cell,
                                 rows=rows, cols=cols, shape=(rows, cols))


def _cliff(area):
    """Flat sand at 3 m north of N0 + 80, a steep cliff south of it."""
    rows, cols = area.shape
    n = area.bounds[1] + (rows - 1 - np.arange(rows)) * area.cell_m
    z = np.where(n >= N0 + 80, 3.0, 3.0 + 2.0 * (N0 + 80 - n))
    return np.repeat(z[:, None], cols, 1).astype("float32")


def _row(**kw):
    return {"prefab": MODEL, "e": E0 + 100.7, "n": N0 + 78.4, "yaw": 0.0, "scale": 1.0,
            "offset": 0.0, **kw}


@pytest.fixture
def addon(tmp_path):
    """An addon folder with one imported model and its notch."""
    d = tmp_path / "addon"
    p = d / "Prefabs" / "Rocks" / "BiomeBrain"
    p.mkdir(parents=True)
    (p / "Test_01.et").write_text('   Object "{0123456789ABCDEF}Assets/BiomeBrain/T.xob"\n')
    (tmp_path / "notches").mkdir()
    (tmp_path / "notches" / "Test_01.json").write_text(json.dumps(NOTCH))
    (d / "Assets" / "BiomeBrain").mkdir(parents=True)
    (d / "Assets" / "BiomeBrain" / "T.xob").write_bytes(b"x")
    return str(d)


def test_the_notch_only_lowers_and_only_round_its_polygon(addon):
    area = _area()
    z = _cliff(area)
    was = z.copy()
    done, = notches.apply([z], area, [_row()], addon=addon)
    assert (z <= was).all() and (z < was).any()
    poly = shapely.Polygon(notches.to_map(_row(), NOTCH["polygon"]))
    r, c = np.nonzero(z != was)
    far = shapely.distance(shapely.points(E0 + c * CELL, N0 + (area.rows - 1 - r) * CELL), poly)
    assert far.max() <= CELL * 2 ** 0.5 + 1e-6
    # everywhere in the polygon the ground the game draws is the floor: the
    # sand's height at the sill, rising inward
    for x, zz in np.random.default_rng(1).uniform((-3, -8), (3, 3), (200, 2)):
        e, n = notches.to_map(_row(), (x, zz))[0]
        assert hp.ground_at(z, area, e, n) <= 3.0 + 0.05 * (5 - zz) + 1e-3
        assert hp.ground_at(z, area, e, n) >= 3.0 - 1e-6
    assert done["deepest_m"] == pytest.approx((was - z).max(), abs=0.01)
    assert done["vertices"] < 60


@pytest.mark.parametrize("yaw", [0.0, 37.0, 132.0, 312.0])
def test_a_window_and_the_full_map_cut_the_same(addon, yaw):
    big, small = _area(), _area(E0 + 40, N0 + 20, rows=60, cols=60)
    rng = np.random.default_rng(5)
    a = _cliff(big) + rng.uniform(0, 1, big.shape).astype("float32")
    b = a[10 + 0:70, 20:80].copy()
    assert b.shape == small.shape
    notches.apply([a], big, [_row(yaw=yaw)], addon=addon)
    notches.apply([b], small, [_row(yaw=yaw)], addon=addon)
    assert np.array_equal(a[10:70, 20:80], b)


def test_the_notch_moves_and_turns_with_its_row(addon):
    area = _area()
    a, b = _cliff(area), _cliff(area)
    notches.apply([a], area, [_row()], addon=addon)
    notches.apply([b], area, [_row(e=E0 + 120.7)], addon=addon)
    assert np.array_equal(a[:, 40:60], b[:, 50:70]) and not np.array_equal(a, b)
    e, n = notches.to_map(_row(yaw=90.0), (0, 10))[0]               # ahead is east
    assert (e, n) == (pytest.approx(E0 + 110.7), pytest.approx(N0 + 78.4))


def test_no_model_no_map_or_a_coarse_terrain_cuts_nothing(addon):
    area = _area()
    for where, row, z in ((area, _row(prefab=MODEL.replace("Test", "Other")), _cliff(area)),
                          (area, _row(e=E0 - 500), _cliff(area)),
                          (area, _row(e=E0 + 1), _cliff(area)),       # over the map's edge
                          (_area(cell=4.0, rows=40, cols=50), _row(),
                           _cliff(_area(cell=4.0, rows=40, cols=50)))):
        was = z.copy()
        assert notches.apply([z], where, [row], addon=addon) == []
        assert np.array_equal(z, was)
    os.remove(os.path.join(addon, "Assets", "BiomeBrain", "T.xob"))                 # not imported yet
    z = _cliff(area)
    assert notches.apply([z], area, [_row()], addon=addon) == []
    assert np.array_equal(z, _cliff(area))


def test_a_cut_that_is_too_deep_stops_the_build(addon):
    area = _area()
    z = _cliff(area) + 0
    z[area.rows - 1 - 38:area.rows - 1 - 34, :] += 100
    with pytest.raises(ValueError, match="right place"):
        notches.apply([z], area, [_row()], addon=addon)


@pytest.mark.parametrize("bad", [
    {"polygon": [[0, 0], [100, 0], [100, 100]]}, {"rise": 2}, {"sill": [0]}, {"depth": 3},
    {"polygon": [[0, 0], [1, 1], [1, 0], [0, 1]]}, {"max_cell_m": 0}])
def test_a_bad_notch_file_says_so(addon, bad):
    with open(os.path.join(addon, "..", "notches", "Test_01.json"), "w") as f:
        json.dump({**NOTCH, **bad}, f)
    with pytest.raises(ValueError, match="Test_01.json"):
        notches.of(MODEL, addon)


def _site(tmp_path, monkeypatch, addon, row=None):
    folder = tmp_path / "sites"
    folder.mkdir(exist_ok=True)
    r = row or _row()
    (folder / "s.csv").write_text(HEAD + f'"{r["prefab"]}",{r["e"]},{r["n"]},ground,0,1,\n')
    monkeypatch.setattr(notches, "ADDON", addon)
    return types.SimpleNamespace(name="t", output={"objects": {"placements": str(folder)}})


def test_the_build_step_notes_the_cut_and_a_moved_row_waits_for_a_new_export(
        tmp_path, monkeypatch, addon):
    prof = _site(tmp_path, monkeypatch, addon)
    area, out = _area(), str(tmp_path / "b")
    z, other = _cliff(area), _cliff(area)
    done = notches.step(prof, area, out, [z, other])
    assert len(done) == 1 and np.array_equal(z, other) and (z != _cliff(area)).any()
    odir = os.path.join(out, "objects")
    files = {"s": open(os.path.join(prof.output["objects"]["placements"], "s.csv")).read()}
    rows, rep = hp.instances(files, area, z, cuts=notches.cut_in(odir))
    assert len(rows) == 1 and "waiting" not in rep
    assert rows[0]["y"] == pytest.approx(hp.ground_at(z, area, _row()["e"], _row()["n"]))
    moved = {"s": files["s"].replace(str(_row()["e"]), str(_row()["e"] + 5))}
    rows, rep = hp.instances(moved, area, z, cuts=notches.cut_in(odir))
    assert rows == [] and "export the map again" in rep["waiting"]["Test_01"]
    # objects off: the next build cuts nothing and drops the note
    z = _cliff(area)
    assert notches.step(prof, area, out, [z], objects=False) == []
    assert np.array_equal(z, _cliff(area)) and notches.cut_in(odir) == []


def test_the_notch_is_the_last_height_step(tmp_path, addon):
    """The bridge banks and the river channels are cut into the files later on."""
    from rasterio.transform import from_origin
    from biome_brain import rio
    from biome_brain.area import TerrainArea
    from biome_brain.bundle_trees import read_asc
    area = TerrainArea(crs="EPSG:26910", transform=from_origin(E0, N0 + 160, CELL, CELL), cell_m=CELL, rows=80, cols=100, nodata=-9999.0)
    z = _cliff(area)
    done = notches.apply([z], area, [_row()], addon=addon)
    r0, r1, c0, c1 = done[0]["window"]
    moved = z.copy()
    moved[r0:r1, c0:c1] += 2.0                      # a later step filled the cave...
    moved[r0, c0 - 5] -= 1.0                        # ...and cut a channel beside it
    tif = str(tmp_path / "heightmap.tif")
    rio.write_gtiff(tif, moved, area, nodata=-9999.0, dtype="float32")
    assert notches.hold(str(tmp_path), done) == done[0]["vertices"]
    got = read_asc(str(tmp_path / "heightmap.asc"))
    floor = np.array([[np.nan if v is None else v for v in q] for q in done[0]["floor"]])
    cut = np.isfinite(floor)
    assert np.abs(got[r0:r1, c0:c1] - floor)[cut].max() < 0.011
    assert np.abs(got[r0:r1, c0:c1] - moved[r0:r1, c0:c1])[~cut].max() < 0.011
    assert got[r0, c0 - 5] == pytest.approx(moved[r0, c0 - 5], abs=0.011)
    assert notches.hold(str(tmp_path), done) == 0 and notches.hold(str(tmp_path), []) == 0


def test_a_model_that_is_not_imported_yet_is_left_out(tmp_path, monkeypatch, addon):
    os.remove(os.path.join(addon, "Assets", "BiomeBrain", "T.xob"))
    prof = _site(tmp_path, monkeypatch, addon)
    area, z = _area(), _cliff(_area())
    assert notches.step(prof, area, str(tmp_path / "b"), [z]) == []
    files = {"s": open(os.path.join(prof.output["objects"]["placements"], "s.csv")).read()}
    rows, rep = hp.instances(files, area, z, cuts=[])
    assert rows == [] and "not imported" in rep["waiting"]["Test_01"]


def test_the_floor_is_painted_with_the_models_ground(addon):
    from biome_brain.enfusion import build_surface_masks
    area = _area()
    z = _cliff(area)
    done = notches.apply([z], area, [_row()], addon=addon)
    biome = np.ones(area.shape, "uint8")
    spec = types.SimpleNamespace(code=1, key="coastal_sage_scrub", kind="scrub", role=None, when=None,
                                 candidates={}, species=[])
    reg = {"dem": z, "slope_deg": np.full(area.shape, 50.0, "float32"), "notches": done,
           "land": np.ones(area.shape, bool), "ocean": np.zeros(area.shape, bool)}
    masks = build_surface_masks(biome, reg, area, [spec])
    r0, r1, c0, c1 = done[0]["window"]
    floor = np.array([[v is not None for v in q] for q in done[0]["floor"]])
    assert (masks["sand"][r0:r1, c0:c1][floor] > 0).all()
    assert all((m[r0:r1, c0:c1][floor] == 0).all() for k, m in masks.items() if k != "sand")
    assert masks["sand"].astype(bool).sum() == floor.sum()


# --- the files in the repository -------------------------------------------- #
def _beach():
    with open(os.path.join(REPO, "placements", "point-sur-20k", "bixby-beach.csv"), encoding="utf-8") as f:
        return hp.parse_site(f.read(), "bixby-beach")


def test_the_cave_is_shaped_for_the_place_its_row_puts_it():
    """cave_fit.py and build_cave.py were run after the cave's row or notch changed."""
    rows, problems = _beach()
    assert problems == []
    row = next(r for r in rows if r["prefab"] == notches.CAVE)
    with open(os.path.join(REPO, "assets", "bixby", "cave_site.json"), encoding="utf-8") as f:
        site = json.load(f)
    assert (site["easting"], site["northing"], site["yaw"]) == (row["e"], row["n"], row["yaw"])
    n = len(site["heights"])
    area = _area(site["e0"], site["n0"], n, n, site["cell_m"])
    z = np.array(site["heights"])[::-1]
    r, c, floor = notches.cut(z, area, row, notches.of(notches.CAVE, ADDON))
    got = z.copy()
    got[r, c] = np.fmin(got[r, c], np.where(np.isnan(floor), np.inf, floor))
    assert np.allclose(got, np.array(site["cut"])[::-1], atol=0.03)
    drop = z - got
    assert 5 < drop.max() < notches.MAX_DROP_M and (drop > 0.5).sum() < 80
    # the floor stands over the sea (at 0 m) and its highest swell: 0.42 m standard
    # deviation (docs/workbench-tests/waves.md), four of them
    way = notches.to_map(row, notches.of(notches.CAVE, ADDON)["sill"])[0]
    assert hp.ground_at(got, area, *way) > 0.75 + 4 * 0.42
    # the sand runs in: no step over 0.3 m between the beach and 8 m inside
    way = [hp.ground_at(got, area, *notches.to_map(row, (0.0, q))[0]) for q in np.arange(8, -8, -0.5)]
    assert np.abs(np.diff(way)).max() < 0.3 and way[-1] > way[0]


def test_own_models_have_sizes_prefabs_and_materials():
    for r in _beach()[0]:
        assert hp.has_size(r["prefab"]), r["prefab"]
        if not notches.own_model(r["prefab"]):
            continue
        guid, path = re.match(r"\{(\w{16})\}(.+)", r["prefab"]).groups()
        assert r["prefab"] in prefab_sizes.MEASURED
        with open(os.path.join(ADDON, path), encoding="utf-8") as f:
            et = f.read()
        with open(os.path.join(ADDON, path) + ".meta", encoding="utf-8") as f:
            assert f'"{{{guid}}}{path}"' in f.read()
        assert "RplComponent" not in et and "Static 1" in et       # one entity, nothing replicated
    used = set()
    for root, _dirs, files in os.walk(ADDON):
        for f in files:
            if f.endswith(".meta"):
                with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                    g = re.search(r'Name "\{(\w{16})\}', fh.read())
                if g:
                    assert g.group(1) not in used, f
                    used.add(g.group(1))
