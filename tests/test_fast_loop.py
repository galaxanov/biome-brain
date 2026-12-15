"""The fast look loop's world updates without a build: Update-GroundPaint.ps1
(repaint a built world's ground, satellite map and materials from the files
alone) and the checks Update-Objects.ps1 makes before it needs Workbench.
A small 2 m world is made offline by the same tools a build uses. Run in
Windows PowerShell; skipped where there is none."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess

import numpy as np
import pytest
from PIL import Image

from biome_brain import runlock

PS = shutil.which("powershell")
pytestmark = pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools"))
N = 128
LAYER = """GenericWorldEntity world {
}
$grp SplineShapeEntity {
 "BB_Road_1" {
  coords 10 1 10
 }
}
SCR_DestructibleBuildingEntity BB_Obj_buildings_1 : "{99F6E8E52B71B137}Prefabs/Barn.et" {
 coords 100 5 100
}
"""


def _ps(script: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-Command", script], capture_output=True, text=True, timeout=timeout)


def _tool(name: str, **args) -> subprocess.CompletedProcess:
    parts = [f"& '{TOOLS}\\{name}'"]
    for k, v in args.items():
        parts.append(f"-{k}" if v is True else f"-{k} '{v}'")
    return _ps("$ErrorActionPreference = 'Stop'\n" + " ".join(parts) + "\nexit $LASTEXITCODE")


def _sha(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _chunk(path, tag: bytes) -> bytes:
    b = open(path, "rb").read()
    o = 12
    while o + 8 <= len(b):
        size = struct.unpack(">i", b[o + 4:o + 8])[0]
        if b[o:o + 4] == tag:
            return b[o + 8:o + 8 + size]
        o += 8 + size
    raise KeyError(tag)


def _bundle(root, rock_east=True, h=50.0):
    """A bundle: heightmap.asc, handoff (grass base, rock half), satellite."""
    root.mkdir(parents=True, exist_ok=True)
    heights = np.full((N, N), h)
    heights[:, :16] = -10.0                       # a strip of sea
    with open(root / "heightmap.asc", "w") as f:
        f.write(f"ncols {N}\nnrows {N}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\nNODATA_value -9999\n")
        for row in heights:
            f.write(" ".join(f"{v:g}" for v in row) + "\n")
    hand = root / "handoff"
    hand.mkdir(exist_ok=True)
    rock = np.zeros((N, N), np.uint8)
    if rock_east:
        rock[:, N // 2:] = 255
    else:
        rock[: N // 2, :] = 255
    Image.fromarray(np.full((N, N), 255, np.uint8)).save(hand / "surface_grass.png")
    Image.fromarray(rock).save(hand / "surface_rock.png")
    layers = [{"order": i, "surface": s, "mask": f"surface_{s}.png", "material_prefab":
               "{%016X}Terrains/Common/Surfaces/%s.emat" % (i + 1, s)} for i, s in enumerate(("grass", "rock"))]
    (hand / "surface_layers.json").write_text(json.dumps({"layers": layers}))
    sat = np.zeros((N * 2, N * 2, 3), np.uint8)
    sat[..., 1] = 90
    Image.fromarray(sat).save(root / "satellite_map.png")
    (root / "objects").mkdir(exist_ok=True)
    (root / "objects" / "prefab_mapping.json").write_text("{}")
    (root / "objects" / "buildings.csv").write_text('"{99F6E8E52B71B137}Prefabs/Barn.et" 100 0 100 0 0 0 1\n')
    (root / "roads.layer").write_text("// roads\n")
    return root


@pytest.fixture
def world(tmp_path):
    """A world as Build-EnfusionMap.ps1 leaves it: terrain with heights,
    satellite and ground paint written, the bundle copied to source/, and
    imported entities in the layer."""
    bundle = _bundle(tmp_path / "b" / "map")
    addon = tmp_path / "addons" / "look t"
    terr = addon / "Terrain"
    r = _ps(f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -World w -Cells {N} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{bundle}\\heightmap.asc' -TerrainDir '{terr}' -NoBackup
& '{TOOLS}\\Write-SatelliteMap.ps1' -Png '{bundle}\\satellite_map.png' -TerrainDir '{terr}' -Compress
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{bundle}\\handoff'
""")
    assert r.returncode == 0, r.stdout + r.stderr
    (addon / "w_Layers" / "default.layer").write_text(LAYER)
    shutil.copytree(bundle, addon / "source" / "map")
    return bundle, addon


def _snapshot(folder):
    return {os.path.relpath(os.path.join(d, f), folder): _sha(os.path.join(d, f))
            for d, _, files in os.walk(folder) for f in files}


