"""One build per PC (biome_brain/runlock.py): the lock, its records, the log.

Everything runs in the test's own temp state folder (conftest.py). The tests
that matter most use real processes: several racing for the lock, a holder
that is killed, a record left behind with a pid that now means another
process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from biome_brain import runlock
from lockhelp import child_env, run_py, wait_for

RACER = r'''
import os, sys, time
from biome_brain import runlock
go = sys.argv[1]
open(go + ".ready." + str(os.getpid()), "w").close()
while not os.path.exists(go):
    time.sleep(0.001)
def body():
    time.sleep(2.0)
    return 0
sys.exit(runlock.locked_run("run", "racer", body, cmd=["biome-brain", "race"]))
'''

TEE = r'''
import sys, warnings
from biome_brain import runlock
def body():
    print("caf\u00e9 \u2192 \u2713 done")
    warnings.warn("careful now")
    print("to stderr \u2192", file=sys.stderr)
    raise RuntimeError("boom \u2192")
sys.exit(runlock.locked_run("run", "Small map: caf\u00e9 \u2192", body,
                            cmd=["biome-brain", "run", "caf\u00e9.yaml"]))
'''

PIPE = r'''
import sys, time
from biome_brain import runlock
def body():
    print("first", flush=True)
    time.sleep(1.5)
    for i in range(300):
        print("line", i)
    return 0
sys.exit(runlock.locked_run("run", "pipe", body, cmd=["biome-brain", "pipe"]))
'''

# A build that prints a line every 50 ms for 10 s.
SLOW = r'''
import sys, time
from biome_brain import runlock
def body():
    for i in range(200):
        print("line", i, flush=True)
        time.sleep(0.05)
    return 0
sys.exit(runlock.locked_run("run", "slow", body, cmd=["biome-brain", "slow"]))
'''


def state(*parts):
    return os.path.join(runlock.state_dir(), *parts)


def ended():
    return runlock.list_ended()


# -------------------------------------------------------------------------
# the lock in one process
# -------------------------------------------------------------------------
def test_state_dir_is_the_tests_own_and_guarded(tmp_path, monkeypatch):
    assert runlock.state_dir() == str(tmp_path / "state")
    # Without the override a test would touch the real lock of this PC.
    monkeypatch.delenv(runlock.STATE_ENV)
    with pytest.raises(RuntimeError, match="BIOME_BRAIN_STATE_DIR"):
        runlock.state_dir()
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert runlock.state_dir() == os.path.join(os.path.expanduser("~"), "BiomeBrain", "state")


def test_relative_state_dir_is_one_folder_whatever_the_working_folder(tmp_path, monkeypatch):
    # "relstate" must not mean one lock per working folder: two builds would
    # run at once, and the GUI (another working folder) would watch a lock
    # its own builds never take.
    home = tmp_path / "home"
    for d in ("home", "a", "b"):
        (tmp_path / d).mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(runlock.STATE_ENV, "relstate")
    monkeypatch.chdir(tmp_path / "a")
    assert runlock.state_dir() == str(home / "relstate")
    rec = runlock.acquire("run", "in a", ["x"])
    try:
        monkeypatch.chdir(tmp_path / "b")
        assert runlock.state_dir() == str(home / "relstate")
        assert runlock.current() == (True, rec)
        # a start from another folder is refused
        r = run_py(tmp_path, "second.py", "import sys\nfrom biome_brain import runlock\n"
                   "sys.exit(runlock.locked_run('run', 'in b', lambda: 0, cmd=['x']))\n",
                   cwd=str(tmp_path / "b"))
        assert r.returncode == runlock.BUSY_RC and b"What:    in a" in r.stderr
    finally:
        runlock.release(0)
    assert not (tmp_path / "a" / "relstate").exists() and not (tmp_path / "b" / "relstate").exists()
    for value, want in (("~", home), ("~/x/state", home / "x" / "state"),
                        (os.path.join("sub", "..", "st"), home / "st"),
                        (str(tmp_path / "full"), tmp_path / "full")):
        monkeypatch.setenv(runlock.STATE_ENV, value)
        assert runlock.state_dir() == str(want)


def test_acquire_release_and_end_record():
    assert runlock.current() == (False, None)
    assert not os.path.exists(runlock.state_dir())      # looking creates nothing
    rec = runlock.acquire("run_full", "Big map: t", ["biome-brain", "run-full", "t.yaml"],
                          profile="t", out_dir="C:/out/t_full")
    try:
        assert rec["v"] == 1 and runlock.RUN_ID_RE.match(rec["run_id"])
        assert rec["started_by"] == "command_line" and rec["host"] == "python"
        assert rec["dedicated"] is True and rec["pid"] == os.getpid()
        assert rec["pid_token"] == runlock.pid_token() and rec["pid_token"]
        assert isinstance(rec["started"], int) and rec["log_format"] == "plain"
        assert rec["log_path"] == state("logs", rec["run_id"] + ".log")
        assert rec["profile"] == "t" and rec["bundle"] == rec["world"] == ""
        assert runlock.probe() is True
        assert runlock.current() == (True, rec)
        assert os.path.getsize(state("build.lock")) == 0     # the lock file is never written
        with pytest.raises(RuntimeError):
            runlock.acquire("run", "again")
        runlock.note(bundle="t", out_dir="C:/out/t")
        assert runlock.current()[1]["bundle"] == "t"
    finally:
        runlock.release(0)
    assert runlock.current() == (False, None)
    assert not os.path.exists(state("build.json"))
    [end] = ended()
    assert end["run_id"] == rec["run_id"] and end["rc"] == 0 and end["cancelled"] is False
    assert isinstance(end["ended"], int) and end["out_dir"] == "C:/out/t"
    st = runlock.status()
    assert st["busy"] is False and st["run"] is None and st["last"]["run_id"] == rec["run_id"]
    # the file is plain ASCII JSON without a BOM (PowerShell 5.1 reads it too)
    raw = open(state("runs", rec["run_id"] + ".json"), "rb").read()
    assert raw[:1] == b"{" and raw.decode("ascii")


def test_locked_run_results(capsys):
    assert runlock.locked_run("run", "ok", lambda: None, cmd=["x"]) == 0
    assert runlock.locked_run("run", "seven", lambda: 7, cmd=["x"]) == 7

    def nested():
        assert runlock.holding()["label"] == "outer"
        return runlock.locked_run("run", "inner", lambda: 3, cmd=["x"])
    assert runlock.locked_run("run", "outer", nested, cmd=["x"]) == 3

    def typo():
        raise SystemExit(2)                # argparse's parser.error inside a build
    assert runlock.locked_run("run", "typo", typo, cmd=["x"]) == 2

    def ctrl_c():
        raise KeyboardInterrupt
    assert runlock.locked_run("run", "ctrl-c", ctrl_c, cmd=["x"]) == 130

    def crash():
        raise ValueError("bad profile")
    assert runlock.locked_run("run", "crash", crash, cmd=["x"]) == 1
    assert "ValueError: bad profile" in capsys.readouterr().err
    assert runlock.current() == (False, None) and sys.stdout is not None
    got = {e["label"]: (e["rc"], e["cancelled"]) for e in ended()}
    assert got == {"ok": (0, False), "seven": (7, False), "outer": (3, False),
                   "typo": (2, False), "ctrl-c": (130, True), "crash": (1, False)}
    log = open([e for e in ended() if e["label"] == "crash"][0]["log_path"],
               encoding="utf-8").read()
    assert log.startswith("$ crash\n$ x\n") and "Traceback" in log and "bad profile" in log


def test_end_record_rules():
    rec = {"run_id": "a" * 12, "label": "x", "started": 1}
    assert runlock.write_end(rec, None) is True              # "ended, not known how"
    assert runlock.write_end(rec, None) is False
    assert runlock.read_end("a" * 12)["rc"] is None
    assert runlock.write_end(rec, 1, cancelled=True) is True  # Stop knows better
    assert runlock.write_end(rec, 0) is False                 # and that stays
    end = runlock.read_end("a" * 12)
    assert end["rc"] == 1 and end["cancelled"] is True
    assert runlock.write_end({"run_id": "../../evil"}, 0) is False
    assert runlock.read_end("../../evil") is None


def test_busy_message_text():
    rec = {"label": "Big map: point-sur-20k", "started": 1_000_000, "started_by": "command_line",
           "log_path": r"C:\Users\me\BiomeBrain\state\logs\3f9c2a1b7d10.log"}
    hhmm = time.strftime("%H:%M", time.localtime(1_000_000))
    msg = runlock.busy_message(rec, {"url": "http://127.0.0.1:8713/"}, now=1_000_000 + 4320)
    assert msg.splitlines() == [
        "Biome Brain is already running a build on this PC.",
        "  What:    Big map: point-sur-20k",
        f"  Started: {hhmm} (1 h 12 min ago), from the command line",
        r"  Log:     C:\Users\me\BiomeBrain\state\logs\3f9c2a1b7d10.log",
        "  Watch:   http://127.0.0.1:8713/",
        "Only one build can run at a time. Wait for it to finish, then try again."]
    msg = runlock.busy_message(dict(rec, started_by="gui"), None, now=1_000_000 + 40)
    assert f"  Started: {hhmm} (40 s ago), from the GUI" in msg
    assert "  Watch:   run 'biome-brain gui'" in msg
    assert "  What:    a build that is just starting" in runlock.busy_message(None, None)
    assert runlock._dur(59) == "59 s" and runlock._dur(125) == "2 min" \
        and runlock._dur(3900) == "1 h 05 min"


def test_emit_survives_a_cp1252_stream():
    import io
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    runlock.emit("Log: C:\\maps\\caf\u00e9 \u2192 \u2713", out)
    out.flush()
    assert raw.getvalue().decode("cp1252").strip() == "Log: C:\\maps\\caf\u00e9 \\u2192 \\u2713"


def test_prune_keeps_the_newest(tmp_path):
    os.makedirs(state("runs"))
    os.makedirs(state("logs"))
    now = time.time()
    for i in range(60):
        rid = f"{i:012x}"
        for fp in (state("runs", rid + ".json"), state("logs", rid + ".log")):
            with open(fp, "w") as f:
                f.write(json.dumps({"run_id": rid, "ended": i, "rc": 0}))
            os.utime(fp, (now - 1000 + i, now - 1000 + i))
    old_tmp = state("runs", "x.json.123.tmp")
    open(old_tmp, "w").close()
    os.utime(old_tmp, (now - 7200, now - 7200))
    held_open = open(state("logs", f"{0:012x}.log"))      # the GUI is reading the oldest log
    try:
        assert runlock.locked_run("run", "p", lambda: 0, cmd=["x"]) == 0
    finally:
        held_open.close()
    runs = sorted(os.listdir(state("runs")))
    assert len(runs) == runlock.KEEP_RUNS + 1 and f"{0:012x}.json" not in runs   # + this run
    assert not os.path.exists(old_tmp)
    logs = os.listdir(state("logs"))
    assert f"{59:012x}.log" in logs and f"{5:012x}.log" not in logs
    assert len(logs) <= runlock.KEEP_LOGS + 2


# -------------------------------------------------------------------------
# real processes
# -------------------------------------------------------------------------
def test_second_start_is_refused_while_a_build_runs(holders, capsys):
    p = holders.start(label="Big map: caf\u00e9")
    rec = p.rec
    assert rec["label"] == "Big map: caf\u00e9" and rec["pid"] != os.getpid()
    assert runlock.pid_alive(rec["pid"], rec["pid_token"]) is True
    t0 = time.time()
    assert runlock.acquire("run", "second") is None
    called = []
    assert runlock.locked_run("run", "second", lambda: called.append(1), cmd=["x"]) == runlock.BUSY_RC
    assert not called and time.time() - t0 < 5
    err = capsys.readouterr().err
    assert "Biome Brain is already running a build on this PC." in err
    assert "What:    Big map: caf" in err and "from the command line" in err
    assert rec["log_path"] in err and "Watch:   run 'biome-brain gui'" in err
    st = runlock.status()
    assert st["busy"] and st["run"]["run_id"] == rec["run_id"] and st["run"]["elapsed_s"] >= 0
    # the log grows while the build runs
    wait_for(lambda: "tick 3" in open(rec["log_path"], encoding="utf-8").read(),
             what="log lines")
    assert holders.finish(p) == 0
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    end = runlock.read_end(rec["run_id"])
    assert end["rc"] == 0 and end["cancelled"] is False
    assert [e["label"] for e in ended()] == ["Big map: caf\u00e9"]     # the refused ones left nothing
    log = open(rec["log_path"], encoding="utf-8").read().splitlines()
    assert log[:3] == ["$ Big map: caf\u00e9", "$ biome-brain run t.yaml", "holder up"]
    assert log[-1] == "holder out"


def test_race_has_exactly_one_winner(tmp_path):
    script = tmp_path / "racer.py"
    script.write_text(RACER, encoding="ascii")
    go = tmp_path / "go"
    n = 12
    procs = [subprocess.Popen([sys.executable, str(script), str(go)], env=child_env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
             for _ in range(n)]
    try:
        wait_for(lambda: len([f for f in os.listdir(tmp_path) if f.startswith("go.ready.")]) == n,
                 timeout=60, what="all racers to be ready")
        go.write_text("go")
        results = [(p.wait(timeout=60), p.stderr.read().decode("utf-8", "replace")) for p in procs]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
    codes = sorted(rc for rc, _ in results)
    assert codes == [0] + [runlock.BUSY_RC] * (n - 1), results
    for rc, err in results:
        if rc == runlock.BUSY_RC:
            assert "Biome Brain is already running a build on this PC." in err
    assert len(ended()) == 1 and ended()[0]["rc"] == 0
    assert runlock.current() == (False, None)


def test_killed_holder_never_blocks(holders):
    p = holders.start()
    rec = p.rec
    assert runlock.kill_process(rec["pid"], "12345") is False       # not that process
    assert runlock.kill_process(os.getpid(), runlock.pid_token()) is False   # never itself
    assert p.poll() is None
    assert runlock.kill_process(rec["pid"], rec["pid_token"]) is True
    assert p.wait(timeout=30) == (1 if os.name == "nt" else -15)    # a wrapper script sees it failed
    wait_for(lambda: not runlock.probe(), timeout=5, what="the lock to be free")
    assert os.path.exists(state("build.json"))                      # it had no time to tidy up
    assert runlock.pid_alive(rec["pid"], rec["pid_token"]) is False
    # Whoever looks next records that it ended, nobody knows how.
    assert runlock.current() == (False, None)
    end = runlock.read_end(rec["run_id"])
    assert end["rc"] is None and end["cancelled"] is False
    # And the next build starts at once.
    t0 = time.time()
    assert runlock.locked_run("run", "next", lambda: 0, cmd=["x"]) == 0
    assert time.time() - t0 < 5
    assert [e["label"] for e in ended()][0] == "next"


def test_stale_record_with_a_reused_pid(holders):
    # A record left by a build that died, whose pid now belongs to another
    # live process (this one): the lock is free, so it blocks nothing.
    os.makedirs(state("runs"))
    stale = {"v": 1, "run_id": "5" * 12, "kind": "run_full", "label": "Big map: old",
             "started_by": "command_line", "host": "python", "dedicated": True,
             "pid": os.getpid(), "pid_token": "1", "started": int(time.time()) - 9000,
             "cmd": [], "cwd": "", "log_path": "", "log_format": "plain"}
    runlock.write_json(state("build.json"), stale)
    assert runlock.pid_alive(os.getpid(), "1") is False             # same pid, other process
    assert runlock.pid_alive(os.getpid(), runlock.pid_token()) is True
    assert runlock.probe() is False
    p = holders.start(label="Small map: new")                        # starts at once
    assert p.rec["run_id"] != "5" * 12
    assert runlock.read_end("5" * 12)["rc"] is None                  # the old one is closed
    # While the new build holds the lock, put the dead record back (as if the
    # new one had not written its own yet): nobody takes it for the holder.
    runlock.write_json(state("build.json"), dict(stale, run_id="6" * 12))
    assert runlock.current() == (True, None)                         # "just starting"
    assert "a build that is just starting" in runlock.busy_message(runlock.current()[1], None)
    os.remove(state("runs", "5" * 12 + ".json"))
    runlock.write_json(state("build.json"), stale)                   # pid alive, start time wrong
    assert runlock.current() == (True, None)
    assert holders.finish(p) == 0


def test_garbage_record_is_tolerated(holders):
    os.makedirs(state("runs"))
    for junk in (b"{{{ not json", b"\xff\xfe\x00", b"[1, 2]", b'{"run_id": "../../x"}', b""):
        with open(state("build.json"), "wb") as f:
            f.write(junk)
        with open(state("runs", "zzzzzzzzzzzz.json"), "wb") as f:
            f.write(junk)
        assert runlock.current() == (False, None)
        assert runlock.status()["busy"] is False
        assert ended() == []
    p = holders.start()
    with open(state("build.json"), "wb") as f:
        f.write(b"{{{")
    assert runlock.current() == (True, None)
    assert holders.finish(p) == 0
    wait_for(lambda: not runlock.probe(), what="the lock to be free")


def test_record_with_numbers_nobody_can_use_is_tolerated(holders, capsys):
    # JSON lets a number be 1e999; Python reads that as infinity. Such a
    # record (written by hand, or by something else) must not turn "busy"
    # (exit 75) into a crash (exit 1), nor break `status`.
    assert runlock.pid_alive(float("inf"), "1") is None
    assert runlock.pid_alive(10 ** 40, "1") is None
    assert runlock.pid_alive(-5, "1") is None
    assert runlock.pid_alive("12", None) in (None, False)
    p = holders.start()
    for junk in ('{"run_id": "aaaaaaaaaaa7", "pid": 1e999, "pid_token": "1", "started": 1e999, '
                 '"label": "odd"}',
                 '{"run_id": "aaaaaaaaaaa7", "pid": 1e400, "started": -1e30, "label": 7}',
                 '{"run_id": "aaaaaaaaaaa7", "pid": 123456789012345678901234567890, '
                 '"pid_token": 1e999, "started": 99999999999999999999}'):
        with open(state("build.json"), "w") as f:
            f.write(junk)
        busy, rec = runlock.current()
        assert busy is True
        st = runlock.status()
        assert st["busy"] is True
        assert runlock.format_status(st).startswith("Biome Brain is running a build.")
        assert runlock.locked_run("run", "second", lambda: 0, cmd=["x"]) == runlock.BUSY_RC
        err = capsys.readouterr().err
        assert err.startswith("Biome Brain is already running a build on this PC.")
        assert "Traceback" not in err and "Only one build can run at a time." in err
    # the words survive a time no clock can show
    text = runlock.busy_message({"label": "odd", "started": float("inf")}, None)
    assert "What:    odd" in text
    text = runlock.busy_message({"label": "odd", "started": 1e30}, None)
    assert "What:    odd" in text and "Started: " in text
    assert "Last:" in runlock.format_status({"busy": False, "last": {"label": "x", "rc": 0,
                                                                     "ended": 1e30}})
    assert holders.finish(p) == 0
    wait_for(lambda: not runlock.probe(), what="the lock to be free")


def test_a_refused_start_is_always_75_even_if_the_record_cannot_be_shown(monkeypatch, capsys):
    rec = runlock.acquire("run", "holder", ["x"])
    try:
        def boom():
            raise OverflowError("cannot convert float infinity to integer")
        real = runlock.current
        monkeypatch.setattr(runlock, "current", boom)
        assert runlock.refuse() == runlock.BUSY_RC
        err = capsys.readouterr().err
        assert "What:    a build that is just starting" in err and "Traceback" not in err
    finally:
        monkeypatch.setattr(runlock, "current", real)
        runlock.release(0)
    assert rec is not None


def test_ended_not_known_how_never_lands_on_top_of_stopped(monkeypatch):
    # After a Stop the build is killed. Everybody who then sees the free lock
    # (status, a refused start, the GUI's watcher) decides to write "ended,
    # not known how"; Stop writes "stopped" a moment later. A slow one of the
    # first kind must not replace it: decide and write are one step.
    rec = {"v": 1, "run_id": "c" * 12, "kind": "run", "label": "stopped one"}
    os.makedirs(state("runs"))
    real = runlock.read_end
    raced = []

    def read_end(rid):
        if not raced:                      # Stop lands between the look and the write
            raced.append(rid)
            assert real(rid) is None
            assert runlock.write_end(rec, 1, cancelled=True) is True
            return None
        return real(rid)

    monkeypatch.setattr(runlock, "read_end", read_end)
    assert runlock.write_end(rec, None) is False
    monkeypatch.setattr(runlock, "read_end", real)
    end = runlock.read_end("c" * 12)
    assert (end["rc"], end["cancelled"]) == (1, True)
    assert [fn for fn in os.listdir(state("runs")) if fn.endswith(".tmp")] == []
    # the plain rules still hold: unknown first, then one that knows
    rec2 = dict(rec, run_id="d" * 12)
    assert runlock.write_end(rec2, None) is True
    assert runlock.write_end(rec2, None) is False
    assert runlock.read_end("d" * 12)["rc"] is None
    assert runlock.write_end(rec2, 1, cancelled=True) is True
    assert runlock.write_end(rec2, 0) is False
    assert runlock.read_end("d" * 12)["cancelled"] is True
    # write_json itself: replace=False leaves a file that is there alone
    path = state("runs", "x.json")
    assert runlock.write_json(path, {"a": 1}, replace=False) is True
    assert runlock.write_json(path, {"a": 2}, replace=False) is False
    assert runlock.read_json(path) == {"a": 1}
    assert runlock.write_json(path, {"a": 3}) is True and runlock.read_json(path) == {"a": 3}
    assert [fn for fn in os.listdir(state("runs")) if fn.endswith(".tmp")] == []


def test_many_writers_of_one_end_record_keep_the_one_that_knows():
    rec = {"v": 1, "run_id": "e" * 12, "kind": "run", "label": "raced"}
    os.makedirs(state("runs"))
    for i in range(30):
        rec["run_id"] = f"{i:012x}"
        go = threading.Event()
        threads = [threading.Thread(target=lambda: (go.wait(), runlock.write_end(dict(rec), None)))
                   for _ in range(6)]
        threads.append(threading.Thread(
            target=lambda: (go.wait(), runlock.write_end(dict(rec), 1, cancelled=True))))
        for t in threads:
            t.start()
        go.set()
        for t in threads:
            t.join()
        end = runlock.read_end(rec["run_id"])
        assert (end["rc"], end["cancelled"]) == (1, True), i


def test_probing_never_blocks_a_starter():
    stop = threading.Event()
    seen = []

    def prober():
        while not stop.is_set():
            seen.append(runlock.probe())
            runlock.current()
            runlock.status()

    threads = [threading.Thread(target=prober) for _ in range(3)]
    for t in threads:
        t.start()
    try:
        for i in range(40):
            rec = runlock.acquire("run", f"n{i}", ["x"])
            assert rec is not None, f"start {i} was refused while only probers ran"
            runlock.release(0)
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert True in seen and False in seen


def test_log_gets_warnings_traceback_and_real_characters(tmp_path):
    r = run_py(tmp_path, "tee.py", TEE, env={"PYTHONIOENCODING": "cp1252"})
    assert r.returncode == 1
    out, err = r.stdout.decode("cp1252"), r.stderr.decode("cp1252")
    # the terminal still gets everything; what cp1252 lacks comes escaped
    assert "caf\u00e9 \\u2192 \\u2713 done" in out
    assert "UserWarning: careful now" in err and "to stderr \\u2192" in err
    assert "Traceback" in err and "RuntimeError: boom \\u2192" in err
    [end] = ended()
    assert end["rc"] == 1 and end["label"] == "Small map: caf\u00e9 \u2192"
    log = open(end["log_path"], encoding="utf-8").read()
    lines = log.splitlines()
    assert lines[0] == "$ Small map: caf\u00e9 \u2192"
    assert lines[1] == "$ biome-brain run caf\u00e9.yaml"
    assert "caf\u00e9 \u2192 \u2713 done" in lines
    assert "UserWarning: careful now" in log and "to stderr \u2192" in lines
    assert "Traceback (most recent call last):" in lines
    assert lines[-1] == "RuntimeError: boom \u2192"
    assert runlock.current() == (False, None)


@pytest.mark.parametrize("unbuffered", [True, False])
def test_build_outlives_whoever_read_its_output(tmp_path, unbuffered):
    # The GUI server reads its builds through a pipe. If the server dies, the
    # build must go on and its log must be complete.
    script = tmp_path / "pipe.py"
    script.write_text(PIPE, encoding="ascii")
    argv = [sys.executable] + (["-u"] if unbuffered else []) + [str(script)]
    env = child_env(BIOME_BRAIN_RUN_ID="abcdef012345", BIOME_BRAIN_ORIGIN="gui")
    p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert p.stdout.readline().strip() == b"first"
    p.stdout.close()                                   # the reader goes away
    assert p.wait(timeout=60) == 0
    [end] = ended()
    assert end["rc"] == 0 and end["run_id"] == "abcdef012345" and end["started_by"] == "gui"
    lines = open(end["log_path"], encoding="utf-8").read().splitlines()
    assert lines[2] == "first" and lines[-1] == "line 299" and len(lines) == 303


@pytest.mark.parametrize("unbuffered", [True, False])
def test_command_line_build_ends_when_its_output_pipe_closes(tmp_path, unbuffered):
    # `biome-brain run-full p.yaml | head -1`: as before the lock, the build
    # ends at its next line (exit code 1). It must not run on for hours with
    # nobody watching, holding the PC's one build.
    script = tmp_path / "slow.py"
    script.write_text(SLOW, encoding="ascii")
    argv = [sys.executable] + (["-u"] if unbuffered else []) + [str(script)]
    t0 = time.time()
    p = subprocess.Popen(argv, env=child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert p.stdout.readline().strip() == b"line 0"
    p.stdout.close()                                   # head has what it wanted
    assert p.wait(timeout=60) == 1
    assert time.time() - t0 < 8                        # not the whole 10 s build
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    [end] = ended()
    assert end["rc"] == 1 and end["cancelled"] is False and end["started_by"] == "command_line"
    lines = open(end["log_path"], encoding="utf-8").read().splitlines()
    # the log has what was printed, and why it ended
    assert lines[2] == "line 0" and "line 199" not in lines
    assert "Traceback (most recent call last):" in lines
    assert lines[-1].startswith(("OSError", "BrokenPipeError"))


def test_gui_lock_and_record(tmp_path):
    assert runlock.read_gui() is None
    code = ("import sys, time\nfrom biome_brain import runlock\n"
            "assert runlock.acquire_gui()\n"
            "runlock.write_gui(sys.argv[1], 'C:/out', 'C:/proj')\n"
            "print('up', flush=True)\ntime.sleep(60)\n")
    script = tmp_path / "gui.py"
    script.write_text(code)

    def start(url):
        p = subprocess.Popen([sys.executable, "-u", str(script), url], env=child_env(),
                             stdout=subprocess.PIPE)
        assert p.stdout.readline().strip() == b"up"
        return p

    p = start("http://127.0.0.1:8731/")
    try:
        assert runlock.acquire_gui() is False
        g = runlock.read_gui()
        assert g["url"] == "http://127.0.0.1:8731/" and g["out_root"] == "C:/out"
        assert runlock.status()["gui"] == {"url": "http://127.0.0.1:8731/", "pid": g["pid"]}
        assert "Watch:   http://127.0.0.1:8731/" in runlock.busy_message(None, g)
    finally:
        p.kill()
        p.wait()
    # a dead GUI's record means nothing: the lock is free
    wait_for(lambda: not runlock.probe("gui"), what="the GUI lock to be free")
    assert os.path.exists(state("gui.json")) and runlock.read_gui() is None
    # only this PC's own address is ever passed on
    p = start("http://evil.example/")
    try:
        g = runlock.read_gui()
        assert g is not None and g["url"] == ""
        assert runlock.status()["gui"] is None
    finally:
        p.kill()
        p.wait()
    wait_for(lambda: not runlock.probe("gui"), what="the GUI lock to be free")
    assert runlock.acquire_gui() is True
    try:
        assert not os.path.exists(state("gui.json"))
        runlock.write_gui("http://localhost:8732/")
        assert runlock.read_gui()["url"] == "http://localhost:8732/"
    finally:
        runlock.release_gui()
    assert runlock.read_gui() is None and not os.path.exists(state("gui.json"))
