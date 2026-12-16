"""The one seating rule (grounding.py, BB_Seat.c): no object hangs in the air,
none is buried for it, and the plugin does what the Python does."""
import os
import re
import shutil
import subprocess

import numpy as np
import pytest

from biome_brain import grounding as G
from biome_brain.model_feet import FEET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain")


def _read(name):
    with open(os.path.join(PLUGIN, name), encoding="utf-8") as f:
        return f.read()


def _res(part):
    return next(r for r in FEET if part in r)


def _plane(deg, toward=0.0, at=100.0):
    """Ground that rises `deg` degrees toward a compass bearing."""
    g, t = np.tan(np.radians(deg)), np.radians(toward)
    return lambda x, z: at + g * (np.asarray(x) * np.sin(t) + np.asarray(z) * np.cos(t))


def _seat(part, ground, yaw=0.0, scale=1.0, **kw):
    kind, h, span, feet, doors = G.model(_res(part))
    return G.seat(kind, h, span, feet, doors, ground, [0.0], [0.0], [yaw], [scale], **kw)


# one of every kind the maps place
EVERY = ["House_Village_E_1I01.et", "Shed_01", "PoleFence_01_6m_A", "WoodenFence_03_8m", "StoneWall_02_4m",
         "CrashBarrier_E_01_12m", "PowerLine_01_pole", "t_pinus_sylvestris", "b_salix_cinerea_0.et",
         "b_corylus_avellana_1.et", "T_trunk_debris_01", "t_picea_abies_stump_01", "PicnicTable_01",
         "Granite_Boulder_01"]


@pytest.mark.parametrize("part", EVERY)
@pytest.mark.parametrize("yaw", [0, 70, 200])
def test_nothing_hangs_on_a_slope_of_25_degrees(part, yaw):
    s = _seat(part, _plane(25, 40), yaw)
    assert s.gap[0] <= G.TOLERANCE_M, part


@pytest.mark.parametrize("part", EVERY)
def test_flat_ground_leaves_everything_upright_on_its_pivot(part):
    s = _seat(part, _plane(0))
    assert (s.up == 0).all()
    assert 99.5 <= s.y[0] <= 100.0 and s.gap[0] <= 1e-6


def test_pieces_meet_end_to_end_on_a_slope():
    kind, h, span, feet, _d = G.model(_res("PoleFence_01_6m_A"))
    ground = _plane(20, 90)
    s = _seat("PoleFence_01_6m_A", ground, 0.0)           # runs along +X, up the slope
    r, u, f = G._axes(np.array([0.0]), s.up)
    end = np.array([0, s.y[0], 0]) + 6.0 * r[0]
    assert abs(end[1] - ground(end[0], end[2])) < 0.02 and abs(s.y[0] - 100) < 0.02
    assert s.up[0, 0] == pytest.approx(np.tan(np.radians(20)))


def test_the_yaw_survives_a_lean():
    yaw = np.array([10.0, 130.0, 275.0])
    r, u, f = G._axes(yaw, np.array([[0.4, -0.3], [-0.2, 0.5], [0.3, 0.3]]))
    assert np.degrees(np.arctan2(f[:, 0], f[:, 2])) % 360 == pytest.approx(yaw)
    m = np.stack([r, u, f], 1)
    assert np.einsum("nij,nkj->nik", m, m) == pytest.approx(np.tile(np.eye(3), (3, 1, 1)), abs=1e-12)


def test_a_house_stands_level_with_the_high_side_and_keeps_a_door():
    part = "House_Village_E_1I01.et"
    *_x, doors = G.model(_res(part))
    for yaw in range(0, 360, 45):
        s = _seat(part, _plane(8), yaw)
        assert s.gap[0] < 0 and s.bury[0] <= G.BURY_MOST_M + 0.05
        assert G.doors_open(doors, _plane(8), 0, 0, yaw, 1, s.y)[0] >= 1


