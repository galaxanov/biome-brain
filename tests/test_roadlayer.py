"""roads.layer export: OSM highway -> prefab mapping, terrain-following spline
simplify/chunk, and the spline-only .layer + reference CSV. Offline."""

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from affine import Affine                                   # noqa: E402
from shapely.geometry import LineString, MultiLineString    # noqa: E402

from biome_brain import roadlayer                            # noqa: E402
from biome_brain.area import TerrainArea                     # noqa: E402


def _area(rows=50, cols=50, cell=2.0):
    # SW corner (left, bottom) = (600000, 4019900); +X east, +Z north.
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(cell, 0, 600000, 0, -cell, 4020000),
                       cell_m=cell, rows=rows, cols=cols, nodata=-999999.0)


def test_tag_for_highway():
    assert roadlayer.tag_for_highway("motorway")["prefab"] == "RG_Road_Asphalt_E_03"
    assert roadlayer.tag_for_highway("path")["prefab"] == "RG_TrailDirt_01"
    assert roadlayer.tag_for_highway("path")["surface"] == "dirt"
    assert roadlayer.tag_for_highway("track")["prefab"] == "RG_TrailGravel_01"
    # Geofabrik track_grade1..5 fold onto `track` (gravel), not the asphalt default
    assert roadlayer.tag_for_highway("track_grade3")["prefab"] == "RG_TrailGravel_01"
    assert roadlayer.tag_for_highway("track_grade1")["surface"] == "gravel"
    # unknown highway -> safe narrow-asphalt default, still a known prefab
    t = roadlayer.tag_for_highway("raceway")
    assert t["prefab"] in roadlayer.KNOWN_ROAD_PREFABS


def test_fully_qualified_prefab():
    fq = roadlayer.fully_qualified_road_prefab("RG_TrailDirt_01")
    assert fq == ("{47E7068FE332800D}PrefabLibrary/DefaultLibrary/Generators/"
                  "Roads/Dirt/RG_TrailDirt_01.et")
    assert roadlayer.fully_qualified_road_prefab("RG_Road_Asphalt_E_02").endswith(
        "/Asphalt/RG_Road_Asphalt_E_02.et")
    assert roadlayer.fully_qualified_road_prefab("not_a_prefab") is None


def test_validate_snaps_unknown():
    assert roadlayer.validate_road_prefab("RG_Road_Dirt_01") == "RG_Road_Dirt_01"
    assert roadlayer.validate_road_prefab("RG_Made_Up") == "RG_Road_Asphalt_E_01_Narrow"


def test_simplify_keeps_hilltop():
    # A straight plan-view line with a bump in Y: horizontal RDP would drop the
    # middle point, but the vertical error must keep it (road follows terrain).
    pts = [{"x": 0, "y": 0, "z": 0}, {"x": 5, "y": 10, "z": 0},
           {"x": 10, "y": 0, "z": 0}]
    out = roadlayer._simplify(pts)
    assert len(out) == 3
    assert out[1]["y"] == 10


def test_chunk_shares_boundary_vertex():
    pts = [{"x": float(i), "y": 0.0, "z": 0.0} for i in range(250)]
    chunks = roadlayer._chunk(pts, max_pts=100)
    assert len(chunks) == 3
    # consecutive chunks share the boundary vertex exactly
    assert chunks[0][-1] == chunks[1][0]
    assert chunks[1][-1] == chunks[2][0]


def test_write_roads_layer(tmp_path):
    area = _area()
    dem = np.full(area.shape, 12.0, "float32")
    # one asphalt road and one foot trail, both in grid CRS inside the AOI
    road = LineString([(600010, 4019990), (600030, 4019990), (600050, 4019990)])
    trail = LineString([(600010, 4019950), (600040, 4019960)])
    gdf = gpd.GeoDataFrame({"highway": ["secondary", "path"]},
                           geometry=[road, trail], crs="EPSG:32610")
    out = tmp_path / "roads.layer"
    ref = tmp_path / "roads_reference.csv"
    rep = roadlayer.write_roads_layer(gdf, area, dem, str(out),
                                      ref_csv_path=str(ref))
    text = out.read_text()
    assert rep["counts"]["splines"] == 2
    assert rep["counts"]["roads"] == 1 and rep["counts"]["trails"] == 1
    assert text.count("SplineShapeEntity Road_") == 2
    assert "prefab: RG_Road_Asphalt_E_01" in text      # secondary
    assert "prefab: RG_TrailDirt_01" in text           # path
    # local coords: easting 600010 - left 600000 = 10 ; northing 4019990 - bottom
    left, bottom, _r, _t = area.bounds
    assert f"coords {600010 - left:.3f} 12.000 {4019990 - bottom:.3f}" in text
    # reference CSV has a header + one row per spline
    rows = ref.read_text().strip().splitlines()
    assert rows[0].startswith("road_index,highway,surface")
    assert len(rows) == 3


def test_write_multilinestring_and_empty(tmp_path):
    area = _area()
    dem = np.full(area.shape, 0.0, "float32")
    mls = MultiLineString([[(600010, 4019990), (600020, 4019990)],
                           [(600030, 4019980), (600040, 4019980)]])
    gdf = gpd.GeoDataFrame({"highway": ["track"]}, geometry=[mls], crs="EPSG:32610")
    out = tmp_path / "roads.layer"
    rep = roadlayer.write_roads_layer(gdf, area, dem, str(out))
    assert rep["counts"]["splines"] == 2       # both parts emitted

    empty = gpd.GeoDataFrame({"highway": []}, geometry=[], crs="EPSG:32610")
    out2 = tmp_path / "empty.layer"
    rep2 = roadlayer.write_roads_layer(empty, area, dem, str(out2))
    assert rep2["counts"]["splines"] == 0
    assert "No roads or trails" in out2.read_text()


