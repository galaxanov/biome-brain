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


def _dem():
    """A creek valley along north = 100 m falling east."""
    x, z = _grid()
    return (30.0 - 0.02 * x + 0.3 * np.abs(z - 100.0)).astype("float32")


def _river_splines(text):
    out = []
    for block in text.split("\nSplineShapeEntity River_")[1:]:
        o = [float(v) for v in block.split(" coords ")[1].split("\n")[0].split()]
        pts = [tuple(o[k] + float(v) for k, v in enumerate(ln.split()[1:4]))
               for ln in block.splitlines() if ln.strip().startswith("Position ")]
        out.append(np.array(pts))
    return out


def _build(tmp_path, highway="primary", kind="stream"):
    from biome_brain.rio import write_heightmap
    area, dem = _area(), _dem()
    odir = tmp_path / "objects"
    odir.mkdir()
    roads = gpd.GeoDataFrame({"highway": [highway]}, geometry=[LineString(
        [(LEFT + ROAD_X, TOP - 5), (LEFT + ROAD_X, TOP - 195)])], crs=area.crs)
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
    assert counts["crossings"] == 1 and len(beds) == 1
    assert gaps == [pytest.approx((ROAD_X - 7.0, ROAD_X + 7.0))]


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
