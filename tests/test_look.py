"""Look.ps1, the fast look loop in one command, with every step it runs
mocked: no Workbench, no game, no real build. The mocks write what the real
steps leave behind, and the log of who was called."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image

from biome_brain import looksheet

PS = shutil.which("powershell")
needs_ps = pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools"))

# stands in for python: looktiles ensure/viewpoints, cli preview/status, looksheet
PYTHON = r"""
$a = @($args | ForEach-Object { "$_" })
$root = $PSScriptRoot
$text = $a -join ' '
function Opt($n) { $i = [array]::IndexOf($a, $n); if ($i -ge 0) { $a[$i + 1] } }
function Flag($n) { Test-Path (Join-Path $root $n) }
if ($text -match 'cli status') {
    if (Flag 'busy') { '{"busy": true, "run": {"label": "somebody else s map"}}' } else { '{"busy": false, "run": null}' }
    exit 0
}
Add-Content (Join-Path $root 'calls.txt') ("python " + (($a | Where-Object { $_ -notmatch '[\\/]' }) -join ' '))
if ($text -match ' ensure ') {
    if (Flag 'bundle_fails') { $rc = 1 } else { $rc = 0 }
    $t = @{}
    foreach ($n in 'terrace', 'dunes') { if ($a -contains $n) { $t[$n] = @{ need = 'full'; why = 'x'; rc = $rc; bundle = (Join-Path $root "bundles/$n/map"); log = 'l' } } }
    @{ tiles = $t; wall_s = 1 } | ConvertTo-Json -Depth 5 | Set-Content (Opt '--json') -Encoding ascii
    exit $rc
}
if ($text -match ' viewpoints ') { Set-Content (Opt '--out') '{"viewpoints": [{"name": "v1"}, {"name": "v2"}]}' -Encoding ascii; exit 0 }
if ($text -match 'cli preview') {
    $o = Opt '--out'; New-Item -ItemType Directory -Force $o | Out-Null
    $f = if (Flag 'new_flag') { '[{"id": "hard_edges", "title": "Hard edges", "why": "new", "value": 0.2, "before": 0.0, "threshold": 0.01, "unit": "share"}]' } else { '[]' }
    Set-Content (Join-Path $o 'preview.json') ('{"zones": [{"name": "map", "new_flags": ' + $f + '}]}') -Encoding ascii
    exit 0
}
if ($text -match 'looksheet') { Set-Content (Opt 'biome_brain.looksheet') 'jpg'; exit 0 }
exit 9
"""
# a step that changes the world: copies the bundle into source/ and records the tools
STEP = r"""
param([string] $Tile, [string] $Bundle, [string] $AddonsRoot, [string] $Python, [string] $Label, [switch] $Fresh, [string] $AddonDir, [string] $World)
$root = Split-Path $PSScriptRoot
$me = [IO.Path]::GetFileNameWithoutExtension($PSCommandPath)
Add-Content (Join-Path $root 'calls.txt') $me
if (Test-Path (Join-Path $root 'step_busy')) { exit 75 }
if (Test-Path (Join-Path $root 'step_fails')) { Write-Host '!! it broke'; exit 1 }
if (Test-Path (Join-Path $root 'step_does_nothing')) { exit 0 }
. 'TOOLS\FastLoop.ps1'
if ($Tile) { $AddonDir = Join-Path $AddonsRoot "look $Tile"; $World = "look$Tile" }
New-Item -ItemType Directory -Force (Join-Path $AddonDir 'Terrain'), (Join-Path $AddonDir "${World}_Layers"), (Join-Path $AddonDir 'source/map') | Out-Null
Set-Content (Join-Path $AddonDir 'addon.gproj') 'GameProject { GUID "0123456789ABCDEF" }'
Set-Content (Join-Path $AddonDir "$World.ent") 'x'
Set-Content (Join-Path $AddonDir "$World.ent.meta") ('Name "{00112233445566AA}' + $World + '.ent"')
Set-Content (Join-Path $AddonDir "${World}_Layers/default.layer") '"BB_Road_1" {'
Add-Content (Join-Path $AddonDir 'Terrain/t.terr') $me
Copy-Item (Join-Path $Bundle '*') (Join-Path $AddonDir 'source/map') -Recurse -Force
Copy-Item 'TOOLS\..\addon\*' $AddonDir -Recurse -Force
Set-BBToolRecord $AddonDir $World 'TOOLS' @('paint', 'satellite', 'build', 'plugin')
exit 0
"""
MEASURE = r"""
param([string] $World, [string[]] $AddonsDir, [string[]] $Addons, [string[]] $Viewpoints, [string] $Label, [string] $OutDir, [switch] $Look, [double] $LookSettleSeconds)
$root = $PSScriptRoot
Add-Content (Join-Path $root 'calls.txt') "shots $Label $World $Addons"
if (Test-Path (Join-Path $root 'shots_fail')) { exit 1 }
$d = Join-Path $OutDir "${Label}_shots"; New-Item -ItemType Directory -Force $d | Out-Null
Set-Content (Join-Path $d '0_v1.png') 'p'; Set-Content (Join-Path $d '1_v2.png') 'p'
exit 0
"""


class Rig:
    def __init__(self, root):
        self.root = root / "look rig"                       # a path with a space, like "look terrace"
        steps = self.root / "steps"
        steps.mkdir(parents=True)
        (self.root / "python.ps1").write_text(PYTHON)
        for n in ("Build-LookTile", "Update-GroundPaint", "Update-Objects"):
            (steps / f"{n}.ps1").write_text(STEP.replace("TOOLS", TOOLS))
        (self.root / "measure.ps1").write_text(MEASURE)
        self.cfg = {"build": {"scratch": str(self.root / "scratch")},
                    "tiles": [{"name": "terrace"}, {"name": "dunes"}]}
        (self.root / "tiles.json").write_text(json.dumps(self.cfg))
        for t in ("terrace", "dunes"):
            b = self.root / "bundles" / t / "map"
            (b / "handoff").mkdir(parents=True)
            (b / "objects").mkdir()
            (b / "heightmap.asc").write_text("h")
            (b / "handoff" / "surface_grass.png").write_text("g")
            (b / "handoff" / "surface_layers.json").write_text('{"layers": [{"mask": "surface_grass.png"}]}')
            (b / "objects" / "buildings.csv").write_text('"A" 1 2 3 0 0 0 1\n')
        self.bundle = self.root / "bundles" / "terrace" / "map"

    def flag(self, name, on=True):
        p = self.root / name
        p.write_text("") if on else p.unlink()

    def run(self, *args, tile="terrace"):
        """(exit code, output, the steps it called)"""
        (self.root / "calls.txt").write_text("")
        r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(TOOLS, "Look.ps1"), "-Tile", tile,
                            "-TilesFile", str(self.root / "tiles.json"), "-StepsDir", str(self.root / "steps"),
                            "-Python", str(self.root / "python.ps1"), "-MeasureWorld", str(self.root / "measure.ps1"),
                            "-AddonsRoot", str(self.root / "addons"), "-BusyProcess", "bb_no_such_process", *args],
                           capture_output=True, text=True, timeout=300)
        calls = [c for c in (self.root / "calls.txt").read_text(encoding="utf-8-sig").splitlines()
                 if not c.startswith("python")]
        return r.returncode, r.stdout + r.stderr, calls

    def result(self):
        last = sorted((self.root / "scratch" / "look").iterdir(), key=lambda p: p.stat().st_mtime)[-1]
        return json.loads((last / "result.json").read_text(encoding="utf-8-sig"))


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


SHOT = "shots {}_terrace {{00112233445566AA}}lookterrace.ent 0123456789ABCDEF"


@needs_ps
def test_the_whole_loop(rig):
    # no world yet: a fresh build, after pictures only
    rc, out, calls = rig.run()
    assert rc == 0, out
    assert calls == ["Build-LookTile", SHOT.format("after")]
    r = rig.result()
    assert r["rc"] == 0 and r["tiles"][0]["did"] == "build" and os.path.exists(r["sheet"])
    assert r["tiles"][0]["before"] is None
    # nothing changed: nothing written, no pictures taken again
    rc, out, calls = rig.run()
    assert rc == 0 and calls == [], out
    assert "nothing to write" in out
    # paint changed: a repaint, and the last pictures are the before ones
    (rig.bundle / "handoff" / "surface_grass.png").write_text("other")
    rc, out, calls = rig.run()
    assert rc == 0, out
    assert calls == ["Update-GroundPaint", SHOT.format("after")]
    t = rig.result()["tiles"][0]
    assert t["did"] == "repaint" and "after_terrace_shots" in t["before"] and t["before"] != t["after"]
    # the world was changed by somebody else since: its before pictures are taken anew
    with open(rig.root / "addons" / "look terrace" / "Terrain" / "t.terr", "a") as f:
        f.write("by hand")
    (rig.bundle / "handoff" / "surface_grass.png").write_text("third")
    rc, out, calls = rig.run()
    assert rc == 0 and calls == [SHOT.format("before"), "Update-GroundPaint", SHOT.format("after")], out


@needs_ps
def test_each_change_takes_its_own_way(rig):
    assert rig.run("-NoShots")[0] == 0
    csv = rig.bundle / "objects" / "buildings.csv"
    csv.write_text('"A" 9 2 3 0 0 0 1\n')
    assert rig.run("-NoShots")[2] == ["Build-LookTile"]                   # until the update is proven in Workbench
    csv.write_text('"A" 8 2 3 0 0 0 1\n')
    assert rig.run("-NoShots", "-FastObjects")[2] == ["Update-Objects"]
    csv.write_text('"A" 7 2 3 0 0 0 1\n')
    (rig.bundle / "handoff" / "surface_grass.png").write_text("other")
    assert rig.run("-NoShots", "-FastObjects")[2] == ["Update-GroundPaint", "Update-Objects"]
    (rig.bundle / "roads.layer").write_text("road")
    assert rig.run("-NoShots", "-FastObjects")[2] == ["Build-LookTile"]
    assert rig.run("-NoShots", "-Rebuild")[2] == ["Build-LookTile"]


@needs_ps
def test_a_busy_pc_is_left_alone_and_the_round_goes_on_later(rig):
    assert rig.run()[0] == 0
    (rig.bundle / "handoff" / "surface_grass.png").write_text("other")
    rig.flag("busy")
    rc, out, calls = rig.run()
    assert rc == 75 and calls == [] and "somebody else s map" in out
    rig.flag("busy", False)
    rig.flag("step_busy")                                                  # lost the race for the lock
    rc, out, calls = rig.run()
    assert rc == 75 and calls == ["Update-GroundPaint"], out
    rig.flag("step_busy", False)
    rc, out, calls = rig.run()
    assert rc == 0 and calls == ["Update-GroundPaint", SHOT.format("after")], out


@needs_ps
def test_a_running_workbench_stops_it(rig):
    # its own powershell stands in for somebody's Workbench
    r = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(TOOLS, "Look.ps1"),
                        "-Tile", "terrace", "-TilesFile", str(rig.root / "tiles.json"), "-StepsDir", str(rig.root / "steps"),
                        "-Python", str(rig.root / "python.ps1"), "-MeasureWorld", str(rig.root / "measure.ps1"),
                        "-AddonsRoot", str(rig.root / "addons"), "-BusyProcess", "powershell*"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 75 and "left alone" in r.stdout, r.stdout + r.stderr


@needs_ps
def test_pictures_that_failed_keep_the_before_ones(rig):
    assert rig.run()[0] == 0
    (rig.bundle / "handoff" / "surface_grass.png").write_text("other")
    rig.flag("shots_fail")
    rc, out, _ = rig.run()
    assert rc == 1 and "pictures" in out
    rig.flag("shots_fail", False)
    rc, out, calls = rig.run()                    # the world is right already: only the pictures are missing
    assert rc == 0 and calls == [SHOT.format("after")], out
    t = rig.result()["tiles"][0]
    assert t["before"] and t["before"] != t["after"]


@needs_ps
def test_the_preview_stops_a_bad_change(rig):
    assert rig.run()[0] == 0
    (rig.bundle / "handoff" / "surface_grass.png").write_text("bad")
    rig.flag("new_flag")
    rc, out, calls = rig.run()
    assert rc == 3 and calls == [] and "Hard edges" in out
    rc, out, calls = rig.run("-NoGame", "-Force")
    assert rc == 0 and calls == [], out
    rc, out, calls = rig.run("-Force")
    assert rc == 0 and calls[0] == "Update-GroundPaint", out


@needs_ps
def test_failures_stop_the_round(rig):
    rig.flag("bundle_fails")
    rc, out, calls = rig.run()
    assert rc == 1 and calls == [] and "No" in out
    rig.flag("bundle_fails", False)
    rig.flag("step_fails")
    rc, out, calls = rig.run()
    assert rc == 1 and calls == ["Build-LookTile"] and "log:" in out
    rig.flag("step_fails", False)
    # a step that says it is done but left the world as it was
    assert rig.run()[0] == 0
    (rig.bundle / "handoff" / "surface_grass.png").write_text("other")
    rig.flag("step_does_nothing")
    rc, out, calls = rig.run()
    assert rc == 1 and "still differs" in out
    assert not any(c.startswith("shots") for c in calls)


@needs_ps
def test_dry_run_and_wrong_names(rig):
    rc, out, calls = rig.run("-DryRun", tile="all")
    assert rc == 0 and calls == [] and "dry run" in out
    assert not (rig.root / "scratch" / "look").exists()
    assert rig.run(tile="nowhere")[0] != 0
    rc, out, calls = rig.run("-NoShots", tile="terrace,dunes")
    assert rc == 0 and calls == ["Build-LookTile", "Build-LookTile"], out


def test_sheet(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    grey = np.full((90, 160, 3), 100, np.uint8)
    for i, name in enumerate(("same", "other")):
        Image.fromarray(grey).save(a / f"{i}_{name}.png")
    Image.fromarray(grey).save(b / "0_same.png")
    Image.fromarray(grey + 50).save(b / "1_other.png")
    Image.fromarray(grey).save(b / "2_new.png")
    out = str(tmp_path / "s.jpg")
    assert looksheet.main([out, "--tile", "t", str(a), str(b), "--json", str(tmp_path / "s.json")]) == 0
    v = {r["view"]: r for r in json.loads((tmp_path / "s.json").read_text())["views"]}
    assert v["same"]["verdict"].startswith("unchanged") and v["other"]["mad"] == 50
    assert v["new"]["verdict"] == "no picture before"
    assert Image.open(out).width == looksheet.CELL_W * 3 + 16
    assert looksheet.main([out, "--tile", "t", "-", str(tmp_path / "none")]) == 1
