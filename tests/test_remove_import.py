"""Remove-BiomeBrainImport.ps1 (Build-EnfusionMap.ps1 -Update): takes the
imported BB_ entities out of a world's .layer text and keeps everything else,
byte for byte. Run in Windows PowerShell; skipped where there is none."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

PS = shutil.which("powershell") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PS is None, reason="needs PowerShell")
TOOL = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools",
                                    "Remove-BiomeBrainImport.ps1"))

# A world layer as Workbench writes it: top-level entities, then $grp groups of
# named children. The imported ones (BB_*) sit beside the user's own, nest
# children (a road generator under its spline) and hold GUIDs with braces.
LAYER = """GenericWorldEntity world {
 BSP 1 2 3
}
GenericWorldFogEntity Fog_Haze {
 DistanceDensity 0.02
}
$grp SplineShapeEntity {
 "BB_Road_5@t0_0" {
  coords 10 1 10
  Points {
   ShapePoint "{6B126589338A9C29}" {
    Position 0 0 0
   }
  }
  {
   RoadGeneratorEntity : "{AAAA}Prefabs/Road.et" {
    coords 0 0 0
   }
  }
 }
 "MyOwnTrail" {
  coords 50 2 50
  Points {
   ShapePoint "{6B1265893300000}" {
    Position 0 0 0
   }
  }
 }
 "BB_River_2@t0_0" {
  coords 5 0 5
 }
}
$grp Tree : "{124518D13290A687}Prefabs/Vegetation/Bush/b_salix_cinerea_0.et" {
 "BB_Obj_scrub_1@t0_0" {
  coords 1 0 1
 }
 "BB_Obj_scrub_2@t0_0" {
  coords 2 0 2
 }
}
BB_Veg_7 : "{BBBB}Prefabs/Forest.et" {
 coords 0 0 0
 {
  ForestGeneratorEntity {
   coords 0 0 0
  }
 }
}
SCR_DestructibleBuildingEntity MyBarn : "{99F6E8E52B71B137}Prefabs/Barn.et" {
 coords 100 5 100
}
"""

EXPECTED = """GenericWorldEntity world {
 BSP 1 2 3
}
GenericWorldFogEntity Fog_Haze {
 DistanceDensity 0.02
}
$grp SplineShapeEntity {
 "MyOwnTrail" {
  coords 50 2 50
  Points {
   ShapePoint "{6B1265893300000}" {
    Position 0 0 0
   }
  }
 }
}
SCR_DestructibleBuildingEntity MyBarn : "{99F6E8E52B71B137}Prefabs/Barn.et" {
 coords 100 5 100
}
"""


def _run(addon, *args):
    return subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", TOOL, "-AddonDir", str(addon), "-World", "w", *args],
                          capture_output=True, text=True, timeout=180)


def _layer(tmp_path, text):
    d = tmp_path / "addon" / "w_Layers"
    d.mkdir(parents=True)
    p = d / "default.layer"
    p.write_bytes(text.replace("\n", "\r\n").encode())
    return p


def test_strip_keeps_your_own_entities_byte_for_byte(tmp_path):
    p = _layer(tmp_path, LAYER)
    r = _run(p.parent.parent, "-NoBackup")
    assert r.returncode == 0, r.stdout + r.stderr
    assert p.read_bytes() == EXPECTED.replace("\n", "\r\n").encode()
    assert "1 roads, 1 rivers, 1 forest areas, 2 objects removed" in r.stdout


def test_whatif_counts_and_changes_nothing_and_a_second_strip_is_a_no_op(tmp_path):
    p = _layer(tmp_path, LAYER)
    before = p.read_bytes()
    r = _run(p.parent.parent, "-WhatIf")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "would be removed" in r.stdout and p.read_bytes() == before
    assert _run(p.parent.parent, "-NoBackup").returncode == 0
    r = _run(p.parent.parent, "-NoBackup")
    assert r.returncode == 0 and "no Biome Brain import" in r.stdout


def test_unbalanced_layer_is_left_unchanged(tmp_path):
    p = _layer(tmp_path, LAYER + "$grp Tree {\n \"BB_Obj_trees_1\" {\n")
    before = p.read_bytes()
    r = _run(p.parent.parent, "-NoBackup")
    assert r.returncode != 0 and "do not balance" in (r.stdout + r.stderr)
    assert p.read_bytes() == before
    assert not list(p.parent.glob("*.bbtmp"))


def test_backup_is_taken_before_the_strip(tmp_path):
    p = _layer(tmp_path, LAYER)
    bak = tmp_path / "backups"
    r = _run(p.parent.parent, "-BackupRoot", str(bak))
    assert r.returncode == 0, r.stdout + r.stderr
    saved = list(bak.glob("addon-w_Layers-*/default.layer"))
    assert len(saved) == 1 and saved[0].read_bytes() == LAYER.replace("\n", "\r\n").encode()


BUILD = os.path.abspath(os.path.join(os.path.dirname(TOOL), "Build-EnfusionMap.ps1"))


def _build(tmp_path, *args):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "heightmap.asc").write_text("ncols 4\nnrows 4\nxllcorner 0\nyllcorner 0\n"
                                          "cellsize 2\nNODATA_value -9999\n")
    addon = tmp_path / "addon"
    (addon / "addon.gproj").write_text("")
    return subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", BUILD, "-Bundle", str(bundle), "-AddonDir", str(addon),
                           "-World", "w", *args], capture_output=True, text=True, timeout=180)


def test_build_into_an_imported_world_points_to_update(tmp_path):
    _layer(tmp_path, LAYER)
    r = _build(tmp_path)
    assert r.returncode != 0 and "-Update" in (r.stdout + r.stderr)
    r = _build_again(tmp_path, "-Update", "-Resume")
    assert r.returncode != 0 and "do not go together" in (r.stdout + r.stderr)


def _build_again(tmp_path, *args):
    shutil.rmtree(tmp_path / "bundle")
    return _build(tmp_path, *args)


def _tile_changes(lines):
    """Run Build-EnfusionMap.ps1's Get-TileChanges on a tile report."""
    import json
    import re
    src = open(BUILD, encoding="utf-8").read()
    fn = re.search(r"^function Get-TileChanges.*?^}", src, re.S | re.M).group(0)
    arr = "@(" + ",".join("'" + ln.replace("'", "''") + "'" for ln in lines) + ")"
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-Command",
                        fn + f"\n$c = Get-TileChanges {arr}; '{{0}} {{1}}' -f $c.Total, $c.Shapers"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    total, shapers = r.stdout.split()
    return int(total), int(shapers)


