"""One build per PC, the PowerShell half (enfusion/tools/RunLock.ps1): the
Workbench scripts take the same lock and write the same records as
biome_brain/runlock.py. Run in Windows PowerShell against real processes, in
the test's own state folder (conftest.py). Nothing here reaches Workbench: the
real Build-EnfusionMap.ps1 is only run where it stops before its first step,
everything else uses a stand-in with the same frame (lockhelp.PS_HOLDER).
Skipped where there is no PowerShell."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest

from biome_brain import runlock
from biome_brain.webgui import server as srv
from lockhelp import PS, PS_ARGS, TOOLS, child_env, wait_for

pytestmark = pytest.mark.skipif(PS is None or os.name != "nt",
                                reason="needs Windows PowerShell")
RUNLOCK = os.path.join(TOOLS, "RunLock.ps1")
BUILD = os.path.join(TOOLS, "Build-EnfusionMap.ps1")
REMOVE = os.path.join(TOOLS, "Remove-BiomeBrainImport.ps1")
LAYER = 'SCR_Thing own {\n coords 1 2 3\n}\nSplineShapeEntity BB_Road_1 {\n coords 0 0 0\n}\n'


def _ps(script: str, **env) -> subprocess.CompletedProcess:
    """Run PowerShell code with RunLock.ps1 loaded."""
    # Never run the real Build-EnfusionMap.ps1 here past its "already holds an
    # import" check: its next steps talk to whatever Workbench is open on this
    # PC. So it is only ever given a world with an import and no -Update or
    # -Resume: if the lock failed to stop it, that check still does.
    head = f"$ErrorActionPreference = 'Stop'\n. '{RUNLOCK}'\n"
    return subprocess.run([PS, *PS_ARGS, "-Command", head + script], env=child_env(**env),
                          capture_output=True, encoding="oem", errors="replace", timeout=120)


def _file(path: str, *args, **env) -> subprocess.CompletedProcess:
    return subprocess.run([PS, *PS_ARGS, "-File", path, *map(str, args)], env=child_env(**env),
                          capture_output=True, encoding="oem", errors="replace", timeout=180)


def _ends() -> list[dict]:
    return runlock.list_ended()


def _free() -> bool:
    return not runlock.probe()


def _log(rec: dict) -> str:
    """The run's log so far ("" until the script has made the file)."""
    try:
        return open(rec["log_path"], encoding="utf-8-sig").read()
    except FileNotFoundError:
        return ""


def _addon(tmp_path, layer: str | None = LAYER):
    """A bundle and an addon with a world "w" (and an import in it)."""
    bundle = tmp_path / "bundle"
    bundle.mkdir(exist_ok=True)
    (bundle / "heightmap.asc").write_text("ncols 4\nnrows 4\nxllcorner 0\nyllcorner 0\n"
                                          "cellsize 2\nNODATA_value -9999\n")
    addon = tmp_path / "addon"
    (addon / "w_Layers").mkdir(parents=True, exist_ok=True)
    (addon / "addon.gproj").write_text("")
    if layer is not None:
        (addon / "w_Layers" / "default.layer").write_text(layer)
    return bundle, addon


# -------------------------------------------------------------------------
# the lock, both ways round
# -------------------------------------------------------------------------
def test_python_holds_and_the_scripts_are_refused(tmp_path, holders):
    bundle, addon = _addon(tmp_path)
    before = (addon / "w_Layers" / "default.layer").read_bytes()
    p = holders.start(label="Big map: point-sur-20k", kind="run_full")
    want = runlock.busy_message(p.rec, None).splitlines()

    r = _file(BUILD, "-Bundle", bundle, "-AddonDir", addon, "-World", "w")
    assert r.returncode == 75, r.stdout + r.stderr
    got = r.stdout.splitlines()
    # the same words as `biome-brain` prints (the "ago" may be a second on)
    assert [ln for ln in got if "Started:" not in ln] == [ln for ln in want if "Started:" not in ln]
    assert re.search(r"^  Started: \d\d:\d\d \(\d+ s ago\), from the command line$", r.stdout, re.M)
    assert not (addon / "source").exists() and not (addon / "Scripts").exists()

    r = _file(REMOVE, "-AddonDir", addon, "-World", "w", "-NoBackup")
    assert r.returncode == 75 and "  What:    Big map: point-sur-20k" in r.stdout
    assert (addon / "w_Layers" / "default.layer").read_bytes() == before

    # -WhatIf changes nothing, so it runs at any time
    r = _file(REMOVE, "-AddonDir", addon, "-World", "w", "-WhatIf")
    assert r.returncode == 0 and "1 roads" in r.stdout and "would be removed" in r.stdout
    assert (addon / "w_Layers" / "default.layer").read_bytes() == before

    # the functions say the same as runlock.py
    r = _ps("Write-Output ('BUSY=' + (Test-BBBusy)); $r = Read-BBRun\n"
            "Write-Output ('RUN=' + $r.run_id + '|' + $r.label + '|' + $r.host)")
    assert r.returncode == 0, r.stderr
    assert "BUSY=True" in r.stdout
    assert f"RUN={p.rec['run_id']}|Big map: point-sur-20k|python" in r.stdout

    # the refused starts left no trace; the holder is still the one build
    assert runlock.current()[1]["run_id"] == p.rec["run_id"] and _ends() == []
    assert holders.finish(p) == 0
    r = _ps("Write-Output ('BUSY=' + (Test-BBBusy))")
    assert "BUSY=False" in r.stdout


