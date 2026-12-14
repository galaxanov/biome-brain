"""The "Build my map" button: which path a map takes (one piece or piece by
piece), new / resume / update in Workbench, what the page is told first, and
the step that follows by itself. Same stubs as test_webgui.py: no engine, no
PowerShell, no Workbench."""

from __future__ import annotations

import json
import os
import subprocess
import time

import pytest
from test_webgui import PROFILE, call, gui, make_bundle, wait_done  # noqa: F401

from biome_brain.webgui import buildplan, choices
from biome_brain.webgui import server as srv

PLACE = {"lat": 36.3064, "lon": -121.9013, "size_m": 4096, "cell_m": 2, "place": "Point Sur, CA"}


def place(gui, **kw):
    f = {**PLACE, **kw.pop("fetch", {})}
    return {"where": "place", "profile_path": gui.profile, "fetch": f, **kw}


def plan(gui, req):
    code, p = call(gui.base, "POST", "/api/plan", req)
    assert code == 200, p
    return p


def build(gui, req):
    return call(gui.base, "POST", "/api/build", req)


def job_of(gui, rid):
    with open(os.path.join(gui.app.log_dir, f"{rid}.job.json"), encoding="utf-8") as f:
        return json.load(f)


def wait_next(app, rid, timeout=20.0):
    run, end = wait_done(app, rid), time.time() + timeout
    while run.next_state == "waiting" and time.time() < end:
        time.sleep(0.02)
    return run


def make_world(gui, addon, world, *, imported=False, done=None, source=None, cells=2048,
               cell=2.0, sig="sig"):
    d = gui.addons / addon
    (d / f"{world}_Layers").mkdir(parents=True, exist_ok=True)
    (d / "addon.gproj").write_text("x")
    (d / f"{world}.ent").write_text("")
    (d / f"{world}_Layers" / "default.layer").write_text("BB_Road_1 {}" if imported else "{}")
    if done is not None:
        (d / f"{world}.build_progress.json").write_text(json.dumps(
            {"signature": sig, "done": done}))
    if source:
        s = d / "source" / source
        s.mkdir(parents=True, exist_ok=True)
        (s / "manifest.json").write_text(json.dumps(
            {"grid": {"cell_m": cell, "rows": cells, "cols": cells}}))
    return d


@pytest.fixture
def maker(gui):
    """The stub engine does not write a bundle; this one stands in for it: the
    map files appear in <out>/<name> just before step 1 "runs"."""
    def argv(a, first=gui.app.argv_filter):
        if a[-1].endswith(".job.json"):
            j = json.load(open(a[-1], encoding="utf-8"))
            f = j.get("fetch") or {}
            n = round(f["size_m"] / f["cell_m"]) if f else 2048
            d = gui.out / j["map_name"]
            if not d.exists():
                make_bundle(gui.out, j["map_name"], rows=n, cols=n)
            (d / "heightmap.asc").write_text(f"made {time.time_ns()}\n")
        return first(a)
    gui.app.argv_filter = argv
    return gui


# -------------------------------------------------------------------------
# One piece or piece by piece
# -------------------------------------------------------------------------
@pytest.mark.parametrize("cols, rows, pieces", [
    (8192, None, False), (8193, None, True), (2048, 2048, False),
    (2000, 9000, True), (9000, 2000, True), (10240, 10240, True)])
def test_in_pieces_goes_by_the_longer_side(cols, rows, pieces):
    assert choices.in_pieces(cols, rows) is pieces


@pytest.mark.parametrize("size, cell, pieces", [
    (8192, 1, False), (16384, 2, False), (10240, 1, True), (20480, 2, True), (20480, 4, False)])
def test_plan_picks_the_path_from_size_and_cell(gui, size, cell, pieces):
    p = plan(gui, place(gui, fetch={"size_m": size, "cell_m": cell}))
    assert p["problems"] == [] and p["pieces"] is pieces
    assert p["grid"]["cols"] == size / cell and p["about"].startswith("about ")


AREA = PROFILE.replace("tee", "bigarea") + """aoi:
  crs: EPSG:26910   # a comment
  bounds_utm: [589520, 4009520, 593616, 4013616]   # 4096 m
  # another
  cell_m: 2.0

  dem_tiles: "data/dem/*.tif"

tiling: {core_px: 4096}
"""


