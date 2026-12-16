"""Objects placed by hand (handplaced.py): site files in placements/<profile>/,
read by the object step of a build and of `biome-brain objects <bundle>`,
written to objects/handplaced.csv; the generated objects make room."""

import json
import os
import shutil

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, Point, box               # noqa: E402

from biome_brain import handplaced as hp                          # noqa: E402
from biome_brain import objects, prefab_sizes, stockmodels        # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 400
ROAD_Z = 200.0
ROAD = N0 + ROAD_Z
SHED = stockmodels.BUILDING_ROWS[10][0]               # Shed_01, 3.57 x 2.68, axis x
BARN = "{F5A2DC0597B53E19}Prefabs/Structures/Agriculture/Barn/Barn_E_02/Barn_E_02.et"
TABLE = stockmodels.SITES["picnic_table"]
TANK = stockmodels.SITES["storage_tank_small"]
LIGHT = stockmodels.SITES["lighthouse"]
HEAD = "prefab,easting,northing,height,yaw,scale,note\n"


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols, geometry=list(geoms), crs=CRS)


def _row(prefab, e, n, height="ground", yaw=0, scale=1, note=""):
    return f'"{prefab}",{e},{n},{height},{yaw},{scale},{note}\n'


# --------------------------------------------------------------------------- #
# the file format
# --------------------------------------------------------------------------- #
def test_a_site_file_is_read_with_its_comments_defaults_and_offsets():
    text = ("# a note\n" + "prefab,easting,northing,height,yaw,scale,note\n"
            + _row(SHED, 600010.5, 4019020.25, "ground", 370, 1, "shed")
            + _row(TABLE, 600020, 4019030, "ground+0.5", -10, 1.2, '"by the shed, south"')
            + f'"{TANK}",600030,4019040\n'
            + _row(TANK, 600031, 4019041, "-0.3")
            + _row(TANK, 600032, 4019042, "2"))
    rows, probs = hp.parse_site(text, "s")
    assert probs == []
    assert [r["offset"] for r in rows] == [0.0, 0.5, 0.0, -0.3, 2.0]
    assert rows[0]["yaw"] == pytest.approx(10.0) and rows[1]["yaw"] == pytest.approx(350.0)
    assert rows[1]["note"] == "by the shed, south" and rows[1]["scale"] == 1.2
    assert rows[2]["yaw"] == 0.0 and rows[2]["scale"] == 1.0
    assert rows[0]["line"] == 3


def test_the_columns_may_come_in_any_order():
    rows, probs = hp.parse_site(f'easting,northing,prefab\n600001,4019002,"{SHED}"\n', "s")
    assert probs == [] and rows[0]["prefab"] == SHED and rows[0]["e"] == 600001


@pytest.mark.parametrize("line,msg", [
    ('"Shed_01.et",600010,4019020,ground,0,1,', "not a resource name"),
    (f'"{SHED}",10,20,ground,0,1,', "local map metres"),
    (f'"{SHED}",600010,north,ground,0,1,', "northing 'north' is not a number"),
    (f'"{SHED}",600010,4019020,up,0,1,', "height 'up'"),
    (f'"{SHED}",600010,4019020,ground,0,50,', "scale 50"),
    (f'"{SHED}",600010,4019020,ground+500,0,1,', "over 100"),
    (f'"{SHED}",600010,4019020,ground,0,1,by the shed, south', "cells for 7 columns"),
    (',600010,4019020,ground,0,1,', "no prefab"),
])
def test_a_bad_row_is_an_error_and_left_out(line, msg):
    rows, probs = hp.parse_site(HEAD + line + "\n" + _row(SHED, 600001, 4019001), "s")
    assert len(rows) == 1
    assert [p["level"] for p in probs] == ["error"] and msg in probs[0]["msg"]
    assert probs[0]["line"] == 2


def test_no_header_is_an_error_and_an_unknown_prefab_or_a_doubled_row_a_warning():
    rows, probs = hp.parse_site(_row(SHED, 600001, 4019001), "s")
    assert rows == [] and "header" in probs[0]["msg"]
    mod = "{0123456789ABCDEF}Prefabs/Structures/Mine/Bunker_01.et"
    rows, probs = hp.parse_site(HEAD + _row(mod, 600001, 4019001) + _row(SHED, 600005, 4019005)
                                + _row(SHED, 600005.05, 4019005), "s")
    assert len(rows) == 3
    assert [p["level"] for p in probs] == ["warning", "warning"]
    assert "not known" in probs[0]["msg"] and "structure" in probs[0]["msg"]
    assert "same place" in probs[1]["msg"]


# --------------------------------------------------------------------------- #
# footprints
# --------------------------------------------------------------------------- #
def test_a_known_building_covers_its_model_and_turns_with_its_yaw():
    m = stockmodels.BUILDING_MODELS[SHED]
    p0 = hp.footprint(SHED, 1000.0, 2000.0, 0.0)
    assert p0.area == pytest.approx(m["long"] * m["short"])
    minx, miny, maxx, maxy = p0.bounds              # axis x: the long side runs east
    assert maxx - minx == pytest.approx(m["long"]) and maxy - miny == pytest.approx(m["short"])
    assert p0.centroid.x == pytest.approx(1000.0 + m["ox"])
    assert p0.centroid.y == pytest.approx(2000.0 + m["oz"])
    p90 = hp.footprint(SHED, 1000.0, 2000.0, 90.0)   # +X now points south
    minx, miny, maxx, maxy = p90.bounds
    assert maxy - miny == pytest.approx(m["long"])
    assert p90.centroid.y == pytest.approx(2000.0 - m["ox"])
    big = hp.footprint(SHED, 1000.0, 2000.0, 0.0, 2.0)
    assert big.area == pytest.approx(4 * p0.area)