def test_powershell_holds_and_python_is_refused(tmp_path, holders):
    world = "w\u00f6rld"
    p = holders.start_ps(world=world, args=("-TileSize", 1024, "-Resume"),
                         env={"HOLDER_OUT": str(tmp_path / "addons" / "my addon")})
    rec = p.rec
    rid = rec["run_id"]
    assert rec["v"] == 1 and re.fullmatch(r"[0-9a-f]{12}", rid)
    assert rec["kind"] == "workbench_build" and rec["label"] == f"Workbench: {world} (resume)"
    assert rec["started_by"] == "command_line" and rec["host"] == "powershell"
    assert rec["dedicated"] is True and rec["pid"] == p.pid
    # the same start time runlock.py reads: Stop goes by pid plus this
    assert rec["pid_token"] == runlock.pid_token(p.pid)
    assert runlock.pid_alive(rec["pid"], rec["pid_token"]) is True
    assert isinstance(rec["started"], int) and abs(rec["started"] - int(__import__("time").time())) < 60
    assert rec["log_path"] == os.path.join(runlock.log_dir(), rid + ".log")
    assert rec["log_format"] == "transcript" and srv.record_log(rec) == rec["log_path"]
    assert rec["cmd"][0] == str(tmp_path / "holder.ps1")
    assert rec["cmd"][rec["cmd"].index("-TileSize") + 1] == "1024" and "-Resume" in rec["cmd"]
    assert rec["cmd"][rec["cmd"].index("-World") + 1] == world
    assert (rec["bundle"], rec["addon"], rec["world"], rec["profile"]) == ("b", "my addon", world, "")
    assert rec["out_dir"] == str(tmp_path / "addons" / "my addon")
    # the file itself: UTF-8, no BOM, plain ASCII (the world name escaped)
    raw = open(os.path.join(runlock.state_dir(), "build.json"), "rb").read()
    assert raw[:1] == b"{" and max(raw) < 128 and b"w\\u00f6rld" in raw

    # Python is refused, with the script's label
    assert runlock.probe() and runlock.acquire("run", "Small map: t") is None
    r = subprocess.run([sys.executable, "-m", "biome_brain.cli", "trees", str(tmp_path)],
                       env=child_env(PYTHONIOENCODING="utf-8"), capture_output=True, timeout=120)
    err = r.stderr.decode("utf-8")
    assert r.returncode == runlock.BUSY_RC, err
    assert f"  What:    Workbench: {world} (resume)" in err and f"  Log:     {rec['log_path']}" in err
    st = runlock.status()
    assert st["busy"] and st["run"]["run_id"] == rid

    # the log is there while it runs: the two "$" lines first, then the output
    def lines():
        tx = srv.TranscriptFilter()
        return [ln for raw_ln in _log(rec).splitlines() for ln in tx.feed(raw_ln)]
    wait_for(lambda: "tick 2" in lines(), what="the log to grow")
    live = lines()
    assert live[0] == f"$ Workbench: {world} (resume)"
    assert live[1].startswith("$ " + str(tmp_path / "holder.ps1")) and " -TileSize 1024" in live[1]
    assert live[2:6] == ["holder up", "", "== step one", "tick 0"]
    assert not any("Username" in ln or "Machine:" in ln or "*****" in ln for ln in live)

    assert holders.finish(p) == 0
    wait_for(_free, what="the lock to be free")
    end = runlock.read_end(rid)
    assert end["rc"] == 0 and end["cancelled"] is False and end["ended"] >= rec["started"]
    assert {k: end[k] for k in rec} == rec
    assert runlock.read_sidecar() is None and runlock.current() == (False, None)
    out = lines()
    assert out[-1] == "holder out" and not any("transcript" in ln for ln in out)
    assert runlock.status()["last"]["run_id"] == rid
    # and Python can build again at once
    assert runlock.acquire("run", "Small map: t") is not None
    runlock.release(0)


def test_two_scripts_at_once_one_wins(holders):
    ps = [holders.start_ps(wait=False, stdout=subprocess.PIPE) for _ in range(4)]
    wait_for(lambda: sum(p.poll() is not None for p in ps) == 3, timeout=120,
             what="three of the four to be refused")
    (winner,) = [p for p in ps if p.poll() is None]
    assert holders.finish(winner) == 0
    assert sorted(p.wait(timeout=30) for p in ps) == [0, 75, 75, 75]
    outs = [p.stdout.read().decode("utf-8", "replace") for p in ps]
    assert sum("holder out" in o for o in outs) == 1
    assert sum("Biome Brain is already running a build on this PC." in o for o in outs) == 3
    ends = _ends()
    assert len(ends) == 1 and ends[0]["rc"] == 0 and _free()


