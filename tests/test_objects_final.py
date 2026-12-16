"""The object step of a bundle build: picked last, on the bundle's own final
heights and road lines, so `biome-brain objects <bundle>` with nothing edited
gives the same CSVs; fences and walls along a road are moved off its surface;
the road lines are kept for the objects when no roads are exported."""

import json
import os
import re
import shutil

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, Point, box               # noqa: E402

from biome_brain import objects, roadlayer                        # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 400
ROAD_Z = 200.0
CSVS = ("buildings.csv", "fences.csv", "walls.csv", "powerlines.csv", "powertowers.csv",
        "sites.csv", "guardrails.csv")


def _area(size=SIZE):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + size),
                       cell_m=1.0, rows=size, cols=size, nodata=-999999.0)


def _gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols, geometry=list(geoms), crs=CRS)


def _reg(area, dem=None):
    return {"dem": np.full(area.shape, 12.0, "float32") if dem is None else dem,
            "land": np.ones(area.shape, bool)}


def _middles(rows, kind="fence"):
    """(easting, northing) of each piece's middle (rows of piece_rows; the
    yaw holds the model's yaw_offset)."""
    off = float(objects.default_mapping()[kind].get("yaw_offset", 0.0))
    out = []
    for r in rows:
        e, n = r["x"] + E0, r["z"] + N0
        out.append(objects._piece_middle((e, n, r["yaw"] - off, r["length_m"])))
    return out


def _fence_entry():
    return objects.default_mapping()["fence"]


# --------------------------------------------------------------------------- #
# fences and walls along a road
# --------------------------------------------------------------------------- #
def test_a_fence_along_a_road_is_moved_off_its_surface():
    area = _area(1000)
    road = LineString([(E0 + 100, N0 + 500), (E0 + 900, N0 + 500)])
    roads = objects._Roads([(road, "service")])            # 3.5 m wide
    want = 3.5 / 2 + objects.ROAD_SIDE_M
    for off in (0.8, -1.2):                                # on the surface, both sides
        fence = _gdf([LineString([(E0 + 200, N0 + 500 + off), (E0 + 700, N0 + 500 + off)])])
        notes = {}
        rows = objects.line_instances(fence, area, _reg(area), _fence_entry(), kind="fence",
                                      roads=roads, notes=notes)
        assert len(rows) > 50 and notes["moved_off_road"] > 0
        for e, n in _middles(rows):
            assert abs(road.distance(Point(e, n)) - want) < 0.05
            assert (n - N0 - 500) * off > 0                # it stays on its own side
            assert not roads.on_surface(e, n)


def test_a_fence_drawn_on_the_centreline_goes_to_the_side_it_leaves_on():
    area = _area(1000)
    road = LineString([(E0 + 100, N0 + 500), (E0 + 900, N0 + 500)])
    roads = objects._Roads([(road, "service")])
    # along the centreline, then away north
    fence = _gdf([LineString([(E0 + 200, N0 + 500), (E0 + 400, N0 + 500),
                              (E0 + 400, N0 + 600)])])
    rows = objects.line_instances(fence, area, _reg(area), _fence_entry(), kind="fence",
                                  roads=roads)
    mids = _middles(rows)
    assert mids and all(not roads.on_surface(e, n) for e, n in mids)
    along = [(e, n) for e, n in mids if n - N0 < 510]
    assert along and all(n - N0 > 500 for _e, n in along)


def test_a_fence_squeezed_between_two_roads_is_left_out():
    area = _area(1000)
    roads = objects._Roads([(LineString([(E0 + 100, N0 + 500), (E0 + 900, N0 + 500)]), "service"),
                            (LineString([(E0 + 100, N0 + 503), (E0 + 900, N0 + 503)]), "service")])
    fence = _gdf([LineString([(E0 + 200, N0 + 501.5), (E0 + 700, N0 + 501.5)])])
    notes = {}
    rows = objects.line_instances(fence, area, _reg(area), _fence_entry(), kind="fence",
                                  roads=roads, notes=notes)
    assert all(not roads.on_surface(e, n) for e, n in _middles(rows))
    assert len(rows) < 5