def test_pieces_props_and_unknown_structures_have_a_ground_too():
    piece, ln = stockmodels.FENCE_PIECES[0]
    p = hp.footprint(piece, 0.0, 0.0, 0.0)
    assert p.bounds[0] == pytest.approx(0.0) and p.bounds[2] == pytest.approx(ln)
    assert hp.footprint(TABLE, 0, 0, 0).area == pytest.approx(np.pi * hp.PROP_RADIUS_M ** 2, rel=0.02)
    unknown = "{0123456789ABCDEF}Prefabs/Structures/Mine/Bunker_01.et"
    assert hp.is_structure(unknown) and not hp.is_known(unknown)
    assert hp.footprint(unknown, 0, 0, 0).area == pytest.approx(
        np.pi * hp.STRUCTURE_RADIUS_M ** 2, rel=0.02)
    assert hp.is_structure(SHED) and hp.is_structure(LIGHT)
    assert not hp.is_structure(TABLE) and not hp.is_structure(TANK)
    assert not hp.is_structure(piece)
    assert not hp.is_structure("{0123456789ABCDEF}Prefabs/Structures/Walls/X/Wall_9.et")


def _terrain_height(dem, cell, x, z):
    """The live Workbench ground at local (x, z) as Write-TerrainHeights.ps1
    builds it: asc sample (column gx, row rows-1-gz) on the vertex at
    (gx * cell, gz * cell), two flat triangles a cell, split from its
    south-east to its north-west vertex."""
    rows, cols = dem.shape
    fx, fz = x / cell, z / cell
    x0, z0 = min(int(fx), cols - 2), min(int(fz), rows - 2)
    tx, tz = fx - x0, fz - z0

    def v(gx, gz):
        return float(dem[rows - 1 - gz, gx])
    sw, se, nw, ne = v(x0, z0), v(x0 + 1, z0), v(x0, z0 + 1), v(x0 + 1, z0 + 1)
    if tx + tz <= 1:
        return sw + (se - sw) * tx + (nw - sw) * tz
    return ne + (nw - ne) * (1 - tx) + (se - ne) * (1 - tz)


def test_ground_at_is_the_terrain_the_workbench_builds_from_the_asc():
    area = _area()
    dem = np.zeros(area.shape, "float32")
    dem[:, 11] = 2.0                                  # sample column 11: the vertex at x = 11
    assert hp.ground_at(dem, area, E0 + 11.0, N0 + 100) == pytest.approx(2.0)
    assert hp.ground_at(dem, area, E0 + 11.5, N0 + 100) == pytest.approx(1.0)
    assert hp.ground_at(dem, area, E0 + 10.0, N0 + 100) == pytest.approx(0.0)
    dem[SIZE - 1 - 7, :] = 5.0                        # row 7 from the south: the vertex at z = 7
    assert hp.ground_at(dem, area, E0 + 50, N0 + 7.0) == pytest.approx(5.0)
    rng = np.random.default_rng(3)
    rough = rng.normal(50, 10, area.shape).astype("float32")
    for x, z in rng.uniform(1, SIZE - 2, (200, 2)):
        assert hp.ground_at(rough, area, E0 + x, N0 + z) == pytest.approx(
            _terrain_height(rough, 1.0, x, z), abs=1e-4)


# --------------------------------------------------------------------------- #
# the object step
# --------------------------------------------------------------------------- #
class _Prof:
    name = "t"
    sources: dict = {}

    def __init__(self, folder):
        self.output = {"objects": {"placements": str(folder)}}


def _fake_osm(monkeypatch):
    from biome_brain import osm
    layers = {
        "buildings": _gdf([box(E0 + 100, ROAD + 20, E0 + 112, ROAD + 28),
                           box(E0 + 250, ROAD + 15, E0 + 254, ROAD + 18)],
                          building=["house", "shed"]),
        "barriers": _gdf([LineString([(E0 + 120, ROAD + 40), (E0 + 200, ROAD + 40)])],
                         barrier=["wall"]),
        "powerlines": _gdf([LineString([(E0 + 50, ROAD + 100), (E0 + 350, ROAD + 100)])],
                           power=["line"]),
        "powertowers": _gdf([Point(E0 + 100, ROAD + 100)], power=["pole"]),
        "sites": _gdf([Point(E0 + 300, ROAD + 60)], man_made=["water_tower"], tourism=[None]),
    }

    def fetch(area, tags, *, name, cache_dir=None, ttl_days=30, keep_geom=None):
        if name not in layers:
            raise RuntimeError(f"OSM download of '{name}' failed")
        return osm._postprocess(layers[name], area, keep_geom)
    monkeypatch.setattr(osm, "fetch_features", fetch)


SITE_A = (HEAD
          # a shed on the mapped shed outline (252, 216.5): that outline gets no model
          + _row(SHED, E0 + 252, ROAD + 16.5, "ground", 0)
          # a picnic table on the wall: the wall makes room
          + _row(TABLE, E0 + 150, ROAD + 40, "ground+0.5", 30)
          # off the map square
          + _row(TANK, E0 - 50, ROAD, "ground", 0))
SITE_B = HEAD + _row(LIGHT, E0 + 300, ROAD + 60, "ground", 0)   # on the mapped water tower