def test_ready_made_area_goes_in_pieces_and_needs_its_terrain(gui):
    (gui.profiles / "big.yaml").write_text(AREA)
    req = {"where": "area", "profile_path": str(gui.profiles / "big.yaml")}
    p = plan(gui, req)
    assert "terrain files of this area are not on this PC (data/dem/*.tif)" in p["problems"][0]
    assert build(gui, req)[0] == 400
    (gui.proj / "data" / "dem").mkdir(parents=True)
    (gui.proj / "data" / "dem" / "a.tif").write_text("x")
    p = plan(gui, req)
    assert p["problems"] == [] and p["pieces"] is True and p["name"] == "bigarea"
    assert p["grid"] == {"cols": 2048, "rows": 2048, "cell_m": 2.0, "size_m": 4096.0}
    _, j = call(gui.base, "GET", "/api/profiles")
    area = {x["name"]: x["area"] for x in j["profiles"]}
    assert area["big"]["ready"] is True and area["t"] is None


def test_the_shipped_areas_are_read(gui):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    a = buildplan.area_of(os.path.join(root, "profiles", "point-sur-20k.yaml"), root)
    assert (a["cols"], a["cell_m"], a["size_m"]) == (10240, 2.0, 20480)
    assert buildplan.area_of(os.path.join(root, "profiles", "big-sur.yaml"), root)["cols"] == 39936
    assert buildplan.area_of(os.path.join(root, "profiles", "worldwide.yaml"), root) is None


def test_own_files_plan(gui):
    tif = gui.tmp / "a.tif"
    tif.write_text("x")
    req = {"where": "files", "profile_path": gui.profile, "topo": [str(tif)]}
    p = plan(gui, req)                          # size not known yet: no guess
    assert p["problems"] == [] and p["pieces"] is None and p["about"] == ""
    p = plan(gui, {**req, "size_m": [10000, 9000], "native_cell_m": 1})
    assert p["pieces"] is True and p["name"] == "a_10km"
    p = plan(gui, {**req, "window": [0, 0, 5120, 5120], "cell_m": 2})
    assert p["pieces"] is False and p["name"] == "a_5_1km"
    gui.app.profile_info = lambda path: {"dem": ""}
    p = plan(gui, {"where": "files", "profile_path": gui.profile})
    assert p["problems"] == ["Drop your terrain files in step 1 first."]


# -------------------------------------------------------------------------
# New, resume or update
# -------------------------------------------------------------------------
@pytest.mark.parametrize("has_import, saved, mode", [
    (False, "none", "new"), (True, "none", "update"), (True, "all", "update"),
    (False, "all", "new"), (False, "part", "resume"), (True, "part", "resume")])
def test_workbench_mode(has_import, saved, mode):
    assert choices.workbench_mode(has_import=has_import, saved=saved) == mode


def bundle_step(gui, **wb):
    return plan(gui, {"where": "bundle", "bundle": "m", "workbench": wb})


def test_new_map_gets_a_new_project(gui):
    make_bundle(gui.out, "m", rows=2048, cols=2048)
    p = bundle_step(gui)
    assert p["problems"] == [] and p["confirm"] == []
    assert p["workbench"] == {"addon": "m", "world": "m", "new_project": True, "mode": "new",
                              "tile_size": 1024, "about": p["workbench"]["about"]}


def test_same_map_goes_back_to_its_project(gui):
    make_bundle(gui.out, "m", rows=2048, cols=2048)
    make_world(gui, "other size", "w", imported=True, source="m", cells=512)
    make_world(gui, "mine", "myworld", imported=True, source="m")
    p = bundle_step(gui)
    assert (p["workbench"]["addon"], p["workbench"]["world"]) == ("mine", "myworld")
    assert p["workbench"]["mode"] == "update"
    assert "already holds a map" in p["confirm"][0] and "crashed Workbench" in p["confirm"][0]
    # A stopped build of these same files is finished, without a question.
    make_world(gui, "mine", "myworld", imported=True, source="m", done=["heights", "t0_0"])
    p = bundle_step(gui)
    assert p["workbench"]["mode"] == "resume" and p["confirm"] == []
    # A stopped build of other files (or other options) is not.
    make_world(gui, "mine", "myworld", imported=True, done=["heights"], sig="older")
    assert bundle_step(gui)["workbench"]["mode"] == "update"


