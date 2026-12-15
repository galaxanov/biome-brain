"""Web GUI server tests: offline, tmp dirs only, every engine and PowerShell
command replaced by a tiny Python stub (nothing reaches Workbench, a real
build, or the Workbench NET API)."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from biome_brain.webgui import server as srv
from biome_brain.webgui.server import App, layer_has_import, make_handler, \
    profile_name_of, workbench_stop_targets

STUB = r'''
import json, os, sys, time
args = sys.argv[1:]
print("STUB " + json.dumps(args), flush=True)
if "doctor" in args:
    print(json.dumps({"profile": "tee", "checks": {}, "next_command": None}, indent=2))
    sys.exit(0)
if "run" in args and args[-1].endswith(".job.json"):
    job = json.load(open(args[-1]))
    print("JOB " + json.dumps(job), flush=True)
    out = os.path.join(job["out_root"], os.environ.get("STUB_PROFILE", "tee"))
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "preview.png"), "wb").write(b"\x89PNG fake")
    with open(os.path.join(out, "report.json"), "w") as f:
        f.write(os.environ.get("STUB_REPORT", '{"biomes": 3}'))
for i in range(int(os.environ.get("STUB_LINES", "3"))):
    print(f"line {i}", flush=True)
end = time.time() + float(os.environ.get("STUB_SLEEP", "0"))
while time.time() < end:
    print("tick", flush=True)
    time.sleep(0.2)
sys.exit(int(os.environ.get("STUB_RC", "0")))
'''

PROFILE = "# test profile\nprofile: tee\nbiomes: {}\n"


# -------------------------------------------------------------------------
# fixtures and helpers
# -------------------------------------------------------------------------
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(base, method, path, body=None, headers=None):
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
    try:
        with _opener.open(req, timeout=30) as r:
            raw = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    try:
        return code, json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return code, raw


def wait_done(app, rid, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        if app.runs[rid].done:
            return app.runs[rid]
        time.sleep(0.05)
    raise AssertionError(f"run {rid} did not finish")


def wait_lines(app, rid, text, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if any(text in ln for ln in app.runs[rid].snapshot(0)):
            return
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never appeared in run {rid}")


def read_stream(base, rid, since=0):
    """Read an SSE stream to its done event: ([(i, line)], done payload)."""
    req = urllib.request.Request(f"{base}/api/runs/{rid}/stream?since={since}")
    logs, done, event = [], None, None
    with _opener.open(req, timeout=30) as r:
        while True:
            ln = r.readline().decode("utf-8")
            if not ln:
                break
            ln = ln.rstrip("\n")
            if ln.startswith("event: "):
                event = ln[7:]
            elif ln.startswith("data: "):
                d = json.loads(ln[6:])
                if event == "log":
                    logs.append((d["i"], d["line"]))
                elif event == "done":
                    done = d
                    break
    return logs, done


def make_bundle(root, name, *, mtime=None, roads=True, rivers=False, outlines=True,
                cell=2.0, rows=100, cols=120):
    d = root / name
    (d / "handoff").mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps(
        {"grid": {"cell_m": cell, "rows": rows, "cols": cols}}))
    (d / "heightmap.asc").write_text("ncols 1\n")
    if roads:
        (d / "roads.layer").write_text("x")
    if rivers:
        (d / "rivers.layer").write_text("x")
    if outlines:
        (d / "handoff" / "vegetation_outlines.txt").write_text("x")
    if mtime is not None:
        for fn in ("manifest.json", "heightmap.asc"):
            os.utime(d / fn, (mtime, mtime))
    return d


@pytest.fixture
def gui(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    profiles = proj / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "t.yaml").write_text(PROFILE)
    (profiles / "worldwide.yaml").write_text("profile: worldwide\n")
    out = tmp_path / "out"
    out.mkdir()
    addons = tmp_path / "addons"
    stub = tmp_path / "stub.py"
    stub.write_text(STUB)
    script = proj / "enfusion" / "tools" / "Build-EnfusionMap.ps1"
    script.parent.mkdir(parents=True)
    script.write_text("# stub, never run\n")
    for k in ("STUB_SLEEP", "STUB_LINES", "STUB_RC", "STUB_REPORT", "STUB_PROFILE"):
        monkeypatch.delenv(k, raising=False)

    app = App(str(proj), str(profiles), str(out), str(tmp_path / "uploads"),
              engine_python=sys.executable, addons_root=str(addons),
              engine_ok=False, engine_warning="engine cannot load rasterio")
    app.argv_filter = lambda argv: [sys.executable, str(stub)] + argv
    app.is_windows = True
    app.powershell = "powershell.exe"
    kills, opened = [], []

    def fake_kill(argv, **kw):
        kills.append(list(argv))
        pid = int(argv[argv.index("/PID") + 1])
        for r in app.runs.values():          # only ever our own stub
            if r.proc is not None and r.proc.pid == pid:
                r.proc.kill()
        return subprocess.CompletedProcess(argv, 0)

    app.run_kill = fake_kill
    app.process_table = lambda: []
    app.open_folder = opened.append
    app.workbench_running = lambda: False
    app.foreign_builds = lambda: []
    app.tools_found = lambda: True
    app.memory_gb = lambda: 32.0
    app.bundle_signature = lambda *a: "sig"
    app.sizes_of = lambda job: []                # nothing to download

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    ns = SimpleNamespace(app=app, base=base, out=out, addons=addons, proj=proj,
                         profiles=profiles, profile=str(profiles / "t.yaml"),
                         kills=kills, opened=opened, script=str(script), tmp=tmp_path)
    try:
        yield ns
    finally:
        for r in list(app.runs.values()):
            if r.proc is not None and r.proc.poll() is None:
                r.proc.kill()
        for r in list(app.runs.values()):
            end = time.time() + 15
            while not r.done and time.time() < end:
                app.sync_machine()           # a build from outside ends when its lock is free
                time.sleep(0.05)
        httpd.shutdown()
        httpd.server_close()


# -------------------------------------------------------------------------
# helpers without the server
# -------------------------------------------------------------------------
def test_profile_name_of_reads_profile_key(tmp_path):
    p = tmp_path / "file-name.yaml"
    p.write_text("# header\nprofile: 'real-name'  # comment\nbiomes: {}\n")
    assert profile_name_of(str(p)) == "real-name"
    p.write_text("area: {}\n  profile: nested\n")
    assert profile_name_of(str(p)) == "unnamed"


def test_layer_has_import_across_chunk_boundary(tmp_path):
    p = tmp_path / "a.layer"
    p.write_bytes(b"x" * 13 + b"BB_River_7 {}")
    assert layer_has_import(str(p), chunk=16)        # token split over two chunks
    p.write_bytes(b"x" * 100 + b"BB_Ro ad_ BB_Tree_1")
    assert not layer_has_import(str(p), chunk=16)
    assert not layer_has_import(str(tmp_path / "missing.layer"))


def test_workbench_stop_targets_never_include_workbench():
    root = 4000
    table = [
        (root, 1, "powershell.exe", 100),
        (5001, root, "powershell.exe", 200),                 # Start-Job helper
        (5002, root, "ArmaReforgerWorkbench.exe", 200),      # Start-Process
        (5003, 5002, "powershell.exe", 300),                 # under Workbench
        (5004, root, "conhost.exe", 200),
        (5005, 5001, "conhost.exe", 250),
        (5006, root, "notepad.exe", 200),
        (5007, root, "powershell.exe", 50),                  # reused pid: older
        (5008, root, "pwsh.exe", None),                      # unknown start time
        (5009, root, "ArmaReforgerWorkbenchSteamDiag.exe", 200),
    ]
    got = workbench_stop_targets(root, table)
    assert got[0] == root
    assert sorted(got) == [root, 5001, 5004, 5005]
    assert srv._kill_argv(5001) == ["taskkill", "/PID", "5001", "/F"]


# -------------------------------------------------------------------------
# status / listings
# -------------------------------------------------------------------------
def test_status_and_workbench(gui):
    code, st = call(gui.base, "GET", "/api/status")
    assert code == 200
    assert st["engine_ok"] is False and "rasterio" in st["engine_warning"]
    assert st["engine_python"] == sys.executable
    assert st["addons_root"] == str(gui.addons) and st["active_run_id"] is None
    code, wb = call(gui.base, "GET", "/api/workbench")
    assert code == 200
    assert wb == {"windows": True, "powershell": True, "running": False, "tools": True,
                  "addons_root": str(gui.addons), "build_script": True}


def test_profiles_carry_profile_name(gui):
    code, j = call(gui.base, "GET", "/api/profiles")
    names = {p["name"]: p["profile_name"] for p in j["profiles"]}
    assert names == {"t": "tee", "worldwide": "worldwide"}


def test_bundles_listing(gui):
    now = time.time()
    make_bundle(gui.out, "old", mtime=now - 1000, roads=False, rivers=True, outlines=False)
    make_bundle(gui.out, "new", mtime=now, cell=2.0, rows=100, cols=120)
    half = gui.out / "half"
    half.mkdir()
    (half / "manifest.json").write_text("{}")              # no heightmap.asc
    (gui.out / "_gui_logs").mkdir()
    code, j = call(gui.base, "GET", "/api/bundles")
    assert code == 200
    bs = j["bundles"]
    assert [b["name"] for b in bs] == ["new", "old"]
    new = bs[0]
    assert new["cell_m"] == 2.0 and new["rows"] == 100 and new["cols"] == 120
    assert new["size_m"] == 240.0
    assert new["has_roads"] and new["has_outlines"] and not new["has_rivers"]
    assert bs[1]["has_rivers"] and not bs[1]["has_roads"] and not bs[1]["has_outlines"]
    assert abs(new["modified"] - now) < 2
    assert new["path"] == str(gui.out / "new")


def _make_addon(addons, name="My Map"):
    a = addons / name
    (a / "w1_Layers").mkdir(parents=True)
    (a / "addon.gproj").write_text("x")
    (a / "w1.ent").write_text("x")
    (a / "w1.ent.meta").write_text("x")
    (a / "w1_Layers" / "default.layer").write_text("Entity { }\n" * 50)
    (a / "w1_Layers" / "roads.layer").write_text("x" * 5000 + "SplineShapeEntity BB_Road_12 {}")
    (a / "w2.ent").write_text("x")
    (a / "w2_Layers").mkdir()
    (a / "w2_Layers" / "default.layer").write_text("MyOwnHouse {}")
    (a / "w2.build_progress.json").write_text("{}")
    return a


def test_resumable_only_for_unfinished_build(tmp_path):
    p = tmp_path / "w.build_progress.json"
    assert not srv.build_unfinished(str(p))                     # no file
    p.write_text(json.dumps({"signature": "s", "done": ["heights", "import"]}))
    assert srv.build_unfinished(str(p))
    p.write_text(json.dumps({"signature": "s", "done": ["heights", "t0_0", "textures"]}))
    assert not srv.build_unfinished(str(p))                     # finished build
    p.write_text(json.dumps({"signature": "s", "done": "heights"}))
    assert srv.build_unfinished(str(p))                         # 1-item array as string
    p.write_text("﻿" + json.dumps({"done": "textures"}), encoding="utf-8")
    assert not srv.build_unfinished(str(p))
    p.write_text("{broken")
    assert srv.build_unfinished(str(p))


def test_addons_listing(gui):
    code, j = call(gui.base, "GET", "/api/addons")
    assert code == 200 and j == {"root": str(gui.addons), "addons": []}  # no root yet
    _make_addon(gui.addons)
    (gui.addons / "not an addon").mkdir()
    code, j = call(gui.base, "GET", "/api/addons")
    assert [a["name"] for a in j["addons"]] == ["My Map"]
    worlds = {w["name"]: w for w in j["addons"][0]["worlds"]}
    assert set(worlds) == {"w1", "w2"}
    assert worlds["w1"] == {"name": "w1", "has_import": True, "resumable": False}
    assert worlds["w2"] == {"name": "w2", "has_import": False, "resumable": True}


# -------------------------------------------------------------------------
# tasks: argv, validation
# -------------------------------------------------------------------------
def test_cli_task_argv_lists(gui):
    app = gui.app
    make_bundle(gui.out, "tee")
    cases = [
        ({"kind": "run_full", "profile_path": gui.profile, "osm_source": "geofabrik",
          "no_osm": True, "limit_tiles": 2, "bundle": True},
         ["run-full", gui.profile, "--out", str(gui.out), "--osm-source", "geofabrik",
          "--no-osm", "--limit-tiles", "2", "--bundle"]),
        ({"kind": "run_full", "profile_path": gui.profile},
         ["run-full", gui.profile, "--out", str(gui.out)]),
        ({"kind": "bundle_full", "profile_path": gui.profile, "no_objects": True,
          "no_features": True, "no_roads": True, "objects_source": "osm",
          "no_seabed": True, "no_osm": True, "osm_source": "geofabrik"},
         ["bundle-full", gui.profile, "--out", str(gui.out), "--no-objects",
          "--no-features", "--no-roads", "--no-seabed", "--no-osm",
          "--objects-source", "osm", "--osm-source", "geofabrik"]),
        ({"kind": "enfusion_write", "bundle": "tee"},
         ["enfusion", str(gui.out / "tee"), "--write"]),
        ({"kind": "trees", "bundle": "tee", "year": 2022},
         ["trees", str(gui.out / "tee"), "--year", "2022"]),
        ({"kind": "doctor", "profile_path": gui.profile},
         ["doctor", gui.profile, "--out", str(gui.out), "--json"]),
    ]
    for req, args in cases:
        code, j = call(gui.base, "POST", "/api/task", req)
        assert code == 200, j
        assert j["kind"] == req["kind"] and j["label"]
        run = wait_done(app, j["run_id"])
        assert run.cmd == [sys.executable, "-u", "-m", "biome_brain.cli"] + args
        assert run.rc == 0
        # the stub saw exactly that argv, one element per argument
        stub_line = next(ln for ln in run.snapshot(0) if ln.startswith("STUB "))
        assert json.loads(stub_line[5:]) == run.cmd
    # run_full out dir: <name>_full, or <name> with --bundle
    runs = sorted(app.runs.values(), key=lambda r: r.started)
    assert runs[0].out_dir == str(gui.out / "tee")
    assert runs[1].out_dir == str(gui.out / "tee_full")


def test_popen_gets_argv_list_without_shell(gui, monkeypatch):
    seen = []
    real = subprocess.Popen

    def spy(argv, *a, **kw):
        seen.append((argv, kw))
        return real(argv, *a, **kw)

    monkeypatch.setattr(srv.subprocess, "Popen", spy)
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "doctor", "profile_path": gui.profile})
    assert code == 200
    wait_done(gui.app, j["run_id"])
    argv, kw = seen[-1]
    assert isinstance(argv, list) and not kw.get("shell", False)


def test_doctor_report_parsed(gui):
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "doctor", "profile_path": gui.profile})
    wait_done(gui.app, j["run_id"])
    code, rep = call(gui.base, "GET", f"/api/runs/{j['run_id']}/report")
    assert rep["done"] and rep["rc"] == 0 and rep["kind"] == "doctor"
    assert rep["report"]["profile"] == "tee"


@pytest.mark.parametrize("req, needle", [
    ({"kind": "nope"}, "Unknown task"),
    ({"kind": "run_full"}, "profile"),
    ({"kind": "run_full", "profile_path": "C:/Windows/win.ini"}, "profiles folder"),
    ({"kind": "run_full", "profile_path": "PROFILE", "osm_source": "ftp"}, "overpass"),
    ({"kind": "run_full", "profile_path": "PROFILE", "limit_tiles": "abc"}, "whole number"),
    ({"kind": "run_full", "profile_path": "PROFILE", "limit_tiles": 0}, "between"),
    ({"kind": "bundle_full", "profile_path": "PROFILE", "objects_source": "x"}, "auto"),
    ({"kind": "bundle_full", "profile_path": "PROFILE", "osm_source": "ftp"}, "overpass"),
    ({"kind": "enfusion_write", "bundle": "missing"}, "No built map"),
    ({"kind": "enfusion_write", "bundle": "../out"}, "No built map"),
    ({"kind": "trees", "bundle": "b"}, "No built map"),
    ({"kind": "trees", "bundle": "tee", "year": "abc"}, "year like 2024"),
    ({"kind": "doctor", "profile_path": "PROFILE/../../stub.py"}, "profiles folder"),
])
def test_task_validation_errors(gui, req, needle):
    make_bundle(gui.out, "tee")
    req = {k: (v.replace("PROFILE", gui.profile) if isinstance(v, str) else v)
           for k, v in req.items()}
    code, j = call(gui.base, "POST", "/api/task", req)
    assert code == 400, j
    assert needle in j["error"]
    assert not gui.app.runs


def test_bad_json_is_400(gui):
    code, j = call(gui.base, "POST", "/api/task", b"{not json")
    assert code == 400 and j["error"] == "bad json"


# -------------------------------------------------------------------------
# Workbench build
# -------------------------------------------------------------------------
def _wb(gui, **kw):
    req = {"kind": "workbench_build", "bundle": "tee", "addon": "My Map", "world": "w1"}
    req.update(kw)
    return call(gui.base, "POST", "/api/task", req)


def test_workbench_argv(gui):
    make_bundle(gui.out, "tee")
    code, j = _wb(gui, addon="Fresh Map", world="pointsur", title="Point Sur",
                  tile_size=1024, no_roads=True, no_objects=True, no_vegetation=True,
                  no_auto_approve=True)
    assert code == 200, j
    run = wait_done(gui.app, j["run_id"])
    assert run.cmd == [
        "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", gui.app.build_script, "-Bundle", str(gui.out / "tee"),
        "-AddonDir", str(gui.addons / "Fresh Map"), "-World", "pointsur",
        "-Title", "Point Sur", "-TileSize", "1024", "-NoRoads", "-NoObjects",
        "-NoVegetation", "-NoAutoApprove"]
    assert run.kind == "workbench_build" and run.out_dir == str(gui.addons / "Fresh Map")
    assert gui.addons.is_dir()           # addons root created for the script


@pytest.mark.parametrize("kw, needle", [
    ({"world": "bad name"}, "World name"),
    ({"world": ""}, "World name"),
    ({"world": "x" * 65}, "World name"),
    ({"addon": "../escape"}, "Addon name"),
    ({"addon": "a/b"}, "Addon name"),
    ({"addon": "a\\b"}, "Addon name"),
    ({"addon": ".."}, "Addon name"),
    ({"addon": "."}, "Addon name"),
    ({"addon": "x" * 81}, "Addon name"),
    ({"addon": "name."}, "Addon name"),
    ({"tile_size": 100}, "Tile size"),
    ({"tile_size": 9000}, "Tile size"),
    ({"tile_size": "big"}, "whole number"),
    ({"title": "-Update"}, "Title"),
    ({"title": 'say "hi"'}, "Title"),
    ({"bundle": "nope"}, "No built map"),
    ({"update": True, "resume": True}, "not both"),
])
def test_workbench_validation(gui, kw, needle):
    make_bundle(gui.out, "tee")
    code, j = _wb(gui, **kw)
    assert code == 400, j
    assert needle in j["error"]
    assert not gui.app.runs


def test_workbench_existing_import_needs_update(gui):
    make_bundle(gui.out, "tee")
    _make_addon(gui.addons)
    code, j = _wb(gui)                                   # w1 holds BB_Road_
    assert code == 400 and "update" in j["error"] and "already" in j["error"]
    code, j = _wb(gui, world="w2")                       # w2 has no import
    assert code == 200, j
    wait_done(gui.app, j["run_id"])
    code, j = _wb(gui, update=True)
    assert code == 200, j
    run = wait_done(gui.app, j["run_id"])
    assert run.cmd[-1] == "-Update" and "-Resume" not in run.cmd
    code, j = _wb(gui, resume=True)
    assert code == 200, j
    run = wait_done(gui.app, j["run_id"])
    assert run.cmd[-1] == "-Resume" and "-Update" not in run.cmd


def test_workbench_needs_windows_and_powershell(gui):
    make_bundle(gui.out, "tee")
    gui.app.is_windows = False
    code, j = _wb(gui)
    assert code == 400 and "Windows" in j["error"]
    gui.app.is_windows = True
    gui.app.powershell = None
    code, j = _wb(gui)
    assert code == 400 and "PowerShell" in j["error"]


def test_workbench_cancel_never_targets_workbench(gui, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "60")
    make_bundle(gui.out, "tee")
    code, j = _wb(gui, addon="Fresh", world="w")
    assert code == 200, j
    rid = j["run_id"]
    wait_lines(gui.app, rid, "tick")
    run = gui.app.runs[rid]
    root = run.proc.pid
    gui.app.process_table = lambda: [
        (root, 1, "python.exe", 100),
        (7001, root, "powershell.exe", 200),
        (7002, root, "ArmaReforgerWorkbench.exe", 200),
        (7003, 7002, "powershell.exe", 300),
        (7004, root, "conhost.exe", 200),
    ]
    code, c = call(gui.base, "POST", f"/api/runs/{rid}/cancel")
    assert code == 200 and c["cancelled"] is True
    run = wait_done(gui.app, rid)
    assert run.cancelled
    targets = [int(a[a.index("/PID") + 1]) for a in gui.kills]
    assert targets[0] == root and sorted(targets) == sorted([root, 7001, 7004])
    assert 7002 not in targets and 7003 not in targets
    for argv in gui.kills:
        assert argv[0] == "taskkill" and "/T" not in argv and "/IM" not in argv
    log = "\n".join(run.snapshot(0))
    assert 'press "Build my map" again' in log and "Workbench was not closed" in log
    # the line that says how to go on is written before any kill, so the log file and a page
    # reading the stream both have it
    logf = (gui.out / "_gui_logs" / f"{rid}.log").read_text(encoding="utf-8")
    assert 'press "Build my map" again' in logf
    logs, done = read_stream(gui.base, rid)
    assert done["cancelled"] is True
    assert any("Build my map" in ln for _, ln in logs)


def test_workbench_refused_while_another_build_script_runs(gui):
    make_bundle(gui.out, "tee")
    gui.app.foreign_builds = lambda: [9676]
    code, j = _wb(gui, addon="Fresh", world="w", resume=True)
    assert code == 409, j
    assert "outside this window" in j["error"] and j["active_run_id"] is None
    assert not any(r.kind == "workbench_build" for r in gui.app.runs.values())
    gui.app.foreign_builds = lambda: []
    code, j = _wb(gui, addon="Fresh", world="w")
    assert code == 200, j
    wait_done(gui.app, j["run_id"])


def test_foreign_build_query_skips_our_own_runs(gui, monkeypatch):
    seen = []

    def fake_run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="4242\r\n5555\r\n", stderr="")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    app = gui.app
    app.process_table = lambda: [(31, 1, "powershell.exe", 1),
                                 (32, 31, "ArmaReforgerWorkbench.exe", 2)]
    r = srv.Run("x", None)
    r.proc = SimpleNamespace(pid=5555)
    app.runs["x"] = r
    try:
        assert App._foreign_builds(app) == [31, 4242]
    finally:
        del app.runs["x"]
    argv = seen[-1]
    assert argv[0] == "powershell.exe" and "-Command" in argv
    # the query cannot match its own command line
    assert "Build-EnfusionMap.ps1" not in argv[-1]
    app.is_windows = False
    assert App._foreign_builds(app) == []


# -------------------------------------------------------------------------
# lock, runs list, streams, logs
# -------------------------------------------------------------------------
def test_single_run_lock(gui, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "60")
    make_bundle(gui.out, "tee")
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "bundle_full", "profile_path": gui.profile})
    assert code == 200
    rid = j["run_id"]
    wait_lines(gui.app, rid, "tick")
    for path, body in [
        ("/api/task", {"kind": "run_full", "profile_path": gui.profile}),
        ("/api/task", {"kind": "trees", "bundle": "tee"}),
        ("/api/run", {"profile_path": gui.profile}),
        ("/api/dempreview", {"profile_path": gui.profile}),
    ]:
        code, b = call(gui.base, "POST", path, body)
        assert code == 409, (path, b)
        assert b["active_run_id"] == rid and b["error"]
    # validation still comes first: a bad request is 400, not 409
    code, b = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "zzz"})
    assert code == 400
    # doctor is read-only and runs alongside
    monkeypatch.setenv("STUB_SLEEP", "0")
    code, d = call(gui.base, "POST", "/api/task",
                   {"kind": "doctor", "profile_path": gui.profile})
    assert code == 200
    wait_done(gui.app, d["run_id"])
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid
    code, st = call(gui.base, "GET", "/api/status")
    assert st["active_run_id"] == rid
    call(gui.base, "POST", f"/api/runs/{rid}/cancel")
    run = wait_done(gui.app, rid)
    assert run.cancelled
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] is None
    code, j = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 200                       # free again
    wait_done(gui.app, j["run_id"])


def test_runs_list_newest_first(gui):
    ids = []
    for _ in range(2):
        code, j = call(gui.base, "POST", "/api/task",
                       {"kind": "doctor", "profile_path": gui.profile})
        ids.append(j["run_id"])
        wait_done(gui.app, j["run_id"])
        time.sleep(0.02)
    code, j = call(gui.base, "GET", "/api/runs")
    assert code == 200
    assert [r["id"] for r in j["runs"]] == ids[::-1]
    r = j["runs"][0]
    assert set(r) >= {"id", "kind", "label", "started", "done", "rc", "cancelled",
                      "log_path"}
    assert r["done"] and r["rc"] == 0 and not r["cancelled"]
    assert r["log_path"] == str(gui.out / "_gui_logs" / f"{ids[1]}.log")


def test_stream_since_and_log_file(gui, monkeypatch):
    monkeypatch.setenv("STUB_LINES", "5")
    monkeypatch.setenv("STUB_RC", "3")
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "run_full", "profile_path": gui.profile})
    rid = j["run_id"]
    run = wait_done(gui.app, rid)
    lines = run.snapshot(0)
    logs, done = read_stream(gui.base, rid)
    assert [ln for _, ln in logs] == lines
    assert [i for i, _ in logs] == list(range(len(lines)))
    ended = done.pop("ended")
    assert done == {"rc": 3, "cancelled": False, "report": False, "lines": len(lines)}
    assert isinstance(ended, float) and ended > 0             # "Took ..." on the page
    logs2, done2 = read_stream(gui.base, rid, since=3)
    assert logs2 == logs[3:]
    assert done2["rc"] == 3
    logs3, _ = read_stream(gui.base, rid, since=999)
    assert logs3 == []
    # every line is also in <out>/_gui_logs/<id>.log
    log = (gui.out / "_gui_logs" / f"{rid}.log").read_text(encoding="utf-8")
    assert log.splitlines() == lines
    assert "line 4" in log
    code, body = call(gui.base, "GET", f"/api/runs/{rid}/log")
    assert code == 200 and body.decode("utf-8").splitlines() == lines


def test_stream_live_reconnect(gui, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "1.5")
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "run_full", "profile_path": gui.profile})
    rid = j["run_id"]
    logs, done = read_stream(gui.base, rid, since=2)   # joins mid-run
    run = gui.app.runs[rid]
    assert run.done and done is not None
    assert [ln for _, ln in logs] == run.snapshot(0)[2:]


# -------------------------------------------------------------------------
# /api/run (small-map build)
# -------------------------------------------------------------------------
def test_run_job_out_dir_from_profile_name_and_fields(gui):
    stale = gui.out / "tee"
    stale.mkdir()
    (stale / "satellite_map.png").write_bytes(b"old")
    old = time.time() - 3600
    os.utime(stale / "satellite_map.png", (old, old))
    code, j = call(gui.base, "POST", "/api/run",
                   {"profile_path": gui.profile, "profile_name": "t", "origin": "supplied",
                    "window": [0, 0, 100, 100], "cell_m": 2})
    assert code == 200, j
    assert j["out_dir"] == str(gui.out / "tee") and j["kind"] == "run"
    run = wait_done(gui.app, j["run_id"])
    assert run.rc == 0 and run.report == {"biomes": 3}
    job = json.loads(next(ln for ln in run.snapshot(0) if ln.startswith("JOB "))[4:])
    assert job["seabed"] is True and job["debug"] is True
    assert job["profiles_dir"] == str(gui.profiles)
    assert job["out_root"] == str(gui.out)
    assert os.path.exists(gui.out / "_gui_logs" / f"{run.id}.job.json")
    # preview.png was written by this run; satellite_map.png is an old leftover
    code, _ = call(gui.base, "GET", f"/api/runs/{run.id}/preview.png")
    assert code == 200
    code, _ = call(gui.base, "GET", f"/api/runs/{run.id}/satellite.png")
    assert code == 404
    make_bundle(gui.out, "b")
    (gui.out / "b" / "satellite_map.png").write_bytes(b"x")
    code, _ = call(gui.base, "GET", "/api/bundles/b/satellite.png")
    assert code == 200
    os.utime(gui.out / "b" / "satellite_map.png", (old, old))
    code, _ = call(gui.base, "GET", f"/api/bundles/b/satellite.png?run={run.id}")
    assert code == 404


def test_run_job_seabed_false_passes_through(gui):
    code, j = call(gui.base, "POST", "/api/run",
                   {"profile_path": gui.profile, "seabed": False})
    run = wait_done(gui.app, j["run_id"])
    job = json.loads(next(ln for ln in run.snapshot(0) if ln.startswith("JOB "))[4:])
    assert job["seabed"] is False


def test_run_report_parse_error_logged(gui, monkeypatch):
    monkeypatch.setenv("STUB_REPORT", "{broken")
    code, j = call(gui.base, "POST", "/api/run", {"profile_path": gui.profile})
    run = wait_done(gui.app, j["run_id"])
    assert run.report is None
    assert any("could not read report.json" in ln for ln in run.snapshot(0))


def test_fetch_run_uses_worldwide_profile_name(gui):
    code, j = call(gui.base, "POST", "/api/run",
                   {"origin": "fetch", "fetch": {"lat": 36.3, "lon": -121.9,
                                                 "size_m": 1024, "cell_m": 2}})
    assert code == 200, j
    assert j["out_dir"] == str(gui.out / "worldwide")
    wait_done(gui.app, j["run_id"])


@pytest.mark.parametrize("job, needle", [
    ({"profile_path": "nope.yaml"}, "Profile not found"),
    ({"profile_path": "P", "window": [0, 0, "x", 10]}, "map area"),
    ({"profile_path": "P", "window": [10, 0, 0, 10]}, "map area"),
    ({"profile_path": "P", "window": [0, 0, 1e400, 10]}, "map area"),
    ({"profile_path": "P", "cell_m": -1}, "Cell size"),
    ({"profile_path": "P", "sources": {"roads": {"source": "tiger",
                                                  "tiger_year": "twenty"}}}, "TIGER year"),
    ({"profile_path": "P", "topo": ["C:/no/such/tile.tif"]}, "missing"),
    ({"profile_path": "P", "imagery": True, "imagery_year": "abc"}, "Satellite year"),
    ({"profile_path": "P", "imagery": True, "imagery_satmap": "C:/no/such/map.tif"},
     "Satellite map image"),
    ({"origin": "fetch", "fetch": {"lat": "x", "lon": 1, "size_m": 1, "cell_m": 1}}, "centre"),
    ({"origin": "fetch", "fetch": {"lat": 1, "lon": 1, "size_m": 1, "cell_m": 1,
                                   "roads": {"source": "tiger", "tiger_year": "x"}}},
     "TIGER year"),
])
def test_run_validation(gui, job, needle):
    if job.get("profile_path") == "P":
        job["profile_path"] = gui.profile
    code, j = call(gui.base, "POST", "/api/run", job)
    assert code == 400, j
    assert needle in j["error"]
    assert not gui.app.runs


# -------------------------------------------------------------------------
# uploads, open folder
# -------------------------------------------------------------------------
def test_upload_streams_and_never_overwrites(gui):
    up = gui.tmp / "uploads"
    hdr = {"Content-Type": "application/octet-stream"}
    c1, a = call(gui.base, "POST", "/api/upload", b"first", {**hdr, "X-Filename": "dem.tif"})
    c2, b = call(gui.base, "POST", "/api/upload", b"second", {**hdr, "X-Filename": "dem.tif"})
    assert c1 == c2 == 200
    assert a["path"] != b["path"]
    assert open(a["path"], "rb").read() == b"first"
    assert open(b["path"], "rb").read() == b"second"
    assert a["bytes"] == 5 and b["name"] == "dem.tif"
    # subpaths are kept, traversal is not
    c, g = call(gui.base, "POST", "/api/upload", b"g",
                {**hdr, "X-Filename": "../../veg.gdb/a%20b.gdbtable"})
    assert c == 200
    rp = os.path.realpath(g["path"])
    assert rp.startswith(os.path.realpath(up) + os.sep)
    assert rp.endswith(os.path.join("veg.gdb", "a b.gdbtable"))
    # a batch keeps a drop's files together
    c, s1 = call(gui.base, "POST", "/api/upload", b"s",
                 {**hdr, "X-Filename": "roads.shp", "X-Upload-Batch": "drop1"})
    c, s2 = call(gui.base, "POST", "/api/upload", b"d",
                 {**hdr, "X-Filename": "roads.dbf", "X-Upload-Batch": "drop1"})
    assert os.path.dirname(s1["path"]) == os.path.dirname(s2["path"]) == str(up / "drop1")
    c, e = call(gui.base, "POST", "/api/upload", b"s",
                {**hdr, "X-Filename": "x.tif", "X-Upload-Batch": "../bad"})
    assert c == 400


def test_upload_size_limit(gui):
    gui.app.max_upload = 10
    code, j = call(gui.base, "POST", "/api/upload", b"x" * 20,
                   {"Content-Type": "application/octet-stream", "X-Filename": "big.tif"})
    assert code == 413 and "limit" in j["error"]
    assert not os.path.exists(gui.tmp / "uploads" / gui.app.session / "big.tif")


def test_open_folder(gui):
    make_bundle(gui.out, "tee")
    _make_addon(gui.addons)
    assert call(gui.base, "POST", "/api/open", {"what": "out"}) == (200, {"opened": str(gui.out)})
    assert call(gui.base, "POST", "/api/open", {"what": "bundle", "name": "tee"})[0] == 200
    assert call(gui.base, "POST", "/api/open", {"what": "addon", "name": "My Map"})[0] == 200
    assert gui.opened == [str(gui.out), str(gui.out / "tee"), str(gui.addons / "My Map")]
    for body in ({"what": "bundle", "name": "../x"}, {"what": "addon", "name": "../x"},
                 {"what": "addon", "name": "Missing"}, {"what": "disk"}):
        code, j = call(gui.base, "POST", "/api/open", body)
        assert code == 400, body
    gui.app.is_windows = False
    code, j = call(gui.base, "POST", "/api/open", {"what": "out"})
    assert code == 400 and "Windows" in j["error"]
    assert len(gui.opened) == 3


# -------------------------------------------------------------------------
# jobs.py: input errors are plain lines, seabed/debug reach run_pipeline
# -------------------------------------------------------------------------
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_PROFILE = os.path.join(REPO, "profiles", "ca-central-coast.yaml")


def test_jobs_tiger_year_error(tmp_path, capsys):
    from biome_brain.webgui import jobs
    with pytest.raises(jobs.JobError, match="TIGER year"):
        jobs._tiger_year("abc")
    assert jobs._tiger_year("") == 2024 and jobs._tiger_year(" 2022 ") == 2022
    job = tmp_path / "j.json"
    job.write_text(json.dumps({
        "out_root": str(tmp_path / "out"), "profile_path": REAL_PROFILE,
        "sources": {"roads": {"source": "tiger", "tiger_year": "abc"}}}))
    assert jobs.main(["run", str(job)]) == 1
    out = capsys.readouterr().out
    assert "error: TIGER year must be a year like 2024" in out
    assert "Traceback" not in out


def test_jobs_seabed_and_debug_pass_through(tmp_path, monkeypatch):
    from biome_brain import pipeline
    from biome_brain.webgui import jobs
    seen = {}
    monkeypatch.setattr(pipeline, "run_pipeline", lambda prof, **kw: seen.update(kw) or 0)
    job = tmp_path / "j.json"
    job.write_text(json.dumps({
        "out_root": str(tmp_path / "out"), "profile_path": REAL_PROFILE,
        "topo": [str(tmp_path / "dem.tif")], "auto_bathy": False,
        "seabed": False, "debug": False}))
    assert jobs.main(["run", str(job)]) == 0
    assert seen["seabed"] is False and seen["debug"] is False
    job.write_text(json.dumps({
        "out_root": str(tmp_path / "out"), "profile_path": REAL_PROFILE,
        "topo": [str(tmp_path / "dem.tif")], "auto_bathy": False}))
    assert jobs.main(["run", str(job)]) == 0
    assert seen["seabed"] is True and seen["debug"] is True


def test_jobs_mosaic_refuses_mixed_crs(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    import numpy as np
    from rasterio.transform import from_origin
    from biome_brain.webgui import jobs
    paths = []
    for name, crs in (("a.tif", "EPSG:26910"), ("b.tif", "EPSG:32610")):
        p = str(tmp_path / name)
        with rasterio.open(p, "w", driver="GTiff", width=4, height=4, count=1,
                           dtype="float32", crs=crs,
                           transform=from_origin(500000, 4000000, 1, 1)) as d:
            d.write(np.zeros((4, 4), "float32"), 1)
        paths.append(p)
    with pytest.raises(jobs.JobError, match="different coordinate systems"):
        jobs._mosaic(paths, str(tmp_path / "m.tif"))
    assert not os.path.exists(tmp_path / "m.tif")


# -------------------------------------------------------------------------
# review fixes: open by path, local-only requests, lock and stop races,
# preview mosaic, upload clean-up
# -------------------------------------------------------------------------
def test_open_folder_by_path(gui):
    make_bundle(gui.out, "tee")
    code, j = call(gui.base, "POST", "/api/open", {"path": str(gui.out / "tee")})
    assert code == 200, j
    # the addons root itself is made and opened (a brand-new addon)
    code, j = call(gui.base, "POST", "/api/open", {"path": str(gui.addons)})
    assert code == 200, j
    assert gui.addons.is_dir()
    assert gui.opened == [str(gui.out / "tee"), str(gui.addons)]
    # outside both roots, a missing folder, or a file: refused
    (gui.out / "tee" / "run.bat").write_text("echo")
    for p in (str(gui.tmp), str(gui.out / ".." / "proj"), str(gui.out / "nope"),
              str(gui.out / "tee" / "run.bat"), ""):
        code, j = call(gui.base, "POST", "/api/open", {"path": p})
        assert code == 400, p
    assert len(gui.opened) == 2


def _raw(base, method, path, body=b"", headers=None):
    req = urllib.request.Request(base + path, data=body, method=method,
                                 headers=headers or {})
    try:
        with _opener.open(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_other_sites_cannot_start_builds(gui):
    body = json.dumps({"kind": "run_full", "profile_path": gui.profile}).encode()
    # a no-cors form post from another page arrives as text/plain
    code, _ = _raw(gui.base, "POST", "/api/task", body, {"Content-Type": "text/plain"})
    assert code == 415
    code, _ = _raw(gui.base, "POST", "/api/task", body,
                   {"Content-Type": "application/json", "Origin": "http://evil.example"})
    assert code == 403
    code, _ = _raw(gui.base, "POST", "/api/task", body,
                   {"Content-Type": "application/json", "Origin": "null"})
    assert code == 403
    # DNS rebinding: a foreign Host is refused for GET and POST
    code, _ = _raw(gui.base, "GET", "/api/runs", None, {"Host": "evil.example:8713"})
    assert code == 403
    code, _ = _raw(gui.base, "POST", "/api/task", body,
                   {"Content-Type": "application/json", "Host": "evil.example:8713"})
    assert code == 403
    code, _ = _raw(gui.base, "POST", "/api/runs/abc/cancel", b"", {"Content-Type": "text/plain"})
    assert code == 415
    assert not gui.app.runs
    # the page's own requests still work
    host = gui.base[len("http://"):]
    code, j = call(gui.base, "POST", "/api/task", {"kind": "doctor", "profile_path": gui.profile},
                   {"Origin": gui.base})
    assert code == 200, j
    wait_done(gui.app, j["run_id"])
    code, _ = _raw(gui.base, "GET", "/api/runs", None,
                   {"Host": "localhost:" + host.split(":")[1]})
    assert code == 200


def test_upload_needs_a_file_name(gui):
    code, j = call(gui.base, "POST", "/api/upload", b"data",
                   {"Content-Type": "text/plain"})
    assert code == 400 and "file name" in j["error"]
    assert not (gui.tmp / "uploads" / gui.app.session / "upload.tif").exists()


def test_failed_start_frees_the_lock(gui):
    def boom(argv):
        raise PermissionError("OneDrive holds the file")

    gui.app.argv_filter = boom
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "run_full", "profile_path": gui.profile})
    assert code == 500
    dead = next(iter(gui.app.runs.values()))
    assert dead.done and dead.rc == 1
    assert any("could not start" in ln for ln in dead.snapshot(0))
    assert gui.app.active_run() is None
    gui.app.argv_filter = lambda argv: [sys.executable, str(gui.tmp / "stub.py")] + argv
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "run_full", "profile_path": gui.profile})
    assert code == 200, j
    wait_done(gui.app, j["run_id"])


def test_stop_pressed_while_the_process_starts_is_applied(gui, monkeypatch):
    monkeypatch.setenv("STUB_SLEEP", "60")
    real = subprocess.Popen

    def popen(argv, *a, **kw):
        for r in gui.app.runs.values():          # Stop lands before proc is set
            if r.proc is None and not r.done:
                assert r.cancel() is False
        return real(argv, *a, **kw)

    monkeypatch.setattr(srv.subprocess, "Popen", popen)
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "bundle_full", "profile_path": gui.profile})
    assert code == 200, j
    t0 = time.time()
    run = wait_done(gui.app, j["run_id"], timeout=20)
    assert run.cancelled and time.time() - t0 < 20     # stopped, not run for 60 s
    assert any("stop requested" in ln for ln in run.snapshot(0))


def test_preview_uses_its_own_mosaic(gui, monkeypatch):
    jobs_seen = []

    def fake_run(argv, **kw):
        with open(argv[-1]) as f:
            jobs_seen.append(json.load(f))
        return subprocess.CompletedProcess(argv, 1, stdout='{"error": "x"}', stderr="")

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    for _ in range(2):
        code, j = call(gui.base, "POST", "/api/dempreview",
                       {"profile_path": gui.profile, "topo": ["a.tif", "b.tif"]})
        assert code == 200 and j["error"] == "x"
    a, b = (jb["mosaic_path"] for jb in jobs_seen)
    assert a != b
    prev = os.path.realpath(gui.tmp / "uploads" / "_preview")
    assert os.path.dirname(os.path.realpath(a)) == prev
    assert "_gui_merge" not in a


def test_jobs_preview_writes_the_given_mosaic(tmp_path, monkeypatch, capsys):
    pytest.importorskip("rasterio")
    from biome_brain.webgui import jobs
    seen = []

    def fake_mosaic(tiles, dest):
        seen.append(dest)
        raise jobs.JobError("stop here")

    monkeypatch.setattr(jobs, "_mosaic", fake_mosaic)
    job = tmp_path / "p.json"
    job.write_text(json.dumps({"profile_path": REAL_PROFILE, "topo": ["a.tif", "b.tif"],
                               "out_root": str(tmp_path / "out"),
                               "mosaic_path": str(tmp_path / "mine.tif"),
                               "out_png": str(tmp_path / "p.png")}))
    assert jobs.cmd_preview(str(job)) == 1
    assert seen == [str(tmp_path / "mine.tif")]
    assert "stop here" in capsys.readouterr().out


def test_prune_uploads(tmp_path):
    up = tmp_path / "uploads"
    app = App(str(tmp_path), str(tmp_path / "profiles"), str(tmp_path / "out"), str(up))
    old = time.time() - 30 * 86400
    for name in ("oldbatch", "newbatch", app.session):
        (up / name / "sub").mkdir(parents=True)
        f = up / name / "sub" / "dem.tif"
        f.write_bytes(b"x")
        if name != "newbatch":
            os.utime(f, (old, old))
            os.utime(f.parent, (old, old))
            os.utime(f.parent.parent, (old, old))
    (up / "_preview").mkdir()
    (up / "_preview" / "demprev_a.png").write_bytes(b"x")
    os.utime(up / "_preview" / "demprev_a.png", (old, old))
    (up / "_preview" / "demprev_b.png").write_bytes(b"x")
    (up / "loose.tif").write_bytes(b"x")
    os.utime(up / "loose.tif", (old, old))
    gone = app.prune_uploads(14)
    assert sorted(os.path.basename(p) for p in gone) == ["demprev_a.png", "oldbatch"]
    assert (up / "newbatch").is_dir() and (up / app.session).is_dir()
    assert (up / "_preview" / "demprev_b.png").exists() and (up / "loose.tif").exists()
    assert App(str(tmp_path), "p", "o", str(tmp_path / "none")).prune_uploads() == []


def test_workbench_script_parents():
    table = [
        (16156, 18856, "powershell.exe", 100),                  # terminal running the script
        (9676, 16156, "ArmaReforgerWorkbenchSteamDiag.exe", 200),
        (14920, 16156, "powershell.exe", 210),                  # its Start-Job helper
        (500, 400, "ArmaReforgerWorkbench.exe", 50),            # parent gone (GUI run ended)
        (600, 700, "ArmaReforgerWorkbench.exe", 50),
        (700, 1, "powershell.exe", 90),                         # reused pid: newer than child
        (800, 900, "ArmaReforgerWorkbench.exe", 50),
        (900, 1, "explorer.exe", 10),                           # started by hand
    ]
    assert srv.workbench_script_parents(table) == [16156]
    assert srv.workbench_script_parents([]) == []


def test_imagery_satmap_goes_into_the_profile(tmp_path):
    from types import SimpleNamespace
    from biome_brain.webgui import jobs
    tif = tmp_path / "qgis.tif"
    tif.write_bytes(b"x")
    prof = SimpleNamespace(sources={"imagery": {"year": 2024}})
    jobs._apply_imagery(prof, {"imagery": True, "imagery_satmap": f'"{tif}"'})
    assert prof.sources["imagery"] == {"year": 2024, "enabled": True, "satmap_file": str(tif)}
    prof = SimpleNamespace(sources={})
    jobs._apply_imagery(prof, {"imagery": True})
    assert "satmap_file" not in prof.sources["imagery"]


# -------------------------------------------------------------------------
# One build per PC: builds this server did not start (runlock)
# -------------------------------------------------------------------------
from biome_brain import runlock                                    # noqa: E402
from biome_brain.webgui.server import ExternalRun, TranscriptFilter, \
    process_descendants, record_log                                # noqa: E402
from lockhelp import SRC, child_env, wait_for                      # noqa: E402


def second_app(gui):
    """A fresh server on the same folders: the GUI started (again) later."""
    app = App(str(gui.proj), str(gui.profiles), str(gui.out), str(gui.tmp / "uploads"),
              engine_python=sys.executable, addons_root=str(gui.addons))
    app.process_table = lambda: []
    app.foreign_builds = lambda: []
    return app


def end_record(rid, **kw):
    rec = {"v": 1, "run_id": rid, "kind": "run_full", "label": f"Big map: {rid[:3]}",
           "started_by": "command_line", "host": "python", "dedicated": True, "pid": 1,
           "pid_token": "1", "started": 1_700_000_000, "cmd": ["biome-brain", "run-full", "p"],
           "cwd": "", "log_path": "", "log_format": "plain", "out_dir": "", "profile": "p",
           "bundle": "", "addon": "", "world": "", "ended": 1_700_000_600, "rc": 0,
           "cancelled": False}
    rec.update(kw)
    os.makedirs(os.path.join(runlock.state_dir(), "runs"), exist_ok=True)
    runlock.write_json(os.path.join(runlock.state_dir(), "runs", rid + ".json"), rec)
    return rec


def test_transcript_filter_drops_header_and_footer():
    stars = "*" * 22
    head = [stars, "Windows PowerShell transcript start", "Start time: 20261211101500",
            "Username: PC\\secret-user", "Machine: SECRET-PC (Microsoft Windows NT 10.0)",
            "Host Application: powershell.exe -File Build-EnfusionMap.ps1", "Process ID: 4242",
            stars, "Transcript started, output file is C:\\x\\logs\\a.log"]
    body = ["$ Workbench: world", "", "== copying bundle", "tiles: 3 x 3", stars[:10]]
    foot = [stars, "Windows PowerShell transcript end", "End time: 20261211111500", stars]
    f = TranscriptFilter()
    out = []
    for ln in head:
        got = f.feed(ln)
        assert got == []                     # nothing of the header, not even part way
        out += got
    for ln in body + foot:
        out += f.feed(ln)
    assert out + f.flush() == body
    # a header cut short (the script died while writing it) is still dropped
    f = TranscriptFilter()
    assert [x for ln in head[:4] for x in f.feed(ln)] + f.flush() == []
    # 22 stars in ordinary output: the lines after it are not lost
    f = TranscriptFilter()
    lines = ["a", stars] + [f"line {i}" for i in range(40)]
    assert [x for ln in lines for x in f.feed(ln)] + f.flush() == lines
    f = TranscriptFilter()
    assert [x for ln in ["a", stars, "b"] for x in f.feed(ln)] + f.flush() == ["a", stars, "b"]


def test_record_log_only_follows_run_logs(tmp_path):
    rid = "a" * 12
    ok = os.path.join(runlock.log_dir(), rid + ".log")
    assert record_log({"run_id": rid, "log_path": ok}) == ok
    gl = str(tmp_path / "out" / "_gui_logs" / (rid + ".log"))
    assert record_log({"run_id": rid, "log_path": gl}) == gl
    for bad in (str(tmp_path / "secret.txt"), str(tmp_path / (rid + ".log")),
                os.path.join(runlock.log_dir(), "b" * 12 + ".log"), rid + ".log", "", None, 5):
        assert record_log({"run_id": rid, "log_path": bad}) is None


def test_process_descendants_checks_start_times():
    table = [(100, 1, "python.exe", 1000), (101, 100, "python.exe", 1500),
             (102, 101, "gdal.exe", 1600), (103, 100, "old.exe", 900),       # reused pid
             (104, 103, "child-of-old.exe", 2000), (105, 100, "x.exe", None),
             (106, 100, "ArmaReforgerWorkbench.exe", 1700), (107, 106, "y.exe", 1800),
             (200, 1, "other.exe", 1500)]
    assert sorted(process_descendants(100, "1000", table)) == [(101, "1500"), (102, "1600")]
    assert process_descendants(100, "", table) == []


def test_command_line_build_shows_up_streams_and_ends(gui, holders):
    make_bundle(gui.out, "tee")
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs == {"active_run_id": None, "runs": []}
    code, st = call(gui.base, "GET", "/api/status")
    assert st["state_dir"] == runlock.state_dir() and st["machine"] == {"busy": False,
                                                                        "run_id": None}
    # The GUI was open first; then a build starts in a terminal.
    p = holders.start(label="Big map: tee", kind="run_full",
                      env={"HOLDER_OUT": str(gui.out / "tee_full"), "HOLDER_PROFILE": "tee"})
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid and [r["id"] for r in runs["runs"]] == [rid]
    r = runs["runs"][0]
    assert r["external"] is True and r["started_by"] == "command_line" and r["host"] == "python"
    assert r["kind"] == "run_full" and r["label"] == "Big map: tee" and r["done"] is False
    assert r["pid"] == p.rec["pid"] and r["can_stop"] is True and r["stop_hint"] == ""
    assert r["started"] == p.rec["started"] and r["log_path"] == p.rec["log_path"]
    assert r["profile"] == "tee" and r["out_dir"] == str(gui.out / "tee_full") and r["out_here"]
    assert r["cmd"] == ["biome-brain", "run", "t.yaml"]
    code, st = call(gui.base, "GET", "/api/status")
    assert st["active_run_id"] == rid and st["machine"] == {"busy": True, "run_id": rid}
    assert isinstance(gui.app.runs[rid], ExternalRun)
    # its log arrives while it runs, from the first line
    wait_lines(gui.app, rid, "tick 3")
    live = gui.app.runs[rid].snapshot(0)
    assert live[:3] == ["$ Big map: tee", "$ biome-brain run t.yaml", "holder up"]
    assert p.poll() is None
    # every start is refused with its id; a profile check still runs
    for path, body in [("/api/task", {"kind": "run_full", "profile_path": gui.profile}),
                       ("/api/task", {"kind": "trees", "bundle": "tee"}),
                       ("/api/run", {"profile_path": gui.profile}),
                       ("/api/dempreview", {"profile_path": gui.profile})]:
        code, b = call(gui.base, "POST", path, body)
        assert code == 409 and b["active_run_id"] == rid and b["error"], (path, b)
    code, d = call(gui.base, "POST", "/api/task", {"kind": "doctor", "profile_path": gui.profile})
    assert code == 200
    wait_done(gui.app, d["run_id"])
    assert p.poll() is None and len(gui.kills) == 0
    # a page (re)loaded mid-run gets the whole log, then the end
    got = {}
    th = threading.Thread(target=lambda: got.update(zip(("logs", "done"),
                                                        read_stream(gui.base, rid))))
    th.start()
    time.sleep(0.5)
    assert holders.finish(p) == 0
    wait_for(lambda: call(gui.base, "GET", "/api/runs")[1]["active_run_id"] is None,
             what="the server to see the build end")
    th.join(timeout=30)
    assert not th.is_alive()
    lines = [ln for _, ln in got["logs"]]
    assert lines[:3] == live[:3] and lines[-1] == "holder out"
    assert lines == open(p.rec["log_path"], encoding="utf-8").read().splitlines()
    assert [i for i, _ in got["logs"]] == list(range(len(lines)))
    ended = got["done"].pop("ended")
    assert got["done"] == {"rc": 0, "cancelled": False, "report": False, "lines": len(lines)}
    assert ended >= p.rec["started"]
    # it is History now, once; and the PC is free again
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] is None
    mine = [r for r in runs["runs"] if r["id"] == rid]
    assert len(mine) == 1 and mine[0]["done"] and mine[0]["rc"] == 0 and not mine[0]["cancelled"]
    assert mine[0]["external"] and mine[0]["can_stop"] is False
    code, body = call(gui.base, "GET", f"/api/runs/{rid}/log")
    assert body.decode("utf-8").splitlines() == lines
    code, j = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 200
    wait_done(gui.app, j["run_id"])


def test_server_started_mid_run_adopts_it(gui, holders):
    p = holders.start(label="Bundle: tee", kind="bundle_full")
    rid = p.rec["run_id"]
    wait_for(lambda: "tick 5" in open(p.rec["log_path"], encoding="utf-8").read(), what="log")
    app = second_app(gui)                       # the GUI starts while the build runs
    app.sync_machine()
    assert app.active_run_id == rid and app.runs[rid].external
    with pytest.raises(srv.Busy) as e:
        app.check_idle()
    assert e.value.active_run_id == rid
    wait_for(lambda: "tick 5" in app.runs[rid].snapshot(0), what="the log to be read")
    assert app.runs[rid].snapshot(0)[:3] == ["$ Bundle: tee", "$ biome-brain run t.yaml",
                                             "holder up"]
    watcher = app.start_watcher(every=0.1)      # as serve() does
    try:
        assert holders.finish(p) == 0
        run = wait_done(app, rid)
        assert run.rc == 0 and not run.cancelled and run.snapshot(0)[-1] == "holder out"
        wait_for(lambda: app.active_run_id is None, what="the run to be let go")
        app.check_idle()
    finally:
        watcher.set()


def test_a_record_that_cannot_be_read_does_not_end_the_build_on_screen(gui, holders, monkeypatch):
    # Another program holds build.json open (or it is damaged) while the lock
    # is held: the GUI must keep showing the build, not call it "ended" and
    # unlock the forms for the rest of a multi-hour build.
    make_bundle(gui.out, "tee")
    p = holders.start(label="Big map: tee", kind="run_full")
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid
    ext = gui.app.runs[rid]
    real = runlock.read_sidecar
    monkeypatch.setattr(runlock, "read_sidecar", lambda: None)       # nobody can read it
    try:
        assert runlock.current() == (True, None)
        for _ in range(4):
            gui.app.sync_machine()
            time.sleep(0.1)
        code, runs = call(gui.base, "GET", "/api/runs")
        assert runs["active_run_id"] == rid and runs["runs"][0]["done"] is False
        code, b = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
        assert code == 409 and b["active_run_id"] == rid
    finally:
        monkeypatch.setattr(runlock, "read_sidecar", real)
    gui.app.sync_machine()
    assert gui.app.runs[rid] is ext and not ext.done and gui.app.active_run_id == rid
    # The same with the record damaged for good: still shown until the lock is free.
    with open(os.path.join(runlock.state_dir(), "build.json"), "w") as f:
        f.write("{{{")
    for _ in range(3):
        gui.app.sync_machine()
    assert not ext.done and gui.app.active_run_id == rid
    assert holders.finish(p) == 0
    wait_for(lambda: call(gui.base, "GET", "/api/runs")[1]["active_run_id"] is None,
             what="the server to see the build end")
    run = wait_done(gui.app, rid)
    assert run.rc == 0 and run.snapshot(0)[-1] == "holder out"


def test_unreadable_record_and_its_process_gone_is_over(gui, holders, monkeypatch):
    # Proof of the other kind: the build's own process is gone and something
    # else holds the lock (its record not readable yet). Then it is over.
    p = holders.start()
    rid = p.rec["run_id"]
    call(gui.base, "GET", "/api/runs")
    ext = gui.app.runs[rid]
    real = runlock.read_sidecar
    monkeypatch.setattr(runlock, "read_sidecar", lambda: None)
    gui.app.process_alive = lambda pid_, token_: False
    try:
        gui.app.sync_machine()
        wait_done(gui.app, rid)
        assert ext.done and gui.app.active_run_id is None
    finally:
        monkeypatch.setattr(runlock, "read_sidecar", real)
        gui.app.process_alive = runlock.pid_alive


def test_a_build_wrongly_shown_as_ended_is_followed_again(gui, holders):
    make_bundle(gui.out, "tee")
    p = holders.start(label="Big map: tee", kind="run_full")
    rid = p.rec["run_id"]
    call(gui.base, "GET", "/api/runs")
    old = gui.app.runs[rid]
    wait_lines(gui.app, rid, "tick 2")
    old.end()                                   # as if something had called it over
    wait_done(gui.app, rid)
    assert old.done and old.rc is None and gui.app.active_run_id is None
    assert runlock.current()[1]["run_id"] == rid          # yet it runs, and has no end record
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid
    assert [(r["id"], r["done"]) for r in runs["runs"]] == [(rid, False)]
    new = gui.app.runs[rid]
    assert new is not old and isinstance(new, ExternalRun)
    wait_lines(gui.app, rid, "tick 2")
    assert new.snapshot(0)[:3] == ["$ Big map: tee", "$ biome-brain run t.yaml", "holder up"]
    code, b = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 409 and b["active_run_id"] == rid
    assert holders.finish(p) == 0
    wait_for(lambda: call(gui.base, "GET", "/api/runs")[1]["active_run_id"] is None,
             what="the server to see the build end")
    run = wait_done(gui.app, rid)
    assert run is new and run.rc == 0
    # a build that did end is never taken up again
    gui.app.sync_machine()
    assert gui.app.runs[rid] is new and gui.app.active_run_id is None


def _page_fn(page: str, name: str) -> str:
    """The source of one of the page's functions."""
    m = re.search(r"\n  (?:async )?function %s\(.*?\n  }\n" % re.escape(name), page, re.S)
    assert m, name
    return m.group(0)