def _build(tmp_path, monkeypatch, sites=None):
    """A bundle the way `run` makes it, with a site folder of its own."""
    area = _area()
    folder = tmp_path / "placements"
    folder.mkdir()
    for name, text in (sites if sites is not None else {"a": SITE_A, "b": SITE_B}).items():
        (folder / f"{name}.csv").write_text(text, encoding="utf-8")
    b = tmp_path / "bundle"
    odir = b / "objects"
    odir.mkdir(parents=True)
    left, bottom, right, top = area.bounds
    json.dump({"crs": CRS, "profile": "t", "layers": [],
               "grid": {"bounds": [left, bottom, right, top], "cell_m": 1.0,
                        "rows": area.rows, "cols": area.cols}},
              open(b / "manifest.json", "w"))
    json.dump({"objects": {}}, open(b / "report.json", "w"))
    dem = np.full((SIZE, SIZE), 50.0, "float32")
    dem[:, 200:] += np.arange(SIZE - 200, dtype="float32")[None, :] * 0.1   # a slope east
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {area.cols}\nnrows {area.rows}\nxllcorner {left}\nyllcorner {bottom}\n"
                "cellsize 1\nNODATA_value -9999\n")
        np.savetxt(f, dem, fmt="%.3f")
    _fake_osm(monkeypatch)
    src, mapping, _meta = objects.gather_objects(area, _Prof(folder), str(odir), source="osm")
    unknown = objects.write_object_sources(src, area, str(odir))
    objects.write_road_lines(_gdf([LineString([(E0 + 20, ROAD), (E0 + 380, ROAD)])],
                                  highway=["primary"]), area, str(odir))
    rep = objects.place_bundle_objects(str(b), area, mapping=mapping, unknown=unknown)
    return b, area, folder, rep


def _rows(path):
    out = []
    for line in open(path, encoding="utf-8"):
        q = line.index('"', 1)
        out.append((line[1:q], *[float(t) for t in line[q + 1:].split()]))
    return out


def test_the_build_writes_handplaced_csv_on_the_shipped_ground(tmp_path, monkeypatch):
    b, area, _folder, rep = _build(tmp_path, monkeypatch)
    h = rep["handplaced"]
    assert h["sites"] == {"a": 2, "b": 1} and h["outside"] == {"a": 1}
    assert h["rows"] == 3 and rep["counts"]["handplaced"] == 3 and h["unknown_prefabs"] == {}
    rows = _rows(b / "objects" / hp.CSV)
    assert [r[0] for r in rows] == [SHED, TABLE, LIGHT]
    ground = objects.bundle_ground(str(b), area)
    shed, table, light = rows
    assert shed[1:4] == pytest.approx((252.0, hp.ground_at(ground, area, E0 + 252, ROAD + 16.5),
                                       ROAD_Z + 16.5), abs=1e-3)
    assert shed[1 + 1] > 50.0                         # on the slope east
    assert table[2] == pytest.approx(50.5, abs=1e-3) and table[4] == 30.0
    assert shed[5:] == (0.0, 0.0, 1.0)              # on the ground: the standard 8 columns
    assert table[5:] == (0.0, 0.0, 1.0, 0.5)        # an offset: its 9th number
    # the footprints are kept for the trees step
    g = gpd.read_file(b / "objects" / hp.GEOJSON)
    assert len(g) == 3 and list(g["site"]) == ["a", "a", "b"]
    # and the bundle keeps a copy of the site files
    rec = json.load(open(b / "objects" / hp.SITES_FILE))
    assert sorted(rec["sites"]) == ["a", "b"] and rec["sites"]["a"] == SITE_A
    assert rec["source"]["enabled"] is True


def test_the_generated_objects_make_room(tmp_path, monkeypatch):
    b, _area_, _folder, rep = _build(tmp_path, monkeypatch)
    cleared = rep["handplaced"]["cleared"]
    # the mapped shed outline under the hand-placed shed: no model, but the
    # outline stays in buildings.geojson (the source of a later re-pick)
    assert rep["counts"]["buildings"] == 1 and rep["dropped"]["under_handplaced"] == 1
    g = gpd.read_file(b / "objects" / "buildings.geojson")
    assert len(g) == 2 and sorted(g["placed"]) == [False, True]
    # the wall opens around the picnic table
    assert cleared.get("wall", 0) >= 1
    for r in _rows(b / "objects" / "walls.csv"):
        shape = hp.footprint(r[0], r[1] + E0, r[3] + N0, r[4], r[7])
        assert shape.intersection(Point(E0 + 150, ROAD + 40).buffer(
            hp.PROP_RADIUS_M + hp.CLEAR_M)).area <= hp.OVERLAP_M2
    # the mapped water tower under the hand-placed lighthouse is left out
    assert cleared.get("sites") == 1 and rep["counts"]["sites"] == 0


def test_a_repick_gives_the_same_file_and_reads_edits(tmp_path, monkeypatch):
    b, _area_, folder, _rep = _build(tmp_path, monkeypatch)
    names = ("handplaced.csv", "buildings.csv", "walls.csv", "sites.csv", "powerlines.csv")
    built = {n: (b / "objects" / n).read_bytes() for n in names}
    from biome_brain import osm
    monkeypatch.setattr(osm, "fetch_features", None)    # a re-pick downloads nothing
    objects.refresh_bundle_objects(str(b))
    for n, data in built.items():
        assert (b / "objects" / n).read_bytes() == data, n
    rep = json.load(open(b / "report.json"))
    assert rep["objects"]["handplaced"]["sites"] == {"a": 2, "b": 1}
    man = json.load(open(b / "manifest.json"))
    row = next(r for r in man["layers"] if r["layer"] == "handplaced")
    assert row["count"] == 3 and row["file"] == "objects/handplaced.csv"
    assert row["sites"] == {"a": 2, "b": 1}
    # the shed is taken out of the site file: the mapped shed comes back
    (folder / "a.csv").write_text(HEAD + _row(TABLE, E0 + 150, ROAD + 40), encoding="utf-8")
    (folder / "b.csv").unlink()
    rep = objects.refresh_bundle_objects(str(b))
    assert rep["counts"]["buildings"] == 2 and rep["counts"]["sites"] == 1
    assert len(_rows(b / "objects" / hp.CSV)) == 1
    assert sorted(json.load(open(b / "objects" / hp.SITES_FILE))["sites"]) == ["a"]