def test_project_and_world_problems(gui):
    make_bundle(gui.out, "m", rows=2048, cols=2048)
    make_world(gui, "other", "w", imported=True, source="m", cells=512, cell=1.0)
    assert "needs a new project" in bundle_step(gui, addon="other")["problems"][0]
    make_world(gui, "plain", "w")
    assert "no world called \"x\"" in bundle_step(gui, addon="plain", world="x")["problems"][0]
    (gui.addons / "folder").mkdir()
    assert "not a Workbench project" in bundle_step(gui, addon="folder")["problems"][0]
    make_world(gui, "full", "w", imported=True)
    assert "already holds a map" in bundle_step(gui, addon="full", how="new")["problems"][0]
    assert "no stopped Workbench build" in bundle_step(gui, addon="full", how="resume")["problems"][0]
    assert "World name" in bundle_step(gui, addon="new one", world="a b")["problems"][0]


def test_update_is_only_started_after_a_yes(gui):
    make_bundle(gui.out, "m", rows=2048, cols=2048)
    make_world(gui, "mine", "w", imported=True, source="m")
    req = {"where": "bundle", "bundle": "m"}
    code, j = build(gui, req)
    assert code == 428 and "already holds a map" in j["plan"]["confirm"][0]
    assert gui.app.runs == {}
    code, j = build(gui, {**req, "confirmed": True})
    assert code == 200 and j["kind"] == "workbench_build"
    cmd = gui.app.runs[j["run_id"]].cmd
    assert "-Update" in cmd and "-Resume" not in cmd
    assert cmd[cmd.index("-TileSize") + 1] == "1024"
    wait_done(gui.app, j["run_id"])


def test_resume_is_passed_on(gui):
    make_bundle(gui.out, "m", rows=2048, cols=2048)
    make_world(gui, "mine", "w", imported=True, source="m", done="heights")
    code, j = build(gui, {"where": "bundle", "bundle": "m",
                          "workbench": {"no_roads": True, "title": "My map"}})
    assert code == 200
    cmd = gui.app.runs[j["run_id"]].cmd
    assert "-Resume" in cmd and "-Update" not in cmd and "-NoRoads" in cmd
    assert cmd[cmd.index("-Title") + 1] == "My map"
    wait_done(gui.app, j["run_id"])


# -------------------------------------------------------------------------
# One press: files, then Workbench
# -------------------------------------------------------------------------
def test_build_sends_the_job_and_goes_on_to_workbench(maker):
    gui = maker
    code, j = build(gui, place(gui))
    assert code == 200 and j["kind"] == "run" and j["label"] == "Map files: Point_Sur"
    job = job_of(gui, j["run_id"])
    assert job["auto_path"] is True and job["origin"] == "fetch"
    assert job["map_name"] == "Point_Sur" and job["profile_path"] == gui.profile
    for k in ("objects", "features", "roads", "seabed", "use_osm"):
        assert job[k] is True, k                # on unless unticked
    assert job["imagery_off"] is True and job["fetch"]["roads"]["source"] == "auto"
    run = wait_next(gui.app, j["run_id"])
    assert run.next_state == "started", run.next_error
    info = run.info()
    assert info["step"] == [1, 2] and info["next_run_id"] in gui.app.runs
    wb = gui.app.runs[info["next_run_id"]]
    assert wb.kind == "workbench_build" and wb.info()["step"] == [2, 2]
    cmd = wb.cmd
    assert cmd[cmd.index("-Bundle") + 1] == str(gui.out / "Point_Sur")
    assert cmd[cmd.index("-World") + 1] == "Point_Sur"
    assert "-Update" not in cmd and "-Resume" not in cmd
    wait_done(gui.app, wb.id)