# -------------------------------------------------------------------------
# every way out gives the lock back
# -------------------------------------------------------------------------
@pytest.mark.parametrize("mode, text", [("throw", "!! it broke in w"), ("cmdlet", "!! Cannot find path")])
def test_an_error_gives_rc_1_a_line_in_the_log_and_a_free_lock(holders, mode, text):
    p = holders.start_ps(seconds=0.3, mode=mode, wait=False, stdout=subprocess.PIPE)
    assert p.wait(timeout=120) == 1
    out = p.stdout.read().decode("utf-8", "replace")
    assert text in out and "TRAP" in out and "holder out" not in out
    assert _free() and runlock.read_sidecar() is None
    (end,) = _ends()
    assert end["rc"] == 1 and end["cancelled"] is False
    log = open(end["log_path"], encoding="utf-8-sig").read()
    assert text in log and "holder up" in log


def test_a_killed_script_never_blocks_the_pc(holders):
    p = holders.start_ps()
    rid = p.rec["run_id"]
    p.kill()
    p.wait(timeout=30)
    wait_for(_free, what="the lock of a killed script to be free")
    assert runlock.read_sidecar()["run_id"] == rid          # its record stayed behind
    # PowerShell reads that as "nothing is running" and closes the record
    r = _ps("Write-Output ('BUSY=' + (Test-BBBusy)); Write-Output ('RUN=' + [bool](Read-BBRun))")
    assert r.returncode == 0 and "BUSY=False" in r.stdout and "RUN=False" in r.stdout, r.stdout + r.stderr
    end = runlock.read_end(rid)
    assert end["rc"] is None and end["cancelled"] is False
    # the next build starts at once, and a later "stopped" may still replace "not known"
    p2 = holders.start_ps(seconds=0.2, wait=False)
    assert p2.wait(timeout=120) == 0
    assert [e["rc"] for e in _ends()] == [0, None]
    r = _ps(f"$r = Read-BBEnd '{rid}'; Write-Output ('W=' + (Write-BBEnd $r 1 $true)); "
            f"Write-Output ('W2=' + (Write-BBEnd $r 0 $false))")
    assert "W=True" in r.stdout and "W2=False" in r.stdout
    end = runlock.read_end(rid)
    assert end["rc"] == 1 and end["cancelled"] is True and end["label"] == "Workbench: w"


def test_a_stale_record_is_replaced(holders):
    state = runlock.state_dir()
    os.makedirs(state, exist_ok=True)
    # a build that died with the PC (a reboot): its record names a pid that
    # now belongs to another program
    dead = {"v": 1, "run_id": "d" * 12, "kind": "run_full", "label": "Big map: caf\u00e9",
            "started_by": "command_line", "host": "python", "dedicated": True,
            "pid": os.getpid(), "pid_token": "1", "started": 1_700_000_000,
            "cmd": ["biome-brain", "run-full", "p.yaml"], "cwd": "C:\\x",
            "log_path": os.path.join(state, "logs", "d" * 12 + ".log"), "log_format": "plain",
            "out_dir": "", "profile": "", "bundle": "", "addon": "", "world": ""}
    runlock.write_json(os.path.join(state, "build.json"), dead)
    p = holders.start_ps(seconds=30)
    assert p.rec["run_id"] != "d" * 12                      # ours went in over it
    end = runlock.read_end("d" * 12)
    assert end["rc"] is None and end["label"] == "Big map: caf\u00e9"   # read and written back whole
    assert end["cmd"] == dead["cmd"] and end["started"] == dead["started"]
    assert holders.finish(p) == 0

    # held, but the record on disk is not the holder's (or is no record at
    # all): "a build that is just starting", never the dead run's name
    assert runlock.acquire("run", "Small map: t") is not None
    try:
        for junk in (json.dumps(dead), "{ not json", "[1, 2]", ""):
            with open(os.path.join(state, "build.json"), "w", encoding="utf-8") as f:
                f.write(junk)
            r = _ps("Write-Output ('BUSY=' + (Test-BBBusy)); Write-Output ('RUN=' + [bool](Read-BBRun))\n"
                    "Write-Output (Format-BBBusy)")
            assert r.returncode == 0, r.stderr
            assert "BUSY=True" in r.stdout and "RUN=False" in r.stdout
            assert "  What:    a build that is just starting" in r.stdout
            assert "caf" not in r.stdout
        p2 = holders.start_ps(wait=False, stdout=subprocess.PIPE)
        assert p2.wait(timeout=120) == 75
    finally:
        runlock.release(0)