def test_walls_are_moved_too_and_a_fence_clear_of_the_road_is_untouched():
    area = _area(1000)
    road = LineString([(E0 + 100, N0 + 500), (E0 + 900, N0 + 500)])
    roads = objects._Roads([(road, "primary")])            # 8 m wide
    wall = _gdf([LineString([(E0 + 300, N0 + 497), (E0 + 360, N0 + 497)])])
    rows = objects.line_instances(wall, area, _reg(area), objects.default_mapping()["wall"],
                                  kind="wall", roads=roads)
    assert rows and all(road.distance(Point(e, n)) >= 4.5 - 0.05 for e, n in _middles(rows, "wall"))
    clear = _gdf([LineString([(E0 + 200, N0 + 530), (E0 + 700, N0 + 530)])])
    a = objects.line_instances(clear, area, _reg(area), _fence_entry(), kind="fence",
                               roads=roads)
    b = objects.line_instances(clear, area, _reg(area), _fence_entry(), kind="fence")
    assert a == b


# --------------------------------------------------------------------------- #
# the build's object step and a re-pick
# --------------------------------------------------------------------------- #
class _Prof:
    name = "t"
    sources: dict = {}
    output: dict = {}


def _fake_osm(monkeypatch, layers):
    from biome_brain import osm

    def fetch(area, tags, *, name, cache_dir=None, ttl_days=30, keep_geom=None):
        if name not in layers:
            raise RuntimeError(f"OSM download of '{name}' failed")
        return osm._postprocess(layers[name], area, keep_geom)
    monkeypatch.setattr(osm, "fetch_features", fetch)


def _layers():
    road = N0 + ROAD_Z
    return {
        "buildings": _gdf([box(E0 + 100, road + 20, E0 + 112, road + 28),
                           box(E0 + 250, road + 15, E0 + 258, road + 21)],
                          building=["house", "shed"]),
        # one fence on the road's surface along it, one across it, a wall
        "barriers": _gdf([LineString([(E0 + 60, road + 1.0), (E0 + 200, road + 1.0)]),
                          LineString([(E0 + 300, road - 40), (E0 + 300, road + 40)]),
                          LineString([(E0 + 120, road + 40), (E0 + 160, road + 40)])],
                         barrier=["fence", "fence", "wall"]),
        "powerlines": _gdf([LineString([(E0 + 50, road + 100), (E0 + 350, road + 100)])],
                           power=["line"]),
        "powertowers": _gdf([Point(E0 + 100, road + 100)], power=["pole"]),
        "sites": _gdf([Point(E0 + 200, road + 60)], man_made=["water_tower"], tourism=[None]),
    }


def _dem():
    """Level ground at 50 m with a 20 m drop south of the road (guard rails)."""
    dem = np.full((SIZE, SIZE), 50.0, "float32")
    rows = SIZE - 1 - np.arange(SIZE)
    dem[np.ix_(rows[: int(ROAD_Z - 8)], np.arange(SIZE))] = 30.0
    return dem


def _build(tmp_path, monkeypatch, *, with_roads=True):
    """A bundle the way `run` makes it: heightmap.asc whose heights differ
    from the build's DEM (a river channel cut, the text's precision), the
    sources gathered, roads.layer (or no roads exported), then the object
    step. Returns (bundle, area, the build's DEM)."""
    area = _area()
    b = tmp_path / "bundle"
    odir = b / "objects"
    odir.mkdir(parents=True)
    left, bottom, right, top = area.bounds
    json.dump({"crs": CRS, "grid": {"bounds": [left, bottom, right, top], "cell_m": 1.0,
                                    "rows": area.rows, "cols": area.cols}},
              open(b / "manifest.json", "w"))
    dem = _dem()
    shipped = dem + 0.123456
    shipped[:, 150:154] -= 0.6                         # a channel cut across the map
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {area.cols}\nnrows {area.rows}\nxllcorner {left}\nyllcorner {bottom}\n"
                "cellsize 1\nNODATA_value -9999\n")
        np.savetxt(f, shipped, fmt="%.3f")
    _fake_osm(monkeypatch, _layers())
    src, mapping, _meta = objects.gather_objects(area, _Prof(), str(odir), source="osm")
    unknown = objects.write_object_sources(src, area, str(odir))
    rgdf = _gdf([LineString([(E0 + 20, N0 + ROAD_Z), (E0 + 380, N0 + ROAD_Z)])],
                highway=["primary"])
    if with_roads:
        roadlayer.write_roads_layer(rgdf, area, dem, str(b / "roads.layer"),
                                    ref_csv_path=str(odir / "roads_reference.csv"),
                                    guardrails=False)
    objects.write_road_lines(None if with_roads else rgdf, area, str(odir))
    rep = objects.place_bundle_objects(str(b), area, mapping=mapping, unknown=unknown)
    return b, area, dem, rep