def test_page_shows_a_long_log_in_batches_and_says_what_happened(gui):
    code, body = call(gui.base, "GET", "/")
    assert code == 200
    page = body.decode("utf-8").replace("\r\n", "\n")
    # A log is replayed from line 1 whenever the page attaches to a build
    # (opened mid-run, History). One layout per line froze the page: 3,000
    # lines took 23 s. Per line the page only takes notes; it touches the
    # document once per batch.
    on_line, log_line, flush = (_page_fn(page, n) for n in ("onLine", "logLine", "flushLog"))
    for touch in ("scrollHeight", "scrollTop", "appendChild", "createElement", "textContent",
                  "classList", "el.logSum", "el.stLast"):
        assert touch not in on_line and touch not in log_line, touch
    assert "logLine(ln)" in on_line and "logQueue.push(text)" in log_line
    assert "setTimeout(flushLog" in log_line
    assert "createDocumentFragment" in flush and flush.count("el.console.scrollHeight") == 2
    assert "MAX_DOM_LINES" in flush and "el.logShow.title" in flush
    # the whole log is on the page before a result is shown; a new run starts clean
    assert _page_fn(page, "onDone").lstrip().split("\n")[1].strip().startswith("flushLog();")
    assert "dropLogQueue();" in _page_fn(page, "attach")
    # A build of this window that lost the start (exit 75) is explained, by
    # whichever path puts the winner in the box, and History does not call
    # it a failure.
    note = "Another build started first, so yours did not start. Showing it."
    assert page.count(f'"{note}"') == 1 and "const BUSY_RC = 75;" in page
    refresh = _page_fn(page, "refreshRuns")
    assert "view.id === lostRaceId" in refresh and "LOST_RACE_NOTE" in refresh
    assert "LOST_RACE_NOTE" in _page_fn(page, "onDone")
    assert 'if (r.rc === BUSY_RC) return ["", "did not start"];' in _page_fn(page, "runState")
    assert "Did not start" in _page_fn(page, "showTaskResult")
    # There is one GUI per PC: a build it started before a restart came "from
    # the GUI" (the command line's words), not from "another window".
    assert "in another Biome Brain window" not in page
    assert 'r.started_by === "gui" ? "from the GUI" : "from the command line"' in page


