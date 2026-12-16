"""bridges.py: stock concrete decks and piers where a road bridge spans a gap."""

import math
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString                           # noqa: E402

from biome_brain import bridges, roadlayer                        # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 400
ROAD_Z = 200.5           # the road runs east-west along this northing (local metres)
CANYON = (150, 250)      # eastings (local) of the canyon under the bridge
ON = {"bridges": {"enabled": True}}


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _dem(depth=60.0, level=80.0, rise=0.0):
    """Ground at `level` (rising `rise` m from west to east), cut by a V canyon
    `depth` deep between the eastings CANYON, running north-south."""
    x = np.arange(SIZE) + 0.5
    ground = level + rise * x / SIZE
    a, b = CANYON
    mid, half = (a + b) / 2, (b - a) / 2
    v = np.clip(1 - np.abs(x - mid) / half, 0, 1) * depth
    return np.tile((ground - v).astype("float32"), (SIZE, 1))


def _roads(depth_bridge=(140, 260), highway="primary"):
    """Approach - bridge - approach, as OSM maps it (the bridge its own way)."""
    a, b = depth_bridge
    z = N0 + ROAD_Z
    geoms = [LineString([(E0 + 10, z), (E0 + a, z)]),
             LineString([(E0 + a, z), (E0 + b, z)]),
             LineString([(E0 + b, z), (E0 + 390, z)])]
    return gpd.GeoDataFrame({"highway": [highway] * 3, "bridge": ["F", "T", "F"]},
                            geometry=geoms, crs=CRS)


def _layer_blocks(path):
    text = open(path).read()
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text):
        if not block.startswith("SplineShapeEntity"):
            continue
        o = [float(v) for v in re.search(r"coords ([-\d. ]+)", block).group(1).split()]
        pts = [tuple(o[k] + float(v) for k, v in enumerate(ln.split()[1:4]))
               for ln in block.splitlines() if ln.strip().startswith("Position ")]
        yield block.split("\n", 1)[0], np.array(pts)


def _csv(path):
    rows = []
    for line in open(path):
        q = line.index('"', 1)
        nums = [float(v) for v in line[q + 1:].split()]
        rows.append((line[1:q], *nums))
    return rows


# --------------------------------------------------------------------------- #
def test_settings_off_unless_enabled():
    assert bridges.settings({}) is None
    assert bridges.settings(None) is None
    assert bridges.settings({"bridges": False}) is None
    assert bridges.settings({"bridges": {"enabled": False}}) is None
    assert bridges.settings({"bridges": {"min_gap_m": 5}}) is None     # needs enabled: true
    on = bridges.settings({"bridges": {"enabled": True, "min_gap_m": 6}})
    assert on["min_gap_m"] == 6 and on["max_pieces"] == bridges.DEFAULTS["max_pieces"]
    assert bridges.settings({"bridges": True})["enabled"] is True


def test_span_measures_the_gap_under_the_deck_line():
    pts = [{"x": float(x), "y": 0.0, "z": ROAD_Z} for x in range(140, 261, 5)]
    sp = bridges.span(pts, _dem(), _area())
    assert sp["ok"] and sp["length_m"] == pytest.approx(120.0)
    assert sp["y0"] == pytest.approx(80.0, abs=0.1) and sp["y1"] == pytest.approx(80.0, abs=0.1)
    assert sp["gap_m"] == pytest.approx(60.0, abs=1.5)
    assert sp["over_m"] < 0.5


def _line(fn, n=80, step=3.0):
    return [dict(zip("xz", fn(i * step))) | {"y": 0.0} for i in range(n)]


def _deck(pts, dem, cfg=None):
    sp, deck = bridges.fit(pts, "primary", dem, _area(), cfg or bridges.settings(ON))
    assert deck is not None, sp
    return deck, *bridges.lay_deck(deck, dem, _area())


def _corner(d, along, across):
    """World (x, y, z) of a point of a deck piece, from the model's X and Z."""
    r, t = math.radians(d["yaw"]), math.tan(math.radians(d["roll"]))
    return (d["x"] + along * math.cos(r) + across * math.sin(r), d["y"] + along * t,
            d["z"] - along * math.sin(r) + across * math.cos(r))