def _spline_points(text):
    import re
    m = re.search(r"coords ([-\d. ]+)\n Points \{(.*?)\n \}", text, re.S)
    ox, oy, oz = map(float, m.group(1).split())
    return [(ox + x, oy + y, oz + z) for x, y, z in
            (map(float, p.split()) for p in re.findall(r"Position ([-\d. ]+)", m.group(2)))]


def test_straight_road_follows_a_dip_between_its_nodes(tmp_path):
    # OSM gives a straight road only its two end nodes; the ground between them
    # dips 6 m. The spline must follow the dip, not bridge it (a bridged spline
    # makes Workbench's road generator raise the ground under the road).
    area = _area(rows=50, cols=100)
    dem = np.full(area.shape, 20.0, "float32")
    dem[:, 40:60] = 14.0                             # a gully across the road
    road = LineString([(600010, 4019950), (600190, 4019950)])
    gdf = gpd.GeoDataFrame({"highway": ["service"]}, geometry=[road], crs="EPSG:32610")
    out = tmp_path / "roads.layer"
    roadlayer.write_roads_layer(gdf, area, dem, str(out))
    pts = _spline_points(out.read_text())
    assert len(pts) > 2
    assert min(y for _x, y, _z in pts) == pytest.approx(14.0)


def test_road_is_clipped_to_the_map(tmp_path):
    area = _area()                                   # 100 m square from x=600000
    dem = np.full(area.shape, 12.0, "float32")
    road = LineString([(600050, 4019950), (600300, 4019950)])   # runs 200 m off the east edge
    gdf = gpd.GeoDataFrame({"highway": ["service"]}, geometry=[road], crs="EPSG:32610")
    out = tmp_path / "roads.layer"
    roadlayer.write_roads_layer(gdf, area, dem, str(out))
    pts = _spline_points(out.read_text())
    assert max(x for x, _y, _z in pts) <= 100.0 + 1e-6
    assert all(y == pytest.approx(12.0) for _x, y, _z in pts)   # no height-0 points


def test_long_road_keeps_its_height_tolerance():
    # a 15 km road over rolling ground, read every 5 m: too many vertices for
    # one spline, so it must be chunked, never simplified more loosely
    x = np.arange(3000) * 5.0
    y = 20 * np.sin(x / 300) + 3 * np.sin(x / 37)
    pts = [{"x": float(a), "y": float(b), "z": 0.0} for a, b in zip(x, y)]
    out = roadlayer._simplify(pts)
    xs = np.array([p["x"] for p in out]); ys = np.array([p["y"] for p in out])
    assert np.abs(np.interp(x, xs, ys) - y).max() <= roadlayer.V_TOL_M + 1e-6
    chunks = roadlayer._chunk(out)
    assert all(len(c) <= roadlayer.MAX_SPLINE_POINTS for c in chunks)


def test_side_hill_sawtooth_is_smoothed_and_capped():
    # Point Sur's light-station road: the OSM line sits a few metres off the
    # road, so every few samples read the slope beside it (5 m lower). The
    # generator marks such jumps as invalid segments (red triangles).
    x = np.arange(0, 200.1, 5.0)
    y = np.full(x.shape, 70.0)
    y[::4] -= 5.0                                    # spikes down the slope
    pts = [{"x": float(a), "y": float(b), "z": 0.0} for a, b in zip(x, y)]
    out = roadlayer._smooth_profile(pts, roadlayer.MAX_GRADE_ROAD)
    ys = np.array([p["y"] for p in out])
    assert np.abs(ys - 70.0).max() < 1.5             # the spikes are gone
    assert (np.abs(np.diff(ys)) / 5.0).max() <= roadlayer.MAX_GRADE_ROAD + 1e-6
    assert [p["x"] for p in out] == [p["x"] for p in pts]


def test_grade_cap_depends_on_the_road_kind():
    # a steady 40% climb: a trail keeps it, a vehicle road is held to 25%
    x = np.arange(0, 100.1, 5.0)
    pts = [{"x": float(a), "y": 0.4 * float(a), "z": 0.0} for a in x]
    trail = np.array([p["y"] for p in roadlayer._smooth_profile(pts, roadlayer.MAX_GRADE_TRAIL)])
    road = np.array([p["y"] for p in roadlayer._smooth_profile(pts, roadlayer.MAX_GRADE_ROAD)])
    assert abs(trail[10] - 20.0) < 0.5               # mid-way, still on the slope
    assert (np.abs(np.diff(road)) / 5.0).max() <= roadlayer.MAX_GRADE_ROAD + 1e-6


def test_spline_segments_stay_even():
    # an L-shaped road: 25 m then 300 m. Simplified, it is three corners, and a
    # short segment beside a long one makes the editor's curve loop at the corner
    pts = [{"x": 0.0, "y": 5.0, "z": float(z)} for z in np.arange(0, 25.1, 5.0)]
    pts += [{"x": float(x), "y": 5.0, "z": 25.0} for x in np.arange(5.0, 300.1, 5.0)]
    out = roadlayer._even_out(pts, roadlayer._simplify(pts))
    xz = np.array([(p["x"], p["z"]) for p in out])
    seg = np.hypot(*np.diff(xz, axis=0).T)
    assert seg.max() <= roadlayer.SPLINE_SEG_MAX_M + 1e-6
    assert seg.min() >= roadlayer.SPLINE_SEG_MIN_M - 1e-6
    assert (0.0, 25.0) in [tuple(r) for r in xz]          # the corner is kept
    assert tuple(xz[0]) == (0.0, 0.0) and tuple(xz[-1]) == (300.0, 25.0)