def test_killed_command_line_build_ends_as_unknown(gui, holders):
    make_bundle(gui.out, "tee")
    p = holders.start()
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid
    assert runlock.kill_process(p.rec["pid"], p.rec["pid_token"])     # taskkill /F, a crash
    p.wait(timeout=30)
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] is None
    [r] = runs["runs"]
    assert r["id"] == rid and r["done"] and r["rc"] is None and r["cancelled"] is False
    logs, done = read_stream(gui.base, rid)
    assert done["rc"] is None and done["cancelled"] is False and logs[2][1] == "holder up"
    assert runlock.read_end(rid)["rc"] is None
    code, j = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 200                          # the next build starts at once
    wait_done(gui.app, j["run_id"])


def test_gui_started_build_is_one_run(gui, holders, monkeypatch, tmp_path):
    # A real child that takes the build lock, as the engine does when the GUI
    # starts it: the server must not list it a second time as "external", and
    # must not be locked out by it.
    monkeypatch.setenv("PYTHONPATH", SRC)
    holder = tmp_path / "holder.py"
    holder.write_text(__import__("lockhelp").HOLDER, encoding="ascii")
    stop = tmp_path / "stop-own"
    gui.app.argv_filter = lambda argv: [sys.executable, "-u", str(holder), str(stop), "60", "0",
                                        "run_full", "label the GUI replaces"]
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "run_full", "profile_path": gui.profile, "bundle": True})
    assert code == 200
    rid = j["run_id"]
    rec = wait_for(lambda: runlock.current()[1], what="the child to take the lock")
    assert rec["run_id"] == rid and rec["started_by"] == "gui"
    assert rec["label"] == "Full map tiles: tee" == j["label"]
    wait_lines(gui.app, rid, "tick 2")
    for _ in range(3):
        gui.app.sync_machine()
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid and [r["id"] for r in runs["runs"]] == [rid]
    r = runs["runs"][0]
    assert r["external"] is False and r["started_by"] == "gui" and r["bundle"] == "tee"
    assert not isinstance(gui.app.runs[rid], ExternalRun)
    code, b = call(gui.base, "POST", "/api/task", {"kind": "bundle_full",
                                                   "profile_path": gui.profile})
    assert code == 409 and b["active_run_id"] == rid
    st = runlock.status()
    assert st["busy"] and st["run"]["run_id"] == rid and st["run"]["started_by"] == "gui"
    # the child's own log holds the output too (it outlives this server)
    assert "holder up" in open(rec["log_path"], encoding="utf-8").read()
    # A server that comes up now (the first one crashed) finds the same run.
    app2 = second_app(gui)
    app2.sync_machine()
    assert app2.active_run_id == rid and app2.runs[rid].started_by == "gui"
    wait_for(lambda: "tick 2" in app2.runs[rid].snapshot(0), what="the adopted log")
    assert app2.runs[rid].snapshot(0)[0] == "$ Full map tiles: tee"
    # Stop from the first server: its own run, its own way
    code, c = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert c == {"cancelled": True}
    run = wait_done(gui.app, rid)
    assert run.cancelled
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    end = wait_for(lambda: (runlock.read_end(rid) or {}).get("cancelled") and runlock.read_end(rid),
                   what="the stopped run's end record")
    assert end["started_by"] == "gui" and end["rc"] == run.rc
    app2.sync_machine()
    ext = wait_done(app2, rid)
    assert ext.cancelled and app2.active_run_id is None
    # one History entry after a restart
    app3 = second_app(gui)
    app3.sync_machine()
    assert list(app3.runs) == [rid] and app3.runs[rid].done and app3.runs[rid].cancelled
    assert app3.active_run_id is None


