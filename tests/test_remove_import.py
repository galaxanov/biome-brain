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
