"""Local web GUI for Biome Brain — a stdlib-only control panel.

No new dependencies: a threaded `http.server` serves one page and a small
JSON/SSE API that drives the existing engine: the small-map build (`/api/run`),
the big-map steps (`run-full`, `bundle-full`), `enfusion --write`, `trees`,
`doctor`, and the Workbench build script (`Build-EnfusionMap.ps1`). It streams
each run's log live, keeps it in `<out>/_gui_logs/<run id>.log`, and lets a
reloaded page find a run that is still going and pick its log up again.

The server itself needs nothing beyond the Python standard library, and all of
its own files are local. The page's slippy map loads Leaflet and map tiles from
the internet; without a connection the rest of the page still works.

One run at a time: a second build, or a terrain preview during a build, gets
HTTP 409 (both would write the same out/ folders). `doctor` is read-only and
may run alongside. A Workbench build also gets 409 while a build script the
server did not start (a terminal, an earlier GUI) is driving Workbench.

Launch with `biome-brain gui` (see cli.py). Bind is localhost only, and so are
the requests it takes: a Host other than this machine, a POST from another
site's page (Origin), a POST body that is not application/json, or an upload
without X-Filename is refused, so a web page elsewhere cannot start builds.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")

MAX_UPLOAD_BYTES = 4 * 1024 ** 3          # 4 GB per dropped file
UPLOAD_CHUNK = 1024 * 1024
WORLD_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
ADDON_RE = re.compile(r"^[A-Za-z0-9 _.\-]{1,80}$")
BATCH_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
IMPORT_RE = re.compile(rb"BB_(?:Road|River|Veg|Obj)_")
_PROFILE_KEY = re.compile(
    r"""^profile:[ \t]*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s#]+))""", re.M)
# Only these may be stopped under the build script's PowerShell (its own
# Start-Job helpers and their console hosts). Workbench is never one of them.
_STOPPABLE = ("powershell.exe", "pwsh.exe", "conhost.exe")
_WORKBENCH_PREFIX = "armareforgerworkbench"


class BadRequest(Exception):
    """Bad input from the page: HTTP 400 with a plain message."""


class HttpError(Exception):
    """A refused request with its own status (403 foreign site, 415 not JSON)."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# The page is only served to the machine it runs on. Requests whose Host is
# anything else (DNS rebinding) or that come from another site are refused.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Busy(Exception):
    """Another run is going: HTTP 409."""

    def __init__(self, active_run_id: str | None, message: str | None = None):
        super().__init__(message or "Another build is still running. Wait for it to "
                         "finish, or stop it first.")
        self.active_run_id = active_run_id


# -------------------------------------------------------------------------
# Paths and the engine interpreter
# -------------------------------------------------------------------------
def default_project_root() -> str:
    """The repo this package lives in (src/biome_brain/webgui -> repo), so the
    GUI works when launched from any folder. Falls back to the current folder
    when the package is installed somewhere without the repo around it."""
    cand = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
    if os.path.isdir(os.path.join(cand, "profiles")) or \
            os.path.exists(os.path.join(cand, "pyproject.toml")):
        return cand
    return os.path.abspath(os.getcwd())


def default_addons_root() -> str:
    return os.path.join(os.path.expanduser("~"), "BiomeBrain", "addons")


def _can_import_engine(python: str) -> bool:
    """True if `python` can load the heavy engine deps (rasterio/geopandas)."""
    try:
        r = subprocess.run([python, "-c", "import rasterio, geopandas"],
                           capture_output=True, timeout=30)
        return r.returncode == 0
    except Exception:
        return False


def resolve_engine_python(project_root: str) -> tuple[str, bool]:
    """Pick the interpreter that runs the pipeline.

    Prefer a virtualenv under the project (that is where the GDAL stack lives),
    then the interpreter running this server. Returns (python, verified) where
    verified means it can import rasterio/geopandas. The server still starts if
    none verifies; /api/status carries the warning so the page can show it.
    """
    cands: list[str] = []
    for rel in (".venv", "venv", "env"):
        for sub in ("bin/python", "Scripts/python.exe"):
            p = os.path.join(project_root, rel, sub)
            if os.path.exists(p):
                cands.append(p)
    cands.append(sys.executable)
    for p in cands:
        if _can_import_engine(p):
            return p, True
    return sys.executable, False


def profile_name_of(path: str) -> str:
    """The profile's `profile:` name, which the engine names its output folder
    after (profile.py: raw.get("profile", "unnamed")). Read without YAML so the
    server stays stdlib-only."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return "unnamed"
    m = _PROFILE_KEY.search(text)
    if not m:
        return "unnamed"
    name = next((g for g in m.groups() if g is not None), "").strip()
    return name or "unnamed"


def layer_has_import(path: str, chunk: int = 4 * 1024 * 1024) -> bool:
    """True if a .layer file holds a Biome Brain import (BB_Road_/BB_River_/
    BB_Veg_/BB_Obj_ entity names). Reads in chunks and stops at the first hit:
    these files can be hundreds of MB."""
    tail = b""
    try:
        with open(path, "rb") as f:
            while True:
                buf = f.read(chunk)
                if not buf:
                    return False
                if IMPORT_RE.search(tail + buf):
                    return True
                tail = buf[-16:]
    except OSError:
        return False


def build_unfinished(progress_path: str) -> bool:
    """True if <World>.build_progress.json is from a build that stopped part
    way. Build-EnfusionMap.ps1 keeps the file after a good build too; its last
    recorded step is 'textures'. A file that cannot be read counts as
    unfinished (Resume will say if it does not match)."""
    if not os.path.isfile(progress_path):
        return False
    try:
        with open(progress_path, encoding="utf-8-sig") as f:
            done = (json.load(f) or {}).get("done") or []
    except (OSError, ValueError, AttributeError):
        return True
    if isinstance(done, str):            # PowerShell 5.1 writes a 1-item array as a string
        done = [done]
    return "textures" not in done


# -------------------------------------------------------------------------
# Windows process tree (stopping the build script, never Workbench)
# -------------------------------------------------------------------------
def _win_process_table() -> list[tuple[int, int, str, int | None]]:
    """(pid, parent pid, exe name, creation time) for every process, from a
    Toolhelp snapshot (ctypes, no extra packages). Empty off Windows."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    def created(pid: int) -> int | None:
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
            if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                       ctypes.byref(kt), ctypes.byref(ut)):
                return None
            return (c.dwHighDateTime << 32) | c.dwLowDateTime
        finally:
            k32.CloseHandle(h)

    snap = k32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    rows: list[tuple[int, int, str, int | None]] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            rows.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID),
                         pe.szExeFile, None))
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)
    return [(pid, ppid, name, created(pid)) for pid, ppid, name, _ in rows]


def workbench_stop_targets(root_pid: int,
                           table: list[tuple[int, int, str, int | None]]) -> list[int]:
    """The processes to stop for a Workbench build: the build script's own
    PowerShell (root) and, below it, only PowerShell job processes and their
    console hosts. Workbench (and anything under it) is never included. A child
    whose creation time is unknown, or older than its parent's (a reused pid),
    is left alone."""
    by_parent: dict[int, list[tuple[int, str, int | None]]] = {}
    created: dict[int, int | None] = {}
    for pid, ppid, name, ct in table:
        created[pid] = ct
        if pid != ppid:
            by_parent.setdefault(ppid, []).append((pid, name, ct))
    out = [root_pid]
    stack = [root_pid]
    seen = {root_pid}
    while stack:
        parent = stack.pop()
        pct = created.get(parent)
        for pid, name, ct in by_parent.get(parent, []):
            low = (name or "").lower()
            if pid in seen or low.startswith(_WORKBENCH_PREFIX) or low not in _STOPPABLE:
                continue
            if ct is None or (pct is not None and ct < pct):
                continue
            seen.add(pid)
            out.append(pid)
            stack.append(pid)
    return out


def workbench_script_parents(table: list[tuple[int, int, str, int | None]]) -> list[int]:
    """Live PowerShell processes that started a running Workbench: a build
    script (or a terminal that ran one) still driving it. A parent whose
    creation time is later than Workbench's is a reused pid, not the parent."""
    rows = {pid: (ppid, (name or "").lower(), ct) for pid, ppid, name, ct in table}
    out = set()
    for pid, (ppid, name, ct) in rows.items():
        if not name.startswith(_WORKBENCH_PREFIX) or ppid == pid:
            continue
        parent = rows.get(ppid)
        if not parent or parent[1] not in ("powershell.exe", "pwsh.exe"):
            continue
        pct = parent[2]
        if pct is not None and ct is not None and pct > ct:
            continue
        out.add(ppid)
    return sorted(out)