def test_options_reach_the_job(maker):
    gui = maker
    sat = gui.tmp / "sat.tif"
    sat.write_text("x")
    req = place(gui, name="my-map", objects=False, features=False, roads=False, seabed=False,
                use_osm=False, objects_source="osm", imagery=True, imagery_year="2022",
                imagery_satmap=str(sat), stop_after_files=True)
    req["fetch"].update(dem_res="10", preserve_features=False,
                        roads={"source": "tiger", "tiger_year": "2024", "tiger_counties": "06053"},
                        osm={"source": "geofabrik"})
    code, j = build(gui, req)
    assert code == 200
    job = job_of(gui, j["run_id"])
    assert [job[k] for k in ("objects", "features", "roads", "seabed", "use_osm")] == [False] * 5
    assert job["objects_source"] == "osm" and "imagery_off" not in job
    assert job["imagery"] and job["imagery_year"] == "2022" and job["imagery_satmap"] == str(sat)
    assert job["fetch"]["roads"]["tiger_counties"] == "06053"
    assert job["fetch"]["osm"]["source"] == "geofabrik" and job["fetch"]["dem_res"] == "10"
    run = wait_next(gui.app, j["run_id"])
    assert run.next_state == "" and len(gui.app.runs) == 1          # stopped after the files


def test_own_files_job(maker):
    gui = maker
    tif = gui.tmp / "a.tif"
    tif.write_text("x")
    code, j = build(gui, {"where": "files", "profile_path": gui.profile, "topo": [str(tif)],
                          "bathy": [str(tif)], "window": [0, 0, 4096, 4096], "cell_m": 2,
                          "preserve_features": True, "auto_bathy": False,
                          "sources": {"calveg_path": "c.gpkg"}, "stop_after_files": True})
    assert code == 200
    job = job_of(gui, j["run_id"])
    assert "origin" not in job and job["topo"] == [str(tif)] and job["bathy"] == [str(tif)]
    assert job["window"] == [0, 0, 4096, 4096] and job["cell_m"] == 2
    assert job["preserve_features"] is True and job["auto_bathy"] is False
    assert job["sources"] == {"calveg_path": "c.gpkg"}
    wait_next(gui.app, j["run_id"])


def test_quick_test_has_its_own_name_and_stops_after_the_files(maker):
    gui = maker
    req = place(gui, limit_tiles="2", fetch={"size_m": 20480})
    p = plan(gui, req)
    assert p["name"] == "Point_Sur_test" and p["workbench"] is None and p["files"]["test"]
    code, j = build(gui, req)
    assert code == 200 and job_of(gui, j["run_id"])["limit_tiles"] == 2
    assert wait_next(gui.app, j["run_id"]).next_state == ""


def test_failed_or_stopped_files_start_nothing(maker, monkeypatch):
    gui = maker
    monkeypatch.setenv("STUB_RC", "1")
    _, j = build(gui, place(gui))
    run = wait_next(gui.app, j["run_id"])
    assert run.next_state == "dropped" and len(gui.app.runs) == 1
    monkeypatch.setenv("STUB_RC", "0")
    monkeypatch.setenv("STUB_SLEEP", "20")
    _, j = build(gui, place(gui, remake=True))
    end = time.time() + 10
    while gui.app.runs[j["run_id"]].proc is None and time.time() < end:
        time.sleep(0.02)
    assert call(gui.base, "POST", f"/api/runs/{j['run_id']}/cancel", {})[0] == 200
    run = wait_next(gui.app, j["run_id"])
    assert run.next_state == "dropped" and len(gui.app.runs) == 2


def test_without_the_tools_it_stops_after_the_files_and_says_so(maker):
    gui = maker
    gui.app.tools_found = lambda: False
    p = plan(gui, place(gui))
    assert p["workbench"] is None and "Arma Reforger Tools were not found" in p["notes"][0]
    _, j = build(gui, place(gui))
    assert wait_next(gui.app, j["run_id"]).next_state == ""
    p = plan(gui, {"where": "bundle", "bundle": "Point_Sur"})
    assert "Arma Reforger Tools were not found" in p["problems"][0]