def test_a_bundle_away_from_its_site_folder_keeps_its_copy(tmp_path, monkeypatch, capsys):
    b, _area_, folder, _rep = _build(tmp_path, monkeypatch)
    built = (b / "objects" / hp.CSV).read_bytes()
    shutil.rmtree(folder)
    capsys.readouterr()
    objects.refresh_bundle_objects(str(b))
    assert (b / "objects" / hp.CSV).read_bytes() == built
    assert "bundle's copy of its 2 site files is used" in capsys.readouterr().out


def test_a_rebuild_after_the_site_folder_was_deleted_places_nothing(tmp_path, monkeypatch):
    b, area, folder, _rep = _build(tmp_path, monkeypatch)
    shutil.rmtree(folder)
    # the export of the next build into the same out dir records the folder
    # as it is now: gone, so no row, and the mapped shed comes back
    hp.record_source(str(b / "objects"), _Prof(folder))
    assert json.load(open(b / "objects" / hp.SITES_FILE))["sites"] == {}
    rep = objects.place_bundle_objects(str(b), area)
    assert rep["handplaced"]["rows"] == 0 and rep["counts"]["buildings"] == 2
    assert (b / "objects" / hp.CSV).read_text() == ""


def test_a_profile_without_placements_leaves_no_hand_placed_files(tmp_path, monkeypatch):
    area = _area()
    b, _a, folder, _rep = _build(tmp_path, monkeypatch, sites={})
    odir = b / "objects"
    for name in (hp.CSV, hp.GEOJSON, hp.SITES_FILE):
        (odir / name).unlink(missing_ok=True)

    class P:
        name = "no-such-profile-here"
        output: dict = {}
    hp.record_source(str(odir), P())               # no folder, nothing recorded
    assert not (odir / hp.SITES_FILE).exists()
    json.dump({"crs": CRS, "profile": "no-such-profile-here", "layers": [],
               "grid": {"bounds": list(area.bounds), "cell_m": 1.0,
                        "rows": area.rows, "cols": area.cols}},
              open(b / "manifest.json", "w"))
    rep = objects.refresh_bundle_objects(str(b))
    assert "handplaced" not in rep and "handplaced" not in rep["counts"]
    for name in (hp.CSV, hp.GEOJSON, hp.SITES_FILE):
        assert not (odir / name).exists(), name
    man = json.load(open(b / "manifest.json"))
    assert not [r for r in man["layers"] if r["layer"] == "handplaced"]


def test_a_folder_inside_the_checkout_is_recorded_relative_to_it(tmp_path):
    class P:
        name = "point-sur-20k"
        output: dict = {}
    odir = tmp_path / "objects"
    (odir).mkdir()
    (odir / hp.CSV).write_text("")                  # a bundle that had hand rows
    hp.record_source(str(odir), P())
    rec = json.load(open(odir / hp.SITES_FILE))
    assert rec["source"]["dir"] == "placements/point-sur-20k"
    assert hp._resolved(rec["source"]["dir"]) == os.path.join(ROOT, "placements", "point-sur-20k")
    assert sorted(rec["sites"]) == sorted(hp.read_folder(hp.profile_dir(P())))
    assert "point-sur-lightstation" in rec["sites"]
    t = _Prof(tmp_path)
    t.output = {"objects": {"placements": True}}
    assert hp.profile_dir(t) == os.path.join(ROOT, "placements", "t")


def test_placements_false_writes_an_empty_file(tmp_path, monkeypatch):
    b, area, folder, _rep = _build(tmp_path, monkeypatch)
    prof = _Prof(folder)
    prof.output = {"objects": {"placements": False}}
    hp.record_source(str(b / "objects"), prof)
    rep = objects.refresh_bundle_objects(str(b))
    assert rep["counts"]["handplaced"] == 0 and rep["counts"]["buildings"] == 2
    assert (b / "objects" / hp.CSV).read_text() == ""
    rec = json.load(open(b / "objects" / hp.SITES_FILE))
    assert rec["sites"] == {} and rec["source"] == {"dir": None, "enabled": False}


def test_the_default_folder_is_the_repos_placements_of_the_profile():
    class P:
        name = "point-sur-20k"
        output: dict = {}
    assert hp.profile_dir(P()) == os.path.join(ROOT, "placements", "point-sur-20k")


def test_the_cap_and_the_mapping_setting(tmp_path, monkeypatch):
    many = HEAD + "".join(_row(TABLE, E0 + 10 + 3 * i, N0 + 300) for i in range(20))
    b, _area_, _folder, rep = _build(tmp_path, monkeypatch, sites={"many": many})
    assert rep["handplaced"]["rows"] == 20 and rep["handplaced"]["cap"] == objects.HANDPLACED_MAX
    path = b / "objects" / objects.MAPPING_FILE
    m = json.load(open(path))
    assert m["_settings"]["handplaced_max"] == objects.HANDPLACED_MAX
    m["_settings"]["handplaced_max"] = 5
    json.dump(m, open(path, "w"), indent=2)
    rep = objects.refresh_bundle_objects(str(b))
    assert rep["handplaced"]["rows"] == 5 and rep["handplaced"]["over_cap"] == 15
    assert len(_rows(b / "objects" / hp.CSV)) == 5
    part = objects._profile_part({"handplaced_max": 7})
    assert part["settings"]["handplaced_max"] == 7