def test_the_deck_covers_the_gap_only_and_stands_on_piers():
    dem = _dem()
    pts = _line(lambda s: (60 + s, ROAD_Z), n=95)          # the way: x 60..342, the canyon 150..250
    deck, decks, pillars = _deck(pts, dem)
    assert 60 + deck["a"] <= 152 and 60 + deck["b"] >= 248
    assert deck["b"] - deck["a"] < 100 + 13.5              # not the 182 m of solid ground
    x = decks[0]["x"]
    for d in decks:                                        # end to end, level, eastwards
        assert d["x"] == pytest.approx(x, abs=0.02)
        assert math.cos(math.radians(d["yaw"])) == pytest.approx(1.0)
        assert d["y"] == pytest.approx(80.0, abs=0.05)
        x += d["length_m"]
    foot = {}
    for p in pillars:
        foot.setdefault(p["x"], []).append(p["y"])
    for px, ys in foot.items():
        ground = dem[0, int(px + bridges.PILLAR_CENTRE_X_M)]
        assert min(ys) + bridges.PILLAR_BOTTOM_M < ground
        assert max(ys) + bridges.PILLAR_TOP_M == pytest.approx(80.0 + bridges.DECK_BOTTOM_M, abs=0.05)
        assert np.allclose(np.diff(sorted(ys)), bridges.PILLAR_H_M)
    assert len(foot) == len(decks) - 1


@pytest.mark.parametrize("way", [
    lambda s: (200.5, 100 + s),                                            # north
    lambda s: (340 - s, ROAD_Z),                                           # west
    lambda s: (200 - 90 * math.cos(s / 90), 130 + 90 * math.sin(s / 90)),  # a 90 m bend
])
def test_the_deck_has_no_step_and_no_hole(way):
    ground = np.tile(np.linspace(70, 60, SIZE, dtype="float32"), (SIZE, 1))
    pts = _line(way, n=70)
    xx, rr = np.meshgrid(np.arange(SIZE) + .5, np.arange(SIZE))
    zz = SIZE - rr - .5
    pit = np.zeros((SIZE, SIZE), bool)                     # a pit under the middle of the way
    for p in pts[20:50]:
        pit |= np.hypot(xx - p["x"], zz - p["z"]) < 12
    dem = np.where(pit, ground - 30, ground).astype("float32")
    deck, decks, _ = _deck(pts, dem)
    assert len(decks) >= 4
    for d, e in zip(decks, decks[1:]):
        a, b = _corner(d, d["length_m"], 0), _corner(e, 0, 0)
        r = math.radians(d["yaw"])
        along = (b[0] - d["x"]) * math.cos(r) - (b[2] - d["z"]) * math.sin(r)
        assert abs(_corner(d, along, 0)[1] - b[1]) < 0.05   # no step where the next one starts
        for w in (-3.9, 0.0, 3.9):                          # ... and it starts inside this one
            q = _corner(e, 0, w)
            along = (q[0] - d["x"]) * math.cos(r) - (q[2] - d["z"]) * math.sin(r)
            assert along < d["length_m"] + 0.1
    ends = _corner(decks[0], 0, 0), _corner(decks[-1], decks[-1]["length_m"], 0)
    cut = deck["way"].cut(deck["a"], deck["b"])
    for end, p, y in zip(ends, (cut[0], cut[-1]), (deck["y0"], deck["y1"])):
        assert math.hypot(end[0] - p["x"], end[2] - p["z"]) < 0.3 and abs(end[1] - y) < 0.1


