"""Objects placed by hand at named sites, kept across every rebuild.

A site file is a CSV in the repo, ``placements/<profile name>/<site>.csv``
(the profile key ``output.objects.placements`` names another folder, or
``false`` turns it off). One row per object:

    prefab,easting,northing,height,yaw,scale,note
    "{F08D8E78433D713A}Prefabs/Structures/Houses/Shed/Shed_01/Shed_01.et",598641.8,4018477.6,ground,30,1,white shed

  * prefab: the game's resource name, ``{GUID}path.et``. A name Biome Brain
    does not know (stockmodels.py) is placed all the same, and reported.
  * easting, northing: where the model's pivot stands (the entity position in
    the World Editor), in metres of the profile's CRS (EPSG:26910 for Point
    Sur), not in local map metres: the same file then serves the 5 km test
    window and the 20 km map, whose south-west corners differ.
  * height (optional): empty or ``ground`` = on the ground; ``ground+0.5``,
    ``ground-0.3`` or a bare number = that many metres above (below) it.
  * yaw (optional, 0): compass bearing in degrees, clockwise from north. At
    yaw 0 the model's +Z points north and its +X east. A PLACEHOLDER_<KEY>
    prefab is mapped by the plugin from prefab_mapping.json, and that key's
    yaw_offset is added there, as for every placeholder row.
  * scale (optional, 1).
  * note (optional): free text, for people.
A line that starts with ``#`` is a comment; the header row is required and
its columns may come in any order.

The object step (objects.place_bundle_objects: the last object step of a
build and all of ``biome-brain objects <bundle>``) copies the folder into the
bundle (``objects/handplaced_sites.json``; a bundle away from the repo keeps
its copy)
and writes ``objects/handplaced.csv`` in the standard row format: clipped to
the map square, Y on the shipped heightmap (as the terrain holds it) plus the
offset; a row with an offset carries it as a 9th number, which the plugin
reads (it never derives the offset from Y, which the road generator may have
flattened under the row), at
most HANDPLACED_MAX rows per map (``_settings.handplaced_max`` in
prefab_mapping.json or ``output.objects.handplaced_max``). The footprints go
to ``objects/handplaced.geojson``.

Generated objects make room: a mapped building outline a hand-placed building
covers gets no generated building, generated models, fence and wall pieces,
poles and site objects on a hand-placed footprint are left out, and bushes,
rocks and lone trees are taken off it (prune_bundle_rows).
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re

from . import prefab_sizes, stockmodels, wirefence, woodrail

CSV = "handplaced.csv"                 # objects/: the rows the plugin imports
GEOJSON = "handplaced.geojson"         # objects/: the footprints
SITES_FILE = "handplaced_sites.json"   # objects/: the site files used and their folder
REPO_DIR = "placements"                # <repo>/placements/<profile name>/

HANDPLACED_MAX = 3000                  # rows per map
COLUMNS = ("prefab", "easting", "northing", "height", "yaw", "scale", "note")
REQUIRED = ("prefab", "easting", "northing")
OFFSET_MAX_M = 100.0                   # a larger height offset is a mistake
SCALE_MIN, SCALE_MAX = 0.1, 10.0
SAME_M = 0.1                           # two rows of one prefab this close: a doubled row
# A mapped outline this much of whose own area a hand-placed building covers
# gets no generated building (a smaller overlap: its model is fitted again,
# objects.building_instances `obstacles`).
COVER_SHARE = 0.3
CLEAR_M = 1.0                          # generated pieces, poles, sites, bushes, rocks keep this far off
OVERLAP_M2 = 0.25                      # a fence piece may share this much with a footprint grown by CLEAR_M
BUILDING_OVERLAP_M2 = 1.0              # a generated building model this much with a footprint
TREE_CLEAR_M = 3.0                     # lone trees keep this far off (their crown)
DOOR_SPACE_M = (3.0, 3.0)              # free ground before a door: how far out, how wide
DOOR_CROWN_M = 1.5                     # ... and so much more for trunks: no crown hangs into it
PROP_RADIUS_M = 1.0                    # the ground of a prop Biome Brain has no size for
STRUCTURE_RADIUS_M = 3.0               # ... and of an unknown structure
RESOURCE_RE = re.compile(r"^\{[0-9A-Fa-f]{16}\}\S.*\.et$")
_HEIGHT_RE = re.compile(r"^(?:ground)?\s*([+-]?\s*\d+(?:\.\d*)?|[+-]?\s*\.\d+)?$", re.I)


# ---------------------------------------------------------------------------
# What a prefab is
# ---------------------------------------------------------------------------
def _known() -> dict:
    """resource -> what Biome Brain knows of it: ("building", row) |
    ("site", key) | ("piece", length) | ("other", None)."""
    out = {r: ("other", None) for r in stockmodels.all_resources()}
    for r in stockmodels.BUILDING_MODELS:
        out[r] = ("building", stockmodels.BUILDING_MODELS[r])
    for key, r in stockmodels.SITES.items():
        out[r] = ("site", key)
    for r, ln in (stockmodels.FENCE_PIECES + stockmodels.ROADSIDE_FENCE_PIECES
                  + stockmodels.WALL_PIECES + stockmodels.GUARDRAIL_PIECES):
        out[r] = ("piece", ln)
    for name, ln, rise, _look in wirefence.PIECES:
        out[wirefence.resource(name)] = ("piece", wirefence.ahead(ln, rise))
    out[wirefence.resource(wirefence.BRACE)] = ("piece", wirefence.BRACE_M)
    for name in woodrail.PLACED:
        out[woodrail.resource(name)] = ("piece", dict(woodrail.PIECES).get(name, woodrail.END_M))
    return out


KNOWN = _known()
# site keys that stand in for a building (objects.SITE_STRUCTURES)
_SITE_BUILDINGS = frozenset({"lighthouse", "water_tower", "storage_tank", "storage_tank_large",
                             "mast"})


def is_known(prefab: str) -> bool:
    return prefab in KNOWN


def has_size(prefab: str) -> bool:
    """Whether footprint() knows the ground the model covers (a stock model
    of stockmodels.py or one measured in prefab_sizes.py), rather than a
    guessed circle."""
    return prefab in KNOWN or prefab in prefab_sizes.MEASURED


def is_structure(prefab: str) -> bool:
    """A building or a structure that stands in for one: a stock building, a
    lighthouse, tank, water tower or mast, or an unknown model under
    Prefabs/Structures/ (not a wall or fence)."""
    kind, val = KNOWN.get(prefab, (None, None))
    if kind == "building":
        return True
    if kind == "site":
        return val in _SITE_BUILDINGS
    if kind is not None:
        return False
    p = prefab.replace("\\", "/").lower()
    return "/structures/" in p and "/walls/" not in p


def footprint(prefab: str, easting: float, northing: float, yaw: float, scale: float = 1.0):
    """The ground a hand-placed model covers (a shapely Polygon, grid CRS)."""
    from shapely.geometry import Point, Polygon
    kind, val = KNOWN.get(prefab, (None, None))
    r = math.radians(yaw)
    ux, uy = math.cos(r), -math.sin(r)          # the model's +X on the ground
    vx, vy = math.sin(r), math.cos(r)           # its +Z
    s = max(float(scale), 0.01)

    def rect(cx, cz, hx, hz):
        """A rectangle in model metres (middle cx, cz; half sides hx, hz)."""
        return Polygon([(easting + (cx + a * hx) * ux + (cz + b * hz) * vx,
                         northing + (cx + a * hx) * uy + (cz + b * hz) * vy)
                        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])

    if kind == "building":
        hl, hs = val["long"] / 2.0 * s, val["short"] / 2.0 * s
        hx, hz = (hl, hs) if val["axis"] == "x" else (hs, hl)
        return rect(val["ox"] * s, val["oz"] * s, hx, hz)
    if kind == "piece":                         # laid along +X from its pivot
        return rect(val * s / 2.0, 0.0, val * s / 2.0, 0.3)
    if kind == "site" and val in stockmodels.SITE_WIDTH_M:
        return Point(easting, northing).buffer(stockmodels.SITE_WIDTH_M[val] * s / 2.0, 16)
    if prefab in prefab_sizes.MEASURED:            # a stock model measured for hand placement
        sx, sz, ox, oz, _h = prefab_sizes.MEASURED[prefab]
        return rect(ox * s, oz * s, max(sx, 0.2) / 2.0 * s, max(sz, 0.2) / 2.0 * s)
    radius = STRUCTURE_RADIUS_M if (kind is None and is_structure(prefab)) else PROP_RADIUS_M
    return Point(easting, northing).buffer(radius * s, 16)


def door_spaces(prefab: str, easting: float, northing: float, yaw: float, scale: float = 1.0) -> list:
    """The ground before each door of a hand-placed building (prefab_sizes.DOORS),
    DOOR_SPACE_M out from its wall and DOOR_CROWN_M round it, grid CRS: nothing
    grows or lies there."""
    from shapely.geometry import Polygon
    r, s = math.radians(yaw), max(float(scale), 0.01)
    out = []
    for dx, dz, *way in prefab_sizes.DOORS.get(prefab, ()):
        far, half = DOOR_SPACE_M[0], DOOR_SPACE_M[1] / 2.0
        t = math.radians(way[0] if way else 0 if dz > 0 else 180)
        pts = [(dx * s + a * math.cos(t) + b * math.sin(t), dz * s - a * math.sin(t) + b * math.cos(t))
               for a, b in ((-half, 0), (half, 0), (half, far), (-half, far))]
        out.append(Polygon([(easting + x * math.cos(r) + z * math.sin(r),
                             northing - x * math.sin(r) + z * math.cos(r)) for x, z in pts]).buffer(DOOR_CROWN_M))
    return out


# ---------------------------------------------------------------------------
# Reading site files
# ---------------------------------------------------------------------------
def _number(text, what, problems, where):
    try:
        v = float(text)
    except (TypeError, ValueError):
        problems.append({**where, "level": "error", "msg": f"{what} '{text}' is not a number"})
        return None
    if not math.isfinite(v):
        problems.append({**where, "level": "error", "msg": f"{what} '{text}' is not a number"})
        return None
    return v


def parse_height(text):
    """The height offset (m) of a height cell: '' / 'ground' -> 0.0,
    'ground+0.5' / '+0.5' / '0.5' -> 0.5. None when it cannot be read."""
    t = (text or "").strip()
    if not t:
        return 0.0
    m = _HEIGHT_RE.match(t)
    if not m:
        return None
    return float(m.group(1).replace(" ", "")) if m.group(1) else 0.0


def parse_site(text: str, site: str):
    """(rows, problems) of a site file's text. A row: prefab, easting,
    northing, offset, yaw, scale, note, line. A problem: {site, line, level
    ("error": the row is left out, "warning": it is placed), msg}."""
    problems = []
    lines = [(i + 1, ln) for i, ln in enumerate(text.splitlines())
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        problems.append({"site": site, "line": 0, "level": "warning",
                         "msg": "the file holds no rows"})
        return [], problems
    reader = csv.reader(io.StringIO("\n".join(ln for _i, ln in lines)), skipinitialspace=True)
    recs = list(reader)
    head = [h.strip().lower() for h in recs[0]]
    where = {"site": site, "line": lines[0][0]}
    missing = [c for c in REQUIRED if c not in head]
    if missing:
        problems.append({**where, "level": "error",
                         "msg": "the first row must be the header "
                                f"{','.join(COLUMNS)} (missing: {', '.join(missing)})"})
        return [], problems
    for h in head:
        if h not in COLUMNS:
            problems.append({**where, "level": "warning",
                             "msg": f"column '{h}' is not one of {', '.join(COLUMNS)}: ignored"})
    rows = []
    for (lineno, _ln), rec in zip(lines[1:], recs[1:]):
        where = {"site": site, "line": lineno}
        if len(rec) > len(head) and any(v.strip() for v in rec[len(head):]):
            problems.append({**where, "level": "error",
                             "msg": f"{len(rec)} cells for {len(head)} columns (a comma "
                                    "in the note? put the note in double quotes)"})
            continue
        cell = {h: (rec[i].strip() if i < len(rec) else "") for i, h in enumerate(head)}
        prefab = cell.get("prefab", "")
        if not prefab:
            problems.append({**where, "level": "error", "msg": "no prefab"})
            continue
        if not RESOURCE_RE.match(prefab) and not prefab.startswith("PLACEHOLDER_"):
            problems.append({**where, "level": "error",
                             "msg": f"prefab '{prefab}' is not a resource name "
                                    "'{GUID}Prefabs/.../Name.et'"})
            continue
        n_before = len(problems)
        e = _number(cell.get("easting"), "easting", problems, where)
        n = _number(cell.get("northing"), "northing", problems, where)
        yaw = _number(cell.get("yaw") or "0", "yaw", problems, where)
        scale = _number(cell.get("scale") or "1", "scale", problems, where)
        off = parse_height(cell.get("height"))
        if off is None:
            problems.append({**where, "level": "error",
                             "msg": f"height '{cell.get('height')}' is not ground, "
                                    "ground+<m>, ground-<m> or a number"})
        if len(problems) > n_before:
            continue
        if abs(e) < 1000 or abs(n) < 1000:
            problems.append({**where, "level": "error",
                             "msg": f"easting/northing {e:g}, {n:g} look like local map "
                                    "metres: give the profile's CRS coordinates"})
            continue
        if not SCALE_MIN <= scale <= SCALE_MAX:
            problems.append({**where, "level": "error",
                             "msg": f"scale {scale:g} is outside {SCALE_MIN:g}-{SCALE_MAX:g}"})
            continue
        if abs(off) > OFFSET_MAX_M:
            problems.append({**where, "level": "error",
                             "msg": f"height offset {off:g} m is over {OFFSET_MAX_M:g} m"})
            continue
        if prefab.startswith("PLACEHOLDER_") and \
                prefab[len("PLACEHOLDER_"):].lower() not in _mapping_keys():
            problems.append({**where, "level": "warning",
                             "msg": f"{prefab}: '{prefab[len('PLACEHOLDER_'):].lower()}' is "
                                    "not a key of the built-in prefab_mapping.json: the row "
                                    "is skipped at import unless the bundle's mapping has it"})
        if not has_size(prefab) and not prefab.startswith("PLACEHOLDER_"):
            problems.append({**where, "level": "warning",
                             "msg": f"prefab not known to Biome Brain (placed all the same, "
                                    f"size taken as a {'structure' if is_structure(prefab) else 'prop'}"
                                    f"): {prefab}"})
        for r in rows:
            if r["prefab"] == prefab and math.hypot(r["e"] - e, r["n"] - n) < SAME_M:
                problems.append({**where, "level": "warning",
                                 "msg": f"the same prefab as line {r['line']} at the same place"})
                break
        rows.append({"prefab": prefab, "e": e, "n": n, "offset": off, "yaw": yaw % 360.0,
                     "scale": scale, "note": cell.get("note", ""), "line": lineno,
                     "site": site})
    return rows, problems


_KEYS = []


def _mapping_keys():
    """The entry keys of the built-in prefab_mapping.json (a PLACEHOLDER_<KEY>
    row names one)."""
    if not _KEYS:
        from .objects import default_mapping
        _KEYS.extend(k for k in default_mapping() if not k.startswith("_"))
    return _KEYS


def local_metres(e, n, width, height) -> bool:
    """Whether a row off a map of width x height metres would lie on it read
    as local map metres (from its south-west corner): a mistake, not a row
    for another map."""
    return 0.0 <= e <= width and 0.0 <= n <= height


def read_folder(path) -> dict:
    """{site name: file text} of the *.csv files in a folder (none when it
    is missing), sorted by name."""
    out = {}
    if not path or not os.path.isdir(path):
        return out
    for name in sorted(os.listdir(path)):
        if name.lower().endswith(".csv") and os.path.isfile(os.path.join(path, name)):
            with open(os.path.join(path, name), encoding="utf-8-sig") as f:
                out[name[:-4]] = f.read()
    return out


# ---------------------------------------------------------------------------
# Where the site files are
# ---------------------------------------------------------------------------
def _repo_root() -> str:
    """The checkout this package runs from."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def repo_dir(profile_name: str) -> str:
    """<repo>/placements/<profile name> (the checkout this package runs from)."""
    return os.path.join(_repo_root(), REPO_DIR, profile_name)