def test_own_finished_run_is_recorded_for_history(gui):
    make_bundle(gui.out, "tee")
    code, j = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    rid = j["run_id"]
    run = wait_done(gui.app, rid)
    end = wait_for(lambda: runlock.read_end(rid), what="the end record")
    assert end["rc"] == 0 and end["kind"] == "trees" and end["started_by"] == "gui"
    assert end["label"] == run.label and end["bundle"] == "tee"
    assert end["log_path"] == run.log_path
    code, d = call(gui.base, "POST", "/api/task", {"kind": "doctor", "profile_path": gui.profile})
    wait_done(gui.app, d["run_id"])
    time.sleep(0.3)
    assert runlock.read_end(d["run_id"]) is None             # a check is not a build
    # after a restart the build is in History, with its log
    app = second_app(gui)
    app.sync_machine()
    assert list(app.runs) == [rid]
    old = app.runs[rid]
    assert old.done and old.rc == 0 and old.external and old.started_by == "gui"
    assert old.snapshot(0) == run.snapshot(0)
    assert old.info()["can_stop"] is False and old.cancel() is False


def test_history_from_end_records(gui):
    logs = runlock.log_dir()
    os.makedirs(logs)
    secret = gui.tmp / "secret.txt"
    secret.write_text("do not show\n")
    stars = "*" * 22
    with open(os.path.join(logs, "c" * 12 + ".log"), "wb") as f:      # a build script's transcript
        f.write(("\ufeff" + "\r\n".join(
            [stars, "Windows PowerShell transcript start", "Username: PC\\secret-user",
             "Machine: SECRET-PC", stars, "Transcript started, output file is x",
             "$ Workbench: w\u00f6rld", "== done: all good",
             stars, "Windows PowerShell transcript end", "End time: 1", stars]) + "\r\n")
            .encode("utf-8"))
    with open(os.path.join(logs, "a" * 12 + ".log"), "w", encoding="utf-8") as f:
        f.write("$ Big map: aaa\nline one\nlast line without an end")
    (gui.out / "tee").mkdir()
    (gui.out / "tee" / "report.json").write_text('{"biomes": 3}')
    os.utime(gui.out / "tee" / "report.json", (1_700_000_300, 1_700_000_300))
    end_record("a" * 12, ended=1_700_000_600, log_path=os.path.join(logs, "a" * 12 + ".log"),
               out_dir=str(gui.out / "tee"))
    end_record("b" * 12, ended=1_700_000_500, rc=None, started_by="gui", label="<b>x</b>",
               log_path=str(secret), out_dir=str(gui.tmp / "elsewhere"))
    end_record("c" * 12, ended=1_700_000_700, rc=1, cancelled=True, host="powershell",
               kind="workbench_build", label="Workbench: w\u00f6rld", log_format="transcript",
               log_path=os.path.join(logs, "c" * 12 + ".log"), world="w\u00f6rld", addon="A")
    end_record("d" * 12, kind="../x", started="soon", label=7, cmd="rm", pid="1")
    with open(os.path.join(runlock.state_dir(), "runs", "e" * 12 + ".json"), "w") as f:
        f.write("{{{ garbage")
    code, runs = call(gui.base, "GET", "/api/runs")
    assert code == 200 and runs["active_run_id"] is None
    by = {r["id"]: r for r in runs["runs"]}
    assert set(by) == {"a" * 12, "b" * 12, "c" * 12, "d" * 12}
    a, b, c, d = (by[k * 12] for k in "abcd")
    assert a["done"] and a["rc"] == 0 and a["external"] and a["started_by"] == "command_line"
    assert a["started"] == 1_700_000_000 and a["ended"] == 1_700_000_600 and a["out_here"]
    assert b["rc"] is None and b["started_by"] == "gui" and b["label"] == "<b>x</b>"
    assert b["log_path"] is None                       # not a run log: never read
    assert b["out_dir"] == str(gui.tmp / "elsewhere") and b["out_here"] is False
    assert c["cancelled"] and c["kind"] == "workbench_build" and c["world"] == "w\u00f6rld"
    assert d["kind"] == "build" and d["label"] == "build" and d["cmd"] == [] and d["pid"] is None
    # logs are read on first use
    logs_a, done = read_stream(gui.base, "a" * 12)
    assert [ln for _, ln in logs_a] == ["$ Big map: aaa", "line one", "last line without an end"]
    assert done["rc"] == 0 and done["report"] is True
    code, rep = call(gui.base, "GET", f"/api/runs/{'a' * 12}/report")
    assert rep["report"] == {"biomes": 3}
    code, body = call(gui.base, "GET", f"/api/runs/{'b' * 12}/log")
    assert code == 200 and body == b""
    code, _ = call(gui.base, "GET", f"/api/runs/{'b' * 12}/preview.png")
    assert code == 404                                 # its folder is outside this GUI's
    code, body = call(gui.base, "GET", f"/api/runs/{'c' * 12}/log")
    text = body.decode("utf-8")
    assert text.splitlines() == ["$ Workbench: w\u00f6rld", "== done: all good"]
    assert "secret" not in text.lower() and "*" not in text
    # nothing to stop in History
    code, j = call(gui.base, "POST", f"/api/runs/{'a' * 12}/cancel", {})
    assert code == 200 and j == {"cancelled": False}


