"""Look tiles: small named 1,024 m squares of a test map, each with its own
bundle and its own small Workbench world, for fast "change it, look at it"
rounds (docs/look-tiles.md).

The tiles live in enfusion/tools/look_tiles.json (both this module and the
PowerShell tools read it). Commands (``python -m biome_brain.looktiles``):

  list                          the tiles, their windows and viewpoints
  bundle <tile> [--margin M]    build a tile's bundle: the pipeline on the tile's
                                window (plus M metres around it, then cropped)
  map                           build the reference map bundle (build.map_bundle)
  ensure [tile]... [--plan]     build only the bundles whose inputs changed (code,
                                profile, data); only the objects again when just
                                the hand-placed sites or the mapping changed
  batch <tile>... [--jobs N]    several tile bundles side by side, each with its
                                own state folder, under a memory guard
  crop <bundle> <x0> <z0> <size> <dst>   cut a square out of a built bundle
  fidelity <tile_bundle> <map_bundle> <x0> <z0>   compare a tile's bundle with
                                the same square of a bigger map's bundle
  viewpoints <tile> [--frame tile|map] [--out f.json]   Measure-World viewpoints
  exec -- <biome-brain args>    run one biome-brain command and print its peak
                                memory at the end (used by bundle/batch)

Bundle builds made here run with their own BIOME_BRAIN_STATE_DIR (one per
job), so they neither wait for nor block the PC's one-build rule; the memory
guard (MEM_*) keeps them from starting when the PC lacks the memory.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TILES_JSON = REPO / "enfusion" / "tools" / "look_tiles.json"

# memory guard for side-by-side bundle builds: a job starts only when the PC
# keeps MEM_RESERVE_PCT of its memory free after the job's expected peak (so
# at most 100 - MEM_RESERVE_PCT percent in use), measured, not guessed: see
# look_tiles.json "bundle_peak_gb".
MEM_RESERVE_PCT = 20.0
MEM_POLL_S = 5.0
RAMP_S = 120.0          # a bundle build reaches its peak memory within this (counted as needed till then)


# ---------------------------------------------------------------------------
# tiles
# ---------------------------------------------------------------------------
def load_tiles(path: str | os.PathLike | None = None) -> dict:
    with open(path or TILES_JSON, encoding="utf-8") as f:
        return json.load(f)


def get_tile(cfg: dict, name: str) -> dict:
    for t in cfg["tiles"]:
        if t["name"] == name:
            return t
    raise SystemExit(f"no look tile '{name}' (have: {', '.join(t['name'] for t in cfg['tiles'])})")


def tile_window(cfg: dict, tile: dict, margin_m: float = 0.0) -> tuple[float, float, float, float]:
    """The tile's square in the map CRS (e0, n0, e1, n1), grown by margin_m."""
    e0, n0 = cfg["map"]["utm_sw"]
    x0, z0 = tile["map_sw"]
    s = cfg["tile_m"]
    return (e0 + x0 - margin_m, n0 + z0 - margin_m, e0 + x0 + s + margin_m, n0 + z0 + s + margin_m)


def viewpoints(cfg: dict, tile: dict, frame: str = "tile") -> dict:
    """Measure-World.ps1 viewpoints of a tile, in the tile world's local metres
    (frame 'tile') or in the map world's (frame 'map'): the same views."""
    x0, z0 = tile["map_sw"]
    out = []
    for v in tile["viewpoints"]:
        w = dict(v)
        if frame == "map":
            w["x"], w["z"] = round(v["x"] + x0, 2), round(v["z"] + z0, 2)
        w.setdefault("sweep", 0)
        out.append(w)
    where = (f"look tile '{tile['name']}' world (local metres from the tile's SW corner)"
             if frame == "tile" else
             f"{cfg['map']['world']} world (local metres from the map's SW corner), look tile '{tile['name']}'")
    return {"map": where, "coordinates": "local metres, +x east, +z north; height = metres "
            "above ground; yaw = compass degrees", "viewpoints": out}


def build_window(cfg: dict, tile: dict, margin_m: float = 0.0) -> tuple[float, float, float, float]:
    """The window a tile's bundle is built on: the tile grown by margin_m, but
    never past the map (the map's own build saw nothing beyond its edge)."""
    e0, n0, e1, n1 = tile_window(cfg, tile, margin_m)
    m0, k0 = cfg["map"]["utm_sw"]
    s = cfg["map"]["size_m"]
    return (max(e0, m0), max(n0, k0), min(e1, m0 + s), min(n1, k0 + s))


def map_window(cfg: dict) -> tuple[float, float, float, float]:
    m0, k0 = cfg["map"]["utm_sw"]
    s = cfg["map"]["size_m"]
    return (m0, k0, m0 + s, k0 + s)


def context_overrides(dem_path: str, context, area, params) -> dict:
    """ocean_override and dist_coast_override (terrain.build_terrain) for a
    window `area` of the bigger map `context` (e0, n0, e1, n1): the map's
    ocean mask and distance to the coast, computed as a build of the whole map
    computes them (same DEM, same cell, same rules), cut to the window. Cells
    of the window outside the map keep the window's own values. "area" is the
    map's grid (for osm.CONTEXT)."""
    import numpy as np
    from scipy.ndimage import distance_transform_edt
    from . import rio
    from .terrain import ocean_land_masks
    carea, cdem, nodata = rio.read_dem(dem_path, tuple(context))
    cell = area.cell_m
    ocean_c, _land, _nod = ocean_land_masks(cdem, nodata, cell, params.min_ocean_area_m2,
                                            params.sea_level_m, params.flat_water_max_m)
    dist_c = ((distance_transform_edt(~ocean_c) * cell).astype("float32") if ocean_c.any()
              else np.full(ocean_c.shape, params.fog_reach_m, "float32"))
    del cdem
    # the window's own ocean and distance, for cells outside the map
    _, wdem, _ = rio.read_dem(dem_path, tuple(area.bounds))
    ocean_w, _l, _n = ocean_land_masks(wdem, nodata, cell, params.min_ocean_area_m2,
                                       params.sea_level_m, params.flat_water_max_m)
    dist_w = ((distance_transform_edt(~ocean_w) * cell).astype("float32") if ocean_w.any()
              else np.full(ocean_w.shape, params.fog_reach_m, "float32"))
    c0 = int(round((area.bounds[0] - carea.bounds[0]) / cell))
    r0 = int(round((carea.bounds[3] - area.bounds[3]) / cell))
    rs, cs = slice(max(r0, 0), min(r0 + area.rows, carea.rows)), slice(max(c0, 0), min(c0 + area.cols, carea.cols))
    rd = slice(rs.start - r0, rs.stop - r0)
    cd = slice(cs.start - c0, cs.stop - c0)
    ocean_w[rd, cd] = ocean_c[rs, cs]
    dist_w[rd, cd] = dist_c[rs, cs]
    return {"ocean_override": ocean_w, "dist_coast_override": dist_w, "area": carea}


