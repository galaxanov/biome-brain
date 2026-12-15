"""The shape of the roads (roadshape.py): bench, curve, profile, bed, joins."""
import re
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point

from biome_brain import roadshape as rs
from biome_brain.area import TerrainArea
from biome_brain.roadlayer import drawn_half_width, road_stripes, write_roads_layer

E0, N0 = 600000.0, 4000000.0
ALL = rs.settings({})


def _area(size=600, cell=2.0):
    n = int(size / cell)
    return TerrainArea(crs="EPSG:26910", transform=from_origin(E0, N0 + size, cell, cell),
                       rows=n, cols=n, cell_m=cell, nodata=-9999.0)


def _dem(area, f):
    """Heights f(x, z) at the places the game has the samples."""
    x = np.arange(area.cols) * area.cell_m
    z = (area.rows - 1 - np.arange(area.rows)) * area.cell_m
    return np.broadcast_to(f(*np.meshgrid(x, z)), area.shape).astype("float32").copy()


def _gdf(*rows):
    cols = {k: [r[0].get(k) for r in rows] for k in ("highway", "bridge", "oneway", "layer")}
    return gpd.GeoDataFrame(cols, geometry=[LineString([(E0 + x, N0 + z) for x, z in r[1]])
                                            for r in rows], crs="EPSG:26910")


def _xy(geom):
    return np.asarray(geom.coords)[:, :2] - (E0, N0)


def _hillside(bench_x, half=6.0, slope=0.5):
    """A hill rising to the east with a level road bench `half` each side of x."""
    def f(x, z):
        d = x - bench_x(z) if callable(bench_x) else x - bench_x
        return 100 + slope * (np.sign(d) * np.maximum(np.abs(d) - half, 0.0))
    return f


def _cross(dem, area, line, half):
    """Sideways slope across the road at points 2 m apart."""
    g, p = rs.Ground(area, dem), rs.even(line, 2.0)
    n = rs.normals(p) * half
    a, b = p + n, p - n
    return np.abs(g(a[:, 0], a[:, 1]) - g(b[:, 0], b[:, 1])) / (2 * half)


# ---- settings ------------------------------------------------------------- #
def test_settings_default_on_and_parts_switch_off():
    assert rs.settings({}) == dict.fromkeys(rs.PARTS, True)
    assert rs.settings(None) == rs.settings({"road_shape": True}) == rs.settings({})
    assert rs.settings({"road_shape": False}) is None
    assert rs.settings({"road_shape": {"enabled": False}}) is None
    assert rs.settings({"road_shape": {"snap": False}}) == {**ALL, "snap": False}


@pytest.mark.parametrize("bad", ["yes", 1, ["snap"], {"snapp": True}, {"snap": "no"}, {"bed": 1},
                                 {"enabled": 0}])
def test_a_wrong_value_stops_the_profile_load(bad, tmp_path):
    import os
    import yaml
    from biome_brain.profile import ProfileError, load_profile
    src = os.path.join(os.path.dirname(__file__), "..", "profiles", "ca-central-coast.yaml")
    raw = yaml.safe_load(open(src, encoding="utf-8"))
    raw.setdefault("output", {})["road_shape"] = bad
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    with pytest.raises(ProfileError, match="road_shape"):
        load_profile(str(p))


# ---- snap ----------------------------------------------------------------- #
def test_snap_finds_the_bench_beside_the_line():
    area = _area()
    dem = _dem(area, _hillside(303.0))
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, [(300, 20), (300, 580)])), area, dem, ALL)
    x = _xy(sh.roads.geometry[0])[:, 0]
    assert np.abs(x[40:-40] - 303.0).max() < 0.8
    assert sh.report["snap_main"]["most_m"] <= 5.5


@pytest.mark.parametrize("slope", [0.0, 0.1, 0.4])
def test_snap_leaves_the_line_where_there_is_no_bench(slope):
    area = _area()
    dem = _dem(area, lambda x, z: 50 + slope * x)
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, [(300, 20), (300, 580)])), area, dem, ALL)
    assert np.abs(_xy(sh.roads.geometry[0])[:, 0] - 300).max() < 0.05


def test_snap_never_goes_past_its_reach():
    area = _area()
    dem = _dem(area, _hillside(312.0))
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, [(300, 20), (300, 580)])), area, dem,
                        {**ALL, "curve": False})
    assert np.abs(_xy(sh.roads.geometry[0])[:, 0] - 300).max() <= rs.KINDS["main"].snap_m + 0.6


def test_snap_off_keeps_the_line():
    area = _area()
    dem = _dem(area, _hillside(303.0))
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, [(300, 20), (300, 580)])), area, dem,
                        {**ALL, "snap": False})
    assert np.abs(_xy(sh.roads.geometry[0])[:, 0] - 300).max() < 0.01


