"""One Biome Brain build at a time on this PC (per user account).

Every command that writes (run, run-full, bundle-full, enfusion --write, trees,
fetch, build-dem, lidar-canopy, the GUI's small-map job, and the Workbench
build scripts through enfusion/tools/RunLock.ps1) takes the same lock at its
entry point. Library functions (run_pipeline, run_full, ...) take no lock.

On disk (the protocol the PowerShell side shares)
-------------------------------------------------
State folder: $BIOME_BRAIN_STATE_DIR, else ~/BiomeBrain/state. A value that
is not a full path is taken from the home folder, never from the folder a
command happens to run in: one PC, one lock.

  build.lock          never deleted, never written (it may stay empty). An OS
                      lock on byte 0 means "a build is running". Windows: a
                      byte-range lock (msvcrt.locking / FileStream.Lock(0,1)),
                      file opened read-write, shared read-write. POSIX:
                      flock(LOCK_EX). The OS drops the lock when the holder
                      dies, so it can never go stale.
  build.json          the holder's record ("sidecar"), for display and Stop
                      only. Written right after the lock is won, deleted just
                      before it is released.
  runs/<run_id>.json  the same record plus "ended" (int), "rc" (int or null)
                      and "cancelled" (bool). The newest 50 are kept.
  logs/<run_id>.log   the run's output, written by the holder. Newest 30 kept.
  gui.lock, gui.json  the same lock for the GUI server:
                      {v, url, pid, pid_token, started, out_root, project_root}.

Record fields: v (1), run_id (12 hex), kind, label, started_by
("command_line" | "gui"), host ("python" | "powershell"), dedicated (bool:
the pid lives only as long as the run), pid, pid_token (the process start
time as a string; Windows: creation FILETIME), started (int epoch seconds),
cmd (list of strings), cwd, log_path, log_format ("plain" | "transcript"),
out_dir, profile, bundle, addon, world ("" when unknown).

JSON is UTF-8 without a BOM, ASCII-escaped by Python, read as utf-8-sig.
Writes go to <name>.<pid>.tmp and are then moved over the file (10 tries,
50 ms apart, on a sharing error); reads retry the same way.

Reading the state (status, the GUI, the busy message)
-----------------------------------------------------
  * Lock free: nothing is running, whatever build.json says. A build.json
    left behind is a holder that died: whoever sees it writes its
    runs/<id>.json with rc null (close_dead).
  * Lock held: build.json names the run, unless it is missing, its
    runs/<id>.json already exists, or its pid is gone. Then a new build is
    just starting; ask again.

Environment a GUI gives the builds it starts: BIOME_BRAIN_RUN_ID (the run id
to use), BIOME_BRAIN_ORIGIN=gui, BIOME_BRAIN_LABEL (the label to show). The
child takes the lock and writes its own log like any other run.

A second start exits with BUSY_RC (75) and the busy message on stderr.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid

STATE_ENV = "BIOME_BRAIN_STATE_DIR"
RUN_ID_ENV = "BIOME_BRAIN_RUN_ID"
ORIGIN_ENV = "BIOME_BRAIN_ORIGIN"
LABEL_ENV = "BIOME_BRAIN_LABEL"
BUSY_RC = 75
KEEP_RUNS = 50
KEEP_LOGS = 30
RUN_ID_RE = re.compile(r"^[0-9a-f]{12}$")
GUI_URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost):\d{1,5}/$")
TEXT_FIELDS = ("out_dir", "profile", "bundle", "addon", "world")

_io_lock = threading.Lock()
_held: dict | None = None        # {"fd": int, "rec": dict} while this process holds the build lock
_gui_fd: int | None = None


# -------------------------------------------------------------------------
# The state folder and its files
# -------------------------------------------------------------------------
def state_dir() -> str:
    d = os.environ.get(STATE_ENV, "").strip()
    if d:
        # Not a full path: from the home folder, so every command (and the
        # GUI and the builds it starts) means the same folder whatever folder
        # it runs in. RunLock.ps1 does the same.
        return os.path.abspath(os.path.join(os.path.expanduser("~"), os.path.expanduser(d)))
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # A test must never take (or wait on) the real lock of this PC.
        raise RuntimeError(f"tests must set {STATE_ENV} (see tests/conftest.py)")
    return os.path.join(os.path.expanduser("~"), "BiomeBrain", "state")


def _p(*parts: str) -> str:
    return os.path.join(state_dir(), *parts)


def log_dir() -> str:
    return _p("logs")


def _ensure_dirs() -> None:
    for sub in ("runs", "logs"):
        os.makedirs(_p(sub), exist_ok=True)


def read_json(path: str) -> dict | None:
    """A record file, or None when it is missing or not a JSON object. A file
    another program has open for a moment (a move in progress) is retried."""
    for _ in range(10):
        try:
            with open(path, encoding="utf-8-sig") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else None
        except FileNotFoundError:
            return None
        except ValueError:
            return None
        except OSError:
            time.sleep(0.05)
    return None


def _move_new(tmp: str, path: str) -> None:
    """Move tmp to path only if nothing is there (FileExistsError if there
    is): one step for the OS, so two writers cannot both win."""
    if os.name == "nt":
        os.rename(tmp, path)           # Windows never renames over a file
    else:
        try:
            os.link(tmp, path)         # nor does a hard link, anywhere
        except FileExistsError:
            raise
        except OSError:                # a file system without hard links
            with open(tmp, "rb") as src, open(path, "xb") as dst:
                dst.write(src.read())
        os.remove(tmp)


def write_json(path: str, obj: dict, replace: bool = True) -> bool:
    """Write a record: beside the file first, then moved over it, so a reader
    never sees half of one. replace=False: only if there is no such file yet
    (False when there is one; it is left alone)."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with _io_lock:
        with open(tmp, "w", encoding="ascii", newline="\n") as f:
            f.write(json.dumps(obj, ensure_ascii=True, indent=1))
        err: OSError | None = None
        for _ in range(10):
            try:
                if replace:
                    os.replace(tmp, path)
                else:
                    _move_new(tmp, path)
                return True
            except FileExistsError as e:
                if not replace:        # somebody's record is there: it stays
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    return False
                err = e
                time.sleep(0.05)
            except OSError as e:
                err = e
                time.sleep(0.05)
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise err if err else OSError(f"could not write {path}")


