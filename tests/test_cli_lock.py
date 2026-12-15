"""The CLI entry points and the one-build-per-PC lock: which commands take
it, exit code 75 and its message, `biome-brain status`, the wizard, and a
build the GUI starts (run id, label and origin from the environment)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from biome_brain import cli, runlock
from lockhelp import child_env, wait_for

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ended():
    return runlock.list_ended()


def args(**kw):
    base = dict(cmd=None, write=False, dry_run=False, bundle=False, limit_tiles=None, out="out")
    base.update(kw)
    return SimpleNamespace(**base)


# -------------------------------------------------------------------------
# which commands take the lock
# -------------------------------------------------------------------------
def test_lock_plan_covers_the_writing_commands(tmp_path):
    prof = tmp_path / "file-name.yaml"
    prof.write_text("profile: real-name\nbiomes: {}\n")
    out = str(tmp_path / "out")
    kind, label, f = cli._lock_plan(args(cmd="run", profile=str(prof), out=out))
    assert (kind, label) == ("run", "Small map: real-name")
    assert f == {"profile": "real-name", "out_dir": os.path.join(out, "real-name")}
    kind, label, f = cli._lock_plan(args(cmd="run-full", profile=str(prof), out=out,
                                         limit_tiles=4))
    assert (kind, label) == ("run_full", "Big map: real-name (first 4 tiles)")
    assert f["out_dir"] == os.path.join(out, "real-name_full") and f["bundle"] == ""
    kind, label, f = cli._lock_plan(args(cmd="run-full", profile=str(prof), out=out, bundle=True))
    assert label == "Big map: real-name" and f["bundle"] == "real-name"
    assert f["out_dir"] == os.path.join(out, "real-name")
    kind, label, f = cli._lock_plan(args(cmd="bundle-full", profile="gone/p-q.yaml", out=out))
    assert (kind, label, f["bundle"]) == ("bundle_full", "Bundle: p-q", "p-q")
    b = str(tmp_path / "out" / "big-sur")
    assert cli._lock_plan(args(cmd="enfusion", bundle=b, write=True))[:2] == \
        ("enfusion_write", "Forest outlines: big-sur")
    assert cli._lock_plan(args(cmd="trees", bundle=b))[:2] == ("trees", "Satellite trees: big-sur")
    assert cli._lock_plan(args(cmd="fetch", dest="data/x"))[:2] == ("fetch", "Fetch data: data/x")
    assert cli._lock_plan(args(cmd="build-dem", out="d/merged.tif"))[:2] == \
        ("build_dem", "Build DEM: merged.tif")
    assert cli._lock_plan(args(cmd="lidar-canopy", out="d/chm.tif"))[:2] == \
        ("lidar_canopy", "Lidar canopy: chm.tif")
    assert cli._lock_plan(args(cmd="import-fbx", files=["a/b.fbx", "a/c.fbx"], check=False))[:2] == \
        ("import_fbx", "Import models: b.fbx and 1 more")
    assert cli._lock_plan(args(cmd="import-fbx", files=["a/b.fbx"], check=True)) is None


def test_read_only_commands_take_no_lock():
    assert cli._lock_plan(args(cmd="enfusion", bundle="b", write=False)) is None
    assert cli._lock_plan(args(cmd="fetch", dest="d", dry_run=True)) is None
    for c in ("inspect", "doctor", "profiles", "status", "gui", "wizard", None):
        assert cli._lock_plan(args(cmd=c)) is None


def test_read_only_commands_run_while_a_build_runs(holders, tmp_path, capsys):
    holders.start()
    assert cli.main(["profiles", "--dir", os.path.join(REPO, "profiles"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)
    assert cli.main(["doctor", os.path.join(REPO, "profiles", "ca-central-coast.yaml"),
                     "--out", str(tmp_path / "out"), "--json"]) == 0
    assert "checks" in json.loads(capsys.readouterr().out)
    bundle = tmp_path / "nobundle"
    bundle.mkdir()
    assert cli.main(["enfusion", str(bundle)]) == 1        # its own error, not "busy"
    assert "no heightmap.asc" in capsys.readouterr().out
    assert cli.main([]) == 0
    assert len(os.listdir(os.path.join(runlock.state_dir(), "runs"))) == 0


# -------------------------------------------------------------------------
# exit 75
# -------------------------------------------------------------------------
def test_second_build_exits_75_with_a_plain_message(holders, tmp_path, capsys):
    p = holders.start(label="Big map: point-sur-20k")
    bundle = tmp_path / "b"
    bundle.mkdir()
    for argv in (["enfusion", str(bundle), "--write"],
                 ["trees", str(bundle)],
                 ["run", "nope.yaml"],
                 ["run-full", "nope.yaml", "--bundle"],
                 ["bundle-full", "nope.yaml"],
                 ["fetch", "nope.yaml", "--dest", str(tmp_path / "d")],
                 ["build-dem", "--land", "l.tif", "--bathy", "b.tif", "--out", "o.tif"],
                 ["lidar-canopy", "o.tif", "--bounds", "0,0,1,1", "--dem", "x", "--project", "p"]):
        t0 = time.time()
        assert cli.main(argv) == 75 == runlock.BUSY_RC, argv
        assert time.time() - t0 < 5
        cap = capsys.readouterr()
        assert cap.err.splitlines()[0] == "Biome Brain is already running a build on this PC."
        assert "  What:    Big map: point-sur-20k" in cap.err
        assert "from the command line" in cap.err and p.rec["log_path"] in cap.err
        assert "  Watch:   run 'biome-brain gui'" in cap.err
        assert cap.err.splitlines()[-1] == \
            "Only one build can run at a time. Wait for it to finish, then try again."
        assert cap.out == ""
    assert not os.path.exists(tmp_path / "d")              # nothing was touched
    assert holders.finish(p) == 0
    assert [e["label"] for e in ended()] == ["Big map: point-sur-20k"]


def test_damaged_record_under_a_held_lock_is_still_busy_not_a_crash(holders, tmp_path, capsys):
    # The lock is held, so a start must exit 75 (agents key on it) and
    # `status` must answer, whatever build.json holds.
    p = holders.start()
    with open(os.path.join(runlock.state_dir(), "build.json"), "w") as f:
        f.write('{"run_id": "aaaaaaaaaaa7", "pid": 1e999, "pid_token": "1", "started": 1e999}')
    assert cli.main(["status"]) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines()[0] == "Biome Brain is running a build." and cap.err == ""
    assert cli.main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["busy"] is True
    assert cli.main(["trees", str(tmp_path)]) == 75
    cap = capsys.readouterr()
    assert cap.err.splitlines()[0] == "Biome Brain is already running a build on this PC."
    assert "Traceback" not in cap.err
    assert holders.finish(p) == 0


def test_busy_message_names_the_gui_when_one_is_up(holders, tmp_path, capsys):
    code = ("import sys, time\nfrom biome_brain import runlock\n"
            "assert runlock.acquire_gui()\n"
            "runlock.write_gui('http://127.0.0.1:8733/', 'o', 'p')\n"
            "print('up', flush=True)\ntime.sleep(60)\n")
    script = tmp_path / "gui.py"
    script.write_text(code)
    g = subprocess.Popen([sys.executable, "-u", str(script)], env=child_env(),
                         stdout=subprocess.PIPE)
    try:
        assert g.stdout.readline().strip() == b"up"
        holders.start(env={runlock.RUN_ID_ENV: "abcdef012345", runlock.ORIGIN_ENV: "gui",
                           runlock.LABEL_ENV: "Full map tiles: x"})
        assert cli.main(["trees", str(tmp_path)]) == 75
        err = capsys.readouterr().err
        assert "  What:    Full map tiles: x" in err and ", from the GUI" in err
        assert "  Watch:   http://127.0.0.1:8733/" in err
        assert cli.main(["status"]) == 0
        out = capsys.readouterr().out
        assert out.splitlines()[0] == "Biome Brain is running a build."
        assert "  Watch:   http://127.0.0.1:8733/" in out
    finally:
        g.kill()
        g.wait()


def test_typing_mistakes_are_caught_before_the_lock(capsys):
    for argv in (["run", "p.yaml", "--window", "1,2"],
                 ["run", "p.yaml", "--window", "a,b,c,d"],
                 ["build-dem", "--land", "l.tif", "--out", "o.tif"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 2
    capsys.readouterr()
    assert not os.path.exists(runlock.state_dir())         # no lock, no record of a "build"


# -------------------------------------------------------------------------
# a locked command from start to end
# -------------------------------------------------------------------------
def test_a_writing_command_is_a_recorded_run(tmp_path, capsys):
    bundle = tmp_path / "out" / "my-map"
    bundle.mkdir(parents=True)
    assert cli.main(["enfusion", str(bundle), "--write"]) == 1
    assert "no heightmap.asc" in capsys.readouterr().out
    [end] = ended()
    assert end["kind"] == "enfusion_write" and end["label"] == "Forest outlines: my-map"
    assert end["rc"] == 1 and end["cancelled"] is False and end["started_by"] == "command_line"
    assert end["out_dir"] == str(bundle) and end["bundle"] == "my-map"
    assert end["cmd"] == ["biome-brain", "enfusion", str(bundle), "--write"]
    log = open(end["log_path"], encoding="utf-8").read().splitlines()
    assert log[0] == "$ Forest outlines: my-map" and log[1].startswith("$ biome-brain enfusion ")
    assert any("no heightmap.asc" in ln for ln in log)
    assert runlock.current() == (False, None)

    # an exception inside a build: the traceback, exit 1, and the lock is free
    assert cli.main(["run", str(tmp_path / "missing.yaml")]) == 1
    assert "Traceback" in capsys.readouterr().err
    end = ended()[0]
    assert end["label"] == "Small map: missing" and end["rc"] == 1
    assert "Traceback" in open(end["log_path"], encoding="utf-8").read()
    assert runlock.current() == (False, None)


def test_status_idle_and_busy(holders, capsys):
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "Nothing is running."
    assert cli.main(["status", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st == {"busy": False, "run": None, "gui": None, "last": None,
                  "state_dir": runlock.state_dir()}
    assert not os.path.exists(runlock.state_dir())         # read-only: it made nothing

    p = holders.start(label="Bundle: café")
    assert cli.main(["status", "--json"]) == 0
    raw = capsys.readouterr().out
    assert raw.isascii()                                   # safe on any console
    st = json.loads(raw)
    assert st["busy"] is True and st["gui"] is None
    run = st["run"]
    assert run["run_id"] == p.rec["run_id"] and run["label"] == "Bundle: café"
    assert run["kind"] == "run" and run["started_by"] == "command_line"
    assert run["pid"] == p.rec["pid"] and run["elapsed_s"] >= 0
    assert run["log_path"] == p.rec["log_path"]
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Biome Brain is running a build." and out[1].startswith("  What:    Bundle: caf")
    assert "from the command line" in out[2] and out[3].startswith("  Log:     ")
    assert out[4] == "  Watch:   run 'biome-brain gui'"

    assert holders.finish(p) == 0
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    assert cli.main(["status", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["busy"] is False and st["run"] is None
    assert st["last"] == {"run_id": p.rec["run_id"], "label": "Bundle: café", "rc": 0,
                          "cancelled": False, "ended": st["last"]["ended"],
                          "log_path": p.rec["log_path"]}
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Nothing is running.\n  Last:    Bundle: caf") and ": done, " in out


def test_status_text_survives_a_cp1252_pipe(holders):
    holders.start(label="Big map: → ✓")
    r = subprocess.run([sys.executable, "-m", "biome_brain.cli", "status"],
                       env=child_env(PYTHONIOENCODING="cp1252"), capture_output=True, timeout=60)
    assert r.returncode == 0 and r.stderr == b""
    assert b"  What:    Big map: \\u2192 \\u2713" in r.stdout


# -------------------------------------------------------------------------
# the wizard
# -------------------------------------------------------------------------
def test_wizard_refuses_before_its_questions(holders, monkeypatch, capsys):
    from biome_brain import wizard
    asked = []
    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *a: asked.append(a) or "")
    holders.start()
    assert wizard.run_wizard(locked=runlock.locked_run) == 75
    cap = capsys.readouterr()
    assert not asked and "Biome Brain is already running a build on this PC." in cap.err
    assert "setup wizard" not in cap.out


def test_wizard_without_a_terminal_still_exits_2(holders, monkeypatch, capsys):
    from biome_brain import wizard
    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: False, raising=False)
    holders.start()
    assert cli.main(["wizard"]) == 2


# -------------------------------------------------------------------------
# a build started by the GUI
# -------------------------------------------------------------------------
def test_gui_child_uses_the_given_run_id_and_label(holders):
    p = holders.start(env={runlock.RUN_ID_ENV: "0123456789ab", runlock.ORIGIN_ENV: "gui",
                           runlock.LABEL_ENV: "Full map tiles: tee"})
    rec = p.rec
    assert rec["run_id"] == "0123456789ab" and rec["started_by"] == "gui"
    assert rec["label"] == "Full map tiles: tee"
    # It writes its own log like any other run (so the log survives the GUI).
    assert rec["log_path"] == os.path.join(runlock.state_dir(), "logs", "0123456789ab.log")
    wait_for(lambda: os.path.exists(rec["log_path"]), what="the log")
    assert holders.finish(p) == 0
    end = runlock.read_end("0123456789ab")
    assert end["rc"] == 0 and end["started_by"] == "gui"
    lines = open(rec["log_path"], encoding="utf-8").read().splitlines()
    assert lines[0] == "$ Full map tiles: tee" and "holder out" in lines
    wait_for(lambda: not runlock.probe(), what="the lock to be free")

    # The same id again (it has ended), a bad id, or no "gui" origin: a fresh
    # id of its own, and it counts as started from the command line.
    for env in ({runlock.RUN_ID_ENV: "0123456789ab", runlock.ORIGIN_ENV: "gui"},
                {runlock.RUN_ID_ENV: "..\\..\\evil", runlock.ORIGIN_ENV: "gui"},
                {runlock.RUN_ID_ENV: "ffffffffffff"}):
        p = holders.start(env={**env, runlock.LABEL_ENV: "not used"})
        assert runlock.RUN_ID_RE.match(p.rec["run_id"])
        assert p.rec["run_id"] not in ("0123456789ab", "ffffffffffff")
        assert p.rec["started_by"] == "command_line" and p.rec["label"] == "Small map: t"
        assert holders.finish(p) == 0
        wait_for(lambda: not runlock.probe(), what="the lock to be free")