# ---- curve ---------------------------------------------------------------- #
STICKS = [(50, 300), (150, 300), (230, 330), (330, 330), (400, 290), (550, 290)]


def test_curve_turns_sticks_into_one_smooth_line():
    area = _area()
    dem = _dem(area, lambda x, z: 50 + 0 * x)
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, STICKS)), area, dem, ALL)
    p = _xy(sh.roads.geometry[0])
    k = np.abs(rs.curvature(rs.even(p, 2.0)))
    assert 1 / k.max() > rs.KINDS["main"].radius_m
    assert np.abs(np.diff(k)).max() < 0.004                    # it runs in and out gradually
    raw = LineString(STICKS)
    assert max(raw.distance(Point(q)) for q in p) < 2.0
    assert np.allclose(p[0], STICKS[0], atol=0.01) and np.allclose(p[-1], STICKS[-1], atol=0.01)


def test_ways_of_one_road_have_no_kink_between_them():
    area = _area()
    dem = _dem(area, lambda x, z: 50 + 0 * x)
    rows = [({"highway": "primary", "layer": str(i)}, STICKS[i:i + 2]) for i in range(5)]
    rows[2] = (rows[2][0], rows[2][1][::-1])                   # one drawn the other way
    sh = rs.shape_roads(_gdf(*rows), area, dem, ALL)
    assert len(sh.roads) == 5 and sh.roads.bb_order.nunique() == 1
    parts = sorted((_xy(g) for g in sh.roads.geometry), key=lambda p: p[:, 0].min())
    parts = [p if p[0, 0] < p[-1, 0] else p[::-1] for p in parts]
    for a, b in zip(parts, parts[1:]):
        assert np.allclose(a[-1], b[0], atol=1e-6)
    whole = np.vstack([parts[0], *(p[1:] for p in parts[1:])])
    assert 1 / np.abs(rs.curvature(rs.even(whole, 2.0))).max() > rs.KINDS["main"].radius_m


def test_ways_alike_become_one_row():
    area = _area()
    dem = _dem(area, lambda x, z: 50 + 0 * x)
    same = [({"highway": "primary", "oneway": "B"}, STICKS[i:i + 2]) for i in range(5)]
    assert len(rs.shape_roads(_gdf(*same), area, dem, ALL).roads) == 1
    same[2][0]["bridge"] = "T"
    assert len(rs.shape_roads(_gdf(*same), area, dem, ALL).roads) == 3


@pytest.mark.parametrize("turn", [60, 100, 140, 165])
@pytest.mark.parametrize("hw", ["residential", "service", "track"])
def test_a_hairpin_is_opened_wide_enough_for_the_road(turn, hw):
    from biome_brain.roadlayer import road_width
    a = np.radians(turn)
    pts = [(100, 300), (300, 300), (300 + 150 * np.cos(a), 300 + 150 * np.sin(a))]
    area = _area()
    sh = rs.shape_roads(_gdf(({"highway": hw}, pts)), area, _dem(area, lambda x, z: 50 + 0 * x), ALL)
    p = _xy(sh.roads.geometry[0])
    out = rs.spaced(p, rs.KINDS[rs.kind_of(hw)].point_m)
    assert rs.bad_segments(out, road_width(hw)) == 0
    assert max(LineString(pts).distance(Point(q)) for q in p) < 8.0


def test_bad_segments_counts_folded_bends():
    straight = np.array([(0, 0), (10, 0), (20, 0), (30, 0)], float)
    spike = np.array([(0, 0), (6, 0), (12, 0), (12, 1), (6, 1), (0, 1)], float)
    assert rs.bad_segments(straight, 12) == 0
    assert rs.bad_segments(spike, 7) > 3
    t = np.linspace(0, np.pi, 12)[:, None]
    ring = 10 * np.hstack([np.cos(t), np.sin(t)])
    assert rs.bad_segments(ring, 8) == 0 and rs.bad_segments(ring, 24) > 50


# ---- joins of the lines --------------------------------------------------- #
def test_side_roads_stay_joined_to_a_road_that_moves():
    area = _area()
    dem = _dem(area, _hillside(303.0))
    sh = rs.shape_roads(_gdf(({"highway": "service"}, [(300, 300), (200, 300)]),
                             ({"highway": "primary"}, [(300, 20), (300, 580)]),
                             ({"highway": "track"}, [(200, 300), (200, 200)])), area, dem, ALL)
    g = {h: _xy(x) for h, x in zip(sh.roads.highway, sh.roads.geometry)}
    assert LineString(g["primary"]).distance(Point(g["service"][0])) < 0.05
    ends = [g["service"][-1], g["track"][0], g["track"][-1]]
    assert min(np.hypot(*(ends[0] - e)) for e in ends[1:]) < 0.05