def _remove(path: str) -> None:
    for _ in range(10):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.05)


# -------------------------------------------------------------------------
# The OS lock
# -------------------------------------------------------------------------
def _open_lock(name: str) -> int:
    path = _p(name + ".lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    err: OSError | None = None
    for _ in range(10):
        try:
            return os.open(path, flags, 0o600)
        except OSError as e:           # a scanner has it open for a moment
            err = e
            time.sleep(0.05)
    raise err if err else OSError(f"could not open {path}")


def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    end = time.monotonic() + 1.0       # a prober may hold a shared lock for an instant
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def probe(name: str = "build") -> bool:
    """True if the lock is held (by any process, this one included). Takes
    nothing a starter could trip over: Windows only reads byte 0, which fails
    while it is locked; POSIX takes a shared lock for an instant."""
    path = _p(name + ".lock")
    if os.name == "nt":
        for _ in range(10):
            try:
                f = open(path, "rb")
            except FileNotFoundError:
                return False
            except OSError:            # a scanner has it open for a moment
                time.sleep(0.05)
                continue
            try:
                f.read(1)
                return False
            except OSError:            # lock violation: byte 0 is locked
                return True
            finally:
                f.close()
        return False
    import fcntl
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


# -------------------------------------------------------------------------
# Process identity (pid plus start time), used by Stop and by readers
# -------------------------------------------------------------------------
def _win_api():
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return ctypes, wintypes, k32


def _win_handle_token(k32, ctypes, wintypes, h) -> str | None:
    """Creation time of the process behind an open handle, or None once it
    has ended."""
    code = wintypes.DWORD()
    if k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:   # STILL_ACTIVE
        return None
    c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
    if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                               ctypes.byref(kt), ctypes.byref(ut)):
        return ""
    return str((c.dwHighDateTime << 32) | c.dwLowDateTime)