def test_unknown_prefabs_and_bad_rows_are_counted(tmp_path, monkeypatch):
    mod = "{0123456789ABCDEF}Prefabs/Props/Mine/Crate_9.et"
    text = HEAD + _row(mod, E0 + 50, N0 + 300) + _row(mod, E0 + 60, N0 + 300) + \
        '"bad",1,2,ground,0,1,\n'
    _b, _area_, _folder, rep = _build(tmp_path, monkeypatch, sites={"x": text})
    h = rep["handplaced"]
    assert h["rows"] == 2 and h["unknown_prefabs"] == {mod: 2} and h["errors"] == 1
    assert any("line 4: error" in p for p in h["problems"])


def test_trees_bushes_and_rocks_are_taken_off_the_footprints(tmp_path, monkeypatch):
    b, area, _folder, _rep = _build(tmp_path, monkeypatch)
    odir = b / "objects"
    x, z = 150.0, ROAD_Z + 40                        # the picnic table
    near = f'"T" {x + 1.5:.3f} 50 {z:.3f} 0 0 0 1\n'
    far = f'"T" {x + 30:.3f} 50 {z:.3f} 0 0 0 1\n'
    for name in ("trees.csv", "scrub.csv", "rocks.csv"):
        (odir / name).write_text(near + far)
    gone = hp.prune_bundle_rows(str(odir), area)
    # a tree keeps TREE_CLEAR_M off, a bush or a boulder CLEAR_M (1.5 m from
    # the middle of a table 1 m across: 0.5 m off it)
    assert gone == {"trees.csv": 1, "scrub.csv": 1, "rocks.csv": 1}
    for name in ("trees.csv", "scrub.csv", "rocks.csv"):
        assert len(_rows(odir / name)) == 1


def test_the_lidar_trees_step_takes_its_trees_off_the_footprints():
    import inspect
    from biome_brain import bundle_trees
    src = inspect.getsource(bundle_trees.place_lidar_trees)
    assert "prune_bundle_rows" in src
    # the crowns on a footprint are dropped before the cap: the room is spent
    # elsewhere and the counts are those written
    assert src.index('drop("on an object placed by hand"') < src.index("room = max(0")
    assert "prune_bundle_rows" in inspect.getsource(bundle_trees.refresh_bundle_trees)


def test_the_clearance_mask_is_the_points_near_a_footprint():
    area = _area()
    clear = hp.Clearance([Point(E0 + 100, N0 + 100).buffer(1.0, 32)])
    m = clear.mask([100.0, 103.5, 104.5, 300.0], [100.0, 100.0, 100.0, 300.0], area, 3.0)
    assert list(m) == [True, True, False, False]
    assert list(hp.Clearance([]).mask([1.0], [1.0], area)) == [False]


def test_a_small_shed_against_a_big_barn_leaves_the_barn():
    barn = box(600000, 4018000, 600020, 4018020)    # a mapped 400 m2 barn outline
    for e, n in ((600019.5, 4018010), (600001.5, 4018001.5)):
        fp = hp.footprint(SHED, e, n, 0)
        assert fp.intersection(barn).area / fp.area > hp.COVER_SHARE
        assert hp.covered_outlines([barn], [{"poly": fp, "structure": True}]) == []
    # a hand building over most of a small outline still takes it
    small = box(600000, 4018000, 600003.5, 4018002.6)
    fp = hp.footprint(SHED, 600001.75, 4018001.3, 0)
    assert hp.covered_outlines([small], [{"poly": fp, "structure": True}]) == [0]


def test_a_tank_against_a_house_wall_refits_the_house_model(tmp_path, monkeypatch):
    # the mapped house outline is E0+100..112 x ROAD+20..28; a small tank
    # (1.4 m) against its east wall: the model first picked (a little larger
    # than the outline) would stand 1.35 m2 in the tank; it is fitted inside
    # the outline again, not left out
    tank_e = E0 + 112 + 0.3
    tank = hp.footprint(TANK, tank_e, ROAD + 24, 0)
    first = objects.building_instances(
        _gdf([box(E0 + 100, ROAD + 20, E0 + 112, ROAD + 28)], building=["house"]), _area(),
        {"dem": np.full((SIZE, SIZE), 50.0, "float32")})[0]
    assert hp.footprint(first["prefab"], first["x"] + E0, first["z"] + N0, first["yaw"],
                        first["scale"]).intersection(tank).area > hp.BUILDING_OVERLAP_M2
    site = HEAD + _row(TANK, tank_e, ROAD + 24)
    b, area, _folder, rep = _build(tmp_path, monkeypatch, sites={"t": site})
    assert rep["counts"]["buildings"] == 2
    assert "under_handplaced" not in rep["dropped"]
    assert rep["notes"]["buildings"]["refitted"] >= 1
    for r in _rows(b / "objects" / "buildings.csv"):
        rect = hp.footprint(r[0], r[1] + E0, r[3] + N0, r[4], r[7])
        assert rect.intersection(tank).area <= hp.BUILDING_OVERLAP_M2