def test_a_stopped_workbench_build_is_finished_without_making_the_files_again(maker):
    gui = maker
    req = place(gui)
    _, j = build(gui, {**req, "stop_after_files": True})
    wait_next(gui.app, j["run_id"])
    p = plan(gui, req)
    assert p["files"]["reuse"] is True and p["workbench"]["mode"] == "new"
    assert plan(gui, {**req, "remake": True})["files"]["reuse"] is False
    assert plan(gui, {**req, "roads": False})["files"]["reuse"] is False   # another request
    make_world(gui, "Point_Sur", "Point_Sur", imported=True, done=["heights"],
               source="Point_Sur")
    p = plan(gui, req)
    assert p["files"]["reuse"] is True and p["workbench"]["mode"] == "resume"
    assert p["confirm"] == []
    code, j = build(gui, req)
    assert code == 200 and "-Resume" in gui.app.runs[j["run_id"]].cmd
    wait_done(gui.app, j["run_id"])
    # All of it is in the world: pressing again makes a new map and asks first.
    make_world(gui, "Point_Sur", "Point_Sur", imported=True, done=["heights", "textures"])
    p = plan(gui, req)
    assert p["files"]["reuse"] is False and p["workbench"]["mode"] == "update"
    assert len(p["confirm"]) == 1


def test_another_maps_files_are_only_replaced_after_a_yes(maker):
    gui = maker
    make_bundle(gui.out, "Point_Sur", rows=2048, cols=2048)      # not made by this request
    req = place(gui, stop_after_files=True)
    code, j = build(gui, req)
    assert code == 428 and "There is already a map called" in j["error"]
    code, j = build(gui, {**req, "confirmed": True})
    assert code == 200
    wait_next(gui.app, j["run_id"])
    assert plan(gui, {**req, "roads": False})["confirm"] == []   # another try at the same map


def test_update_that_became_one_meanwhile_is_not_started(maker, monkeypatch):
    gui = maker
    monkeypatch.setenv("STUB_SLEEP", "1")
    _, j = build(gui, place(gui))
    make_world(gui, "Point_Sur", "Point_Sur", imported=True)
    run = wait_next(gui.app, j["run_id"])
    assert run.next_state == "failed" and "needs your yes" in run.next_error
    assert len(gui.app.runs) == 1


def test_build_while_another_runs_is_409(maker, monkeypatch):
    gui = maker
    monkeypatch.setenv("STUB_SLEEP", "5")
    _, j = build(gui, place(gui, stop_after_files=True))
    code, k = build(gui, place(gui, name="two"))
    assert code == 409 and k["active_run_id"] == j["run_id"]
    assert plan(gui, place(gui))["problems"] == []               # looking is always allowed
    gui.app.runs[j["run_id"]].cancel()


@pytest.mark.parametrize("change, needle", [
    ({"where": ""}, "Choose where"), ({"fetch": {"lat": None}}, "Click the map"),
    ({"name": "a b"}, "Map name"), ({"name": "x_full"}, "_full"), ({"name": "con"}, "Windows"),
    ({"limit_tiles": "x"}, "Quick test"), ({"objects_source": "bing"}, "Buildings from"),
    ({"fetch": {"osm": {"source": "bing"}}}, "Data source"),
    ({"profile_path": "C:/elsewhere.yaml"}, "not in the profiles folder"),
    ({"workbench": {"tile_size": "9"}}, "Tile size"),
    ({"workbench": {"how": "x"}}, "Workbench build"),
    ({"workbench": {"addon": "../x"}}, "Addon name")])
def test_bad_choices_get_a_plain_message(gui, change, needle):
    req = place(gui, fetch=change.pop("fetch", {}))
    req.update(change)
    assert needle in plan(gui, req)["problems"][0]
    code, j = build(gui, req)
    assert code == 400 and needle in j["error"] and gui.app.runs == {}


def test_names_and_times():
    assert choices.slug("São Paulo, Brazil") == "Sao_Paulo_Brazil"
    assert choices.place_name(36.3064, -121.9013) == "map_36_306N_121_901W"
    assert choices.world_name("my-map 2") == "my_map_2"
    assert choices.tile_size(4000) == 0 and choices.tile_size(5120) == 1024
    assert choices.about(3.2) == "about 3 min" and choices.about(41) == "about 40 min"
    assert choices.about(65) == "about 1 hour" and choices.about(107) == "about 2 hours"


def test_very_big_map_says_it_may_not_fit(gui):
    p = plan(gui, place(gui, fetch={"size_m": 40000, "cell_m": 1}))
    assert any("very big map" in n for n in p["notes"])


