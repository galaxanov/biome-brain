"""bridge_models.py: Bixby Creek Bridge's own model in place of the stock deck."""

import json
import math
import os
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, MultiLineString       # noqa: E402

from biome_brain import bridge_models as bm, bridges              # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

SITE = bm.BIXBY
E0, N0, SIZE = 598200.0, 4025400.0, 600
CFG = bridges.settings({"bridges": {"enabled": True}})
REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _area(e0=E0, n0=N0, epsg=26910):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(epsg),
                       transform=Affine(1.0, 0, e0, 0, -1.0, n0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _dem():
    """The road's plane with a canyon 60 m deep under the bridge."""
    r, c = np.indices((SIZE, SIZE))
    e, n = E0 + c + .5, N0 + SIZE - r - .5
    b = math.radians(SITE["bearing"])
    o = SITE["origin"]
    s = (e - o[0]) * math.sin(b) + (n - o[1]) * math.cos(b)
    g = bm.height(SITE, s)
    return np.where((s > -105) & (s < 85), g - 60, g).astype("float32")


def _roads(flip=False):
    """Highway 1 as mapped: its bridge way a few metres beside the real deck,
    a MultiLineString as Geofabrik has it."""
    a, b = bm.axis(SITE, [SITE["s0"], SITE["s1"]]) + (6.0, 3.0)
    way = [tuple(a), (598510.0, 4025700.0), tuple(b)]
    geoms = [LineString([(598530.0, 4025450.0), tuple(a)]),
             MultiLineString([way[::-1] if flip else way]),
             LineString([tuple(b), (598300.0, 4025900.0)])]
    return gpd.GeoDataFrame({"highway": ["primary"] * 3, "bridge": ["F", "T", "F"]},
                            geometry=geoms, crs="EPSG:26910")


@pytest.fixture
def imported(monkeypatch):
    monkeypatch.setattr(bm, "ready", lambda site, addon=None: True)


def test_the_line_is_straight_over_the_arch_and_bends_to_the_sea():
    a, b = SITE["cuts"]
    p = bm.axis(SITE, [a + 3, (a + b) / 2, b - 3])
    u, v = p[1] - p[0], p[2] - p[0]
    assert abs(u[0] * v[1] - u[1] * v[0]) < 1e-3
    s = np.linspace(SITE["s0"], SITE["s1"], 2000)
    q = bm.axis(SITE, s)
    assert np.hypot(*np.diff(q, axis=0).T).sum() == pytest.approx(713.9 * .3048, abs=.1)
    r = math.radians(SITE["bearing"])
    west = (q - np.array(SITE["origin"])) @ np.array([-math.cos(r), math.sin(r)])
    assert west[0] > 8 and west[-1] > 15 and west.min() > -1e-6


def test_the_sections_follow_each_other_and_are_turned_alike():
    sec = bm.sections(SITE)
    assert [q["a"] for q in sec[1:]] == [q["b"] for q in sec[:-1]]
    assert (sec[0]["a"], sec[-1]["b"]) == (SITE["s0"], SITE["s1"])
    rows = bm.rows(SITE, _area())
    assert len({r["yaw"] for r in rows}) == 1
    # the piece's +X (bearing yaw + 90) runs along the arch, going north
    assert (rows[0]["yaw"] + 90) % 360 == pytest.approx(SITE["bearing"] % 360)
    assert all(r["y"] == pytest.approx(bm.height(SITE, q["s"])) for r, q in zip(rows, sec))


def test_no_model_before_workbench_has_made_it(tmp_path):
    site = {**SITE, "prefabs": ("{B1B5B7A1C0DE0011}P/A.et",)}
    assert not bm.ready(site, str(tmp_path))
    (tmp_path / "P").mkdir()
    (tmp_path / "P" / "A.et").write_text('Object "P/A.xob"')
    (tmp_path / "P" / "A.xob").write_text("x")
    assert not bm.ready(site, str(tmp_path))                   # named without its GUID
    (tmp_path / "P" / "A.et").write_text('Object "{0123456789ABCDEF}P/A.xob"')
    assert bm.ready(site, str(tmp_path))
    (tmp_path / "P" / "A.xob").unlink()
    assert not bm.ready(site, str(tmp_path))


def test_waiting_for_the_model_the_stock_deck_stays(monkeypatch):
    monkeypatch.setattr(bm, "ready", lambda site, addon=None: False)
    area, roads = _area(), _roads()
    assert bm.fit_roads(roads, area, CFG) is roads
    plan = bridges.Planner(CFG, _dem(), area)
    plan.plan(bridges.road_lines(roads, area))
    assert {r["kind"] for r in plan.rows} == {"deck", "pillar"}
    assert plan.report()["models_not_imported"] == ["bixby"]


@pytest.mark.parametrize("flip", [False, True])
def test_the_model_replaces_the_stock_deck_and_the_road_meets_it(imported, flip):
    area = _area()
    roads = bm.fit_roads(_roads(flip), area, CFG)
    plan = bridges.Planner(CFG, _dem(), area)
    runs = plan.plan(bridges.road_lines(roads, area))
    assert [r["prefab"] for r in plan.rows] == list(SITE["prefabs"])
    assert plan.pillars == 0
    (deck, is_deck), = runs[1]
    assert is_deck
    ends = {"s0": deck[-1 if flip else 0], "s1": deck[0 if flip else -1]}
    for (key, p), road, k in zip(ends.items(), (runs[0][0][0], runs[2][0][0]), (-1, 0)):
        e, n = bm.axis(SITE, SITE[key])[0] - (E0, N0)
        assert (p["x"], p["z"]) == pytest.approx((e, n), abs=.01)
        assert p["y"] == pytest.approx(float(bm.height(SITE, SITE[key])), abs=.01)
        assert (road[k]["x"], road[k]["z"]) == pytest.approx((e, n), abs=.01)   # no gap
    # far from the bridge the road has not moved
    assert (runs[0][0][0][0]["x"], runs[0][0][0][0]["z"]) == pytest.approx((330.0, 50.0), abs=.01)
    assert plan.bridges[0]["model"] == "bixby"
    text = bridges.csv_text(plan.rows)
    assert len(text.splitlines()) == 3 and all(" 0 0.0000 1" in q for q in text.splitlines())


def test_only_this_bridge_and_only_when_it_is_on(imported):
    area, roads = _area(), _roads()
    assert bm.match(CFG, area, roads.geometry.iloc[1].geoms[0].coords)["key"] == "bixby"
    assert bm.match(CFG, area, roads.geometry.iloc[0].coords) is None
    for models in (False, {"bixby": False}):
        cfg = bridges.settings({"bridges": {"enabled": True, "models": models}})
        assert bm.active(cfg, area) == []
    assert bm.active(CFG, _area(e0=E0 + 250)) == []             # cut by the map's edge
    assert bm.active(CFG, _area(epsg=26911)) == []
    assert bm.active(bridges.settings({}), area) == []


def test_every_foundation_is_in_the_ground():
    with open(os.path.join(REPO, "assets", "bixby", "site.json")) as f:
        ground = json.load(f)
    for name, g in ground.items():
        if name.startswith("SB"):
            continue                                            # stands on the arch
        for foot in (g[k] for k in ("all", "west", "east") if k in g):
            assert foot["foot"] <= foot["low"] - 1.0 and foot["foot"] < g["road"] - 5
        assert SITE["s0"] < g["s"] < SITE["s1"]


def test_the_prefabs_and_materials_are_the_ones_the_model_names():
    with open(os.path.join(REPO, "assets", "bixby", "build_bixby.py"), encoding="utf-8") as f:
        mats = re.findall(r'\("(BB_Bixby_\w+)", "([0-9A-F]{16})"\)', f.read())
    assert len(mats) == 6
    for name, guid in mats:
        path = f"Assets/Structures/BiomeBrain/BixbyBridge_01/Data/{name}.emat"
        with open(os.path.join(bm.ADDON, path + ".meta")) as f:
            assert f'Name "{{{guid}}}{path}"' in f.read()
        assert os.path.exists(os.path.join(bm.ADDON, path))
    last = None
    for sec in bm.sections(SITE):
        guid, path = sec["prefab"][1:17], sec["prefab"][18:]
        with open(os.path.join(bm.ADDON, path + ".meta")) as f:
            assert f'Name "{{{guid}}}{path}"' in f.read()
        with open(os.path.join(bm.ADDON, path)) as f:
            text = f.read()
        v = [float(q) for q in re.search(r"Points \{([^}]+)\}", text).group(1).split()]
        pts = np.array(v).reshape(-1, 3)
        # AI road: each section's begins where the one before ends
        b = math.radians(SITE["bearing"])
        e = sec["e"] + pts[:, 0] * math.sin(b) - pts[:, 2] * math.cos(b)
        n = sec["n"] + pts[:, 0] * math.cos(b) + pts[:, 2] * math.sin(b)
        world = np.c_[e, n, sec["y"] + pts[:, 1]]
        if last is not None:
            assert world[0] == pytest.approx(last, abs=.005)
        last = world[-1]


@pytest.mark.parametrize("on", [True, False])
def test_load_roads_lays_the_bridge_on_the_models_line(tmp_path, imported, on, monkeypatch):
    """The way a build takes: a road file through load_roads, then the planner."""
    from types import SimpleNamespace
    from biome_brain import bridges, roads
    monkeypatch.setattr(bridges, "load_water", lambda *a, **k: None)     # no Overpass in a test
    p = tmp_path / "roads.gpkg"
    _roads().rename(columns={"highway": "fclass"}).to_file(p, driver="GPKG")
    prof = SimpleNamespace(sources={"roads": {"source": "file", "file": {"path": str(p)}}},
                           output={"bridges": {"enabled": True, "models": on}})
    g = roads.load_roads(prof, _area())
    way = g[g["bridge"] == "T"].geometry.iloc[0]
    if on:
        assert way.length == pytest.approx(SITE["s1"] - SITE["s0"], abs=.2)
    else:
        assert way.length != pytest.approx(SITE["s1"] - SITE["s0"], abs=.2)


def test_a_road_ends_at_the_decks_height():
    plan = SimpleDecks([{"x": 0.0, "z": 0.0, "y": 10.0}, {"x": 0.0, "z": 50.0, "y": 11.0}])
    pts = [{"x": 0.0, "z": 50.0 + d, "y": 11.2} for d in (0.0, 7.5, 15.0, 30.0)]
    assert [q["y"] for q in bridges.Planner.meet(plan, pts)] == pytest.approx([11, 11.1, 11.2, 11.2])
    far = [{"x": 90.0, "z": d, "y": 3.0} for d in (0.0, 9.0)]
    assert bridges.Planner.meet(plan, far) == far


class SimpleDecks:
    def __init__(self, line):
        self.decks = [{"line": line}]