def test_roads_layer_marks_the_deck_and_writes_bridges_csv(tmp_path):
    odir = tmp_path / "objects"
    rep = roadlayer.write_roads_layer(_roads(), _area(), _dem(), str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(odir / "roads_reference.csv"),
                                      guardrails=False, bridges=bridges.settings(ON))
    blocks = list(_layer_blocks(tmp_path / "roads.layer"))
    marked = [(h, p) for h, p in blocks if bridges.MARK in h]
    assert len(marked) == 1 and len(blocks) in (3, 4, 5)
    ends = [q for h, p in blocks if bridges.MARK not in h for q in (p[0], p[-1])]
    for e in (marked[0][1][0], marked[0][1][-1]):           # a road meets each end of the deck
        assert min(np.linalg.norm(e - q) for q in ends) < 0.6
    # ... and says which of its ends does, so the plugin lets the asphalt run up to it
    flush = [(re.search(r"\| flush: (start|end|start\+end) \| .*fq: ", h).group(1), q)
             for h, q in blocks if "flush" in h]
    # the painted lines run up to the deck, no dead end there
    stripes = [q for _h, q in _layer_blocks(tmp_path / "road_markings.layer")]
    for e in (marked[0][1][0], marked[0][1][-1]):
        assert min(min(math.hypot(*(p[[0, 2]] - e[[0, 2]])) for p in (q[0], q[-1])) for q in stripes) < 0.5
    deck_ends = (marked[0][1][0], marked[0][1][-1])
    at = [q[0] if k == "start" else q[-1] for where, q in flush for k in where.split("+")]
    assert all(min(np.linalg.norm(p - e) for p in at) < 0.3 for e in deck_ends)
    # its asphalt laps under the deck's edge: edge to edge left a line of dirt
    (a, b), lap = deck_ends, bridges.DECK_LAP_M
    over = [np.dot(min(at, key=lambda p: np.linalg.norm(p - e)) - e, to - e) / np.linalg.norm(to - e)
            for e, to in ((a, b), (b, a))]
    assert over == pytest.approx([lap, lap], abs=0.02)
    head, p = marked[0]
    assert "| prefab: " in head and "fq: " in head          # the other readers still parse it
    # the deck spline is straight at the abutments' height, not down in the canyon
    assert np.all(np.abs(p[:, 1] - 80.0) < 0.2)
    others = [p for h, p in blocks if bridges.MARK not in h]
    assert all(np.all(np.abs(q[:, 1] - 80.0) < 0.5) for q in others)
    rows = _csv(odir / bridges.CSV_NAME)
    decks = [r for r in rows if "ConcreteBridge_01_Narrow" in r[0]]
    pillars = [r for r in rows if r[0] == bridges.PILLAR]
    assert 95 <= sum(26.0 if "Long" in r[0] else 13.0 for r in decks) <= 117.0
    assert len(pillars) >= 6 and len(rows) == len(decks) + len(pillars)
    assert all(len(r) == 8 and r[7] == 1.0 for r in rows)       # X Y Z Yaw Pitch Roll Scale
    b = rep["bridges"]
    assert b["pieces"] == len(decks) and b["pillars"] == len(pillars)
    assert b["bridges"][0]["gap_m"] == pytest.approx(60.0, abs=2)
    ref = open(odir / "roads_reference.csv").read().splitlines()
    assert sum(r.endswith(",1") for r in ref) == 1                # still a bridge for the rails


def test_low_bridge_stays_a_road_and_off_writes_no_mark(tmp_path):
    odir = tmp_path / "objects"
    roadlayer.write_roads_layer(_roads(), _area(), _dem(depth=2.0), str(tmp_path / "roads.layer"),
                                ref_csv_path=str(odir / "roads_reference.csv"),
                                guardrails=False, bridges=bridges.settings(ON))
    assert bridges.MARK not in open(tmp_path / "roads.layer").read()
    assert open(odir / bridges.CSV_NAME).read() == ""
    # off: no mark, and a bridges.csv a build before left is emptied, not kept
    (odir / bridges.CSV_NAME).write_text('"x" 1 2 3 0 0 0 1\n')
    roadlayer.write_roads_layer(_roads(), _area(), _dem(), str(tmp_path / "roads.layer"),
                                ref_csv_path=str(odir / "roads_reference.csv"),
                                guardrails=False, bridges=None)
    assert bridges.MARK not in open(tmp_path / "roads.layer").read()
    assert open(odir / bridges.CSV_NAME).read() == ""