def test_hand_placed_buildings_count_their_nested_entities(tmp_path, monkeypatch):
    big = max(stockmodels.BUILDING_MODELS, key=lambda r: stockmodels.BUILDING_MODELS[r]["nested"])
    n = stockmodels.BUILDING_MODELS[big]["nested"]
    site = HEAD + _row(big, E0 + 50, N0 + 330) + _row(TABLE, E0 + 80, N0 + 330)
    b, area, _folder, rep = _build(tmp_path, monkeypatch, sites={"x": site})
    assert rep["handplaced"]["nested_entities"] == n
    gen = sum(stockmodels.BUILDING_MODELS.get(r[0], {"nested": 0})["nested"]
              for r in _rows(b / "objects" / "buildings.csv"))
    assert rep["nested_entities"] == gen + n
    assert rep["models"].get(stockmodels.short_name(big)) >= 1
    # they are paid from the building entity budget first
    path = b / "objects" / objects.MAPPING_FILE
    m = json.load(open(path))
    m["_settings"]["building_entity_budget"] = n
    json.dump(m, open(path, "w"), indent=2)
    rep = objects.refresh_bundle_objects(str(b))
    assert rep["dropped"].get("over_budget", 0) >= 1
    assert rep["nested_entities"] == n


def test_generated_sites_and_guard_rails_make_room_by_their_shape(tmp_path, monkeypatch):
    # a hand table 3 m from the mapped water tower's pivot: the tower is wide
    # (SITE_WIDTH_M), so it makes room although its pivot is not within 1 m
    tw = stockmodels.SITE_WIDTH_M["water_tower"]
    assert tw / 2 + hp.PROP_RADIUS_M + hp.CLEAR_M > 3.0
    site = HEAD + _row(TABLE, E0 + 303, ROAD + 60)
    b, area, _folder, rep = _build(tmp_path, monkeypatch, sites={"s": site})
    assert rep["counts"]["sites"] == 0 and rep["handplaced"]["cleared"].get("sites") == 1
    # guard rails: a rail row on the table is taken out after write_guardrails
    odir = b / "objects"
    clear = hp.load_clearance(str(odir), area)
    rail = stockmodels.GUARDRAIL_PIECES[0][0]
    rows = [{"prefab": rail, "x": 303.0, "y": 50.0, "z": ROAD_Z + 62, "yaw": 90.0, "scale": 1},
            {"prefab": rail, "x": 50.0, "y": 50.0, "z": ROAD_Z + 60, "yaw": 90.0, "scale": 1}]
    kept, gone = clear.keep(rows, area, shape_of=lambda r: hp.footprint(
        r["prefab"], r["x"] + E0, r["z"] + N0, r["yaw"], r["scale"]))
    assert gone == 1 and kept[0]["x"] == 50.0
    import inspect
    assert "handplaced_cleared" in inspect.getsource(objects.place_bundle_objects)


# --------------------------------------------------------------------------- #
# the validator, the plugin and the example
# --------------------------------------------------------------------------- #
def test_the_validator_prints_problems_and_exits_1_on_an_error(tmp_path, capsys):
    from biome_brain.cli import main
    good = tmp_path / "good.csv"
    good.write_text(HEAD + _row(SHED, 600010, 4019020))
    assert main(["placements", str(good)]) == 0
    assert "1 files, 1 rows, 0 errors" in capsys.readouterr().out
    bad = tmp_path / "bad.csv"
    bad.write_text(HEAD + _row(SHED, 10, 20) + _row(SHED, 900000, 4019020))
    res = hp.check([str(bad)], bounds=(E0, N0, E0 + SIZE, N0 + SIZE))
    assert res["errors"] == 1 and res["warnings"] == 1
    assert "off the map" in res["problems"][1]["msg"]
    assert main(["placements", str(tmp_path), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["files"] == 2 and out["errors"] == 1
    assert main(["placements", str(tmp_path / "missing.csv")]) == 1


def test_local_map_metres_over_1000_are_an_error_too(tmp_path):
    # 5000, 12000: local metres of a 20 km map, not CRS coordinates
    big = (E0, N0, E0 + 20480, N0 + 20480)
    f = tmp_path / "s.csv"
    f.write_text(HEAD + _row(SHED, 5000, 12000) + _row(SHED, 700000, 4019020))
    res = hp.check([str(f)], bounds=big)
    assert res["errors"] == 1 and "local map metres" in res["problems"][0]["msg"]
    assert res["warnings"] == 1 and "off the map" in res["problems"][1]["msg"]
    # the object step: an error (counted, listed), not "off the map"
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2.0, 0, E0, 0, -2.0, N0 + 20480),
                       cell_m=2.0, rows=10240, cols=10240, nodata=-999999.0)
    rows, rep = hp.instances({"s": HEAD + _row(SHED, 5000, 12000) + _row(SHED, 700000, 4019020)
                              + _row(SHED, E0 + 5000, N0 + 12000)}, area, None)
    assert len(rows) == 1 and rows[0]["x"] == pytest.approx(5000.0)
    assert rep["errors"] == 1 and rep["outside"] == {"s": 1}
    assert any("line 2: error" in p and "local map metres" in p for p in rep["problems"])


def test_a_placeholder_row_names_a_key_of_the_mapping():
    rows, probs = hp.parse_site(HEAD + _row("PLACEHOLDER_BUSH_A", 600001, 4019001)
                                + _row("PLACEHOLDER_NO_SUCH_KEY", 600002, 4019002), "s")
    assert len(rows) == 2
    assert len(probs) == 1 and probs[0]["line"] == 3 and "no_such_key" in probs[0]["msg"]
    assert "yaw_offset" in hp.__doc__