def test_a_house_turns_its_door_to_the_side_one_can_walk_in():
    import types
    from biome_brain import objects
    res = _res("Cottage_E_01")                            # one outside door
    area = types.SimpleNamespace(bounds=(0.0, 0.0, 200.0, 200.0), cell_m=2.0)
    n = np.arange(100)[::-1, None] * 2.0
    best = []
    for bearing in range(0, 360, 30):
        reg = {"dem": 100 + np.tan(np.radians(17)) * np.repeat(n, 100, 1)}
        area.transform = __import__("rasterio").transform.from_origin(0, 200, 2, 2)
        c = {"axis": "x", "ox": 0.0, "oz": 0.0, "yaw_offset": 0.0, "prefab": res, "scale": 1.0,
             "long": 12.0, "short": 8.0, "nested": 0, "house": True}
        got = []
        for h in (0, 1 << 16):
            fp = {"hash": h, "bearing": bearing, "e": 100.0, "n": 100.0, "area_m2": 96.0, "bucket": "small",
                  "long_m": 12.0, "short_m": 8.0, "poly": None}
            plain = objects._building_row_at(fp, c, area, reg, 180.0 if h else 0.0)
            row = objects._building_row(fp, c, area, reg)
            g = reg["ground"]
            got.append(G.door_side(res, row["x"], row["z"], row["yaw"], 1, g))
            best.append((G.door_side(res, plain["x"], plain["z"], plain["yaw"], 1, g)[0], got[-1][0]))
        assert got[0][0] == got[1][0]                       # whichever way the hash says
    assert sum(b for _a, b in best) > sum(a for a, _b in best)


def test_a_row_with_its_own_sink_goes_at_least_that_deep():
    s = _seat("Granite_Boulder_01", _plane(0), sink=np.array([0.4]))
    assert s.y[0] == pytest.approx(99.6)


def test_a_hand_placed_house_is_never_lifted():
    assert _seat("Shed_01", _plane(15), hand=True).y[0] <= 100.0


def test_the_bundle_ground_is_the_terrains_vertices():
    import types
    dem = np.arange(25.0).reshape(5, 5)
    g = G.sampler(dem, types.SimpleNamespace(cell_m=2.0))
    assert g([0, 2, 1], [0, 0, 2]) == pytest.approx([20, 21, 15.5])
    assert g([-9, 99], [-9, 99]) == pytest.approx([20, 4])            # beyond the map: its edge


def test_a_terrain_cell_is_two_triangles():
    """The split runs from the south-east to the north-west vertex, as measured
    in a built world; every offline step reads the ground that way."""
    import types
    from biome_brain import handplaced, outcrops
    dem = np.zeros((3, 3), "float32")
    dem[2, 0] = 4.0                                    # the south-west vertex alone is high
    area = types.SimpleNamespace(cell_m=2.0, rows=3, cols=3, bounds=(0.0, 0.0, 6.0, 6.0))
    at = [(0.0, 0.0, 4.0), (0.5, 0.5, 2.0), (1.0, 1.0, 0.0), (1.5, 1.5, 0.0), (1.0, 0.0, 2.0)]
    for x, z, want in at:                              # (bilinear: 1.0 in the middle)
        assert G.sampler(dem, area)(np.array([x]), np.array([z]))[0] == pytest.approx(want)
        assert handplaced.ground_at(dem, area, x, z) == pytest.approx(want)
        assert outcrops._height(dem, area, x, z) == pytest.approx(want)


def test_a_lone_tree_keeps_the_yaw_of_its_row():
    c = _read("BB_Features.c")
    assert "RandomFloat(0, 360)" not in c              # the check would measure another tree


# --------------------------------------------------------------------------- #
def test_the_plugins_table_is_the_python_one():
    assert _read("BB_ModelFeet.c") == G.plugin_table()


def test_every_model_the_exporter_names_has_feet():
    from biome_brain import canyonplants, stockmodels
    names = list(stockmodels.all_resources()) + list(canyonplants.PREFABS.values())
    from biome_brain import outcrops
    names += [v[0] for v in outcrops.OUTCROP_MODELS.values()]
    names += re.findall(r"\{[0-9A-F]{16}\}Prefabs/(?:Vegetation|Rocks)[^\"]+\.et",
                        _read("BB_Features.c").split("DefaultObjectPrefab(string")[1].split("\n\t}\n")[0])
    missing = [n for n in names if G.model(n) is None and "/WEGenerators/" not in n]
    assert not missing, "run scripts/measure_feet.py: " + ", ".join(missing[:5])