def test_trails_and_short_ways_get_no_deck(tmp_path):
    cfg = bridges.settings(ON)
    roadlayer.write_roads_layer(_roads(highway="footway"), _area(), _dem(),
                                str(tmp_path / "roads.layer"), guardrails=False, bridges=cfg)
    assert bridges.MARK not in open(tmp_path / "roads.layer").read()
    p = bridges.Planner(cfg, _dem(), _area())
    short = [{"x": 195.0, "y": 0.0, "z": ROAD_Z}, {"x": 200.0, "y": 0.0, "z": ROAD_Z}, {"x": 205.0, "y": 0.0, "z": ROAD_Z}]
    assert p.split(short, "primary") == [(short, None)]
    assert p.skipped and p.skipped[0]["why"] == "short"


def test_a_steep_deck_stays_a_road():
    # Palo Colorado Road: the way's ends read 386.4 m and 380.6 m 26 m apart
    cfg = bridges.settings(ON)
    p = bridges.Planner(cfg, _dem(rise=-80.0), _area())
    pts = [{"x": float(x), "y": 0.0, "z": ROAD_Z} for x in range(140, 261, 5)]
    assert p.split(pts, "primary") == [(pts, None)]              # 80 m over 400 m: 24 m over the way
    assert p.skipped[0]["why"] == "steep"
    p = bridges.Planner(cfg, _dem(rise=-30.0), _area())
    assert p.split(pts, "primary") and p.bridges          # 9 m over 120 m: 7.5 %


def test_a_way_across_a_slope_gets_no_deck():
    # Palo Colorado Road, E604336 N4026015: the mapped line lies on a ravine's
    # side, the ground behind its ends falls away steeply
    x = np.arange(SIZE) + .5
    dem = _dem(depth=30.0) - np.tile(0.25 * np.clip(145 - x, 0, None), (SIZE, 1)).astype("float32")
    p = bridges.Planner(bridges.settings(ON), dem, _area())
    runs = p.plan([("primary", False, np.array([[40, ROAD_Z], [145, ROAD_Z]])),
                   ("primary", True, np.array([[145, ROAD_Z], [255, ROAD_Z]]))])
    assert [d for r in runs for _, d in r] == [None, None] and p.skipped[0]["why"] == "steep"


def test_caps_hold_the_entity_count():
    cfg = {**bridges.settings(ON), "max_pieces": 3}
    p = bridges.Planner(cfg, _dem(), _area())
    pts = [{"x": float(x), "y": 0.0, "z": ROAD_Z} for x in range(140, 261, 5)]
    assert p.split(pts, "primary") == [(pts, None)]
    assert p.rows == [] and p.skipped[0]["why"] == "over the cap"


def test_road_bed_paint_leaves_the_deck_only():
    from biome_brain import rio
    area, roads, cfg = _area(), _roads(), bridges.settings(ON)

    def bed():
        return rio.rasterize_mask(list(roads.geometry), area, buffer_m=4.0)
    row = SIZE - 1 - int(ROAD_Z)
    b = bed()
    bridges.clear_beds(b, roads, _dem(), area, cfg)
    assert not b[row - 4:row + 5, 162:238].any() and b[row, 50] and b[row, 350]
    for dem, c in ((_dem(depth=2.0), cfg), (_dem(), None)):       # a low bridge; switched off
        b = bed()
        bridges.clear_beds(b, roads, dem, area, c)
        assert (b == bed()).all()