def pid_token(pid: int | None = None) -> str | None:
    """The start time of a process as a string: with the pid it names one
    process for good (a reused pid has another start time). None: there is no
    such process. "": it exists but its start time cannot be read."""
    pid = os.getpid() if pid is None else int(pid)
    if pid <= 0:
        return None
    if os.name == "nt":
        ctypes, wintypes, k32 = _win_api()
        h = k32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None if ctypes.get_last_error() == 87 else ""   # 87: no such pid
        try:
            return _win_handle_token(k32, ctypes, wintypes, h)
        finally:
            k32.CloseHandle(h)
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read().decode("ascii", "replace")
        return stat.rsplit(")", 1)[1].split()[19]    # field 22: start time in ticks
    except FileNotFoundError:
        if os.path.isdir("/proc/self"):
            return None
    except (OSError, IndexError):
        return ""
    try:                                             # macOS and other BSDs
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                           text=True, timeout=10, env={**os.environ, "LC_ALL": "C"})
        return " ".join(r.stdout.split()) or None
    except Exception:
        return ""


def pid_alive(pid, token) -> bool | None:
    """True: that very process is still running. False: it is gone (or the
    pid now belongs to another process). None: cannot tell."""
    try:
        pid = int(pid)
    except (TypeError, ValueError, OverflowError):     # text, null, 1e999
        return None
    if not 0 < pid < 2 ** 32:
        return None
    try:
        now = pid_token(pid)
    except Exception:
        return None
    if now is None:
        return False
    if not now or not token:
        return None
    return str(token) == now


def kill_process(pid: int, token: str) -> bool:
    """End one process, only if it still is the one that started at `token`.
    Its exit code is 1, so a script that started it sees a failure and does
    not carry on. True if it was told to end."""
    pid = int(pid)
    if not token or pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        ctypes, wintypes, k32 = _win_api()
        h = k32.OpenProcess(0x1001, False, pid)      # TERMINATE | QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            # Checked and ended through the same handle: the pid cannot be
            # reused in between.
            if _win_handle_token(k32, ctypes, wintypes, h) != str(token):
                return False
            return bool(k32.TerminateProcess(h, 1))
        finally:
            k32.CloseHandle(h)
    import signal
    if pid_token(pid) != str(token):
        return False
    try:
        os.kill(pid, signal.SIGTERM)       # the pid only, never its group (the person's shell)
    except OSError:
        return False

    def _hard() -> None:
        end = time.time() + 5
        while time.time() < end:
            if pid_token(pid) != str(token):
                return
            time.sleep(0.1)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    threading.Thread(target=_hard, daemon=True).start()
    return True


# -------------------------------------------------------------------------
# Records
# -------------------------------------------------------------------------
def read_sidecar() -> dict | None:
    """build.json as it is on disk (it may belong to a holder that died)."""
    rec = read_json(_p("build.json"))
    if rec and isinstance(rec.get("run_id"), str) and RUN_ID_RE.match(rec["run_id"]):
        return rec
    return None


def read_end(run_id: str) -> dict | None:
    if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
        return None
    return read_json(_p("runs", run_id + ".json"))


def write_end(rec: dict, rc: int | None, cancelled: bool = False) -> bool:
    """Write a run's end record, unless it has one. A record that only says
    "ended, not known how" (rc null) gives way to one that knows, and is
    itself only ever written where there is no record: it cannot land on top
    of "stopped" written a moment before (whoever sees a killed build's free
    lock writes it, while Stop writes how it really ended)."""
    rid = rec.get("run_id")
    if not isinstance(rid, str) or not RUN_ID_RE.match(rid):
        return False
    cur = read_end(rid)
    if cur is not None:
        knows = cur.get("rc") is not None or cur.get("cancelled")
        if knows or (rc is None and not cancelled):
            return False
    out = {k: v for k, v in rec.items() if k not in ("ended", "rc", "cancelled")}
    out.update(ended=int(time.time()), rc=rc, cancelled=bool(cancelled))
    unknown = rc is None and not cancelled
    try:
        os.makedirs(_p("runs"), exist_ok=True)
        return write_json(_p("runs", rid + ".json"), out, replace=not unknown)
    except OSError:
        return False


