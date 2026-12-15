"""Update-Atmosphere.ps1: new weather and ocean files for a world that is
already built, by editing a few keys in its closed .layer text. Run in Windows
PowerShell; skipped where there is none."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

import pytest

from biome_brain import manifest, ocean, runlock

PS = shutil.which("powershell") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PS is None, reason="needs PowerShell")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOOL = os.path.join(ROOT, "enfusion", "tools", "Update-Atmosphere.ps1")
OWN = os.path.join(ROOT, "enfusion", "addon", "Terrains", "BiomeBrain")
SUMMER = manifest.WEATHER_MACHINES["ca-coast-summer"]

# the head of a world layer as Workbench writes it, then things to leave alone
LAYER = """GenericWorldEntity world {
 coords 0 0 0
 OceanMaterial "{5A5C7EAD2A305E51}Terrains/BiomeBrain/BB_Ocean_01.emat"
 OceanSimulation "{3E540F41717BDE37}Terrains/BiomeBrain/BB_OceanSimSwell_01.emat"
}
GenericWorldPPEffect PP_SSR {
 HeightDensity 7
}
GenericWorldFogEntity Fog_Haze {
 coords 2560 0 2560
 FakeDistFog 1
 HeightDensity 0.94
 HeightOffset 0
 Color 0.47 0.5 0.55 0
}
TimeAndWeatherManagerEntity TimeAndWeatherManager : "{A3BAF78F6F03315B}Prefabs/World/Game/TimeAndWeatherManager.et" {
 coords 0 0 0
 "UTC TimeZone" -8
 Latitude 36.313
 components {
  SomeComponent "{0000000000000001}" {
   WeatherStateMachine "{2}nested.conf"
  }
 }
}
$grp Tree : "{124518D13290A687}Prefabs/Tree.et" {
 "BB_Obj_tree_1" {
  coords 1 0 1
 }
}
"""


def _run(addon, *args, force=True):
    return subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", TOOL,
                           "-AddonDir", str(addon), "-World", "w", *(["-Force"] if force else []), *args],
                          capture_output=True, text=True, timeout=180)


@pytest.fixture
def world(tmp_path):
    d = tmp_path / "addon" / "w_Layers"
    d.mkdir(parents=True)
    (d / "default.layer").write_bytes(LAYER.replace("\n", "\r\n").encode())
    (d / "mine.layer").write_text("MyThing A {\n coords 1 2 3\n}\n", newline="")
    return d / "default.layer"


def _text(p):
    return p.read_bytes().decode().replace("\r\n", "\n")


def test_weather_goes_into_the_manager_and_nothing_else_changes(world, tmp_path):
    addon, bak = world.parent.parent, tmp_path / "bak"
    r = _run(addon, "-Weather", "ca-coast-summer", "-BackupRoot", str(bak))
    assert r.returncode == 0, r.stdout + r.stderr
    want = LAYER.replace(' "UTC TimeZone" -8\n', f' WeatherStateMachine "{SUMMER}"\n "UTC TimeZone" -8\n')
    want = want.replace("GenericWorldEntity world {\n coords 0 0 0\n", "GenericWorldEntity world {\n coords 0 0 0\n"
                        ' ShoreSimulation "{FF44213235FE9E4C}Terrains/Common/Water/Ocean/Simulation/ShoreSim_base.emat"\n')
    assert _text(world) == want and b"\r\n" in world.read_bytes()
    # the files, with their .meta (their GUIDs)
    for rel in ("WeatherPresets/BB_WeatherStates_Summer.conf", "WeatherPresets/BB_WeatherStates_Summer.conf.meta",
                "WeatherPresets/BB_MarineLayer_items.conf", "BB_Ocean_01.emat"):
        assert open(addon / "Terrains" / "BiomeBrain" / rel).read() == open(os.path.join(OWN, rel)).read()
    # an addon without a resource database: the user is told
    assert "BB_RegisterResource" in r.stdout
    # the old layer is in the backup, the untouched one is not
    (one,) = bak.iterdir()
    assert _text(one / "w_Layers" / "default.layer") == LAYER
    assert not (one / "w_Layers" / "mine.layer").exists()
    # the same again: nothing to do, no second backup
    before = world.stat().st_mtime_ns
    r = _run(addon, "-Weather", "ca-coast-summer", "-BackupRoot", str(bak))
    assert r.returncode == 0 and "nothing to change" in r.stdout
    assert world.stat().st_mtime_ns == before and len(list(bak.iterdir())) == 1
    # another season replaces the line; stock takes it out again
    assert _run(addon, "-Weather", "ca-coast-winter", "-NoBackup").returncode == 0
    assert _text(world) == want.replace(SUMMER, manifest.WEATHER_MACHINES["ca-coast-winter"])
    assert _run(addon, "-Weather", "stock", "-NoBackup").returncode == 0
    assert "BB_WeatherStates" not in _text(world) and 'WeatherStateMachine "{2}nested.conf"' in _text(world)
    assert not list(world.parent.glob("*.bbtmp"))


def test_fog_keys_and_no_ocean(world):
    addon = world.parent.parent
    r = _run(addon, "-Fog", "HeightDensity=0.5,FogHeightStart=-20,HeightOffset=", "-NoOcean", "-NoBackup")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _text(world) == (LAYER.replace(" HeightDensity 0.94\n HeightOffset 0\n", " HeightDensity 0.5\n")
                            .replace("coords 2560 0 2560\n", "coords 2560 0 2560\n FogHeightStart -20\n"))
    assert not (addon / "Terrains" / "BiomeBrain" / "BB_Ocean_01.emat").exists()
    for bad in ("Color=1", "HeightDensity=abc", "HeightDensity"):
        assert _run(addon, "-Fog", bad, "-NoBackup").returncode != 0


def test_the_maps_own_swell_angle_stays(world):
    addon = world.parent.parent
    (addon / "source" / "b").mkdir(parents=True)
    # the angle comes from where the swell comes from, under today's convention,
    # not from the angle the bundle stored (made under another one)
    (addon / "source" / "b" / "manifest.json").write_text(
        '{"ocean": {"swell_from_deg": 32.5, "swell_source": "coast", "wind_angle": 999}}')
    assert _run(addon, "-NoBackup").returncode == 0
    sim = open(addon / "Terrains" / "BiomeBrain" / "BB_OceanSimSwell_01.emat").read()
    want = ocean.wind_angle(32.5)
    assert re.search(r"^\s*OceanWindAngle %s$" % re.escape(f"{want:g}"), sim, re.M), sim


def test_backups_keep_the_first_and_the_newest(world, tmp_path):
    addon, bak = world.parent.parent, tmp_path / "bak"
    for w in ("ca-coast-summer", "ca-coast-winter", "stock", "ca-coast-shoulder", "ca-coast-indian-summer", "ca-coast-summer"):
        assert _run(addon, "-Weather", w, "-BackupRoot", str(bak), "-KeepBackups", "2").returncode == 0
        time.sleep(1.1)                                     # backups are named by the second
    names = sorted(p.name for p in bak.iterdir())
    assert len(names) == 3
    first = (bak / names[0] / "w_Layers" / "default.layer").read_text()
    assert "nested.conf" in first                           # the world before the first change


def test_whatif_wrong_names_and_broken_layers_change_nothing(world):
    addon, before = world.parent.parent, world.read_bytes()
    r = _run(addon, "-Weather", "ca-coast-summer", "-WhatIf", force=False)
    assert r.returncode == 0 and "(would change)" in r.stdout
    assert not (addon / "Terrains").exists() and world.read_bytes() == before
    assert _run(addon, "-Weather", "sunny", "-NoBackup").returncode != 0
    world.write_bytes(before + b"MyThing B {\r\n")
    r = _run(addon, "-Weather", "ca-coast-summer", "-NoBackup")
    assert r.returncode != 0 and "do not balance" in r.stdout + r.stderr
    assert world.read_bytes() == before + b"MyThing B {\r\n"
    assert not (addon / "Terrains").exists() and not list(world.parent.glob("*.bbtmp"))


def test_refused_while_a_build_runs(world, holders):
    before = world.read_bytes()
    holders.start()
    r = _run(world.parent.parent, "-Weather", "ca-coast-summer", "-NoBackup", force=False)
    assert r.returncode == runlock.BUSY_RC, r.stdout + r.stderr
    assert world.read_bytes() == before


def test_names_match_the_profiles_names():
    text = open(TOOL, encoding="ascii").read()                       # plain ASCII for PowerShell 5.1
    assert dict(re.findall(r"'(ca-coast-[\w-]+)'\s*=\s*'([^']+)'", text)) == manifest.WEATHER_MACHINES


def test_a_bare_terrain_gets_its_physics_preset(world):
    """Without it the wheels of cars find no ground (seen in the game, 15 Dec 2026)."""
    layer, addon = world, world.parents[1]
    with open(layer, "a", encoding="utf-8", newline="") as f:
        f.write("GenericTerrainEntity Terrain {\n}\n")
    assert _run(addon).returncode == 0
    assert 'GenericTerrainEntity Terrain {\n LayerPreset "Terrain"\n}' in _text(layer).replace("\r", "")
    once = _text(layer)
    assert _run(addon).returncode == 0 and _text(layer) == once
    src = open(os.path.join(ROOT, "enfusion/scripts/WorkbenchGame/BiomeBrain/BB_ImportBundlePlugin.c"), encoding="utf-8").read()
    assert '"LayerPreset", "Terrain"' in src                     # and every import sets it
