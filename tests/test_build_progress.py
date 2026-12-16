"""Build-EnfusionMap.ps1 -Resume: the progress file and the bundle signature
(BuildProgress.ps1), run in Windows PowerShell. Skipped where there is none."""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

PS = shutil.which("powershell") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PS is None, reason="needs PowerShell")
TOOLS = os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools")


def _ps(script: str) -> subprocess.CompletedProcess:
    head = "$ErrorActionPreference = 'Stop'\n" + f". '{os.path.abspath(os.path.join(TOOLS, 'BuildProgress.ps1'))}'\n"
    return subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", head + script],
                          capture_output=True, text=True, timeout=120)


def test_progress_round_trip_and_a_changed_bundle_is_refused(tmp_path):
    b = tmp_path / "bundle"
    (b / "objects").mkdir(parents=True)
    (b / "heightmap.asc").write_text("ncols 2\n")
    (b / "objects" / "trees.csv").write_text("a\n")
    prog = tmp_path / "w.build_progress.json"
    r = _ps(f"""
$o = @{{ TileSize = 4096; NoRoads = $false }}
$s1 = Get-BundleSignature '{b}' $o
if ($s1 -ne (Get-BundleSignature '{b}' $o)) {{ throw 'signature not stable' }}
if (@(Read-BuildProgress '{prog}' $s1).Count) {{ throw 'no file should mean nothing done' }}
Add-BuildProgress '{prog}' $s1 'heights'
Add-BuildProgress '{prog}' $s1 't0_0'
Add-BuildProgress '{prog}' $s1 't0_0'
Write-Output ('DONE=' + (@(Read-BuildProgress '{prog}' $s1) -join ','))
$o.TileSize = 2048
if ((Get-BundleSignature '{b}' $o) -eq $s1) {{ throw 'options must change the signature' }}
$o.TileSize = 4096
Set-Content '{b / 'objects' / 'trees.csv'}' 'ab'
$s2 = Get-BundleSignature '{b}' $o
if ($s2 -eq $s1) {{ throw 'a changed bundle file must change the signature' }}
try {{ Read-BuildProgress '{prog}' $s2 | Out-Null; Write-Output 'MIXED' }}
catch {{ Write-Output 'REFUSED' }}
""")
    assert r.returncode == 0, r.stderr
    assert "DONE=heights,t0_0" in r.stdout
    assert "REFUSED" in r.stdout and "MIXED" not in r.stdout
    assert not (tmp_path / "w.build_progress.json.tmp").exists()


def test_build_script_parses():
    path = os.path.abspath(os.path.join(TOOLS, "Build-EnfusionMap.ps1"))
    r = _ps(f"""
$err = $null
[System.Management.Automation.Language.Parser]::ParseFile('{path}', [ref]$null, [ref]$err) | Out-Null
$err | ForEach-Object {{ Write-Output ('PARSE: ' + $_.Message + ' line ' + $_.Extent.StartLineNumber) }}
""")
    assert r.returncode == 0, r.stderr
    assert "PARSE:" not in r.stdout, r.stdout


def test_a_file_the_new_bundle_no_longer_has_is_not_imported_again(tmp_path):
    """An -Update placed the road-side fences of an export before: the bundle
    had none any more, the addon's copy of it still did."""
    with open(os.path.join(TOOLS, "Build-EnfusionMap.ps1"), encoding="utf-8") as f:
        ps = f.read()
    fn = re.search(r"^function Remove-GoneImports.*?^}", ps, re.S | re.M).group(0)
    assert ps.index("Remove-GoneImports $Bundle $src") < ps.index("Copy-Item (Join-Path $Bundle '*') $src")
    new, copy = tmp_path / "new", tmp_path / "copy"
    old_files = ("objects/fences.csv", "objects/roadside_fences.csv", "rivers.layer", "roads.layer",
                 "heights_check.txt", "objects/my notes.csv", "handoff/vegetation_outlines.txt")
    for root, names in ((copy, old_files), (new, ("objects/fences.csv", "roads.layer"))):
        for n in names:
            (root / n).parent.mkdir(parents=True, exist_ok=True)
            (root / n).write_text(root.name)
    r = _ps(f"{fn}\nRemove-GoneImports '{new}' '{copy}'\nRemove-GoneImports '{new}' '{tmp_path / 'none yet'}'\n")
    assert r.returncode == 0, r.stderr
    left = {p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()}
    # what the import reads goes, anything else that lies there stays
    assert left == {"objects/fences.csv", "roads.layer", "heights_check.txt", "objects/my notes.csv"}
    assert r.stdout.count("taken out") == 3
    # the list has every file the plugin reads
    plug = os.path.join(TOOLS, "..", "scripts", "WorkbenchGame", "BiomeBrain")
    with open(os.path.join(plug, "BB_Features.c"), encoding="utf-8") as f:
        files = re.search(r"array<string> files = \{([^}]+)\}", f.read()).group(1)
    with open(os.path.join(plug, "BB_ImportBundlePlugin.c"), encoding="utf-8") as f:
        direct = re.findall(r'dir \+ "/([^"]+\.(?:layer|csv|txt))"', f.read())
    assert all(f"'{n}'" in fn for n in re.findall(r'"(\w+)"', files))
    assert len(direct) >= 5 and all(f"'{n}'" in fn or f"'{n[8:-4]}'" in fn for n in direct)