def _stored(path):
    """How a site folder is recorded in a bundle: relative to the checkout
    when it lies inside it (so a bundle built in one checkout reads the site
    files of the one that re-picks it), else absolute."""
    if not path:
        return None
    root = _repo_root()
    try:
        rel = os.path.relpath(os.path.abspath(path), root)
    except ValueError:                       # another drive
        return os.path.abspath(path)
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return os.path.abspath(path)
    return rel.replace(os.sep, "/")


def _resolved(stored):
    if not stored:
        return None
    return stored if os.path.isabs(stored) else os.path.normpath(os.path.join(_repo_root(), stored))


def _explicit(profile) -> bool:
    out_cfg = ((getattr(profile, "output", None) or {}).get("objects") or {})
    return isinstance(out_cfg, dict) and "placements" in out_cfg


def profile_dir(profile):
    """The site folder of a profile: output.objects.placements (a path; false
    turns hand placement off: None; true is the default) or
    <repo>/placements/<name>."""
    if _explicit(profile):
        v = profile.output["objects"]["placements"]
        if v is False or v is None or v == "":
            return None
        if v is not True:
            v = os.path.expanduser(str(v))
            src = getattr(profile, "source_path", None)
            if not os.path.isabs(v) and src:
                # relative to the profile's own folder, not the working folder
                v = os.path.join(os.path.dirname(os.path.abspath(src)), v)
            return os.path.abspath(v)
    return repo_dir(profile.name)