def test_the_plugin_imports_handplaced_csv_and_keeps_its_offset():
    c = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain",
                          "BB_Features.c"), encoding="utf-8").read()
    files = c[c.index("array<string> files = {"):]
    files = files[:files.index("}")]
    assert '"handplaced"' in files and '"sites"' in files
    assert "HandOffset(name)" in c and '"_z" + cm.ToString()' in c
    # the offset is the row's 9th number, never file Y minus the live ground
    assert "Math.Round(nums[7] * 100)" in c and "nums[1] - pos[1]" not in c


def test_the_shipped_site_files_are_clean_and_on_the_map():
    folder = os.path.join(ROOT, "placements", "point-sur-20k")
    res = hp.check([folder], bounds=(589520, 4009520, 610000, 4030000))
    assert res == {**res, "errors": 0, "warnings": 0} and res["files"] == 15
    rows = []
    for site, text in hp.read_folder(folder).items():
        rows += hp.parse_site(text, site)[0]
    assert all(hp.has_size(r["prefab"]) for r in rows)


def test_the_import_sheet_lists_the_hand_placed_objects(tmp_path, monkeypatch):
    from biome_brain.enfusion_import import build_sheet
    b, _area_, _folder, rep = _build(tmp_path, monkeypatch)
    objects._update_bundle_report(str(b), rep)
    assert "objects/handplaced.csv (3, from placements/<profile>/*.csv)" in build_sheet(str(b))


BARRACKS = ("{56073EA03FCF2043}Prefabs/Structures/Military/Houses/Barracks_01/"
            "Barracks_01_military_white.et")


def test_a_measured_stock_model_covers_its_mesh_box_and_takes_its_outline():
    from biome_brain import prefab_sizes
    assert BARRACKS in prefab_sizes.MEASURED and not hp.is_known(BARRACKS)
    assert hp.has_size(BARRACKS) and hp.has_size(SHED)
    assert not hp.has_size("{0123456789ABCDEF}Prefabs/Structures/Mine/Bunker_01.et")
    sx, sz, ox, oz, _h = prefab_sizes.MEASURED[BARRACKS]
    fp = hp.footprint(BARRACKS, E0, N0, 0.0)
    assert fp.area == pytest.approx(sx * sz, rel=1e-6)
    x0, y0, x1, y1 = fp.bounds
    assert (x1 - x0, y1 - y0) == (pytest.approx(sx), pytest.approx(sz))
    assert ((x0 + x1) / 2 - E0, (y0 + y1) / 2 - N0) == (pytest.approx(ox), pytest.approx(oz))
    turned = hp.footprint(BARRACKS, E0, N0, 90.0).bounds      # +Z points east
    assert turned[2] - turned[0] == pytest.approx(sz) and turned[3] - turned[1] == pytest.approx(sx)
    # a 30 x 16 m mapped outline under it is taken (a 3 m circle would not)
    outline = box(E0 - sx / 2 + ox, N0 - sz / 2 + oz, E0 + sx / 2 + ox, N0 + sz / 2 + oz)
    assert hp.covered_outlines([outline], [{"poly": fp, "structure": True}]) == [0]
    rows, probs = hp.parse_site(HEAD + f'"{BARRACKS}",{E0},{N0},,,,\n', "s")
    assert len(rows) == 1 and probs == []


def test_measured_sizes_are_well_formed():
    from biome_brain import prefab_sizes
    assert len(prefab_sizes.MEASURED) > 50
    for res, v in prefab_sizes.MEASURED.items():
        assert hp.RESOURCE_RE.match(res), res
        assert len(v) == 5 and all(isinstance(x, (int, float)) for x in v), res
        assert v[0] >= 0 and v[1] >= 0 and v[4] > 0, res
        assert res not in hp.KNOWN, res            # stockmodels.py sizes win


CABIN = "{D61A7F2891D457C6}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_square.et"


def test_the_ground_before_a_known_door_is_kept_free(tmp_path):
    # yaw 180: the +Z wall with the door faces south, the door (model x 0.69) is west of the middle
    space, = hp.door_spaces(CABIN, E0 + 100, N0 + 100, 180)
    assert space.contains(Point(E0 + 99.31, N0 + 95.5)) and not space.contains(Point(E0 + 99.31, N0 + 103.5))
    assert hp.door_spaces(SHED, E0, N0, 0) == []
    # yaw 90: +Z is east
    assert hp.door_spaces(CABIN, E0, N0, 90)[0].centroid.x == pytest.approx(E0 + 1.6 + 1.5, abs=0.01)
    area = _area()
    row = {"site": "a", "prefab": CABIN, "structure": True, "x": 100.0, "z": 100.0, "yaw": 180.0,
           "scale": 1.0, "poly": hp.footprint(CABIN, E0 + 100, N0 + 100, 180, 1)}
    hp.write_geojson([row], area, str(tmp_path / hp.GEOJSON))
    g = gpd.read_file(tmp_path / hp.GEOJSON)
    assert list(g["door"]) == [False, True] and list(g["structure"]) == [True, False]


def _site(name):
    text = open(os.path.join(ROOT, "placements", "point-sur-20k", name), encoding="utf-8").read()
    rows, problems = hp.parse_site(text, name)
    assert not problems
    return rows