def _kill_argv(pid: int) -> list[str]:
    """One process only: never /T (the tree under the build script holds
    Workbench, started with Start-Process)."""
    return ["taskkill", "/PID", str(pid), "/F"]


# -------------------------------------------------------------------------
# One run
# -------------------------------------------------------------------------
class Run:
    """One engine or build-script invocation and its streamed output."""

    def __init__(self, run_id: str, out_dir: str | None, profile_name: str = "",
                 kind: str = "run", label: str = "", log_path: str | None = None,
                 cmd: list[str] | None = None):
        self.id = run_id
        self.kind = kind
        self.label = label or kind
        self.out_dir = out_dir
        self.profile_name = profile_name
        self.cmd = list(cmd or [])
        self.lines: list[str] = []
        self.done = False
        self.rc: int | None = None
        self.report: dict | None = None
        self.started = time.time()
        self.ended: float | None = None
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self.log_path = log_path
        self.workbench = kind == "workbench_build"
        self.app: App | None = None
        self._lock = threading.Lock()
        self._log = None
        if log_path:
            try:
                os.makedirs(os.path.dirname(log_path), exist_ok=True)
                self._log = open(log_path, "a", encoding="utf-8")
            except OSError:
                self._log = None

    def append(self, line: str) -> None:
        with self._lock:
            self.lines.append(line)
            if self._log is not None:
                try:
                    self._log.write(line + "\n")
                    self._log.flush()
                except (OSError, ValueError):
                    pass

    def snapshot(self, since: int) -> list[str]:
        with self._lock:
            return self.lines[since:]

    def finish(self, rc: int | None) -> None:
        with self._lock:
            self.rc = rc
            self.done = True
            if self.ended is None:
                self.ended = time.time()
            if self._log is not None:
                try:
                    self._log.close()
                except OSError:
                    pass
                self._log = None

    def info(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label,
                "started": self.started, "ended": self.ended, "done": self.done, "rc": self.rc,
                "cancelled": self.cancelled, "log_path": self.log_path,
                "out_dir": self.out_dir}

    def cancel(self) -> bool:
        """Stop the run. Returns True if a live process was signalled.

        A Workbench build stops only the build script's PowerShell and its
        helper jobs, never Workbench; the world can be finished with Resume.
        Engine runs signal their whole process group on POSIX (child downloads
        too), escalating to a hard kill after a short grace period."""
        import signal
        with self._lock:
            self.cancelled = True
            proc = self.proc
        if proc is None or proc.poll() is not None:
            return False
        if self.workbench:
            # Both lines go in before any kill: once the script dies the run
            # finishes and closes its log file, and later lines would be lost.
            self.append("$ stop requested: stopping the build script "
                        "(Workbench is never closed)")
            self.append("Stopped. Workbench was not closed (if it was running). To "
                        "finish this world, tick \"Resume\" and build again.")
            app = self.app
            runner = app.run_kill if app else subprocess.run
            table = (app.process_table if app else _win_process_table)()
            for pid in workbench_stop_targets(proc.pid, table):
                try:
                    runner(_kill_argv(pid), capture_output=True, timeout=15)
                except Exception:
                    pass
            return True
        self.append("$ stop requested — terminating build")

        def _term(p: subprocess.Popen) -> None:
            try:
                if os.name == "posix":
                    try:
                        os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        p.terminate()
                else:
                    p.terminate()
            except Exception:
                return
            try:
                p.wait(timeout=5)
            except Exception:
                try:
                    if os.name == "posix":
                        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                    else:
                        p.kill()
                except Exception:
                    pass

        threading.Thread(target=_term, args=(proc,), daemon=True).start()
        return True


# -------------------------------------------------------------------------
# The app: paths, the run registry, validation
# -------------------------------------------------------------------------
def _flag(req: dict, key: str) -> bool:
    v = req.get(key)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _int_field(req: dict, key: str, what: str, lo: int, hi: int,
               allow_zero: bool = False) -> int | None:
    v = req.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        if isinstance(v, bool):
            raise ValueError
        n = int(str(v).strip())
    except ValueError:
        raise BadRequest(f"{what} must be a whole number, not \"{v}\".") from None
    if allow_zero and n == 0:
        return 0
    if not lo <= n <= hi:
        raise BadRequest(f"{what} must be between {lo} and {hi}"
                         + (" (or 0 for off)." if allow_zero else "."))
    return n


def _year_field(v, what: str) -> int | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        if isinstance(v, bool):
            raise ValueError
        y = int(str(v).strip())
    except ValueError:
        raise BadRequest(f"{what} must be a year like 2024, not \"{v}\".") from None
    if not 2000 <= y <= 2100:
        raise BadRequest(f"{what} must be a year like 2024, not {y}.")
    return y


def _finite(v) -> float | None:
    try:
        if isinstance(v, bool):
            return None
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