# real tile reports from the 20 km Point Sur build (2026-12-09)
OCEAN = ["OK: tile t0_0: 0..1024 m east, 0..1024 m north",
         "roads: 0 splines created, 0 road generators attached, 0 failed; 690 in other tiles",
         "rivers: 0 splines created, 0 river generators attached; 419 in other tiles",
         "vegetation: 0 areas with forest generators (), 0 failed; 2670 in other tiles; 3420 scrub areas left to scrub.csv bushes",
         "objects: buildings.csv -> 0 placed, 376 in other tiles",
         "objects: walls.csv -> 0 placed, 9 skipped (no prefab mapped for PLACEHOLDER_WALL in prefab_mapping.json)",
         "objects: scrub.csv -> 0 placed, 39930 in other tiles",
         "objects: settled 0 onto the ground (largest correction 0 m, measured at the entity origin)"]


def test_an_empty_tile_needs_no_wait_or_save():
    assert _tile_changes(OCEAN) == (0, 0)


def test_forest_tile_saves_without_the_road_wait_and_road_tile_waits():
    forest = [ln.replace("vegetation: 0 areas", "vegetation: 2 areas")
                .replace("scrub.csv -> 0 placed", "scrub.csv -> 658 placed") for ln in OCEAN]
    assert _tile_changes(forest) == (660, 0)
    road = forest + ["roads: 4 splines created, 4 road generators attached, 0 failed; 686 in other tiles",
                     "rivers: 3 splines created, 2 river generators attached; 416 in other tiles"]
    assert _tile_changes(road) == (667, 7)
    resumed = OCEAN + ["roads: removed 5 roads from a previous import"]
    assert _tile_changes(resumed) == (5, 5)              # a removal must be saved too


