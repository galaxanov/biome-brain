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
ENV = {"BIOME_BRAIN_TEST_IGNORE_WORKBENCH": "1"}       # a Workbench open on this PC is not the tests' business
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
                           "-Command", script], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **ENV})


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
    shutil.copytree(os.path.join(TOOLS, "..", "addon"), addon, dirs_exist_ok=True)
    _record(addon)
    return bundle, addon


def _record(addon):
    r = _ps(f""". '{TOOLS}\\FastLoop.ps1'
Set-BBToolRecord '{addon}' 'w' '{TOOLS}' @('paint', 'satellite', 'build', 'plugin')""")
    assert r.returncode == 0, r.stdout + r.stderr


def _change(bundle, addon, repo=None) -> dict:
    """Get-BBWorldChange as JSON: {Build, Paint, Objects}."""
    repo = repo or os.path.abspath(os.path.join(TOOLS, "..", ".."))
    r = _ps(f"""$ErrorActionPreference = 'Stop'
. '{TOOLS}\\FastLoop.ps1'
Get-BBWorldChange '{bundle}' '{addon}' 'w' '{repo}' | ConvertTo-Json -Depth 4""")
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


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


def test_a_killed_repaint_is_put_back_by_the_next_run(world, tmp_path):
    """A run that is killed leaves its marker: the bundle copy says "nothing
    changed" while the terrain is half painted. The next run must not believe it."""
    bundle, addon = world
    before = _snapshot(addon)
    _bundle(bundle, rock_east=False)
    # what a killed run leaves: the backup, the marker, the new masks in source/, a broken tile
    bk = tmp_path / "bk" / "killed"
    shutil.copytree(addon / "Terrain", bk / "terrain")
    r = _ps(f"""$ErrorActionPreference = 'Stop'
. '{TOOLS}\\FastLoop.ps1'
$files = @(Backup-BBFiles '{addon}\\source\\map' @('handoff/surface_rock.png') '{bk}\\source')
Set-BBMarker '{addon}' 'w' 'ground paint' '{bk}' @{{ '{addon}\\Terrain' = '{bk}\\terrain' }} $files
""")
    assert r.returncode == 0, r.stdout + r.stderr
    shutil.copy(bundle / "handoff" / "surface_rock.png", addon / "source" / "map" / "handoff")
    (addon / "Terrain" / ".Data" / "Terrain_0_layer.edds").write_bytes(b"half")
    c = _change(bundle, addon)
    assert "cut off" in c["Build"][0]
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk2")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "cut off" in r.stdout and "ground paint True" in r.stdout
    assert not (addon / "w.update_in_progress.json").exists()
    c = _change(bundle, addon)
    assert c == {"Build": [], "Paint": [], "Objects": []}
    assert _snapshot(addon / "Terrain") != {k[8:]: v for k, v in before.items() if k.startswith("Terrain" + os.sep)}


def test_a_marker_without_its_backup_refuses(world, tmp_path):
    bundle, addon = world
    _ps(f""". '{TOOLS}\\FastLoop.ps1'
Set-BBMarker '{addon}' 'w' 'ground paint' 'x' @{{ '{addon}\\Terrain' = '{tmp_path}\\gone' }}""")
    before = _snapshot(addon)
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode != 0 and "build the world again" in r.stdout, r.stdout + r.stderr
    assert _snapshot(addon) == before                   # the marker stays: nothing trusts this world


def test_a_changed_paint_writer_counts_as_a_change(world, tmp_path):
    bundle, addon = world
    assert _change(bundle, addon) == {"Build": [], "Paint": [], "Objects": []}
    rec = json.loads((addon / "w.tools.json").read_text())
    rec["paint"] = "painted by another version"
    (addon / "w.tools.json").write_text(json.dumps(rec))
    assert _change(bundle, addon)["Paint"] == ["Write-SurfaceLayers.ps1"]
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode == 0 and "ground paint True" in r.stdout and "satellite False" in r.stdout, r.stdout + r.stderr
    assert _change(bundle, addon) == {"Build": [], "Paint": [], "Objects": []}


def test_an_unfinished_build_is_not_updated(world, tmp_path):
    """Build-EnfusionMap copies the bundle first: a build that stopped later
    has the new bundle in source/ and an old or half world."""
    bundle, addon = world
    prog = addon / "w.build_progress.json"
    prog.write_text(json.dumps({"signature": "x", "done": ["heights", "import"]}))
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode != 0 and "did not finish" in r.stdout, r.stdout + r.stderr
    assert "did not finish" in _change(bundle, addon)["Build"][0]
    prog.write_text(json.dumps({"signature": "x", "done": ["heights", "import", "textures"]}))
    assert _change(bundle, addon)["Build"] == []


def test_what_a_change_needs(world, tmp_path):
    bundle, addon = world
    # an object list: objects
    (bundle / "objects" / "buildings.csv").write_text('"{99F6E8E52B71B137}Prefabs/Barn.et" 120 0 100 0 0 0 1\n')
    c = _change(bundle, addon)
    assert c["Objects"] == ["objects/buildings.csv"] and not c["Build"] and not c["Paint"]
    # painted road lines, sky: a build
    (bundle / "road_markings.layer").write_text("// lines\n")
    (bundle / "manifest.json").write_text(json.dumps({"environment": "ca-coast"}))
    c = _change(bundle, addon)
    assert "road_markings.layer" in c["Build"] and any("manifest" in x for x in c["Build"])
    # a repaint of such a bundle says what it leaves out
    _bundle(bundle, rock_east=False)
    (bundle / "objects" / "buildings.csv").write_text("")
    r = _tool("Update-GroundPaint.ps1", Bundle=bundle, AddonDir=addon, World="w", BackupRoot=tmp_path / "bk")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARNING: the bundle also changes" in r.stdout and "road_markings.layer" in r.stdout
    # and those parts are still seen as changed after it
    c = _change(bundle, addon)
    assert "road_markings.layer" in c["Build"] and not c["Paint"]
    # another plugin: a build; a world nobody recorded: a build
    rec = json.loads((addon / "w.tools.json").read_text())
    (addon / "w.tools.json").write_text(json.dumps({**rec, "plugin": "older"}))
    assert any("plugin" in x for x in _change(bundle, addon)["Build"])
    (addon / "w.tools.json").unlink()
    assert any("no record" in x for x in _change(bundle, addon)["Build"])


def test_no_world_needs_a_build(world, tmp_path):
    bundle, _addon = world
    assert _change(bundle, tmp_path / "addons" / "look none")["Build"]


def test_a_build_drops_the_marker_and_records_its_tools():
    """A build replaces what a cut-off update left: were the marker kept, the
    next update would put the old backup over the new world."""
    s = open(os.path.join(TOOLS, "Build-EnfusionMap.ps1"), encoding="utf-8-sig").read()
    copy = s.index("Step 'copying bundle and scripts'")
    assert s.index("Clear-BBMarker $AddonDir $World") < copy
    assert s.index('Remove-Item -LiteralPath (Join-Path $AddonDir "$World.tools.json")') < copy
    assert s.index("@('paint', 'satellite')") < s.index("MarkDone 'textures'")
    assert s.index("@('build', 'plugin')") > s.index("Step 're-seating objects after the reload'")