class App:
    """Holds project paths and the live run registry."""

    def __init__(self, project_root: str, profiles_dir: str, out_root: str,
                 upload_dir: str, engine_python: str | None = None,
                 addons_root: str | None = None, engine_ok: bool = True,
                 engine_warning: str = "", debug: bool = True):
        self.project_root = project_root
        self.profiles_dir = profiles_dir
        self.out_root = out_root
        self.upload_dir = upload_dir
        self.engine_python = engine_python or sys.executable
        self.engine_ok = engine_ok
        self.engine_warning = engine_warning
        self.addons_root = addons_root or default_addons_root()
        self.debug = debug
        self.log_dir = os.path.join(out_root, "_gui_logs")
        self.build_script = os.path.join(project_root, "enfusion", "tools",
                                         "Build-EnfusionMap.ps1")
        self.is_windows = os.name == "nt"
        self.powershell = shutil.which("powershell") or shutil.which("powershell.exe")
        self.max_upload = MAX_UPLOAD_BYTES
        self.session = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.runs: dict[str, Run] = {}
        self.active_run_id: str | None = None
        self._lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._import_cache: dict[str, tuple[float, int, bool]] = {}
        self._catalog: tuple[float, dict] | None = None
        # Hooks the tests replace (never reach Workbench or a real build).
        self.argv_filter = None                    # argv -> argv actually spawned
        self.process_table = _win_process_table
        self.run_kill = subprocess.run
        self.open_folder = getattr(os, "startfile", None)
        self.workbench_running = self._workbench_running
        self.foreign_builds = self._foreign_builds   # -> pids of other build scripts
        self.allowed_hosts = set(LOCAL_HOSTS)

    # ---- env for engine subprocesses ------------------------------------
    def _env(self) -> dict:
        src = os.path.join(self.project_root, "src")
        pp = os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH", "")) if p)
        return {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONPATH": pp,
                "PYTHONIOENCODING": "utf-8"}

    # ---- profiles -------------------------------------------------------
    def list_profiles(self) -> list[dict]:
        out = []
        if os.path.isdir(self.profiles_dir):
            for fn in sorted(os.listdir(self.profiles_dir)):
                if fn.endswith((".yaml", ".yml")):
                    p = os.path.join(self.profiles_dir, fn)
                    out.append({"name": fn.rsplit(".", 1)[0], "path": p,
                                "profile_name": profile_name_of(p)})
        return out

    def check_profile(self, path) -> str:
        """A profile path from the page must be a YAML file inside the
        profiles folder. Returns its absolute path."""
        if not isinstance(path, str) or not path.strip():
            raise BadRequest("Pick a profile first.")
        p = os.path.realpath(path)
        root = os.path.realpath(self.profiles_dir)
        try:
            inside = os.path.commonpath([os.path.normcase(p),
                                         os.path.normcase(root)]) == os.path.normcase(root)
        except ValueError:
            inside = False
        if not inside or not p.lower().endswith((".yaml", ".yml")) or not os.path.isfile(p):
            raise BadRequest("That profile is not in the profiles folder.")
        return p

    def profile_info(self, profile_path: str) -> dict:
        """Ask the engine interpreter for a profile's data-source defaults."""
        try:
            r = subprocess.run(
                [self.engine_python, "-m", "biome_brain.webgui.jobs", "info",
                 profile_path],
                cwd=self.project_root, capture_output=True, text=True, timeout=60,
                env=self._env(), encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout.strip():
                return json.loads(r.stdout.strip().splitlines()[-1])
            return {"error": (r.stderr or "info failed").strip()[:400]}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def catalog(self) -> dict:
        """`biome-brain profiles --json` for the profile picker (title, biome
        and species counts, needs CALVEG / fetch-ready). Cached until a
        profile file changes."""
        try:
            stamp = max([os.path.getmtime(os.path.join(self.profiles_dir, f))
                         for f in os.listdir(self.profiles_dir)] or [0.0])
        except OSError:
            stamp = 0.0
        if self._catalog and self._catalog[0] == stamp:
            return self._catalog[1]
        try:
            r = subprocess.run(
                [self.engine_python, "-m", "biome_brain.cli", "profiles", "--dir",
                 self.profiles_dir, "--json"],
                cwd=self.project_root, capture_output=True, text=True, timeout=120,
                env=self._env(), encoding="utf-8", errors="replace")
            if r.returncode != 0:
                return {"error": (r.stderr or "profiles failed").strip()[-400:]}
            res = {"profiles": json.loads(r.stdout)}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
        self._catalog = (stamp, res)
        return res

    # ---- the single-run lock ---------------------------------------------
    def active_run(self) -> Run | None:
        with self._lock:
            r = self.runs.get(self.active_run_id) if self.active_run_id else None
            return r if r and not r.done else None

    def check_idle(self) -> None:
        r = self.active_run()
        if r is not None:
            raise Busy(r.id)

    # ---- DEM hillshade preview (AOI backdrop) ---------------------------
    def dem_preview(self, profile_path: str, topo: list[str]) -> dict:
        import base64
        rid = uuid.uuid4().hex[:10]
        tmp = os.path.join(self.upload_dir, "_preview")
        os.makedirs(tmp, exist_ok=True)
        out_png = os.path.join(tmp, f"demprev_{rid}.png")
        # Its own mosaic file: a build (or another preview) started meanwhile
        # must not write the same <out>/_gui_merge/topo_mosaic.tif.
        mosaic = os.path.join(tmp, f"demprev_{rid}.tif")
        job = {"profile_path": profile_path, "topo": topo or [],
               "out_root": self.out_root, "out_png": out_png, "mosaic_path": mosaic}
        job_path = os.path.join(tmp, f"demprev_{rid}.json")
        with open(job_path, "w") as f:
            json.dump(job, f)
        try:
            r = subprocess.run(
                [self.engine_python, "-m", "biome_brain.webgui.jobs", "preview",
                 job_path], cwd=self.project_root, capture_output=True, text=True,
                timeout=180, env=self._env(), encoding="utf-8", errors="replace")
            info = None
            if r.stdout.strip():
                try:
                    info = json.loads(r.stdout.strip().splitlines()[-1])
                except json.JSONDecodeError:
                    info = None
            if info is None:
                return {"error": (r.stderr or "preview failed").strip()[-400:]}
            if info.get("error") or r.returncode != 0:
                return info if info.get("error") else {"error": "preview failed"}
            if os.path.exists(out_png):
                with open(out_png, "rb") as f:
                    info["png_b64"] = base64.b64encode(f.read()).decode()
            return info
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
        finally:
            for p in (job_path, out_png, mosaic):
                try:
                    os.remove(p)
                except OSError:
                    pass

    # ---- bundles / addons / workbench -----------------------------------
    def list_bundles(self) -> list[dict]:
        out = []
        if not os.path.isdir(self.out_root):
            return out
        for name in os.listdir(self.out_root):
            d = os.path.join(self.out_root, name)
            man = os.path.join(d, "manifest.json")
            asc = os.path.join(d, "heightmap.asc")
            if not (os.path.isfile(man) and os.path.isfile(asc)):
                continue
            cell = rows = cols = size = None
            try:
                with open(man, encoding="utf-8") as f:
                    g = (json.load(f) or {}).get("grid") or {}
                cell = _finite(g.get("cell_m"))
                rows = int(g["rows"]) if g.get("rows") is not None else None
                cols = int(g["cols"]) if g.get("cols") is not None else None
                if cell and (rows or cols):
                    size = max(rows or 0, cols or 0) * cell
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            try:
                modified = max(os.path.getmtime(man), os.path.getmtime(asc))
            except OSError:
                modified = 0.0
            out.append({
                "name": name, "path": d, "cell_m": cell, "size_m": size,
                "rows": rows, "cols": cols, "modified": modified,
                "has_outlines": os.path.isfile(
                    os.path.join(d, "handoff", "vegetation_outlines.txt")),
                "has_roads": os.path.isfile(os.path.join(d, "roads.layer")),
                "has_rivers": os.path.isfile(os.path.join(d, "rivers.layer")),
            })
        out.sort(key=lambda b: b["modified"], reverse=True)
        return out

    def bundle_path(self, name) -> str:
        if not isinstance(name, str) or not name:
            raise BadRequest("Pick a built map (bundle) first.")
        for b in self.list_bundles():
            if b["name"] == name:
                return b["path"]
        raise BadRequest(f"No built map called \"{name}\" in the output folder.")

    def _has_import_cached(self, layer: str) -> bool:
        try:
            st = os.stat(layer)
        except OSError:
            return False
        hit = self._import_cache.get(layer)
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
        res = layer_has_import(layer)
        self._import_cache[layer] = (st.st_mtime, st.st_size, res)
        return res

    def world_state(self, addon_dir: str, world: str) -> dict:
        layers = os.path.join(addon_dir, f"{world}_Layers")
        has = False
        if os.path.isdir(layers):
            for fn in sorted(os.listdir(layers)):
                if fn.lower().endswith(".layer") and \
                        self._has_import_cached(os.path.join(layers, fn)):
                    has = True
                    break
        return {"name": world, "has_import": has,
                "resumable": build_unfinished(
                    os.path.join(addon_dir, f"{world}.build_progress.json"))}

    def list_addons(self) -> dict:
        root = self.addons_root
        addons = []
        if os.path.isdir(root):
            for name in sorted(os.listdir(root), key=str.lower):
                d = os.path.join(root, name)
                if not os.path.isfile(os.path.join(d, "addon.gproj")):
                    continue
                worlds = [self.world_state(d, fn[:-4]) for fn in sorted(os.listdir(d))
                          if fn.lower().endswith(".ent") and os.path.isfile(os.path.join(d, fn))]
                addons.append({"name": name, "path": d, "worlds": worlds})
        return {"root": root, "addons": addons}

    def check_addon_name(self, name) -> str:
        if not isinstance(name, str) or not ADDON_RE.match(name) or ".." in name \
                or name.strip(" .") != name or not name.strip(" ."):
            raise BadRequest("Addon name: use 1-80 letters, digits, spaces, _ - or . "
                             "(no slashes, no '..', not starting or ending with a "
                             "space or dot).")
        return os.path.join(self.addons_root, name)

    def _workbench_running(self) -> bool:
        if not self.is_windows:
            return False
        try:
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ArmaReforgerWorkbench*",
                                "/FO", "CSV", "/NH"], capture_output=True, text=True,
                               timeout=15, errors="replace")
            return _WORKBENCH_PREFIX in (r.stdout or "").lower()
        except Exception:
            return False

    def _foreign_builds(self) -> list[int]:
        """Pids of Build-EnfusionMap.ps1 scripts this server did not start (one
        from a terminal, or from an earlier GUI). Such a script drives the open
        Workbench, so a second one must not start. Read-only process query;
        never touches Workbench or its port."""
        if not self.is_windows or not self.powershell:
            return []
        # The pattern is split so this query's own command line never matches.
        query = ("Get-CimInstance Win32_Process | Where-Object { "
                 "($_.Name -eq 'powershell.exe' -or $_.Name -eq 'pwsh.exe') -and "
                 "$_.ProcessId -ne $PID -and "
                 "$_.CommandLine -like ('*Build-Enfusion' + 'Map.ps1*') } | "
                 "ForEach-Object { $_.ProcessId }")
        pids: set[int] = set()
        try:
            r = subprocess.run([self.powershell, "-NoProfile", "-NonInteractive",
                                "-Command", query], capture_output=True, text=True,
                               timeout=30, errors="replace")
            pids |= {int(t) for t in (r.stdout or "").split() if t.isdigit()}
        except Exception:
            pass
        # A script run from a terminal (`& .\Build-EnfusionMap.ps1`) does not
        # show its name on any command line. Its sign: Workbench whose parent
        # is a PowerShell that is still running.
        try:
            pids |= set(workbench_script_parents(self.process_table()))
        except Exception:
            pass
        with self._lock:
            ours = {run.proc.pid for run in self.runs.values()
                    if run.proc is not None and not run.done}
        return sorted(pids - ours)

    def workbench_status(self) -> dict:
        return {"windows": self.is_windows, "powershell": bool(self.powershell),
                "running": bool(self.workbench_running()),
                "addons_root": self.addons_root,
                "build_script": os.path.isfile(self.build_script)}

    def status(self) -> dict:
        return {"engine_python": self.engine_python, "engine_ok": self.engine_ok,
                "engine_warning": self.engine_warning,
                "project_root": self.project_root, "profiles_dir": self.profiles_dir,
                "out_root": self.out_root, "addons_root": self.addons_root,
                "debug": self.debug, "max_upload_bytes": self.max_upload,
                "active_run_id": self.active_run_id if self.active_run() else None}

    # ---- uploads ----------------------------------------------------------
    def prune_uploads(self, max_age_days: float = 14.0) -> list[str]:
        """Delete upload folders (one per drop or per GUI session) and terrain
        preview leftovers whose newest file is older than `max_age_days`.
        Dropped files are copies, needed only by the page session that
        dropped them. Returns what was removed."""
        root = self.upload_dir
        if not os.path.isdir(root):
            return []
        cutoff = time.time() - max_age_days * 86400
        removed: list[str] = []

        def newest(path: str) -> float:
            t = os.path.getmtime(path)
            for dp, _dn, fns in os.walk(path):
                for fn in fns:
                    try:
                        t = max(t, os.path.getmtime(os.path.join(dp, fn)))
                    except OSError:
                        pass
            return t

        for name in os.listdir(root):
            p = os.path.join(root, name)
            try:
                if name == "_preview" and os.path.isdir(p):
                    for fn in os.listdir(p):
                        fp = os.path.join(p, fn)
                        if os.path.isfile(fp) and os.path.getmtime(fp) < cutoff:
                            os.remove(fp)
                            removed.append(fp)
                    continue
                if name == self.session or not os.path.isdir(p):
                    continue
                if newest(p) < cutoff:
                    shutil.rmtree(p)
                    removed.append(p)
            except OSError:
                continue
        return removed

    def upload_dest(self, raw_name: str, batch: str | None) -> str:
        """Where a dropped file goes. Keeps a relative subpath (a .gdb folder,
        shapefile sidecars) but never escapes upload_dir. With a batch id the
        page sends per drop, files go to <uploads>/<batch>/; without one, to
        this server session's folder, moving to a numbered subfolder rather
        than overwrite a file of the same name."""
        raw = unquote(raw_name or "upload.tif").replace("\\", "/")
        parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p) for p in raw.split("/")
                 if p and p not in (".", "..")]
        parts = [p for p in parts if p.strip(" .")]
        rel = os.path.join(*parts) if parts else "upload.tif"
        if batch:
            if not BATCH_RE.match(batch):
                raise BadRequest("Bad upload batch id.")
            return os.path.join(self.upload_dir, batch, rel)
        base = os.path.join(self.upload_dir, self.session)
        with self._upload_lock:
            dest = os.path.join(base, rel)
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(base, str(n), rel)
                n += 1
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            open(dest, "wb").close()          # claim the name
        return dest

    # ---- starting runs ----------------------------------------------------
    def _new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def start_process(self, kind: str, label: str, cmd: list[str], *,
                      out_dir: str | None = None, profile_name: str = "",
                      exclusive: bool = True, encoding: str = "utf-8",
                      job: dict | None = None, run_id: str | None = None) -> Run:
        """Register a run and spawn `cmd` (an argv list, never a shell string),
        streaming its output into the run's lines and log file."""
        run_id = run_id or self._new_id()
        log_path = os.path.join(self.log_dir, f"{run_id}.log")
        with self._lock:
            if exclusive:
                act = self.runs.get(self.active_run_id) if self.active_run_id else None
                if act is not None and not act.done:
                    raise Busy(act.id)
            run = Run(run_id, out_dir, profile_name, kind=kind, label=label,
                      log_path=log_path, cmd=cmd)
            run.app = self
            self.runs[run_id] = run
            if exclusive:
                self.active_run_id = run_id
        try:
            if job is not None:
                jp = os.path.join(self.log_dir, f"{run_id}.job.json")
                with open(jp, "w", encoding="utf-8") as f:
                    json.dump(job, f)
            run.append(f"$ {label}")
            run.append("$ " + subprocess.list2cmdline(cmd))
            argv = self.argv_filter(list(cmd)) if self.argv_filter else list(cmd)
        except BaseException as e:
            # Registered but never started: finish it and free the lock, or
            # every later build would get 409 until the GUI restarts.
            run.append(f"!! could not start: {type(e).__name__}: {e}")
            run.finish(1)
            with self._lock:
                if self.active_run_id == run.id:
                    self.active_run_id = None
            raise

        def read_lines(stream) -> None:
            try:
                for line in stream:
                    run.append(line.rstrip("\r\n"))
            except (OSError, ValueError):
                pass

        def pump() -> None:
            rc: int | None = None
            try:
                if run.cancelled:
                    raise RuntimeError("stopped before it started")
                # Own process group (POSIX) so cancel() can signal the whole
                # tree, including any child downloads the pipeline spawns.
                popen_kwargs = {"start_new_session": True} if os.name == "posix" else {}
                proc = subprocess.Popen(
                    argv, cwd=self.project_root, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                    encoding=encoding, errors="replace", bufsize=1, env=self._env(),
                    **popen_kwargs)
                with run._lock:
                    run.proc = proc
                    stop_now = run.cancelled
                if stop_now:
                    run.cancel()       # Stop was pressed while the process started
                reader = threading.Thread(target=read_lines, args=(proc.stdout,),
                                          daemon=True)
                reader.start()
                rc = proc.wait()
                # A helper the script started (Workbench) may still hold the
                # output pipe; do not wait for it forever.
                reader.join(timeout=10)
                if reader.is_alive():
                    run.append("(the process ended; a program it started is still "
                               "running and holds its output)")
            except Exception as e:
                run.append(f"!! launcher error: {type(e).__name__}: {e}")
                rc = 1
            try:
                self._after(run)
            except Exception as e:  # pragma: no cover - defensive
                run.append(f"!! could not read the results: {type(e).__name__}: {e}")
            run.finish(rc)
            with self._lock:
                if self.active_run_id == run.id:
                    self.active_run_id = None

        threading.Thread(target=pump, daemon=True).start()
        return run

    def _after(self, run: Run) -> None:
        """Attach the run's report: report.json (only if this run wrote it),
        or doctor's JSON output."""
        if run.kind == "doctor":
            lines = run.snapshot(0)
            start = next((i for i, ln in enumerate(lines) if ln.startswith("{")), None)
            if start is not None:
                try:
                    run.report = json.loads("\n".join(lines[start:]))
                except json.JSONDecodeError as e:
                    run.append(f"!! could not read the doctor report: {e}")
            return
        if not run.out_dir:
            return
        rpt = os.path.join(run.out_dir, "report.json")
        if not os.path.exists(rpt):
            return
        try:
            if os.path.getmtime(rpt) < run.started - 2:
                return                         # an older build's report
            with open(rpt, encoding="utf-8") as f:
                run.report = json.load(f)
        except Exception as e:
            run.append(f"!! could not read report.json: {type(e).__name__}: {e}")

    def _engine_cmd(self, *args: str) -> list[str]:
        return [self.engine_python, "-u", "-m", "biome_brain.cli", *args]

    # small-map build (/api/run) -------------------------------------------
    def validate_run_job(self, job: dict) -> None:
        if not isinstance(job, dict):
            raise BadRequest("Bad request.")
        if job.get("origin") == "fetch":
            f = job.get("fetch") or {}
            lat, lon = _finite(f.get("lat")), _finite(f.get("lon"))
            if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
                raise BadRequest("Click the map to choose a centre first.")
            size, cell = _finite(f.get("size_m")), _finite(f.get("cell_m"))
            if not size or size <= 0 or not cell or cell <= 0:
                raise BadRequest("Map size and cell size must be positive numbers.")
            r = f.get("roads") or {}
            if r.get("source") == "tiger":
                _year_field(r.get("tiger_year"), "TIGER year")
        else:
            prof = job.get("profile_path")
            if not prof or not os.path.isfile(prof):
                raise BadRequest("Profile not found. Pick a profile first.")
            w = job.get("window")
            if w:
                vals = [_finite(x) for x in (w if isinstance(w, list) else [])]
                if len(vals) != 4 or any(v is None for v in vals) \
                        or vals[2] <= vals[0] or vals[3] <= vals[1]:
                    raise BadRequest("The map area is not valid. Pick it again on the map.")
            c = job.get("cell_m")
            if c not in (None, ""):
                cf = _finite(c)
                if cf is None or cf <= 0 or cf > 1000:
                    raise BadRequest("Cell size must be a number of metres above 0.")
            r = ((job.get("sources") or {}).get("roads") or {})
            if r.get("source") == "tiger":
                _year_field(r.get("tiger_year"), "TIGER year")
            for key in ("topo", "bathy"):
                for p in job.get(key) or []:
                    if p and not os.path.isfile(p):
                        raise BadRequest(f"A dropped tile is missing: {os.path.basename(p)}. "
                                         "Drop it again.")
        if job.get("imagery"):
            _year_field(job.get("imagery_year"), "Satellite year")
            sm = job.get("imagery_satmap")
            if sm and not os.path.isfile(str(sm).strip().strip('"')):
                raise BadRequest(f"Satellite map image not found: {sm}")

    def start_run(self, job: dict) -> Run:
        self.validate_run_job(job)
        run_id = self._new_id()
        if job.get("origin") == "fetch":
            prof_name = profile_name_of(os.path.join(self.profiles_dir, "worldwide.yaml"))
            label = "Build map (fetch): {:.4f}, {:.4f}".format(
                float(job["fetch"]["lat"]), float(job["fetch"]["lon"]))
        else:
            # The engine names its folder after the profile's `profile:` key,
            # not the file name.
            prof_name = profile_name_of(job["profile_path"])
            label = f"Build map: {prof_name}"
        out_dir = os.path.join(self.out_root, prof_name)
        job = dict(job)
        job["out_root"] = self.out_root
        job["project_root"] = self.project_root
        job["profiles_dir"] = self.profiles_dir
        job.setdefault("debug", self.debug)
        job.setdefault("seabed", True)
        os.makedirs(self.log_dir, exist_ok=True)
        job_path = os.path.join(self.log_dir, f"{run_id}.job.json")
        cmd = [self.engine_python, "-u", "-m", "biome_brain.webgui.jobs", "run", job_path]
        return self.start_process("run", label, cmd, out_dir=out_dir,
                                  profile_name=prof_name, job=job, run_id=run_id)

    # /api/task ------------------------------------------------------------
    def start_task(self, req: dict) -> Run:
        if not isinstance(req, dict):
            raise BadRequest("Bad request.")
        kind = req.get("kind")
        if kind == "run_full":
            prof = self.check_profile(req.get("profile_path"))
            name = profile_name_of(prof)
            args = ["run-full", prof, "--out", self.out_root]
            osm = req.get("osm_source")
            if osm not in (None, ""):
                if osm not in ("overpass", "file", "geofabrik"):
                    raise BadRequest("OSM source must be overpass, file or geofabrik.")
                args += ["--osm-source", osm]
            if _flag(req, "no_osm"):
                args.append("--no-osm")
            lim = _int_field(req, "limit_tiles", "Tile limit", 1, 100000)
            if lim:
                args += ["--limit-tiles", str(lim)]
            bundle = _flag(req, "bundle")
            if bundle:
                args.append("--bundle")
            self.check_idle()
            out = os.path.join(self.out_root, name if bundle else f"{name}_full")
            return self.start_process("run_full", f"Full map tiles: {name}",
                                      self._engine_cmd(*args), out_dir=out,
                                      profile_name=name)
        if kind == "bundle_full":
            prof = self.check_profile(req.get("profile_path"))
            name = profile_name_of(prof)
            args = ["bundle-full", prof, "--out", self.out_root]
            for key, flag in (("no_objects", "--no-objects"), ("no_features", "--no-features"),
                              ("no_roads", "--no-roads"), ("no_seabed", "--no-seabed"),
                              ("no_osm", "--no-osm")):
                if _flag(req, key):
                    args.append(flag)
            src = req.get("objects_source")
            if src not in (None, ""):
                if src not in ("auto", "overture", "osm"):
                    raise BadRequest("Objects source must be auto, overture or osm.")
                args += ["--objects-source", src]
            osm = req.get("osm_source")
            if osm not in (None, ""):
                if osm not in ("overpass", "file", "geofabrik"):
                    raise BadRequest("OSM source must be overpass, file or geofabrik.")
                args += ["--osm-source", osm]
            self.check_idle()
            return self.start_process("bundle_full", f"Bundle: {name}",
                                      self._engine_cmd(*args),
                                      out_dir=os.path.join(self.out_root, name),
                                      profile_name=name)
        if kind == "enfusion_write":
            bp = self.bundle_path(req.get("bundle"))
            self.check_idle()
            return self.start_process("enfusion_write",
                                      f"Rewrite import sheet and forest outlines: "
                                      f"{req['bundle']}",
                                      self._engine_cmd("enfusion", bp, "--write"),
                                      out_dir=bp)
        if kind == "trees":
            bp = self.bundle_path(req.get("bundle"))
            args = ["trees", bp]
            y = _year_field(req.get("year"), "Satellite year")
            if y:
                args += ["--year", str(y)]
            self.check_idle()
            return self.start_process("trees", f"Re-place trees: {req['bundle']}",
                                      self._engine_cmd(*args), out_dir=bp)
        if kind == "doctor":
            prof = self.check_profile(req.get("profile_path"))
            name = profile_name_of(prof)
            return self.start_process("doctor", f"Check profile: {name}",
                                      self._engine_cmd("doctor", prof, "--out",
                                                       self.out_root, "--json"),
                                      profile_name=name, exclusive=False)
        if kind == "workbench_build":
            return self._start_workbench(req)
        raise BadRequest(f"Unknown task \"{kind}\".")

    def workbench_cmd(self, req: dict) -> tuple[list[str], str, str]:
        """Validate a workbench_build request; returns (argv, addon dir, label)."""
        if not self.is_windows:
            raise BadRequest("The Workbench build runs on Windows only.")
        if not self.powershell:
            raise BadRequest("PowerShell was not found, so the Workbench build cannot run.")
        bp = self.bundle_path(req.get("bundle"))
        addon_dir = self.check_addon_name(req.get("addon"))
        world = req.get("world")
        if not isinstance(world, str) or not WORLD_RE.match(world):
            raise BadRequest("World name: use 1-64 letters, digits or _ (no spaces).")
        title = req.get("title")
        if title not in (None, ""):
            if not isinstance(title, str) or len(title) > 80 or '"' in title \
                    or title.startswith("-") or any(ord(c) < 32 for c in title):
                raise BadRequest("Title: up to 80 characters, no quotes, "
                                 "not starting with '-'.")
        tile = _int_field(req, "tile_size", "Tile size", 256, 8192, allow_zero=True)
        update, resume = _flag(req, "update"), _flag(req, "resume")
        if update and resume:
            raise BadRequest("Tick \"Update\" or \"Resume\", not both. Resume finishes "
                             "a build that stopped (an Update one too).")
        if not update and not resume:
            st = self.world_state(addon_dir, world)
            if st["has_import"]:
                raise BadRequest(f"World \"{world}\" in addon \"{req['addon']}\" already "
                                 "holds a Biome Brain import. Tick \"Update\" to replace "
                                 "it (your own entities stay), or \"Resume\" to finish "
                                 "a build that stopped.")
        if not os.path.isfile(self.build_script):
            raise BadRequest("Build-EnfusionMap.ps1 is missing from enfusion/tools.")
        cmd = [self.powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
               "Bypass", "-File", self.build_script, "-Bundle", bp,
               "-AddonDir", addon_dir, "-World", world]
        if title:
            cmd += ["-Title", title]
        if tile:
            cmd += ["-TileSize", str(tile)]
        if update:
            cmd.append("-Update")
        if resume:
            cmd.append("-Resume")
        for key, flag in (("no_roads", "-NoRoads"), ("no_objects", "-NoObjects"),
                          ("no_vegetation", "-NoVegetation"),
                          ("no_auto_approve", "-NoAutoApprove")):
            if _flag(req, key):
                cmd.append(flag)
        verb = "Update" if update else ("Resume" if resume else "Build")
        label = f"Workbench {verb.lower()}: {req['bundle']} -> {req['addon']} / {world}"
        return cmd, addon_dir, label

    def _start_workbench(self, req: dict) -> Run:
        cmd, addon_dir, label = self.workbench_cmd(req)
        self.check_idle()
        if self.foreign_builds():
            raise Busy(None, "Another Workbench build is running outside this window "
                             "(Workbench was started by a PowerShell window that is "
                             "still open, or by an earlier GUI). Wait for it to "
                             "finish, or stop it first.")
        os.makedirs(self.addons_root, exist_ok=True)
        # PowerShell 5.1 writes its console output in the OEM code page.
        enc = "oem" if os.name == "nt" else "utf-8"
        return self.start_process("workbench_build", label, cmd, out_dir=addon_dir,
                                  encoding=enc)

    # ---- open a folder ------------------------------------------------------
    def _inside(self, path: str, root: str) -> bool:
        p, r = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
        try:
            return os.path.commonpath([p, r]) == r
        except ValueError:
            return False

    def open_target(self, req: dict) -> str:
        """Open a folder in Explorer: {what: out|addons|bundle|addon, name}, or
        {path} for a folder inside the output folder or the addons folder.
        Only folders are opened, never files."""
        req = req or {}
        what = req.get("what")
        if what is None and req.get("path") is not None:
            raw = req.get("path")
            if not isinstance(raw, str) or not raw.strip():
                raise BadRequest("Nothing to open.")
            path = os.path.realpath(raw)
            roots = (self.out_root, self.addons_root)
            if not any(self._inside(path, r) for r in roots):
                raise BadRequest("Only folders inside the output folder or the addons "
                                 "folder can be opened. The folder is: " + raw)
            is_root = any(os.path.normcase(path) == os.path.normcase(os.path.realpath(r))
                          for r in roots)
            if not is_root and not os.path.isdir(path):
                raise BadRequest("That folder does not exist yet: " + raw)
        elif what == "out":
            path = self.out_root
        elif what == "addons":
            path = self.addons_root
        elif what == "bundle":
            path = self.bundle_path(req.get("name"))
        elif what == "addon":
            path = self.check_addon_name(req.get("name"))
            if not os.path.isdir(path):
                raise BadRequest(f"No addon folder called \"{req.get('name')}\" yet.")
        else:
            raise BadRequest("Nothing to open.")
        if not self.is_windows or self.open_folder is None:
            raise BadRequest("Opening folders works on Windows only. The folder is: " + path)
        os.makedirs(path, exist_ok=True)
        self.open_folder(path)
        return path


