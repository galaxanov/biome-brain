"""The choices the web GUI makes for the person, as plain functions.

Standard library only: the server asks them before a build starts (to say
what will happen) and jobs.py asks `in_pieces` again once the terrain is read,
so both follow one rule. Nothing here touches a file or starts anything.
"""

from __future__ import annotations

import math
import re
import unicodedata

# A map of up to this many height points on a side is made in one piece
# (`run`): 8.2 km at 1 m, 16.4 km at 2 m. `run` holds about 20 whole-map
# rasters at once, 60-100 bytes a point, so 8192 x 8192 needs 4-7 GB. Anything
# larger goes piece by piece (`run-full`, then `bundle-full`).
ONE_PIECE_MAX = 8192
# Over this size Workbench imports the map in squares of WB_TILE_M metres.
WB_TILED_OVER_M = 4000
WB_TILE_M = 1024
# Fetched 1 m lidar is only kept at 1 m (to save cliffs while going to a
# coarser cell) up to this many points a side: 1.7 GB for one copy.
FINE_FETCH_MAX = 20480

# The seasons of the grass (season.NAMES; tests/test_season.py holds the two equal).
SEASONS = ("satellite", "spring", "early-summer", "summer", "indian-summer")

# Windows will not make a folder with one of these names.
_RESERVED = {"con", "prn", "aux", "nul"} | {f"{d}{i}" for d in ("com", "lpt")
                                            for i in range(1, 10)}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,59}$")


def in_pieces(cols, rows=None) -> bool:
    """The small / tiled choice: True when the map has more than
    ONE_PIECE_MAX height points on its longer side."""
    return max(int(cols), int(rows if rows is not None else cols)) > ONE_PIECE_MAX


def points(size_m, cell_m) -> int | None:
    """Height points on a side, or None when the size is not known yet."""
    if not size_m or not cell_m or size_m <= 0 or cell_m <= 0:
        return None
    return int(round(size_m / cell_m))


def osm_source(pieces: bool) -> str:
    """Where "choose for me" takes roads, water and buildings from: live
    OpenStreetMap for a small map; for a big one the region's extract, because
    the live server throttles big areas."""
    return "geofabrik" if pieces else "overpass"


# -------------------------------------------------------------------------
# New build, resume or update
# -------------------------------------------------------------------------
def workbench_mode(*, has_import: bool, saved: str) -> str:
    """The Workbench choice.

    `saved`: how much of exactly this bundle, with these options, the world
    already holds: "none", "part" (that build stopped part way) or "all".
    `has_import`: the world's layers hold any Biome Brain import.

    A stopped build of the same bundle is finished ("resume"). A world with
    any other import has it taken out first ("update"): importing over it
    crashed Workbench. Everything else is a "new" build. A stopped build of
    other map files is never resumed: that would mix two maps.
    """
    if saved == "part":
        return "resume"
    return "update" if has_import else "new"


def tile_size(size_m) -> int:
    """Workbench tile size: 0 (one piece) up to 4 km, else 1024 m squares."""
    return WB_TILE_M if size_m and size_m > WB_TILED_OVER_M else 0


# -------------------------------------------------------------------------
# Rough times
# -------------------------------------------------------------------------
# Measured on this project's builds (2026-12): 2560 x 2560 points 2.5 min,
# 5120 x 5120 5.4 min, 10240 x 10240 in pieces 25 + 16 min. In Workbench
# 2.6 km 3 min, 5.1 km 9.5 min, 20.5 km 1 h 47 min.
def map_minutes(n: int, pieces: bool, downloads: bool) -> float:
    cells_m = n * n / 1e6
    t = 5 + 0.35 * cells_m if pieces else 1.5 + 0.17 * cells_m
    return t + (5 + 0.02 * cells_m if downloads else 0)


def workbench_minutes(size_m: float) -> float:
    return 2 + 0.27 * (size_m / 1000.0) ** 2


def about(minutes: float | None) -> str:
    """"about 10 min", "about 1.5 hours": rounded, since it is a rough guess."""
    if minutes is None:
        return ""
    if minutes < 12:
        return f"about {max(2, round(minutes))} min"
    if minutes < 55:
        return f"about {5 * round(minutes / 5)} min"
    halves = round(minutes / 30)
    h = halves / 2
    return "about 1 hour" if halves <= 2 else f"about {h:g} hours"


