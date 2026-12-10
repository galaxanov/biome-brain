"""Web GUI server tests: offline, tmp dirs only, every engine and PowerShell
command replaced by a tiny Python stub (nothing reaches Workbench, a real
build, or the Workbench NET API)."""

from __future__ import annotations

import json
import os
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
    assert wb == {"windows": True, "powershell": True, "running": False,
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
    assert code == 400 and "Update" in j["error"] and "already" in j["error"]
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
    assert "Resume" in log and "Workbench was not closed" in log
    # the Resume line is written before any kill, so the log file and a page
    # reading the stream both have it
    logf = (gui.out / "_gui_logs" / f"{rid}.log").read_text(encoding="utf-8")
    assert 'tick "Resume"' in logf
    logs, done = read_stream(gui.base, rid)
    assert done["cancelled"] is True
    assert any("Resume" in ln for _, ln in logs)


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