def context_seabed(dem_path: str, context, area, params, dem, *, cache_dir: str, log=print):
    """build_dem.seabed_from_dem of the bigger map `context`, cut to the window
    `area` (which must lie inside it): the shelf's depth and slope come from
    the whole map's sea. `dem` is the window's filled terrain. Returns
    (heights, filled mask) like seabed_from_dem."""
    import numpy as np
    from . import rio
    from .build_dem import seabed_from_dem
    from .terrain import fill_nodata, ocean_land_masks
    carea, cdem, nodata = rio.read_dem(dem_path, tuple(context))
    cell = area.cell_m
    c0 = int(round((area.bounds[0] - carea.bounds[0]) / cell))
    r0 = int(round((carea.bounds[3] - area.bounds[3]) / cell))
    if min(c0, r0) < 0 or c0 + area.cols > carea.cols or r0 + area.rows > carea.rows:
        raise ValueError("the window must lie inside --context")
    ocean, _land, _nod = ocean_land_masks(cdem, nodata, cell, params.min_ocean_area_m2,
                                          params.sea_level_m, params.flat_water_max_m)
    hole = ~np.isfinite(cdem) | (cdem == nodata)
    out, filled = seabed_from_dem(carea, fill_nodata(cdem, hole), nodata, ocean=ocean,
                                  cache_dir=cache_dir, log=log)
    cut = (slice(r0, r0 + area.rows), slice(c0, c0 + area.cols))
    f = filled[cut]
    sb = np.asarray(dem, "float32").copy()
    sb[f] = out[cut][f]
    return sb, f


