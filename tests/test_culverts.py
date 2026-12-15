"""Culverts: a waterway passes under a road of roads.layer (roadlayer.CULVERT_*)."""

import json

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from affine import Affine                                   # noqa: E402
from shapely.geometry import LineString                     # noqa: E402

from biome_brain import roadlayer                            # noqa: E402
from biome_brain.area import TerrainArea                     # noqa: E402

LEFT, TOP = 600000.0, 4020000.0
ROAD_X = 100.0                  # the road runs north-south along this local easting


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2.0, 0, LEFT, 0, -2.0, TOP),
                       cell_m=2.0, rows=100, cols=100, nodata=-999999.0)


def _grid():
    rows, cols = np.mgrid[0:100, 0:100]
    return (cols + 0.5) * 2.0, (100 - rows - 0.5) * 2.0         # local x, z of each cell


def _dem(side=0.3):
    """A creek valley along north = 100 m falling east, its sides `side` steep."""
    x, z = _grid()
    return (30.0 - 0.02 * x + side * np.abs(z - 100.0)).astype("float32")


def _river_splines(text):
    out = []
    for block in text.split("\nSplineShapeEntity River_")[1:]:
        o = [float(v) for v in block.split(" coords ")[1].split("\n")[0].split()]
        pts = [tuple(o[k] + float(v) for k, v in enumerate(ln.split()[1:4]))
               for ln in block.splitlines() if ln.strip().startswith("Position ")]
        out.append(np.array(pts))
    return out


def _build(tmp_path, highway="primary", kind="stream", bridge=None, road=None, side=0.3):
    from biome_brain.rio import write_heightmap
    area, dem = _area(), _dem(side)
    odir = tmp_path / "objects"
    odir.mkdir()
    road = road or [(ROAD_X, 5), (ROAD_X, 195)]          # local x, distance south of TOP
    roads = gpd.GeoDataFrame({"highway": [highway], "bridge": [bridge]}, geometry=[LineString(
        [(LEFT + x, TOP - d) for x, d in road])], crs=area.crs)
    roadlayer.write_roads_layer(roads, area, dem, str(tmp_path / "roads.layer"),
                                ref_csv_path=str(odir / "roads_reference.csv"), guardrails=False)
    write_heightmap(dem, area, str(tmp_path / "heightmap.asc"),
                    tif_path=str(tmp_path / "heightmap.tif"))
    hoff = tmp_path / "handoff"
    hoff.mkdir()
    (hoff / "surface_layers.json").write_text(json.dumps({"layers": []}))
    g = gpd.GeoDataFrame({"kind": [kind], "name": ["Creek"]}, geometry=[LineString(
        [(LEFT + 5, TOP - 100), (LEFT + 195, TOP - 100)])], crs=area.crs)
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"),
                                       carve_asc=str(tmp_path / "heightmap.asc"),
                                       rocks_csv=str(odir / "rocks.csv"), handoff=str(hoff),
                                       roads_layer=str(tmp_path / "roads.layer"))
    return rep, dem


@pytest.mark.parametrize("kind", ["stream", "river"])
def test_a_creek_passes_under_a_road_through_a_culvert(tmp_path, kind):
    from PIL import Image
    rep, dem = _build(tmp_path, kind=kind)
    assert rep["culverts"]["crossings"] == 1
    splines = _river_splines((tmp_path / "rivers.layer").read_text())
    assert len(splines) == 2
    up, down = sorted(splines, key=lambda p: p[0, 0])
    # the drawn road (striped primary: RoadWidth 10) plus the margin stays open
    gap = 5.0 + roadlayer.CULVERT_MARGIN_M
    assert up[:, 0].max() <= ROAD_X - gap + 0.01 and down[:, 0].min() >= ROAD_X + gap - 0.01
    assert down[:, 0].min() - up[:, 0].max() < 2 * gap + 2 * roadlayer.SPLINE_SEG_MIN_M
    # each piece flows east, downhill, with its 4-12 m points; the culvert too
    for p in (up, down):
        seg = np.hypot(np.diff(p[:, 0]), np.diff(p[:, 2]))
        assert np.all(np.diff(p[:, 0]) > 0)
        assert seg.min() >= roadlayer.SPLINE_SEG_MIN_M - 1e-3
        assert seg.max() <= roadlayer.SPLINE_SEG_MAX_M + 1e-3
    ys = np.concatenate([up[:, 1], down[:, 1]])
    assert np.all(np.diff(ys) <= 1e-6)
    # under the road bed (half width + shoulder) no cut, no pebbles, no boulder
    x, z = _grid()
    bed = (np.abs(x - ROAD_X) < 5.0 + roadlayer.CULVERT_SHOULDER_M - 1.0)
    with rasterio.open(tmp_path / "heightmap.tif") as ds:
        ground = ds.read(1)
    assert np.allclose(ground[bed], dem[bed], atol=1e-3)
    assert (dem - ground)[np.abs(z - 100) < 2].max() > 0.05         # cut elsewhere
    from biome_brain.bundle_trees import read_asc
    assert np.allclose(read_asc(str(tmp_path / "heightmap.asc"))[bed], dem[bed], atol=0.01)
    paint = np.array(Image.open(tmp_path / "handoff" / "surface_riverbed.png")) > 0
    assert paint.any() and not paint[bed].any()
    rocks = [ln.split() for ln in (tmp_path / "objects" / "rocks.csv").read_text().splitlines()]
    assert all(abs(float(r[1]) - ROAD_X) >= 5.0 + roadlayer.CULVERT_SHOULDER_M for r in rocks)


