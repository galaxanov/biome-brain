"""The open-sea swell: the direction a map gets, the manifest's "ocean" entry,
the measurement of a running sea, and the files Workbench loads."""

import json
import math
import os
import re
import shutil
import subprocess

import numpy as np
import pytest

from biome_brain import manifest, ocean
from biome_brain.profile import ProfileError, load_profile

ROOT = os.path.join(os.path.dirname(__file__), "..")
ADDON = os.path.join(ROOT, "enfusion", "addon", "Terrains", "BiomeBrain")
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain")
TOOLS = os.path.join(ROOT, "enfusion", "tools")


def _read(*p):
    with open(os.path.join(*p), encoding="utf-8-sig") as f:
        return f.read()


def _keys(text):
    return dict(m.groups() for m in re.finditer(r"^ (\w+) (.+?)\s*$", text, re.M))


def test_wind_angle_conventions():
    # a west swell runs east: compass 90, or 0 from +X toward +Z
    assert ocean.wind_angle(270, "compass_from") == 270
    assert ocean.wind_angle(270, "compass_to") == 90
    assert ocean.wind_angle(270, "math_to") == 0
    assert ocean.wind_angle(270, "math_from") == 180
    # a northwest swell leaves only the sign open
    assert {ocean.wind_angle(315, c) for c in ("compass_from", "math_to")} == {315}
    assert {ocean.wind_angle(315, c) for c in ("compass_to", "math_from")} == {135}
    assert ocean.wind_angle(359.99, "compass_from") == 0
    assert ocean.wind_angle(270.01) == 0                     # rounds into 0..360


def test_the_measured_convention():
    # measured in the game: angle 90 ran north, 315 ran south-east
    assert ocean.ANGLE_CONVENTION == "math_to"
    assert ocean.wind_angle(180) == 90                       # a south swell runs north
    assert ocean.wind_angle(315) == 315                      # Point Sur, Big Sur
    assert ocean.wind_angle(251) == 19                       # the Point Sur window's own coast


def test_sea_bearing_is_the_side_the_sea_is_on():
    o = np.zeros((60, 60), bool)
    o[:, :20] = True
    assert ocean.sea_bearing(o) == 270
    assert ocean.sea_bearing(o[:, ::-1]) == 90
    assert ocean.sea_bearing(o.T) == 0                       # row 0 is the north edge
    r, c = np.mgrid[:60, :60]
    assert ocean.sea_bearing(r + c < 50) == pytest.approx(315, abs=1)
    island = np.hypot(r - 30, c - 30) > 15
    assert ocean.sea_bearing(island) is None                 # sea all round
    assert ocean.sea_bearing(np.zeros((5, 5), bool)) is None


def test_ocean_block_profile_key_wins_over_the_coast():
    o = np.zeros((40, 40), bool)
    o[:, :10] = True
    assert ocean.ocean_block({}, o)["ocean"] == {
        "swell_from_deg": 270, "swell_source": "coast", "wind_angle": ocean.wind_angle(270)}
    b = ocean.ocean_block({"swell_from_deg": 315}, o)["ocean"]
    assert (b["swell_from_deg"], b["swell_source"], b["wind_angle"]) == (315, "profile", 315)
    assert ocean.ocean_block({"swell_from_deg": 315}, ~np.ones((4, 4), bool)) == {}
    assert ocean.ocean_block({}, None) == {}


@pytest.mark.parametrize("bad", ["west", -5, 400, True, float("nan")])
def test_bad_swell_stops_the_profile_load(tmp_path, bad):
    with pytest.raises(ValueError, match="swell_from_deg"):
        ocean.swell_setting({"swell_from_deg": bad})
    if bad == 400:
        src = _read(ROOT, "profiles", "ca-central-coast.yaml")
        p = tmp_path / "p.yaml"
        p.write_text(src.replace("\noutput:\n", "\noutput:\n  swell_from_deg: 400\n"), encoding="utf-8")
        with pytest.raises(ProfileError, match="swell_from_deg"):
            load_profile(str(p))


