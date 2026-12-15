"""Consent for big downloads.

A build must never start a big download by itself: over LIMIT_BYTES (20 MB) in
one run, it stops and says which file, from where, how big and where to, and
how to allow it. Consent is given with `--allow-downloads` (cli.py), by the
yes in the web page (webgui/jobs.py), or with `allow()` from Python.

The environment variable BIOME_BRAIN_NO_DOWNLOADS=1 always refuses, also with
the flag: then no file is downloaded at all, whatever its size. It is for
tests and for agents that must not download. Small queries of a map window
(Overpass, the index of a photo archive, a few MB of a photo) still run.

Every place that fetches data asks here first, with ask() (a known or
estimated size) or ask_file() (one file, its size read from the server). Data
that is already on this PC is never asked about: callers look in their cache
before they ask.

DownloadRefused is a SystemExit, not an Exception: the engine carries on
without a source that fails (`except Exception`), and a map quietly built
without its roads is not what "no" means.
"""

from __future__ import annotations

import os
import sys
import threading
import urllib.error

LIMIT_BYTES = 20_000_000          # in all, per run, before consent is needed
ENV = "BIOME_BRAIN_NO_DOWNLOADS"
EXIT_CODE = 77                    # "not allowed" (75 is "another build is running")
IN_THE_PAGE = "To allow it, start it again and say yes when the page asks."
TITLE = "Stopped: this needs a big download, and that was not allowed."

_lock = threading.Lock()
_allowed = False
_used = 0                         # bytes taken without consent in this run
_how = "Allow it in Python with biome_brain.downloads.allow()."


class DownloadRefused(SystemExit):
    """The build stops here; `text` is what the person was told."""

    def __init__(self, text: str):
        super().__init__(EXIT_CODE)
        self.text = text

    def __str__(self) -> str:
        return self.text


def begin(allowed: bool = False, how: str | None = None) -> None:
    """Start of a run: consent given or not, and how to give it (one line)."""
    global _allowed, _used, _how
    with _lock:
        _allowed, _used = bool(allowed), 0
        if how:
            _how = how


def allow(on: bool = True) -> None:
    global _allowed
    _allowed = bool(on)


def never() -> bool:
    """True when the environment refuses every download."""
    return os.environ.get(ENV, "").strip().lower() not in ("", "0", "false", "no")


def allowed() -> bool:
    return _allowed and not never()


def size_text(n: int | None, about: bool = False) -> str:
    if n is None:
        return "not known"
    mb = n / 1e6
    t = f"{mb / 1000:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB" if mb >= 1 else "under 1 MB"
    return ("about " if about and mb >= 1 else "") + t


def _refuse(what, source, target, nbytes, about):
    lines = [TITLE,
             f"  File : {what}",
             f"  From : {source}",
             f"  Size : {size_text(nbytes, about)}"
             + (f" (and {size_text(_used)} already fetched in this run)"
                if _used >= 1e6 else ""),
             f"  To   : {os.path.abspath(target) if target else 'not kept: read into the map'}"]
    if never():
        lines.append(f"{ENV} is set: nothing is downloaded, also not with a yes. "
                     "Remove that variable first.")
    lines.append(_how)
    text = "\n".join(lines)
    try:
        if sys.stderr is not None:
            print(text, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass
    raise DownloadRefused(text)


def ask(what: str, source: str, target: str | None, nbytes: int | None, *,
        window: bool = False, about: bool = False, count: bool = True) -> None:
    """Return when the download may start, else raise DownloadRefused.
    `nbytes` None: not known, which counts as big. `window`: not a file but the
    part of a remote raster under the map; the environment variable refuses
    that only over the limit. `about`: nbytes is an estimate. `count` False: a
    look ahead, the parts ask again one by one."""
    global _used
    with _lock:
        if not allowed():
            if nbytes is None or _used + nbytes > LIMIT_BYTES or (never() and not window):
                _refuse(what, source, target, nbytes, about)
            _used += int(nbytes) if count else 0
            return
    if nbytes is None or nbytes > LIMIT_BYTES:
        print(f"  download: {what}, {size_text(nbytes, about)} (allowed)", flush=True)


def ask_file(what: str, url: str, target: str) -> None:
    """ask() for one file: its size comes from the server. A server that cannot
    be reached raises OSError, as the download itself would have."""
    if allowed():
        return
    from .fetch import head
    status, n = head(url)
    if status == 0 and not never():
        raise urllib.error.URLError(f"cannot reach {url}")
    if status in (404, 410) and not never():
        return                            # nothing there: the caller's request says so
    ask(what, url, target, n)


def duckdb_missing(con, names) -> list[str]:
    have = {r[0] for r in con.execute(
        "SELECT extension_name FROM duckdb_extensions() WHERE installed").fetchall()}
    return [n for n in names if n not in have]


def ask_duckdb(con, names) -> None:
    """Before DuckDB's INSTALL: its extensions are files it downloads once."""
    need = duckdb_missing(con, names)
    if need:
        ask("DuckDB extension " + " and ".join(need) + " (reads the Overture map)",
            "http://extensions.duckdb.org",
            os.path.join(os.path.expanduser("~"), ".duckdb", "extensions"),
            sum(DUCKDB_BYTES.get(n, 20_000_000) for n in need), about=True)


DUCKDB_BYTES = {"spatial": 19_900_000, "httpfs": 10_300_000}     # v1.5.6, Windows, packed