def test_repaint_rewrites_only_the_paint_and_cleans_up(world, tmp_path):
    bundle, addon = world
    data = addon / "Terrain" / ".Data"
    hght = _chunk(data / "Terrain_0.ttile", b"HGHT")
    layer_before = _sha(data / "Terrain_0_layer.edds")
    sat_before = _sha(data / "Terrain_0_supertexture.edds")
    layers_before = _sha(addon / "w_Layers" / "default.layer")
    _bundle(bundle, rock_east=False)               # the change: rock moves from east to south
    backups = tmp_path / "bk"
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=backups,
              SummaryJson=tmp_path / "s.json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ground paint True" in r.stdout and "satellite False" in r.stdout
    assert _chunk(data / "Terrain_0.ttile", b"HGHT") == hght           # heights untouched
    assert _sha(data / "Terrain_0_layer.edds") != layer_before          # paint rewritten
    assert _sha(data / "Terrain_0_supertexture.edds") == sat_before     # satellite unchanged: not rewritten
    assert _sha(addon / "w_Layers" / "default.layer") == layers_before  # roads and objects untouched
    assert _sha(addon / "source" / "map" / "handoff" / "surface_rock.png") == _sha(bundle / "handoff" / "surface_rock.png")
    assert not any(backups.iterdir())                                   # backup removed on success
    summary = json.loads((tmp_path / "s.json").read_text(encoding="utf-8-sig"))
    assert summary["ground_paint"] is True and summary["seconds"]["total"] > 0
    # the same bundle again: nothing to do, nothing written
    before = _snapshot(addon)
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=backups)
    assert r.returncode == 0 and "nothing changed" in r.stdout, r.stdout + r.stderr
    assert _snapshot(addon) == before


def test_repaint_matches_a_fresh_paint(world, tmp_path):
    """The repainted terrain files are byte for byte what the build's own
    writers give on a fresh terrain with the changed bundle."""
    bundle, addon = world
    _bundle(bundle, rock_east=False)
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode == 0, r.stdout + r.stderr
    fresh = tmp_path / "fresh"
    r = _ps(f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{fresh}' -Title t -World w -Cells {N} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{bundle}\\heightmap.asc' -TerrainDir '{fresh}\\Terrain' -NoBackup
& '{TOOLS}\\Write-SatelliteMap.ps1' -Png '{bundle}\\satellite_map.png' -TerrainDir '{fresh}\\Terrain' -Compress
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{fresh}\\Terrain' -Handoff '{bundle}\\handoff'
""")
    assert r.returncode == 0, r.stdout + r.stderr
    for rel in (".Data/Terrain_0.ttile", ".Data/Terrain_0_layer.edds", ".Data/Terrain_0_supertexture.edds", "Terrain.terr"):
        assert _sha(addon / "Terrain" / rel) == _sha(fresh / "Terrain" / rel), rel


def test_a_failed_repaint_puts_everything_back(world, tmp_path):
    bundle, addon = world
    before = _snapshot(addon / "Terrain")
    src_before = _snapshot(addon / "source")
    (bundle / "handoff" / "surface_rock.png").write_bytes(b"not a png")   # the writer fails on it
    backups = tmp_path / "bk"
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=backups)
    assert r.returncode != 0
    assert "put back" in r.stdout, r.stdout + r.stderr
    assert _snapshot(addon / "Terrain") == before
    assert _snapshot(addon / "source") == src_before
    assert len(list(backups.iterdir())) == 1                            # kept after a failure


def test_repaint_refuses_what_it_must_not_touch(world, tmp_path):
    bundle, addon = world
    before = _snapshot(addon)
    # other heights: they need a build
    other = _bundle(tmp_path / "other" / "map", h=60.0)
    r = _tool("Update-GroundPaint.ps1", Bundle=other, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode != 0 and "heights" in r.stdout, r.stdout + r.stderr
    # a world with no Biome Brain import
    (addon / "w_Layers" / "default.layer").write_text("GenericWorldEntity world {\n}\n")
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode != 0 and "not built by Biome Brain" in r.stdout, r.stdout + r.stderr
    (addon / "w_Layers" / "default.layer").write_text(LAYER)
    assert _snapshot(addon) == before


def test_repaint_waits_its_turn_like_a_build(world, tmp_path):
    bundle, addon = world
    _bundle(bundle, rock_east=False)
    before = _snapshot(addon)
    assert runlock.acquire("run", "a build that holds the lock") is not None
    try:
        r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    finally:
        runlock.release(0)
    assert r.returncode == 75, r.stdout + r.stderr
    assert _snapshot(addon) == before


def test_objects_update_refuses_before_it_needs_workbench(world, tmp_path):
    bundle, addon = world
    before = _snapshot(addon)
    # nothing changed: nothing to import, Workbench never started
    r = _tool("Update-Objects.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode == 0 and "nothing changed" in r.stdout, r.stdout + r.stderr
    # roads changed too: that needs a build
    (bundle / "objects" / "buildings.csv").write_text('"{99F6E8E52B71B137}Prefabs/Barn.et" 120 0 100 0 0 0 1\n')
    (bundle / "roads.layer").write_text("// other roads\n")
    r = _tool("Update-Objects.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode != 0 and "roads.layer" in r.stdout, r.stdout + r.stderr
    # not a Biome Brain world
    (addon / "w_Layers" / "default.layer").write_text("GenericWorldEntity world {\n}\n")
    r = _tool("Update-Objects.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk", Force=True)
    assert r.returncode != 0 and "not built by Biome Brain" in r.stdout, r.stdout + r.stderr
    (addon / "w_Layers" / "default.layer").write_text(LAYER)
    assert _snapshot(addon) == before