def test_tiles_listing_and_bundle_from_them(gui):
    full = gui.out / "Big_full"
    full.mkdir()
    for f in buildplan.TILE_FILES:
        (full / f).write_text("x")
    assert call(gui.base, "GET", "/api/tiles")[1]["tiles"] == []       # no profile known
    (full / "profile.yaml").write_text("profile: Big\n")
    t = call(gui.base, "GET", "/api/tiles")[1]["tiles"]
    assert [x["name"] for x in t] == ["Big"]
    code, j = call(gui.base, "POST", "/api/task",
                   {"kind": "bundle_full", "profile_path": t[0]["profile_path"]})
    assert code == 200
    assert wait_done(gui.app, j["run_id"]).out_dir == str(gui.out / "Big")
    code, j = call(gui.base, "POST", "/api/task", {
        "kind": "bundle_full", "profile_path": str(full / "other.yaml")})
    assert code == 400


@pytest.mark.skipif(os.name != "nt", reason="PowerShell 5.1")
def test_signature_is_the_build_scripts_own(tmp_path):
    """Asked through PowerShell from the real BuildProgress.ps1: it changes
    with the files and with the options."""
    import shutil
    from types import SimpleNamespace
    ps = shutil.which("powershell")
    if not ps:
        pytest.skip("no PowerShell")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = SimpleNamespace(powershell=ps, build_script=os.path.join(
        root, "enfusion", "tools", "Build-EnfusionMap.ps1"))
    b = make_bundle(tmp_path, "it's a map")

    def sig(**wb):
        return buildplan.bundle_signature(app, str(b), "w", 1024, 2048, wb)
    first = sig()
    assert len(first) == 64 and sig() == first and sig(no_roads=True) != first
    (b / "roads.layer").write_text("longer")
    assert sig() != first


# -------------------------------------------------------------------------
# The engine side: the same terrain in one piece and piece by piece
# -------------------------------------------------------------------------
def test_jobs_one_piece_pieces_and_area(tmp_path, monkeypatch, capsys):
    """Real engine, no network: a 1.1 km square of made-up hills."""
    np = pytest.importorskip("numpy")
    rasterio = pytest.importorskip("rasterio")
    import yaml
    from rasterio.transform import Affine

    from biome_brain.webgui import jobs
    monkeypatch.setenv("BIOME_BRAIN_STATE_DIR", str(tmp_path / "state"))
    y, x = np.mgrid[0:600, 0:600]
    z = (200 + 120 * np.sin(x / 60.0) + 90 * np.cos(y / 45.0)).astype("float32")
    dem, out = str(tmp_path / "dem.tif"), str(tmp_path / "out")
    with rasterio.open(dem, "w", driver="GTiff", height=600, width=600, count=1,
                       dtype="float32", crs="EPSG:26910", nodata=-9999,
                       transform=Affine(2, 0, 600000, 0, -2, 4020000)) as d:
        d.write(z, 1)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    common = {"auto_path": True, "out_root": out, "imagery_off": True, "objects": False,
              "features": False, "roads": False, "use_osm": False, "debug": False}

    def run(name, **kw):
        jp = tmp_path / f"{name}.json"
        jp.write_text(json.dumps({**common, "map_name": name, **kw}))
        assert jobs.main(["run", str(jp)]) == 0
        # the build itself notes what it was made from (the GUI may be closed)
        made = buildplan.read_stamp(os.path.join(out, name))
        assert made["request"] == buildplan._keys(json.loads(jp.read_text()))[0]
        with rasterio.open(os.path.join(out, name, "biome_id.tif")) as s:
            return s.read(1), capsys.readouterr().out
    own = {"profile_path": os.path.join(root, "profiles", "ca-central-coast.yaml"),
           "topo": [dem], "window": [600000, 4018900, 601100, 4020000], "cell_m": 2,
           "auto_bathy": False, "sources": {"landcover": {"source": "none"}}}
    one, log = run("one", **own)
    assert "made in one piece" in log and not os.path.isdir(os.path.join(out, "one_full"))
    monkeypatch.setattr(choices, "ONE_PIECE_MAX", 256)
    pieces, log = run("pieces", **own)
    assert "made piece by piece" in log
    assert one.shape == pieces.shape == (550, 550) and (one == pieces).mean() > 0.98
    # What was built is kept beside the pieces, terrain included.
    kept = os.path.join(out, "pieces_full", "profile.yaml")
    prof = yaml.safe_load(open(kept, encoding="utf-8"))
    assert prof["profile"] == "pieces" and prof["aoi"]["cell_m"] == 2.0
    assert os.path.isfile(os.path.join(out, "pieces_full", "source_dem.tif"))
    assert prof["sources"]["imagery"]["enabled"] is False if "imagery" in prof["sources"] else True
    area, log = run("area", origin="area", profile_path=kept)
    assert "piece by piece" in log and (area == pieces).all()