def close_dead() -> dict | None:
    """If the lock is free but a build.json was left behind, its holder died
    (a normal end deletes build.json first): write its end record with rc
    null, so History shows it. Returns that record."""
    rec = read_sidecar()               # read first, then probe: see the module notes
    if rec is None or probe():
        return None
    if read_end(rec["run_id"]) is not None:
        return None
    return rec if write_end(rec, None) else None


def current() -> tuple[bool, dict | None]:
    """(busy, record). busy with no record: a build is just starting."""
    if not probe():
        try:
            close_dead()
        except OSError:
            pass
        return False, None
    rec = read_sidecar()
    if rec is None or read_end(rec["run_id"]) is not None:
        return True, None
    if pid_alive(rec.get("pid"), rec.get("pid_token")) is False:
        return True, None
    return True, rec


def list_ended(known=()) -> list[dict]:
    """End records, newest first, skipping the run ids in `known`."""
    try:
        names = os.listdir(_p("runs"))
    except OSError:
        return []
    out = []
    for fn in names:
        rid = fn[:-5]
        if not fn.endswith(".json") or not RUN_ID_RE.match(rid) or rid in known:
            continue
        rec = read_json(_p("runs", fn))
        if rec and rec.get("run_id") == rid:
            try:                       # "ended" is whole seconds: the file time breaks ties
                mt = os.path.getmtime(_p("runs", fn))
            except OSError:
                mt = 0.0
            out.append((_num(rec.get("ended")), mt, rid, rec))
    out.sort(key=lambda t: t[:3], reverse=True)
    return [t[3] for t in out]


def _num(v) -> float:
    """A number from a record; 0 for anything else (text, null, infinity)."""
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return f if f == f and abs(f) != float("inf") else 0.0