@pytest.mark.parametrize("sign", [1, -1])
def test_sharp_corner_is_rounded(sign):
    # Road_4 at Point Sur: an OSM way that turns 90 degrees on one node; a 4 m
    # asphalt mesh cannot, so its inner edge folded (12 invalid segments)
    pts = [{"x": 0.0, "y": 5.0, "z": float(z)} for z in np.arange(0, 50.1, 5.0)]
    pts += [{"x": sign * float(x), "y": 5.0, "z": 50.0} for x in np.arange(5.0, 50.1, 5.0)]
    out = roadlayer._round_corners(pts, roadlayer._simplify(pts), 10.0)
    xz = np.array([(p["x"], p["z"]) for p in out])
    assert not any((abs(x) < 1e-6 and abs(z - 50) < 1e-6) for x, z in xz)   # corner gone
    # every point of the arc is 10 m from the centre (sign*10, 40)
    arc = xz[(np.abs(xz[:, 0]) > 1e-6) & (xz[:, 1] < 50 - 1e-6)]
    assert len(arc) >= 2
    assert np.allclose(np.hypot(arc[:, 0] - sign * 10, arc[:, 1] - 40), 10.0, atol=1e-6)
    seg = np.hypot(*np.diff(xz, axis=0).T)
    assert seg.min() > 0.5 and (np.diff(xz[:, 1]) >= -1e-9).all()   # no loop back


def test_rounded_corner_survives_simplify_and_even_out():
    pts = [{"x": 0.0, "y": 5.0, "z": float(z)} for z in np.arange(0, 100.1, 5.0)]
    pts += [{"x": float(x), "y": 5.0, "z": 100.0} for x in np.arange(5.0, 100.1, 5.0)]
    pts = roadlayer._round_corners(pts, roadlayer._simplify(pts), 10.0)
    out = roadlayer._even_out(pts, roadlayer._simplify(pts))
    xz = np.array([(p["x"], p["z"]) for p in out])
    d = np.diff(xz, axis=0)
    ang = np.degrees(np.abs(np.diff(np.unwrap(np.arctan2(d[:, 1], d[:, 0])))))
    assert ang.max() <= 30.0 + 1e-6                  # no single sharp bend left


def test_back_to_back_corners_share_no_point():
    # the light-station footway: two sharp corners 5 m apart cut back to the
    # same leg midpoint; a doubled point is a zero-length spline segment
    pts = [{"x": 0.0, "y": 1.0, "z": 0.0}, {"x": 0.0, "y": 1.0, "z": 5.0},
           {"x": 5.0, "y": 1.0, "z": 5.0}, {"x": 5.0, "y": 1.0, "z": 0.0}]
    out = roadlayer._round_corners(pts, roadlayer._simplify(pts), 6.0)
    xz = np.array([(p["x"], p["z"]) for p in out])
    assert np.hypot(*np.diff(xz, axis=0).T).min() > 1e-3


def test_doorstep_trails_are_left_out(tmp_path):
    area = _area()
    dem = np.full(area.shape, 12.0, "float32")
    gdf = gpd.GeoDataFrame({"highway": ["footway", "footway", "service"]},
                           geometry=[LineString([(600010, 4019950), (600019, 4019950)]),
                                     LineString([(600010, 4019960), (600060, 4019960)]),
                                     LineString([(600010, 4019970), (600019, 4019970)])],
                           crs="EPSG:32610")
    out = tmp_path / "roads.layer"
    rep = roadlayer.write_roads_layer(gdf, area, dem, str(out))
    text = out.read_text()
    assert text.count("SplineShapeEntity Road_") == 2    # the 9 m footway is gone
    assert "| footway |" in text or "// footway" in text
    assert rep["skipped"] == 1


def _river_points(text, name):
    """(x, y, z) world points of one SplineShapeEntity in a .layer text."""
    block = text.split(f"SplineShapeEntity {name} ")[1].split("\n}\n")[0]
    o = [float(v) for v in block.split(" coords ")[1].split("\n")[0].split()]
    pts = []
    for line in block.splitlines():
        if line.strip().startswith("Position "):
            x, y, z = (float(v) for v in line.split()[1:4])
            pts.append((o[0] + x, o[1] + y, o[2] + z))
    return pts


def test_river_follows_the_channel_bed_and_never_runs_uphill(tmp_path):
    import geopandas as gpd
    area = _area(rows=100, cols=100, cell=2.0)        # 200 m square
    # valley falling west->east, a 3 m deep channel at north = 100 (row 50),
    # and a 'bridge deck' bump 6 m high across the channel at x = 120
    cols = np.arange(100)
    dem = np.tile(50.0 - 0.1 * cols * 2.0, (100, 1)).astype("float32")
    dem[49:51, :] -= 3.0
    dem[:, 59:62] += 6.0
    left, top = 600000.0, 4020000.0
    # OSM line 3 m north of the real channel, drawn in flow direction (east)
    line = LineString([(left + 5, top - 97), (left + 195, top - 97)])
    g = gpd.GeoDataFrame({"kind": ["river"], "name": ["Big Sur River"]},
                         geometry=[line], crs=area.crs)
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"))
    assert rep["counts"]["splines"] == 1
    text = (tmp_path / "rivers.layer").read_text()
    assert "| Big Sur River | width: 8" in text
    pts = _river_points(text, "River_1")
    ys = [p[1] for p in pts]
    assert all(b <= a + 1e-6 for a, b in zip(ys, ys[1:]))      # downhill only
    # on the bed (valley - 3 m), not the bank the OSM line was drawn on
    for x, y, _ in pts:
        assert y <= 50.0 - 0.1 * x - 3.0 + 0.5
    assert max(ys) < 47.5                                      # the bump is not followed