def test_a_bank_over_the_deck_is_cut_in_the_heightmap(tmp_path):
    from biome_brain.bundle_trees import read_asc
    from biome_brain.rio import write_heightmap
    dem, area = _dem(), _area()
    row = SIZE - 1 - int(ROAD_Z)
    dem[row - 8:row - 1, :] += np.where(np.arange(SIZE) < 160, 3.0, 0.0)   # 3 m of bank beside the road
    asc, tif = tmp_path / "heightmap.asc", tmp_path / "heightmap.tif"
    write_heightmap(dem, area, str(asc), tif_path=str(tif))
    rep = roadlayer.write_roads_layer(_roads(), area, dem, str(tmp_path / "roads.layer"),
                                      guardrails=False, bridges=bridges.settings(ON))
    with rasterio.open(tif) as ds:
        after = ds.read(1)
    moved = np.argwhere(after != dem)
    assert rep["bridges"]["bank_cells"] == len(moved) > 0
    assert np.abs(moved[:, 0] - row).max() <= 9 and moved[:, 1].min() >= 120   # the deck and its approach only
    assert after[row - 3, 155] < 80.0 and after[row - 3, 100] == dem[row - 3, 100]
    assert np.allclose(read_asc(str(asc)), after, atol=0.01)


def test_the_ground_meets_the_deck_s_edge_without_a_dip():
    """0.1 m lower one cell under the deck must not pull down the ground at the
    joint itself: the terrain is a 2 m grid, and a 7 cm lip stood there."""
    way = bridges._way([{"x": float(x), "z": 40.5, "y": 0.0} for x in range(0, 200, 2)])
    deck = {"way": way, "a": 60.0, "b": 140.0, "y0": 80.0, "y1": 80.0, "rise0": 0.0, "rise1": 0.0,
            "line": [{"x": 60.0, "z": 40.5, "y": 80.0}, {"x": 140.0, "z": 40.5, "y": 80.0}]}
    out = bridges.grade_dem([deck], _area(), np.full((SIZE, SIZE), 81.0, "float32"))
    row = SIZE - 1 - 40
    cells = {x: float(out[row, x]) for x in range(56, 64)}           # centres at x + 0.5
    assert all(abs(cells[x] - 80.0) < 1e-3 for x in range(56, 60))    # the road
    assert 79.93 < cells[60] < 79.96 and cells[61] < 79.91           # under the deck, falling


def test_the_build_script_counts_the_placed_pieces():
    """Get-TileChanges reads the import's report lines: a tile whose only content
    is a piece of bridge must not count as empty (it would not be saved)."""
    import os
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "enfusion")
    plugin = open(os.path.join(root, "scripts/WorkbenchGame/BiomeBrain/BB_Features.c"), encoding="utf-8").read()
    msg = re.search(r'string\.Format\("([^"]*bridges\.csv ->[^"]*)"', plugin).group(1).replace("%1", "7")
    script = open(os.path.join(root, "tools/Build-EnfusionMap.ps1"), encoding="utf-8").read()
    pattern = re.search(r"\[regex\]::Matches\(\$l, '([^']+)'\)", script).group(1)
    assert "7" in re.search(pattern, msg).groups()


# --------------------------------------------------------------------------- #
# where the deck meets the road
# --------------------------------------------------------------------------- #
def _piece_ends(rows):
    out = []
    for r in rows:
        if "ConcreteBridge_01_Narrow" in r[0]:
            ln, yaw = (26.0 if "Long" in r[0] else 13.0), math.radians(r[4])
            rise = ln * math.tan(math.radians(r[6]))
            out += [(r[1], r[2], r[3]), (r[1] + ln * math.cos(yaw), r[2] + rise, r[3] - ln * math.sin(yaw))]
    return np.array(out)


@pytest.mark.parametrize("bend", [0.0, 0.12])
@pytest.mark.parametrize("west, east", [(a, b) for a in (149, 146, 142) for b in (251, 255, 261)]
                         + [(152, 248), (120, 290)])
