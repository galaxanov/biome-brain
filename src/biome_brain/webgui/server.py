"""Local web GUI for Biome Brain — a stdlib-only control panel.

No new dependencies: a threaded `http.server` serves one Apple-styled page and a
small JSON/SSE API that drives the existing `biome-brain run` engine. It streams
the pipeline log live and shows the preview + biome breakdown when a run ends.

Design goal: "download one thing that does it all." The GUI must not need pip
installs beyond the engine itself, and must work offline (no CDN assets).

Launch with `biome-brain gui` (see cli.py). Bind is localhost only.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")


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
    none verifies, so the UI can surface the failure in the log instead of at
    launch.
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


class Run:
    """One pipeline invocation and its streamed output."""

    def __init__(self, run_id: str, out_dir: str, profile_name: str):
        self.id = run_id
        self.out_dir = out_dir
        self.profile_name = profile_name
        self.lines: list[str] = []
        self.done = False
        self.rc: int | None = None
        self.report: dict | None = None
        self.started = time.time()
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self._lock = threading.Lock()

    def append(self, line: str) -> None:
        with self._lock:
            self.lines.append(line)

    def snapshot(self, since: int) -> list[str]:
        with self._lock:
            return self.lines[since:]

    def cancel(self) -> bool:
        """Stop the running pipeline. Signals the process (its whole group on
        POSIX, so child downloads die too), escalating to a hard kill after a
        short grace period. Returns True if a live process was signalled."""
        import signal
        with self._lock:
            self.cancelled = True
            proc = self.proc
        if proc is None or proc.poll() is not None:
            return False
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


class App:
    """Holds project paths and the live run registry."""

    def __init__(self, project_root: str, profiles_dir: str, out_root: str,
                 upload_dir: str, engine_python: str | None = None):
        self.project_root = project_root
        self.profiles_dir = profiles_dir
        self.out_root = out_root
        self.upload_dir = upload_dir
        self.engine_python = engine_python or sys.executable
        self.runs: dict[str, Run] = {}

    # ---- profiles -------------------------------------------------------
    def list_profiles(self) -> list[dict]:
        out = []
        if os.path.isdir(self.profiles_dir):
            for fn in sorted(os.listdir(self.profiles_dir)):
                if fn.endswith((".yaml", ".yml")):
                    out.append({"name": fn.rsplit(".", 1)[0],
                                "path": os.path.join(self.profiles_dir, fn)})
        return out

    # ---- profile defaults (for the UI form) -----------------------------
    def profile_info(self, profile_path: str) -> dict:
        """Ask the engine interpreter for a profile's data-source defaults."""
        try:
            r = subprocess.run(
                [self.engine_python, "-m", "biome_brain.webgui.jobs", "info",
                 profile_path],
                cwd=self.project_root, capture_output=True, text=True, timeout=60,
                env={**os.environ, "PYTHONPATH": os.path.join(self.project_root, "src")})
            if r.returncode == 0 and r.stdout.strip():
                return json.loads(r.stdout.strip().splitlines()[-1])
            return {"error": (r.stderr or "info failed").strip()[:400]}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    # ---- DEM hillshade preview (AOI backdrop) ---------------------------
    def dem_preview(self, profile_path: str, topo: list[str]) -> dict:
        import base64
        rid = uuid.uuid4().hex[:10]
        os.makedirs(self.upload_dir, exist_ok=True)
        out_png = os.path.join(self.upload_dir, f"demprev_{rid}.png")
        job = {"profile_path": profile_path, "topo": topo or [],
               "out_root": self.out_root, "out_png": out_png}
        job_path = os.path.join(self.upload_dir, f"demprev_{rid}.json")
        with open(job_path, "w") as f:
            json.dump(job, f)
        try:
            src = os.path.join(self.project_root, "src")
            pp = os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH", "")) if p)
            r = subprocess.run(
                [self.engine_python, "-m", "biome_brain.webgui.jobs", "preview",
                 job_path], cwd=self.project_root, capture_output=True, text=True,
                timeout=180, env={**os.environ, "PYTHONPATH": pp})
            if r.returncode != 0 or not r.stdout.strip():
                return {"error": (r.stderr or "preview failed").strip()[:400]}
            info = json.loads(r.stdout.strip().splitlines()[-1])
            if info.get("error"):
                return info
            if os.path.exists(out_png):
                with open(out_png, "rb") as f:
                    info["png_b64"] = base64.b64encode(f.read()).decode()
            return info
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    # ---- runs -----------------------------------------------------------
    def start_run(self, job: dict) -> Run:
        run_id = uuid.uuid4().hex[:12]
        if job.get("origin") == "fetch":
            prof_name = "worldwide"
        else:
            prof_name = job.get("profile_name") or \
                os.path.basename(job["profile_path"]).rsplit(".", 1)[0]
        out_dir = os.path.join(self.out_root, prof_name)
        job["out_root"] = self.out_root
        job["project_root"] = self.project_root
        run = Run(run_id, out_dir, prof_name)
        self.runs[run_id] = run

        job_path = os.path.join(self.upload_dir, f"job_{run_id}.json")
        os.makedirs(self.upload_dir, exist_ok=True)
        with open(job_path, "w") as f:
            json.dump(job, f)
        cmd = [self.engine_python, "-u", "-m", "biome_brain.webgui.jobs", "run",
               job_path]
        run.append(f"$ build job {run_id}  (profile: {prof_name})")

        def pump() -> None:
            try:
                src = os.path.join(self.project_root, "src")
                pp = os.pathsep.join(
                    p for p in (src, os.environ.get("PYTHONPATH", "")) if p)
                # Own process group (POSIX) so cancel() can signal the whole
                # tree, including any child downloads the pipeline spawns.
                popen_kwargs = {"start_new_session": True} if os.name == "posix" else {}
                run.proc = subprocess.Popen(
                    cmd, cwd=self.project_root, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, bufsize=1,
                    env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONPATH": pp},
                    **popen_kwargs)
                assert run.proc.stdout is not None
                for line in run.proc.stdout:
                    run.append(line.rstrip("\n"))
                run.rc = run.proc.wait()
            except Exception as e:  # pragma: no cover - defensive
                run.append(f"!! launcher error: {type(e).__name__}: {e}")
                run.rc = 1
            # Attach the report summary if the run produced one.
            rpt = os.path.join(run.out_dir, "report.json")
            if os.path.exists(rpt):
                try:
                    with open(rpt) as f:
                        run.report = json.load(f)
                except Exception:
                    pass
            run.done = True

        threading.Thread(target=pump, daemon=True).start()
        return run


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
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _read_body(self) -> bytes:
            n = int(self.headers.get("Content-Length", 0))
            return self.rfile.read(n) if n else b""

        # -- GET --
        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                return self._file(os.path.join(STATIC, "index.html"),
                                  "text/html; charset=utf-8")
            if path in ("/icon.png", "/favicon.ico"):
                return self._file(os.path.join(STATIC, "icon.png"), "image/png")
            if path == "/api/profiles":
                return self._json({"profiles": app.list_profiles()})
            if path == "/api/profile":
                from urllib.parse import parse_qs
                q = parse_qs(urlparse(self.path).query)
                pth = (q.get("path") or [""])[0]
                if not pth or not os.path.exists(pth):
                    return self._json({"error": "profile not found"}, 400)
                return self._json(app.profile_info(pth))
            if path.startswith("/api/runs/"):
                rest = path[len("/api/runs/"):]
                rid, _, tail = rest.partition("/")
                run = app.runs.get(rid)
                if not run:
                    return self._json({"error": "no such run"}, 404)
                if tail == "stream":
                    return self._stream(run)
                if tail == "report":
                    return self._json({"done": run.done, "rc": run.rc,
                                       "cancelled": run.cancelled,
                                       "report": run.report})
                if tail == "preview.png":
                    return self._preview(run)
                if tail == "satellite.png":
                    return self._img(run, "satellite_map.png")
            return self._send(404, b"not found", "text/plain")

        def _file(self, fp: str, ctype: str):
            if not os.path.exists(fp):
                return self._send(404, b"missing", "text/plain")
            with open(fp, "rb") as f:
                self._send(200, f.read(), ctype)

        def _preview(self, run: Run):
            self._img(run, "preview.png")

        def _img(self, run: Run, name: str):
            fp = os.path.join(run.out_dir, name)
            if not os.path.exists(fp):
                return self._send(404, b"no image", "text/plain")
            with open(fp, "rb") as f:
                self._send(200, f.read(), "image/png",
                           {"Cache-Control": "no-store"})

        def _stream(self, run: Run):
            # Server-Sent Events: push new log lines, then a final done event.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            sent = 0
            try:
                while True:
                    new = run.snapshot(sent)
                    for ln in new:
                        payload = json.dumps({"line": ln})
                        self.wfile.write(f"event: log\ndata: {payload}\n\n".encode())
                    sent += len(new)
                    if new:
                        self.wfile.flush()
                    if run.done:
                        fin = json.dumps({"rc": run.rc,
                                          "cancelled": run.cancelled,
                                          "report": bool(run.report)})
                        self.wfile.write(f"event: done\ndata: {fin}\n\n".encode())
                        self.wfile.flush()
                        return
                    time.sleep(0.25)
            except (BrokenPipeError, ConnectionResetError):
                return

        # -- POST --
        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/api/upload":
                return self._upload()
            if path == "/api/dempreview":
                return self._dempreview()
            if path == "/api/run":
                return self._run()
            if path.startswith("/api/runs/") and path.endswith("/cancel"):
                rid = path[len("/api/runs/"):-len("/cancel")]
                run = app.runs.get(rid)
                if not run:
                    return self._json({"error": "no such run"}, 404)
                return self._json({"cancelled": run.cancel()})
            return self._send(404, b"not found", "text/plain")

        def _dempreview(self):
            try:
                req = json.loads(self._read_body() or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            prof = req.get("profile_path")
            if not prof or not os.path.exists(prof):
                return self._json({"error": "profile not found"}, 400)
            return self._json(app.dem_preview(prof, req.get("topo") or []))

        def _upload(self):
            # X-Filename may carry a relative subpath (e.g. "veg.gdb/a.gdbtable"
            # from a folder drop, or a shapefile's sidecars). Keep the subpath so
            # multi-file formats reconstruct, but never let it escape upload_dir.
            raw = self.headers.get("X-Filename", "upload.tif").replace("\\", "/")
            parts = [p for p in raw.split("/")
                     if p and p not in (".", "..")]
            rel = os.path.join(*parts) if parts else "upload.tif"
            data = self._read_body()
            dest = os.path.join(app.upload_dir, rel)
            os.makedirs(os.path.dirname(dest) or app.upload_dir, exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            return self._json({"path": dest, "bytes": len(data)})

        def _run(self):
            try:
                req = json.loads(self._read_body() or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            if req.get("origin") != "fetch":
                prof = req.get("profile_path")
                if not prof or not os.path.exists(prof):
                    return self._json({"error": "profile not found"}, 400)
            run = app.start_run(req)
            return self._json({"run_id": run.id, "out_dir": run.out_dir})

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
          open_browser: bool = True) -> int:
    """Start the GUI server (blocking). Returns an exit code."""
    project_root = os.path.abspath(project_root or os.getcwd())
    profiles_dir = os.path.abspath(profiles_dir
                                   or os.path.join(project_root, "profiles"))
    out_root = os.path.join(project_root, out_root) if not os.path.isabs(out_root) else out_root
    upload_dir = os.path.join(project_root, "data", "gui_uploads")

    engine_python, verified = resolve_engine_python(project_root)
    app = App(project_root, profiles_dir, out_root, upload_dir,
              engine_python=engine_python)
    port = _free_port(port)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{host}:{port}/"
    print(f"Biome Brain GUI  ->  {url}")
    print(f"  project : {project_root}")
    print(f"  profiles: {profiles_dir}")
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