def test_ctrl_c_is_recorded_as_stopped(tmp_path, holders):
    # Ctrl+C stops the pipeline: no catch runs, only finally. A script run in
    # a second runspace and stopped is the same thing without a keyboard.
    script = tmp_path / "holder.ps1"
    from lockhelp import PS_HOLDER
    script.write_text(PS_HOLDER, encoding="ascii")
    r = _ps(f"""
$ps = [PowerShell]::Create()
[void]$ps.AddScript("& '{script}' -Tools '{TOOLS}' -StopFile '{tmp_path / 'never'}' -Seconds 60")
$h = $ps.BeginInvoke()
$end = (Get-Date).AddSeconds(60)
while (-not (Read-BBRun) -and (Get-Date) -lt $end) {{ Start-Sleep -Milliseconds 100 }}
$run = Read-BBRun
Write-Output ('HELD=' + $run.run_id + '|' + $run.dedicated)
Start-Sleep -Milliseconds 500
$ps.Stop()
Write-Output ('BUSY=' + (Test-BBBusy))
Write-Output ('INFO=' + (($ps.Streams.Information | ForEach-Object {{ "$_" }}) -join '|'))
""")
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"HELD=([0-9a-f]{12})\|False", r.stdout)
    assert m, r.stdout
    assert "BUSY=False" in r.stdout
    assert "holder up" in r.stdout and "tick 1" in r.stdout
    assert "holder out" not in r.stdout and "!!" not in r.stdout
    end = runlock.read_end(m.group(1))
    assert end["cancelled"] is True and end["rc"] == 130
    assert runlock.read_sidecar() is None and _free()


def test_a_lock_the_script_never_got_hold_of_is_still_given_back(tmp_path):
    # Ctrl+C between Enter-BBRunLock and the script's "$bbRun =": the finally
    # has nothing to hand to Exit-BBRunLock, and the window must not keep the lock.
    lost = tmp_path / "lost.ps1"
    lost.write_text(r"""
param([string] $Tools)
$ErrorActionPreference = 'Stop'
. (Join-Path $Tools 'RunLock.ps1')
$bbRun = $null
try {
    [void](Enter-BBRunLock -Kind 'run' -Label 'lost' -ScriptPath $PSCommandPath)
    Write-Host ('HELD=' + (Test-BBBusy))
} finally { Exit-BBRunLock $bbRun -1 }
Write-Host ('AFTER=' + (Test-BBBusy))
""", encoding="ascii")
    r = _file(str(lost), "-Tools", TOOLS)
    assert r.returncode == 0 and "HELD=True" in r.stdout and "AFTER=False" in r.stdout, r.stdout + r.stderr
    (end,) = _ends()
    assert end["label"] == "lost" and end["cancelled"] is True and end["rc"] == 130
    assert _free() and runlock.read_sidecar() is None


def test_a_script_called_by_the_holder_skips_the_lock(tmp_path, holders):
    inner = tmp_path / "inner.ps1"
    inner.write_text(r"""
param([string] $Tools)
$ErrorActionPreference = 'Stop'
. (Join-Path $Tools 'RunLock.ps1')
$bbRun = $null; $bbRc = -1
try {
    $bbRun = Enter-BBRunLock -Kind 'remove_import' -Label 'Remove import: w' -ScriptPath $PSCommandPath
    if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host 'INNER=busy'; exit 75 }
    Write-Host ('INNER=' + $(if ($null -eq $bbRun) { 'nested' } else { 'own lock' }))
    $bbRc = 0
} finally { Exit-BBRunLock $bbRun $bbRc }
Write-Host ('AFTER=' + (Read-BBRun).kind)
""", encoding="ascii")
    p = holders.start_ps(seconds=0.3, mode="nested", args=("-Inner", inner), wait=False,
                         stdout=subprocess.PIPE)
    assert p.wait(timeout=120) == 0
    out = p.stdout.read().decode("utf-8", "replace")
    # it carried on under the caller's lock, and left that lock alone
    assert "INNER=nested" in out and "AFTER=workbench_build" in out and "holder out" in out
    (end,) = _ends()
    assert end["kind"] == "workbench_build" and end["rc"] == 0
    # run on its own it takes the lock itself
    r = _file(str(inner), "-Tools", TOOLS)
    assert r.returncode == 0 and "INNER=own lock" in r.stdout, r.stdout + r.stderr
    assert [e["kind"] for e in _ends()] == ["remove_import", "workbench_build"]


def test_update_runs_remove_import_under_the_build_scripts_lock(tmp_path, holders):
    # Build-EnfusionMap.ps1 -Update calls Remove-BiomeBrainImport.ps1 while it
    # holds the lock: the real remove script, called the same way.
    bundle, addon = _addon(tmp_path)
    p = holders.start_ps(seconds=0.3, mode="update", wait=False, stdout=subprocess.PIPE,
                         env={"HOLDER_ADDON": str(addon)})
    assert p.wait(timeout=120) == 0
    out = p.stdout.read().decode("utf-8", "replace")
    assert "default.layer: 1 roads" in out and "Biome Brain is already running" not in out
    assert "AFTER=workbench_build" in out and "holder out" in out   # still the caller's lock
    assert "BB_Road_1" not in (addon / "w_Layers" / "default.layer").read_text()
    (end,) = _ends()                                    # one run: the build, not the remove
    assert end["kind"] == "workbench_build" and end["rc"] == 0
    assert "default.layer: 1 roads" in _log(end)
    assert _free() and runlock.read_sidecar() is None
    # and when the remove fails there, the build fails once, with one "!!" line
    (addon / "w_Layers" / "default.layer").write_text(LAYER + "{\n")
    p = holders.start_ps(seconds=0.3, mode="update", wait=False, stdout=subprocess.PIPE,
                         env={"HOLDER_ADDON": str(addon)})
    assert p.wait(timeout=120) == 1
    out = p.stdout.read().decode("utf-8", "replace")
    assert out.count("!! ") == 1 and "braces do not balance" in out
    assert [(e["kind"], e["rc"]) for e in _ends()] == [("workbench_build", 1), ("workbench_build", 0)]
    assert _free() and runlock.read_sidecar() is None