@pytest.mark.parametrize("with_roads", [True, False])
def test_the_build_and_a_repick_write_the_same_csvs(tmp_path, monkeypatch, with_roads):
    b, area, _dem_, rep = _build(tmp_path, monkeypatch, with_roads=with_roads)
    assert rep["counts"]["fence"] > 20 and rep["counts"]["buildings"] == 2
    assert ("guardrails" in rep) == with_roads
    assert os.path.exists(b / "objects" / objects.ROAD_LINES_FILE) != with_roads
    built = {n: (b / "objects" / n).read_bytes() for n in CSVS
             if (b / "objects" / n).exists()}
    if with_roads:
        assert built["guardrails.csv"].count(b"\n") > 10
    copy = tmp_path / "copy"
    shutil.copytree(b, copy)
    from biome_brain import osm
    monkeypatch.setattr(osm, "fetch_features", None)    # a re-pick downloads nothing
    objects.refresh_bundle_objects(str(copy))
    for n, data in built.items():
        assert (copy / "objects" / n).read_bytes() == data, n


def test_the_object_step_stands_on_the_shipped_heights_and_keeps_off_the_road(tmp_path,
                                                                              monkeypatch):
    b, area, dem, _rep = _build(tmp_path, monkeypatch, with_roads=False)
    ground = objects.bundle_ground(str(b), area)
    assert not np.allclose(ground, dem)
    from biome_brain.grounding import sampler
    at = sampler(ground, area)
    roads = objects._Roads(objects.bundle_roads(str(b), area))
    assert len(roads) == 1
    for name in ("fences.csv", "walls.csv", "buildings.csv"):
        for line in (b / "objects" / name).read_text().splitlines():
            q = line.index('"', 1)
            x, y, z = (float(t) for t in line[q + 1:].split()[:3])
            assert abs(y - at(x, z)) < 0.02, name           # as the Workbench terrain holds it
    for line in (b / "objects" / "fences.csv").read_text().splitlines():
        q = line.index('"', 1)
        v = [float(t) for t in line[q + 1:].split()]
        prefab = line[1:q]
        ln = next(l for p, l in objects._entry_pieces(objects.default_mapping()["fence"])
                  if p == prefab)
        off = float(objects.default_mapping()["fence"].get("yaw_offset", 0.0))
        e, n = objects._piece_middle((v[0] + E0, v[2] + N0, v[3] - off, ln))
        assert not roads.on_surface(e, n)


@pytest.mark.parametrize("module", ["pipeline", "bundle_full"])
def test_the_build_picks_the_objects_after_the_features_and_roads(module):
    src = open(os.path.join(ROOT, "src", "biome_brain", module + ".py"), encoding="utf-8").read()
    assert "export_objects(" not in src
    at = {k: src.index(k + "(") for k in ("gather_objects", "export_features",
                                          "write_roads_layer", "write_road_lines",
                                          "export_roadside_fences", "place_bundle_objects",
                                          "write_bundle_vegetation_outlines")}
    # roads before the features: the rivers pass under them (culverts)
    assert (at["gather_objects"] < at["write_roads_layer"] < at["write_road_lines"]
            < at["export_features"] < at["export_roadside_fences"]
            < at["place_bundle_objects"]
            < at["write_bundle_vegetation_outlines"])
    # the rocks keep off the cut banks, which are painted after the other objects:
    # placed before, a second build into the same folder lost 30 of them
    assert at["place_bundle_objects"] < src.index("write_ground_edges(") < src.index("place_bundle_outcrops(")
    assert re.search(r"place_bundle_objects\(.{0,200}?outcrops=False", src, re.S)
    # the rails are laid by the object step, on the shipped heights
    assert re.search(r"write_roads_layer\(.{0,400}?guardrails=False", src, re.S)