def seed_seabed_cache(dem: str, dst: str) -> str:
    """A job's own sea floor cache, started with copies of the downloaded tiles
    beside the DEM. Without it every job rewrites the same gebco_autofill.tif
    there, in a folder other builds read."""
    src = os.path.join(os.path.dirname(os.path.abspath(dem)), "seabed_cache")
    os.makedirs(dst, exist_ok=True)
    if os.path.isdir(src):
        for fn in os.listdir(src):
            if fn != "gebco_autofill.tif" and not os.path.exists(os.path.join(dst, fn)):
                shutil.copy2(os.path.join(src, fn), os.path.join(dst, fn))
    return dst


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------
class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (n, ctypes.c_ulonglong) for n in (
            "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
            "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]


def pc_memory_gb() -> tuple[float, float]:
    """(total, available) physical memory in GB; (0, 0) off Windows."""
    if os.name != "nt":
        return 0.0, 0.0
    s = _MemStatus()
    s.dwLength = ctypes.sizeof(_MemStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
        return 0.0, 0.0
    return s.ullTotalPhys / 1024 ** 3, s.ullAvailPhys / 1024 ** 3


def may_start(need_gb: float, total_gb: float, avail_gb: float,
              reserve_pct: float = MEM_RESERVE_PCT) -> bool:
    """A job that needs need_gb may start when, after it, the PC still keeps
    reserve_pct of its memory free (never more than 100 - reserve_pct in use)."""
    if total_gb <= 0:
        return True
    return avail_gb - need_gb >= total_gb * reserve_pct / 100.0


class _ProcMem(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
        (n, ctypes.c_size_t) for n in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage")]


def own_peak_gb() -> tuple[float, float]:
    """(peak working set, peak private bytes) of this process in GB."""
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2, 0.0
    c = _ProcMem()
    c.cb = ctypes.sizeof(_ProcMem)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcMem), ctypes.c_ulong]
    k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / 1024 ** 3, c.PeakPagefileUsage / 1024 ** 3


PEAK_RE = re.compile(r"^LOOKTILES peak_ws_gb=([\d.]+) peak_private_gb=([\d.]+)", re.M)


def _exec(argv: list[str]) -> int:
    import atexit

    def report():
        ws, priv = own_peak_gb()
        print(f"LOOKTILES peak_ws_gb={ws:.3f} peak_private_gb={priv:.3f}", flush=True)
    atexit.register(report)
    from .cli import main
    return main(argv)


# ---------------------------------------------------------------------------
# bundle builds
# ---------------------------------------------------------------------------
def bundle_command(cfg: dict, tile: dict, out_root: str, margin_m: float = 0.0,
                   profile: str | None = None, python: str | None = None) -> list[str]:
    win = build_window(cfg, tile, margin_m)
    b = cfg["build"]
    ctx = [] if not b.get("context", True) else ["--context", ",".join(f"{v:.0f}" for v in map_window(cfg))]
    if b.get("context", True) and b.get("map_bundle"):
        ctx += ["--budget-from", b["map_bundle"]]
    prof = profile or str(REPO / b["profile"])
    return [python or sys.executable, "-m", "biome_brain.looktiles", "exec", "--",
            "run", prof, "--dem", b["dem"], "--window", ",".join(f"{v:.0f}" for v in win),
            *ctx, *b.get("flags", []), "--out", out_root]


def _job_env(state_dir: str) -> dict:
    env = dict(os.environ)
    env["BIOME_BRAIN_STATE_DIR"] = state_dir
    src = str(REPO / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def tile_paths(cfg: dict, name: str, root: str | None = None, margin_m: float = 0.0) -> dict:
    root = Path(root or cfg["build"]["scratch"]) / name
    tag = (("" if not margin_m else f"_m{int(margin_m)}") + ("" if cfg["build"].get("context", True) else "_nc")
           + cfg["build"].get("tag", ""))
    prof_name = cfg["build"].get("profile_name", "point-sur-20k")
    return {"root": root, "out": root / f"out{tag}", "bundle": root / f"out{tag}" / prof_name,
            "final": root / f"out{tag}" / prof_name if not margin_m else root / f"bundle{tag}" / prof_name,
            "log": root / f"bundle{tag}.log", "state": root / f"state{tag}"}


def job_need_gb(cfg: dict, window) -> float:
    """The memory a bundle build of `window` is expected to need at its peak
    (private bytes), from look_tiles.json build.memory: base + per km2,
    times a safety factor. Measured: a 1 km tile 2.35 GB, the 5 km map 3.80 GB."""
    m = cfg["build"].get("memory") or {}
    km2 = (window[2] - window[0]) * (window[3] - window[1]) / 1e6
    return float(m.get("safety", 1.25)) * (float(m.get("base_gb", 2.3)) + float(m.get("per_km2_gb", 0.06)) * km2)


# ---------------------------------------------------------------------------
# does a tile need its bundle built again?
# ---------------------------------------------------------------------------
# Python files that never touch what a bundle holds
NOT_IN_BUNDLE = ("preview.py", "looksheet.py", "runlock.py", "__main__.py")
STAMP = "look_inputs.json"


def _text_sha(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _tree_sha(paths) -> str:
    import hashlib
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda q: q.as_posix()):
        h.update(f"{p.name}\0{_text_sha(p)}\0".encode())
    return h.hexdigest()


def _stat_key(path: str) -> str:
    """Size and time of a data file, or of every file straight in a folder."""
    try:
        st = os.stat(path)
        if os.path.isdir(path):
            return ";".join(sorted(f"{e.name} {e.stat().st_size} {e.stat().st_mtime_ns}"
                                   for e in os.scandir(path) if e.is_file()))
        return f"{st.st_size} {st.st_mtime_ns}"
    except OSError:
        return "missing"


def _profile_paths(raw, cwd: str) -> list[str]:
    """Every text value of a profile that names an existing file or folder."""
    out = []

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, str) and ("/" in v or "\\" in v) and len(v) < 400:
            p = os.path.join(cwd, v)
            if os.path.exists(p):
                out.append(p)
    walk(raw)
    return sorted(set(out))


def bundle_inputs(cfg: dict, tile: dict, margin_m: float, skip=()) -> dict:
    """What a tile's bundle is made from, as hashes: "pipeline" (the Python
    code, the profile, the tile and build settings), "data" (the DEM, the
    files the profile names, the map bundle whose factors are replayed) and
    "placements" (the hand-placed sites). The download caches are not in it:
    they change without the bundle's fault (--fresh builds again)."""
    import yaml
    b = cfg["build"]
    cwd = b["cwd"]
    prof = REPO / b["profile"]
    code = [p for p in (REPO / "src" / "biome_brain").rglob("*")
            if p.is_file() and p.suffix in (".py", ".json", ".yaml", ".csv") and "webgui" not in p.parts
            and not p.name.startswith("preview_") and p.name not in NOT_IN_BUNDLE + tuple(skip)]
    raw = yaml.safe_load(prof.read_text(encoding="utf-8"))
    files = [os.path.join(cwd, b["dem"])] + _profile_paths(raw, cwd)
    if b.get("map_bundle"):
        files.append(os.path.join(b["map_bundle"], "report.json"))
    # the tile's square, not its viewpoints; the memory numbers do not matter
    sett = {"map": cfg["map"], "tile_m": cfg["tile_m"], "map_sw": tile["map_sw"], "margin_m": margin_m,
            "build": {k: b.get(k) for k in ("profile", "dem", "flags", "context", "map_bundle")}}
    import hashlib
    return {"pipeline": hashlib.sha256((_tree_sha(code) + _text_sha(prof)
                                        + json.dumps(sett, sort_keys=True)).encode()).hexdigest(),
            "data": hashlib.sha256("\n".join(f"{p} {_stat_key(p)}" for p in files).encode()).hexdigest(),
            "placements": _tree_sha((REPO / "placements" / b.get("profile_name", prof.stem)).glob("*.csv"))}


def _mapping_sha(bundle: Path) -> str:
    p = bundle / "objects" / "prefab_mapping.json"
    return _text_sha(p) if p.exists() else ""


def bundle_need(cfg: dict, name: str, margin_m: float = 0.0, root: str | None = None) -> tuple[str, str]:
    """(need, why): "full" (run the pipeline), "objects" (only the hand-placed
    sites or the bundle's prefab_mapping.json changed: pick the object models
    again, `biome-brain objects`) or "none" (nothing it is made from changed)."""
    p = tile_paths(cfg, name, root, margin_m)
    stamp = None
    try:
        stamp = json.loads((p["root"] / f"{p['final'].parent.name}_{STAMP}").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if stamp is None or not (p["final"] / "manifest.json").exists() or not (p["bundle"] / "manifest.json").exists():
        return "full", "no bundle with a record of its inputs yet"
    now = bundle_inputs(cfg, get_tile(cfg, name), margin_m)
    for k, what in (("pipeline", "the code, the profile or the tile settings changed"),
                    ("data", "the DEM, a file the profile names or the map bundle changed")):
        if stamp.get(k) != now[k]:
            return "full", what
    why = []
    if stamp.get("placements") != now["placements"]:
        why.append("hand-placed sites changed")
    if stamp.get("mapping") != _mapping_sha(p["bundle"]):
        why.append("the bundle's prefab_mapping.json was edited")
    if why:
        return "objects", " and ".join(why)
    return "none", "nothing it is made from changed"


class Job:
    def __init__(self, cfg, name, margin_m=0.0, root=None, need_gb=None, kind="full"):
        self.cfg, self.name, self.margin = cfg, name, float(margin_m)
        self.kind = kind                  # full | objects
        self.p = tile_paths(cfg, name, root, self.margin)
        self.need_gb = need_gb if need_gb is not None else job_need_gb(
            cfg, build_window(cfg, get_tile(cfg, name), self.margin))
        self.proc = None
        self.t0 = self.t1 = None
        self.rc = None

    def start(self):
        cfg, tile = self.cfg, get_tile(self.cfg, self.name)
        self.p["root"].mkdir(parents=True, exist_ok=True)
        self.p["state"].mkdir(parents=True, exist_ok=True)
        self.stamp = self.p["root"] / f"{self.p['final'].parent.name}_{STAMP}"
        self.inputs = bundle_inputs(cfg, tile, self.margin)      # as they are when it starts
        if self.stamp.exists():
            self.stamp.unlink()           # until this build is done there is no bundle to trust
        if self.kind == "objects":
            cmd = [sys.executable, "-m", "biome_brain.looktiles", "exec", "--",
                   "objects", str(self.p["bundle"])]
        else:
            cmd = bundle_command(cfg, tile, str(self.p["out"]), self.margin)
        self.log = open(self.p["log"], "w", encoding="utf-8")
        self.log.write("# " + subprocess.list2cmdline(cmd) + "\n")
        self.log.flush()
        self.t0 = time.time()
        env = _job_env(str(self.p["state"]))
        env["BIOME_BRAIN_SEABED_CACHE"] = seed_seabed_cache(
            os.path.join(cfg["build"]["cwd"], cfg["build"]["dem"]), str(self.p["state"] / "seabed_cache"))
        self.proc = subprocess.Popen(cmd, cwd=cfg["build"]["cwd"], env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)

    def poll(self):
        if self.proc is None or self.rc is not None:
            return self.rc
        rc = self.proc.poll()
        if rc is not None:
            self.rc, self.t1 = rc, time.time()
            self.log.close()
        return self.rc

    def finish(self) -> dict:
        text = self.p["log"].read_text(encoding="utf-8", errors="replace")
        m = PEAK_RE.search(text)
        res = {"tile": self.name, "margin_m": self.margin, "rc": self.rc, "kind": self.kind,
               "wall_s": round(self.t1 - self.t0, 1), "log": str(self.p["log"]),
               "peak_ws_gb": float(m[1]) if m else None,
               "peak_private_gb": float(m[2]) if m else None}
        tm = re.search(r"timings: (.*)", text)
        if tm:
            res["timings"] = tm[1].strip()
        if self.rc == 0 and self.margin:
            tile = get_tile(self.cfg, self.name)
            w = build_window(self.cfg, tile, self.margin)
            t0 = tile_window(self.cfg, tile)
            x0, y0 = t0[0] - w[0], t0[1] - w[1]
            t = time.time()
            crop_bundle(str(self.p["bundle"]), x0, y0, float(self.cfg["tile_m"]), str(self.p["final"]))
            res["crop_s"] = round(time.time() - t, 1)
        if self.rc == 0:
            tmp = self.stamp.with_suffix(".tmp")
            tmp.write_text(json.dumps({**self.inputs, "mapping": _mapping_sha(self.p["bundle"])}, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.stamp)
        res["bundle"] = str(self.p["final"] if self.rc == 0 else self.p["bundle"])
        return res


def map_note(cfg: dict) -> str:
    """Why the map bundle whose thinning factors the tiles replay may not fit
    this code ("" when it does): a tile then has the old map's density."""
    mb = cfg["build"].get("map_bundle")
    if not mb or not cfg["build"].get("context", True):
        return ""
    how = "build it again: python -m biome_brain.looktiles map"
    try:
        got = json.loads((Path(mb) / "report.json").read_text(encoding="utf-8")).get("budget")
    except (OSError, ValueError):
        got = None
    if not got:
        return f"the map bundle {mb} records no thinning factors: tiles come out too dense; {how}"
    try:
        stamp = json.loads((Path(mb).parent / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"the map bundle {mb} does not say which code made it: bush and forest density may be off; {how}"
    if stamp.get("pipeline") != _map_inputs(cfg):
        return (f"the map bundle {mb} is from older code or another profile: after a change to bush, boulder or "
                f"forest density {how}")
    return ""


def _map_inputs(cfg: dict) -> str:
    c = json.loads(json.dumps(cfg))
    c["build"]["map_bundle"] = None
    # this file only crops tiles: the map bundle does not depend on it
    return bundle_inputs(c, {"map_sw": [0, 0]}, 0.0, skip=("looktiles.py",))["pipeline"]


def build_map(cfg: dict, log=print) -> int:
    """The reference map bundle (build.map_bundle), from this code: the tiles
    replay its thinning factors. Own state folder and sea floor cache; waits
    for memory like a tile job."""
    b = cfg["build"]
    if not b.get("map_bundle"):
        raise SystemExit("look_tiles.json names no build.map_bundle")
    final = Path(b["map_bundle"])
    out, root = final.parent, final.parent.parent
    (root / "state").mkdir(parents=True, exist_ok=True)
    win = map_window(cfg)
    need = job_need_gb(cfg, win)
    while not may_start(need, *pc_memory_gb()):
        log(f"  memory guard: the map bundle needs {need:.1f} GB, {pc_memory_gb()[1]:.1f} GB free: waiting")
        time.sleep(30)
    stamp = out / STAMP
    if stamp.exists():
        stamp.unlink()
    inputs = _map_inputs(cfg)
    env = _job_env(str(root / "state"))
    env["BIOME_BRAIN_SEABED_CACHE"] = seed_seabed_cache(os.path.join(b["cwd"], b["dem"]),
                                                        str(root / "state" / "seabed_cache"))
    cmd = [sys.executable, "-m", "biome_brain.looktiles", "exec", "--", "run", str(REPO / b["profile"]),
           "--dem", b["dem"], "--window", ",".join(f"{v:.0f}" for v in win), *b.get("flags", []), "--out", str(out)]
    t = time.time()
    with open(root / "map.log", "w", encoding="utf-8") as f:
        f.write("# " + subprocess.list2cmdline(cmd) + "\n")
        f.flush()
        rc = subprocess.call(cmd, cwd=b["cwd"], env=env, stdout=f, stderr=subprocess.STDOUT)
    if rc == 0:
        stamp.write_text(json.dumps({"pipeline": inputs}), encoding="utf-8")
    log(f"map bundle: rc {rc} in {time.time() - t:.1f} s -> {final} (log {root / 'map.log'})")
    return rc


def run_batch(cfg: dict, names: list[str], jobs: int = 1, margin_m: float = 0.0,
              root: str | None = None, reserve_pct: float = MEM_RESERVE_PCT,
              log=print, kinds: dict | None = None) -> dict:
    """Build the tiles' bundles, at most `jobs` at once, each started only when
    the memory guard allows it (may_start). Returns timings and peaks."""
    todo = [Job(cfg, n, margin_m, root, kind=(kinds or {}).get(n, "full")) for n in names]
    running: list[Job] = []
    done = []
    t0 = time.time()
    waited = 0.0
    min_free = None
    max_used_pct = 0.0
    max_running = 0
    while todo or running:
        total, avail = pc_memory_gb()
        if total:
            min_free = avail if min_free is None else min(min_free, avail)
            max_used_pct = max(max_used_pct, 100 * (1 - avail / total))
        max_running = max(max_running, len(running))
        for j in list(running):
            if j.poll() is not None:
                running.remove(j)
                r = j.finish()
                done.append(r)
                log(f"  done {r['tile']}: rc {r['rc']} in {r['wall_s']} s, peak {r['peak_ws_gb']} GB")
        while todo and len(running) < jobs:
            total, avail = pc_memory_gb()
            # a job just started has not reached its peak yet: count its need
            avail -= sum(r.need_gb for r in running if time.time() - r.t0 < RAMP_S)
            j = todo[0]
            if running and not may_start(j.need_gb, total, avail, reserve_pct):
                break                       # wait for a running job to free memory
            if not running and not may_start(j.need_gb, total, avail, reserve_pct):
                log(f"  memory guard: {j.name} needs {j.need_gb:.1f} GB, {avail:.1f} of "
                    f"{total:.1f} GB free (keeping {reserve_pct:g}%): waiting")
                time.sleep(30)
                waited += 30
                break
            todo.pop(0)
            j.start()
            running.append(j)
            log(f"  start {j.name} (need {j.need_gb:.1f} GB, {avail:.1f} GB free)")
        time.sleep(MEM_POLL_S if running else 0)
    return {"jobs": jobs, "margin_m": margin_m, "wall_s": round(time.time() - t0, 1),
            "memory_wait_s": waited, "max_running": max_running,
            "min_free_gb": round(min_free or 0.0, 2), "max_used_pct": round(max_used_pct, 1),
            "tiles": done}


# ---------------------------------------------------------------------------
# crop a bundle
# ---------------------------------------------------------------------------
CSV_ROW = re.compile(r'^("[^"]*")\s+(\S+)\s+(\S+)\s+(\S+)(.*)$')


def _crop_asc(src: str, dst: str, x0: float, z0: float, size: float) -> None:
    with open(src) as f:
        hdr = [next(f) for _ in range(6)]
        h = {ln.split()[0].lower(): ln.split()[1] for ln in hdr}
        cell = float(h["cellsize"])
        nrows = int(h["nrows"])
        c0, n = int(round(x0 / cell)), int(round(size / cell))
        r0 = nrows - int(round((z0 + size) / cell))
        rows = []
        for i, line in enumerate(f):
            if r0 <= i < r0 + n:
                rows.append(" ".join(line.split()[c0:c0 + n]))
    xll = float(h["xllcorner"]) + x0
    yll = float(h["yllcorner"]) + z0
    out = [f"ncols        {n}\n", f"nrows        {n}\n", f"xllcorner    {xll:.4f}\n",
           f"yllcorner    {yll:.4f}\n", f"cellsize     {cell:f}\n",
           [ln for ln in hdr if ln.lower().startswith("nodata")][0]]
    with open(dst, "w") as f:
        f.writelines(out)
        f.write("\n".join(rows) + "\n")


def _crop_tif(src: str, dst: str, x0: float, z0: float, size: float) -> None:
    import rasterio
    from rasterio.windows import Window
    with rasterio.open(src) as ds:
        cell = abs(ds.transform.a)
        c0, n = int(round(x0 / cell)), int(round(size / cell))
        r0 = ds.height - int(round((z0 + size) / cell))
        win = Window(c0, r0, n, n)
        prof = ds.profile.copy()
        prof.update(width=n, height=n, transform=ds.window_transform(win))
        data = ds.read(window=win)
        cmap = None
        try:
            cmap = ds.colormap(1)
        except ValueError:
            pass
        with rasterio.open(dst, "w", **prof) as out:
            out.write(data)
            if cmap:
                out.write_colormap(1, cmap)


def _crop_png(src: str, dst: str, x0: float, z0: float, size: float, map_m: float, map_h: float) -> bool:
    """map_m x map_h: the bundle's width and height (a build window cut off at
    the map's edge is not square)."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(src)
    w, h = im.size
    px = w / map_m
    if abs(h - map_h * px) > 1.5:
        return False                       # not a picture of the map
    box = (int(round(x0 * px)), int(round((map_h - z0 - size) * px)),
           int(round((x0 + size) * px)), int(round((map_h - z0) * px)))
    im.crop(box).save(dst)
    return True


def _clip_line(pts: list, x0, z0, x1, z1, min_piece: float | None = None) -> list[list]:
    """The parts of a polyline [(x, y, z), ...] inside the rectangle, with
    points added where it crosses the edge (y interpolated)."""
    parts, cur = [], []

    def inside(p):
        return x0 <= p[0] <= x1 and z0 <= p[2] <= z1

    for a, b in zip(pts, pts[1:]):
        # Liang-Barsky on segment a->b
        dx, dz = b[0] - a[0], b[2] - a[2]
        t0, t1 = 0.0, 1.0
        ok = True
        for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dz, a[2] - z0), (dz, z1 - a[2])):
            if p == 0:
                if q < 0:
                    ok = False
                    break
            else:
                r = q / p
                if p < 0:
                    t0 = max(t0, r)
                else:
                    t1 = min(t1, r)
        if not ok or t0 > t1:
            if cur:
                parts.append(cur)
                cur = []
            continue
        pa = tuple(a[k] + t0 * (b[k] - a[k]) for k in range(3))
        pb = tuple(a[k] + t1 * (b[k] - a[k]) for k in range(3))
        if not cur:
            cur = [pa]
        elif math.dist(cur[-1], pa) > 1e-6:
            parts.append(cur)
            cur = [pa]
        cur.append(pb)
        if t1 < 1.0:
            parts.append(cur)
            cur = []
    if cur:
        parts.append(cur)
    out = []
    for p in parts:
        # an edge point next to an old point: keep the edge point (a road
        # generator builds no valid segment between points this close)
        if len(p) > 2 and math.dist(p[0], p[1]) < MIN_POINT_GAP_M:
            p = [p[0]] + p[2:]
        if len(p) > 2 and math.dist(p[-1], p[-2]) < MIN_POINT_GAP_M:
            p = p[:-2] + [p[-1]]
        if len(p) >= 2 and sum(math.dist(u, v) for u, v in zip(p, p[1:])) >= (
                MIN_PIECE_M if min_piece is None else min_piece):
            out.append(p)
    return out


MIN_POINT_GAP_M = 2.0
LAYER_FILES = ("roads.layer", "road_markings.layer", "rivers.layer")
MIN_MARKING_M = 4.0    # a painted line's generator takes short lines
MIN_PIECE_M = 20.0     # as roadlayer drops foot trails under 20 m: no invalid generator segments


SPLINE_RE = re.compile(r"SplineShapeEntity (\S+) \{([^\n]*)\n coords (\S+) (\S+) (\S+)\n Points \{\n(.*?)\n \}\n\}", re.S)


def _crop_layer(src: str, dst: str, x0: float, z0: float, size: float,
                min_piece: float | None = None) -> int:
    txt = open(src).read()
    head = txt[:txt.find("SplineShapeEntity")] if "SplineShapeEntity" in txt else txt
    out = [head]
    n = 0
    for m in SPLINE_RE.finditer(txt):
        cx, cy, cz = float(m[3]), float(m[4]), float(m[5])
        pts = [(cx + float(a), cy + float(b), cz + float(c))
               for a, b, c in re.findall(r"Position (\S+) (\S+) (\S+)", m[6])]
        parts = _clip_line(pts, x0, z0, x0 + size, z0 + size, min_piece)
        for k, part in enumerate(parts):
            name = m[1] if len(parts) == 1 else f"{m[1]}_c{k + 1}"
            ox, oy, oz = part[0][0] - x0, part[0][1], part[0][2] - z0
            body = [f"SplineShapeEntity {name} {{{m[2]}", f" coords {ox:.3f} {oy:.3f} {oz:.3f}", " Points {"]
            for i, p in enumerate(part):
                body += [f"  ShapePoint sp_{i} {{",
                         f"   Position {p[0] - x0 - ox:.3f} {p[1] - oy:.3f} {p[2] - z0 - oz:.3f}", "  }"]
            body += [" }", "}"]
            out.append("\n".join(body) + "\n")
            n += 1
    with open(dst, "w") as f:
        f.write("".join(out))
    return n


def _crop_outlines(src: str, dst: str, x0: float, z0: float, size: float) -> int:
    from shapely.geometry import Polygon, box
    from shapely import affinity
    clip = box(x0, z0, x0 + size, z0 + size)
    lines = open(src).read().split("\n")
    out = [lines[0]] if lines and lines[0].startswith("#") else []
    n = 0
    head, pts = None, []
    for ln in lines:
        if ln.startswith("AREA "):
            head, pts = ln, []
        elif ln == "END" and head:
            if len(pts) >= 3:
                g = Polygon(pts)
                if not g.is_valid:
                    g = g.buffer(0)
                g = g.intersection(clip)
                for piece in getattr(g, "geoms", [g]):
                    if piece.geom_type != "Polygon" or piece.area < 1.0:
                        continue
                    piece = affinity.translate(piece, -x0, -z0)
                    out.append(head)
                    out += [f"{x:.2f} {z:.2f}" for x, z in list(piece.exterior.coords)[:-1]]
                    out.append("END")
                    n += 1
            head = None
        elif head:
            p = ln.split()
            if len(p) >= 2:
                pts.append((float(p[0]), float(p[1])))
    with open(dst, "w") as f:
        f.write("\n".join(out) + "\n")
    return n


def _crop_csv(src: str, dst: str, x0: float, z0: float, size: float) -> tuple[int, int]:
    """Object rows "prefab" X Y Z ...: those inside the square, shifted."""
    kept = total = 0
    out = []
    with open(src, encoding="utf-8") as f:
        for line in f:
            m = CSV_ROW.match(line.rstrip("\n"))
            if not m:
                out.append(line.rstrip("\n"))
                continue
            total += 1
            x, z = float(m[2]), float(m[4])
            if x0 <= x < x0 + size and z0 <= z < z0 + size:
                out.append(f"{m[1]} {x - x0:.3f} {m[3]} {z - z0:.3f}{m[5]}")
                kept += 1
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    return kept, total


def _crop_local_geojson(src: str, dst: str, x0: float, z0: float, size: float) -> int:
    """Shapes in local metres (rivers_water.geojson): clipped and shifted."""
    from shapely import affinity
    from shapely.geometry import box, mapping, shape
    with open(src, encoding="utf-8") as f:
        js = json.load(f)
    sq = box(x0, z0, x0 + size, z0 + size)
    feats = []
    for ft in js.get("features", []):
        g = shape(ft["geometry"]) if ft.get("geometry") else None
        if g is None or g.is_empty:
            continue
        g = (g if g.is_valid else g.buffer(0)).intersection(sq)
        if not g.is_empty:
            feats.append({**ft, "geometry": mapping(affinity.translate(g, -x0, -z0))})
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({**js, "features": feats}, f)
    return len(feats)


def crop_bundle(src: str, x0: float, z0: float, size: float, dst: str) -> dict:
    """Cut the square (x0, z0, size; local metres of src) out of the bundle src
    into a new bundle dst whose SW corner is that square's: heights, rasters,
    satellite map, ground masks, roads, rivers, forest outlines and object rows,
    clipped and shifted. report.json gets the square's grid (its other numbers
    are the source's); geojson in geographic coordinates is copied as it is."""
    src, final = os.path.abspath(src), os.path.abspath(dst)
    dst = final + ".part"                  # moved into place when whole: never half a bundle
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(os.path.join(dst, "handoff"))
    os.makedirs(os.path.join(dst, "objects"))
    man = json.load(open(os.path.join(src, "manifest.json")))
    g = man["grid"]
    map_m, map_h = g["cols"] * g["cell_m"], g["rows"] * g["cell_m"]
    rep = {"src": src, "x0": x0, "z0": z0, "size": size}
    _crop_asc(os.path.join(src, "heightmap.asc"), os.path.join(dst, "heightmap.asc"), x0, z0, size)
    for tif in ("heightmap.tif", "biome_id.tif", "zone.tif", "density.tif", "density_class.tif"):
        if os.path.exists(os.path.join(src, tif)):
            _crop_tif(os.path.join(src, tif), os.path.join(dst, tif), x0, z0, size)
    for d in ("", "handoff"):
        for fn in os.listdir(os.path.join(src, d) if d else src):
            p = os.path.join(src, d, fn)
            if fn.endswith(".png"):
                if not _crop_png(p, os.path.join(dst, d, fn), x0, z0, size, map_m, map_h):
                    if fn == "satellite_map.png" or fn.startswith("surface_"):
                        raise ValueError(f"{p}: its shape does not fit the bundle's grid")
            elif d == "handoff" and fn.endswith(".json"):
                shutil.copy2(p, os.path.join(dst, d, fn))
    for lay in LAYER_FILES:
        if os.path.exists(os.path.join(src, lay)):
            rep[lay] = _crop_layer(os.path.join(src, lay), os.path.join(dst, lay), x0, z0, size,
                                   MIN_MARKING_M if lay == "road_markings.layer" else MIN_PIECE_M)
    vo = os.path.join(src, "handoff", "vegetation_outlines.txt")
    if os.path.exists(vo):
        rep["outlines"] = _crop_outlines(vo, os.path.join(dst, "handoff", "vegetation_outlines.txt"),
                                         x0, z0, size)
    rep["objects"] = {}
    od = os.path.join(src, "objects")
    if os.path.isdir(od):
        for fn in sorted(os.listdir(od)):
            p = os.path.join(od, fn)
            if fn.endswith(".csv") and fn not in ("roads_reference.csv", "locations.csv"):
                rep["objects"][fn] = _crop_csv(p, os.path.join(dst, "objects", fn), x0, z0, size)
            elif fn.startswith("prefab_mapping") or fn.endswith((".geojson", ".csv")):
                shutil.copy2(p, os.path.join(dst, "objects", fn))
    if os.path.exists(os.path.join(src, "ENFUSION_IMPORT.md")):
        shutil.copy2(os.path.join(src, "ENFUSION_IMPORT.md"), os.path.join(dst, "ENFUSION_IMPORT.md"))
    if os.path.exists(os.path.join(src, "rivers_water.geojson")):
        _crop_local_geojson(os.path.join(src, "rivers_water.geojson"), os.path.join(dst, "rivers_water.geojson"),
                            x0, z0, size)
    # the manifest of the square: its grid and local origin
    b = g["bounds"]
    nb = [b[0] + x0, b[1] + z0, b[0] + x0 + size, b[1] + z0 + size]
    n = int(round(size / g["cell_m"]))
    man["grid"] = {**g, "rows": n, "cols": n, "bounds": nb}
    lo = man.get("local_origin", {})
    man["local_origin"] = {**lo, "easting": nb[0], "northing": nb[1],
                           "convert": f"X = easting - {nb[0]:.3f} ; Z = northing - {nb[1]:.3f}"}
    if os.path.exists(os.path.join(src, "report.json")):
        with open(os.path.join(src, "report.json"), encoding="utf-8") as f:
            full = json.load(f)
        if isinstance(full.get("area"), dict):
            full["area"] = {**full["area"], "rows": n, "cols": n, "bounds": nb}
        full["cropped_from"] = {"bundle": src, "x0": x0, "z0": z0, "size_m": size}
        with open(os.path.join(dst, "report.json"), "w", encoding="utf-8") as f:
            json.dump(full, f, indent=2)
    man["cropped_from"] = {"bundle": src, "x0": x0, "z0": z0, "size_m": size}
    with open(os.path.join(dst, "manifest.json"), "w") as f:
        json.dump(man, f, indent=2)
    if os.path.exists(final):
        shutil.rmtree(final)
    os.replace(dst, final)
    return rep


# ---------------------------------------------------------------------------
# fidelity
# ---------------------------------------------------------------------------
def _edge_dist_m(n: int, cell: float):
    import numpy as np
    i = np.arange(n)
    d1 = np.minimum(i, n - 1 - i) * cell + cell / 2
    return np.minimum(d1[:, None], d1[None, :])


EDGE_BANDS = (32, 64, 128, 256, 512)


def _raster_cmp(a, b, cell: float, tol: float = 0.0) -> dict:
    import numpy as np
    if a.shape != b.shape:
        return {"error": f"shape {a.shape} vs {b.shape}"}
    if a.dtype.kind == "f" or b.dtype.kind == "f":
        diff = ~(np.isclose(a, b, atol=tol, rtol=0) | (np.isnan(a) & np.isnan(b)))
    else:
        diff = a != b
    ed = _edge_dist_m(a.shape[0], cell)
    r = {"identical_pct": round(100 * (1 - diff.mean()), 3), "cells": int(a.size),
         "differ": int(diff.sum())}
    if diff.any():
        r["differ_within_m"] = {str(m): round(100 * float(diff[ed < m].sum()) / diff.sum(), 1)
                                for m in EDGE_BANDS}
        r["max_edge_dist_m"] = float(ed[diff].max())
        inner = ed >= 256
        r["identical_pct_inner256"] = round(100 * (1 - diff[inner].mean()), 3) if inner.any() else None
        if a.dtype.kind == "f":
            dd = np.abs(a.astype("float64") - b.astype("float64"))
            r["max_abs_diff"] = round(float(np.nanmax(dd)), 3)
            r["mean_abs_diff"] = round(float(np.nanmean(dd)), 4)
    return r


def _read_asc(path):
    import numpy as np
    return np.loadtxt(path, skiprows=6, dtype=np.float32)


def _read_png(path):
    import numpy as np
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    return np.asarray(Image.open(path))


def _read_tif(path):
    import rasterio
    with rasterio.open(path) as ds:
        return ds.read(1)


def _csv_rows(path):
    rows = []
    if not os.path.exists(path):
        return rows
    for line in open(path, encoding="utf-8"):
        m = CSV_ROW.match(line.rstrip("\n"))
        if m:
            rows.append((m[1], float(m[2]), float(m[3]), float(m[4]), m[5].split()))
    return rows


def _match_rows(a, b, tol=0.05):
    """How many rows of a have a row of b with the same prefab within tol m
    (and within 1 m), greedy nearest."""
    import numpy as np
    from collections import defaultdict
    by = defaultdict(list)
    for r in b:
        by[r[0]].append(r)
    exact = near = 0
    for pf, rs in by.items():
        pa = np.array([(r[1], r[3]) for r in a if r[0] == pf]).reshape(-1, 2)
        pb = np.array([(r[1], r[3]) for r in rs]).reshape(-1, 2)
        if not len(pa) or not len(pb):
            continue
        from scipy.spatial import cKDTree
        d, _ = cKDTree(pb).query(pa)
        exact += int((d <= tol).sum())
        near += int((d <= 1.0).sum())
    return exact, near


def _layer_len(path):
    from collections import defaultdict
    out = defaultdict(float)
    if not os.path.exists(path):
        return {}
    txt = open(path).read()
    for m in SPLINE_RE.finditer(txt):
        kind = m[2].strip().lstrip("/").strip().split("|")[0].strip()
        pts = [(float(a), float(c)) for a, _, c in re.findall(r"Position (\S+) (\S+) (\S+)", m[6])]
        out[kind] += sum(math.dist(u, v) for u, v in zip(pts, pts[1:]))
    return {k: round(v) for k, v in sorted(out.items())}


def _outline_area(path):
    from collections import defaultdict
    from shapely.ops import unary_union
    from .enfusion import read_outline_file
    by = defaultdict(list)
    trees = defaultdict(float)
    for ft, scale, poly in read_outline_file(path):
        by[ft].append(poly.buffer(0))
        trees[ft] += poly.area * scale
    return {k: unary_union(v) for k, v in by.items()}, trees


def fidelity(tile_bundle: str, map_bundle: str, x0: float, z0: float,
             size: float | None = None, scratch: str | None = None) -> dict:
    """Compare a tile's bundle with the same square of a bigger map's bundle:
    the map bundle is cropped (crop_bundle) and every layer compared."""
    import numpy as np
    man = json.load(open(os.path.join(tile_bundle, "manifest.json")))
    cell = man["grid"]["cell_m"]
    size = size or man["grid"]["cols"] * cell
    ref = scratch or os.path.join(os.path.dirname(os.path.abspath(tile_bundle)), "_map_crop")
    crop_bundle(map_bundle, x0, z0, size, ref)
    res: dict = {"tile": tile_bundle, "map": map_bundle, "x0": x0, "z0": z0, "size": size,
                 "rasters": {}, "masks": {}, "objects": {}, "lines": {}, "forests": {}}
    res["rasters"]["heightmap.asc"] = _raster_cmp(_read_asc(os.path.join(tile_bundle, "heightmap.asc")),
                                                 _read_asc(os.path.join(ref, "heightmap.asc")), cell, tol=0.005)
    for tif in ("biome_id.tif", "zone.tif", "density_class.tif", "density.tif"):
        a, b = os.path.join(tile_bundle, tif), os.path.join(ref, tif)
        if os.path.exists(a) and os.path.exists(b):
            res["rasters"][tif] = _raster_cmp(_read_tif(a), _read_tif(b), cell, tol=1e-4)
    a, b = os.path.join(tile_bundle, "satellite_map.png"), os.path.join(ref, "satellite_map.png")
    if os.path.exists(b) and not os.path.exists(a):
        res["rasters"]["satellite_map.png"] = {"error": "missing in the tile bundle"}
    if os.path.exists(a) and os.path.exists(b):
        A, B = _read_png(a).astype("int16"), _read_png(b).astype("int16")
        if A.shape == B.shape:
            d = np.abs(A - B).max(axis=-1) if A.ndim == 3 else np.abs(A - B)
            px = size / A.shape[0]
            r = _raster_cmp(d > 0, np.zeros_like(d, bool), px)
            r["mean_abs_diff"] = round(float(np.abs(A - B).mean()), 3)
            r["over_8_pct"] = round(100 * float((d > 8).mean()), 3)
            res["rasters"]["satellite_map.png"] = r
    for fn in sorted(set(os.listdir(os.path.join(tile_bundle, "handoff"))) |
                     set(os.listdir(os.path.join(ref, "handoff")))):
        if fn.startswith("surface_") and fn.endswith(".png") and fn != "surface_preview.png":
            b = os.path.join(ref, "handoff", fn)
            if not os.path.exists(b):
                res["masks"][fn] = {"error": "not in the map bundle"}
                continue
            if not os.path.exists(os.path.join(tile_bundle, "handoff", fn)):
                used = round(100 * float((_read_png(b) > 127).mean()), 2)
                if used:                   # an empty layer left out is no difference
                    res["masks"][fn] = {"error": f"missing in the tile bundle (map {used}%)"}
                continue
            A, B = _read_png(os.path.join(tile_bundle, "handoff", fn)), _read_png(b)
            r = _raster_cmp(A > 127, B > 127, size / A.shape[0])
            r["tile_pct"] = round(100 * float((A > 127).mean()), 2)
            r["map_pct"] = round(100 * float((B > 127).mean()), 2)
            res["masks"][fn] = r
    for fn in sorted(set(os.listdir(os.path.join(tile_bundle, "objects"))) |
                     set(os.listdir(os.path.join(ref, "objects")))):
        if not fn.endswith(".csv") or fn in ("roads_reference.csv", "locations.csv"):
            continue
        A = _csv_rows(os.path.join(tile_bundle, "objects", fn))
        B = _csv_rows(os.path.join(ref, "objects", fn))
        if not A and not B:
            continue
        ex, near = _match_rows(A, B)
        res["objects"][fn] = {"tile": len(A), "map": len(B), "matched_5cm": ex, "matched_1m": near,
                              "matched_pct": round(100 * ex / max(len(A), len(B)), 1) if (A or B) else 100.0}
    for lay in LAYER_FILES:
        res["lines"][lay] = {"tile_m": _layer_len(os.path.join(tile_bundle, lay)),
                             "map_m": _layer_len(os.path.join(ref, lay))}
    vo_a = os.path.join(tile_bundle, "handoff", "vegetation_outlines.txt")
    vo_b = os.path.join(ref, "handoff", "vegetation_outlines.txt")
    if os.path.exists(vo_a) and os.path.exists(vo_b):
        A, ta = _outline_area(vo_a)
        B, tb = _outline_area(vo_b)
        for ft in sorted(set(A) | set(B)):
            ga, gb = A.get(ft), B.get(ft)
            ia = ga.area if ga is not None else 0.0
            ib = gb.area if gb is not None else 0.0
            inter = ga.intersection(gb).area if ga is not None and gb is not None else 0.0
            union = ia + ib - inter
            res["forests"][ft] = {"tile_ha": round(ia / 1e4, 2), "map_ha": round(ib / 1e4, 2),
                                  "iou": round(inter / union, 3) if union else 1.0,
                                  "tile_scaled_ha": round(ta.get(ft, 0) / 1e4, 2),
                                  "map_scaled_ha": round(tb.get(ft, 0) / 1e4, 2)}
    return res


def fidelity_table(res: dict) -> str:
    rows = ["layer | identical % | inner (>=256 m from edge) % | diffs within 64 / 128 / 256 m of edge | note"]

    def line(name, r, note=""):
        if "error" in r:
            rows.append(f"{name} | - | - | - | {r['error']}")
            return
        w = r.get("differ_within_m", {})
        rows.append(f"{name} | {r['identical_pct']} | {r.get('identical_pct_inner256', r['identical_pct'])} | "
                    f"{w.get('64', '-')} / {w.get('128', '-')} / {w.get('256', '-')} | {note}")
    for k, r in res["rasters"].items():
        line(k, r, f"max |d| {r.get('max_abs_diff', '')}")
    for k, r in res["masks"].items():
        line(k, r, f"tile {r.get('tile_pct')}% map {r.get('map_pct')}%")
    rows.append("objects | tile rows | map rows | matched (5 cm) | matched (1 m)")
    for k, r in res["objects"].items():
        rows.append(f"{k} | {r['tile']} | {r['map']} | {r['matched_5cm']} ({r['matched_pct']}%) | {r['matched_1m']}")
    for k, r in res["lines"].items():
        rows.append(f"{k} | tile {r['tile_m']} | map {r['map_m']}")
    rows.append("forest type | tile ha | map ha | IoU | tile ha x scale | map ha x scale")
    for k, r in res["forests"].items():
        rows.append(f"{k} | {r['tile_ha']} | {r['map_ha']} | {r['iou']} | {r['tile_scaled_ha']} | {r['map_scaled_ha']}")
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["exec"]:
        rest = argv[1:]
        if rest[:1] == ["--"]:
            rest = rest[1:]
        return _exec(rest)
    ap = argparse.ArgumentParser(prog="python -m biome_brain.looktiles", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiles-file", default=None, help="look_tiles.json (default: enfusion/tools/look_tiles.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("bundle")
    p.add_argument("tile")
    p.add_argument("--margin", type=float, default=None, help="metres built around the tile, cropped off after")
    p.add_argument("--root", default=None)
    p.add_argument("--no-context", action="store_true", help="no --context: the window's own ocean and coast distance")
    p.add_argument("--map-bundle", default=None, help="the map bundle whose budget factors the tile replays (default: build.map_bundle)")
    p = sub.add_parser("batch")
    p.add_argument("tiles", nargs="*")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--margin", type=float, default=None)
    p.add_argument("--root", default=None)
    p.add_argument("--reserve-pct", type=float, default=MEM_RESERVE_PCT)
    p.add_argument("--no-context", action="store_true")
    p.add_argument("--map-bundle", default=None)
    p.add_argument("--tag", default="", help="suffix for the output folders")
    p.add_argument("--json", default=None, help="write the result here")
    sub.add_parser("map", help="build the reference map bundle the tiles replay their density from")
    p = sub.add_parser("ensure", help="build only the tile bundles that are out of date")
    p.add_argument("tiles", nargs="*")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--fresh", action="store_true", help="build them whatever the record says")
    p.add_argument("--plan", action="store_true", help="say what would be built, build nothing")
    p.add_argument("--json", default=None, help="write the result here")
    p = sub.add_parser("crop")
    p.add_argument("bundle")
    p.add_argument("x0", type=float)
    p.add_argument("z0", type=float)
    p.add_argument("size", type=float)
    p.add_argument("dst")
    p = sub.add_parser("crop-all", help="every tile cut out of a built map bundle (exact by construction)")
    p.add_argument("map_bundle")
    p.add_argument("tiles", nargs="*")
    p.add_argument("--root", default=None)
    p = sub.add_parser("fidelity")
    p.add_argument("tile_bundle")
    p.add_argument("map_bundle")
    p.add_argument("x0", type=float, nargs="?")
    p.add_argument("z0", type=float, nargs="?")
    p.add_argument("--tile", default=None, help="take x0/z0 from this look tile")
    p.add_argument("--json", default=None)
    p = sub.add_parser("viewpoints")
    p.add_argument("tile")
    p.add_argument("--frame", choices=["tile", "map"], default="tile")
    p.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    cfg = load_tiles(a.tiles_file)
    if a.cmd == "list":
        for t in cfg["tiles"]:
            w = tile_window(cfg, t)
            print(f"{t['name']:8} map_sw {t['map_sw']}  utm {','.join(f'{v:.0f}' for v in w)}  "
                  f"{len(t['viewpoints'])} views  {t['why']}")
        return 0
    if a.cmd in ("bundle", "batch"):
        names = [a.tile] if a.cmd == "bundle" else (a.tiles or [t["name"] for t in cfg["tiles"]])
        margin = cfg["build"].get("margin_m", 0.0) if a.margin is None else a.margin
        if a.no_context:
            cfg["build"]["context"] = False
        if a.map_bundle is not None:
            cfg["build"]["map_bundle"] = a.map_bundle or None
        cfg["build"]["tag"] = getattr(a, "tag", "")
        res = run_batch(cfg, names, jobs=1 if a.cmd == "bundle" else a.jobs, margin_m=margin,
                        root=a.root, reserve_pct=getattr(a, "reserve_pct", MEM_RESERVE_PCT))
        print(json.dumps(res, indent=1))
        if getattr(a, "json", None):
            with open(a.json, "w") as f:
                json.dump(res, f, indent=1)
        return 0 if all(r["rc"] == 0 for r in res["tiles"]) else 1
    if a.cmd == "map":
        return build_map(cfg)
    if a.cmd == "ensure":
        note = map_note(cfg)
        if note:
            print(f"  NOTE: {note}", flush=True)
        names = a.tiles or [t["name"] for t in cfg["tiles"]]
        margin = float(cfg["build"].get("margin_m", 0.0))
        out = {"tiles": {}, "wall_s": 0.0, "note": note}
        for n in names:
            need, why = ("full", "asked for") if a.fresh else bundle_need(cfg, n, margin)
            out["tiles"][n] = {"need": need, "why": why, "bundle": str(tile_paths(cfg, n, None, margin)["final"]),
                               "rc": 0}
            print(f"  {n}: {'bundle up to date' if need == 'none' else 'bundle: ' + need} ({why})", flush=True)
        kinds = {n: r["need"] for n, r in out["tiles"].items() if r["need"] != "none"}
        if kinds and not a.plan:
            res = run_batch(cfg, list(kinds), jobs=max(1, a.jobs), margin_m=margin, kinds=kinds)
            out["wall_s"] = res["wall_s"]
            for r in res["tiles"]:
                out["tiles"][r["tile"]].update(rc=r["rc"], seconds=r["wall_s"], log=r["log"])
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1)
        return 0 if all(r["rc"] == 0 for r in out["tiles"].values()) else 1
    if a.cmd == "crop-all":
        prof = cfg["build"].get("profile_name", "point-sur-20k")
        for name in a.tiles or [t["name"] for t in cfg["tiles"]]:
            t = get_tile(cfg, name)
            dst = Path(a.root or cfg["build"]["scratch"]) / name / "crop" / prof
            t0 = time.time()
            crop_bundle(a.map_bundle, float(t["map_sw"][0]), float(t["map_sw"][1]), float(cfg["tile_m"]), str(dst))
            print(f"{name}: {dst} ({time.time() - t0:.1f} s)")
        return 0
    if a.cmd == "crop":
        print(json.dumps(crop_bundle(a.bundle, a.x0, a.z0, a.size, a.dst), indent=1))
        return 0
    if a.cmd == "fidelity":
        x0, z0 = a.x0, a.z0
        if a.tile:
            x0, z0 = get_tile(cfg, a.tile)["map_sw"]
        res = fidelity(a.tile_bundle, a.map_bundle, x0, z0)
        if a.json:
            with open(a.json, "w") as f:
                json.dump(res, f, indent=1)
        print(fidelity_table(res))
        return 0
    if a.cmd == "viewpoints":
        vp = viewpoints(cfg, get_tile(cfg, a.tile), a.frame)
        s = json.dumps(vp, indent=1)
        if a.out:
            with open(a.out, "w") as f:
                f.write(s)
        else:
            print(s)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