# -------------------------------------------------------------------------
# The page: one flow, nothing lost
# -------------------------------------------------------------------------
def test_page_is_one_flow_with_every_old_control(gui):
    import re
    code, body = call(gui.base, "GET", "/")
    page = body.decode("utf-8")
    ids = re.findall(r'\bid="([A-Za-z]\w*)"', page)
    assert code == 200 and len(ids) == len(set(ids))
    # every element the script uses is on the page
    assert set(re.findall(r"\bel\.([A-Za-z]\w*)", page)) <= set(ids)
    # the four tabs and their own build buttons are gone
    for gone in ("modeSeg", "paneSmall", "paneBig", "paneTools", "paneWb", "bigRun", "whereSeg"):
        assert gone not in page
    assert page.count('id="run"') == 1 and ">Build my map</button>" in page
    steps, rest = page.split('id="optBox"')
    options, fix = rest.split('id="fixBox"')
    fix = fix.split("</section>")[0]

    def has(text, names):
        return [n for n in names.split() if f'id="{n}"' not in text]
    assert has(steps, "fetchSearch fetchGo fetchMap fetchSize fetchInfo areaInfo whereAlt dropTiles "
                      "fileTiles chipsTiles aoiMode aoiSize aoiMap aoiAnchor aoiX aoiY profile "
                      "planLine planNote stopAfter run") == []
    assert has(options, "objects objectsSource features roads seabed imagery imageryYear imagerySatmap "
                        "osm fetchRes fetchPreserve fetchRoadsSrc fetchRoadsCounties fetchRoadsYear "
                        "fetchOsmSrc areaOsmSrc fullCell preserveFeat autoBathy dropCalveg folderCalveg "
                        "lcSrc dropLc roadsSrc roadsCounties roadsYear dropRoads osmSrc dropWater "
                        "dropBuild limitTiles mapName remake wbAddon wbAddonNew wbWorld wbTitle wbTile "
                        "wbHow wbNoRoads wbNoObjects wbNoVeg wbNoAuto wbRunningNote wbOpenAddon "
                        "wbRefresh") == []
    assert has(fix, "toolBundle toolOpen toolRefresh wbRun toolOutlines toolTrees toolTreesYear "
                    "tilesSel bundleOnly docProfile docRun") == []
    assert has(page.split('id="statusCard"')[1], "runLabel histMenu stop stages stLine stStep logShow "
                                                 "logCopy logDownload taskCard result") == []
    # both are closed until they are asked for
    assert not re.search(r'<details[^>]*id="(optBox|fixBox)"[^>]*\bopen\b', page)


def test_a_build_does_not_share_the_gui_window(gui, monkeypatch):
    """Closing the GUI's console window ends every program attached to it. A
    build gets a hidden console of its own, so it goes on."""
    seen = []
    real = subprocess.Popen

    def popen(*a, **kw):
        seen.append(kw)
        return real(*a, **kw)
    monkeypatch.setattr(srv.subprocess, "Popen", popen)
    run = gui.app.start_process("run", "x", ["true"])
    wait_done(gui.app, run.id)
    kw = next(k for k in seen if k.get("stdout") == subprocess.PIPE)
    if os.name == "nt":
        assert kw["creationflags"] & subprocess.CREATE_NO_WINDOW
    else:
        assert kw["start_new_session"] is True