def _drawn():
    from biome_brain.profile import load_profile
    from biome_brain.roads import drawn_roads
    p = load_profile(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"))
    return drawn_roads(p.sources["roads"])


def test_the_canyon_trails_meet_at_the_footbridge_and_pass_the_cabin_door():
    from shapely.geometry import LineString
    bridge, = [r for r in _site("bixby-footbridge.csv") if "BB_Footbridge_01" in r["prefab"]]
    up, down = [LineString(d["line"]) for d in _drawn() if d["highway"] == "path"]
    t = np.radians(bridge["yaw"])
    at = [(bridge["e"] + s * np.sin(t), bridge["n"] + s * np.cos(t)) for s in (5.6, -7.4)]
    assert down.distance(Point(at[0])) < 1.5 and up.distance(Point(at[1])) < 1.5
    beach = _site("bixby-beach.csv")
    assert not any("BB_Footbridge_01" in r["prefab"] or "Shed_02" in r["prefab"] for r in beach)
    cabin, = [r for r in beach if "House_Wooden_E_1I02" in r["prefab"]]
    poly = hp.footprint(cabin["prefab"], cabin["e"], cabin["n"], cabin["yaw"], 1)
    hall, _porch = hp.door_spaces(cabin["prefab"], cabin["e"], cabin["n"], cabin["yaw"])
    assert 2 < down.distance(poly) < 12 and down.distance(hall) < 8
    for r in beach:
        if r is not cabin and not hp.is_structure(r["prefab"]):
            assert not hall.buffer(-hp.DOOR_CROWN_M).contains(Point(r["e"], r["n"]))
    # no fern or rock on the planks, the landings or the trail
    planks = LineString([(bridge["e"] + s * np.sin(t), bridge["n"] + s * np.cos(t)) for s in (6.5, -8)])
    for r in _site("bixby-footbridge.csv"):
        if r["prefab"] != bridge["prefab"]:
            assert min(g.distance(Point(r["e"], r["n"])) for g in (planks, up, down)) > 1.7


def test_the_canyon_cabins_are_wooden_and_stand_clear_of_each_other():
    rows = [r for r in _site("bixby-canyon-cabins.csv") if "BB_DoorStep_01" not in r["prefab"]]
    assert len(rows) == 26
    polys = [hp.footprint(r["prefab"], r["e"], r["n"], r["yaw"], r["scale"]) for r in rows]
    for i, r in enumerate(rows):
        assert r["prefab"] in prefab_sizes.DOORS and hp.has_size(r["prefab"])
        assert all(k not in r["prefab"] for k in ("Village", "Prefab_2", "Barn", "Metal"))
        assert all(polys[i].intersection(q).area < 1 for q in polys[:i])


def test_the_plank_steps_lie_before_a_hall_door():
    """Whole boards, along the landing (its edge is 4.39 m west of the pivot), not in it."""
    n = 0
    for site in ("bixby-beach.csv", "bixby-canyon-cabins.csv"):
        rows = _site(site)
        houses = [r for r in rows if "House_Wooden_E_1I02" in r["prefab"]]
        for r in (r for r in rows if "BB_DoorStep_01" in r["prefab"]):
            h = min(houses, key=lambda h: np.hypot(h["e"] - r["e"], h["n"] - r["n"]))
            t, de, dn = np.radians(h["yaw"]), r["e"] - h["e"], r["n"] - h["n"]
            x, z = de * np.cos(t) - dn * np.sin(t), de * np.sin(t) + dn * np.cos(t)
            assert z == pytest.approx(1.27, abs=0.05) and (h["yaw"] - r["yaw"]) % 360 == 90
            assert min(abs(x + 4.63), abs(x + 5.05)) < 0.05
            n += 1
    assert n == 4


def test_two_buildings_in_a_line_cover_one_long_outline():
    from shapely.geometry import box
    long = box(0, 0, 32, 10)
    halves = [{"poly": box(x, 1, x + 9, 9), "structure": True} for x in (1, 14)]
    assert hp.covered_outlines([long], halves[:1]) == [] and hp.covered_outlines([long], halves) == [0]


def test_a_door_in_a_side_wall_keeps_the_ground_on_its_own_side():
    res = next(k for k in prefab_sizes.DOORS if "House_Wooden_E_1I02" in k)
    west, porch = hp.door_spaces(res, E0, N0, 0)
    assert west.centroid.x == pytest.approx(E0 - 4.2, abs=0.01) and west.centroid.y == pytest.approx(N0 + 1.27, abs=0.01)
    assert porch.centroid.y == pytest.approx(N0 + 5.5, abs=0.01)


def test_the_tan_boulders_are_in_the_addon_under_the_names_the_rows_use():
    import re
    text = open(os.path.join(ROOT, "placements", "point-sur-20k", "bixby-bridge-viewpoint.csv"),
                encoding="utf-8").read()
    used = set(re.findall(r'\{([0-9A-F]{16})\}(Prefabs/Rocks/BiomeBrain/ShoreRocks/BB_TanBoulder_\d+\.et)', text))
    assert len(used) == 3 and "ForestStone" not in text
    addon = os.path.join(ROOT, "enfusion", "addon")
    from biome_brain import notches
    for guid, path in used:
        assert notches.ready(f"{{{guid}}}{path}")       # a stock model: nothing to import, the rows are placed
        assert guid in open(os.path.join(addon, path + ".meta"), encoding="utf-8").read()
        body = open(os.path.join(addon, path), encoding="utf-8").read()
        assert '"Common/Materials/Physics/stone"' in body and '"08__Default"' in body   # the model's own slots
        for g, m in re.findall(r'AssignedMaterial "\{([0-9A-F]{16})\}([^"]+)"', body):
            assert os.path.exists(os.path.join(addon, m))
            assert g in open(os.path.join(addon, m + ".meta"), encoding="utf-8").read()