def _guard(readings, pause_min, extra=""):
    """Run Build-EnfusionMap.ps1's memory guard (Wait-MemorySafe) with Workbench
    calls stubbed and memory readings fed in order: [(workbench GB, free GB)]."""
    import re
    src = open(BUILD, encoding="utf-8").read()
    fns = re.search(r"^function Test-MemorySafe.*?^}", src, re.S | re.M).group(0)
    wait = re.search(r"^( +)function Wait-MemorySafe \{.*?^\1\}", src, re.S | re.M).group(0)
    feed = ",".join(f"@{{Workbench={w};Free={f};Total=32}}" for w, f in readings)
    script = f"""
$script:calls = @(); $script:i = 0; $script:feed = @({feed})
function Call($fn, $p) {{ $script:calls += $fn + ':' + $p.WorldPath; 'ok' }}
function Step($m) {{ Write-Output ('STEP ' + $m) }}
function WorkbenchGB {{ 1 }}
function Start-Sleep {{ }}
function Get-MemoryState {{ $m = $script:feed[[math]::Min($script:i, $script:feed.Count - 1)]; $script:i++; $m }}
{fns}
$maxWb = 19; $MinFreeGB = 3; $MemoryPauseMinutes = {pause_min}
$scratchWorld = 'scratch.ent'; $worldRes = 'w.ent'
{wait}
{extra}
try {{ Wait-MemorySafe; Write-Output 'RETURNED' }} catch {{ Write-Output ('THREW ' + $_.Exception.Message) }}
Write-Output ('CALLS ' + ($script:calls -join ','))
"""
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_memory_guard_does_nothing_when_memory_is_fine():
    out = _guard([(8, 20)], 15)
    assert "RETURNED" in out and "STEP" not in out and "CALLS \n" in out + "\n"


def test_memory_guard_reopens_the_world_then_carries_on():
    out = _guard([(21, 10), (6, 20)], 15)                # too big, fine after the reopen
    assert "STEP pausing: memory high" in out and "RETURNED" in out
    assert "CALLS BB_OpenWorld:scratch.ent,BB_OpenWorld:w.ent" in out


def test_memory_guard_waits_for_free_memory_then_stops_safely():
    out = _guard([(8, 1.5), (8, 1.5), (8, 2), (8, 5)], 15)   # another program held RAM, then let go
    assert "RETURNED" in out and "memory back to safe" in out
    out = _guard([(8, 1.0)], 0)                          # never recovers: clean stop, not a crash
    assert "THREW Stopped to protect the PC" in out and "-Resume" in out


def _other_project(cmdlines, gproj):
    """Run Build-EnfusionMap.ps1's Find-OtherProject on Workbench command lines."""
    import re
    src = open(BUILD, encoding="utf-8").read()
    fn = re.search(r"^function Find-OtherProject.*?^}", src, re.S | re.M).group(0)
    arr = "@(" + ",".join("'" + c.replace("'", "''") + "'" for c in cmdlines) + ")"
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-Command",
                        fn + f"\n'got [{{0}}]' -f (Find-OtherProject {arr} '{gproj}')"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return re.search(r"got \[(.*)\]", r.stdout).group(1)


def test_a_workbench_on_another_project_is_not_taken_over():
    mine = r"C:\Users\me\BiomeBrain\addons\point sur\addon.gproj"
    line = r'"C:\Steam\ArmaReforgerWorkbenchSteamDiag.exe" -gproj "%s" -addonsDir "C:\a,C:\b" -wbModule=WorldEditor'
    assert _other_project([], mine) == ""                         # no Workbench: one is started
    assert _other_project([line % mine], mine) == ""
    assert _other_project([line % mine.upper().replace("\\", "/")], mine) == ""
    test = mine.replace("point sur", "point sur test")            # a name that starts the same
    assert _other_project([line % test], mine) == test
    assert _other_project([line % mine, line % test], mine) == test
    assert _other_project([r"C:\wb.exe -gproj C:\x\addon.gproj"], mine) == r"C:\x\addon.gproj"
    assert _other_project(["", r"C:\wb.exe -wbModule=WorldEditor"], mine) == ""    # says no project


def test_the_build_looks_at_the_open_project_before_it_touches_workbench():
    src = open(BUILD, encoding="utf-8").read()
    look = src.index("if ($other) { throw")
    for later in ("Remove-Item $progressPath", "Step 'copying bundle and scripts'", "Clear-StaleNetApi\n",
                  "'reloading Biome Brain scripts'"):
        assert look < src.index(later)