# -------------------------------------------------------------------------
# HTTP handler
# -------------------------------------------------------------------------
def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "biome-brain-gui"

        def log_message(self, *a):  # quiet
            pass

        # -- helpers --
        def _send(self, code: int, body: bytes, ctype: str,
                  extra: dict | None = None) -> None:
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _read_body(self, limit: int = 16 * 1024 * 1024) -> bytes:
            n = int(self.headers.get("Content-Length", 0) or 0)
            if n > limit:
                raise BadRequest("Request too large.")
            self._body_read = True
            return self.rfile.read(n) if n else b""

        def _drain(self, limit: int = 16 * 1024 * 1024) -> None:
            """Before an error answer: read a small unread body, so the
            connection closes cleanly; a large one closes the connection."""
            if getattr(self, "_body_read", True):
                return
            self._body_read = True
            try:
                n = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                n = -1
            if 0 < n <= limit:
                try:
                    self.rfile.read(n)
                except OSError:
                    self.close_connection = True
            elif n != 0:
                self.close_connection = True

        def _host_name(self, value: str) -> str | None:
            try:
                return (urlparse("http://" + value).hostname or "").lower() or None
            except ValueError:
                return None

        def _check_origin(self, post: bool) -> None:
            """Refuse a request from another site: the Host must be this
            machine (stops DNS rebinding), and a POST that says where it
            comes from must come from this page."""
            host = (self.headers.get("Host") or "").strip()
            if self._host_name(host) not in app.allowed_hosts:
                raise HttpError(403, "Open the GUI at http://127.0.0.1 (this "
                                     "computer only).")
            origin = self.headers.get("Origin")
            if post and origin is not None:
                o = urlparse(origin.strip())
                if o.scheme != "http" or o.netloc.lower() != host.lower()                         or self._host_name(o.netloc) not in app.allowed_hosts:
                    raise HttpError(403, "Requests from other web sites are refused.")

        def _req_json(self) -> dict:
            # Only application/json: a plain-text form post from another site
            # (sent without a CORS preflight) is refused.
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                raise HttpError(415, "The request must be JSON (Content-Type: "
                                     "application/json).")
            try:
                d = json.loads(self._read_body() or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise BadRequest("bad json") from None
            if not isinstance(d, dict):
                raise BadRequest("bad json")
            return d

        def _query(self) -> dict:
            return parse_qs(urlparse(self.path).query)

        def _guard(self, fn):
            try:
                return fn()
            except BadRequest as e:
                self._drain()
                return self._json({"error": str(e)}, 400)
            except HttpError as e:
                self._drain()
                return self._json({"error": str(e)}, e.code)
            except Busy as e:
                self._drain()
                return self._json({"error": str(e), "active_run_id": e.active_run_id}, 409)
            except Exception as e:  # pragma: no cover - defensive
                self._drain()
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        # -- GET --
        def do_GET(self):
            self._body_read = False

            def go():
                self._check_origin(post=False)
                return self._get()
            return self._guard(go)

        def _get(self):
            path = urlparse(self.path).path
            q = self._query()
            if path in ("/", "/index.html"):
                return self._file(os.path.join(STATIC, "index.html"),
                                  "text/html; charset=utf-8")
            if path in ("/icon.png", "/favicon.ico"):
                return self._file(os.path.join(STATIC, "icon.png"), "image/png")
            if path == "/api/profiles":
                return self._json({"profiles": app.list_profiles()})
            if path == "/api/catalog":
                return self._json(app.catalog())
            if path == "/api/profile":
                pth = (q.get("path") or [""])[0]
                if not pth or not os.path.exists(pth):
                    return self._json({"error": "profile not found"}, 400)
                return self._json(app.profile_info(pth))
            if path == "/api/status":
                return self._json(app.status())
            if path == "/api/workbench":
                return self._json(app.workbench_status())
            if path == "/api/bundles":
                return self._json({"bundles": app.list_bundles()})
            if path.startswith("/api/bundles/"):
                name, _, tail = path[len("/api/bundles/"):].partition("/")
                bp = app.bundle_path(unquote(name))
                if tail in ("preview.png", "satellite.png"):
                    rid = (q.get("run") or [""])[0]
                    run = app.runs.get(rid) if rid else None
                    if rid and not run:
                        return self._json({"error": "no such run"}, 404)
                    fn = "satellite_map.png" if tail == "satellite.png" else "preview.png"
                    return self._img(os.path.join(bp, fn), run)
                return self._send(404, b"not found", "text/plain")
            if path == "/api/addons":
                return self._json(app.list_addons())
            if path == "/api/runs":
                with app._lock:
                    runs = sorted(app.runs.values(), key=lambda r: r.started, reverse=True)
                act = app.active_run()
                return self._json({"active_run_id": act.id if act else None,
                                   "runs": [r.info() for r in runs]})
            if path.startswith("/api/runs/"):
                rest = path[len("/api/runs/"):]
                rid, _, tail = rest.partition("/")
                run = app.runs.get(rid)
                if not run:
                    return self._json({"error": "no such run"}, 404)
                if tail == "stream":
                    try:
                        since = max(0, int((q.get("since") or ["0"])[0]))
                    except ValueError:
                        since = 0
                    return self._stream(run, since)
                if tail == "report":
                    return self._json({"done": run.done, "rc": run.rc,
                                       "cancelled": run.cancelled,
                                       "kind": run.kind, "started": run.started,
                                       "out_dir": run.out_dir,
                                       "report": run.report})
                if tail == "log":
                    body = "\n".join(run.snapshot(0)).encode("utf-8")
                    return self._send(200, body, "text/plain; charset=utf-8", {
                        "Content-Disposition":
                            f'attachment; filename="biome-brain-{run.kind}-{run.id}.log"'})
                if tail in ("preview.png", "satellite.png"):
                    if not run.out_dir:
                        return self._send(404, b"no image", "text/plain")
                    fn = "satellite_map.png" if tail == "satellite.png" else "preview.png"
                    return self._img(os.path.join(run.out_dir, fn), run)
            return self._send(404, b"not found", "text/plain")

        def _file(self, fp: str, ctype: str):
            if not os.path.exists(fp):
                return self._send(404, b"missing", "text/plain")
            with open(fp, "rb") as f:
                self._send(200, f.read(), ctype)

        def _img(self, fp: str, run: Run | None = None):
            """An image from a build. With a run, one older than the run's
            start is an earlier build's leftover: 404."""
            if not os.path.exists(fp):
                return self._send(404, b"no image", "text/plain")
            if run is not None and os.path.getmtime(fp) < run.started - 2:
                return self._send(404, b"image is older than this run", "text/plain")
            with open(fp, "rb") as f:
                self._send(200, f.read(), "image/png", {"Cache-Control": "no-store"})

        def _stream(self, run: Run, since: int = 0):
            # Server-Sent Events: push log lines from `since` on, then a final
            # done event. `i` is each line's index, so a page that lost the
            # connection reconnects with ?since=<last i + 1>.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            sent = since
            last_ping = time.time()
            try:
                while True:
                    done = run.done            # read before the snapshot
                    new = run.snapshot(sent)
                    for k, ln in enumerate(new):
                        payload = json.dumps({"line": ln, "i": sent + k})
                        self.wfile.write(f"event: log\ndata: {payload}\n\n".encode())
                    sent += len(new)
                    if new:
                        self.wfile.flush()
                    if done:
                        fin = json.dumps({"rc": run.rc, "ended": run.ended,
                                          "cancelled": run.cancelled,
                                          "report": bool(run.report),
                                          "lines": sent})
                        self.wfile.write(f"event: done\ndata: {fin}\n\n".encode())
                        self.wfile.flush()
                        return
                    if time.time() - last_ping > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.time()
                    time.sleep(0.25)
            except OSError:
                return

        # -- POST --
        def do_POST(self):
            self._body_read = False

            def go():
                self._check_origin(post=True)
                return self._post()
            return self._guard(go)

        def _post(self):
            path = urlparse(self.path).path
            if path == "/api/upload":
                return self._upload()
            if path == "/api/dempreview":
                return self._dempreview()
            if path == "/api/run":
                run = app.start_run(self._req_json())
                return self._json({"run_id": run.id, "out_dir": run.out_dir,
                                   "kind": run.kind, "label": run.label,
                                   "started": run.started})
            if path == "/api/task":
                run = app.start_task(self._req_json())
                return self._json({"run_id": run.id, "kind": run.kind,
                                   "label": run.label, "started": run.started})
            if path == "/api/open":
                return self._json({"opened": app.open_target(self._req_json())})
            if path.startswith("/api/runs/") and path.endswith("/cancel"):
                rid = path[len("/api/runs/"):-len("/cancel")]
                self._req_json()                 # JSON only, like every POST
                run = app.runs.get(rid)
                if not run:
                    return self._json({"error": "no such run"}, 404)
                return self._json({"cancelled": run.cancel()})
            return self._send(404, b"not found", "text/plain")

        def _dempreview(self):
            req = self._req_json()
            prof = req.get("profile_path")
            if not prof or not os.path.exists(prof):
                return self._json({"error": "profile not found"}, 400)
            app.check_idle()
            return self._json(app.dem_preview(prof, req.get("topo") or []))

        def _upload(self):
            # X-Filename may carry a relative subpath (e.g. "veg.gdb/a.gdbtable"
            # from a folder drop, or a shapefile's sidecars). Streamed to disk
            # in chunks, never held whole in memory.
            try:
                n = int(self.headers.get("Content-Length", "") or -1)
            except ValueError:
                n = -1
            if n < 0:
                self.close_connection = True
                return self._json({"error": "Upload needs a size (Content-Length)."}, 411)
            if n > app.max_upload:
                self._drain()                    # small: read; large: close
                return self._json({"error": "File too big ({:.1f} GB). The limit is "
                                   "{:.0f} GB.".format(n / 1024 ** 3,
                                                       app.max_upload / 1024 ** 3)}, 413)
            fname = self.headers.get("X-Filename")
            if not fname:
                # The page always names the file; the custom header also makes
                # a browser ask first (CORS preflight) before another site's
                # page could send one.
                self._drain()
                return self._json({"error": "Upload needs a file name (X-Filename)."}, 400)
            dest = app.upload_dest(fname, self.headers.get("X-Upload-Batch"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            self._body_read = True               # streamed below, never drained
            left = n
            try:
                with open(dest, "wb") as f:
                    while left > 0:
                        buf = self.rfile.read(min(UPLOAD_CHUNK, left))
                        if not buf:
                            break
                        f.write(buf)
                        left -= len(buf)
            except OSError as e:
                left = -1
                err = f"Could not save the file: {e}"
            else:
                err = "The upload was cut off. Drop the file again."
            if left != 0:
                try:
                    os.remove(dest)
                except OSError:
                    pass
                self.close_connection = True
                return self._json({"error": err}, 400)
            return self._json({"path": dest, "bytes": n,
                               "name": os.path.basename(dest)})

    return Handler


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        try:
            s = socket.socket()
            s.bind(("127.0.0.1", port))
            p = s.getsockname()[1]
            s.close()
            return p
        except OSError:
            continue
    return preferred


def serve(project_root: str | None = None, profiles_dir: str | None = None,
          out_root: str = "out", host: str = "127.0.0.1", port: int = 8713,
          open_browser: bool = True, addons_root: str | None = None,
          debug: bool | None = None) -> int:
    """Start the GUI server (blocking). Returns an exit code.

    `debug` (default on, as before; BIOME_GUI_DEBUG=0 turns it off) is passed
    to the small-map build's pipeline."""
    project_root = os.path.abspath(project_root or default_project_root())
    profiles_dir = os.path.abspath(profiles_dir
                                   or os.path.join(project_root, "profiles"))
    out_root = os.path.join(project_root, out_root) if not os.path.isabs(out_root) else out_root
    upload_dir = os.path.join(project_root, "data", "gui_uploads")
    addons_root = os.path.abspath(os.path.expanduser(addons_root or default_addons_root()))
    if debug is None:
        debug = os.environ.get("BIOME_GUI_DEBUG", "1").strip().lower() not in (
            "0", "false", "no", "off")

    engine_python, verified = resolve_engine_python(project_root)
    warning = "" if verified else (
        f"The engine Python ({engine_python}) cannot load rasterio/geopandas, so "
        "builds will fail. Install Biome Brain into the project's .venv "
        "(see README) and start the GUI again.")
    app = App(project_root, profiles_dir, out_root, upload_dir,
              engine_python=engine_python, addons_root=addons_root,
              engine_ok=verified, engine_warning=warning, debug=debug)
    app.allowed_hosts.add(host.lower())
    try:
        gone = app.prune_uploads()
    except Exception as e:  # pragma: no cover - never block start-up
        gone = []
        print(f"  (could not clean old uploads: {e})")
    if gone:
        print(f"  removed {len(gone)} upload folder(s)/file(s) older than 14 days "
              f"from {upload_dir}:")
        for p in gone[:20]:
            print(f"    {p}")
    port = _free_port(port)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{host}:{port}/"
    print(f"Biome Brain GUI  ->  {url}")
    print(f"  project : {project_root}")
    print(f"  profiles: {profiles_dir}")
    print(f"  output  : {out_root}")
    print(f"  addons  : {addons_root}")
    print(f"  engine  : {engine_python}"
          + ("" if verified else "  (WARNING: cannot import rasterio/geopandas; "
             "runs will fail. Activate the project venv)"))
    print("  (Ctrl-C to stop)")
    if open_browser:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        httpd.server_close()
    return 0
