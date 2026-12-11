"""Helpers for the one-build-per-PC tests: real child processes that take the
build lock (in the test's own temp state folder, see conftest.py)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import biome_brain
from biome_brain import runlock

SRC = os.path.dirname(os.path.dirname(os.path.abspath(biome_brain.__file__)))

# argv: stop-file seconds rc kind label [host dedicated]
# Holds the build lock through runlock.locked_run, printing a line every
# 0.1 s, until the stop file appears or the seconds run out.
HOLDER = r'''
import json, os, sys, time
from biome_brain import runlock
stop, secs, rc, kind, label = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
def body():
    if len(sys.argv) > 6:      # pose as a build script: host, dedicated
        rec = runlock.holding()
        rec["host"] = sys.argv[6]
        rec["dedicated"] = sys.argv[7] == "1"
        runlock.write_json(os.path.join(runlock.state_dir(), "build.json"), rec)
    print("holder up", flush=True)
    end = time.time() + secs
    i = 0
    while time.time() < end and not os.path.exists(stop):
        print(f"tick {i}", flush=True)
        i += 1
        time.sleep(0.1)
    print("holder out", flush=True)
    return rc
sys.exit(runlock.locked_run(kind, label, body, cmd=["biome-brain", "run", "t.yaml"],
                            out_dir=os.environ.get("HOLDER_OUT", ""),
                            profile=os.environ.get("HOLDER_PROFILE", "")))
'''


PS = shutil.which("powershell") or shutil.which("pwsh")
TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools"))
PS_ARGS = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]

# A stand-in for Build-EnfusionMap.ps1 with the same frame around its work
# (the script-wide trap, the try / catch / finally of RunLock.ps1), and no
# Workbench anywhere. It holds the build lock, printing a line every 0.1 s,
# until the stop file appears or the seconds run out. -Mode: ok, throw (a
# throw in a function), cmdlet (a cmdlet error under 'Stop'), child (starts a
# program that outlives it, as the build script starts Workbench: the Python
# in $env:HOLDER_CHILD, asleep for a minute), nested (runs -Inner, a script
# that asks for the lock itself), update (runs the real
# Remove-BiomeBrainImport.ps1 on $env:HOLDER_ADDON, world "w").
PS_HOLDER = r"""
param([string] $Tools, [string] $StopFile, [double] $Seconds = 60, [string] $Mode = 'ok',
      [string] $World = 'w', [int] $TileSize = 0, [switch] $Resume, [string] $Inner = '')
$ErrorActionPreference = 'Stop'
. (Join-Path $Tools 'RunLock.ps1')
function Fail($msg) { throw $msg }
trap { Write-Host 'TRAP'; break }
$bbRun = $null; $bbRc = -1
try {
$label = "Workbench: $World"
if ($Resume) { $label += ' (resume)' }
$bbRun = Enter-BBRunLock -Kind 'workbench_build' -Label $label -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
    out_dir = $env:HOLDER_OUT; bundle = 'b'; addon = 'my addon'; world = $World }