def test_one_window_many_runs(tmp_path):
    # What can go wrong in a PowerShell window that stays open: a lock handle
    # left behind by a run that never reached its end, a script that was
    # dot-sourced, a busy answer. The next run in that window must still take
    # the lock properly, and the window must not keep the PC blocked.
    from lockhelp import PS_HOLDER
    script = tmp_path / "holder.ps1"
    script.write_text(PS_HOLDER, encoding="ascii")
    go = f"'{script}' -Tools '{TOOLS}' -StopFile '{tmp_path / 'never'}' -Seconds 0.2"
    r = _ps(f"""
$left = Enter-BBRunLock -Kind 'run' -Label 'left behind' -ScriptPath 'C:\\gone.ps1'
Write-Output ('LEFT=' + $left.Rec.run_id)
Remove-Variable left
& {go}
Write-Output ('A=' + $LASTEXITCODE + '|' + (Test-BBBusy))
. {go}
Write-Output ('B=' + (Test-BBBusy) + '|' + $bbRc)
& {go} -Mode throw
""")
    assert r.returncode == 1, r.stdout + r.stderr
    left = re.search(r"LEFT=([0-9a-f]{12})", r.stdout).group(1)
    assert "A=|False" in r.stdout and "B=False|0" in r.stdout
    assert r.stdout.count("holder up") == 3 and "!! it broke in w" in r.stdout
    ends = _ends()
    assert [(e["label"], e["rc"]) for e in ends] == [("Workbench: w", 1), ("Workbench: w", 0),
                                                     ("Workbench: w", 0), ("left behind", None)]
    assert ends[-1]["run_id"] == left and len({e["run_id"] for e in ends}) == 4
    assert _free() and runlock.read_sidecar() is None


def test_a_program_the_script_started_does_not_keep_the_lock(tmp_path, holders):
    # Build-EnfusionMap.ps1 starts Workbench, which stays open after the build.
    with open(tmp_path / "out.txt", "wb") as f:     # a file: the child may keep a pipe open
        p = holders.start_ps(seconds=0.5, mode="child", wait=False, stdout=f,
                             env={"HOLDER_CHILD": sys.executable})
        assert p.wait(timeout=120) == 0
    child = int(re.search(r"CHILD=(\d+)", (tmp_path / "out.txt").read_text("utf-8", "replace")).group(1))
    token = runlock.pid_token(child)
    try:
        assert token and runlock.pid_alive(child, token) is True      # it lives on
        assert _free() and runlock.acquire("run", "Small map: t") is not None
        runlock.release(0)
    finally:
        if token:
            runlock.kill_process(child, token)                        # ours: started above


def test_a_window_is_never_dedicated(holders):
    p = holders.start_ps(launch="window")
    assert p.rec["host"] == "powershell" and p.rec["dedicated"] is False
    assert p.rec["pid"] == p.pid
    assert holders.finish(p) == 0
    assert runlock.read_end(p.rec["run_id"])["rc"] == 0


# -------------------------------------------------------------------------
# a build the GUI starts is one run
# -------------------------------------------------------------------------
def test_a_gui_child_runs_under_the_guis_run_id(holders):
    gui_env = {"BIOME_BRAIN_RUN_ID": "abcdef012345", "BIOME_BRAIN_ORIGIN": "gui",
               "BIOME_BRAIN_LABEL": "Workbench build: b -> a / w\u00f6rld"}
    p = holders.start_ps(seconds=30, env=gui_env)
    rec = p.rec
    assert rec["run_id"] == "abcdef012345" and rec["started_by"] == "gui"
    assert rec["label"] == "Workbench build: b -> a / w\u00f6rld"
    # it still writes its own log, so the build outlives the GUI server
    assert rec["log_path"] == os.path.join(runlock.log_dir(), "abcdef012345.log")
    wait_for(lambda: "tick 1" in _log(rec), what="the log to grow")
    assert holders.finish(p) == 0
    assert runlock.read_end("abcdef012345")["rc"] == 0
    # an id that has ended is never used again; and the id alone is not enough
    p = holders.start_ps(seconds=0.2, env=gui_env, wait=False)
    assert p.wait(timeout=120) == 0
    p = holders.start_ps(seconds=0.2, wait=False,
                         env={"BIOME_BRAIN_RUN_ID": "0123456789ab", "BIOME_BRAIN_LABEL": "x"})
    assert p.wait(timeout=120) == 0
    ends = _ends()
    assert len(ends) == 3 and len({e["run_id"] for e in ends}) == 3
    assert [e["started_by"] for e in ends[:2]] == ["command_line"] * 2
    assert [e["label"] for e in ends[:2]] == ["Workbench: w"] * 2
    assert "0123456789ab" not in {e["run_id"] for e in ends}