def test_road_and_last_piece_meet_whatever_the_way_leaves_over(tmp_path, west, east, bend):
    """Bixby Creek: 3.7 m of the way lay past the last piece and got neither deck
    nor road. And where the pieces reach past the way, the next road starts at
    their end, not under them."""
    z = N0 + ROAD_Z
    geoms = [LineString([(E0 + west - 100, z - 100 * bend), (E0 + west, z)]),
             LineString([(E0 + west, z), (E0 + east, z)]),
             LineString([(E0 + east, z), (E0 + east + 90, z - 90 * bend)])]
    roads = gpd.GeoDataFrame({"highway": ["primary"] * 3, "bridge": ["F", "T", "F"]},
                             geometry=geoms, crs=CRS)
    rep = roadlayer.write_roads_layer(roads, _area(), _dem(), str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(tmp_path / "objects" / "r.csv"),
                                      guardrails=False, bridges=bridges.settings(ON))
    assert rep["bridges"]["open_ends"] == []
    ends = _piece_ends(_csv(tmp_path / "objects" / bridges.CSV_NAME))
    blocks = list(_layer_blocks(tmp_path / "roads.layer"))
    deck = [p for h, p in blocks if bridges.MARK in h][0]
    road = np.array([q for h, p in blocks if bridges.MARK not in h for q in (p[0], p[-1])])
    for e in (deck[0], deck[-1]):
        for other in (ends, road):
            d = np.abs(other - e)
            assert (np.hypot(d[:, 0], d[:, 2]) + d[:, 1]).min() < 0.3
    # and no road runs on under the deck
    for h, p in blocks:
        if bridges.MARK not in h:
            assert p[:, 0].max() < deck[0][0] + 0.3 or p[:, 0].min() > deck[-1][0] - 0.3
            assert np.hypot(*np.diff(p[:, [0, 2]], axis=0).T).min() > 3.9


def test_an_end_too_short_for_a_road_with_none_to_join_is_reported():
    p = bridges.Planner(bridges.settings(ON), _dem(), _area())
    for last, n in ((251.5, 1), (290.0, 0)):
        p.open_ends = []
        runs = p.plan([("primary", True, np.array([[148.6, ROAD_Z], [200.0, ROAD_Z], [last, ROAD_Z]]))])
        assert [d for _, d in runs[0] if d] == [True]
        assert all(math.hypot(q[-1]["x"] - q[0]["x"], q[-1]["z"] - q[0]["z"]) >= 4 for q, d in runs[0])


def _bench():
    """Rocky Creek's south end: the road comes down a hillside bench at 5 %, the
    ground falls away on one side, and the canyon's rim eats into its last metres."""
    x, z = np.meshgrid(np.arange(SIZE) + .5, SIZE - np.arange(SIZE) - .5)
    road = 80.0 + 0.05 * np.clip(150 - x, 0, None)
    side = np.clip(ROAD_Z - 4.0 - z, 0, None) * 0.7
    rim = np.clip(x - 146.0, 0, 4) / 4 * 2.0                        # 2 m down by x = 150
    canyon = np.clip(1 - np.abs(x - 200) / 50, 0, 1) * 60
    rim = np.where(x > 250, np.clip(254 - x, 0, 4) / 4 * 2.0, rim)
    return (road - side - rim * (x < 254) - canyon).astype("float32")


def test_the_deck_takes_its_height_from_the_road_not_from_the_rim(tmp_path):
    from biome_brain.rio import write_heightmap
    dem, area = _bench(), _area()
    tif = tmp_path / "heightmap.tif"
    write_heightmap(dem, area, str(tmp_path / "heightmap.asc"), tif_path=str(tif))
    rep = roadlayer.write_roads_layer(_roads((148, 252)), area, dem, str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(tmp_path / "objects" / "r.csv"),
                                      guardrails=False, bridges=bridges.settings(ON))
    b = rep["bridges"]["bridges"][0]
    blocks = list(_layer_blocks(tmp_path / "roads.layer"))
    deck = [p for h, p in blocks if bridges.MARK in h][0]
    a = deck[0][0]
    row = SIZE - 1 - int(ROAD_Z)
    assert dem[row, int(a)] < 79.4                                  # the one cell is on the rim
    assert b["y0"] == pytest.approx(80.0 + 0.05 * (150 - a), abs=0.25)
    assert b["y1"] == pytest.approx(80.0, abs=0.1)
    assert b["approach_pct"][0] == pytest.approx(5.0, abs=1.0)
    with rasterio.open(tif) as ds:
        after = ds.read(1)
    road = np.arange(int(a) - 20, int(a) + 1)                       # the approach, graded to the deck
    for w in (-4, 0, 4):
        line = after[row + w, road]
        assert np.abs(np.diff(line)).max() < 0.16                   # no ramp: 5 % road, 0 % deck, the 0.1 m under it
        assert line[-1] == pytest.approx(b["y0"], abs=0.2)
    first = np.arange(int(a) + 1, int(a) + 14)                      # nothing stands over the deck
    assert (after[row - 4:row + 5, first] < b["y0"]).all()
    assert (after[row, : int(a) - 26] == dem[row, : int(a) - 26]).all()     # further back as it was


