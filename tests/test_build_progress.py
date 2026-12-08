"""Build-EnfusionMap.ps1 -Resume: the progress file and the bundle signature
(BuildProgress.ps1), run in Windows PowerShell. Skipped where there is none."""

from __future__ import annotations

import os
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