def test_river_kinds_widths_and_short_pieces(tmp_path):
    import geopandas as gpd
    area = _area(rows=100, cols=100, cell=2.0)
    dem = np.zeros((100, 100), "float32")
    left, top = 600000.0, 4020000.0
    g = gpd.GeoDataFrame(
        {"kind": ["stream", "ditch", "stream"], "name": [None, None, None]},
        geometry=[LineString([(left + 10, top - 50), (left + 190, top - 50)]),
                  LineString([(left + 10, top - 80), (left + 190, top - 80)]),
                  LineString([(left + 10, top - 120), (left + 25, top - 120)])],
        crs=area.crs)
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"))
    assert rep["counts"]["splines"] == 1 and rep["skipped"] == 2   # ditch, 15 m stub
    # flat ground: the widest stream channel (5 m) plus the 2 m bank margin;
    # a flat creek holds water across its whole channel, its water ribbon 1 m
    # wider than the channel so the banks hide its edges
    assert "// stream | width: 7 | water: 6" in (tmp_path / "rivers.layer").read_text()
    empty = roadlayer.write_rivers_layer(None, area, dem, str(tmp_path / "none.layer"))
    assert empty["counts"]["splines"] == 0
    assert "No rivers" in (tmp_path / "none.layer").read_text()


def _winding_valley(rows=150, cols=300, cell=2.0, amp=12.0, wave=120.0):
    """Ground falling east, with a V valley whose floor winds about z = rows."""
    area = _area(rows=rows, cols=cols, cell=cell)
    x = (np.arange(cols) + 0.5) * cell
    z = (rows - np.arange(rows) - 0.5) * cell
    X, Z = np.meshgrid(x, z)
    floor = rows * cell / 2 + amp * np.sin(2 * np.pi * X / wave)
    dem = (0.02 * (cols * cell - X) + 0.3 * np.abs(Z - floor)).astype("float32")
    centre = lambda xs: rows * cell / 2 + amp * np.sin(2 * np.pi * np.asarray(xs) / wave)
    return area, dem, centre


def test_a_straight_mapped_creek_is_traced_along_its_winding_floor():
    area, dem, centre = _winding_valley()
    mid = 150.0
    pts = [{"x": float(x), "y": 0.0, "z": mid} for x in np.arange(6.0, 595.0, 5.0)]
    traced = roadlayer._trace_channel(pts, area, dem, 20.0)
    assert traced is not pts
    xs = np.array([p["x"] for p in traced]); zs = np.array([p["z"] for p in traced])
    inner = (xs > 30) & (xs < 570)                      # the ends stay on the mapped ends
    off = np.abs(zs[inner] - centre(xs[inner]))
    assert np.mean(off) < 2.5 and np.max(off) < 6.0     # the straight line was 12 m off
    assert (traced[0]["x"], traced[0]["z"]) == (pts[0]["x"], pts[0]["z"])
    assert (traced[-1]["x"], traced[-1]["z"]) == (pts[-1]["x"], pts[-1]["z"])
    gaps = np.hypot(np.diff(xs), np.diff(zs))
    assert gaps.max() <= roadlayer.DENSIFY_M + 0.01


def test_tracing_leaves_a_line_without_a_corridor_alone():
    area, dem, _ = _winding_valley()
    pts = [{"x": float(x), "y": 0.0, "z": 150.0} for x in np.arange(6.0, 595.0, 5.0)]
    assert roadlayer._trace_channel(pts, area, dem, 0.0) is pts          # canals
    off_grid = [{"x": -50.0, "y": 0.0, "z": 150.0}] + pts[1:]
    assert roadlayer._trace_channel(off_grid, area, dem, 20.0) is off_grid


def test_a_river_clipped_at_the_map_edges_is_still_traced():
    # a waterway clipped to the map square starts and ends ON its edges (x = 0
    # and x = 600, one cell past the last column): it was left on the mapped line
    area, dem, centre = _winding_valley()
    pts = [{"x": float(x), "y": 0.0, "z": 150.0} for x in np.arange(0.0, 600.1, 5.0)]
    traced = roadlayer._trace_channel(pts, area, dem, 20.0)
    assert traced is not pts
    xs = np.array([p["x"] for p in traced]); zs = np.array([p["z"] for p in traced])
    inner = (xs > 30) & (xs < 570)
    assert np.mean(np.abs(zs[inner] - centre(xs[inner]))) < 2.5
    assert (traced[0]["x"], traced[-1]["x"]) == (0.0, 600.0)


def _creek(profile, step=5.0):
    return [{"x": i * step, "y": float(y), "z": 0.0} for i, y in enumerate(profile)]


def test_creek_is_wet_where_gentle_and_dry_where_steep():
    x = np.arange(0, 405, 5.0)
    y = np.where(x < 200, 100 - 0.2 * x, 60 - 0.02 * (x - 200))   # 20 % then 2 %
    runs = roadlayer._wet_runs(_creek(y), max_grade=0.10)
    assert [w for _a, _b, w in runs] == [False, True]
    (a0, b0, _), (a1, b1, _) = runs
    assert a0 == 0 and b1 == len(x) - 1 and b0 == a1          # they share a point
    assert 170 <= x[b0] <= 230                                  # the break is near the knee


def test_a_short_gentle_step_in_a_steep_gully_stays_dry():
    x = np.arange(0, 505, 5.0)
    y = 200 - 0.25 * x
    flat = (x >= 240) & (x < 270)                                # a 30 m bench
    y = np.where(x >= 240, y + 0.23 * np.minimum(x - 240, 30), y)
    assert flat.any()
    assert [w for _a, _b, w in roadlayer._wet_runs(_creek(y), max_grade=0.10)] == [False]


def test_every_creek_is_wet_by_default_steep_gullies_too():
    # dry gullies looked wrong; a steep reach may look like a slide or a fall
    assert roadlayer.STREAM_WET_MAX_GRADE is None
    x = np.arange(0, 405, 5.0)
    y = np.where(x < 200, 100 - 0.35 * x, 30 - 0.02 * (x - 200))   # 35 % then 2 %
    assert roadlayer._wet_runs(_creek(y)) == [(0, len(x) - 1, True)]


def test_creek_water_is_one_to_three_metres_from_the_channel():
    assert roadlayer._stream_water_m(np.array([2.0, 2.0])) == 1.0
    assert roadlayer._stream_water_m(np.array([3.5, 3.5])) == 2.0
    assert roadlayer._stream_water_m(np.array([5.0, 5.0])) == 3.0