def test_no_two_deck_pieces_lie_in_one_plane_on_a_bend():
    pts = _line(lambda s: (200 - 90 * math.cos(s / 90), 130 + 90 * math.sin(s / 90)), n=70)
    deck = {"way": bridges._way(pts), "a": 0.0, "y0": 50.0, "y1": 50.0}
    deck["pieces"] = bridges.layout(deck["way"], 10.0, 150.0)
    deck["b"] = deck["pieces"][-1]["s1"]
    decks, _ = bridges.lay_deck(deck, np.zeros((SIZE, SIZE), "float32"), _area())
    ys = [d["y"] for d in decks]
    assert all(0.005 < abs(p - q) < 0.02 for p, q in zip(ys, ys[1:]))


def test_a_build_without_roads_empties_an_old_bridges_csv(tmp_path):
    import os
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src/biome_brain")
    for name in ("pipeline.py", "bundle_full.py"):
        assert "clear_csv(odir)" in open(os.path.join(root, name), encoding="utf-8").read()
    (tmp_path / bridges.CSV_NAME).write_text('"x" 1 2 3 0 0 0 1\n')
    bridges.clear_csv(str(tmp_path))
    assert open(tmp_path / bridges.CSV_NAME).read() == ""


def test_the_plugin_holds_the_bridges_wherever_it_settles_objects():
    """A building prefab keeps its Y relative to the ground, which the road and
    river generators move after the bridges are placed."""
    import os
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "enfusion")
    plugin = open(os.path.join(root, "scripts/WorkbenchGame/BiomeBrain/BB_Features.c"), encoding="utf-8").read()
    settle = plugin[plugin.index("int SettleObjects("):plugin.index("int SettleBridges(")]
    assert "SettleBridges()" in settle and "BridgeName(serial, y)" in plugin
    msg = re.search(r'string\.Format\("(objects: bridges held[^"]*)"', plugin).group(1)
    script = open(os.path.join(root, "tools/Build-EnfusionMap.ps1"), encoding="utf-8").read()
    pattern = re.search(r"\[regex\]::Matches\(\$l, '([^']+)'\)", script).group(1)
    assert not re.search(pattern, msg.replace("%1", "7").replace("%2", "8"))    # moved is not placed


def test_trees_keep_clear_of_a_deck_s_edge(tmp_path):
    """road_corridors: a deck spline is cleared as wide as the stock deck plus
    DECK_CLEAR_M (its ends lie just over the ground), a road by its class."""
    from biome_brain import roadlayer
    assert roadlayer.DECK_HALF_M == bridges.DECK_HALF_WIDTH_M
    assert roadlayer.DECK_MARK == "| " + bridges.MARK
    layer = tmp_path / "roads.layer"
    blk = ("SplineShapeEntity Road_{n} {{ // primary | prefab: RG_Road_Asphalt_E_01{mark}"
           " | fq: x\n coords 0 0 {z}\n Points {{\n  ShapePoint sp_0 {{\n   Position 0 0 0\n  }}\n"
           "  ShapePoint sp_1 {{\n   Position 100 0 0\n  }}\n }}\n}}\n")
    layer.write_text(blk.format(n=1, mark="", z=0) + blk.format(n=2, mark=" | bridge: deck", z=100))
    cor = roadlayer.road_corridors(str(layer))
    from shapely.geometry import Point
    half = float(roadlayer.tag_for_highway("primary")["width"]) / 2
    assert cor.contains(Point(50, half + 0.9)) and not cor.contains(Point(50, half + 1.1))
    edge = bridges.DECK_HALF_WIDTH_M + roadlayer.DECK_CLEAR_M + 1.0
    assert cor.contains(Point(50, 100 + edge - 0.1)) and not cor.contains(Point(50, 100 + edge + 0.1))


