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
    # flat ground: the widest stream channel (5 m) plus the ribbon margin
    assert "// stream | width: 7" in (tmp_path / "rivers.layer").read_text()
    empty = roadlayer.write_rivers_layer(None, area, dem, str(tmp_path / "none.layer"))
    assert empty["counts"]["splines"] == 0
    assert "No rivers" in (tmp_path / "none.layer").read_text()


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


def test_river_channel_is_carved_under_the_water_and_only_lowers(tmp_path):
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
    write_heightmap(dem, area, str(asc))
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