# -------------------------------------------------------------------------
# Names
# -------------------------------------------------------------------------
def slug(text) -> str:
    """Text as a map name: letters, digits, _ and - only."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9\-]+", "_", t).strip("_-")[:60].strip("_-")


def name_problem(name: str) -> str:
    """Why a map name cannot be used, or ""."""
    if not NAME_RE.match(name or ""):
        return "Map name: use letters, digits, _ and - only (up to 60, starting with " \
               "a letter or digit)."
    if name.lower().endswith("_full"):
        return "Map name: it cannot end in _full (Biome Brain uses that for big maps)."
    if name.lower() in _RESERVED:
        return f"Map name: Windows does not allow \"{name}\"."
    return ""


def world_name(name: str) -> str:
    """A map name as a world name (letters, digits and _ only)."""
    return re.sub(r"[^A-Za-z0-9_]+", "_", name or "").strip("_")[:64] or "world"


def place_name(lat: float, lon: float) -> str:
    """The name of a place nobody named: map_36_306N_121_901W."""
    ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
    return f"map_{abs(lat):.3f}{ns}_{abs(lon):.3f}{ew}".replace(".", "_")


def km(size_m) -> str:
    v = round(size_m / 1000.0, 1)
    return f"{v:g} km"


def says(size_m, pieces, files: dict | None, workbench: dict | None, time: str,
         download: str = "") -> str:
    """What "Build my map" will do, as the one line under the button.
    `files` and `workbench` as in buildplan._plan; `time` from `about`;
    `download` is a sentence of its own."""
    what = f"A {km(size_m)} map" if size_m else "Your map"
    world = f'your world "{workbench["world"]}"' if workbench else ""
    mode = workbench["mode"] if workbench else ""
    if files is None or files["reuse"]:
        if mode == "resume":
            text = f"The map files are ready. The stopped Workbench build of {world} is finished."
        elif mode == "update":
            text = f"The map files are ready. They replace the map in {world}."
        else:
            text = "The map files are ready and are opened in Workbench."
    elif files["test"]:
        text = f"A quick test: only the first tiles of {what[0].lower() + what[1:]} are built."
    else:
        how = {True: " is built in tiles", False: " is built in one go"}.get(pieces, " is built")
        then = (". It stops before Workbench." if not workbench
                else f", then replaces the map in {world}." if mode == "update"
                else ", then opened in Workbench." if workbench["new_project"]
                else f', then opened in Workbench, in your project "{workbench["addon"]}".')
        text = what + how + then
    if download:
        text += f" {download}"
    return f"{text} {time[0].upper() + time[1:]}." if time else text


def utm_to_latlon(crs: str, e: float, n: float) -> tuple[float, float] | None:
    """Latitude and longitude of a UTM point, to a few metres: enough to show a
    ready-made area on the map (the GUI runs without pyproj)."""
    m = re.fullmatch(r"\s*EPSG:(326|327|269)(\d\d)\s*", str(crs), re.I)
    if not m or not 1 <= int(m[2]) <= 60:
        return None
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f)
    ep, e1 = e2 / (1 - e2), (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    mu = (n - (1e7 if m[1] == "327" else 0)) / k0 / (
        a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    p = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
         + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
         + 151 * e1 ** 3 / 96 * math.sin(6 * mu))
    s, c, t = math.sin(p), math.cos(p), math.tan(p) ** 2
    cc, v = ep * c * c, a / math.sqrt(1 - e2 * s * s)
    r = a * (1 - e2) / (1 - e2 * s * s) ** 1.5
    d = (e - 500000.0) / (v * k0)
    lat = p - v * math.tan(p) / r * (
        d * d / 2 - (5 + 3 * t + 10 * cc - 4 * cc * cc - 9 * ep) * d ** 4 / 24)
    lon = (d - (1 + 2 * t + cc) * d ** 3 / 6) / c
    return round(math.degrees(lat), 5), round(int(m[2]) * 6 - 183 + math.degrees(lon), 5)