def test_a_foot_trail_fords_the_creek(tmp_path):
    rep, dem = _build(tmp_path, highway="footway")
    assert "culverts" not in rep
    assert len(_river_splines((tmp_path / "rivers.layer").read_text())) == 1


def test_a_bridge_over_the_water_is_left_alone_one_on_the_ground_is_not():
    pts = [{"x": float(x), "y": 20.0 - 0.01 * x, "z": 100.0} for x in range(0, 201, 10)]
    road = {"line": LineString([(ROAD_X, 0), (ROAD_X, 200)]), "s": np.array([0.0, 200.0]),
            "half": 4.0, "bridge": True, "hw": "primary"}
    counts = {}
    gaps, beds = roadlayer._culvert_gaps(pts, [dict(road, y=np.array([30.0, 30.0]))], counts)
    assert gaps == [] and beds == [] and counts == {"bridges_left": 1}
    gaps, beds = roadlayer._culvert_gaps(pts, [dict(road, y=np.array([19.5, 19.5]))], counts)
    assert counts["crossings"] == 1 and counts["bridges_cut"] == 1 and len(beds) == 1
    assert gaps == [pytest.approx((ROAD_X - 7.0, ROAD_X + 7.0))]
    # a mapped bridge over a river is left alone even on the ground (no dam)
    counts = {}
    gaps, beds = roadlayer._culvert_gaps(pts, [dict(road, y=np.array([19.5, 19.5]))], counts,
                                         kind="river")
    assert gaps == [] and beds == [] and counts == {"bridges_left": 1}


def test_cut_pieces_keep_their_spacing_and_short_ones_go():
    pts = [{"x": float(x), "y": 10.0 - 0.01 * x, "z": 0.0} for x in range(0, 101, 10)]
    w = np.full(len(pts), 3.0)
    counts = {}
    # a 3 m stub before the gap goes; the piece after starts on its own point
    parts = roadlayer._cut_reach(pts, w, [(3.0, 50.0)], counts)
    assert counts == {"pieces_left_out": 1} and len(parts) == 1
    assert parts[0][0][0]["x"] == 50.0 and len(parts[0][1]) == len(parts[0][0])
    # an end point at the gap's edge where that leaves 4 m or more, else none
    parts = roadlayer._cut_reach(pts, w, [(45.0, 57.0)])
    assert [p["x"] for p in parts[0][0]][-2:] == [40.0, 45.0]
    assert parts[0][0][-1]["y"] == pytest.approx(10.0 - 0.45)
    assert parts[1][0][0]["x"] == 60.0
    for ppts, _w in parts:
        xs = np.array([p["x"] for p in ppts])
        assert np.diff(xs).min() >= roadlayer.SPLINE_SEG_MIN_M and np.diff(xs).max() <= 12.0


def test_many_roads_only_the_crossing_one_opens_the_channel():
    pts = [{"x": float(x), "y": 20.0 - 0.01 * x, "z": 100.0} for x in range(0, 201, 10)]
    roads = [{"line": LineString([(x, 0), (x, 60)]), "y": np.array([20.0, 20.0]),
              "s": np.array([0.0, 60.0]), "half": 4.0, "bridge": False, "hw": "residential"}
             for x in range(0, 200, 20)]                  # ten roads south of the creek
    roads.append({"line": LineString([(ROAD_X + 5, 0), (ROAD_X + 5, 200)]),
                  "y": np.array([20.0, 20.0]), "s": np.array([0.0, 200.0]), "half": 4.0,
                  "bridge": False, "hw": "primary"})
    counts = {}
    gaps, _beds = roadlayer._culvert_gaps(pts, roads, counts)
    assert counts == {"crossings": 1}
    assert gaps == [pytest.approx((ROAD_X - 2.0, ROAD_X + 12.0))]