def test_stop_command_line_build_checks_who_it_stops(gui, holders):
    p = holders.start(label="Big map: tee", kind="run_full")
    rid, pid, token = p.rec["run_id"], p.rec["pid"], p.rec["pid_token"]
    call(gui.base, "GET", "/api/runs")
    calls = []

    # The process cannot be ended (it runs with more rights, say): nothing is
    # recorded as stopped while it is still running.
    gui.app.kill_process = lambda pid_, token_: calls.append((pid_, token_)) and False
    code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert code == 409 and "could not stop this build" in j["error"]
    assert calls == [(pid, token)] and p.poll() is None
    assert runlock.read_end(rid) is None and not gui.app.runs[rid].cancelled
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid and not runs["runs"][0]["done"]

    def real_kill(pid_, token_):
        calls.append((pid_, token_))
        return runlock.kill_process(pid_, token_)

    gui.app.kill_process = real_kill
    code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert code == 200 and j == {"cancelled": True}
    assert calls[1:] == [(pid, token)]                  # that process, by pid and start time
    assert gui.kills == []                              # no taskkill for a Python build
    assert p.wait(timeout=30) != 0                      # a wrapper script would see it failed
    end = runlock.read_end(rid)
    assert end["cancelled"] is True and end["rc"] == 1
    code, runs = call(gui.base, "GET", "/api/runs")
    run = wait_done(gui.app, rid)
    assert run.cancelled and run.rc == 1
    logs, done = read_stream(gui.base, rid)
    assert done["cancelled"] is True
    assert "$ stop requested: ending the build" in [ln for _, ln in logs]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] is None and len(runs["runs"]) == 1
    code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert j == {"cancelled": False}                    # already over