def test_a_log_that_cannot_be_written_costs_the_log_not_the_build(holders):
    os.makedirs(os.path.join(runlock.log_dir(), "abcdef012345.log"))    # a folder in its place
    p = holders.start_ps(seconds=0.3, wait=False, stdout=subprocess.PIPE,
                         env={"BIOME_BRAIN_RUN_ID": "abcdef012345", "BIOME_BRAIN_ORIGIN": "gui"})
    assert p.wait(timeout=120) == 0
    out = p.stdout.read().decode("utf-8", "replace")
    assert "(this build has no log file: " in out and "holder out" in out
    assert runlock.read_end("abcdef012345")["rc"] == 0 and _free()


def test_a_state_folder_with_brackets_in_its_name_still_gets_a_log(tmp_path, monkeypatch, holders):
    # [ and ] are wildcards to Start-Transcript -Path: with a user name such
    # as "me [work]" the build ran, but the GUI had no log to show.
    monkeypatch.setenv(runlock.STATE_ENV, str(tmp_path / "st [x] \u00e9t\u00e9"))
    p = holders.start_ps(seconds=0.5, wait=False, stdout=subprocess.PIPE)
    assert p.wait(timeout=120) == 0
    out = p.stdout.read().decode("utf-8", "replace")
    assert "this build has no log file" not in out and "holder out" in out
    (end,) = _ends()
    assert end["rc"] == 0 and "[x]" in end["log_path"]
    log = open(end["log_path"], encoding="utf-8-sig").read().splitlines()
    assert log[0] == "$ Workbench: w" and "holder up" in log and "holder out" in log
    assert any(ln.startswith("tick ") for ln in log)
    # the GUI reads it like any other script log
    run = srv.ExternalRun(srv.App(str(tmp_path), str(tmp_path), str(tmp_path / "out"),
                                  str(tmp_path / "up"), engine_python=sys.executable,
                                  addons_root=str(tmp_path / "addons")), end, live=False)
    lines = run.snapshot(0)
    assert lines[0] == "$ Workbench: w" and "holder out" in lines and "*" * 22 not in lines


@pytest.mark.parametrize("broken", ["state is a file", "build.json is a folder",
                                    "build.lock is a folder"])