def test_water_running_beside_a_road_stays_one_spline():
    pts = [{"x": float(x), "y": 20.0 - 0.01 * x, "z": 100.0} for x in range(0, 201, 10)]
    # a road along the creek, its bed edge (half 4 + 1.5) 1.5 m off the line
    beside = {"line": LineString([(40, 107), (160, 107)]), "y": np.array([20.0, 20.0]),
              "s": np.array([0.0, 120.0]), "half": 4.0, "bridge": False, "hw": "primary"}
    counts = {}
    gaps, beds = roadlayer._culvert_gaps(pts, [beside], counts, water_half=1.5)
    assert gaps == [] and len(beds) == 1 and counts == {"beside": 1}
    # the same road reaching the creek's end: the creek runs onto it there
    end = dict(beside, line=LineString([(120, 107), (230, 107)]))
    counts = {}
    gaps, _beds = roadlayer._culvert_gaps(pts, [end], counts, water_half=1.5)
    assert counts == {"touches": 1} and len(gaps) == 1 and gaps[0][1] == pytest.approx(200.0)
    # a crossing road that also runs along the creek further on: only the
    # stretch with the crossing opens, not the one beside
    bend = dict(beside, line=LineString([(30, 0), (30, 107), (160, 107)]),
                s=np.array([0.0, 107.0, 237.0]), y=np.array([20.0, 20.0, 20.0]))
    counts = {}
    gaps, _beds = roadlayer._culvert_gaps(pts, [bend], counts, water_half=1.5)
    assert counts == {"crossings": 1} and len(gaps) == 1
    assert gaps[0][0] < 30.0 < gaps[0][1] and gaps[0][1] < 50.0


def test_a_creek_beside_a_road_keeps_its_water_and_the_bed_its_ground(tmp_path):
    # a primary road (RoadWidth 10) along the creek, 7 m north of it: its
    # bed edge 0.5 m off the line, within reach of the water ribbon
    rep, dem = _build(tmp_path, road=[(40, 93), (160, 93)])
    c = rep["culverts"]
    assert c["crossings"] == 0 and c["touches"] == 0 and c["beside"] == 1
    assert len(_river_splines((tmp_path / "rivers.layer").read_text())) == 1
    x, z = _grid()
    bed = (x > 45) & (x < 155) & (np.abs(z - 107.0) < 5.0 + roadlayer.CULVERT_SHOULDER_M - 1.0)
    with rasterio.open(tmp_path / "heightmap.tif") as ds:
        assert np.allclose(ds.read(1)[bed], dem[bed], atol=1e-3)


@pytest.mark.parametrize("kind,splines", [("river", 1), ("stream", 2)])
def test_a_mapped_bridge_through_roads_reference(tmp_path, kind, splines):
    """bridge=1 in roads_reference.csv: over a river it is left alone, over a
    creek on the ground it is a culvert (write_rivers_layer reads the csv)."""
    # a shallow valley: the road spline lies on the ground over the water
    rep, _dem = _build(tmp_path, kind=kind, bridge="yes", side=0.05)
    ref = (tmp_path / "objects" / "roads_reference.csv").read_text().splitlines()
    assert ref[0].split(",")[-1] == "bridge" and ref[1].split(",")[-1] == "1"
    assert rep["culverts"]["bridges_left"] == (1 if kind == "river" else 0)
    assert rep["culverts"]["bridges_cut"] == (0 if kind == "river" else 1)
    assert len(_river_splines((tmp_path / "rivers.layer").read_text())) == splines


def test_export_water_passes_the_roads_layer_on(tmp_path, monkeypatch):
    from biome_brain import features
    from biome_brain.rio import write_heightmap
    area, dem = _area(), _dem()
    bundle = tmp_path / "b"
    odir = bundle / "objects"
    odir.mkdir(parents=True)
    roads = gpd.GeoDataFrame({"highway": ["primary"]}, geometry=[LineString(
        [(LEFT + ROAD_X, TOP - 5), (LEFT + ROAD_X, TOP - 195)])], crs=area.crs)
    roadlayer.write_roads_layer(roads, area, dem, str(bundle / "roads.layer"),
                                ref_csv_path=str(odir / "roads_reference.csv"), guardrails=False)
    write_heightmap(dem, area, str(bundle / "heightmap.asc"))
    lines = gpd.GeoDataFrame({"waterway": ["stream"], "name": ["Creek"]}, geometry=[LineString(
        [(LEFT + 5, TOP - 100), (LEFT + 195, TOP - 100)])], crs=area.crs)
    monkeypatch.setattr(features, "_fetch", lambda a, tags, label, **k:
                        lines if label == "waterways" else None)
    rep = features.export_water(area, str(odir), dem=dem, roads_layer=str(bundle / "roads.layer"))
    assert rep["counts"]["river_splines"] == 2