def test_stop_is_refused_for_a_script_in_the_persons_own_window(gui, holders):
    # A build script run inside an open PowerShell window: its pid is that
    # window. Stopping it would close the person's shell.
    p = holders.start(label="Workbench: world", kind="workbench_build",
                      pose=("powershell", False))
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    r = runs["runs"][0]
    assert r["id"] == rid and r["host"] == "powershell" and r["can_stop"] is False
    assert r["stop_hint"] == ("This build was started in a PowerShell window. Press Ctrl+C in "
                              "that window to stop it. Workbench stays open.")
    killed = []
    gui.app.kill_process = lambda *a: killed.append(a) or True
    code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert code == 409 and j == {"error": r["stop_hint"]}
    assert killed == [] and gui.kills == [] and p.poll() is None
    assert not gui.app.runs[rid].cancelled and runlock.read_end(rid) is None
    assert holders.finish(p) == 0


def test_stop_script_with_its_own_powershell_never_touches_workbench(gui, holders):
    p = holders.start(label="Workbench: world", kind="workbench_build",
                      pose=("powershell", True))
    rid, pid, token = p.rec["run_id"], p.rec["pid"], p.rec["pid_token"]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["runs"][0]["can_stop"] is True and runs["runs"][0]["host"] == "powershell"
    # the script's PowerShell, a helper job under it, and Workbench under it
    gui.app.process_table = lambda: [(pid, 1, "powershell.exe", int(token)),
                                     (999001, pid, "powershell.exe", int(token) + 5),
                                     (999002, pid, "ArmaReforgerWorkbench.exe", int(token) + 5),
                                     (999003, 999002, "powershell.exe", int(token) + 9)]
    kills = []

    def fake_taskkill(argv, **kw):
        kills.append(list(argv))
        if argv[2] == str(pid):
            runlock.kill_process(pid, token)
        return subprocess.CompletedProcess(argv, 0)

    gui.app.run_kill = fake_taskkill
    gui.app.kill_process = lambda *a: pytest.fail("a script is stopped with taskkill only")
    code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
    assert code == 200 and j == {"cancelled": True}
    assert kills == [["taskkill", "/PID", str(pid), "/F"],
                     ["taskkill", "/PID", "999001", "/F"]]      # never Workbench, never /T
    run = wait_done(gui.app, rid)
    assert run.cancelled
    lines = run.snapshot(0)
    assert any("Workbench is never closed" in ln for ln in lines)
    assert any(ln.startswith("Stopped. Workbench was not closed") for ln in lines)
    assert runlock.read_end(rid)["cancelled"] is True

    # A record whose pid is not the process that wrote it (a reused pid): no stop.
    p2 = holders.start(label="Workbench: world", kind="workbench_build",
                       pose=("powershell", True))
    call(gui.base, "GET", "/api/runs")
    gui.app.process_alive = lambda pid_, token_: False
    kills.clear()
    code, j = call(gui.base, "POST", f"/api/runs/{p2.rec['run_id']}/cancel", {})
    assert code == 409 and "stopped nothing" in j["error"] and kills == []
    assert p2.poll() is None