if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }
Write-Host 'holder up'
Write-Host "`n== step one"
if ($Mode -eq 'child') {
    $p = Start-Process $env:HOLDER_CHILD -ArgumentList '-c', '"import time; time.sleep(60)"' -PassThru -WindowStyle Hidden
    Write-Host "CHILD=$($p.Id)"
}
if ($Mode -eq 'nested') { & $Inner -Tools $Tools }
if ($Mode -eq 'update') {      # as Build-EnfusionMap.ps1 -Update does
    & (Join-Path $Tools 'Remove-BiomeBrainImport.ps1') -AddonDir $env:HOLDER_ADDON -World w -NoBackup | Out-Host
    Write-Host ('AFTER=' + (Read-BBRun).kind)
}
$end = (Get-Date).AddSeconds($Seconds); $i = 0
while ((Get-Date) -lt $end -and -not (Test-Path -LiteralPath $StopFile)) { Write-Host "tick $i"; $i++; Start-Sleep -Milliseconds 100 }
if ($Mode -eq 'throw') { Fail "it broke in $World" }
if ($Mode -eq 'cmdlet') { Get-Item -LiteralPath (Join-Path $Tools 'no such file') }
Write-Host 'holder out'
$bbRc = 0
} catch {
    $bbRc = 1
    Write-Host "!! $($_.Exception.Message)"
    throw
} finally {
    Exit-BBRunLock $bbRun $bbRc
}
"""


def child_env(**extra) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (SRC, env.get("PYTHONPATH", "")) if p)
    env.update({k: str(v) for k, v in extra.items()})
    return env


def wait_for(cond, timeout: float = 20.0, step: float = 0.05, what: str = "condition"):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError(f"timed out waiting for {what}")


def run_py(tmp_path, name: str, code: str, *args, env: dict | None = None, **kw):
    """Run a helper script to its end: CompletedProcess (bytes)."""
    script = tmp_path / name
    script.write_text(code, encoding="ascii")
    return subprocess.run([sys.executable, "-u", str(script), *map(str, args)],
                          env=child_env(**(env or {})), capture_output=True, timeout=120, **kw)


class Holders:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.procs: list[subprocess.Popen] = []

    def start(self, seconds: float = 60.0, rc: int = 0, kind: str = "run",
              label: str = "Small map: t", pose: tuple[str, bool] | None = None,
              wait: bool = True, env: dict | None = None,
              stdout=subprocess.DEVNULL) -> subprocess.Popen:
        script = self.tmp / "holder.py"
        script.write_text(HOLDER, encoding="ascii")
        stop = self.tmp / f"holder-stop-{len(self.procs)}"
        argv = [sys.executable, "-u", str(script), str(stop), str(seconds), str(rc), kind, label]
        if pose:
            argv += [pose[0], "1" if pose[1] else "0"]
        p = subprocess.Popen(argv, env=child_env(**(env or {})), stdout=stdout,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        p.stop_file = stop
        self.procs.append(p)
        if wait:
            def up():
                rec = runlock.current()[1]
                if rec and pose and rec.get("host") != pose[0]:
                    return None
                return rec
            p.rec = wait_for(up, what="the holder to take the lock")
        return p

    def start_ps(self, seconds: float = 60.0, mode: str = "ok", world: str = "w",
                 args: tuple = (), launch: str = "file", wait: bool = True,
                 env: dict | None = None, stdout=subprocess.DEVNULL) -> subprocess.Popen:
        """Start the PowerShell stand-in for a build script. launch "file":
        its own PowerShell (powershell -File). "window": as if typed in a
        PowerShell that has other things to do (the script is not named on
        the command line)."""
        script = self.tmp / "holder.ps1"
        script.write_text(PS_HOLDER, encoding="ascii")
        stop = self.tmp / f"holder-stop-{len(self.procs)}"
        params = ["-Tools", TOOLS, "-StopFile", str(stop), "-Seconds", str(seconds),
                  "-Mode", mode, "-World", world, *map(str, args)]
        if launch == "file":
            argv = [PS, *PS_ARGS, "-File", str(script), *params]
        else:
            quoted = " ".join(a if a.startswith("-") else "'" + a.replace("'", "''") + "'"
                              for a in params)
            argv = [PS, *PS_ARGS, "-Command",
                    f"& (Join-Path '{self.tmp}' ('hol' + 'der.ps1')) {quoted}; exit $LASTEXITCODE"]
        p = subprocess.Popen(argv, env=child_env(**(env or {})), stdout=stdout,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        p.stop_file = stop
        self.procs.append(p)
        if wait:
            def up():
                rec = runlock.current()[1]
                return rec if rec and rec.get("pid") == p.pid else None
            p.rec = wait_for(up, timeout=60, what="the script to take the lock")
        return p

    def finish(self, p: subprocess.Popen) -> int:
        p.stop_file.write_text("stop")
        return p.wait(timeout=30)

    def close(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
        # A killed launcher's child lets go of the lock a moment later.
        try:
            wait_for(lambda: not runlock.probe(), timeout=10, what="the lock to be free")
        except (AssertionError, RuntimeError):
            pass
