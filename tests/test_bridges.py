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
    return deck, *bridges.lay_deck(pts, deck, dem, _area())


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
    cut = bridges._cut(pts, deck["a"], deck["b"])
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
    assert not b[row - 4:row + 5, 160:240].any() and b[row, 50] and b[row, 350]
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
    assert np.abs(moved[:, 0] - row).max() <= 6 and moved[:, 1].min() >= 140   # beside the deck only
    assert after[row - 3, 155] < 80.0 and after[row - 3, 100] == dem[row - 3, 100]
    assert np.allclose(read_asc(str(asc)), after, atol=0.01)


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