def test_page_stages_know_the_log_words():
    """The four stages are read from the words the builds print. A word that is
    renamed there would leave a stage waiting for ever."""
    import re
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def read(*path):
        with open(os.path.join(here, "src", "biome_brain", *path), encoding="utf-8") as f:
            return f.read()
    page = read("webgui", "static", "index.html")
    table = page.split("const STAGES = {")[1].split("};")[0]
    parts = {m[1]: re.findall(r'\["(\w+)", [^\]]*?, (\d)\]', m[2])
             for m in re.finditer(r"(run|bundle|full): \[(.*?)\]\](?=,|\s*$)", table.replace("]]", "]]]"), re.S)}
    assert set(parts) == {"run", "bundle", "full"}
    shared = read("satmap.py") if os.path.isfile(
        os.path.join(here, "src", "biome_brain", "satmap.py")) else ""
    shared += read("objects.py") + read("features.py") + read("imagery.py") + read("enfusion.py")
    code = {"run": read("pipeline.py") + shared, "bundle": read("bundle_full.py") + shared,
            "full": read("tiling.py")}
    for part, rows in parts.items():
        stages = [int(s) for _, s in rows]
        assert stages == sorted(stages)               # the strip only moves forward
        for word, _ in rows:
            if word != "fetch":                       # "biome-brain fetch:", from webgui/jobs.py
                assert re.search(rf'"  {word}\s*:', code[part]), (part, word)
    assert {s for _, s in parts["run"]} == {s for _, s in parts["bundle"]} == {"0", "1", "2"}


# -------------------------------------------------------------------------
# The line under the button, the title, the ready-made area's square
# -------------------------------------------------------------------------
NEW = {"addon": "Big_Sur", "world": "w", "new_project": True, "mode": "new"}
FILES = {"reuse": False, "test": False}


@pytest.mark.parametrize("args, text", [
    ((20480, True, FILES, NEW, "about 4 hours"),
     "A 20.5 km map is built in tiles, then opened in Workbench. About 4 hours."),
    ((4096, False, FILES, NEW, "about 15 min"),
     "A 4.1 km map is built in one go, then opened in Workbench. About 15 min."),
    ((4096, False, FILES, None, "about 7 min"),
     "A 4.1 km map is built in one go. It stops before Workbench. About 7 min."),
    ((4096, False, FILES, {**NEW, "mode": "update"}, "about 15 min"),
     'A 4.1 km map is built in one go, then replaces the map in your world "w". About 15 min.'),
    ((4096, False, FILES, {**NEW, "new_project": False}, ""),
     'A 4.1 km map is built in one go, then opened in Workbench, in your project "Big_Sur".'),
    ((4096, False, {"reuse": True, "test": False}, {**NEW, "mode": "resume"}, "about 7 min"),
     'The map files are ready. The stopped Workbench build of your world "w" is finished. About 7 min.'),
    ((4096, False, {"reuse": True, "test": False}, {**NEW, "mode": "update"}, ""),
     'The map files are ready. They replace the map in your world "w".'),
    ((4096, False, None, NEW, ""), "The map files are ready and are opened in Workbench."),
    ((20480, True, {"reuse": False, "test": True}, None, ""),
     "A quick test: only the first tiles of a 20.5 km map are built."),
    ((None, None, FILES, NEW, ""), "Your map is built, then opened in Workbench."),
])
def test_says(args, text):
    assert choices.says(*args) == text


def test_plan_says_it_and_the_build_carries_the_title(gui):
    req = place(gui)
    code, p = call(gui.base, "POST", "/api/plan", req)
    assert code == 200 and p["says"].startswith("A 4.1 km map is built in one go")
    assert p["title"].endswith(", 4.1 km")
    code, j = call(gui.base, "POST", "/api/build", {**req, "stop_after_files": True})
    assert code == 200
    wait_done(gui.app, j["run_id"])
    runs = call(gui.base, "GET", "/api/runs")[1]["runs"]
    assert next(r for r in runs if r["id"] == j["run_id"])["title"] == p["title"]


def test_utm_to_latlon():
    # checked against pyproj
    for crs, e, n, lat, lon in (("EPSG:26910", 599760, 4019760, 36.3177, -121.88867),
                                ("EPSG:32733", 700000, 6000000, -36.1241, 17.22239)):
        assert choices.utm_to_latlon(crs, e, n) == pytest.approx((lat, lon), abs=2e-5)
    assert choices.utm_to_latlon("EPSG:3310", 0, 0) is None
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    a = buildplan.area_of(os.path.join(root, "profiles", "point-sur-20k.yaml"), root)
    assert (a["lat"], a["lon"]) == pytest.approx((36.3177, -121.8887), abs=1e-3)