def test_manifest_holds_the_swell(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from affine import Affine
    from biome_brain.area import TerrainArea
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610), transform=Affine(2, 0, 601000, 0, -2, 4018348),
                       cell_m=2.0, rows=20, cols=20, nodata=-999999.0)
    dem = np.full((20, 20), 10, "float32")
    dem[:, :5] = -3
    reg = {"dem": dem, "ocean": dem < 0, "land": dem >= 0}

    class Prof:
        name = "p"; raw = {}; output = {"swell_from_deg": 300}
    m = manifest.write_manifest(str(tmp_path), {}, Prof, area, reg)
    assert m["ocean"]["wind_angle"] == ocean.wind_angle(300)
    assert json.load(open(tmp_path / "manifest.json"))["ocean"] == m["ocean"]
    reg["ocean"] = dem > 99
    assert "ocean" not in manifest.write_manifest(str(tmp_path), {}, Prof, area, reg)


def test_coast_profiles_name_the_northwest_swell():
    for name in ("point-sur-20k", "big-sur"):
        assert load_profile(os.path.join(ROOT, "profiles", name + ".yaml")).output["swell_from_deg"] == 315


# --------------------------------------------------------------------------- #
def _sea(to_deg, backward, frames=40, n=32, step=16.0, seed=1):
    """A sea running to a compass bearing, with `backward` times the energy
    running the other way (what OceanPerpWaves does)."""
    rng = np.random.default_rng(seed)
    t = np.cumsum(rng.uniform(0.25, 0.5, frames))
    z, x = np.mgrid[:n, :n] * step
    h = np.zeros((frames, n, n))
    d = np.array([math.sin(math.radians(to_deg)), math.cos(math.radians(to_deg))])
    for i in range(-8, 9):
        for j in range(-8, 9):
            k = np.array([i, j]) * 2 * np.pi / (n * step)
            K = np.hypot(*k)
            if K == 0:
                continue
            c = float(k @ d) / K
            e = abs(c) ** 6.4 * math.exp(-1 / (K * 17) ** 2) / K ** 4 * (1 if c > 0 else backward)
            w = math.sqrt(9.81 * K)
            h += math.sqrt(e) * np.cos(k[0] * x + k[1] * z - w * t[:, None, None] + rng.uniform(0, 6.28))
    return h / h.std() * 0.5, t


@pytest.mark.parametrize("to", [0, 45, 90, 135, 250])
def test_measure_direction_finds_where_a_sea_runs(to):
    h, t = _sea(to, 0.05)
    r = ocean.measure_direction(h, t, 16)
    assert abs((r["travels_to_deg"] - to + 180) % 360 - 180) < 12
    assert r["forward_share"] > 0.85 and r["fit"] > 0.9
    assert r["time_factor"] == pytest.approx(1, abs=0.05)


def test_measure_direction_tells_a_standing_sea_and_a_stopped_one():
    h, t = _sea(90, 0.661)
    r = ocean.measure_direction(h, t, 16)
    assert 0.5 <= r["forward_share"] < 0.75                  # the old setting: 40% ran backwards
    assert ocean.measure_direction(np.repeat(h[:1], 10, 0), t[:10], 16)["frozen"]


def test_two_measurements_settle_the_convention():
    for c in ocean.CONVENTIONS:
        fits = set(ocean.CONVENTIONS)
        for angle in (0, 90):
            frm = next(b for b in range(0, 360, 90) if ocean.wind_angle(b, c) == angle)
            fits &= set(ocean.conventions_for(angle, frm))
        assert fits == {c}


# --------------------------------------------------------------------------- #
def test_swell_file_runs_one_way_and_keeps_windy2s_shape():
    k = _keys(_read(ADDON, "BB_OceanSimSwell_01.emat"))
    assert float(k["OceanPerpWaves"]) <= 0.1                 # share running against the wind
    assert float(k["OceanWindAngle"]) == ocean.wind_angle(315)
    assert float(k["OceanChoppyParam"]) == -0.017            # as stock: negative = sharper crests