def test_the_builds_hand_their_roads_layer_to_the_rivers():
    import inspect
    import re
    from biome_brain import bundle_full, pipeline
    for mod in (pipeline, bundle_full):
        assert re.search(r'roads_layer=os\.path\.join\([^)]*"roads\.layer"\)', inspect.getsource(mod))


def test_a_creek_under_a_bridge_deck_flows_on_whole(tmp_path):
    """A bridge way over the valley becomes a deck (bridges.py): the creek under
    it keeps its spline whole, its cut, pebbles and boulders; the approach roads
    at either end are roads like any other."""
    from PIL import Image
    from biome_brain import bridges
    from biome_brain.rio import write_heightmap
    area = _area()
    x, z = _grid()            # a valley 13 m deep, a level road bench either side
    dem = (30.0 - 0.02 * x + 0.3 * np.minimum(np.abs(z - 100.0), 45.0)).astype("float32")
    odir = tmp_path / "objects"
    odir.mkdir()
    # road - bridge - road, north to south across the creek (local z 100)
    parts = [[(ROAD_X, 5), (ROAD_X, 50)], [(ROAD_X, 50), (ROAD_X, 150)],
             [(ROAD_X, 150), (ROAD_X, 195)]]
    roads = gpd.GeoDataFrame({"highway": ["primary"] * 3, "bridge": [None, "yes", None]},
                             geometry=[LineString([(LEFT + x, TOP - d) for x, d in p])
                                       for p in parts], crs=area.crs)
    write_heightmap(dem, area, str(tmp_path / "heightmap.asc"),
                    tif_path=str(tmp_path / "heightmap.tif"))
    rrep = roadlayer.write_roads_layer(
        roads, area, dem, str(tmp_path / "roads.layer"),
        ref_csv_path=str(odir / "roads_reference.csv"), guardrails=False,
        bridges=bridges.settings({"bridges": {"enabled": True}}))
    assert len(rrep["bridges"]["bridges"]) == 1
    layer = (tmp_path / "roads.layer").read_text()
    assert layer.count(roadlayer.DECK_MARK) == 1
    # the painted lines stop at the deck (it carries none)
    marks = (tmp_path / "road_markings.layer").read_text()
    o, zs = None, []
    for ln in marks.splitlines():
        if ln.startswith(" coords "):
            o = [float(v) for v in ln.split()[1:4]]
        elif ln.strip().startswith("Position "):
            zs.append(o[2] + float(ln.split()[3]))
    zs = np.array(zs)
    assert len(zs) and not (np.abs(zs - 100.0) < 40.0).any()
    with rasterio.open(tmp_path / "heightmap.tif") as ds:
        graded = ds.read(1)
    hoff = tmp_path / "handoff"
    hoff.mkdir()
    (hoff / "surface_layers.json").write_text(json.dumps({"layers": []}))
    g = gpd.GeoDataFrame({"kind": ["stream"], "name": ["Creek"]}, geometry=[LineString(
        [(LEFT + 5, TOP - 100), (LEFT + 195, TOP - 100)])], crs=area.crs)
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"),
                                       carve_asc=str(tmp_path / "heightmap.asc"),
                                       rocks_csv=str(odir / "rocks.csv"), handoff=str(hoff),
                                       roads_layer=str(tmp_path / "roads.layer"))
    c = rep["culverts"]
    assert c["decks_over"] == 1 and c["crossings"] == 0 and c["bridges_left"] == 0
    assert len(_river_splines((tmp_path / "rivers.layer").read_text())) == 1
    # under the deck the channel is cut and painted as anywhere else
    under = (np.abs(x - ROAD_X) < 4.0) & (np.abs(z - 100.0) < 2.0)
    with rasterio.open(tmp_path / "heightmap.tif") as ds:
        ground = ds.read(1)
    assert (graded - ground)[under].max() > 0.05
    paint = np.array(Image.open(hoff / "surface_riverbed.png")) > 0
    assert paint[under].any()