def test_the_plugin_seats_at_import_settles_and_checks_with_the_rule():
    c = _read("BB_Features.c")
    imp = c[c.index("protected int ImportCsv("):]
    settle = c[c.index("int SettleObjects("):c.index("int SettleBridges(")]
    assert "Seat().Place(" in imp and "Held(objName)" in imp
    assert "seat.Place(" in settle and "Held(name)" in settle
    ps = open(os.path.join(ROOT, "enfusion", "tools", "Build-EnfusionMap.ps1"), encoding="utf-8").read()
    last = ps.rindex("\nSettle-Objects")
    assert ps.rindex("Call BB_OpenWorld") < last < ps.index("Call BB_GroundCheck")
    assert "'^FLOATING'" in ps and 'string.Format("FLOATING:' in c


_SHIM = r"""
using System; using System.Collections.Generic;
public struct V { double a, b, c; public V(double x, double y, double z) { a = x; b = y; c = z; }
  public double this[int i] { get { return i == 0 ? a : i == 1 ? b : c; } } }
public static class M { public const double DEG2RAD = Math.PI / 180;
  public static double Sin(double v) { return Math.Sin(v); } public static double Cos(double v) { return Math.Cos(v); }
  public static double Tan(double v) { return Math.Tan(v); } public static double Sqrt(double v) { return Math.Sqrt(v); }
  public static double Max(double u, double v) { return Math.Max(u, v); } public static double Min(double u, double v) { return Math.Min(u, v); }
  public static double AbsFloat(double v) { return Math.Abs(v); } }
public class L { List<double> v = new List<double>(); public int Count() { return v.Count; }
  public void Insert(double x) { v.Add(x); } public double this[int i] { get { return v[i]; } } }
public class BB_SeatModel { public string m_sKind; public double m_fHeight, m_fFrom, m_fTo, m_fRise; public L m_aFeet = new L(), m_aDoors = new L(); }
public class BB_Seat {
  double Ground(double x, double z) { return 50 + 0.3 * x - 0.2 * z + 3 * Math.Sin(x / 5) + 2 * Math.Cos(z / 4); }
  // MATH
  public static string Run(string[] rows) {
    var ci = System.Globalization.CultureInfo.InvariantCulture; var o = new System.Text.StringBuilder(); var s = new BB_Seat();
    foreach (string row in rows) {
      string[] w = row.Split('|'); string[] t = w[0].Split(' '), q = w[1].Split(' ');
      var m = new BB_SeatModel { m_sKind = t[0], m_fHeight = double.Parse(t[1], ci), m_fFrom = double.Parse(t[2], ci), m_fTo = double.Parse(t[3], ci) };
      int f = 4; if (t[0] == "fence") { m.m_fRise = double.Parse(t[4], ci); f = 5; }
      int d = f + 1 + 3 * int.Parse(t[f]);
      for (int i = f + 1; i < t.Length; i++) { if (i < d) m.m_aFeet.Insert(double.Parse(t[i], ci)); else m.m_aDoors.Insert(double.Parse(t[i], ci)); }
      double x = double.Parse(q[0], ci), z = double.Parse(q[1], ci), k = double.Parse(q[3], ci);
      s.Place(m, x, z, double.Parse(q[2], ci), k, q[4] == "1", double.Parse(q[5], ci)); s.Measure(m, x, z, k);
      o.AppendFormat(ci, "{0} {1} {2} {3} {4}\n", s.m_fY, s.m_vUp[0], s.m_vUp[1], s.m_vUp[2], s.m_fGap);
    } return o.ToString(); } }
"""


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell (C#)")
def test_the_plugins_rule_gives_the_same_numbers(tmp_path):
    """The script's own lines between the <math> marks, run as C#, against the
    Python, for every model of the table."""
    math = _read("BB_Seat.c").split("// <math>")[1].split("// </math>")[0]
    math = re.sub(r"\bfloat\b", "double", math).replace("notnull ", "").replace("static const", "const")
    math = re.sub(r"\bVector\(", "new V(", math)
    math = re.sub(r"\bvector\b", "V", math).replace("Math.", "M.")
    math = re.sub(r"(?m)^\t(void|double|bool|V) ", r"\tpublic \1 ", math)
    rng = np.random.default_rng(3)
    table = dict(re.findall(r't\.Set\("(\w+)", "([^"]+)"\)', _read("BB_ModelFeet.c")))
    ask, want = [], []

    def ground(x, z):
        return 50 + 0.3 * x - 0.2 * z + 3 * np.sin(x / 5) + 2 * np.cos(z / 4)
    for guid, (kind, h, span, feet, doors) in G.feet_table().items():
        x, z, yaw, k = rng.uniform(-40, 40), rng.uniform(-40, 40), rng.uniform(0, 360), rng.uniform(0.6, 1.4)
        hand, sink = int(rng.random() < 0.3), 0.3 if kind in ("rock", "bush") else 0.0
        ask.append(f"{table[guid]}|{x!r} {z!r} {yaw!r} {k!r} {hand} {sink}".replace("np.float64(", "").replace(")", ""))
        s = G.seat(kind, h, span, feet, doors, ground, [x], [z], [yaw], [k], hand=bool(hand), sink=sink)
        want.append([s.y[0], *G._axes(np.array([yaw]), s.up)[1][0], s.gap[0]])
    (tmp_path / "s.cs").write_text(_SHIM.replace("// MATH", math), encoding="utf-8")
    (tmp_path / "rows.txt").write_text("\n".join(ask), encoding="ascii")
    (tmp_path / "r.ps1").write_text(
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText(\"$PSScriptRoot\\s.cs\"))\n"
        "[Console]::Out.Write([BB_Seat]::Run([IO.File]::ReadAllLines(\"$PSScriptRoot\\rows.txt\")))\n")
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "r.ps1")],
                       capture_output=True, text=True, timeout=180)
    assert p.returncode == 0 and p.stdout, p.stderr[:2000]
    got = np.array([[float(v) for v in line.split()] for line in p.stdout.split("\n") if line.strip()])
    assert got.shape == (len(want), 5)
    assert np.abs(got - np.array(want)).max() < 1e-6