def test_world_gets_a_shore_simulation_and_a_shore_map():
    c = _read(PLUGIN, "BB_Features.c")
    env = c[c.index("void ApplyEnvironment("):c.index("//! First entity whose class name is cls")]
    at = env.index('SetIfEmpty(world, "ShoreSimulation", "{FF44213235FE9E4C}')
    assert at < env.index("if (fresh)")                      # old worlds get their breakers too
    api = _read(PLUGIN, "BB_NetApi.c")
    assert "api.BuildShoreMap();" in api and "class BB_OceanProbe : NetApiHandler" in api
    ps = _read(TOOLS, "Build-EnfusionMap.ps1")
    # after the last settle and save: the shore map is made from the saved world
    assert ps.rindex("\nSettle-Objects") < ps.index("Call BB_BuildShoreMap")


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_build_script_writes_the_maps_angle(tmp_path):
    ps = _read(TOOLS, "Build-EnfusionMap.ps1")
    assert ". (Join-Path $tools 'OceanAngle.ps1')" in ps
    fn = re.search(r"^function Set-OceanWindAngle.*?^}", ps, re.S | re.M).group(0)
    emat = tmp_path / "s.emat"
    shutil.copy(os.path.join(ADDON, "BB_OceanSimSwell_01.emat"), emat)
    before = emat.read_bytes()

    def run(man):
        (tmp_path / "m.json").write_text(json.dumps(man), encoding="utf-8")
        (tmp_path / "t.ps1").write_text(f". '{os.path.join(TOOLS, 'OceanAngle.ps1')}'\n{fn}\n"
                                        f"Set-OceanWindAngle '{emat}' '{tmp_path / 'm.json'}'\n", encoding="utf-8")
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "t.ps1")],
                              capture_output=True, text=True, check=True).stdout
    assert run({"profile": "old bundle"}).strip() == ""
    assert emat.read_bytes() == before
    # an old bundle of a map with sea: kept as shipped, with a warning
    assert "WARNING" in run({"elevation": {"ocean_cells": 5}})
    assert emat.read_bytes() == before
    # the angle comes from swell_from_deg under today's convention: a stored
    # wind_angle from another convention does not win
    want = f"{ocean.wind_angle(247.5):g}"
    assert f"OceanWindAngle {want}" in run({"ocean": {"swell_from_deg": 247.5, "swell_source": "coast", "wind_angle": 1.5}})
    assert emat.read_bytes() == re.sub(rb"(OceanWindAngle )\S+", b"\\g<1>" + want.encode(), before)


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_powershell_and_python_count_the_angle_alike(tmp_path):
    ps = _read(TOOLS, "OceanAngle.ps1")
    assert re.search(r"^\$BBOceanAngleConvention = '(\w+)'", ps, re.M).group(1) == ocean.ANGLE_CONVENTION
    lines = [f"Get-BBOceanWindAngle {b} '{c}'" for c in ocean.CONVENTIONS for b in (0, 32.5, 251, 315)]
    (tmp_path / "t.ps1").write_text(f". '{os.path.join(TOOLS, 'OceanAngle.ps1')}'\n" + "\n".join(lines) + "\n", encoding="utf-8")
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "t.ps1")],
                         capture_output=True, text=True, check=True).stdout.split()
    assert [float(v) for v in out] == [ocean.wind_angle(b, c) for c in ocean.CONVENTIONS for b in (0, 32.5, 251, 315)]


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_measure_script_reads_the_probes_reply(tmp_path):
    """The whole script with a stand-in for Workbench."""
    h, t = _sea(135, 0.05, frames=12)
    shutil.copy(os.path.join(TOOLS, "Measure-OceanDirection.ps1"), tmp_path)
    replies = []
    for f, s in zip(h, t):
        rows = "".join(" ".join(str(round(v * 1000)) for v in r) + " \n" for r in f)
        replies.append(json.dumps({"Result": f"{int(s * 1000)} {s * 1000:.3f}\n" + rows}))
    for i, r in enumerate(replies):
        (tmp_path / f"r{i}.json").write_text(r, encoding="utf-8")
    (tmp_path / "Invoke-Workbench.ps1").write_text(
        "$n = [int](Get-Content \"$PSScriptRoot/n.txt\" -ErrorAction SilentlyContinue); Set-Content \"$PSScriptRoot/n.txt\" ($n + 1)\n"
        "[pscustomobject]@{ ErrorCode = 'Ok'; Response = [IO.File]::ReadAllText(\"$PSScriptRoot/r$n.json\") }\n", encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "Measure-OceanDirection.ps1"),
                    "-Frames", "12", "-IntervalMs", "0", "-Angle", "315", "-Out", str(tmp_path / "o.json"), "-Python", "where.exe"],
                   capture_output=True, text=True)
    d = json.load(open(tmp_path / "o.json"))
    assert d["clock"] == "world" and d["step"] == 16 and np.shape(d["heights"]) == (12, 32, 32)
    r = ocean.measure_direction(d["heights"], d["times"], d["step"])
    assert abs(r["travels_to_deg"] - 135) < 12
    assert "compass_from" in ocean.conventions_for(315, r["comes_from_deg"])
