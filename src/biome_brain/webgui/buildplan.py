"""The "Build my map" button: what one press will do, and doing it.

`plan` says what a build would do and changes nothing: the map's name and size,
in one piece or piece by piece, rough times, which Workbench project and world,
and new, resume or update. `build` does it: the map files first (jobs.py, one
process and one build lock), then, when that went well, the Workbench build.
The server starts that second step itself, so the page may be closed.

`confirm` in a plan holds what the person has to say yes to first (a world that
is updated, another map's files that are replaced). `build` refuses to start
without it (NeedsYes, HTTP 428).

Standard library only, like the server. `app` is server.App.
"""

from __future__ import annotations

import ctypes
import glob
import hashlib
import json
import os
import re
import subprocess
import time

from .. import downloads
from . import choices
from .choices import about, km

STAMP = "gui_build.json"        # in a bundle: the request it was made from
OSM_SOURCES = ("overpass", "file", "geofabrik")
HOW = ("auto", "new", "update", "resume")
STEAM = r"C:\Program Files (x86)\Steam\steamapps\common"     # as Start-Workbench.ps1

NO_TOOLS = ("Arma Reforger Tools were not found on this PC, so the build stops after the "
            "map files. Install them from Steam (free), then press the button again.")
UPDATE_CRASH = ("Updating a world that is already built has crashed Workbench before. If that "
                "happens, press \"Build my map\" again: it carries on where it stopped.")


class NeedsYes(Exception):
    """The build needs a yes from the person first: HTTP 428 with the plan."""

    def __init__(self, plan: dict):
        super().__init__(" ".join(plan["confirm"]))
        self.plan = plan


def _bad(msg: str) -> Exception:
    from .server import BadRequest
    return BadRequest(msg)


def _num(v) -> float | None:
    from .server import _finite
    return _finite(v)


def _flag(req: dict, key: str, default: bool = False) -> bool:
    from .server import _flag as flag
    return flag(req, key) if key in req else default


# -------------------------------------------------------------------------
# What this PC has
# -------------------------------------------------------------------------
def tools_found() -> bool:
    """Arma Reforger Tools, where Start-Workbench.ps1 looks for them."""
    return bool(glob.glob(os.path.join(STEAM, "Arma Reforger Tools", "Workbench",
                                       "ArmaReforgerWorkbench*.exe")))