def _steep_then_gentle_creek(tmp_path):
    import geopandas as gpd
    area = _area(rows=100, cols=200, cell=2.0)
    left, top = 600000.0, 4020000.0
    cols = np.arange(200) * 2.0 + 1.0
    # falls 25 % over the first 160 m east, then 1 %: water flows east
    ground = np.where(cols < 160, 100 - 0.25 * cols, 60 - 0.01 * (cols - 160))
    dem = np.tile(ground.astype("float32"), (100, 1))
    g = gpd.GeoDataFrame({"kind": ["stream"], "name": [None]},
                         geometry=[LineString([(left + 4, top - 100), (left + 396, top - 100)])],
                         crs=area.crs)
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"))
    heads = [ln for ln in (tmp_path / "rivers.layer").read_text().splitlines()
             if ln.startswith("SplineShapeEntity")]
    return rep, heads


def test_steep_creek_reaches_get_water_by_default(tmp_path):
    rep, heads = _steep_then_gentle_creek(tmp_path)
    assert heads and all("water:" in h for h in heads)
    assert rep["counts"]["wet_stream_m"] >= 370               # the whole ~390 m creek


def test_steep_creek_reaches_stay_dry_with_a_grade_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(roadlayer, "STREAM_WET_MAX_GRADE", 0.10)
    rep, heads = _steep_then_gentle_creek(tmp_path)
    assert len(heads) == 2
    assert "water:" not in heads[0] and "water:" in heads[1]
    assert 150 <= rep["counts"]["wet_stream_m"] <= 260


def test_river_drawn_upstream_is_turned_to_flow_downhill(tmp_path):
    import geopandas as gpd
    area = _area(rows=100, cols=100, cell=2.0)
    cols = np.arange(100)
    dem = np.tile(50.0 - 0.1 * cols * 2.0, (100, 1)).astype("float32")   # falls east
    left, top = 600000.0, 4020000.0
    line = LineString([(left + 195, top - 100), (left + 5, top - 100)])   # drawn west
    g = gpd.GeoDataFrame({"kind": ["stream"], "name": [None]}, geometry=[line], crs=area.crs)
    roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "r.layer"))
    pts = _river_points((tmp_path / "r.layer").read_text(), "River_1")
    assert pts[0][0] < pts[-1][0]                     # now runs west -> east, downhill
    assert pts[0][1] > pts[-1][1] + 15                # and keeps its fall (not flat at the bottom)


@pytest.mark.parametrize("tif_twin", [False, True])
def test_river_channel_is_carved_under_the_water_and_only_lowers(tmp_path, tif_twin):
    # with a heightmap.tif beside the .asc (big maps) the carve reads and writes
    # the GeoTIFF and streams the .asc from it; the result is the same
    import geopandas as gpd
    from biome_brain.bundle_trees import read_asc
    from biome_brain.rio import write_heightmap
    area = _area(rows=100, cols=100, cell=2.0)                  # 200 m square
    rows, cols = np.mgrid[0:100, 0:100]
    z = (100 - rows - 0.5) * 2.0                                # local north of each cell
    x = (cols + 0.5) * 2.0
    # a valley along north = 100 m falling east, a bumpy bed (boulders and
    # bars stand up to 0.5 m above the low line)
    dem = (20.0 - 0.01 * x + 0.3 * np.abs(z - 100.0)).astype("float32")
    dem[(np.abs(z - 100.0) < 4) & ((cols % 3) == 0)] += 0.5
    asc = tmp_path / "heightmap.asc"
    tif = tmp_path / "heightmap.tif"
    write_heightmap(dem, area, str(asc), tif_path=str(tif) if tif_twin else None)
    left, top = 600000.0, 4020000.0
    g = gpd.GeoDataFrame({"kind": ["river"], "name": ["Big Sur River"]},
                         geometry=[LineString([(left + 5, top - 100), (left + 195, top - 100)])],
                         crs=area.crs)
    layer = tmp_path / "rivers.layer"
    rep = roadlayer.write_rivers_layer(g, area, dem, str(layer), carve_asc=str(asc))
    carved = read_asc(str(asc))
    assert rep["carve"]["cells"] > 0
    assert np.all(carved <= dem + 1e-3)                         # never raised
    assert np.allclose(carved[np.abs(z - 100.0) > 20], dem[np.abs(z - 100.0) > 20], atol=0.01)
    pts = _river_points(layer.read_text(), "River_1")
    ribbon = float(layer.read_text().split("width: ")[1].split()[0])
    for px, py, pz in pts[2:-2]:
        water = py + roadlayer.RIVER_LEVEL_UP
        c, r = int(px / 2.0), 99 - int(pz / 2.0)
        assert carved[r, c] == pytest.approx(water - roadlayer.RIVER_DEPTH_M["river"], abs=0.35)
        # the cut is under the water across its width (6 m here), inside the ribbon
        for dz in (-2.5, 2.5):
            rr = 99 - int((pz + dz) / 2.0)
            assert carved[rr, c] < water
    assert ribbon >= roadlayer.RIVER_CHANNEL_M["river"][0] + roadlayer.RIVER_RIBBON_MARGIN_M
    # running it again changes nothing
    roadlayer.write_rivers_layer(g, area, dem, str(layer), carve_asc=str(asc))
    assert np.allclose(read_asc(str(asc)), carved, atol=0.006)
    if tif_twin:
        import rasterio
        with rasterio.open(tif) as ds:
            assert np.allclose(ds.read(1), carved, atol=0.006)