def _clock(ts: float, fmt: str) -> str:
    """A time of day for people; "?" for a time no clock can show."""
    try:
        return time.strftime(fmt, time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return "?"


def _prune() -> None:
    """Keep the newest end records and logs. A file that is open somewhere
    (the GUI is reading it) is left for next time."""
    for sub, ext, keep in (("", "\0", 0), ("runs", ".json", KEEP_RUNS),
                           ("logs", ".log", KEEP_LOGS)):
        items = []
        try:
            for fn in os.listdir(_p(sub)):
                fp = _p(sub, fn)
                if fn.endswith(".tmp"):
                    if time.time() - os.path.getmtime(fp) > 3600:
                        os.remove(fp)
                elif fn.endswith(ext):
                    items.append((os.path.getmtime(fp), fp))
        except OSError:
            continue
        items.sort(reverse=True)
        for _t, fp in items[keep:]:
            try:
                os.remove(fp)
            except OSError:
                pass


def _new_record(kind: str, label: str, cmd: list[str] | None, fields: dict) -> dict:
    rid = os.environ.get(RUN_ID_ENV, "").strip()
    by_gui = bool(RUN_ID_RE.match(rid)) and os.environ.get(ORIGIN_ENV) == "gui" \
        and read_end(rid) is None      # an id that already ended is not ours to reuse
    if not by_gui:
        rid = uuid.uuid4().hex[:12]
    rec = {
        "v": 1, "run_id": rid, "kind": kind,
        "label": (os.environ.get(LABEL_ENV) if by_gui else "") or label,
        "started_by": "gui" if by_gui else "command_line",
        "host": "python", "dedicated": True,
        "pid": os.getpid(), "pid_token": pid_token() or "",
        "started": int(time.time()),
        "cmd": [str(c) for c in (cmd if cmd is not None else ["biome-brain", *sys.argv[1:]])],
        "cwd": os.getcwd(),
        "log_path": _p("logs", rid + ".log"), "log_format": "plain",
    }
    for k in TEXT_FIELDS:
        rec[k] = str(fields.get(k) or "")
    return rec


# -------------------------------------------------------------------------
# Taking and giving back the build lock
# -------------------------------------------------------------------------
def acquire(kind: str, label: str, cmd: list[str] | None = None, **fields) -> dict | None:
    """Take the build lock. Returns this run's record, or None when another
    build holds the lock."""
    global _held
    if _held is not None:
        raise RuntimeError("this process already holds the Biome Brain build lock")
    _ensure_dirs()
    fd = _open_lock("build")
    if not _try_lock(fd):
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    try:
        old = read_sidecar()
        rec = _new_record(kind, label, cmd, fields)
        # Our record goes in first, so nobody reads the dead holder's as ours.
        write_json(_p("build.json"), rec)
    except BaseException:
        _unlock(fd)
        raise
    _held = {"fd": fd, "rec": rec}
    try:
        if old is not None and old["run_id"] != rec["run_id"]:
            write_end(old, None)       # the last holder died without a word
        _prune()
    except OSError:
        pass
    return rec


def note(**fields) -> None:
    """The holder learned more about its run (the profile is loaded): put it
    in its record."""
    if _held is None:
        return
    rec = _held["rec"]
    for k in TEXT_FIELDS:
        if fields.get(k):
            rec[k] = str(fields[k])
    try:
        write_json(_p("build.json"), rec)
    except OSError:
        pass


def release(rc: int | None, cancelled: bool = False) -> None:
    global _held
    held, _held = _held, None
    if held is None:
        return
    try:
        write_end(held["rec"], rc, cancelled)
        _remove(_p("build.json"))      # before the unlock: a free lock with a
    finally:                           # build.json always means "died"
        _unlock(held["fd"])


def holding() -> dict | None:
    return _held["rec"] if _held else None


# -------------------------------------------------------------------------
# The GUI server's own lock (one GUI per PC)
# -------------------------------------------------------------------------
def acquire_gui() -> bool:
    global _gui_fd
    if _gui_fd is not None:
        return True
    _ensure_dirs()
    fd = _open_lock("gui")
    if not _try_lock(fd):
        try:
            os.close(fd)
        except OSError:
            pass
        return False
    _gui_fd = fd
    _remove(_p("gui.json"))            # a dead GUI's record
    return True


def write_gui(url: str, out_root: str = "", project_root: str = "") -> None:
    write_json(_p("gui.json"), {"v": 1, "url": url, "pid": os.getpid(),
                                "pid_token": pid_token() or "", "started": int(time.time()),
                                "out_root": out_root, "project_root": project_root})


def release_gui() -> None:
    global _gui_fd
    fd, _gui_fd = _gui_fd, None
    if fd is None:
        return
    _remove(_p("gui.json"))
    _unlock(fd)


def read_gui() -> dict | None:
    """The running GUI's record, or None when no GUI is up. Its url is only
    ever this PC's own address (anything else is dropped)."""
    if not probe("gui"):
        return None
    rec = None
    for _ in range(20):                # it may still be starting: up to 1 s
        rec = read_json(_p("gui.json"))
        if rec is not None:
            break
        time.sleep(0.05)
    rec = dict(rec or {})
    url = rec.get("url")
    rec["url"] = url if isinstance(url, str) and GUI_URL_RE.match(url) else ""
    return rec


# -------------------------------------------------------------------------
# Words for people
# -------------------------------------------------------------------------
def _dur(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d} min"


def _run_lines(rec: dict | None, gui: dict | None, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    if rec is None:
        lines = ["  What:    a build that is just starting"]
    else:
        started = _num(rec.get("started"))
        where = "from the GUI" if rec.get("started_by") == "gui" else "from the command line"
        lines = [f"  What:    {rec.get('label') or rec.get('kind') or 'a build'}",
                 f"  Started: {_clock(started, '%H:%M')} "
                 f"({_dur(now - started)} ago), {where}"]
        if rec.get("log_path"):
            lines.append(f"  Log:     {rec['log_path']}")
    url = (gui or {}).get("url")
    lines.append(f"  Watch:   {url}" if url else "  Watch:   run 'biome-brain gui'")
    return lines


def busy_message(rec: dict | None, gui: dict | None, now: float | None = None) -> str:
    return "\n".join(["Biome Brain is already running a build on this PC.",
                      *_run_lines(rec, gui, now),
                      "Only one build can run at a time. Wait for it to finish, "
                      "then try again."])


def emit(text: str, stream=None) -> None:
    """print() that cannot fail on a console that lacks a character (cp1252):
    those are written as backslash escapes."""
    stream = stream if stream is not None else sys.stdout
    if stream is None:
        return
    try:
        print(text, file=stream)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        print(text.encode(enc, "backslashreplace").decode(enc), file=stream)
    except (OSError, ValueError):
        pass


def refuse(stream=None) -> int:
    """Print the busy message and return the busy exit code. The lock is
    held, so the answer is always 75: a record that cannot be read or shown
    only costs the details."""
    rec = gui = None
    try:
        _busy, rec = current()
        gui = read_gui()
        text = busy_message(rec, gui)
    except Exception:
        try:
            text = busy_message(None, gui)
        except Exception:
            text = busy_message(None, None)
    emit(text, stream if stream is not None else sys.stderr)
    return BUSY_RC


def status() -> dict:
    try:
        busy, rec = current()
    except Exception:                  # a record nobody can make sense of
        busy, rec = probe(), None
    run = None
    if rec is not None:
        run = dict(rec)
        run["elapsed_s"] = max(0, int(time.time() - _num(rec.get("started"))))
    gui = read_gui()
    ended = list_ended()
    last = None
    if ended:
        e = ended[0]
        last = {k: e.get(k) for k in ("run_id", "label", "rc", "cancelled", "ended", "log_path")}
    return {"busy": busy, "run": run,
            "gui": {"url": gui["url"], "pid": gui.get("pid")} if gui and gui["url"] else None,
            "last": last, "state_dir": state_dir()}


def format_status(st: dict) -> str:
    gui = st.get("gui")
    if st.get("busy"):
        return "\n".join(["Biome Brain is running a build.", *_run_lines(st.get("run"), gui)])
    lines = ["Nothing is running."]
    last = st.get("last")
    if last:
        how = "stopped" if last.get("cancelled") else (
            "done" if last.get("rc") == 0 else (
                "ended, not known how" if last.get("rc") is None
                else f"failed (exit {last.get('rc')})"))
        when = _clock(_num(last.get("ended")), "%Y-%m-%d %H:%M")
        lines.append(f"  Last:    {last.get('label') or 'a build'}: {how}, {when}")
    if gui:
        lines.append(f"  GUI:     {gui['url']}")
    return "\n".join(lines)


# -------------------------------------------------------------------------
# The log: everything the run prints also goes to logs/<run_id>.log
# -------------------------------------------------------------------------
class _Tee:
    """Stands in for sys.stdout / sys.stderr during a locked run. The terminal
    gets every write as before; the log file gets it too, as UTF-8."""

    def __init__(self, real, log, lock: threading.Lock, keep_going: bool = False):
        self._real = real
        self._log = log
        self._lock = lock
        # The real stream broke (its reader went away). A build the GUI
        # started goes on without it (the GUI server may have been closed;
        # the log has it all). A build in a terminal ends there, as it always
        # did: `biome-brain run ... | head` must not run on unseen for hours,
        # holding the PC's one build.
        self._keep_going = keep_going
        self.dead = False

    def write(self, s) -> int:
        if not isinstance(s, str):
            s = str(s)
        real = self._real
        if real is not None and not self.dead:
            try:
                real.write(s)
            except UnicodeEncodeError:
                enc = getattr(real, "encoding", None) or "ascii"
                try:
                    real.write(s.encode(enc, "backslashreplace").decode(enc))
                except (OSError, ValueError, UnicodeError):
                    pass
            except (OSError, ValueError):
                self.dead = True
                if not self._keep_going:
                    # the log keeps the line, and the reason starts a new one
                    self._to_log(s if s.endswith("\n") else s + "\n")
                    raise
        self._to_log(s)
        return len(s)

    def _to_log(self, s: str) -> None:
        with self._lock:
            try:
                self._log.write(s)
            except (OSError, ValueError):
                pass

    def flush(self) -> None:
        real = self._real
        if real is not None and not self.dead:
            try:
                real.flush()
            except (OSError, ValueError):
                self.dead = True
                if not self._keep_going:
                    raise
        with self._lock:
            try:
                self._log.flush()
            except (OSError, ValueError):
                pass

    def writelines(self, lines) -> None:
        for ln in lines:
            self.write(ln)

    def isatty(self) -> bool:
        try:
            return bool(self._real is not None and self._real.isatty())
        except (OSError, ValueError):
            return False

    def fileno(self) -> int:
        if self._real is None:
            raise OSError("no terminal stream")
        return self._real.fileno()

    @property
    def encoding(self):
        return getattr(self._real, "encoding", None) or "utf-8"

    @property
    def errors(self):
        return getattr(self._real, "errors", None) or "strict"

    def __getattr__(self, name):
        return getattr(self._real, name)


def _install_tee(rec: dict):
    try:
        log = open(rec["log_path"], "w", encoding="utf-8", errors="replace",
                   buffering=1, newline="\n")
    except OSError:
        return None
    log.write(f"$ {rec['label']}\n$ {subprocess.list2cmdline(rec['cmd'])}\n")
    old = (sys.stdout, sys.stderr)
    for s in old:
        try:
            if s is not None:
                s.flush()
        except (OSError, ValueError):
            pass
    lock = threading.Lock()
    keep = rec.get("started_by") == "gui"
    sys.stdout, sys.stderr = _Tee(old[0], log, lock, keep), _Tee(old[1], log, lock, keep)
    return old, log, (sys.stdout, sys.stderr)


def _remove_tee(state) -> None:
    if state is None:
        return
    old, log, tees = state
    for t in tees:
        try:
            t.flush()
        except (OSError, ValueError):  # its reader went away: marked dead
            pass
    # A stream whose reader went away stays wrapped, so Python's last flush
    # at exit does not turn a good run into a failed one.
    if sys.stdout is tees[0] and not tees[0].dead:
        sys.stdout = old[0]
    if sys.stderr is tees[1] and not tees[1].dead:
        sys.stderr = old[1]
    try:
        log.close()
    except OSError:
        pass


def locked_run(kind: str, label: str, fn, *, cmd: list[str] | None = None, **fields) -> int:
    """Run fn() as the one build of this PC and return its exit code.

    Another build running: print who it is and return BUSY_RC (75) without
    calling fn. Called inside a locked run already: just call fn."""
    if _held is not None:
        rc = fn()
        return 0 if rc is None else int(rc)
    try:
        rec = acquire(kind, label, cmd, **fields)
    except OSError as e:
        emit(f"Biome Brain could not use its state folder: {e}\n"
             f"Set {STATE_ENV} to a folder you can write to, then try again.", sys.stderr)
        return 1
    if rec is None:
        return refuse()
    rc, cancelled = 1, False
    tee = _install_tee(rec)
    try:
        try:
            r = fn()
            rc = 0 if r is None else int(r)
        except SystemExit as e:        # argparse errors, sys.exit() in the engine
            if e.code is None or isinstance(e.code, int):
                rc = int(e.code or 0)
            else:
                emit(str(e.code), sys.stderr)
                rc = 1
        except KeyboardInterrupt:
            emit("Stopped (Ctrl+C).", sys.stderr)
            rc, cancelled = 130, True
        except Exception:
            text = traceback.format_exc()
            try:                       # in one piece: the log gets it whole
                if sys.stderr is not None:
                    sys.stderr.write(text)
            except (OSError, ValueError):
                pass                   # nobody reads stderr either
            rc = 1
    finally:
        try:
            _remove_tee(tee)
        finally:
            release(rc, cancelled)
    return rc