def test_order_puts_the_bigger_road_first():
    area = _area()
    sh = rs.shape_roads(_gdf(({"highway": "track"}, [(0, 100), (500, 100)]),
                             ({"highway": "residential"}, [(0, 200), (500, 200)]),
                             ({"highway": "primary"}, [(0, 300), (90, 300)])), area,
                        _dem(area, lambda x, z: 0 * x + 9), ALL)
    o = dict(zip(sh.roads.highway, sh.roads.bb_order))
    assert o["primary"] < o["residential"] < o["track"]


# ---- profile and bed ------------------------------------------------------ #
def _laid(area, dem, rows, output=None, **kw):
    prof = SimpleNamespace(output={"road_shape": True, **(output or {})})
    sh = rs.for_map(prof, _gdf(*rows), area, dem)
    return sh, rs.lay(sh, dem, prof, **kw)


@pytest.mark.parametrize("cell", [1.0, 2.0])
def test_the_bed_is_level_and_the_hill_runs_into_it(cell):
    area = _area(400, cell)
    dem = _dem(area, lambda x, z: 100 + 0.35 * x)
    raw = dem.copy()
    sh, out = _laid(area, dem, [({"highway": "primary"}, [(200, 10), (200, 390)])])
    assert np.array_equal(dem, raw)                           # a copy is changed
    line = _xy(sh.roads.geometry[0])[10:-10]
    half = drawn_half_width("primary")
    assert _cross(raw, area, line, half).min() > 0.3
    assert _cross(out, area, line, half).max() < 0.01
    d = out - raw
    row = d[area.rows // 2]
    x = np.arange(area.cols) * cell
    assert np.abs(row[np.abs(x - 200) > 5 + 2 + 9 + 2 * cell]).max() < 0.01     # ends in a few metres
    assert np.abs(row).max() <= rs.KINDS["main"].cap_m
    assert np.abs(np.diff(out[area.rows // 2])).max() / cell < 1.2            # no wall
    assert sh.report["bed"]["cells"] > 0


def test_the_bed_smooths_bumps_and_keeps_to_its_grade_change():
    area = _area()
    rng = np.random.default_rng(1)
    bumps = rng.normal(0, 0.25, 601)
    dem = _dem(area, lambda x, z: 80 + 0.04 * z + np.interp(z, np.arange(601), bumps))
    sh, out = _laid(area, dem, [({"highway": "primary"}, [(300, 20), (300, 580)])])
    z = np.arange(60, 540, 2.0)
    def change(d):
        h = rs.Ground(area, d)(np.full(len(z), 300.0), z)
        return np.abs(np.diff(np.diff(h) / 2) / 2).max()
    assert change(dem) > 0.05
    assert change(out) < 0.004


def test_a_side_road_meets_the_main_road_at_its_height():
    area = _area()
    dem = _dem(area, lambda x, z: 100 + 0.2 * (x - 300))
    sh, out = _laid(area, dem, [({"highway": "primary"}, [(300, 20), (300, 580)]),
                                ({"highway": "residential"}, [(300, 300), (480, 300)])])
    g = rs.Ground(area, out)
    x = np.arange(300, 420, 1.0)
    h = g(x, np.full(len(x), 300.0))
    assert np.abs(np.diff(h)).max() < 0.3 and abs(h[0] - 100) < 0.2
    assert np.abs(h[:5] - h[0]).max() < 0.05                  # the main road's bed is whole


def test_a_track_ramps_down_from_a_main_road_on_a_fill():
    """The main road bridges a hollow on a fill higher than a track's own limit."""
    area = _area()
    dem = _dem(area, lambda x, z: 100 - 3.5 * np.exp(-((z - 300) / 18.0) ** 2) + 0 * x)
    _sh, out = _laid(area, dem, [({"highway": "primary"}, [(300, 20), (300, 580)]),
                                 ({"highway": "track"}, [(300, 300), (480, 300)])])
    x = np.arange(300, 400, 2.0)
    h = rs.Ground(area, out)(x, np.full(len(x), 300.0))
    assert h[0] > 96.5 + rs.KINDS["track"].fill_m            # the fill is that high
    assert np.abs(np.diff(h)).max() / 2 < 0.3


def test_a_lane_along_a_main_road_lies_level_with_its_bed():
    area = _area()
    dem = _dem(area, lambda x, z: 100 - 0.12 * (x - 300))
    z = np.arange(100, 501, 20.0)
    lane = list(zip(308.5 + 1.2 * np.sin(z / 15), z))        # in and out of the shoulder
    _sh, out = _laid(area, dem, [({"highway": "primary"}, [(300, 20), (300, 580)]),
                                 ({"highway": "service"}, lane)], {"road_shape": {"snap": False}})
    q = _xy(_sh.roads.geometry[list(_sh.roads.highway).index("service")])
    q = rs.even(q[(q[:, 1] > 130) & (q[:, 1] < 470)], 2.0)
    h = rs.Ground(area, out)(q[:, 0], q[:, 1])
    assert np.ptp(h) < 0.1


def test_the_bed_stays_off_the_sea_houses_and_foot_trails():
    area = _area()
    dem = _dem(area, lambda x, z: np.where(x < 290, 0.0, 0.3 * (x - 290)))
    ocean = dem <= 0
    houses = np.zeros(area.shape, bool)
    houses[140:160, 160:170] = True                            # x 320-340, past the bed
    road = [({"highway": "primary"}, [(305, 20), (305, 580)])]
    _sh, out = _laid(area, dem, road, ocean=ocean, buildings=houses)
    assert np.array_equal(out[ocean], dem[ocean])
    past = houses & (np.abs(np.arange(area.cols) * 2.0 - 305) > 7)
    assert np.array_equal(out[past], dem[past])
    _sh, out = _laid(area, dem, [({"highway": "path"}, [(305, 20), (305, 580)])])
    assert np.array_equal(out, dem)


def test_no_cell_goes_past_the_cap():
    area = _area()
    dem = _dem(area, lambda x, z: 100 + 1.2 * x)
    _sh, out = _laid(area, dem, [({"highway": "track"}, [(300, 20), (300, 580)])])
    assert np.abs(out - dem).max() <= rs.KINDS["track"].cap_m + 1e-3


def test_a_gap_under_a_bridge_is_not_filled():
    area = _area()
    dem = _dem(area, lambda x, z: np.where(np.abs(z - 300) < 25, 80.0, 100.0))
    rows = [({"highway": "primary", "bridge": b}, [(300, z0), (300, z1)])
            for b, z0, z1 in (("F", 20, 265), ("T", 265, 335), ("F", 335, 580))]
    _sh, out = _laid(area, dem, rows, {"bridges": True})
    gap = dem < 90
    assert np.abs(out[gap] - 80).max() < 0.01
    near = rs.Ground(area, out)(np.full(2, 300.0), np.array([262.0, 338.0]))
    assert np.abs(near - 100).max() < 0.1


@pytest.mark.parametrize("bridges", [True, False])
def test_a_low_bridge_without_a_deck_does_not_dam_the_river(bridges):
    area = _area()
    dem = _dem(area, lambda x, z: 100 - 1.8 * (np.abs(z - 300) < 9) + 0.0 * x)   # 1.8 m deep
    rows = [({"highway": "unclassified", "bridge": b}, [(300, z0), (300, z1)])
            for b, z0, z1 in (("F", 20, 288), ("T", 288, 312), ("F", 312, 580))]
    _sh, out = _laid(area, dem, rows, {"bridges": bridges})
    assert np.abs((out - dem)[dem < 99]).max() < 0.05


def test_the_road_comes_to_a_modelled_bridge_which_never_moves():
    area = _area(1000)
    s = np.linspace(0, 1, 41)
    deck = np.column_stack([500 + 12 * np.sin(np.pi * s), 400 + 200 * s])      # an arc
    dem = _dem(area, _hillside(496.0))                          # the bench is 4 m beside it
    rows = [({"highway": "primary", "bridge": "F"}, [(500, 20), (503, 200), deck[0]]),
            ({"highway": "primary", "bridge": "T"}, deck),
            ({"highway": "primary", "bridge": "F"}, [deck[-1], (497, 800), (500, 980)])]
    on = LineString(deck + (E0, N0))
    sh = rs.shape_roads(_gdf(*rows), area, dem, ALL,
                        given=lambda xy: LineString(xy).hausdorff_distance(on) < 0.5)
    g = [_xy(x) for x in sh.roads.geometry]
    a, b, c = sorted(g, key=lambda p: p[:, 1].mean())
    a, b, c = (p if p[0, 1] < p[-1, 1] else p[::-1] for p in (a, b, c))
    line = LineString(deck)
    assert max(line.distance(Point(p)) for p in b) < 0.02       # on it, all the way
    for p, q, r, t in ((a[-2], a[-1], b[0], b[1]), (b[-2], b[-1], c[0], c[1])):
        assert np.hypot(*(q - r)) < 0.01                        # and no step at its ends
        u, v = q - p, t - r
        turn = np.degrees(np.arccos(u @ v / np.hypot(*u) / np.hypot(*v)))
        assert turn < 3.0


def test_the_road_meets_the_real_bixby_model(monkeypatch):
    """Runs once bridge_models.py (branch bixby) is merged."""
    bm = pytest.importorskip("biome_brain.bridge_models")
    site = bm.BIXBY
    monkeypatch.setattr(bm, "ready", lambda *a, **k: True)
    e0, n0 = np.round(np.array(site["origin"]) - 600)
    area = TerrainArea(crs=site["crs"], transform=from_origin(e0, n0 + 1200, 2.0, 2.0),
                       rows=600, cols=600, cell_m=2.0, nodata=-9999.0)
    ends = bm.axis(site, [site["s0"], site["s1"]])
    u = (ends[1] - ends[0]) / np.hypot(*(ends[1] - ends[0]))
    off = np.array([u[1], -u[0]]) * 5.0                          # mapped 5 m beside the deck
    a, b = ends + off
    rows = gpd.GeoDataFrame({"highway": ["primary"] * 3, "bridge": ["F", "T", "F"]}, geometry=[
        LineString([a - 300 * u, a]), LineString([a, b]), LineString([b, b + 300 * u])],
        crs=site["crs"])
    out = {"bridges": True}
    roads = bm.fit_roads(rows, area, __import__("biome_brain.bridges", fromlist=["x"]).settings(out))
    dem = np.full(area.shape, 80.0, "float32")
    sh = rs.for_map(SimpleNamespace(output=out), roads, area, dem)
    deck = LineString(bm.axis(site, np.linspace(site["s0"], site["s1"], 200)))
    for tag, g in zip(sh.roads.bridge, sh.roads.geometry):
        if tag == "T":
            assert deck.hausdorff_distance(g) < 0.05
            assert abs(g.length - deck.length) < 0.5             # bridges.fit still knows it
        else:
            assert min(Point(q).distance(Point(p)) for p in (g.coords[0], g.coords[-1])
                       for q in ends) < 0.05


def test_the_ground_at_a_decks_ends_is_levelled():
    area = _area()
    dem = _dem(area, lambda x, z: np.where(np.abs(z - 300) < 25, 80.0, 100.0 + 0.2 * (x - 300)))
    rows = [({"highway": "primary", "bridge": b}, [(300, z0), (300, z1)])
            for b, z0, z1 in (("F", 20, 255), ("T", 255, 345), ("F", 345, 580))]
    _sh, out = _laid(area, dem, rows, {"bridges": True})
    for z in (262.0, 338.0):                                  # on the bridge way, on land
        a, b = rs.Ground(area, out)(np.array([296.0, 304.0]), np.full(2, z))
        assert abs(a - b) < 0.1


def test_bed_off_returns_the_same_heights():
    area = _area()
    dem = _dem(area, lambda x, z: 100 + 0.3 * x)
    sh = rs.shape_roads(_gdf(({"highway": "primary"}, [(300, 20), (300, 580)])), area, dem,
                        {**ALL, "bed": False})
    assert rs.lay(sh, dem, SimpleNamespace(output={})) is dem
    assert rs.lay(None, dem, SimpleNamespace(output={})) is dem


def test_a_map_read_in_blocks_gives_the_same_lines():
    area = _area(2200)
    dem = _dem(area, _hillside(lambda z: 1003 + 4 * np.sin(z / 90)))
    r = _gdf(({"highway": "primary"}, [(1000, 20), (1000, 2180)]))
    a = rs.shape_roads(r, area, dem, ALL).roads.geometry[0]
    tiled = rs.TiledGround(area, lambda r0, c0, r1, c1: dem[r0:r1, c0:c1])
    b = rs.shape_roads(r, area, tiled, ALL).roads.geometry[0]
    assert np.allclose(a.coords, b.coords)


# ---- roads.layer ---------------------------------------------------------- #
def _layer(tmp_path, rows, dem=None, area=None, cfg=ALL):
    area = area or _area()
    dem = _dem(area, lambda x, z: 50 + 0 * x) if dem is None else dem
    sh = rs.shape_roads(_gdf(*rows), area, dem, cfg)
    rep = write_roads_layer(sh.roads, area, dem, str(tmp_path / "roads.layer"), shape=cfg)
    out = {}
    for name in ("roads.layer", "road_markings.layer"):
        for m in re.finditer(r"SplineShapeEntity (\S+) \{ // ([^\n]*)\n coords (\S+) \S+ (\S+)\n(.*?)\n\}",
                             (tmp_path / name).read_text(), re.S):
            o = np.array([float(m[3]), float(m[4])])
            p = np.array([(float(a), float(b)) for a, b in
                          re.findall(r"Position (\S+) \S+ (\S+)", m[5])])
            out[m[1]] = (m[2], p + o)
    return rep, out


def test_a_side_road_ends_at_the_asphalt_edge(tmp_path):
    rep, out = _layer(tmp_path, [
        ({"highway": "primary"}, [(300, 20), (300, 580)]),
        ({"highway": "residential"}, [(300, 200), (480, 200)]),
        ({"highway": "service"}, [(150, 300), (300, 300)]),
        ({"highway": "track"}, [(200, 420), (400, 440)])])               # crosses it
    half = drawn_half_width("primary")
    edge = max(abs(p[:, 0] - 300).max() for n, (h, p) in out.items() if "_edge" in n)
    got = []
    for n, (h, p) in out.items():
        if h.startswith(("residential", "service", "track")):
            d = np.abs(p[:, 0] - 300).min()
            got.append(d)
            assert edge < d < half + 1.0, (n, h, d)
    assert len(got) == 4                                                 # the track in two pieces
    assert rep["joins"]["cut"] == 3


def test_a_slanting_side_road_leaves_the_edge_line_free(tmp_path):
    from biome_brain.roadlayer import road_width
    _rep, out = _layer(tmp_path, [
        ({"highway": "primary"}, [(300, 20), (300, 580)]),
        ({"highway": "residential"}, [(300, 200), (330, 260), (450, 420)])])
    line = [p for h, p in out.values() if h.startswith("residential")][0]
    mesh = LineString(rs.catmull(line)).buffer(road_width("residential") / 2, cap_style="flat")
    assert mesh.bounds[0] > 300 + 3.6                                   # the edge line's middle: 3.675


def _edge_gaps(out, side):
    """(start, length) of the gaps in the edge line on one side of the road x = 300."""
    runs = sorted((p[:, 1].min(), p[:, 1].max()) for n, (h, p) in out.items()
                  if "_edge" in n and (p[:, 0].mean() - 300) * side > 0)
    return [(a[1], b[0] - a[1]) for a, b in zip(runs, runs[1:])]


def test_a_gravel_lane_opens_the_edge_line_only_at_a_true_mouth(tmp_path):
    main = ({"highway": "primary"}, [(300, 20), (300, 580)])
    # a turnout: a lane that leaves flat, runs beside the road and comes back
    _rep, out = _layer(tmp_path, [main, ({"highway": "service"}, [
        (300, 200), (309, 230), (312, 260), (312, 300), (309, 330), (300, 360)])])
    assert _edge_gaps(out, 1) == [] and _edge_gaps(out, -1) == []
    # drawn across the middle line but never out of the asphalt on the far side
    _rep, out = _layer(tmp_path, [main, ({"highway": "service"}, [
        (320, 240), (310, 270), (299, 280), (298, 290), (301, 300), (315, 330)])])
    assert _edge_gaps(out, -1) == []
    # a lane that joins: its own width; a paved side road: as before, with a margin
    _rep, out = _layer(tmp_path, [main, ({"highway": "service"}, [(300, 300), (480, 300)])])
    (at, lane), = _edge_gaps(out, 1)
    assert 3.0 <= lane <= 6.0 and abs(at + lane / 2 - 300) < 1.0
    _rep, out = _layer(tmp_path, [main, ({"highway": "residential"}, [(300, 300), (480, 300)])])
    (_at, paved), = _edge_gaps(out, 1)
    assert paved > lane + 3.0


def test_a_road_drawn_twice_is_drawn_once(tmp_path):
    _rep, out = _layer(tmp_path, [
        ({"highway": "service"}, [(100, 300), (500, 300)]),
        ({"highway": "track"}, [(150, 300.4), (350, 300.4), (350, 500)])])
    tr = [p for h, p in out.values() if h.startswith("track")]
    assert len(tr) == 1 and tr[0][:, 1].min() > 300


def test_the_carriageways_of_one_road_both_stay(tmp_path):
    _rep, out = _layer(tmp_path, [
        ({"highway": "primary", "oneway": "F"}, [(300, 20), (300, 580)]),
        ({"highway": "primary", "oneway": "T"}, [(307, 20), (307, 580)])])
    assert sum(np.ptp(p[:, 1]) for h, p in out.values() if h.startswith("primary")) > 1100


def test_a_road_over_another_is_not_cut(tmp_path):
    _rep, out = _layer(tmp_path, [
        ({"highway": "primary"}, [(300, 20), (300, 580)]),
        ({"highway": "service", "bridge": "T"}, [(200, 300), (400, 300)])])
    assert len([1 for h, p in out.values() if h.startswith("service")]) == 1


def test_road_and_paint_come_from_one_curve_with_even_points(tmp_path):
    rep, out = _layer(tmp_path, [({"highway": "primary"}, STICKS)])
    road = out["Road_1"][1]
    seg = np.hypot(*np.diff(road, axis=0).T)
    assert seg.min() > 6.5 and seg.max() < 9.5
    centre = LineString(rs.catmull(road, 0.2))
    kinds = set()
    for n, (h, p) in out.items():
        m = re.search(r"_(centre_[lr]|edge_[lr])", n)
        if not m:
            continue
        kinds.add(m[1])
        want = 3.675 if m[1].startswith("edge") else 0.12
        d = np.array([centre.distance(Point(q)) for q in rs.catmull(p, 0.5)[8:-8]])
        assert np.abs(d - want).max() < 0.05, m[1]
    assert kinds == {"centre_l", "centre_r", "edge_l", "edge_r"}
    assert rep["bad_segments"] == {"roads": 0, "segments": 0}


def test_off_writes_the_same_layer_as_before(tmp_path):
    """Without road_shape the lines and roads.layer are what they were."""
    area = _area()
    dem = _dem(area, lambda x, z: 50 + 0.1 * x)
    r = _gdf(({"highway": "primary"}, STICKS), ({"highway": "residential"}, [(330, 330), (330, 500)]))
    assert rs.for_map(SimpleNamespace(output={"road_shape": False}), r, area, dem) is None
    rep = write_roads_layer(r, area, dem, str(tmp_path / "roads.layer"),
                            stripes=None, shape=None)
    assert "joins" not in rep and rep["bad_segments"]["segments"] == 0
    assert road_stripes(None)


def test_wiring_the_shape_reaches_masks_heightmap_and_layer(monkeypatch, tmp_path):
    """tiling.prefetch_vectors hands the shaped lines to the carve and to the roads."""
    from biome_brain import roads as roads_mod, tiling
    area = _area()
    dem = _dem(area, _hillside(303.0))
    r = _gdf(({"highway": "primary"}, [(300, 20), (300, 580)]))
    monkeypatch.setattr(roads_mod, "load_roads", lambda *a, **k: r)
    prof = SimpleNamespace(sources={}, output={}, raw={}, name="t")
    hold = {}
    v = tiling.prefetch_vectors(prof, area, str(tmp_path), 30, use_osm=False, ground=dem, hold=hold)
    assert v["highway"] is hold["roads"].roads
    assert abs(_xy(v["highway"].geometry[0])[100, 0] - 303) < 0.8
    prof.output = {"road_shape": False}
    v = tiling.prefetch_vectors(prof, area, str(tmp_path), 30, use_osm=False, ground=dem)
    assert v["highway"] is r


# ---- towns ------------------------------------------------------------------ #
def _town(extra=()):
    """A 4 x 4 street grid, 90 m blocks, each street one way with its corners."""
    at = [100.0 + 90 * i for i in range(4)]
    rows = [({"highway": "residential"}, [(x, z) for z in at]) for x in at]
    rows += [({"highway": "residential"}, [(x, z) for x in at]) for z in at]
    return [*rows, *extra]


def test_a_town_street_is_not_snapped_off_its_mapped_line():
    area = _area()
    bench = _hillside(193.0, half=3.0, slope=0.6)
    alone = rs.shape_roads(_gdf(_town()[1]), area, _dem(area, bench), ALL)
    assert abs(np.median(_xy(alone.roads.geometry[0])[:, 0]) - 193.0) < 1.0
    town = rs.shape_roads(_gdf(*_town()), area, _dem(area, bench), ALL)
    line = min(town.roads.geometry, key=lambda g: abs(g.centroid.x - E0 - 190))
    assert np.abs(_xy(line)[:, 0] - 190.0).max() < 0.3


def test_a_town_street_keeps_the_lidars_height():
    """It dips flat at a crossing; a country road may smooth that over."""
    area = _area()
    step = _dem(area, lambda x, z: 100 + 0.15 * z + 1.2 * np.exp(-((z - 235) / 9) ** 2))
    rows = _town()

    def off(sh):
        ch = next(c for c in sh.chains if np.ptp(c.line[:, 0]) < 1 and abs(c.line[0, 0] - 190) < 2)
        mid = np.abs(ch.line[:, 1] - 235) < 25
        return float(np.abs(ch.y - rs.Ground(area, step)(*ch.line.T))[mid].max())
    alone, town = _laid(area, step.copy(), [rows[1]])[0], _laid(area, step.copy(), rows)[0]
    assert off(town) < 0.45 < off(alone)


def test_a_turning_circle_stays_a_circle():
    area = _area()
    t = np.linspace(-np.pi / 2, 1.5 * np.pi, 17)
    ring = [(300 + 7 * np.cos(a), 307 + 7 * np.sin(a)) for a in t]
    ring[-1] = ring[0]
    sh = rs.shape_roads(_gdf(({"highway": "residential"}, [(300, 100), (300, 300)]),
                             ({"highway": "residential"}, ring)), area,
                        _dem(area, lambda x, z: 100 + 0 * x), ALL)
    p = _xy(next(g for g in sh.roads.geometry if g.length < 60))
    r = np.hypot(p[:, 0] - 300, p[:, 1] - 307)
    assert r.min() > 5.8 and r.max() < 7.4
    assert np.hypot(*(p[0] - p[-1])) < 1e-6 and np.hypot(*(p[0] - (300, 300))) < 0.6


def test_a_block_round_a_square_is_no_turning_circle():
    assert rs._ring_radius(np.array([(0, 0), (80, 0), (80, 80), (0, 80), (0, 0)], float)) is None or \
        rs.RING_ROUND > 16 / (4 * np.pi)
    assert rs._ring_radius(np.array([(0, 0), (80, 0), (80, 20), (40, 20), (0, 20), (0, 0)], float)) is None


def test_a_house_in_the_shoulder_keeps_its_ground():
    area = _area()
    dem = _dem(area, lambda x, z: 100 + 0.3 * (x - 300))
    b = np.zeros(area.shape, bool)
    x = np.arange(area.cols) * area.cell_m
    b[100:110, (x > 303.2) & (x < 312)] = True
    _sh, out = _laid(area, dem.copy(), [({"highway": "residential"}, [(300, 50), (300, 550)])],
                     buildings=b)
    far = b & (np.abs(x - 300) > 4.2)[None]
    assert np.abs((out - dem)[far]).max() < 0.01


def test_a_slanting_lane_without_lines_reaches_the_asphalt_whole():
    """Two plain streets that meet at 45 degrees leave no wedge of earth between
    them; with lines on the bigger one the side street keeps off its edge line."""
    from biome_brain import roadlayer as rl
    big = LineString([(0, 0), (200, 0)])
    side = LineString([(100, 0), (150, 50)])
    cross = LineString([(50, -50), (50, 50)])
    ends = {}
    for road in ("RG_Road_Asphalt_E_01_Narrow", "RG_Road_Asphalt_E_01_DashedLine"):
        table = {"residential": {"centre": "none", "edges": "none", "road": road, "road_width_m": 6.0}}
        ways = [(k, "residential", False, True, False) for k in range(3)]
        got, _ = rl.trim_joins([[big], [side], [cross]], ways, table)
        half = rl.drawn_half_width("residential", table)
        assert got[0] == [big]
        ends[road] = min(c[1] for c in got[1][0].coords)
        # a square crossing is cut at the asphalt edge on both sides either way
        assert [round(min(abs(c[1]) for c in ln.coords), 1) for ln in got[2]] \
            == pytest.approx([half - rl.SIDE_END_OVERLAP_M] * 2, abs=0.3)
    plain, lined = ends.values()
    assert rl.PLAIN_JOIN_MIN_M <= plain < 1.0 and lined > half + 1.0
def test_a_side_road_at_a_bridges_end_starts_at_the_decks_height():
    """Old Coast Road leaves Highway 1 at the end of Bixby Bridge, over the slope."""
    area = _area()
    dem = _dem(area, lambda x, z: np.where(np.abs(z - 300) < 25, 80.0, 100.0)
               - np.where((z >= 325) & (z < 345) & (x > 304), 3.5, 0.0))
    rows = [({"highway": "primary", "bridge": b}, [(300, z0), (300, z1)])
            for b, z0, z1 in (("F", 20, 265), ("T", 265, 335), ("F", 335, 580))]
    side = ({"highway": "unclassified"}, [(300, 335), (330, 345), (420, 350)])
    under = ({"highway": "track"}, [(200, 300), (400, 300)])          # this one passes under the bridge
    sh, out = _laid(area, dem, [*rows, side, under], {"bridges": True})
    ch = next(c for c in sh.chains if sh.classes[c.ways[0][0]] == "unclassified")
    p = ch.line if np.hypot(*(ch.line[0] - (300, 335))) < 3 else ch.line[::-1]
    h = rs.Ground(area, out)(p[:20, 0], p[:20, 1])
    assert np.abs(h[:5] - 100).max() < 0.2 and np.abs(np.diff(h)).max() < 0.4
    assert abs(rs.Ground(area, out)(np.array([300.0]), np.array([300.0]))[0] - 80) < 0.3


def test_a_turnouts_loop_over_the_cliff_is_cut():
    area = _area()
    dem = _dem(area, lambda x, z: 100 - 1.2 * np.maximum(x - 320, 0) + 0 * z)      # a cliff from x 320
    loop = ({"highway": "service"}, [(300, 200), (312, 210), (314, 260), (330, 268), (332, 276),
                                     (312, 270), (306, 262), (305, 215), (300, 210)])
    dead = ({"highway": "service"}, [(300, 400), (318, 402), (340, 404)])
    through = ({"highway": "service"}, [(300, 500), (345, 505)])
    far = ({"highway": "track"}, [(345, 505), (345, 580)])
    main = ({"highway": "primary"}, [(300, 20), (300, 200), (300, 210), (300, 400), (300, 500), (300, 580)])
    sh = rs.shape_roads(_gdf(main, loop, dead, through, far), area, dem, ALL)
    lanes = [_xy(g) for g, hw in zip(sh.roads.geometry, sh.roads.highway) if hw == "service"]
    assert sh.report["lanes_cut_at_edge"] == 2
    assert all(q[:, 0].max() < 326 for q in lanes if q[:, 1].max() < 450)
    assert any(q[:, 0].max() > 340 for q in lanes)                    # a lane that leads on stays whole