def test_no_pebbles_on_steep_ground():
    # a V-shaped gully: its walls of 50 degrees lose the pebbles, its floor keeps them
    h = np.abs(np.arange(21) - 10)[:, None] * 2.0 * np.tan(np.radians(50.0)) * np.ones((1, 9))
    bed = np.zeros(h.shape, bool)
    bed[6:15] = True
    steep = roadlayer.steep_cells(bed, h, 2.0, roadlayer.PEBBLE_MAX_DEG)
    assert steep[6:10].all() and steep[11:15].all() and not steep[10].any()
    assert not steep[~bed].any()                                # only what was asked
    assert not roadlayer.steep_cells(bed, h * 0.4, 2.0, roadlayer.PEBBLE_MAX_DEG).any()   # 25 degrees
    edge = np.ones((3, 3), bool)                                # the map's own edge
    assert roadlayer.steep_cells(edge, np.arange(3)[:, None] * 2.0 * np.ones((1, 3)), 2.0, 35.0).all()


def test_the_steep_bank_of_a_river_is_not_painted_pebbles(tmp_path):
    import json
    import geopandas as gpd
    from PIL import Image
    area = _area(rows=60, cols=60, cell=2.0)
    z = (60 - np.mgrid[0:60, 0:60][0] - 0.5) * 2.0
    dem = (20.0 + np.where(z > 60, 0.2, 1.4) * np.abs(z - 60.0)).astype("float32")   # 11 and 54 degrees
    handoff = tmp_path / "handoff"
    handoff.mkdir()
    Image.fromarray(np.full((60, 60), 255, "uint8")).save(handoff / "surface_grass.png")
    (handoff / "surface_layers.json").write_text(json.dumps({"layers": [
        {"order": 0, "surface": "grass", "mask": "surface_grass.png", "gray": 100, "material_prefab": ""}]}))
    left, top = 600000.0, 4020000.0
    g = gpd.GeoDataFrame({"kind": ["river"], "name": ["R"], "width_m": [10.0]},
                         geometry=[LineString([(left + 5, top - 60), (left + 115, top - 60)])], crs=area.crs)
    roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"), handoff=str(handoff))
    bed = np.array(Image.open(handoff / "surface_riverbed.png")) > 0
    mid = bed[:, 20:40]
    flat, steep = mid[(z[:, 0] > 62) & (z[:, 0] < 66)], mid[(z[:, 0] < 58) & (z[:, 0] > 54)]
    assert flat.mean() > 0.9 and not steep.any()


def test_river_gets_a_pebble_bed_bars_and_boulders(tmp_path):
    import json
    import geopandas as gpd
    from PIL import Image
    area = _area(rows=100, cols=100, cell=2.0)                  # 200 m square
    rows, cols = np.mgrid[0:100, 0:100]
    z = (100 - rows - 0.5) * 2.0
    x = (cols + 0.5) * 2.0
    # a valley along north = 100 m: falls 1% in the west half, 5% (a riffle
    # reach) in the east half; a flat gravel bar on its south side
    fall = np.where(x < 100, 0.01 * x, 1.0 + 0.05 * (x - 100))
    dem = (30.0 - fall + 0.6 * np.abs(z - 100.0)).astype("float32")
    bar = (z > 86) & (z < 96)
    dem[bar] = (30.0 - fall + 0.3)[bar]
    handoff = tmp_path / "handoff"
    handoff.mkdir()
    Image.fromarray(np.full((100, 100), 255, "uint8"), mode="L").save(handoff / "surface_grass.png")
    Image.fromarray(np.zeros((100, 100), "uint8"), mode="L").save(handoff / "surface_road_bed.png")
    (handoff / "surface_layers.json").write_text(json.dumps({"layers": [
        {"order": 0, "surface": "grass", "mask": "surface_grass.png", "gray": 100, "material_prefab": ""},
        {"order": 1, "surface": "road_bed", "mask": "surface_road_bed.png", "gray": 150, "material_prefab": ""}]}))
    left, top = 600000.0, 4020000.0
    g = gpd.GeoDataFrame({"kind": ["river"], "name": ["Big Sur River"]},
                         geometry=[LineString([(left + 5, top - 100), (left + 195, top - 100)])],
                         crs=area.crs)
    rocks = tmp_path / "objects" / "rocks.csv"
    rep = roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"),
                                       rocks_csv=str(rocks), handoff=str(handoff))
    # the pebble layer sits under the road beds and covers the water and the bar
    doc = json.loads((handoff / "surface_layers.json").read_text())
    assert [lyr["surface"] for lyr in doc["layers"]] == ["grass", "riverbed", "road_bed"]
    assert [lyr["order"] for lyr in doc["layers"]] == [0, 1, 2]
    bed = np.array(Image.open(handoff / "surface_riverbed.png")) > 0
    assert bed[np.abs(z - 100.0) < 2].all()                     # the water
    assert bed[(z > 90) & (z < 96) & (x > 20) & (x < 180)].mean() > 0.9   # the bar
    assert not bed[np.abs(z - 100.0) > 25].any()                # not the valley sides
    assert rep["counts"]["riverbed_cells"] == int(bed.sum())
    # boulders, more along the steep reach, all on the map
    lines = rocks.read_text().splitlines()
    assert rep["counts"]["rocks"] == len(lines) > 5
    pos = [(float(ln.split()[1]), float(ln.split()[3])) for ln in lines]
    assert all(ln.startswith('"PLACEHOLDER_ROCK_') for ln in lines)
    assert all(0 < px < 200 and 70 < pz < 115 for px, pz in pos)
    assert sum(px > 100 for px, _ in pos) > sum(px < 100 for px, _ in pos)
    # running it again replaces the layer, it does not stack a second one
    roadlayer.write_rivers_layer(g, area, dem, str(tmp_path / "rivers.layer"),
                                 rocks_csv=str(rocks), handoff=str(handoff))
    doc = json.loads((handoff / "surface_layers.json").read_text())
    assert [lyr["surface"] for lyr in doc["layers"]].count("riverbed") == 1