def test_road_bed_paint_stays_where_the_ground_is_just_under_the_deck():
    """Plants and stones stood through the first metres of the Rocky Creek deck."""
    way = bridges._way([{"x": float(x), "z": 40.5, "y": 0.0} for x in range(0, 200, 2)])
    deck = {"way": way, "a": 60.0, "b": 140.0, "y0": 80.0, "y1": 80.0}
    dem = np.tile(80.0 - np.clip(np.minimum(np.arange(SIZE) - 60.0, 140.0 - np.arange(SIZE)), 0, 30),
                  (SIZE, 1)).astype("float32")                # falls 1:1 from both ends
    a, b = bridges._open_under(way, deck, 5.0, dem, _area())
    assert 61.0 <= a <= 65.0 and 135.0 <= b <= 139.0
    assert bridges._open_under(way, deck, 5.0, np.full_like(dem, 79.5), _area())[0] == 140.0


def _over(kind="river", depth=1.8, highway="unclassified", tunnel=None, level=80.0):
    """A road over a shallow channel 18 m wide at x 200, its bridge way 24 m long."""
    x = np.arange(SIZE) + 0.5
    dem = np.tile((level - depth * (np.abs(x - 200) < 9)).astype("float32"), (SIZE, 1))
    waters = gpd.GeoDataFrame({"waterway": [kind], "tunnel": [tunnel]}, crs=CRS, geometry=[
        LineString([(E0 + 203, N0 + 10), (E0 + 203, N0 + 390)])])
    return dem, bridges.mark_water(_roads((188, 212), highway), waters)


def _decks_of(roads, dem):
    p = bridges.Planner(bridges.settings(ON), dem, _area())
    p.plan(bridges.road_lines(roads, _area()))
    return p


def test_a_low_bridge_over_a_river_gets_a_deck_clear_of_the_water():
    dem, roads = _over()
    assert list(roads["over_water"] != "") == [False, True, False]
    p = _decks_of(roads, dem)
    (d,), (b,) = p.decks, p.bridges
    assert d["a"] < 4 and d["b"] > 20                                # the channel and its banks
    assert min(d["y0"], d["y1"]) + bridges.DECK_BOTTOM_M >= 78.2 + 0.14 + 0.59
    assert b["over_water"] and b["lift_m"] == pytest.approx(0.27, abs=0.05)
    for other in (_over(kind="stream", depth=0.4), _over(highway="footway"), _over(tunnel="culvert")):
        assert not _decks_of(*other[::-1]).decks                     # a culvert, as before
    assert _decks_of(*_over(kind="stream")[::-1]).decks              # room for a deck: a deck
    assert not _decks_of(_roads((188, 212), "unclassified"), dem).decks


def test_the_road_beds_climb_to_a_lifted_deck_and_keep_it():
    from types import SimpleNamespace
    from biome_brain import roadshape
    dem, roads = _over(depth=0.6)
    prof = SimpleNamespace(output={"bridges": True, "road_shape": True})
    sh = roadshape.for_map(prof, roads, _area(), dem)
    want = _decks_of(sh.roads, dem).decks[0]
    assert max(want["lift"]) > 1.3
    out = roadshape.lay(sh, dem.copy(), prof)
    (d,) = _decks_of(sh.roads, out).decks                            # the same deck on the beds
    assert [d[k] for k in ("a", "b", "y0", "y1")] == pytest.approx(
        [want[k] for k in ("a", "b", "y0", "y1")], abs=0.15)
    row = out[SIZE - int(ROAD_Z) - 1]
    end = int(188 + d["a"])
    assert row[end - 4] > 80 + max(want["lift"]) - 0.5               # climbed to it
    assert np.abs(np.diff(row[:end - 2])).max() < 0.10               # within the grade limit
    assert np.abs(row[194:206] - dem[0, 194:206]).max() < 0.01       # and the river is not dammed