def check_handplaced_settings(output) -> None:
    """ValueError for a wrong output.objects.handplaced_max (a whole number
    from 0 to HANDPLACED_MAX: the cap of replicated entities may be lowered,
    not lifted) or placements (true, false or a folder path)."""
    o = (output or {}).get("objects") if isinstance(output, dict) else None
    if not isinstance(o, dict):
        return
    if "handplaced_max" in o:
        v = o["handplaced_max"]
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= HANDPLACED_MAX:
            raise ValueError(f"output.objects.handplaced_max must be a whole number from 0 to "
                             f"{HANDPLACED_MAX}, not {v!r}")
    if "placements" in o:
        v = o["placements"]
        if not (v is None or isinstance(v, bool) or (isinstance(v, str) and v.strip())):
            raise ValueError(f"output.objects.placements must be true, false or a folder path, "
                             f"not {v!r}")


def handplaced_cap(value) -> int:
    """The row cap from a mapping or profile setting: a whole number, at most
    HANDPLACED_MAX; anything else is HANDPLACED_MAX."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return HANDPLACED_MAX
    if isinstance(value, bool) or v != value:
        return HANDPLACED_MAX
    return max(0, min(v, HANDPLACED_MAX))


def _read_sites_file(objects_dir) -> dict:
    try:
        with open(os.path.join(objects_dir, SITES_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_sites_file(objects_dir, d) -> None:
    from .objects import _write_if_changed
    os.makedirs(objects_dir, exist_ok=True)
    _write_if_changed(os.path.join(objects_dir, SITES_FILE),
                      json.dumps(d, indent=2, sort_keys=True) + "\n")


def record_source(objects_dir, profile) -> None:
    """Note in the bundle where its site files come from, and copy them (an
    export: the profile is at hand; a re-pick reads this). The folder is read
    as it is now: a folder that is gone means no hand-placed objects, never
    the last build's copy. A bundle with no site files, no copy and no
    handplaced.csv gets no file at all (every profile without placements)."""
    d = profile_dir(profile)
    explicit = _explicit(profile)
    files = read_folder(d) if d else {}
    if d and explicit and not os.path.isdir(d):
        print(f"  objects: note: the placements folder {d} (output.objects.placements) "
              "does not exist: no hand-placed objects")
    had = (os.path.exists(os.path.join(objects_dir, SITES_FILE))
           or os.path.exists(os.path.join(objects_dir, CSV)))
    if files or had or (explicit and d is not None):
        _write_sites_file(objects_dir, {"source": {"dir": _stored(d), "enabled": d is not None},
                                        "sites": files})


def sync_snapshot(bundle):
    """Copy the site files into the bundle (objects/handplaced_sites.json,
    left untouched when nothing changed) and return {site: text}, or None
    when the bundle has nothing to do with hand placement (no site files, no
    copy, no handplaced.csv: place_objects then writes no file). The folder
    is what the export recorded, else <repo>/placements/<manifest profile>.
    A folder that is not there (the bundle was moved off this checkout)
    leaves the copy as it is (with a note); hand placement turned off
    empties it."""
    odir = os.path.join(bundle, "objects")
    rec = _read_sites_file(odir)
    src = rec.get("source")
    if not isinstance(src, dict):
        try:
            with open(os.path.join(bundle, "manifest.json"), encoding="utf-8") as f:
                name = json.load(f).get("profile")
        except (OSError, ValueError):
            name = None
        src = {"dir": _stored(repo_dir(name)) if name else None, "enabled": True}
    folder = _resolved(src.get("dir"))
    if not src.get("enabled", True):
        files = {}
    elif folder and os.path.isdir(folder):
        files = read_folder(folder)
    elif rec.get("sites"):
        print(f"  objects: note: the site folder {folder} is not here: the bundle's copy "
              f"of its {len(rec['sites'])} site files is used ({SITES_FILE})")
        return dict(rec["sites"])
    else:
        files = {}
    if files or rec:
        _write_sites_file(odir, {"source": src, "sites": files})
    if not files and not os.path.exists(os.path.join(odir, CSV)):
        return None
    return files


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------
def ground_at(dem, area, easting, northing) -> float:
    """The shipped ground at a point as the Workbench terrain holds it:
    Write-TerrainHeights.ps1 puts heightmap.asc sample (column c, row r from
    the south) on the terrain vertex at local (c * cell, r * cell), so the
    ground lies between the samples around (x / cell, z / cell), not between
    cell middles, on one of the cell's two triangles (grounding.
    corner_weights). 0.0 off the grid."""
    if dem is None:
        return 0.0
    left, bottom, _r, _t = area.bounds
    rows, cols = dem.shape
    fr = rows - 1.0 - (northing - bottom) / area.cell_m     # array row (north first)
    fc = (easting - left) / area.cell_m
    fr = min(max(fr, 0.0), rows - 1.0)
    fc = min(max(fc, 0.0), cols - 1.0)
    r0, c0 = min(int(fr), max(rows - 2, 0)), min(int(fc), max(cols - 2, 0))
    r1, c1 = min(r0 + 1, rows - 1), min(c0 + 1, cols - 1)
    tr, tc = fr - r0, fc - c0
    total = weight = 0.0
    from .grounding import corner_weights
    sw, se, nw, ne = (float(w) for w in corner_weights(tc, 1 - tr))
    for rr, cc, w in ((r0, c0, nw), (r0, c1, ne), (r1, c0, sw), (r1, c1, se)):
        v = float(dem[rr, cc])
        if math.isfinite(v):
            total += v * w
            weight += w
    return total / weight if weight > 1e-9 else 0.0


def instances(files: dict, area, dem, *, cap=None, cuts=None):
    """Rows for objects/handplaced.csv from {site: text}: (rows, report).

    Each row: prefab, x, z (local metres from the SW corner), y (ground +
    offset), yaw, scale, site, poly (footprint, grid CRS), structure (a
    building). The sites are read in name order and their rows in file order;
    rows past `cap` are left out. `cuts` (notches.cut_in: what the bundle's
    ground was cut for) also leaves out Biome Brain's own models that are not
    imported yet, or whose notch the ground does not have. report: rows (written), sites {site: rows},
    outside {site: rows off the map square}, unknown_prefabs {prefab: rows},
    errors (rows left out for a problem), over_cap, waiting {model: why},
    problems (the first 50)."""
    from . import notches
    cap = HANDPLACED_MAX if cap is None else int(cap)
    left, bottom, right, top = area.bounds
    rows, problems = [], []
    rep = {"rows": 0, "sites": {}, "outside": {}, "unknown_prefabs": {}, "errors": 0,
           "over_cap": 0, "cap": cap, "nested_entities": 0}
    for site in sorted(files):
        got, probs = parse_site(files[site], site)
        problems += probs
        rep["errors"] += sum(1 for p in probs if p["level"] == "error" and p["line"])
        rep["sites"][site] = 0
        for r in got:
            if not (left <= r["e"] <= right and bottom <= r["n"] <= top):
                if local_metres(r["e"], r["n"], right - left, top - bottom):
                    rep["errors"] += 1
                    problems.append({"site": site, "line": r["line"], "level": "error",
                                     "msg": f"easting/northing {r['e']:g}, {r['n']:g} look "
                                            "like local map metres: give the profile's CRS "
                                            "coordinates"})
                    continue
                rep["outside"][site] = rep["outside"].get(site, 0) + 1
                continue
            why = notches.missing(r, cuts) if cuts is not None else None
            if why:
                rep.setdefault("waiting", {})[os.path.basename(r["prefab"])[:-3]] = why
                continue
            if len(rows) >= cap:
                rep["over_cap"] += 1
                continue
            if not has_size(r["prefab"]) and not r["prefab"].startswith("PLACEHOLDER_"):
                rep["unknown_prefabs"][r["prefab"]] = rep["unknown_prefabs"].get(r["prefab"], 0) + 1
            rows.append({"prefab": r["prefab"], "kind": "handplaced",
                         "x": r["e"] - left, "z": r["n"] - bottom,
                         "y": ground_at(dem, area, r["e"], r["n"]) + r["offset"],
                         "yaw": r["yaw"], "scale": r["scale"], "site": site,
                         "offset": r["offset"], "note": r["note"],
                         "poly": footprint(r["prefab"], r["e"], r["n"], r["yaw"], r["scale"]),
                         "structure": is_structure(r["prefab"])})
            rep["nested_entities"] += nested(r["prefab"])
            rep["sites"][site] += 1
    rep["rows"] = len(rows)
    if problems:
        rep["problems"] = [f"{p['site']}.csv line {p['line']}: {p['level']}: {p['msg']}"
                           for p in problems[:50]]
    return rows, rep


def nested(prefab) -> int:
    """The doors, windows and furniture a stock building carries as entities
    (0 for any other model)."""
    kind, val = KNOWN.get(prefab, (None, None))
    return int(val.get("nested", 0)) if kind == "building" else 0


def write_rows(rows, path) -> None:
    """objects/handplaced.csv: the Object Import Tool row (objects.
    write_object_csv), plus the height offset as a 9th number on a row that
    has one: the plugin puts the object that far over the live ground."""
    from .objects import _write_if_changed
    text = []
    for it in rows:
        line = (f'"{it["prefab"]}" {it["x"]:.3f} {it["y"]:.3f} {it["z"]:.3f} '
                f'{it["yaw"]:.3f} 0 0 {it["scale"]:g}')
        off = round(float(it.get("offset") or 0.0), 2)
        if off:
            line += f" {off:.2f}"
        text.append(line + "\n")
    _write_if_changed(path, "".join(text))


def write_geojson(rows, area, path) -> None:
    """The footprints of the hand-placed rows and the free ground before their
    doors (`door`: true), EPSG:4326, for the steps that keep trees, bushes and
    stones off them (prune_bundle_rows, canyonplants)."""
    from .objects import _write_if_changed
    if not rows:
        _write_if_changed(path, json.dumps({"type": "FeatureCollection", "features": []}))
        return
    import geopandas as gpd
    left, bottom = area.bounds[:2]
    shapes = [(r, r["poly"], False) for r in rows]
    shapes += [(r, p, True) for r in rows for p in
               door_spaces(r["prefab"], r["x"] + left, r["z"] + bottom, r["yaw"], r["scale"])]
    g = gpd.GeoDataFrame({"site": [r["site"] for r, _p, _d in shapes],
                          "prefab": [r["prefab"] for r, _p, _d in shapes],
                          "structure": [bool(r["structure"]) and not d for r, _p, d in shapes],
                          "door": [d for _r, _p, d in shapes]},
                         geometry=[p for _r, p, _d in shapes], crs=area.crs).to_crs("EPSG:4326")
    _write_if_changed(path, g.to_json(drop_id=True))


def covered_outlines(polys, rows) -> list:
    """Indexes of the mapped outlines `polys` that hand-placed buildings, taken
    together (a long roof may be two cabins in a line), cover: COVER_SHARE of the
    outline's own area (a shed against a barn's wall leaves the barn its outline)."""
    builds = [r["poly"] for r in rows if r["structure"]]
    if not builds or not len(polys):
        return []
    from shapely import STRtree, union_all
    tree = STRtree(builds)
    out = []
    for i, poly in enumerate(polys):
        if poly is None or poly.is_empty:
            continue
        on = [builds[int(j)] for j in tree.query(poly, predicate="intersects")]
        if on and poly.intersection(union_all(on)).area >= COVER_SHARE * max(poly.area, 1e-9):
            out.append(i)
    return out


class Clearance:
    """The footprints of the hand-placed rows, to keep generated rows off."""

    def __init__(self, polys):
        from shapely import STRtree
        self.polys = [p for p in polys if p is not None and not p.is_empty]
        self.tree = STRtree(self.polys) if self.polys else None

    def __bool__(self):
        return self.tree is not None

    def hits(self, easting, northing, margin=CLEAR_M) -> bool:
        if self.tree is None:
            return False
        from shapely.geometry import Point
        p = Point(easting, northing)
        return any(self.polys[int(j)].distance(p) <= margin
                   for j in self.tree.query(p.buffer(margin)))

    def mask(self, x, z, area, margin=CLEAR_M):
        """Boolean array: the points (local metres x, z) within `margin` of a
        footprint."""
        import numpy as np
        x = np.asarray(x, "float64")
        if self.tree is None or not len(x):
            return np.zeros(len(x), bool)
        import shapely
        left, bottom, _r, _t = area.bounds
        near = shapely.unary_union([p.buffer(margin) if margin else p for p in self.polys])
        shapely.prepare(near)
        return shapely.intersects_xy(near, x + left, np.asarray(z, "float64") + bottom)

    def keep(self, rows, area, margin=CLEAR_M, *, shape_of=None, min_m2=OVERLAP_M2):
        """(kept rows, left out) of generated CSV rows (x, z local). A row is
        left out when its point is within `margin` of a footprint, or, with
        shape_of (row -> the polygon its model covers, grid CRS), when that
        polygon shares more than min_m2 with a footprint grown by margin."""
        if self.tree is None:
            return list(rows), 0
        left, bottom, _r, _t = area.bounds
        grown = {}
        kept = []
        for r in rows:
            shape = shape_of(r) if shape_of is not None else None
            if shape is not None:
                hit = False
                for j in self.tree.query(shape.buffer(margin) if margin else shape):
                    j = int(j)
                    if j not in grown:
                        grown[j] = self.polys[j].buffer(margin) if margin else self.polys[j]
                    if shape.intersection(grown[j]).area > min_m2:
                        hit = True
                        break
                if hit:
                    continue
            elif self.hits(r["x"] + left, r["z"] + bottom, margin):
                continue
            kept.append(r)
        return kept, len(rows) - len(kept)


def load_clearance(objects_dir, area) -> Clearance:
    """The footprints an export wrote (objects/handplaced.geojson), in the
    grid CRS; an empty Clearance without the file."""
    path = os.path.join(objects_dir, GEOJSON)
    if not os.path.exists(path):
        return Clearance([])
    try:
        with open(path, encoding="utf-8") as f:
            if not json.load(f).get("features"):
                return Clearance([])
        import geopandas as gpd
        g = gpd.read_file(path)
        g = (g.set_crs(4326) if g.crs is None else g).to_crs(area.crs)
        return Clearance(list(g.geometry))
    except Exception:
        return Clearance([])


# generated CSVs of loose objects, and how far they keep off a footprint
PRUNE_CSVS = (("trees.csv", TREE_CLEAR_M), ("scrub.csv", CLEAR_M), ("rocks.csv", CLEAR_M))


def prune_bundle_rows(objects_dir, area, clear=None) -> dict:
    """Take the lone trees, bushes and boulders off the hand-placed
    footprints: rows of trees.csv, scrub.csv and rocks.csv on one (or this
    close: TREE_CLEAR_M, CLEAR_M) are removed; nothing comes back here (the
    trees step and a features export write these files whole again).
    Returns {csv name: rows removed}."""
    from .brush import crown_radius
    from .objects import write_object_csv
    clear = load_clearance(objects_dir, area) if clear is None else clear
    out = {}
    if not clear:
        return out
    for name, margin in PRUNE_CSVS:
        path = os.path.join(objects_dir, name)
        if not os.path.exists(path):
            continue
        rows = _read_csv(path)
        kept, gone = clear.keep(rows, area, margin)
        # the wide brush mounds also keep most of their crown off it
        left, bottom = area.bounds[:2]
        n = len(kept)
        kept = [r for r in kept if not (w := crown_radius(r["prefab"], r["scale"]))
                or not clear.hits(r["x"] + left, r["z"] + bottom, margin + w)]
        gone += n - len(kept)
        if gone:
            write_object_csv(kept, path)
            out[name] = gone
    return out


def _read_csv(path) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            t = line.strip()
            if not t.startswith('"'):
                continue
            q = t.index('"', 1)
            v = t[q + 1:].split()
            if len(v) < 7:
                continue
            rows.append({"prefab": t[1:q], "x": float(v[0]), "y": float(v[1]),
                         "z": float(v[2]), "yaw": float(v[3]), "scale": float(v[6])})
            if len(v) > 7:                          # a boulder's sink (seating.py)
                rows[-1]["dy"] = float(v[7])
    return rows


# ---------------------------------------------------------------------------
# The validator
# ---------------------------------------------------------------------------
def check(paths, *, bounds=None) -> dict:
    """Check site files (or folders of them) without building anything.
    bounds: (e0, n0, e1, n1) of a map; rows off it are reported. Returns
    {"files", "rows", "errors", "warnings", "problems": [...]}."""
    files = {}
    for p in paths:
        if os.path.isdir(p):
            for site, text in read_folder(p).items():
                files[os.path.join(p, site + ".csv")] = text
        elif os.path.isfile(p):
            with open(p, encoding="utf-8-sig") as f:
                files[p] = f.read()
        else:
            files[p] = None
    out = {"files": len(files), "rows": 0, "errors": 0, "warnings": 0, "problems": []}
    total = 0
    for path, text in files.items():
        if text is None:
            out["problems"].append({"site": path, "line": 0, "level": "error",
                                    "msg": "no such file or folder"})
            continue
        rows, probs = parse_site(text, path)
        total += len(rows)
        if bounds is not None:
            e0, n0, e1, n1 = bounds
            for r in rows:
                if not (e0 <= r["e"] <= e1 and n0 <= r["n"] <= n1) and \
                        local_metres(r["e"], r["n"], e1 - e0, n1 - n0):
                    probs.append({"site": path, "line": r["line"], "level": "error",
                                  "msg": f"easting/northing {r['e']:g}, {r['n']:g} look like "
                                         "local map metres: give the profile's CRS "
                                         "coordinates"})
                elif not (e0 <= r["e"] <= e1 and n0 <= r["n"] <= n1):
                    probs.append({"site": path, "line": r["line"], "level": "warning",
                                  "msg": f"{r['e']:.1f}, {r['n']:.1f} is off the map "
                                         f"({e0:.0f},{n0:.0f},{e1:.0f},{n1:.0f}): left out "
                                         "there"})
        out["problems"] += sorted(probs, key=lambda p: p["line"])
    out["rows"] = total
    if total > HANDPLACED_MAX:
        out["problems"].append({"site": "", "line": 0, "level": "warning",
                                "msg": f"{total} rows: over the default cap of "
                                       f"{HANDPLACED_MAX} per map"})
    out["errors"] = sum(1 for p in out["problems"] if p["level"] == "error")
    out["warnings"] = sum(1 for p in out["problems"] if p["level"] == "warning")
    return out