def test_nothing_grows_in_a_house(tmp_path):
    """Rows within a metre of a building's model go, also where the model
    stands beside or beyond the mapped outline; the rest stays as written."""
    odir = tmp_path / "objects"
    odir.mkdir()
    from biome_brain.model_feet import FEET
    house = next(r for r in FEET if "House_Village_E_1I01.et" in r)
    feet = G.model(house)[3]
    wide = float(feet[:, 0].max())
    (odir / "buildings.csv").write_text(f'"{house}" 100 5 200 90 0 0 1\n')
    row = '"{86909381FEDC8B93}Prefabs/Vegetation/Tree/Debris/T_trunk_debris_02.et" %g 5 %g 0 0 0 1 -0.05\n'
    # yaw 90: the model's +X points south
    near, far = row % (100, 200 - wide - 0.5), row % (100, 200 - wide - 1.6)
    (odir / "canyon.csv").write_text("# head\n" + row % (100, 200) + near + far)
    mound = '"PLACEHOLDER_BRUSH_MOUND" 100 5 %g 0 0 0 1 -0.5\n'
    (odir / "scrub.csv").write_text(mound % (200 - wide - 2) + mound % (200 - wide - 6))
    assert G.clear_buildings(str(tmp_path), log=lambda *_: None) == {"scrub": 1, "canyon": 2}
    assert (odir / "canyon.csv").read_text() == "# head\n" + far
    assert G.clear_buildings(str(tmp_path), log=lambda *_: None) == {}


def test_the_plugin_reads_the_edge_of_the_map_beyond_it():
    c = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain", "BB_Seat.c"), encoding="utf-8").read()
    assert "Math.Clamp(x, 0.05, m_fMapSize - 0.05)" in c