def test_creek_drawn_up_the_gully_side_moves_to_the_floor_without_a_trench(tmp_path):
    import geopandas as gpd
    from biome_brain.bundle_trees import read_asc
    from biome_brain.rio import write_heightmap
    area = _area(rows=100, cols=100, cell=2.0)                  # 200 m square
    rows, cols = np.mgrid[0:100, 0:100]
    z = (100 - rows - 0.5) * 2.0
    x = (cols + 0.5) * 2.0
    # a V gully along north = 100 m (sides 50% steep) falling 3% east
    dem = (40.0 - 0.03 * x + 0.5 * np.abs(z - 100.0)).astype("float32")
    asc = tmp_path / "heightmap.asc"
    write_heightmap(dem, area, str(asc))
    left, top = 600000.0, 4020000.0
    # the creek mapped 9 m up the north side: 4.5 m above the floor
    g = gpd.GeoDataFrame({"kind": ["stream"], "name": ["Pfeiffer-Redwood Creek"]},
                         geometry=[LineString([(left + 5, top - 91), (left + 195, top - 91)])],
                         crs=area.crs)
    layer = tmp_path / "rivers.layer"
    roadlayer.write_rivers_layer(g, area, dem, str(layer), carve_asc=str(asc))
    pts = _river_points(layer.read_text(), "River_1")
    inner = [p for p in pts if 30 < p[0] < 170]
    assert inner and all(abs(pz - 100.0) < 2.5 for _, _, pz in inner)   # on the floor
    cut = dem - read_asc(str(asc))
    assert cut.max() <= roadlayer.RIVER_DEPTH_M["stream"] + roadlayer.RIVER_MAX_CUT_M + 0.01
    assert cut[np.abs(z - 91.0) < 1.5].max() < 1.0             # no trench along the mapped line


def test_riparian_strip_lines_rivers_and_open_creeks_only(tmp_path):
    # Bank trees along a river; along a creek only where no forest stands, so
    # a creek under redwoods keeps its redwoods
    import geopandas as gpd
    from shapely.geometry import box
    layer = tmp_path / "rivers.layer"
    layer.write_text(
        "SplineShapeEntity River_1 { // river | width: 12\n coords 0 0 50\n Points {\n"
        "  ShapePoint sp_0 {\n   Position 0 0 0\n  }\n  ShapePoint sp_1 {\n   Position 200 0 0\n  }\n }\n}\n"
        "SplineShapeEntity River_2 { // stream | width: 4\n coords 0 0 150\n Points {\n"
        "  ShapePoint sp_0 {\n   Position 0 0 0\n  }\n  ShapePoint sp_1 {\n   Position 200 0 0\n  }\n }\n}\n")
    L, B = 600000, 4000000
    veg = gpd.GeoDataFrame({"forest_type": ["redwood", "scrub"]},
                           geometry=[box(L + 100, B + 100, L + 200, B + 200),     # forest east
                                     box(L, B + 100, L + 100, B + 200)],          # scrub west
                           crs="EPSG:32610")
    strip = roadlayer.riparian_strip(str(layer), veg, (L, B, L + 200, B + 200))
    assert strip is not None
    # river: water half-width (12 - 2) / 2 = 5 m + about 7 m of bank trees each
    # side, never under 0.55 x 7 nor past 1.35 x 7, in a ragged edge
    lo, hi = roadlayer.RIPARIAN_RAGGED
    w = roadlayer.RIPARIAN_M["river"]
    assert strip.contains(box(10, 50 - 5 - lo * w, 190, 50 + 5 + lo * w))
    assert strip.intersection(box(10, 50 + 5 + hi * w + 0.1, 190, 99)).area < 1e-6
    north = strip.intersection(box(10, 55, 190, 99))
    assert 5.5 * 180 < north.area < 8.0 * 180                   # about 7 m on average
    edge = [max(y for _, y in north.intersection(box(x, 55, x + 0.5, 99)).exterior.coords)
            for x in range(20, 180, 10)]
    assert max(edge) - min(edge) > 2.0                          # ragged, not a wall
    # creek: (4 - 2) / 2 + about 6 m each side, under the scrub only
    assert strip.contains(box(10, 150 - 3.5, 90, 150 + 3.5))
    assert strip.intersection(box(110, 140, 190, 160)).area < 1.0
    assert roadlayer.riparian_strip(str(tmp_path / "none.layer")) is None