def test_out_folder_outside_this_gui_is_shown_not_used(gui, holders):
    outside = gui.tmp / "other-out" / "tee"
    outside.mkdir(parents=True)
    (outside / "preview.png").write_bytes(b"\x89PNG fake")
    (outside / "report.json").write_text('{"biomes": 9}')
    p = holders.start(env={"HOLDER_OUT": str(outside)})
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    r = runs["runs"][0]
    assert r["out_dir"] == str(outside) and r["out_here"] is False
    assert holders.finish(p) == 0
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    call(gui.base, "GET", "/api/runs")
    run = wait_done(gui.app, rid)
    assert run.report is None and run.out_dir is None
    code, _ = call(gui.base, "GET", f"/api/runs/{rid}/preview.png")
    assert code == 404
    code, j = call(gui.base, "POST", "/api/open", {"path": str(outside)})
    assert code == 400 and gui.opened == []


def test_second_gui_points_at_the_first(tmp_path):
    proj = tmp_path / "proj"
    (proj / "profiles").mkdir(parents=True)
    code = ("import sys\nfrom biome_brain.webgui import serve\n"
            "sys.exit(serve(project_root=sys.argv[1], out_root=sys.argv[2], port=0, "
            "open_browser=False))\n")
    script = tmp_path / "gui.py"
    script.write_text(code)

    def start(out):
        return subprocess.Popen([sys.executable, "-u", str(script), str(proj), out],
                                env=child_env(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    first = start("out")
    try:
        g = wait_for(lambda: (runlock.read_gui() or {}).get("url") and runlock.read_gui(),
                     timeout=90, what="the first GUI to come up")
        url = g["url"]
        assert url.startswith("http://127.0.0.1:") and not url.endswith(":8713/")
        assert g["project_root"] == str(proj) and g["out_root"] == str(proj / "out")
        code, st = call(url.rstrip("/"), "GET", "/api/status")
        assert code == 200 and st["state_dir"] == runlock.state_dir()
        # same project: it just says where the open one is, and exits 0
        second = start("out")
        out, _ = second.communicate(timeout=60)
        text = out.decode("utf-8", "replace")
        assert second.returncode == 0
        assert text.splitlines()[:2] == [f"Biome Brain is already open: {url}",
                                         "Use that window. Only one can run on this PC."]
        assert "output folder" not in text
        # another output folder: it also says what the open one works on
        third = start(str(tmp_path / "other-out"))
        out, _ = third.communicate(timeout=60)
        text = out.decode("utf-8", "replace")
        assert third.returncode == 0 and f"Biome Brain is already open: {url}" in text
        assert str(proj / "out") in text and "stop that 'biome-brain gui' first" in text
        assert first.poll() is None
    finally:
        first.kill()
        first.wait()
    # the first one died without tidying up: its record is stale, not a block
    wait_for(lambda: not runlock.probe("gui"), what="the GUI lock to be free")
    assert runlock.read_gui() is None
    assert runlock.acquire_gui() is True
    runlock.release_gui()


def test_gui_address_is_known_while_it_is_still_starting(tmp_path, monkeypatch, capsys):
    # Starting takes seconds (it looks for a Python that can load the engine).
    # A second `biome-brain gui` in that time (a double click) must still be
    # told the address, a refused build must name it, and a browser sent
    # there must find a port that takes the connection.
    proj = tmp_path / "proj"
    (proj / "profiles").mkdir(parents=True)
    seen = {}

    class Halt(Exception):
        pass

    def slow_engine_search(project_root):
        g = runlock.read_gui()
        seen["gui"] = g
        seen["second"] = srv._already_open(str(proj), str(proj / "out"), False)
        seen["busy"] = runlock.busy_message(None, g)
        host, port = g["url"][len("http://"):].rstrip("/").split(":")
        with socket.create_connection((host, int(port)), timeout=5):
            seen["connected"] = True
        raise Halt()

    monkeypatch.setattr(srv, "resolve_engine_python", slow_engine_search)
    with pytest.raises(Halt):
        srv.serve(project_root=str(proj), out_root="out", port=0, open_browser=False)
    url = seen["gui"]["url"]
    assert re.match(r"^http://127\.0\.0\.1:\d+/$", url) and not url.endswith(":8713/")
    assert seen["gui"]["project_root"] == str(proj) and seen["connected"]
    assert seen["second"] == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        f"Biome Brain is already open: {url}", "Use that window. Only one can run on this PC."]
    assert f"  Watch:   {url}" in seen["busy"]
    # it did not come up after all: nothing is left behind
    assert runlock.read_gui() is None and not runlock.probe("gui")
    assert not os.path.exists(os.path.join(runlock.state_dir(), "gui.json"))


WAITER = r"""
import sys, time
from biome_brain import runlock
def body():
    print("waiter in", flush=True)
    time.sleep(float(sys.argv[1]))
    return 0
while True:                      # a script that keeps trying until the PC is free
    rc = runlock.locked_run("run", "Small map: waiter", body, cmd=["biome-brain", "waiter"])
    if rc != runlock.BUSY_RC:
        sys.exit(rc)
    time.sleep(0.05)
"""


def test_stop_with_another_build_waiting_in_line(gui, holders, tmp_path):
    # The moment the stopped build is gone, a waiting one takes the PC. The
    # stopped one must still end up "stopped" (not "ended, not known how"),
    # once, and the new one must show as a run of its own.
    p = holders.start(label="Big map: first", kind="run_full")
    rid = p.rec["run_id"]
    call(gui.base, "GET", "/api/runs")
    script = tmp_path / "waiter.py"
    script.write_text(WAITER, encoding="ascii")
    waiter = subprocess.Popen([sys.executable, "-u", str(script), "3"], env=child_env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.0)
        assert waiter.poll() is None and runlock.current()[1]["run_id"] == rid
        code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
        assert code == 200 and j == {"cancelled": True}
        end = runlock.read_end(rid)
        assert end["cancelled"] is True and end["rc"] == 1
        wait_for(lambda: (runlock.current()[1] or {}).get("label") == "Small map: waiter",
                 what="the waiting build to start")
        code, runs = call(gui.base, "GET", "/api/runs")
        by = {r["id"]: r for r in runs["runs"]}
        assert len(runs["runs"]) == len(by) == 2
        assert by[rid]["done"] and by[rid]["cancelled"] and by[rid]["rc"] == 1
        other = by[runs["active_run_id"]]
        assert other["id"] != rid and other["label"] == "Small map: waiter" and not other["done"]
        assert waiter.wait(timeout=60) == 0
        wait_for(lambda: call(gui.base, "GET", "/api/runs")[1]["active_run_id"] is None,
                 what="the second build to end")
        code, runs = call(gui.base, "GET", "/api/runs")
        assert sorted((r["rc"], r["cancelled"]) for r in runs["runs"]) == [(0, False), (1, True)]
        assert runlock.read_end(rid)["cancelled"] is True       # and it stayed that way
    finally:
        if waiter.poll() is None:
            waiter.kill()
        waiter.wait()


def test_refused_gui_start_shows_the_winner(gui, holders, monkeypatch):
    # A terminal build and a GUI build start in the same instant and the
    # terminal wins: the GUI's child exits 75. That is not a build: no History
    # record for it, and the winner is the active run right away.
    make_bundle(gui.out, "tee")
    real_sync = gui.app.sync_machine
    gui.app.sync_machine = lambda: None              # the server has not looked yet
    p = holders.start(label="Big map: winner", kind="run_full")
    monkeypatch.setenv("STUB_RC", "75")
    code, j = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 200
    gui.app.sync_machine = real_sync
    run = wait_done(gui.app, j["run_id"])
    assert run.rc == 75
    wait_for(lambda: gui.app.active_run_id == p.rec["run_id"], what="the winner to show")
    time.sleep(0.3)
    assert runlock.read_end(j["run_id"]) is None
    code, b = call(gui.base, "POST", "/api/task", {"kind": "trees", "bundle": "tee"})
    assert code == 409 and b["active_run_id"] == p.rec["run_id"]
    assert holders.finish(p) == 0


# -------------------------------------------------------------------------
# One build per PC: the Workbench scripts (enfusion/tools/RunLock.ps1), with a
# real PowerShell that takes the lock. A stand-in script, never Workbench.
# -------------------------------------------------------------------------
from lockhelp import PS, PS_ARGS, PS_HOLDER, TOOLS                 # noqa: E402

needs_ps = pytest.mark.skipif(PS is None or os.name != "nt", reason="needs Windows PowerShell")


@needs_ps
def test_build_script_in_a_terminal_shows_with_its_log(gui, holders):
    make_bundle(gui.out, "tee")
    p = holders.start_ps(world="pointsur", args=("-TileSize", 1024),
                         env={"HOLDER_OUT": str(gui.addons / "My Map")})
    rid = p.rec["run_id"]
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid and [r["id"] for r in runs["runs"]] == [rid]
    r = runs["runs"][0]
    assert r["external"] is True and r["host"] == "powershell" and r["kind"] == "workbench_build"
    assert r["label"] == "Workbench: pointsur" and r["started_by"] == "command_line"
    assert r["pid"] == p.pid and r["can_stop"] is True and r["stop_hint"] == ""
    assert (r["bundle"], r["addon"], r["world"]) == ("b", "my addon", "pointsur")
    assert r["out_dir"] == str(gui.addons / "My Map") and r["out_here"] is True
    assert r["log_path"] == p.rec["log_path"]
    # the log arrives while it runs, without the transcript's header (user
    # name, PC name), and with the line the page reads the tile size from
    wait_lines(gui.app, rid, "tick 3")
    live = gui.app.runs[rid].snapshot(0)
    assert live[0] == "$ Workbench: pointsur"
    assert live[1].startswith("$ ") and "holder.ps1" in live[1] and " -TileSize 1024" in live[1]
    assert live[2:6] == ["holder up", "", "== step one", "tick 0"]
    assert not any("*****" in ln or "Username" in ln or "Machine:" in ln for ln in live)
    # every start is refused with its id, a Workbench build too
    for req in ({"kind": "workbench_build", "bundle": "tee", "addon": "My Map", "world": "w1"},
                {"kind": "trees", "bundle": "tee"}):
        code, b = call(gui.base, "POST", "/api/task", req)
        assert code == 409 and b["active_run_id"] == rid, b
    assert p.poll() is None and gui.kills == []
    assert holders.finish(p) == 0
    wait_for(lambda: call(gui.base, "GET", "/api/runs")[1]["active_run_id"] is None,
             what="the server to see the script end")
    run = wait_done(gui.app, rid)
    assert run.rc == 0 and not run.cancelled
    logs, done = read_stream(gui.base, rid)
    lines = [ln for _, ln in logs]
    assert lines[:3] == live[:3] and lines[-1] == "holder out"
    assert not any("*****" in ln or "transcript" in ln for ln in lines)
    assert done["rc"] == 0 and done["cancelled"] is False


@needs_ps
def test_stop_a_real_build_script_leaves_what_it_started(gui, holders, tmp_path):
    # The real thing end to end: the real process list, the real taskkill, on
    # a script of our own that has started another program (as the build
    # script starts Workbench). Only the script's PowerShell ends.
    out = open(tmp_path / "out.txt", "wb")
    p = holders.start_ps(mode="child", stdout=out, env={"HOLDER_CHILD": sys.executable})
    out.close()
    rid = p.rec["run_id"]
    child = int(wait_for(lambda: __import__("re").search(
        r"CHILD=(\d+)", (tmp_path / "out.txt").read_text("utf-8", "replace")),
        what="the script's child").group(1))
    token = runlock.pid_token(child)
    try:
        code, runs = call(gui.base, "GET", "/api/runs")
        assert runs["runs"][0]["id"] == rid and runs["runs"][0]["can_stop"] is True
        gui.app.process_table = srv._win_process_table
        kills = []

        def taskkill(argv, **kw):
            kills.append(list(argv))
            return subprocess.run(argv, **kw)

        gui.app.run_kill = taskkill
        code, j = call(gui.base, "POST", f"/api/runs/{rid}/cancel", {})
        assert code == 200 and j == {"cancelled": True}, j
        assert kills[0] == ["taskkill", "/PID", str(p.pid), "/F"]
        assert all(k[2] != str(child) for k in kills)
        assert p.wait(timeout=30) != 0
        run = wait_done(gui.app, rid)
        assert run.cancelled and not runlock.probe()
        end = runlock.read_end(rid)
        assert end["cancelled"] is True and end["rc"] == 1 and end["host"] == "powershell"
        assert token and runlock.pid_alive(child, token) is True      # left running
        code, runs = call(gui.base, "GET", "/api/runs")
        assert runs["active_run_id"] is None and len(runs["runs"]) == 1
    finally:
        if token:
            runlock.kill_process(child, token)                        # ours: started above


@needs_ps
def test_gui_started_workbench_build_is_one_run(gui):
    # The GUI starts the build script; the script takes the lock itself, under
    # the GUI's run id and label. One run here, one in the records.
    make_bundle(gui.out, "tee")
    script = gui.tmp / "holder.ps1"
    script.write_text(PS_HOLDER, encoding="ascii")
    stops = [gui.tmp / "wb-stop-0", gui.tmp / "wb-stop-1"]
    n = [0]

    def as_holder(argv):
        assert "Build-EnfusionMap.ps1" in argv[argv.index("-File") + 1]
        stop = stops[n[0]]
        n[0] += 1
        return [PS, *PS_ARGS, "-File", str(script), "-Tools", TOOLS, "-StopFile", str(stop),
                "-Seconds", "60", "-World", "w1"]

    gui.app.argv_filter = as_holder
    code, j = _wb(gui)
    assert code == 200, j
    rid = j["run_id"]
    rec = wait_for(lambda: runlock.current()[1], timeout=60, what="the script to take the lock")
    assert rec["run_id"] == rid and rec["started_by"] == "gui" and rec["host"] == "powershell"
    assert rec["label"] == j["label"] == "Workbench build: tee -> My Map / w1"
    assert rec["pid"] == gui.app.runs[rid].proc.pid
    wait_lines(gui.app, rid, "tick 2")
    for _ in range(3):
        gui.app.sync_machine()
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] == rid and [r["id"] for r in runs["runs"]] == [rid]
    assert runs["runs"][0]["external"] is False and runs["runs"][0]["started_by"] == "gui"
    assert not isinstance(gui.app.runs[rid], ExternalRun)
    code, b = _wb(gui, world="w2")
    assert code == 409 and b["active_run_id"] == rid
    # its own log is being written too: a server that starts now picks it up
    app2 = second_app(gui)
    app2.sync_machine()
    assert app2.active_run_id == rid and app2.runs[rid].host == "powershell"
    wait_for(lambda: "tick 2" in app2.runs[rid].snapshot(0), what="the adopted log")
    assert app2.runs[rid].snapshot(0)[0] == "$ Workbench build: tee -> My Map / w1"
    stops[0].write_text("stop")
    run = wait_done(gui.app, rid)
    assert run.rc == 0 and not run.cancelled
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    assert runlock.read_end(rid)["rc"] == 0 and runlock.read_end(rid)["started_by"] == "gui"
    app2.sync_machine()
    assert wait_done(app2, rid).rc == 0

    # Stop on the GUI's own Workbench build: the script dies without a word,
    # and the server records how it ended.
    code, j = _wb(gui)
    assert code == 200, j
    rid2 = j["run_id"]
    wait_for(lambda: (runlock.current()[1] or {}).get("run_id") == rid2, timeout=60,
             what="the second script to take the lock")
    code, c = call(gui.base, "POST", f"/api/runs/{rid2}/cancel", {})
    assert c == {"cancelled": True}
    run2 = wait_done(gui.app, rid2)
    assert run2.cancelled
    wait_for(lambda: not runlock.probe(), what="the lock to be free")
    end = wait_for(lambda: runlock.read_end(rid2), what="the stopped run's end record")
    assert end["cancelled"] is True and end["started_by"] == "gui"
    code, runs = call(gui.base, "GET", "/api/runs")
    assert runs["active_run_id"] is None and [r["id"] for r in runs["runs"]] == [rid2, rid]
    assert [e["run_id"] for e in runlock.list_ended()] == [rid2, rid]

