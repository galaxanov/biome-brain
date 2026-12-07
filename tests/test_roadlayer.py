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