def memory_gb() -> float | None:
    """This PC's memory, or None off Windows."""
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in (
                "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    s = Status()
    s.dwLength = ctypes.sizeof(Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return None
    return s.ullTotalPhys / 1024 ** 3


_AOI = re.compile(r"^aoi:[ \t]*(?:#.*)?\r?\n((?:[ \t]+.*\r?\n|[ \t]*(?:#.*)?\r?\n)*)", re.M)


def area_of(path: str, project_root: str) -> dict | None:
    """The profile's own area (its `aoi` block): size, cell size and whether
    its terrain files are on this PC. Read without YAML."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            m = _AOI.search(f.read() + "\n")
    except OSError:
        return None
    if not m:
        return None
    b = re.search(r"^[ \t]+bounds_utm:[ \t]*\[([^\]]+)\]", m[1], re.M)
    c = re.search(r"^[ \t]+cell_m:[ \t]*([\d.]+)", m[1], re.M)
    t = re.search(r"""^[ \t]+dem_tiles:[ \t]*["']?([^"'#\r\n]+)""", m[1], re.M)
    try:
        e0, n0, e1, n1 = (float(x) for x in b[1].split(","))
        cell = float(c[1])
    except (TypeError, ValueError):
        return None
    tiles = os.path.join(project_root, os.path.expanduser(t[1].strip())) if t else ""
    crs = re.search(r"""^[ \t]+crs:[ \t]*["']?(EPSG:\d+)""", m[1], re.M | re.I)
    at = choices.utm_to_latlon(crs[1], (e0 + e1) / 2, (n0 + n1) / 2) if crs else None
    return {"lat": at[0] if at else None, "lon": at[1] if at else None,
            "size_m": max(e1 - e0, n1 - n0), "cell_m": cell,
            "cols": round((e1 - e0) / cell), "rows": round((n1 - n0) / cell),
            "terrain": t[1].strip() if t else "", "ready": bool(tiles and glob.glob(tiles))}


TILE_FILES = ("heightmap.tif", "biome_id.tif", "density_class.tif", "zone.tif",
              "biome_forests.geojson")      # what bundle_full needs


def list_tiles(app) -> list[dict]:
    """Big maps whose pieces are all made (<out>/<map>_full): their map files
    can be made again without the pieces being redone."""
    out = []
    root = app.out_root
    for d in os.listdir(root) if os.path.isdir(root) else []:
        p = os.path.join(root, d)
        if not d.endswith("_full") or not all(os.path.isfile(os.path.join(p, f))
                                              for f in TILE_FILES):
            continue
        prof = os.path.join(p, "profile.yaml")
        if not os.path.isfile(prof):       # made with run-full: the profile of that name
            prof = next((x["path"] for x in app.list_profiles()
                         if x["profile_name"] == d[:-5]), "")
        if prof:
            out.append({"name": d[:-5], "profile_path": prof,
                        "modified": os.path.getmtime(os.path.join(p, TILE_FILES[0]))})
    return sorted(out, key=lambda x: x["modified"], reverse=True)


def _grid(bundle_dir: str) -> dict | None:
    """The grid in a bundle's manifest.json."""
    try:
        with open(os.path.join(bundle_dir, "manifest.json"), encoding="utf-8") as f:
            g = (json.load(f) or {}).get("grid") or {}
        cols, rows, cell = int(g["cols"]), int(g["rows"]), float(g["cell_m"])
        return {"cols": cols, "rows": rows, "cell_m": cell, "size_m": max(cols, rows) * cell}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _same_grid(a: dict, b: dict) -> bool:
    return a["cols"] == b["cols"] and a["rows"] == b["rows"] \
        and abs(a["cell_m"] - b["cell_m"]) < 1e-6


# -------------------------------------------------------------------------
# The request
# -------------------------------------------------------------------------
def _source(v, allowed, what: str) -> str:
    if v in (None, "", "auto"):
        return "auto"
    if v not in allowed:
        raise _bad(f"{what}: pick one from the list.")
    return v


def _base_job(app, req: dict) -> dict:
    """The part of the job every kind of map shares: look and contents."""
    job = {"auto_path": True, "profile_path": app.check_profile(req.get("profile_path")),
           "objects": _flag(req, "objects", True), "features": _flag(req, "features", True),
           "roads": _flag(req, "roads", True), "seabed": _flag(req, "seabed", True),
           "use_osm": _flag(req, "use_osm", True),
           "objects_source": _source(req.get("objects_source"), ("overture", "osm"),
                                     "Buildings from")}
    if _flag(req, "imagery"):
        job.update(imagery=True, imagery_year=req.get("imagery_year") or "",
                   imagery_satmap=req.get("imagery_satmap") or "")
        season = req.get("season") or ""
        if season:
            if season not in choices.SEASONS:
                raise _bad("Season: pick one from the list.")
            job["season"] = season
    else:
        job["imagery_off"] = True
    return job


def _place(app, req: dict, job: dict) -> tuple[dict, str]:
    f = dict(req["fetch"]) if isinstance(req.get("fetch"), dict) else {}
    for key in ("roads", "osm"):
        src = f.get(key) if isinstance(f.get(key), dict) else {}
        allowed = OSM_SOURCES + (("tiger",) if key == "roads" else ())
        f[key] = {**src, "source": _source(src.get("source"), allowed, "Data source")}
    job.update(origin="fetch", fetch=f)
    app.validate_run_job(job)
    size, cell = float(f["size_m"]), float(f["cell_m"])
    n = choices.points(size, cell)
    name = choices.slug(str(f.get("place") or "").split(",")[0]) \
        or choices.place_name(float(f["lat"]), float(f["lon"]))
    return {"cols": n, "rows": n, "cell_m": cell, "size_m": size}, name


def _area(app, req: dict, job: dict) -> tuple[dict, str]:
    from .server import profile_name_of
    a = area_of(job["profile_path"], app.project_root)
    if not a:
        raise _bad("This look has no area of its own. Pick another ready-made area.")
    if not a["ready"]:
        raise _bad(f"The terrain files of this area are not on this PC ({a['terrain']}).")
    osm = _source(req.get("osm_source"), OSM_SOURCES, "Data source")
    job.update(origin="area", osm_source="" if osm == "auto" else osm)
    app.validate_run_job(job)
    return ({k: a[k] for k in ("cols", "rows", "cell_m", "size_m")},
            profile_name_of(job["profile_path"]))


def _files(app, req: dict, job: dict) -> tuple[dict | None, str]:
    from .server import profile_name_of
    job.update({k: req.get(k) for k in ("topo", "bathy", "window", "cell_m", "sources",
                                        "preserve_features", "merge")})
    job["auto_bathy"] = _flag(req, "auto_bathy", True)
    if not [t for t in job.get("topo") or [] if t] and not app.profile_dem(job["profile_path"]):
        raise _bad("Drop your terrain files in step 1 first.")
    app.validate_run_job(job)
    w = job.get("window")
    cell = _num(job.get("cell_m")) or _num(req.get("native_cell_m"))
    hint = req.get("size_m") if isinstance(req.get("size_m"), list) else []
    size = [float(w[2]) - float(w[0]), float(w[3]) - float(w[1])] if w \
        else [_num(x) for x in hint]
    # Named after the dropped land file, else after the look.
    topo = [t for t in job.get("topo") or [] if t]
    name = choices.slug(os.path.splitext(os.path.basename(str(topo[0])))[0]) if topo else ""
    name = name or profile_name_of(job["profile_path"])
    if not cell or len(size) != 2 or not all(size):
        return None, name
    grid = {"cols": round(size[0] / cell), "rows": round(size[1] / cell),
            "cell_m": cell, "size_m": max(size)}
    # The size in the name: a small square never takes the folder of the full
    # map with the same look.
    return grid, name + "_" + km(grid["size_m"]).replace(" ", "").replace(".", "_")


def read_request(app, req: dict) -> dict:
    """Check the page's request: {where, name, job, grid, limit}. Raises
    BadRequest with a plain message."""
    from .server import _int_field
    where = req.get("where")
    if where == "bundle":
        name = req.get("bundle")
        return {"where": where, "name": name, "job": None, "limit": None,
                "grid": _grid(app.bundle_path(name))}
    if where not in ("place", "area", "files"):
        raise _bad("Choose where your map is first.")
    job = _base_job(app, req)
    grid, auto = {"place": _place, "area": _area, "files": _files}[where](app, req, job)
    limit = _int_field(req, "limit_tiles", "Quick test", 1, 100000)
    if limit:
        job["limit_tiles"] = limit
        auto += "_test"
    name = str(req.get("name") or "").strip() or choices.slug(auto)
    why = choices.name_problem(name)
    if why:
        raise _bad(why)
    job["map_name"] = name
    return {"where": where, "name": name, "job": job, "grid": grid, "limit": limit}


# -------------------------------------------------------------------------
# Which request a bundle was made from
# -------------------------------------------------------------------------
def _place_key(job: dict) -> list:
    """Which piece of the Earth a job covers: two requests with the same key
    are two tries at the same map."""
    if job.get("origin") == "fetch":
        f = job["fetch"]
        return ["place", round(float(f["lat"]), 5), round(float(f["lon"]), 5),
                float(f["size_m"])]
    if job.get("origin") == "area":
        return ["area", os.path.basename(job["profile_path"])]
    return ["files", [os.path.basename(t) for t in job.get("topo") or []],
            [round(float(x)) for x in job.get("window") or []]]


def _keys(job: dict) -> tuple[str, str]:
    """(whole request, place) as fingerprints. The request includes when the
    profile and the dropped files were last changed; not what the server adds
    to every job."""
    job = {k: v for k, v in job.items()
           if k not in ("out_root", "project_root", "profiles_dir", "debug", "allow_downloads")}

    def stamp(p) -> int:
        try:
            return os.stat(p).st_mtime_ns
        except OSError:
            return 0

    def sha(v) -> str:
        return hashlib.sha256(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()
    files = [job["profile_path"], *(job.get("topo") or []), *(job.get("bathy") or [])]
    return sha([job, [stamp(p) for p in files if p]]), sha(_place_key(job))


def code_stamp() -> float:
    """When the program that makes the map files was last changed."""
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return max((os.path.getmtime(p) for p in glob.glob(os.path.join(src, "*.py"))), default=0.0)


def read_stamp(bundle: str) -> dict:
    """The request a bundle was made from; {} when it was not made by the
    button, or was made again since by something else."""
    try:
        with open(os.path.join(bundle, STAMP), encoding="utf-8") as f:
            d = json.load(f)
        same = d["heightmap"] == os.stat(os.path.join(bundle, "heightmap.asc")).st_mtime_ns
        return d if same else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def write_stamp(bundle: str, job: dict, ok: bool) -> None:
    """After a build: what these files were made from. A build that failed
    leaves only the place, so trying again does not ask about its own files."""
    try:
        key, place = _keys(job)
        asc = os.stat(os.path.join(bundle, "heightmap.asc")).st_mtime_ns
        with open(os.path.join(bundle, STAMP), "w", encoding="utf-8") as f:
            json.dump({"request": key if ok else "", "place": place, "heightmap": asc,
                       "made": time.time()}, f)
    except OSError:
        pass                               # only "use them again" is lost


# -------------------------------------------------------------------------
# The Workbench half
# -------------------------------------------------------------------------
_LEAVE_OUT = (("NoRoads", "no_roads"), ("NoObjects", "no_objects"),
              ("NoVegetation", "no_vegetation"))


def bundle_signature(app, bundle: str, world: str, tile: int, cells: int, wb: dict) -> str:
    """The signature Build-EnfusionMap.ps1 keeps of a bundle and its options
    (Get-BundleSignature in BuildProgress.ps1, run as it is). "" on trouble."""
    script = os.path.join(os.path.dirname(app.build_script), "BuildProgress.ps1")

    def q(s) -> str:
        return "'" + str(s).replace("'", "''") + "'"
    opts = "; ".join([f"World = {q(world)}", f"TileSize = {int(tile)}", f"Cells = {int(cells)}"]
                     + [f"{ps} = ${'true' if _flag(wb, k) else 'false'}" for ps, k in _LEAVE_OUT])
    try:
        r = subprocess.run(
            [app.powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", f". {q(script)}; Get-BundleSignature {q(bundle)} @{{ {opts} }}"],
            capture_output=True, text=True, timeout=60, errors="replace")
        return (r.stdout or "").strip().splitlines()[-1] if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, IndexError):
        return ""


def saved_state(app, bundle: str, addon_dir: str, world: str, tile: int, cells: int,
                wb: dict) -> str:
    """How much of exactly this bundle the world holds: none, part or all."""
    from .server import build_unfinished
    prog = os.path.join(addon_dir, f"{world}.build_progress.json")
    try:
        with open(prog, encoding="utf-8-sig") as f:
            d = json.load(f)
        sig, done = d.get("signature"), d.get("done")
    except (OSError, ValueError, AttributeError):
        return "none"
    if not sig or not done or sig != app.bundle_signature(app, bundle, world, tile, cells, wb):
        return "none"
    return "part" if build_unfinished(prog) else "all"


def _default_project(app, addons: list[dict], name: str, grid: dict | None) -> str:
    """The project this map went to before (same name and grid), else a new
    one named after the map."""
    mine = []
    for a in addons:
        src = os.path.join(a["path"], "source", name)
        g = _grid(src)
        if g and grid and _same_grid(g, grid):
            mine.append((os.path.getmtime(os.path.join(src, "manifest.json")), a["name"]))
    if mine:
        return max(mine)[1]
    addon, n = name, 2
    while os.path.exists(os.path.join(app.addons_root, addon)):
        addon, n = f"{name}_{n}", n + 1
    return addon


def find_target(app, name: str, grid: dict | None, wb: dict) -> dict:
    """The Workbench project and world a map goes to, and what is in it."""
    from .server import WORLD_RE
    addons = app.list_addons()["addons"]
    addon, world = str(wb.get("addon") or "").strip(), str(wb.get("world") or "").strip()
    if addon:
        app.check_addon_name(addon)
    else:
        addon = _default_project(app, addons, name, grid)
    have = next((a for a in addons if a["name"].lower() == addon.lower()), None)
    worlds = have["worlds"] if have else []
    if have:
        addon = have["name"]
    if not world:
        world = choices.world_name(addon)
        if worlds and world.lower() not in [w["name"].lower() for w in worlds]:
            world = next((w for w in worlds if w["has_import"]), worlds[0])["name"]
    if not WORLD_RE.match(world):
        raise _bad("World name: use 1-64 letters, digits or _ (no spaces).")
    state = next((w for w in worlds if w["name"].lower() == world.lower()), None)
    problem = ""
    if state:
        world = state["name"]
        old = _grid(os.path.join(have["path"], "source", name))
        if old and grid and not _same_grid(old, grid):
            problem = (f"World \"{world}\" was made for a map of {km(old['size_m'])} with a "
                       f"height point every {old['cell_m']:g} m. This map is "
                       f"{km(grid['size_m'])} with one every {grid['cell_m']:g} m, so it needs "
                       "a new project (Options, Workbench).")
    elif have:
        problem = (f"Project \"{addon}\" has no world called \"{world}\". Pick one of its "
                   "worlds, or a new project (Options, Workbench).")
    elif os.path.exists(os.path.join(app.addons_root, addon)):
        problem = (f"The folder \"{addon}\" in the addons folder is not a Workbench project. "
                   "Pick another project name (Options, Workbench).")
    return {"addon": addon, "world": world, "new_project": have is None, "problem": problem,
            "has_import": bool(state and state["has_import"]),
            "path": os.path.join(app.addons_root, addon)}


def workbench_step(app, name: str, grid: dict | None, wb: dict, files_ready: bool) -> dict:
    """What the Workbench build will do: project, world, tile size and new,
    update or resume. `files_ready`: the bundle on disk is the one that will be
    built (else it is made first, and no stopped build can match it)."""
    from .server import _int_field
    how = wb.get("how") or "auto"
    if how not in HOW:
        raise _bad("Workbench build: pick automatic, new, update or resume.")
    t = find_target(app, name, grid, wb)
    if wb.get("tile_size") in (None, "", "auto"):
        tile = choices.tile_size(grid["size_m"] if grid else 0)
    else:
        tile = _int_field(wb, "tile_size", "Tile size", 256, 8192, allow_zero=True)
    saved = "none"
    if files_ready and grid and not t["new_project"]:
        saved = saved_state(app, os.path.join(app.out_root, name), t["path"], t["world"], tile,
                            grid["cols"], wb)
    mode, problem = choices.workbench_mode(has_import=t["has_import"], saved=saved), t["problem"]
    if how != "auto":
        mode = how
    if how == "new" and t["has_import"] and not problem:
        problem = (f"World \"{t['world']}\" already holds a map. Choose \"Update\", or a new "
                   "project (Options, Workbench).")
    if how == "resume" and saved != "part" and not problem:
        problem = ("There is no stopped Workbench build of these map files to finish. Choose "
                   "\"Automatic\" (Options, Workbench).")
    confirm = []
    if mode == "update" and not problem:
        confirm.append(
            f"World \"{t['world']}\" in project \"{t['addon']}\" already holds a map. It is "
            "taken out and the new one is put in. Things you added yourself stay. Changes you "
            "made to its roads, forests or ground are lost. " + UPDATE_CRASH)
    return {"addon": t["addon"], "world": t["world"], "new_project": t["new_project"],
            "mode": mode, "tile_size": tile, "saved": saved, "problem": problem,
            "confirm": confirm,
            "minutes": choices.workbench_minutes(grid["size_m"]) if grid else None}


def workbench_request(name: str, step: dict, wb: dict) -> dict:
    """The /api/task request that does it."""
    return {"kind": "workbench_build", "bundle": name, "addon": step["addon"],
            "world": step["world"], "title": wb.get("title") or "",
            "tile_size": step["tile_size"],
            "update": step["mode"] == "update", "resume": step["mode"] == "resume",
            **{k: _flag(wb, k) for k in ("no_roads", "no_objects", "no_vegetation",
                                         "no_auto_approve")}}


# -------------------------------------------------------------------------
# What has to be downloaded first
# -------------------------------------------------------------------------
def download_step(app, job: dict, wait: float) -> dict:
    """{checking, bytes, about, items, says, confirm, problem}: what the map
    files need that is not on this PC (sizes.py). Over downloads.LIMIT_BYTES in
    all, or when a size cannot be found out, the person has to say yes."""
    out = {"checking": False, "bytes": 0, "items": [], "says": "", "confirm": "", "problem": ""}
    items = app.download_sizes(job, wait)
    if items is None:
        return {**out, "checking": True, "says": "Checking how much has to be downloaded."}
    unknown = [i for i in items if i["bytes"] is None]
    out["items"] = items
    out["bytes"] = total = sum(i["bytes"] or 0 for i in items)
    if not unknown and total <= downloads.LIMIT_BYTES:
        return out
    guess = any(i["about"] for i in items)
    size = downloads.size_text(total, guess)
    if not total:
        amount = "data of a size that could not be checked"
    else:
        amount = size + (" or more (not every size could be checked)" if unknown else "")
    out["says"] = f"It downloads {amount} first."
    parts = [f"{i['what']}: {downloads.size_text(i['bytes'], i['about'])}"
             for i in sorted(items, key=lambda i: -(i["bytes"] or 0))]
    out["confirm"] = (f"This map needs a download of {amount} that is not on this PC yet. "
                      + "; ".join(parts) + ". Download it?")
    if downloads.never():
        out["problem"] = (f"This map needs a download of {amount}, and {downloads.ENV} is set "
                          "on this PC, so nothing may be downloaded.")
    return out


# -------------------------------------------------------------------------
# Plan and build
# -------------------------------------------------------------------------
def _when(t: float) -> str:
    return time.strftime("%d %b %H:%M", time.localtime(t)).lstrip("0")


def _public(p: dict) -> dict:
    return {k: v for k, v in p.items() if not k.startswith("_")}


def plan(app, req: dict) -> dict:
    """What "Build my map" would do with this request. Changes nothing."""
    from .server import BadRequest
    try:
        return _public(_plan(app, req, read_request(app, req),
                             wait=60.0 if _flag(req, "wait") else 0.3))
    except BadRequest as e:
        return {**_empty(), "problems": [str(e)]}


def _empty() -> dict:
    return {"name": "", "grid": None, "pieces": None, "files": None, "workbench": None,
            "minutes": None, "about": "", "says": "", "title": "", "download": None,
            "problems": [], "confirm": [], "notes": []}


def _plan(app, req: dict, r: dict, wait: float = 60.0) -> dict:
    from .server import BadRequest
    out, name, grid, job = _empty(), r["name"], r["grid"], r["job"]
    wb = req.get("workbench") if isinstance(req.get("workbench"), dict) else {}
    bundle = os.path.join(app.out_root, name)
    out.update(name=name, grid=grid)
    if grid and job:
        # A ready-made area's terrain is a set of files: always in pieces.
        out["pieces"] = r["where"] == "area" or choices.in_pieces(grid["cols"], grid["rows"])

    # Does it go on to Workbench?
    stop, tools = _flag(req, "stop_after_files") and job is not None, app.workbench_tools()
    if r["limit"]:
        out["notes"].append("A quick test stops after the map files.")
    elif not stop and not tools:
        out["problems" if job is None else "notes"].append(NO_TOOLS)
    to_workbench = tools and not stop and not r["limit"]

    step, ready, stamp = None, job is None, read_stamp(bundle) if job else {}
    try:
        if job and to_workbench and not _flag(req, "remake") \
                and stamp.get("request") == _keys(job)[0]:
            # These files were made by the same request: use them again, unless
            # the world holds all of them already, or the program changed since
            # (a stopped Workbench build is always finished first).
            step = workbench_step(app, name, grid, wb, True)
            ready = step["saved"] == "part" or (step["saved"] == "none"
                                                and code_stamp() < stamp.get("made", 0))
        if to_workbench and (step is None or not ready):
            step = workbench_step(app, name, grid, wb, ready)
    except BadRequest as e:
        out["problems"].append(str(e))
        step = None

    total = 0.0 if grid else None
    if job:
        mins = None
        if grid and not ready:
            mins = choices.map_minutes(max(grid["cols"], grid["rows"]), out["pieces"],
                                       r["where"] == "place")
            total += mins
        out["files"] = {"reuse": ready, "made": _when(stamp["made"]) if ready else "",
                        "minutes": mins, "about": about(mins), "folder": bundle,
                        "test": bool(r["limit"])}
        old = os.path.join(bundle, "heightmap.asc")
        if not ready and os.path.isfile(old) and stamp.get("place") != _keys(job)[1]:
            out["confirm"].append(
                f"There is already a map called \"{name}\" (made "
                f"{_when(os.path.getmtime(old))}). Its files are replaced. To keep them, give "
                "this map another name (Options).")
        if not ready:
            get = download_step(app, job, wait)
            if get["problem"]:
                out["problems"].append(get["problem"])
            elif get["confirm"]:
                out["confirm"].append(get["confirm"])
            out["download"] = {k: get[k] for k in ("checking", "bytes", "items", "says")}
        need = 60 * grid["cols"] * grid["rows"] / 1024 ** 3 if grid else 0
        ram = app.memory_gb() if need else None
        if ram and need > 0.8 * ram and not r["limit"]:
            out["notes"].append(f"This is a very big map. It needs about {need:.0f} GB of memory "
                                f"and this PC has {ram:.0f} GB, so it may fail.")
    if step:
        if step["problem"]:
            out["problems"].append(step["problem"])
        out["confirm"] += step["confirm"]
        if total is not None:
            total += step["minutes"] or 0
        out["workbench"] = {k: step[k] for k in ("addon", "world", "new_project", "mode",
                                                 "tile_size")}
        out["workbench"]["about"] = about(step["minutes"])
    out["minutes"], out["about"] = total, about(total)
    size = grid["size_m"] if grid else None
    out["title"] = name.replace("_", " ") + (f", {km(size)}" if size else "")
    out["says"] = choices.says(size, out["pieces"], out["files"], out["workbench"], out["about"],
                               (out["download"] or {}).get("says", ""))
    out.update(_step=step, _ready=ready, _job=job, _wb=wb)
    return out


def build(app, req: dict):
    """Start what `plan` says. Returns the Run of the first step."""
    app.check_idle()
    p = _plan(app, req, read_request(app, req))
    if p["problems"]:
        raise _bad(" ".join(p["problems"]))
    if p["confirm"] and not _flag(req, "confirmed"):
        raise NeedsYes(_public(p))
    step, wb, name = p["_step"], p["_wb"], p["name"]
    if p["_ready"]:
        run = app.start_task(workbench_request(name, step, wb))
        run.title = p["title"]
        return run
    nxt = None
    if step:
        # The project and world the page showed are the ones built.
        pin = {"addon": step["addon"], "world": step["world"]} if p["grid"] else {}
        nxt = {"wb": {**wb, **pin}, "update_ok": step["mode"] == "update"}
    job = p["_job"]
    if (p["download"] or {}).get("says") or _flag(req, "allow_downloads"):
        job = {**job, "allow_downloads": True}       # the yes above covers it
    return app.start_files(name, job, nxt, p["title"])


def go_on(app, run) -> None:
    """The map files are made: start the Workbench step that was asked for.
    Runs in the finished build's own thread; the answer lands in `run`."""
    from .server import BadRequest, Busy
    nxt, name = run.next_step, run.bundle
    again = " The map files are ready: press \"Build my map\" to go on."
    try:
        step = workbench_step(app, name, _grid(app.bundle_path(name)), nxt["wb"], True)
        if step["problem"]:
            raise BadRequest(step["problem"])
        if step["mode"] == "update" and not nxt["update_ok"]:
            raise BadRequest(f"World \"{step['world']}\" holds a map now, so it would be "
                             "updated, and that needs your yes first." + again)
        new = app.start_task(workbench_request(name, step, nxt["wb"]))
        new.step, new.title = [2, 2], run.title
        run.next_run_id, run.next_state = new.id, "started"
        return
    except Busy:
        run.next_error = "Another build started first." + again
    except BadRequest as e:
        run.next_error = str(e)
    except Exception as e:
        run.next_error = f"Could not start the Workbench step ({type(e).__name__}: {e})." + again
    run.next_state = "failed"