def test_a_state_folder_that_cannot_be_used_is_said_plainly(tmp_path, monkeypatch, holders, broken):
    state = tmp_path / "state"
    if broken == "state is a file":
        state.write_text("not a folder")
    else:
        (state / broken.split()[0]).mkdir(parents=True)
    p = holders.start_ps(seconds=0.2, wait=False, stdout=subprocess.PIPE)
    assert p.wait(timeout=120) == 1
    out = " ".join(p.stdout.read().decode("utf-8", "replace").split())
    # the words `biome-brain` uses, with the way out; no raw .NET text
    assert f"!! Biome Brain could not use its state folder ({state}): " in out
    assert "Set BIOME_BRAIN_STATE_DIR to a folder you can write to, then try again." in out
    assert "Exception calling" not in out and "holder up" not in out
    if broken != "state is a file":
        assert _free() and _ends() == []           # nothing stays held
    # Python says the same thing in the same case
    r = subprocess.run([sys.executable, "-c",
                        "import sys\nfrom biome_brain import runlock\n"
                        "sys.exit(runlock.locked_run('run', 'x', lambda: 0, cmd=['x']))"],
                       env=child_env(), capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "Biome Brain could not use its state folder" in r.stderr
    assert "Set BIOME_BRAIN_STATE_DIR to a folder you can write to, then try again." in r.stderr


def test_a_relative_state_folder_is_the_same_folder_as_pythons(tmp_path, monkeypatch):
    # Not one lock per working folder: a value that is not a full path is
    # taken from the home folder, by both halves alike.
    home = tmp_path / "home"
    for d in ("home", "a", "b"):
        (tmp_path / d).mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    values = ["relstate", os.path.join("sub", "..", "st"), "~", "~/x/state", "~\\y",
              "\\rooted\\state", "/rooted/state", str(tmp_path / "full"), ".\\dot"]
    for cwd in ("a", "b"):
        monkeypatch.chdir(tmp_path / cwd)
        want = []
        for v in values:
            monkeypatch.setenv(runlock.STATE_ENV, v)
            want.append(runlock.state_dir())
        monkeypatch.setenv(runlock.STATE_ENV, "unused")
        r = _ps("\n".join(f"$env:BIOME_BRAIN_STATE_DIR = '{v}'; Write-Output ('DIR=' + (Get-BBStateDir))"
                          for v in values))
        assert r.returncode == 0, r.stderr
        got = [ln[4:] for ln in r.stdout.splitlines() if ln.startswith("DIR=")]
        assert got == want, cwd
        assert want[0] == str(home / "relstate") and want[2] == str(home)
        assert want[7] == str(tmp_path / "full") and want[8] == str(home / "dot")
    # and so one script in folder a blocks one in folder b
    monkeypatch.setenv(runlock.STATE_ENV, "relstate")
    monkeypatch.chdir(tmp_path / "a")
    rec = runlock.acquire("run", "in a", ["x"])
    try:
        monkeypatch.chdir(tmp_path / "b")
        r = _ps("Set-Location -LiteralPath '" + str(tmp_path / "b") + "'\n"
                "$r = Enter-BBRunLock -Kind 'workbench_build' -Label 'in b'\n"
                "Write-Output ('GOT=' + $r)\nWrite-Output (Format-BBBusy)")
        assert "GOT=busy" in r.stdout and "What:    in a" in r.stdout, r.stdout + r.stderr
    finally:
        runlock.release(0)
    assert not (tmp_path / "b" / "relstate").exists()


def test_ended_not_known_how_never_lands_on_top_of_stopped(tmp_path):
    # As in test_runlock.py: "stopped" is written between another program's
    # look ("no end record yet") and its write of "ended, not known how".
    os.makedirs(os.path.join(runlock.state_dir(), "runs"))
    path = os.path.join(runlock.state_dir(), "runs", "c" * 12 + ".json")
    r = _ps(f"""
$rec = @{{ v = 1; run_id = '{'c' * 12}'; kind = 'run'; label = 'stopped one' }}
$real = ${{function:Read-BBEnd}}
$global:raced = $false
function Read-BBEnd($RunId) {{
    if (-not $global:raced) {{
        $global:raced = $true
        Write-Output ('STOP=' + (Write-BBEnd $rec 1 $true)) | Out-Host
        return $null                       # what the slow writer saw before
    }}
    & $real $RunId
}}
Write-Output ('NULL=' + (Write-BBEnd $rec $null))
Write-Output ('AGAIN=' + (Write-BBEnd $rec $null))
$rec2 = @{{ v = 1; run_id = '{'d' * 12}'; kind = 'run'; label = 'died' }}
Write-Output ('FIRST=' + (Write-BBEnd $rec2 $null))
Write-Output ('KNOWS=' + (Write-BBEnd $rec2 1 $true))
Write-Output ('NEW1=' + (Write-BBJson '{tmp_path / 'n.json'}' @{{ a = 1 }} -OnlyNew))
Write-Output ('NEW2=' + (Write-BBJson '{tmp_path / 'n.json'}' @{{ a = 2 }} -OnlyNew))
""")
    assert r.returncode == 0, r.stderr
    for want in ("STOP=True", "NULL=False", "AGAIN=False", "FIRST=True", "KNOWS=True",
                 "NEW1=True", "NEW2=False"):
        assert want in r.stdout, r.stdout
    end = runlock.read_json(path)
    assert (end["rc"], end["cancelled"]) == (1, True)
    end = runlock.read_end("d" * 12)
    assert (end["rc"], end["cancelled"]) == (1, True)
    assert runlock.read_json(str(tmp_path / "n.json")) == {"a": 1}
    left = os.listdir(tmp_path) + os.listdir(os.path.join(runlock.state_dir(), "runs"))
    assert [fn for fn in left if fn.endswith(".tmp")] == []


def test_a_record_with_numbers_nobody_can_use_still_gives_the_busy_message(holders):
    p = holders.start(label="Big map: odd")
    with open(os.path.join(runlock.state_dir(), "build.json"), "w") as f:
        f.write('{"run_id": "aaaaaaaaaaa7", "pid": 1e999, "pid_token": "1", "started": 1e999, '
                '"label": "odd"}')
    q = holders.start_ps(seconds=0.2, wait=False, stdout=subprocess.PIPE)
    assert q.wait(timeout=120) == 75
    out = q.stdout.read().decode("utf-8", "replace")
    assert "Biome Brain is already running a build on this PC." in out and "!!" not in out
    r = _ps("""
Write-Output (Format-BBBusy -Run ([pscustomobject]@{ label = 'odd'; started = 1e300; pid = 1e300 }) -GuiUrl '')
Write-Output (Format-BBBusy -Run ([pscustomobject]@{ label = 'odd2'; started = 'soon' }) -GuiUrl '')
Write-Output (Format-BBBusy -Run ([pscustomobject]@{ label = 'odd3'; started = [double]::PositiveInfinity }) -GuiUrl '')
""")
    assert r.returncode == 0, r.stderr
    for what in ("odd", "odd2", "odd3"):
        assert f"  What:    {what}\n" in r.stdout.replace("\r\n", "\n")
    assert r.stdout.count("Only one build can run at a time.") == 3
    assert holders.finish(p) == 0


# -------------------------------------------------------------------------
# the real scripts, as far as they go without Workbench
# -------------------------------------------------------------------------
def test_remove_import_on_its_own_is_a_run(tmp_path):
    bundle, addon = _addon(tmp_path, layer=None)
    # nothing to do: no lock, no run
    r = _file(REMOVE, "-AddonDir", addon, "-World", "w")
    assert r.returncode == 0 and "no Biome Brain import" in r.stdout and _ends() == []
    (addon / "w_Layers" / "default.layer").write_text(LAYER)
    r = _file(REMOVE, "-AddonDir", addon, "-World", "w", "-WhatIf")
    assert r.returncode == 0 and _ends() == []
    r = _file(REMOVE, "-AddonDir", addon, "-World", "w", "-BackupRoot", tmp_path / "bak")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "BB_Road_1" not in (addon / "w_Layers" / "default.layer").read_text()
    (end,) = _ends()
    assert end["kind"] == "remove_import" and end["label"] == "Remove import: w"
    assert end["rc"] == 0 and end["host"] == "powershell" and end["dedicated"] is True
    assert (end["addon"], end["world"], end["out_dir"]) == ("addon", "w", str(addon))
    assert end["cmd"][0] == REMOVE and "-BackupRoot" in end["cmd"]
    log = open(end["log_path"], encoding="utf-8-sig").read().splitlines()
    assert log[0] == "$ Remove import: w" and log[1].startswith("$ " + REMOVE)
    assert any(ln.startswith("default.layer: 1 roads") for ln in log)
    assert _free() and runlock.read_sidecar() is None
    # an error inside it: rc 1, the reason in the log, the lock free
    (addon / "w_Layers" / "default.layer").write_text(LAYER + "{\n")
    r = _file(REMOVE, "-AddonDir", addon, "-World", "w", "-NoBackup")
    assert r.returncode == 1 and "braces do not balance" in r.stdout + r.stderr
    end = _ends()[0]
    assert end["rc"] == 1 and "!! " in open(end["log_path"], encoding="utf-8-sig").read()
    assert _free() and runlock.read_sidecar() is None


def test_build_script_records_a_refused_world_and_frees_the_lock(tmp_path):
    bundle, addon = _addon(tmp_path)
    # wrong flags: stopped before the lock, so no run at all
    r = _file(BUILD, "-Bundle", bundle, "-AddonDir", addon, "-World", "w", "-Update", "-Resume")
    assert r.returncode == 1 and "do not go together" in r.stdout + r.stderr and _ends() == []
    # a world that already holds an import: the first check inside the lock
    r = _file(BUILD, "-Bundle", bundle, "-AddonDir", addon, "-World", "w", "-TileSize", 1024)
    assert r.returncode == 1 and "-Update" in r.stdout + r.stderr
    (end,) = _ends()
    assert end["kind"] == "workbench_build" and end["label"] == "Workbench: w" and end["rc"] == 1
    assert (end["bundle"], end["addon"], end["world"]) == ("bundle", "addon", "w")
    assert end["out_dir"] == str(addon) and end["dedicated"] is True
    log = open(end["log_path"], encoding="utf-8-sig").read().splitlines()
    assert log[0] == "$ Workbench: w"
    # the line the GUI's progress reads the tile size from
    assert re.search(r"^\$ .*Build-EnfusionMap\.ps1 .* -TileSize 1024( |$)", log[1])
    assert any(ln.startswith("!! w in ") and "already holds a Biome Brain import" in ln for ln in log)
    assert _free() and runlock.read_sidecar() is None
    assert not (addon / "source").exists()                  # it never got to its first step


def test_scripts_parse_and_runlock_is_plain_ascii():
    assert max(open(RUNLOCK, "rb").read()) < 128            # PowerShell 5.1 reads it as ANSI
    r = _ps("\n".join(f"""
$err = $null
[System.Management.Automation.Language.Parser]::ParseFile('{p}', [ref]$null, [ref]$err) | Out-Null
$err | ForEach-Object {{ Write-Output ('PARSE: {os.path.basename(p)}: ' + $_.Message + ' line ' + $_.Extent.StartLineNumber) }}
""" for p in (RUNLOCK, BUILD, REMOVE)) + "\nWrite-Output 'PARSED'")
    assert r.returncode == 0, r.stderr
    assert "PARSE:" not in r.stdout and "PARSED" in r.stdout, r.stdout


def test_records_read_and_written_both_ways(tmp_path):
    # text PowerShell writes is read by Python as it was meant, and back
    rec = {"v": 1, "run_id": "a" * 12, "kind": "run", "label": 'Caf\u00e9 "x" \\ \u2713 \U0001f332\ttab',
           "started": 1_700_000_000, "pid": 4, "dedicated": True, "cmd": ["a b", ""], "n": None}
    runlock.write_json(str(tmp_path / "in.json"), rec)
    r = _ps(f"""
$r = Read-BBJson '{tmp_path / 'in.json'}'
Write-BBJson '{tmp_path / 'out.json'}' $r
Write-BBJson '{tmp_path / 'out.json'}' $r
Write-Output ('GONE=' + [bool](Read-BBJson '{tmp_path / 'missing.json'}'))
Write-Output ('DUR=' + (Format-BBDuration 59) + '|' + (Format-BBDuration 3599) + '|' + (Format-BBDuration 4320))
Write-Output (Format-BBBusy -Run $r -GuiUrl 'http://127.0.0.1:8713/')
""")
    assert r.returncode == 0, r.stderr
    raw = open(tmp_path / "out.json", "rb").read()
    assert max(raw) < 128 and not raw.startswith(b"\xef\xbb\xbf")
    assert runlock.read_json(str(tmp_path / "out.json")) == rec
    assert "GONE=False" in r.stdout and "DUR=59 s|59 min|1 h 12 min" in r.stdout
    assert "  Watch:   http://127.0.0.1:8713/" in r.stdout
    assert [fn for fn in os.listdir(tmp_path) if fn.endswith(".tmp")] == []