def test_riparian_strip_replaces_the_forest_it_lies_on(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    L, B = 600000, 4000000
    veg = gpd.GeoDataFrame({"forest_type": ["deciduous"], "density_class": [2],
                            "biome": ["coastal_oak_woodland"]},
                           geometry=[box(L, B, L + 400, B + 400)], crs="EPSG:32610")
    out = tmp_path / "v.txt"
    n = write_vegetation_outlines(veg, "EPSG:32610", (L, B, L + 400, B + 400), str(out),
                                  tree_budget=0, riparian=box(0, 180, 400, 220))
    text = out.read_text()
    assert n >= 2 and "AREA riparian 3 valley_foothill_riparian" in text
    assert "AREA deciduous" in text


def test_river_stones_line_the_edges_and_stay_under_the_cap(monkeypatch):
    area = _area(rows=100, cols=100, cell=2.0)                  # 200 m square
    dem = np.full((100, 100), 30.0, "float32")
    pts = [{"x": 5.0 + i, "y": 29.0, "z": 100.0} for i in range(0, 191, 10)]
    channel = (pts, [12.0] * len(pts), 0.6, "river")
    rocks = roadlayer.river_rocks([channel], area, dem)
    # stones under the boulders' smallest scale can only be edge cobbles
    small = [r for r in rocks if r["scale"] < roadlayer.RIVER_ROCK_SCALE["river"][0]]
    assert len(small) > 10 and len(rocks) > 60                  # cobbles every 4 m, clusters every 7 m
    assert all(4.8 - 1e-6 <= abs(r["z"] - 100.0) <= 6.0 + 1e-6 for r in small)  # at the water's edge
    assert all(r["prefab"] != "PLACEHOLDER_ROCK_C" for r in small)            # no boulder as a cobble
    monkeypatch.setattr(roadlayer, "RIVER_ROCK_MAX", 20)
    assert len(roadlayer.river_rocks([channel], area, dem)) == 20


def test_forest_outlines_are_cut_back_from_roads(tmp_path):
    """Merging closes narrow gaps, so roads have to be cut out afterwards."""
    import geopandas as gpd
    from shapely.geometry import Polygon, box
    from biome_brain.enfusion import write_vegetation_outlines

    layer = tmp_path / "roads.layer"
    layer.write_text(
        "SplineShapeEntity Road_1 { // trunk | prefab: RG_Road_Asphalt_E_02\n"
        " coords 0.000 0.000 100.000\n Points {\n"
        "  ShapePoint sp_0 {\n   Position 0.000 0.000 0.000\n  }\n"
        "  ShapePoint sp_1 {\n   Position 200.000 0.000 0.000\n  }\n }\n}\n")
    roads = roadlayer.road_corridors(str(layer))
    assert roads.bounds[3] - 100 == pytest.approx(6.0)     # 10 m road + 1 m

    left, bottom = 600000.0, 4000000.0
    veg = gpd.GeoDataFrame({"forest_type": ["coniferous"], "density_class": [3], "biome": ["x"]},
                           geometry=[box(left, bottom, left + 200, bottom + 200)], crs="EPSG:32610")
    out = tmp_path / "veg.txt"
    n = write_vegetation_outlines(veg, "EPSG:32610", [left, bottom, left + 200, bottom + 200],
                                  str(out), roads=roads)
    assert n == 2                                          # one each side
    for block in out.read_text().split("\nAREA ")[1:]:      # not the header comment
        ring = [tuple(map(float, ln.split())) for ln in block.splitlines()[1:] if ln != "END"]
        assert not Polygon(ring).intersects(box(0, 95, 200, 105))
        assert Polygon(ring).distance(box(0, 95, 200, 105)) < 1.5     # up to the verge


def test_forest_rewrite_reuses_the_build_canopy_and_land_area(tmp_path):
    from biome_brain.enfusion import _forest_inputs, _record_forest_inputs
    assert _forest_inputs(str(tmp_path)) == (None, None)
    _record_forest_inputs(str(tmp_path), str(tmp_path / "chm.tif"), 4.5)
    assert _forest_inputs(str(tmp_path)) == (str(tmp_path / "chm.tif"), 4.5)


def test_bundle_rewrite_passes_the_recorded_inputs_on(tmp_path, monkeypatch):
    """`biome-brain enfusion <bundle> --write` gives neither input: the build's are used."""
    import json
    import os
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain import enfusion

    left, bottom = 600000.0, 4000000.0
    hoff = tmp_path / "handoff"
    hoff.mkdir()
    gpd.GeoDataFrame({"forest_type": ["coniferous"], "density_class": [3], "biome": ["x"]},
                     geometry=[box(left, bottom, left + 200, bottom + 200)],
                     crs="EPSG:32610").to_file(hoff / "biome_forests.geojson", driver="GeoJSON")
    (tmp_path / "manifest.json").write_text(json.dumps(
        {"crs": "EPSG:32610", "grid": {"bounds": [left, bottom, left + 200, bottom + 200]}}))
    seen = []
    real = enfusion.tree_total
    monkeypatch.setattr(enfusion, "tree_total",
                        lambda canopy, land_km2=None, *a, **k:
                        seen.append(land_km2) or real(canopy, land_km2, *a, **k))
    monkeypatch.chdir(tmp_path)

    enfusion.write_bundle_vegetation_outlines(str(tmp_path), canopy="chm.tif", land_km2=4.5,
                                              scattered=700)
    enfusion.write_bundle_vegetation_outlines(str(tmp_path))
    assert seen == [4.5, 4.5]
    assert enfusion._forest_inputs(str(hoff)) == (os.path.abspath("chm.tif"), 4.5)
    assert enfusion._scattered_setting(str(hoff)) == 700
    assert json.loads((hoff / enfusion.TREE_BUDGET_FILE).read_text())["scattered_budget"] == 700


def test_trees_are_cleared_to_the_local_water_width_not_the_widest(tmp_path):
    # a river 6 m wide at one end and 16 m at the other: its spline's `width:`
    # is the widest (18), which used to clear trees 10 m out all along it
    pts = [{"x": float(x), "y": 0.0, "z": 50.0} for x in range(0, 101, 5)]
    widths = np.linspace(6.0, 16.0, len(pts))
    layer = tmp_path / "rivers.layer"
    body = ["SplineShapeEntity River_1 { // river | width: 18", " coords 0 0 50", " Points {"]
    body += [f"  ShapePoint sp_{j} {{\n   Position {p['x']:.3f} 0 0\n  }}" for j, p in enumerate(pts)]
    body += [" }", "}"]
    layer.write_text("\n".join(body) + "\n")
    from shapely.geometry import Point
    old = roadlayer.river_channels(str(layer))
    assert old.contains(Point(2.0, 50 + 6.5))              # cleared at the narrow end
    assert roadlayer.write_water_polygon([(pts, widths, 0.6, "river")],
                                         str(tmp_path / roadlayer.RIVER_WATER_FILE))
    new = roadlayer.river_channels(str(layer))
    assert not new.contains(Point(2.0, 50 + 6.5))          # 3 m of water + 1 m margin
    assert new.contains(Point(2.0, 50 + 3.5))
    assert new.contains(Point(98.0, 50 + 8.5))             # the wide end still clear
    strip = roadlayer.riparian_strip(str(layer))
    assert strip.contains(Point(5.0, 50 + 4.5))            # bank trees right at the water
    # no rivers left: a stale outline is removed
    assert not roadlayer.write_water_polygon([], str(tmp_path / roadlayer.RIVER_WATER_FILE))
    assert roadlayer.river_water(str(layer)) is None
