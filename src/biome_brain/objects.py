"""Man-made object export: buildings, fences, walls, power poles and small
sites -> World Editor import CSVs.

Biome Brain does not place objects itself. It writes CSVs that the Biome Brain
Workbench plugin (or Arma Reforger's **Object Import Tool**) reads to drop one
prefab per row, plus GeoJSON of the mapped footprints and lines as durable data.

Sources. Buildings come from **Overture Maps** (OSM + Google + Microsoft + Esri,
merged; needs the optional `duckdb` package) or from OSM. Fences, walls, power
lines and poles, tanks, towers, camp and picnic sites come from OSM (Overpass;
the Geofabrik extract has no fences or power lines). A source that cannot be
reached never empties a class: the last download is used, however old, and
without one the class's CSV is left as it is.

Models. Every row names a real model that ships with the game
(stockmodels.py), chosen here, not at import:
  * a building takes one of its size bucket's models that fits the footprint
    (long side, short side, area, and ground that is level enough under it),
    picked by a hash of its position, so a re-run and a window give the same
    house;
  * fences, walls and guard rails are laid as pieces end to end along the
    line, long pieces on level ground and short ones on slopes;
  * power lines get a pole at each mapped pole and evenly between them.
`prefab_mapping.json` holds the model lists and stays editable: change it and
run `biome-brain objects <bundle>` to re-pick without a new export.

Coordinate handoff (read this before you import):
  * Object X/Z are Enfusion **world metres** from the map's south-west corner
    (``area.sw_origin``), with +X east and +Z north. Set your terrain origin to
    that same corner, or add the offset on import. The CSV carries no CRS, so
    this alignment is on you.
  * Y is sampled from the build DEM as a best effort. The plugin snaps every
    object to the terrain; with the Object Import Tool use terrain snapping.
  * Yaw is a compass bearing in degrees, clockwise from north (+Z): at yaw 0 a
    model's +Z points north and its +X east. A building's long side follows
    the footprint's longest wall. A row's X/Z is the model's pivot, which for
    some houses is not its middle (stockmodels.py holds the offsets).

Nothing here writes Enfusion `.ent` text. The one `.layer` it can write is
`powerlines.layer` (splines for the game's power line generator), and only
when a profile sets `output.objects.power_wires: true`. That route is a trial:
the build script does not import the file yet, so the lines then have no
poles until someone drags the generator onto each spline in the World Editor.
"""
from __future__ import annotations

import json
import re
import math
import os
import zlib

from . import downloads, stockmodels
from .limits import OBJECT_LIMITS, check_limits, count_limit
from .objectrows import ObjectRows

# Footprint-area buckets (m^2) -> a prefab key. Order matters: first match wins.
SIZE_BUCKETS = [
    (80.0, "shed"),      # outbuilding / garage
    (300.0, "small"),    # house
    (1000.0, "medium"),  # large house / small commercial
    (float("inf"), "large"),  # warehouse / industrial
]

# --- building fit ----------------------------------------------------------
MIN_FOOTPRINT_M2 = 4.0        # smaller outlines (a tank, a kiosk roof) are left out
FIT_GROW = 1.2                # a model may be this much longer or wider than
FIT_PAD_M = 1.0               # its footprint, plus this (roof overhang)
FIT_MIN_FILL = 0.45           # and must cover at least this share of its area
FIT_MIN_FILL_LOW = 0.30       # ... or this, on steep ground and for plain models
FIT_CHOICES = 5               # the hash picks among this many closest in area
# Ground under the model should rise no more than this end to end. The plugin
# seats a building halfway down its slope, so a long model on a hillside is
# buried uphill. Past it a smaller model is taken, down to FIT_MIN_FILL_LOW of
# the outline: a house half in the hill reads better than a garden shed on an
# estate's outline.
RELIEF_MAX_M = 1.5
# Two models may share this much ground, and a model may reach this much
# farther onto a road than its outline does, before it is fitted again with
# no room to spare.
OVERLAP_MAX_M2 = 1.0
# An untagged footprint of house size is a house for this share of positions;
# the rest become sheds, garages and barns (a furnished house is 70-350
# entities for every client, an outbuilding 1-40).
HOUSE_SHARE = 0.6
HOUSE_AREA_M2 = (45.0, 450.0)
HOUSE_TAGS = frozenset({"house", "residential", "cabin", "detached", "bungalow",
                        "hut", "farm", "semidetached_house", "static_caravan"})
OUTBUILDING_TAGS = frozenset({"garage", "garages", "shed", "barn", "farm_auxiliary",
                              "greenhouse", "roof", "service", "toilets", "carport",
                              "stable", "cowshed", "sty", "warehouse", "industrial",
                              "hangar", "storage_tank", "kiosk", "guardhouse"})
# Counts are not limited unless the profile or prefab_mapping.json says so
# (limits.py: output.limits). Under a `building_entities` limit the buildings
# with the most doors, windows and furniture take the plainest model of their
# kind (a house stays a house), then the plainest model with walls of any kind,
# then the smallest are left out.

# --- pieces along a line -----------------------------------------------------
CORNER_DEG = 20.0             # a sharper turn starts a new straight run
MIN_RUN_M = 1.5               # shorter runs are left out
RUN_END_GAP_M = 0.3           # a gap this short at a run's end is left as it is
PIECE_OVERLAP_M = 0.3         # two pieces of a run share at most this much
PIECE_OVERHANG = 0.2          # a run's end pieces reach this share of the
                              # shortest piece past its ends, at most
ROAD_GAP_M = 1.0              # a fence or wall stops this far from a road's edge
PATH_GAP_M = 0.5              # ... and this far from a foot path's
ROAD_SIDE_M = 0.5             # a fence or wall along a road is moved out to
                              # this far past its edge (half width + this
                              # from the centreline)
POLE_ON_LINE_M = 2.0          # a mapped pole this close to a line belongs to it
POLE_SAME_M = 2.0             # two poles this close are one
POLE_ROAD_GAP_M = 1.0         # a filled-in pole stands this far off a road's edge
POLE_SLIDE_M = 15.0           # ... and is moved up to this far along its line for it
CAMP_SET_M2 = 600.0           # one picnic table per this much camp ground
CAMP_ROAD_GAP_M = 2.0         # a camp table stands this far off a road's edge,
CAMP_WATER_GAP_M = 4.0        # this far from a waterway
CAMP_SLOPE_MAX = 0.25         # and on ground no steeper than this
CAMP_SHIFT_M = (5.0, 8.0, 12.0)   # a mapped camp site is moved this far for it

MAPPING_FILE = "prefab_mapping.json"
# The built-in mapping as it was when MAPPING_FILE was written. An entry of
# MAPPING_FILE that differs from it is the user's (or the profile's) and is
# kept; one that matches follows the built-in mapping when that changes.
MAPPING_DEFAULTS_FILE = "prefab_mapping.defaults.json"
# keys of older exports -> today's
MAPPING_ALIASES = {"powerline": "power_pole", "powertower": "power_tower"}

SITE_TAGS = {"man_made": ["storage_tank", "water_tower", "lighthouse", "tower", "mast"],
             "tourism": ["camp_site", "picnic_site"],
             "amenity": ["toilets"],
             "leisure": ["picnic_table"],
             "barrier": ["guard_rail"]}
# structures that stand in for the building outline mapped under them
SITE_STRUCTURES = frozenset({"lighthouse", "water_tower", "water_tank", "storage_tank",
                             "mast"})
# Tank model by mapped width (m): under the first the small one, under the
# second the middle one, else the large one (16 m across: only for an outline
# near that size). A tank mapped as a point has no width: a storage tank is
# then the small one, a water tank the middle one.
TANK_SMALL_M = 3.5
TANK_LARGE_M = 13.0
# Geofabrik points of interest (fclass) -> site kind, when Overpass is down
_GF_SITES = {"tower": "mast", "comms_tower": "mast", "water_tower": "water_tank",
             "lighthouse": "lighthouse", "camp_site": "camp_site",
             "picnic_site": "picnic_site", "toilet": "toilet"}


# The notes at the top of prefab_mapping.json. One short string per key: the
# Workbench plugin reads the file line by line, and no line of it has ever
# been longer than about 260 characters there.
MAPPING_NOTES = {
    "_note": ("Models per class, all from the game. After editing this file, "
              "run: biome-brain objects <bundle>"),
    "_note_prefab": ("\"prefab\" is one resource name ('{GUID}Prefabs/.../Name.et'), "
                     "or a list to choose from for buildings, fences, walls, guard "
                     "rails, power poles and sites. yaw_offset is added to the "
                     "bearing, in degrees."),
    "_note_one_name": ("The bush_, brush_, chaparral_, rock_ and tree keys take one name, "
                       "not a list: the Workbench plugin reads them at import and "
                       "uses the first name. They need no biome-brain objects run."),
    "_note_buildings": ("Buildings: the list of a size bucket (shed, small, medium, "
                        "large) and of the smaller buckets is fitted to each "
                        "outline."),
    "_note_pieces": ("Fences, walls, guard rails: pieces laid end to end. "
                     "\"lengths_m\" gives each piece's length (or \"spacing_m\" for "
                     "one piece). They lie along the slope; a longer one only where "
                     "the ground is within \"slope_tol_m\" of it."),
    "_note_max": ("No class has a count limit unless one is set: \"max\": <number> "
                  "in fence, wall, roadside_fence, guardrail or power_pole (all poles "
                  "of the map), or _settings.limits. 0 turns a class off."),
    "_note_roadside": ("roadside_fence: the fences the imagery shows beside main roads "
                       "(output.objects.roadside_fences), in roadside_fences.csv."),
    "_note_fire": ("Camp and picnic sites get a table. For a campfire beside it "
                   "add a \"fireplace\" entry; the game's only one, "
                   "{D9842C11742C00CF}Prefabs/Props/Civilian/Fireplace_01.et, "
                   "burns from the start."),
    "_note_settings": ("_settings.limits: count limits of this map, for example "
                       "{\"building_entities\": 60000} (empty: none; classes: "
                       "limits.py). power_wires true is a trial: powerlines.layer "
                       "instead of pole rows, not imported yet."),
}


def default_mapping() -> dict:
    """The built-in prefab mapping: every class filled with models that ship
    with the game (stockmodels.py)."""
    def pieces(rows, tol, **more):
        e = {"prefab": [p for p, _l in rows], "lengths_m": [l for _p, l in rows],
             "slope_tol_m": tol, "yaw_offset": 270.0, "scale": 1.0}
        e.update(more)
        return e

    m = {
        "_settings": {"power_wires": False, "limits": {}},
    }
    m.update(MAPPING_NOTES)
    # Buildings: models per footprint-area bucket.
    for _hi, key in SIZE_BUCKETS:
        m[key] = {"prefab": stockmodels.buildings_for(key, SIZE_BUCKETS),
                  "yaw_offset": 0.0, "scale": 1.0}
    m["fence"] = pieces(stockmodels.FENCE_PIECES, 0.3)
    m["wall"] = pieces(stockmodels.WALL_PIECES, 0.3)
    # Road-side fences (roadfence.py): a lighter post fence.
    m["roadside_fence"] = pieces(stockmodels.ROADSIDE_FENCE_PIECES, 0.3)
    # Guard rails (guardrails.py): where a main road has a drop of drop_m
    # beside it. Bohemia's own Everon barrier is stockmodels.GUARDRAIL_ALT.
    m["guardrail"] = pieces(stockmodels.GUARDRAIL_PIECES, 0.25, drop_m=3.0)
    # Power: a pole at each mapped pole and every spacing_m between them.
    for key, (pole, spacing, gen) in stockmodels.POWER.items():
        m[key] = {"prefab": pole, "spacing_m": spacing, "yaw_offset": 0.0,
                  "scale": 1.0, "wire_generator": gen}
    # Single structures and camp furniture (objects/sites.csv). No "fireplace":
    # the game's only one burns from the start (stockmodels.FIREPLACE_LIT).
    for key, res in stockmodels.SITES.items():
        m[key] = {"prefab": res, "yaw_offset": 0.0, "scale": 1.0}
    # Scrub bushes (objects/scrub.csv): three looks, mixed by features.SCRUB_BUSHES.
    # Chaparral and coastal sage scrub: big mounded bushes (features.CHAPARRAL_BUSHES).
    # River boulders (objects/rocks.csv): roadlayer.RIVER_ROCKS. A PLACEHOLDER
    # here means "the plugin's own tested model" (BB_Features.c).
    for key in ("bush_a", "bush_b", "bush_c", "chaparral_a", "chaparral_b",
                "chaparral_c", "rock_a", "rock_b", "rock_c"):
        m[key] = {"prefab": f"PLACEHOLDER_{key.upper()}", "yaw_offset": 0.0, "scale": 1.0}
    # Closed scrub on a lidar canopy (brush.py): wide mounds and mats.
    from .brush import MODELS
    for key, (prefab, *_size) in MODELS.items():
        m[key] = {"prefab": prefab, "yaw_offset": 0.0, "scale": 1.0}
    return m


DEFAULT_MAPPING = default_mapping()

# Default Overture release. Update when a newer release ships; the loader prints
# a clear error (and falls back to OSM) if the path is gone.
OVERTURE_RELEASE = "2026-11-18.0"


def _bucket_for(area_m2: float) -> str:
    for threshold, key in SIZE_BUCKETS:
        if area_m2 <= threshold:
            return key
    return SIZE_BUCKETS[-1][1]


def _hash(easting: float, northing: float, salt: str = "") -> int:
    """A stable number for a place on the ground (grid metres), so a window and
    the full map make the same choice there."""
    return zlib.crc32(f"{round(easting)}:{round(northing)}{salt}".encode())


def _is_placeholder(prefab) -> bool:
    return isinstance(prefab, str) and prefab.startswith("PLACEHOLDER")


def _models(entry) -> list[str]:
    """The model names of a mapping entry: "prefab" may be a string or a list."""
    p = (entry or {}).get("prefab")
    if isinstance(p, str):
        return [p] if p else []
    return [str(v) for v in (p or []) if v]


def _footprint_dims(poly):
    """(long side m, short side m, bearing of the long side) of a footprint's
    minimum rotated rectangle. Bearing is degrees clockwise from north (+Z), 0-180;
    the rectangle tracks the dominant axis of L-shapes and noisy outlines."""
    try:
        mrr = poly.minimum_rotated_rectangle
        xs, ys = mrr.exterior.coords.xy
    except Exception:
        return 0.0, 0.0, 0.0
    edges = []
    # the rectangle has 5 coords (closed ring); walk its 4 edges
    for i in range(len(xs) - 1):
        dx = xs[i + 1] - xs[i]   # easting delta
        dy = ys[i + 1] - ys[i]   # northing delta
        # bearing clockwise from north (+Z=north, +X=east)
        edges.append((math.hypot(dx, dy), math.degrees(math.atan2(dx, dy))))
    if not edges:
        return 0.0, 0.0, 0.0
    long_m, ang = max(edges, key=lambda e: e[0])
    # a wall has no front end: 0-180, whichever way the outline was drawn
    return long_m, min(e[0] for e in edges), round(ang, 6) % 180.0


def _longest_wall_yaw(poly) -> float:
    """Bearing (deg, clockwise from north/+Z) of the footprint's longest edge."""
    return _footprint_dims(poly)[2]


def _dem_height(reg, area, easting: float, northing: float) -> float:
    """The ground at a projected point as the Workbench terrain holds it
    (bilinear between its vertices, grounding.sampler). 0.0 out of range."""
    dem = reg.get("dem")
    if dem is None:
        return 0.0
    try:
        inv = ~area.transform
        col, row = inv * (easting, northing)
        h, w = dem.shape
        if not (0 <= row < h and 0 <= col < w):
            return 0.0
        # sample (row, col) is the vertex at the south-west corner of its cell
        row = min(max(row - 1.0, 0.0), h - 1.0)
        col = min(col, w - 1.0)
        r, c = int(row), int(col)
        r1, c1, fr, fc = min(r + 1, h - 1), min(c + 1, w - 1), row - r, col - c
        v = float((dem[r, c] * (1 - fc) + dem[r, c1] * fc) * (1 - fr)
                  + (dem[r1, c] * (1 - fc) + dem[r1, c1] * fc) * fr)
        if not math.isfinite(v):
            v = float(dem[int(round(row)), int(round(col))])
        if math.isfinite(v):
            return v
    except Exception:
        pass
    return 0.0


def _on_map(area, easting: float, northing: float) -> bool:
    """True if a point lies on the map. OSM features are fetched by a lat/lon
    box that is larger than the UTM map square, and an object past the edge has
    no terrain under it: Workbench drops it to a bogus height."""
    left, bottom, right, top = area.bounds
    return left <= easting <= right and bottom <= northing <= top


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------
class MappingError(SystemExit):
    """prefab_mapping.json is there but cannot be read (a typing mistake).

    The export stops and writes nothing: going on would put the built-in
    models over the user's edits. Uncaught, it ends the command with the
    plain message on stderr and exit code 1 (it is a SystemExit, so no
    `except Exception` on the way swallows it)."""


class Mapping(dict):
    """A resolved prefab mapping. `profile` holds what the profile set
    ({"mapping": {...}, "settings": {...}}), so that write_mapping can tell it
    from the user's own edits."""
    profile: dict | None = None


def _read_json(path, *, must_parse=False):
    """The JSON object in a file, or None when there is no such file. A file
    that does not parse is None too, unless must_parse: then MappingError."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("the file does not hold a {...} object")
        return d
    except (OSError, ValueError) as e:
        if not must_parse:
            return None
        where = (f"line {e.lineno}, column {e.colno}: {e.msg}"
                 if isinstance(e, json.JSONDecodeError) else str(e))
        raise MappingError(
            f"error: {path} cannot be read ({where}). A comma after the last "
            "entry of a list or a {...} block is the usual cause. Fix the file, "
            "or delete it to start again from the built-in models, and run the "
            "command again. Nothing was written.") from None


def _profile_part(profile) -> dict:
    """{"mapping": {key: entry}, "settings": {key: value}} of a profile's
    `output.objects` block (or of an already split dict)."""
    p = profile or {}
    entries = {MAPPING_ALIASES.get(k, k): dict(v)
               for k, v in (p.get("mapping") or {}).items() if isinstance(v, dict)}
    settings = dict(p.get("settings") or {})
    for key in ("power_wires", "building_entity_budget", "handplaced_max", "limits", "town"):
        if key in p:
            settings[key] = p[key]
    return {"mapping": entries, "settings": settings}


def _town_entries(mapping, part) -> None:
    """A town profile (output.objects.town) adds the town catalogue's
    `town_<kind>` lists to the mapping (town.py); no other profile has them."""
    if (part or {}).get("settings", {}).get("town"):
        from .town import town_defaults
        for key, entry in town_defaults().items():
            mapping.setdefault(key, entry)


# The count limits every mapping file of a build before 2026-12-15 holds without
# anyone having set them: resolve_mapping takes them for no limit.
_OLD_MAX = {"fence": 6000, "wall": 1500, "roadside_fence": 3000, "guardrail": 3000,
            "power_pole": 1500}
_OLD_SETTINGS = {"building_entity_budget": 60000, "handplaced_max": 3000}
# limit (limits.py) -> the mapping entry whose "max" sets it for one class
_ENTRY_OF = {"fences": "fence", "walls": "wall", "roadside_fences": "roadside_fence",
             "guardrails": "guardrail", "power_poles": "power_pole"}
_SETTING_OF = {"building_entities": "building_entity_budget", "handplaced": "handplaced_max"}


def limit_of(mapping, name):
    """The count limit `name` (limits.OBJECT_LIMITS) of a mapping, or None for
    no limit. A class's own setting (its entry's "max",
    _settings.building_entity_budget, _settings.handplaced_max) wins over
    _settings.limits, also when it says none. ValueError for a wrong value."""
    settings = (mapping or {}).get("_settings") or {}
    entry = (mapping or {}).get(_ENTRY_OF.get(name)) or {}
    if "max" in entry:
        return count_limit(entry["max"], f'the "max" of {_ENTRY_OF[name]}')
    own = _SETTING_OF.get(name)
    if own and settings.get(own) is not None:
        return count_limit(settings[own], f"_settings.{own}")
    return check_limits(settings.get("limits"), "_settings.limits").get(name)


def mapping_limits(mapping) -> dict:
    """Every count limit in force in a mapping, {} for none."""
    got = {name: limit_of(mapping, name) for name in OBJECT_LIMITS}
    return {k: v for k, v in got.items() if v is not None}


def resolve_mapping(out_dir, profile=None) -> Mapping:
    """The mapping for an export into out_dir: the built-in models, then the
    entries the user changed in out_dir's prefab_mapping.json, then what the
    profile sets (`output.objects`: `mapping`, `power_wires`,
    `building_entity_budget`; `limits`: the profile's output.limits).

    profile: the profile's `output.objects` dict. None (a re-pick, the guard
    rails: no profile at hand) means what the profile set at the last export.

    A file entry counts as the user's when it differs from what the last
    export wrote without any edit: the built-in mapping of that version plus
    what the profile set then (MAPPING_DEFAULTS_FILE). So a value that came
    from the profile goes away when the profile stops setting it, and an
    untouched entry follows a newer built-in mapping. A file from before that
    snapshot existed: an entry is the user's when its prefab is filled in.

    The count limits a file from before 2026-12-15 holds because every export
    wrote them (_OLD_MAX, _OLD_SETTINGS) are not the user's and are dropped;
    a limit the user changed stays.

    A prefab_mapping.json that does not parse, or holds a count limit that is
    no number, raises MappingError."""
    mapping = Mapping(default_mapping())
    old = _read_json(os.path.join(out_dir, MAPPING_FILE), must_parse=True)
    snap = _read_json(os.path.join(out_dir, MAPPING_DEFAULTS_FILE))
    part = _profile_part((snap or {}).get("_profile") if profile is None else profile)
    _town_entries(mapping, part)
    snap_settings = (snap or {}).get("_settings") or {}
    limits = {}
    for key, value in ((old or {}).get("_settings") or {}).items():
        if key == "limits" and isinstance(value, dict):
            was = snap_settings.get("limits") or {}
            limits = {k: v for k, v in value.items() if k not in was or v != was[k]}
        elif (value != snap_settings.get(key) if snap is not None
              else value != _OLD_SETTINGS.get(key)):
            mapping["_settings"][key] = value
    for key, entry in (old or {}).items():
        if key.startswith("_") or not isinstance(entry, dict):
            continue
        if snap is not None:
            changed = entry != snap.get(key)
        else:
            changed = bool(_models(entry)) and not _is_placeholder(_models(entry)[0])
        if changed:
            name, entry = MAPPING_ALIASES.get(key, key), dict(entry)
            if name in _OLD_MAX and entry.get("max") == _OLD_MAX[name] and (
                    snap is None or (snap.get(key) or {}).get("max") == entry["max"]):
                del entry["max"]             # the old built-in limit, not an edit
            mapping[name] = entry
    for key, entry in part["mapping"].items():
        mapping[key] = dict(entry)
    mapping["_settings"].update(part["settings"])
    mapping["_settings"]["limits"] = {**limits, **(part["settings"].get("limits") or {})}
    mapping.profile = part
    try:
        mapping_limits(mapping)
    except ValueError as e:
        raise MappingError(f"error: {os.path.join(out_dir, MAPPING_FILE)}: {e}. "
                           "Nothing was written.") from None
    return mapping


def _write_if_changed(path, text) -> bool:
    """Write text to path unless the file already holds exactly that. A file
    that is not touched keeps its time, and a stopped Workbench build can
    still be resumed (its signature is the size and time of the bundle's files)."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def write_mapping(mapping, path):
    """Write the editable prefab mapping, and beside it what this export
    writes when the user edits nothing: the built-in mapping of this version
    plus what the profile set (see MAPPING_DEFAULTS_FILE and resolve_mapping)."""
    part = _profile_part(getattr(mapping, "profile", None))
    snap = default_mapping()
    _town_entries(snap, part)
    from .streetscape import MAPPING as _STREET
    for key, entry in _STREET.items():          # only a map with streetscape has these keys
        if key in mapping:
            snap[key] = json.loads(json.dumps(entry))
    for key, entry in part["mapping"].items():
        snap[key] = dict(entry)
    snap["_settings"].update(part["settings"])
    snap["_profile"] = part
    _write_if_changed(path, json.dumps(dict(mapping), indent=2) + "\n")
    _write_if_changed(os.path.join(os.path.dirname(path) or ".", MAPPING_DEFAULTS_FILE),
                      json.dumps(snap, indent=2) + "\n")
    return path


def ensure_mapping(out_dir) -> dict:
    """resolve_mapping(out_dir), written to out_dir when it has no mapping file
    yet (the Workbench plugin imports no CSV without one)."""
    mapping = resolve_mapping(out_dir)
    path = os.path.join(out_dir, MAPPING_FILE)
    if not os.path.exists(path):
        write_mapping(mapping, path)
    return mapping


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
def _fetch_osm(area, tags, name, *, cache_dir=None, ttl_days=30.0, keep_geom=None,
               use_osm=True, snap=None):
    """OSM features for a tag filter (grid CRS; may be empty), or None when
    they could not be had: Overpass failed and nothing was ever cached.

    snap: the profile's frozen OSM snapshot (osm.snapshot_setting): it
    answers first, also with use_osm off (a file on disk), unless it holds
    none of the keys asked for.

    An Overpass failure falls back to the last download, however old: an old
    fence is better than no fence. With use_osm off (--no-osm) nothing is
    fetched or read and the answer is None, "no source", not "nothing there":
    the class then keeps what the last export read."""
    from . import osm
    if snap:
        g = osm.snapshot_features(snap, area, tags, keep_geom=keep_geom)
        if g is not None:
            return g
    if not use_osm:
        return None
    try:
        return osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                                  ttl_days=ttl_days, keep_geom=keep_geom)
    except Exception as e:
        why = str(e)[:160]
    cache = osm._cache_path(cache_dir, name, area, tags) if cache_dir else None
    if cache and os.path.exists(cache):
        import geopandas as gpd
        print(f"  objects: could not download '{name}' from OpenStreetMap; "
              f"using the copy saved earlier ({os.path.basename(cache)})")
        return osm._postprocess(gpd.read_file(cache), area, keep_geom)
    if cache and os.path.exists(cache + ".none"):
        return osm._postprocess(None, area, keep_geom)
    print(f"  objects: could not download '{name}' from OpenStreetMap ({why})")
    return None


def _extract_shp(shp_dir, pattern):
    import glob
    hits = glob.glob(os.path.join(shp_dir, pattern)) if shp_dir else []
    return hits[0] if hits else None


def _osm_cache_fresh(area, tags, name, cache_dir, ttl_days) -> bool:
    from . import osm
    return bool(cache_dir) and osm._fresh(osm._cache_path(cache_dir, name, area, tags), ttl_days)


def _load_osm_buildings(area, *, cache_dir=None, ttl_days=30.0, shp_dir=None,
                        use_osm=True):
    """OSM building polygons in the grid CRS (may be empty; None = no source).

    As features._fetch does: a fresh Overpass cache first (a map built before
    keeps its input), then the Geofabrik extract when the profile uses one,
    else live Overpass. With use_osm off only the extract is read (it is a
    file on disk, as for roads)."""
    from . import osm
    tags = {"building": True}
    shp = _extract_shp(shp_dir, "gis_osm_buildings_a_*.shp")
    if shp and not (use_osm and _osm_cache_fresh(area, tags, "buildings", cache_dir, ttl_days)):
        try:
            g = osm.load_features_file(area, shp, keep_geom="polygon")
            if "type" in g.columns:              # Geofabrik's building=* value
                g = g.assign(building=g["type"])
            return g
        except Exception as e:
            print(f"  objects: could not read buildings from the Geofabrik extract "
                  f"({type(e).__name__}); using Overpass")
    return _fetch_osm(area, tags, "buildings", cache_dir=cache_dir, ttl_days=ttl_days,
                      keep_geom="polygon", use_osm=use_osm)


def _col_eq(gdf, col, value):
    """Rows where an OSM column equals a value (robust to a missing column)."""
    if col in getattr(gdf, "columns", []):
        return gdf[gdf[col] == value]
    return gdf.iloc[0:0]


def _overture_cache(cache_dir, area, release) -> str:
    """The saved outlines of this window: one file per window and release."""
    from . import osm
    name = osm._cache_path(cache_dir, "overture_buildings", area, {"release": release})
    return os.path.join(cache_dir, f"overture_buildings_{release}_{name[-17:]}")


def _read_overture_cache(path, area):
    """A saved answer (grid CRS, clipped to the map; "nothing there" is empty), or None."""
    from . import osm
    if os.path.exists(path):
        import geopandas as gpd
        return osm._postprocess(gpd.read_file(path), area, "polygon")
    return osm._postprocess(None, area, "polygon") if os.path.exists(path + ".none") else None


def _old_overture(cache_dir, area, release):
    """(outlines, release) of the newest other release saved for this window, or None."""
    import glob
    import re
    hits = {m.group(1) for p in glob.glob(os.path.join(cache_dir, "overture_buildings_*.gpkg*"))
            if (m := re.match(r"overture_buildings_([\d.-]+)_", os.path.basename(p)))}
    for old in sorted(hits - {release}, reverse=True):
        g = _read_overture_cache(_overture_cache(cache_dir, area, old), area)
        if g is not None:
            return g, old
    return None


def _load_overture_buildings(area, *, release=OVERTURE_RELEASE, debug=False, cache_dir=None,
                             notes=None):
    """Overture building polygons in the grid CRS, or None if unavailable.

    A release never changes, so what was read for a window is kept in cache_dir
    for good and read from there. Without a copy it needs the optional `duckdb`
    package and network access; when that fails, the copy of another release
    is used. `notes` (a list) gets one line for a failure or an old copy."""
    copy = _overture_cache(cache_dir, area, release) if cache_dir else None
    try:
        saved = _read_overture_cache(copy, area) if copy else None
    except Exception as exc:                          # a broken file: ask again
        print(f"  objects: could not read {copy} ({type(exc).__name__}); asking Overture again")
        saved = None
    if saved is not None:
        if debug:
            print(f"    overture: {len(saved)} buildings from {os.path.basename(copy)}")
        return saved

    def failed(why):
        old = None
        try:
            old = _old_overture(cache_dir, area, release) if cache_dir else None
        except Exception:
            pass
        if notes is not None:
            notes.append(f"Overture buildings {release}: {why}"
                         + (f"; the copy of release {old[1]} saved earlier is used" if old else ""))
        return old[0] if old else None

    try:
        import duckdb  # noqa: F401
    except Exception:
        return failed("not read, duckdb is not installed")
    try:
        import geopandas as gpd
        from shapely import wkb

        w, s, e, n = area.wgs84_bbox()
        con = duckdb.connect()
        downloads.ask_duckdb(con, ("spatial", "httpfs"))
        con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
        con.execute("SET s3_region='us-west-2';")
        path = (f"s3://overturemaps-us-west-2/release/{release}/"
                "theme=buildings/type=building/*")
        # Overture buildings carry a bbox struct for cheap spatial pruning.
        rows = con.execute(
            "SELECT ST_AsWKB(geometry) AS g, \"class\" AS c "
            "FROM read_parquet(?, hive_partitioning=1) "
            "WHERE bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?",
            [path, e, w, n, s],
        ).fetchall()
        geoms = [wkb.loads(bytes(r[0])) for r in rows]
        gdf = gpd.GeoDataFrame({"building": [r[1] for r in rows]}, geometry=geoms,
                               crs="EPSG:4326")
        _save_overture(gdf, copy)
        from . import osm
        return osm._postprocess(gdf, area, "polygon")      # as the copy is read next time
    except (Exception, SystemExit) as exc:
        # SystemExit: the download of DuckDB's extensions was refused. The build
        # stops then, unless the outlines of an older release are on this PC
        out = failed(f"could not be read ({type(exc).__name__}: {str(exc).splitlines()[0][:160]})"
                     if str(exc) else f"could not be read ({type(exc).__name__})")
        if out is None and isinstance(exc, SystemExit):
            raise
        return out


def _save_overture(gdf, path) -> None:
    """Keep an answer, whole or not at all; a full disk does not stop the export."""
    if not path:
        return
    tmp = path[:-5] + ".part.gpkg"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if len(gdf):
            gdf.to_file(tmp, driver="GPKG")
            os.replace(tmp, path)
        else:
            open(path + ".none", "w").close()
    except Exception as exc:
        print(f"  objects: could not save the Overture buildings ({type(exc).__name__}: {exc})")
        if os.path.exists(tmp):
            os.remove(tmp)


def load_building_footprints(area, *, source="auto", cache_dir=None,
                             ttl_days=30.0, debug=False, shp_dir=None,
                             use_osm=True, used=None, notes=None):
    """Return building footprint polygons (grid CRS) from the chosen source,
    with the mapped building type in a `building` column where known.

    source: 'osm', 'overture' (Overture only, may be empty), or 'auto'
    (Overture if it works, else OSM). None when the source could not be read.
    `used` (a list) gets the source that answered. A fall back to OSM or to an
    old copy is printed, and goes into `notes` (a list)."""
    def note(name):
        if used is not None:
            used.append(name)

    if source != "osm":
        why: list = []
        ov = _load_overture_buildings(area, debug=debug, cache_dir=cache_dir, notes=why)
        if source == "auto" and (ov is None or not len(ov)):
            why = [(why[0] if why else "Overture has no buildings in this window")
                   + "; the buildings come from OpenStreetMap, which often has fewer"]
        elif ov is None:
            why = [(why[0] if why else "Overture could not be read") + "; no new buildings"]
        for line in why:
            print(f"  objects: NOTE: {line}")
        if notes is not None:
            notes += why
        if source == "overture" or (ov is not None and len(ov)):
            note("overture")
            return ov
    note("osm")
    return _load_osm_buildings(area, cache_dir=cache_dir, ttl_days=ttl_days,
                               shp_dir=shp_dir, use_osm=use_osm)


def _tag(row, col):
    """An OSM tag of a row as a clean string, or None (NaN, blank, no column)."""
    v = row.get(col) if hasattr(row, "get") else None
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    return s or None


def _site_kind(row):
    """The site kind of an OSM row (see SITE_TAGS), or None for one we leave."""
    mm = _tag(row, "man_made")
    if mm in ("storage_tank", "lighthouse"):
        return mm
    if mm == "water_tower":
        # in rural California this tag mostly sits on ground tanks, in pairs.
        # Only one that says it is a tower gets the 33 m tower model.
        tall = any(_tag(row, k) for k in ("height", "tower:construction", "tower:type"))
        return "water_tower" if tall else "water_tank"
    if mm == "mast":
        return "mast"
    if mm == "tower":
        # a radio tower or an untyped one; lookouts, bell towers and the like
        # have no fitting model
        return "mast" if _tag(row, "tower:type") in (None, "communication") else None
    if _tag(row, "barrier") == "guard_rail":
        return "guard_rail"
    if _tag(row, "amenity") == "toilets":
        return "toilet"
    if _tag(row, "leisure") == "picnic_table":
        return "picnic_table"
    t = _tag(row, "tourism")
    return t if t in ("camp_site", "picnic_site") else None


def _kinds_frame(gdf, kinds, area):
    """geometry + `kind`, dropping rows whose kind is None."""
    import geopandas as gpd
    geoms = list(gdf.geometry) if gdf is not None else []
    rows = [(g, k) for g, k in zip(geoms, kinds) if k is not None and g is not None]
    return gpd.GeoDataFrame({"kind": [k for _g, k in rows]},
                            geometry=[g for g, _k in rows], crs=area.crs)


def _load_sites(area, *, cache_dir=None, ttl_days=30.0, shp_dir=None, use_osm=True,
                snap=None):
    """Mapped single structures, camp and picnic sites and guard rails as
    geometry + `kind` (grid CRS), or None when no source answered.

    Overpass (only it has tanks, picnic tables and guard rails), else its last
    download, else the Geofabrik extract's points of interest."""
    from . import osm
    g = _fetch_osm(area, SITE_TAGS, "sites", cache_dir=cache_dir, ttl_days=ttl_days,
                   use_osm=use_osm, snap=snap)
    if g is not None:
        return _kinds_frame(g, [_site_kind(r) for _, r in g.iterrows()], area)
    parts = []
    for pattern in ("gis_osm_pois_free_*.shp", "gis_osm_pois_a_free_*.shp"):
        shp = _extract_shp(shp_dir, pattern)
        if not shp:
            continue
        try:
            p = osm.load_features_file(area, shp, keep_geom=None)
        except Exception:
            continue
        if "fclass" in p.columns:
            parts.append(_kinds_frame(p, [_GF_SITES.get(c) for c in p["fclass"]], area))
    if not parts:
        return None
    import geopandas as gpd
    import pandas as pd
    print("  objects: sites come from the Geofabrik extract instead (it has no "
          "tanks, picnic tables or mapped guard rails)")
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=area.crs)


# ---------------------------------------------------------------------------
# Buildings
# ---------------------------------------------------------------------------
def _house_tag(tag):
    """True for a dwelling tag, False for an outbuilding tag, None if unknown."""
    t = (tag or "").strip().lower()
    if t in HOUSE_TAGS:
        return True
    if t in OUTBUILDING_TAGS:
        return False
    return None


def _candidates(mapping, bucket):
    """The models a footprint of `bucket` may take: its bucket's list and the
    smaller buckets' lists. Each is a dict: prefab, long, short, axis, ox, oz,
    nested, house (None = either), open (no walls), yaw_offset, scale. A model
    stockmodels.py does not know has no size: it fits everything."""
    out, seen = [], set()
    for _hi, key in SIZE_BUCKETS:
        entry = mapping.get(key) or {}
        for prefab in _models(entry) or [f"PLACEHOLDER_{key.upper()}"]:
            if prefab in seen:
                continue
            seen.add(prefab)
            info = stockmodels.BUILDING_MODELS.get(prefab)
            c = dict(info) if info else {"long": None, "short": None, "axis": None,
                                         "ox": 0.0, "oz": 0.0, "nested": 1, "house": None,
                                         "open": False}
            c.update(prefab=prefab, yaw_offset=float(entry.get("yaw_offset", 0.0)),
                     scale=float(entry.get("scale", 1.0)))
            out.append(c)
        if key == bucket:
            break
    return out


def _relief(reg, area, easting, northing, bearing, long_m, short_m) -> float:
    """How much the ground rises under a long_m x short_m rectangle centred on
    a point, its long side on `bearing`: highest minus lowest of a 3 x 3 grid."""
    if reg.get("dem") is None:
        return 0.0
    b = math.radians(bearing)
    ux, uy = math.sin(b), math.cos(b)          # along the long side
    vx, vy = uy, -ux                           # across it
    hs = []
    for a in (-0.5, 0.0, 0.5):
        for c in (-0.5, 0.0, 0.5):
            hs.append(_dem_height(reg, area, easting + a * long_m * ux + c * short_m * vx,
                                  northing + a * long_m * uy + c * short_m * vy))
    return max(hs) - min(hs)


def pick_building(long_m, short_m, area_m2, cands, hv, want_house, relief=None,
                  lean=0, tight=False):
    """Choose one of `cands` (see _candidates) for a footprint.

    The rule: a model is no more than FIT_GROW (+ FIT_PAD_M) longer or wider
    than the footprint (`tight`: not longer or wider at all). The wishes, in
    this order:
      * it covers at least FIT_MIN_FILL of the footprint's area;
      * a house for a house, an outbuilding for the rest (`want_house`), and
        for a house never a roof without walls while a closed model fits;
      * the ground under it rises no more than RELIEF_MAX_M
        (`relief(long, short)` gives the rise). On steeper ground it is the
        model of the wanted kind with the least rise that still covers
        FIT_MIN_FILL_LOW of the footprint: smaller, never a garden shed.
    The hash `hv` picks among the FIT_CHOICES closest in area.

    lean (the entity budget is spent): 1 = only the models of the wanted kind
    with the fewest entities inside, 2 = the same of any kind. Both take
    models with walls and may go down to FIT_MIN_FILL_LOW."""
    def size(c):
        return (c["long"] * c["short"]) if c["long"] else area_m2

    def dims(c):
        return (c["long"], c["short"]) if c["long"] else (long_m, short_m)

    def close(c):
        return abs(math.log(size(c) / area_m2))

    grow, pad = (1.0, 0.0) if tight else (FIT_GROW, FIT_PAD_M)
    ok = [c for c in cands if c["long"] is None
          or (c["long"] <= long_m * grow + pad and c["short"] <= short_m * grow + pad)]
    if not ok:
        ok = [min(cands, key=size)]
    rise = {id(c): relief(*dims(c)) for c in ok} if relief is not None else {}

    def wanted(min_fill):
        pool = [c for c in ok if size(c) >= min_fill * area_m2]
        if not pool:
            big = max(size(c) for c in ok)
            pool = [c for c in ok if size(c) >= 0.8 * big]
        if lean < 2:
            houses = [c for c in pool if c["house"] is not False]
            others = [c for c in pool if c["house"] is not True]
            pool = (houses or others) if want_house else (others or houses)
        if want_house or lean:
            pool = [c for c in pool if not c.get("open")] or pool
        if lean:
            low = min(c["nested"] for c in pool)
            pool = [c for c in pool if c["nested"] <= low * 1.25 + 5]
        return pool

    pool = wanted(FIT_MIN_FILL_LOW if lean else FIT_MIN_FILL)
    if rise:
        level = [c for c in pool if rise[id(c)] <= RELIEF_MAX_M]
        if not level:
            pool = wanted(FIT_MIN_FILL_LOW)
            level = [c for c in pool if rise[id(c)] <= RELIEF_MAX_M]
        pool = level or [min(pool, key=lambda c: (round(rise[id(c)], 2), close(c)))]
    pool = sorted(pool, key=close)[:FIT_CHOICES]
    return pool[(hv >> 8) % len(pool)]


def _model_rect(fp, c):
    """The ground a model `c` covers on footprint `fp`: its long x short
    rectangle on the footprint's middle and bearing. None for a model of
    unknown size."""
    if not c["long"]:
        return None
    from shapely.geometry import Polygon
    b = math.radians(fp["bearing"])
    ux, uy = math.sin(b), math.cos(b)
    vx, vy = uy, -ux
    hl, hs = c["long"] / 2.0, c["short"] / 2.0
    return Polygon([(fp["e"] + a * hl * ux + s * hs * vx, fp["n"] + a * hl * uy + s * hs * vy)
                    for a, s in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def _crowding(fps, picks, roads=None, obstacles=None) -> set:
    """The footprints whose model should be fitted again with no room to
    spare: the larger model of every two that share more than OVERLAP_MAX_M2,
    every model that reaches that much farther onto a road than its outline
    does, and every model that shares that much with `obstacles` (a shapely
    geometry: the objects placed by hand, handplaced.py)."""
    from shapely import STRtree
    rects = [_model_rect(fp, c) for fp, c in zip(fps, picks)]
    idx = [i for i, r in enumerate(rects) if r is not None]
    out = set()
    if len(idx) > 1:
        tree = STRtree([rects[i] for i in idx])
        a, b = tree.query([rects[i] for i in idx], predicate="intersects")
        for ia, ib in zip(a, b):
            if ia >= ib:
                continue
            i, j = idx[ia], idx[ib]
            if rects[i].intersection(rects[j]).area > OVERLAP_MAX_M2:
                out.add(i if rects[i].area >= rects[j].area else j)
    if obstacles is not None and not obstacles.is_empty:
        for i in idx:
            if rects[i].intersection(obstacles).area > OVERLAP_MAX_M2:
                out.add(i)
    if roads is not None:
        for i in idx:
            corridor = roads.corridor(rects[i], vehicles=True)
            if corridor is None:
                continue
            on_road = rects[i].intersection(corridor).area
            if on_road > OVERLAP_MAX_M2 and \
                    on_road > fps[i]["poly"].intersection(corridor).area + OVERLAP_MAX_M2:
                out.add(i)
    return out


def _building_row(fp, c, area, reg):
    """The CSV row of footprint `fp` (see building_instances) as model `c`. Of
    the two ways round the hash picks one, unless the slope leaves no door one
    can use (or buries the house) that way and the other way does not."""
    flip = 180.0 if (fp["hash"] >> 16) & 1 else 0.0
    row = _building_row_at(fp, c, area, reg, flip)
    if c["axis"] is None or reg.get("dem") is None or not hasattr(area, "cell_m"):
        return row
    from . import grounding
    if "ground" not in reg:
        reg["ground"] = grounding.sampler(reg["dem"], area)

    def good(r):
        return grounding.door_side(r["prefab"], r["x"], r["z"], r["yaw"], r["scale"], reg["ground"])
    mine = good(row)
    if not all(mine):
        other = _building_row_at(fp, c, area, reg, 180.0 - flip)
        if good(other) > mine:
            return other
    return row


def _building_row_at(fp, c, area, reg, flip):
    left, bottom, _right, _top = area.bounds
    if c["axis"] is None:
        # a model we know nothing about: its long side is taken to lie as the
        # mapping's yaw_offset says, pivot in the middle
        yaw = fp["bearing"] + c["yaw_offset"] * (not _is_placeholder(c["prefab"]))
    else:
        # at yaw 0 a model's +Z points north and +X east
        yaw = fp["bearing"] + (270.0 if c["axis"] == "x" else 0.0) + flip + c["yaw_offset"]
    yaw %= 360.0
    # shift the pivot so the model's middle lands on the footprint's
    r = math.radians(yaw)
    easting = fp["e"] - (c["ox"] * math.cos(r) + c["oz"] * math.sin(r))
    northing = fp["n"] - (-c["ox"] * math.sin(r) + c["oz"] * math.cos(r))
    return {
        "prefab": c["prefab"], "kind": "building",
        "x": easting - left,              # +X east from SW corner
        "z": northing - bottom,           # +Z north from SW corner
        "y": _dem_height(reg, area, easting, northing),
        "yaw": yaw, "scale": c["scale"],
        "area_m2": fp["area_m2"], "bucket": fp["bucket"],
        "model": stockmodels.short_name(c["prefab"]),
        "long_m": c["long"] or fp["long_m"], "short_m": c["short"] or fp["short_m"],
        "bearing": fp["bearing"], "centre": (fp["e"], fp["n"]),
        "nested": c["nested"], "house": c["house"], "poly": fp["poly"],
    }


def building_instances(gdf, area, reg, mapping=None, *, budget=None, exclude=None,
                       dropped=None, roads=None, notes=None, obstacles=None):
    """Turn footprint polygons into placeable instances, one model each.

    Returns a list of dicts: prefab, x, y, z (Enfusion world metres; the model's
    pivot), yaw (deg), scale, area_m2, bucket, model, nested, poly (the
    footprint). Left out, and counted in `dropped` (a dict): footprints off the
    map, under MIN_FOOTPRINT_M2, or touching an `exclude` geometry (a structure
    placed from sites.csv), and the smallest buildings over the entity `budget`
    (None: no limit).

    Over the budget, buildings first take plainer models (see pick_building's
    `lean`). A model that would stand in its neighbour or on a road (`roads`,
    a _Roads) or on one of the `obstacles` (a shapely geometry: the objects
    placed by hand) is fitted again inside its own outline. `notes` (a dict)
    gets the counts: `plainer`, `refitted`."""
    mapping = mapping or DEFAULT_MAPPING
    budget = count_limit(budget, "the building entity budget")      # None: no limit
    dropped = {} if dropped is None else dropped
    notes = {} if notes is None else notes
    town = bool((mapping.get("_settings") or {}).get("town"))
    fps = []
    if gdf is None or len(gdf) == 0:
        return []
    tags = list(gdf["building"]) if "building" in gdf.columns else [None] * len(gdf)
    roles = list(gdf["role"]) if "role" in gdf.columns else [None] * len(gdf)
    heights = list(gdf["height_m"]) if "height_m" in gdf.columns else [None] * len(gdf)
    for geom, tag, role, height in zip(gdf.geometry, tags, roles, heights):
        if geom is None or geom.is_empty:
            continue
        # a MultiPolygon footprint -> use each part
        parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in parts:
            if poly.geom_type != "Polygon" or poly.area <= 0:
                continue
            c = poly.centroid
            if not _on_map(area, c.x, c.y):
                continue
            area_m2 = float(poly.area)   # grid CRS is metric
            if area_m2 < MIN_FOOTPRINT_M2:
                dropped["tiny"] = dropped.get("tiny", 0) + 1
                continue
            if exclude is not None and poly.intersects(exclude):
                dropped["under_a_site"] = dropped.get("under_a_site", 0) + 1
                continue
            long_m, short_m, bearing = _footprint_dims(poly)
            hv = _hash(c.x, c.y)
            house = _house_tag(tag if isinstance(tag, str) else None)
            if house is None:
                house = (hv % 100 < HOUSE_SHARE * 100
                         and HOUSE_AREA_M2[0] <= area_m2 <= HOUSE_AREA_M2[1])
            fps.append({"poly": poly, "e": c.x, "n": c.y, "area_m2": area_m2,
                        "bucket": _bucket_for(area_m2), "long_m": long_m,
                        "short_m": short_m, "bearing": bearing, "hash": hv,
                        "want_house": house})
            if town:
                h = height if isinstance(height, (int, float)) and math.isfinite(height) else None
                fps[-1]["role"] = role if isinstance(role, str) and role else (
                    "outbuilding" if house is False or area_m2 < 30.0 else "house")
                fps[-1]["height_m"] = h

    if town:
        return _town_buildings(fps, area, reg, mapping, budget, dropped, roads, notes)

    cands = {key: _candidates(mapping, key) for _hi, key in SIZE_BUCKETS}

    def choose(fp, lean=0, tight=False):
        return pick_building(
            fp["long_m"], fp["short_m"], fp["area_m2"], cands[fp["bucket"]], fp["hash"],
            fp["want_house"], lean=lean, tight=tight,
            relief=lambda lg, sh: _relief(reg, area, fp["e"], fp["n"], fp["bearing"], lg, sh))

    picks = [choose(fp) for fp in fps]
    lean_of = [0] * len(fps)
    total = sum(c["nested"] for c in picks)
    if budget is None:
        budget = float("inf")
    for stage in (1, 2):
        # over the budget: the models with the most inside them give way
        # first, to the plainest of their kind, then to the plainest at all
        for i in sorted(range(len(fps)), key=lambda i: (-picks[i]["nested"], fps[i]["hash"])):
            if total <= budget:
                break
            plain = choose(fps[i], lean=stage)
            if plain["nested"] < picks[i]["nested"]:
                total += plain["nested"] - picks[i]["nested"]
                picks[i], lean_of[i] = plain, stage
    # a model may be a little larger than its outline, but not into the
    # house next door or onto the road: those are fitted again, twice at most
    tight = set()
    for _round in range(2):
        again = _crowding(fps, picks, roads, obstacles) - tight
        if not again:
            break
        for i in again:
            tight.add(i)
            fitted = choose(fps[i], lean=lean_of[i], tight=True)
            total += fitted["nested"] - picks[i]["nested"]
            picks[i] = fitted
    if any(lean_of):
        notes["plainer"] = sum(1 for v in lean_of if v)
    if tight:
        notes["refitted"] = len(tight)
    keep = [True] * len(fps)
    if total > budget:
        for i in sorted(range(len(fps)), key=lambda i: (fps[i]["area_m2"], fps[i]["hash"])):
            if total <= budget:
                break
            keep[i] = False
            total -= picks[i]["nested"]
            dropped["over_budget"] = dropped.get("over_budget", 0) + 1

    out = []
    for fp, c, k in zip(fps, picks, keep):
        if not k:
            continue
        row = _building_row(fp, c, area, reg)
        left, bottom, _r, _t = area.bounds
        if not _on_map(area, row["x"] + left, row["z"] + bottom):
            dropped["off_map"] = dropped.get("off_map", 0) + 1
            continue
        out.append(row)
    return out


def _town_buildings(fps, area, reg, mapping, budget, dropped, roads, notes):
    """building_instances for a town profile (town.py): a model per outline
    by its role, fitted to the outline, a second one where a long or
    L-shaped outline is left bare. A budget (not "none") leaves the smallest
    out once it is spent."""
    from . import town as _town
    left, bottom, _right, _top = area.bounds
    picks = _town.town_instances(fps, area, reg, mapping, roads=roads, notes=notes)
    rows = []
    for fp, p, part in picks:
        c = p["model"]
        e, n = p["pe"], p["pn"]
        if not _on_map(area, e, n):
            dropped["off_map"] = dropped.get("off_map", 0) + 1
            continue
        rows.append({
            "prefab": c["prefab"], "kind": "building",
            "x": e - left, "z": n - bottom, "y": _dem_height(reg, area, e, n),
            "yaw": p["yaw"], "scale": c["scale"],
            "area_m2": fp["area_m2"], "bucket": fp["bucket"],
            "model": stockmodels.short_name(c["prefab"]),
            "long_m": c["long"], "short_m": c["short"], "bearing": p["brg"],
            "centre": (p["cx"], p["cy"]), "nested": c["nested"], "house": c["house"],
            "poly": fp["poly"] if part == 1 else None, "outline": fp["poly"],
            "role": fp.get("role"), "model_kind": c["kind"], "part": part,
            "iou": p["iou"], "float_m": p["float_m"], "bury_m": p["bury_m"],
            "rect": p["rect"], "members": fp.get("members") if part == 1 else None})
    if budget is not None:
        total = sum(r["nested"] for r in rows)
        if total > budget:
            for r in sorted(rows, key=lambda r: (r["area_m2"], r["part"] == 1, r["x"], r["z"])):
                if total <= budget:
                    break
                r["drop"] = True
                total -= r["nested"]
                dropped["over_budget"] = dropped.get("over_budget", 0) + 1
            rows = [r for r in rows if not r.get("drop")]
    return rows


# ---------------------------------------------------------------------------
# The roads and waterways the objects keep clear of
# ---------------------------------------------------------------------------
class _Roads:
    """The map's road and trail lines (grid CRS) with their widths, to keep
    fences, poles, camp tables and house models off them.

    lines: [(LineString, highway value)]. Widths are the asphalt the game
    draws (roadlayer.drawn_half_width: the generator's RoadWidth, never under
    the class width); foot paths count as roads only where asked."""

    def __init__(self, lines):
        from shapely import STRtree
        from .roadlayer import FOOT_TRAILS, base_class, drawn_half_width, road_stripes
        table = road_stripes(None)
        self.lines, self.half, self.foot = [], [], []
        halves = {}
        for geom, hw in lines or []:
            hw = hw or ""
            if hw not in halves:
                halves[hw] = drawn_half_width(hw, table)
            for ln in _lines_of(geom):
                if ln.length > 0:
                    self.lines.append(ln)
                    self.half.append(halves[hw])
                    self.foot.append(base_class(hw) in FOOT_TRAILS)
        self.tree = STRtree(self.lines) if self.lines else None
        self.widest = max(self.half, default=0.0)

    def __len__(self):
        return len(self.lines)

    def near(self, geom, reach):
        """Indexes of the roads within `reach` + their half width of geom."""
        if self.tree is None:
            return []
        return [int(i) for i in self.tree.query(geom.buffer(reach + self.widest + 0.5))
                if self.lines[i].distance(geom) <= reach + self.half[i]]

    def clear(self, e, n, gap, *, vehicles=False) -> bool:
        """True when a point is at least `gap` off every road's edge."""
        from shapely.geometry import Point
        hits = self.near(Point(e, n), gap)
        return not any(not (vehicles and self.foot[i]) for i in hits)

    def corridor(self, geom, *, vehicles=False, margin=0.0):
        """The road surface near geom as one polygon (None if there is none)."""
        import shapely
        parts = [self.lines[i].buffer(self.half[i] + margin) for i in self.near(geom, margin)
                 if not (vehicles and self.foot[i])]
        return shapely.unary_union(parts) if parts else None

    def on_surface(self, e, n) -> bool:
        """True when a point is on a road's or a trail's surface (within its
        half width of the centreline)."""
        from shapely.geometry import Point
        if self.tree is None:
            return False
        pt = Point(e, n)
        return any(self.lines[int(i)].distance(pt) < self.half[int(i)]
                   for i in self.tree.query(pt.buffer(self.widest + 0.01)))

    def off_surface(self, line, notes=None):
        """`line` (a fence, a wall) with the stretches that run along a road
        moved sideways off it: every point within a road's half width +
        ROAD_SIDE_M of its centreline goes out to that distance, straight
        away from the centreline on the side it is on (a point on the
        centreline: the side most of the line is on). A point that cannot be
        cleared (squeezed between two roads) splits the line there. Returns
        the LineStrings; a line that keeps clear comes back as it is.
        `notes` (a dict) gets `moved_off_road` (points moved)."""
        import shapely
        from shapely.geometry import LineString, Point
        if self.tree is None:
            return [line]
        close = [i for i in self.near(line, ROAD_SIDE_M - 1e-6)]
        if not close:
            return [line]
        near = self.near(line, ROAD_SIDE_M + 2.0 * self.widest + 1.0)
        pts = list(shapely.segmentize(line, 1.0).coords)

        def nearest_point(i, x, y):
            road = self.lines[i]
            p = road.interpolate(road.project(Point(x, y)))
            return p.x, p.y

        side = {}                                    # the line's side of each road
        for i in close:
            road, reach = self.lines[i], self.half[i] + ROAD_SIDE_M
            total = 0.0
            for x, y in pts:
                d = road.project(Point(x, y))
                if road.distance(Point(x, y)) > reach:
                    continue
                a = road.interpolate(max(0.0, d - 0.5))
                b = road.interpolate(min(road.length, d + 0.5))
                px, py = nearest_point(i, x, y)
                total += (b.x - a.x) * (y - py) - (b.y - a.y) * (x - px)
            side[i] = 1.0 if total >= 0 else -1.0

        def worst(x, y):
            """The road the point is deepest inside of (its index, the
            distance wanted), or None."""
            pt, best = Point(x, y), None
            for i in near:
                need = self.half[i] + ROAD_SIDE_M
                short = need - self.lines[i].distance(pt)
                if short > 1e-6 and (best is None or short > best[2]):
                    best = (i, need, short)
            return best

        out, cur, moved = [], [], 0
        for x, y in pts:
            ok, was = True, (x, y)
            for _ in range(4):
                hit = worst(x, y)
                if hit is None:
                    break
                i, need, _short = hit
                px, py = nearest_point(i, x, y)
                dx, dy = x - px, y - py
                dist = math.hypot(dx, dy)
                if dist < 0.05:                      # on the centreline: the line's side
                    road = self.lines[i]
                    d = road.project(Point(px, py))
                    a = road.interpolate(max(0.0, d - 0.5))
                    b = road.interpolate(min(road.length, d + 0.5))
                    tx, ty = b.x - a.x, b.y - a.y
                    tn = math.hypot(tx, ty) or 1.0
                    dx, dy, dist = -ty / tn * side.get(i, 1.0), tx / tn * side.get(i, 1.0), 1.0
                x, y = px + dx / dist * need, py + dy / dist * need
            else:
                ok = worst(x, y) is None
            if not ok:
                if len(cur) >= 2:
                    out.append(cur)
                cur = []
                continue
            if (x, y) != was:
                moved += 1
            cur.append((x, y))
        if len(cur) >= 2:
            out.append(cur)
        if not moved and len(out) == 1:
            return [line]
        if notes is not None and moved:
            notes["moved_off_road"] = notes.get("moved_off_road", 0) + moved
        lines = []
        for c in out:
            ln = LineString(c).simplify(0.05)
            if ln.length > 0:
                lines.append(ln)
        return lines

    def crossings(self, line):
        """Where `line` (a fence, a wall) crosses a road: [(from, to)] in
        metres along the line, each the stretch inside that road's width plus
        ROAD_GAP_M (PATH_GAP_M for a foot path) around the crossing. A fence
        that only runs beside a road is not cut."""
        from shapely.geometry import Point
        out = []
        if self.tree is None:
            return out
        for i in self.tree.query(line, predicate="intersects"):
            i = int(i)
            road = self.lines[i]
            band = road.buffer(self.half[i] + (PATH_GAP_M if self.foot[i] else ROAD_GAP_M))
            for part in _lines_of(line.intersection(band)):
                if part.distance(road) > 1e-6:
                    continue                             # beside the road, not across
                a, b = sorted((line.project(Point(part.coords[0])),
                               line.project(Point(part.coords[-1]))))
                if abs((b - a) - part.length) > 0.5 and a < 1e-6:
                    a, b = b, line.length                # a closed line ends where it starts
                out.append((a, b))
        return out


def _piece_middle(piece):
    """(easting, northing) of the middle of a walk_pieces() piece."""
    e, n, brg, ln = piece
    r = math.radians(brg)
    return e + math.sin(r) * ln / 2.0, n + math.cos(r) * ln / 2.0


def _cut_line(line, spans):
    """`line` without the stretches `spans` ([(from, to)] in metres along it):
    the LineStrings that are left."""
    from shapely.ops import substring
    if not spans:
        return [line]
    out, at = [], 0.0
    for a, b in sorted(spans):
        if a - at > 1e-6:
            out.append(substring(line, at, a))
        at = max(at, b)
    if line.length - at > 1e-6:
        out.append(substring(line, at, line.length))
    return [ln for ln in out if ln.geom_type == "LineString" and ln.length > 0]


def _slope(reg, area, e, n, reach=2.0) -> float:
    """How steep the ground is at a point: rise over run across 2 x reach,
    the steeper of east-west and north-south. 0 without a DEM."""
    if reg.get("dem") is None:
        return 0.0
    h = [_dem_height(reg, area, e + dx, n + dy)
         for dx, dy in ((-reach, 0), (reach, 0), (0, -reach), (0, reach))]
    return max(abs(h[1] - h[0]), abs(h[3] - h[2])) / (2.0 * reach)


# ---------------------------------------------------------------------------
# Pieces along a line (fences, walls, guard rails)
# ---------------------------------------------------------------------------
def _bearing(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _runs(pts, corner_deg):
    """Split a polyline [(e, n, ...), ...] where it turns more than corner_deg."""
    pts = [p for i, p in enumerate(pts)
           if i == 0 or math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1]) > 1e-6]
    if len(pts) < 2:
        return []
    runs, cur = [], [pts[0], pts[1]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        turn = abs((_bearing(c[0] - b[0], c[1] - b[1])
                    - _bearing(b[0] - a[0], b[1] - a[1]) + 180.0) % 360.0 - 180.0)
        if turn > corner_deg:
            runs.append(cur)
            cur = [b]
        cur.append(c)
    runs.append(cur)
    return runs


def walk_pieces(pts, lengths, *, height_at=None, tol=None, max_sag=None,
                corner_deg=CORNER_DEG, min_run=MIN_RUN_M, close_ends=True):
    """Lay pieces of the given lengths end to end along a polyline.

    pts: [(easting, northing), ...] or, with a height per vertex, [(e, n, h), ...].
    Returns [(easting, northing, bearing, length)]: where each piece starts
    (its pivot), the bearing it runs on, and which length it is.

    The line is split into straight runs at turns over corner_deg. Along a
    run, each piece is the longest that still fits before the run's end, under
    which the ground stays within `tol` metres of the straight line between its
    ends (the plugin lies a piece along the slope, BB_Seat.c: on an even slope
    any length fits, over a hump or a hollow only a short one does) and that
    strays no more than `max_sag` from a bending line; otherwise the shortest.
    On a slope a piece covers its length times the cosine of the slope.

    What is left at the run's end is shorter than the shortest piece. One
    more piece closes it when the surplus can be taken up without doubling
    anything: every joint of the run overlaps a little (PIECE_OVERLAP_M at
    most) and the two end pieces reach a little past the run's ends
    (PIECE_OVERHANG of the shortest piece at most). Otherwise the gap stays,
    half of it at each end. `close_ends` off never adds that piece and leaves
    the gap at the far end (guard rails: a rail just stops).

    A run shorter than the shortest piece gets one piece, centred, when it is
    nearly as long as the piece (the same overhang limit), else none: a 2 m
    zig-zag in a wall is not rebuilt from 4 m blocks. Runs under min_run get
    none."""
    import numpy as np
    order = sorted({float(v) for v in lengths if v and v > 0}, reverse=True)
    if not order:
        return []
    shortest = order[-1]
    out = []
    for run in _runs(pts, corner_deg):
        xy = np.asarray([(p[0], p[1]) for p in run], float)
        seg = np.hypot(np.diff(xy[:, 0]), np.diff(xy[:, 1]))
        s = np.concatenate([[0.0], np.cumsum(seg)])
        total = float(s[-1])
        if total < min_run:
            continue
        hv = np.asarray([p[2] for p in run], float) if len(run[0]) > 2 else None

        def at(d):
            return float(np.interp(d, s, xy[:, 0])), float(np.interp(d, s, xy[:, 1]))

        def height(d):
            if hv is not None:
                return float(np.interp(d, s, hv))
            return height_at(*at(d)) if height_at else 0.0

        def covers(d, ln):
            """Metres of the line a piece of length ln laid at d covers."""
            end = min(d + ln, total)
            rise = (height(end) - height(d)) / max(end - d, 1e-6)
            return ln / math.sqrt(1.0 + min(rise * rise, 0.7))

        def fits(d, ln):
            if tol is not None:
                a, b = height(d), height(d + ln)
                if any(abs(height(d + t * ln) - a - t * (b - a)) > tol for t in (0.25, 0.5, 0.75)):
                    return False
            if max_sag is not None:
                (ax, ay), (bx, by) = at(d), at(d + ln)
                inside = (s > d) & (s < d + ln)
                if inside.any():
                    px, py = xy[inside, 0] - ax, xy[inside, 1] - ay
                    off = np.abs(px * (by - ay) - py * (bx - ax)) / max(ln, 1e-6)
                    if off.max() > max_sag:
                        return False
            return True

        def beyond(d):
            """at(d), also a little before the run's start and past its end
            (straight on along the first and the last segment)."""
            if 0.0 <= d <= total:
                return at(d)
            i, j, over = (0, 1, d) if d < 0.0 else (-1, -2, d - total)
            (px, py), (qx, qy) = xy[i], xy[j]
            n = math.hypot(qx - px, qy - py) or 1.0
            k = over / n if d < 0.0 else -over / n
            return float(px + (qx - px) * k), float(py + (qy - py) * k)

        hang = PIECE_OVERHANG * shortest
        laid = []                                # (distance along the run, length)
        d = 0.0
        while total - d >= covers(d, shortest) - 1e-3:
            for ln in order:
                if d + covers(d, ln) > total + 0.01:
                    continue
                if ln == shortest or fits(d, ln):
                    laid.append((d, ln))
                    d += covers(d, ln)
                    break
        left = total - d                         # under one shortest piece
        lap, shift = 0.0, 0.0
        if left > RUN_END_GAP_M:
            surplus = shortest - left            # what one more piece is too long by
            joints = len(laid)
            lap = min(PIECE_OVERLAP_M, surplus / joints) if joints else 0.0
            over = surplus - lap * joints        # what still pokes past the ends
            if close_ends and over <= 2.0 * hang + 1e-6:
                laid.append((d, shortest))
                shift = -over / 2.0
            else:
                lap = 0.0
                shift = left / 2.0 if close_ends else 0.0
        for i, (d, ln) in enumerate(laid):
            a = d + shift - lap * i
            (ax, ay), (bx, by) = beyond(a), beyond(a + ln)
            out.append((ax, ay, _bearing(bx - ax, by - ay), ln))
    return out


def _lines_of(geom):
    """The LineStrings of a geometry. A closed barrier that came as an area
    gives its outline."""
    from shapely.geometry import LineString
    if geom is None or geom.is_empty:
        return []
    t = geom.geom_type
    if t == "LineString":
        return [geom]
    if t == "Polygon":
        return [LineString(geom.exterior.coords)]
    if hasattr(geom, "geoms"):
        return [ln for g in geom.geoms for ln in _lines_of(g)]
    return []


def _entry_pieces(entry, default_len=3.0):
    """[(prefab, length m)] of a line class's mapping entry: "prefab" (one or a
    list) with "lengths_m" (one per prefab), or "spacing_m" for all of them."""
    models = _models(entry)
    lengths = (entry or {}).get("lengths_m")
    if not isinstance(lengths, (list, tuple)) or len(lengths) != len(models):
        lengths = [float((entry or {}).get("spacing_m", default_len) or default_len)] * len(models)
    return [(p, float(ln)) for p, ln in zip(models, lengths) if float(ln) > 0]


def piece_rows(pieces, entry, kind, area, reg, *, heights=False):
    """CSV rows for walk_pieces() output: the model of each piece's length
    (the hash picks among look-alikes), yaw = bearing + the entry's yaw_offset."""
    left, bottom, _r, _t = area.bounds
    by_len = {}
    for prefab, ln in _entry_pieces(entry):
        by_len.setdefault(ln, []).append(prefab)
    yaw_off = float((entry or {}).get("yaw_offset", 0.0))
    scale = float((entry or {}).get("scale", 1.0))
    rows = []
    for e, n, brg, ln in pieces:
        if not _on_map(area, e, n):
            continue
        opts = by_len[ln]
        prefab = opts[_hash(e, n) % len(opts)]
        rows.append({"prefab": prefab, "kind": kind, "x": e - left, "z": n - bottom,
                     "y": _dem_height(reg, area, e, n),
                     "yaw": (brg + yaw_off * (not _is_placeholder(prefab))) % 360.0,
                     "scale": scale, "length_m": ln})
    return rows


def _cap_lines(per_line, cap, near):
    """Keep whole lines up to `cap` pieces: those nearest a `near` point first
    (buildings: a fence by a house is seen, one on a far ridge is not), the
    longest first when there are no points."""
    if cap is None or sum(len(r) for _g, r in per_line) <= cap:
        return per_line
    if near:
        from shapely import STRtree
        from shapely.geometry import Point
        tree = STRtree([Point(p) for p in near])
        key = [float(tree.query_nearest(g, return_distance=True)[1][0]) for g, _r in per_line]
    else:
        key = [-g.length for g, _r in per_line]
    out, used = [], 0
    for i in sorted(range(len(per_line)), key=lambda i: key[i]):
        if used + len(per_line[i][1]) > cap:
            continue
        used += len(per_line[i][1])
        out.append(per_line[i])
    return out


def line_instances(gdf, area, reg, entry, *, kind, cap=None, near=None, roads=None,
                   notes=None):
    """Fence or wall pieces along each line of gdf (see walk_pieces), clipped
    to the map and held to `cap` pieces (the entry's "max" when it has one;
    None: no limit).

    roads (a _Roads): a line is opened where it crosses a road or trail, as
    wide as the road plus a margin, so a mapped gate or cattle grid does not
    become a fence across the road. A stretch that runs along a road on its
    surface is moved sideways off it (_Roads.off_surface: half the road
    width + ROAD_SIDE_M from the centreline), and a piece whose middle is
    still on a road is left out. `notes` (a dict) gets `road_gaps`,
    `moved_off_road` (line points moved), `dropped_on_road` and
    `left_out_cap` (pieces the cap left out)."""
    from shapely.geometry import box
    if gdf is None or len(gdf) == 0:
        return []
    pieces = _entry_pieces(entry)
    if not pieces:
        return []
    cap = count_limit((entry or {}).get("max", cap), f'the "max" of {kind}')
    if cap == 0:
        return []                                # "max": 0 turns the class off
    tol = (entry or {}).get("slope_tol_m")
    inside = box(*area.bounds)
    per_line = []
    gaps = on_road = 0
    moved = {}
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        rows = []
        for ln in _lines_of(geom.intersection(inside)):
            spans = roads.crossings(ln) if roads is not None and len(roads) else []
            gaps += len(spans)
            parts = _cut_line(ln, spans)
            if roads is not None and len(roads):
                # a stretch along a road: moved off its surface
                parts = [q for part in parts for q in roads.off_surface(part, notes=moved)]
            for part in parts:
                got = walk_pieces(list(part.coords), [l for _p, l in pieces], tol=tol,
                                  height_at=lambda e, n: _dem_height(reg, area, e, n))
                if roads is not None and len(roads):
                    keep = [p for p in got if not roads.on_surface(*_piece_middle(p))]
                    on_road += len(got) - len(keep)
                    got = keep
                rows += piece_rows(got, entry, kind, area, reg)
        if rows:
            per_line.append((geom, rows))
    kept = [r for _g, rows in _cap_lines(per_line, cap, near) for r in rows]
    if notes is not None:
        if gaps:
            notes["road_gaps"] = notes.get("road_gaps", 0) + gaps
        if moved:
            notes["moved_off_road"] = notes.get("moved_off_road", 0) + moved["moved_off_road"]
        if on_road:
            notes["dropped_on_road"] = notes.get("dropped_on_road", 0) + on_road
        over = sum(len(rows) for _g, rows in per_line) - len(kept)
        if over:
            notes["left_out_cap"] = notes.get("left_out_cap", 0) + over
    return kept


def _sample_line_points(line, spacing):
    """Walk a LineString, yielding (easting, northing, yaw_deg) every `spacing`
    metres. Yaw is the local segment bearing (clockwise from north)."""
    out = []
    length = line.length
    if length <= 0 or spacing <= 0:
        return out
    step = min(spacing, max(0.5, length))
    d = 0.0
    while d <= length + 1e-6:
        p = line.interpolate(d)
        ahead = line.interpolate(min(d + min(step, 1.0), length))
        dx, dy = ahead.x - p.x, ahead.y - p.y
        if dx == 0 and dy == 0:   # at the end: look backward instead
            back = line.interpolate(max(d - 1.0, 0.0))
            dx, dy = p.x - back.x, p.y - back.y
        yaw = math.degrees(math.atan2(dx, dy)) % 360.0
        out.append((p.x, p.y, yaw))
        d += spacing
    return out


def linear_instances(gdf, area, reg, *, kind, prefab, spacing,
                     yaw_offset=0.0, scale=1.0):
    """Stamp a prefab every `spacing` m along each line feature (features.py
    plants tree rows with it; fences and walls use line_instances)."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
        for ln in parts:
            for ex, ny, yaw in _sample_line_points(ln, spacing):
                if not _on_map(area, ex, ny):
                    continue
                out.append({
                    "prefab": prefab, "kind": kind,
                    "x": ex - left, "z": ny - bottom,
                    "y": _dem_height(reg, area, ex, ny),
                    "yaw": (yaw + yaw_offset) % 360.0, "scale": scale,
                })
    return out


def point_instances(gdf, area, reg, *, kind, prefab, yaw_offset=0.0, scale=1.0):
    """One prefab per point feature. Yaw = yaw_offset."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty or geom.geom_type != "Point":
            continue
        if not _on_map(area, geom.x, geom.y):
            continue
        out.append({
            "prefab": prefab, "kind": kind,
            "x": geom.x - left, "z": geom.y - bottom,
            "y": _dem_height(reg, area, geom.x, geom.y),
            "yaw": yaw_offset % 360.0, "scale": scale,
        })
    return out


# ---------------------------------------------------------------------------
# Power lines
# ---------------------------------------------------------------------------
def pole_stations(line, anchors, spacing, corner_deg=CORNER_DEG):
    """Distances along `line` (a LineString) where its poles stand.

    `anchors` are the distances of the poles mapped on it: each keeps its
    place, and the gaps between them (and to the line's ends) are filled
    evenly, about `spacing` apart. A line with no mapped pole gets one at each
    end and at each corner over corner_deg, filled the same way."""
    total = line.length
    if total <= 0:
        return []
    marks = sorted(d for d in anchors if 0.0 <= d <= total)
    mapped = bool(marks)
    if not mapped:
        pts = list(line.coords)
        d = 0.0
        for a, b, c in zip(pts, pts[1:], pts[2:]):
            d += math.hypot(b[0] - a[0], b[1] - a[1])
            turn = abs((_bearing(c[0] - b[0], c[1] - b[1])
                        - _bearing(b[0] - a[0], b[1] - a[1]) + 180.0) % 360.0 - 180.0)
            if turn > corner_deg:
                marks.append(d)
    # the line's ends, unless a mapped pole is within half a span of them (a
    # line drawn a little past its last pole, or cut by the map edge)
    if not mapped or marks[0] > 0.5 * spacing:
        marks.insert(0, 0.0)
    if not mapped or total - marks[-1] > 0.5 * spacing:
        marks.append(total)
    out = [marks[0]]
    for a, b in zip(marks, marks[1:]):
        gap = b - a
        if gap < 1.0:
            continue
        k = max(1, round(gap / spacing))
        out += [a + gap * i / k for i in range(1, k + 1)]
    return out


def power_instances(lines, nodes, area, reg, mapping, *, cap=None, roads=None, notes=None):
    """Poles for mapped power lines and loose poles.

    lines: gdf of lines with `kind` (line | minor_line); nodes: gdf of points
    with `kind` (pole | tower). Returns (line poles, loose poles, splines):
    rows for powerlines.csv, rows for powertowers.csv (mapped poles that are on
    no line), and per line the spline for a wire generator
    {"key", "generator", "pts": [(easting, northing), ...]}.

    A line's poles use `power_pole`; a minor_line `power_pole_minor`; a line
    with a mapped tower on it `power_tower`. Ways of one kind that meet end to
    end are laid as one line, and two poles closer than POLE_SAME_M are one
    (the mapped one, else the larger model, stays): OSM splits a power line
    into many ways that share their end poles.

    cap: poles of the whole map, lines and loose together (default: the
    power_poles limit of the mapping, else none). Over it the filled-in spans
    widen, then every k-th pole is kept. A filled-in pole that would stand on
    a road (`roads`, a _Roads) slides along its line until it is clear.
    `notes` (a dict) gets `left_out` and `moved_off_road`."""
    import shapely
    from shapely import STRtree
    from shapely.geometry import box
    notes = {} if notes is None else notes
    if cap is None:
        cap = limit_of(mapping, "power_poles")
    left, bottom, _r, _t = area.bounds
    inside = box(*area.bounds)
    by_kind = {}
    if lines is not None and len(lines):
        kinds = list(lines["kind"]) if "kind" in lines.columns else ["line"] * len(lines)
        for geom, kind in zip(lines.geometry, kinds):
            if geom is None or geom.is_empty:
                continue
            kind = kind if isinstance(kind, str) else "line"
            by_kind.setdefault(kind, []).extend(_lines_of(geom.intersection(inside)))
    parts = []                                   # (LineString, kind)
    for kind in sorted(by_kind):
        merged = shapely.line_merge(shapely.unary_union(by_kind[kind]))
        for ln in _lines_of(merged):
            if ln.length > 1.0:
                parts.append((ln, kind))
    on = [[] for _ in parts]                     # per part: (distance along, node kind)
    loose = []
    if nodes is not None and len(nodes):
        tree = STRtree([p for p, _k in parts]) if parts else None
        kinds = list(nodes["kind"]) if "kind" in nodes.columns else ["pole"] * len(nodes)
        for geom, kind in zip(nodes.geometry, kinds):
            if geom is None or geom.is_empty or geom.geom_type != "Point":
                continue
            kind = kind if isinstance(kind, str) else "pole"
            hit = False
            if tree is not None:
                # every line it stands on: a pole two ways (or circuits) share
                for i in tree.query(geom.buffer(POLE_ON_LINE_M)):
                    i = int(i)
                    if parts[i][0].distance(geom) <= POLE_ON_LINE_M:
                        on[i].append((parts[i][0].project(geom), kind))
                        hit = True
            if not hit:
                loose.append((geom, kind))

    def entry_for(key):
        e = mapping.get(key) or {}
        return e, (_models(e) or [f"PLACEHOLDER_{key.upper()}"])

    def row(e, n, yaw, key):
        entry, models = entry_for(key)
        prefab = models[_hash(e, n) % len(models)]
        return {"prefab": prefab, "kind": "powerline", "x": e - left, "z": n - bottom,
                "y": _dem_height(reg, area, e, n),
                "yaw": (yaw + float(entry.get("yaw_offset", 0.0))
                        * (not _is_placeholder(prefab))) % 360.0,
                "scale": float(entry.get("scale", 1.0))}

    rank = {"power_tower": 0, "power_pole": 1, "power_pole_minor": 2}

    def clear_spot(ln, d):
        """d, or the nearest distance along ln within POLE_SLIDE_M whose
        point is clear of the roads; None when there is none."""
        for step in range(int(POLE_SLIDE_M) + 1):
            for s in ((0.0,) if step == 0 else (step, -step)):
                dd = d + s
                if 0.0 <= dd <= ln.length:
                    p = ln.interpolate(dd)
                    if roads.clear(p.x, p.y, POLE_ROAD_GAP_M):
                        return dd
        return None

    def lay(widen):
        cands, splines, moved = [], [], 0      # (rank, not mapped, part, order, e, n, yaw, key)
        for pi, ((ln, kind), marks) in enumerate(zip(parts, on)):
            key = ("power_pole_minor" if kind == "minor_line"
                   else "power_tower" if any(k == "tower" for _d, k in marks)
                   else "power_pole")
            entry, _models_ = entry_for(key)
            spacing = float(entry.get("spacing_m", 50.0) or 50.0) * widen
            anchors = [d for d, _k in marks]
            for j, d in enumerate(pole_stations(ln, anchors, spacing)):
                mapped = any(abs(d - a) < 1e-6 for a in anchors)
                if not mapped and roads is not None and len(roads):
                    dd = clear_spot(ln, d)
                    if dd is not None and dd != d:
                        moved += 1
                        d = dd
                p = ln.interpolate(d)
                a = ln.interpolate(max(d - 1.0, 0.0))
                b = ln.interpolate(min(d + 1.0, ln.length))
                if _on_map(area, p.x, p.y):
                    cands.append((rank[key], not mapped, pi, j, p.x, p.y,
                                  _bearing(b.x - a.x, b.y - a.y), key))
            splines.append({"key": key, "generator": entry.get("wire_generator", ""),
                            "pts": [(float(x), float(y)) for x, y in ln.coords]})
        # one pole per spot: mapped ones first, then the larger model
        kept, grid = [], {}
        for c in sorted(cands, key=lambda c: (c[1], c[0], c[2], c[3])):
            gx, gy = int(c[4] // POLE_SAME_M), int(c[5] // POLE_SAME_M)
            if any(math.hypot(c[4] - q[4], c[5] - q[5]) < POLE_SAME_M
                   for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                   for q in grid.get((gx + dx, gy + dy), ())):
                continue
            grid.setdefault((gx, gy), []).append(c)
            kept.append(c)
        kept.sort(key=lambda c: (c[2], c[3]))   # along each line, in order
        return kept, splines, moved

    loose_rows = []
    for geom, kind in loose:
        if _on_map(area, geom.x, geom.y):
            r = row(geom.x, geom.y, 0.0, "power_tower" if kind == "tower" else "power_pole")
            r["kind"] = "powertower"
            loose_rows.append(r)
    widen = 1.0
    kept, splines, moved = lay(widen)
    while cap and len(kept) + len(loose_rows) > cap and widen < 8.0:
        widen *= 1.25                            # too many: wider spans everywhere
        kept, splines, moved = lay(widen)
    before = len(kept) + len(loose_rows)
    if cap is not None and before > cap:
        # mapped poles alone pass the cap: every k-th pole of each line (its
        # ends stay) and of the loose ones
        k = math.ceil(before / max(cap, 1)) if cap > 0 else 0
        thin = []
        if k:
            for pi in sorted({c[2] for c in kept}):
                line = [c for c in kept if c[2] == pi]
                thin += [c for i, c in enumerate(line) if i % k == 0 or i == len(line) - 1]
            loose_rows = [r for i, r in enumerate(loose_rows) if i % k == 0]
        kept = thin
        over = len(kept) + len(loose_rows) - cap
        if over > 0:                             # the line ends kept too many
            loose_rows = loose_rows[:max(0, len(loose_rows) - over)]
            over = len(kept) + len(loose_rows) - cap
            if over > 0:
                kept = kept[:len(kept) - over]
        notes["left_out"] = before - len(kept) - len(loose_rows)
    if moved:
        notes["moved_off_road"] = moved
    rows = [row(c[4], c[5], c[6], c[7]) for c in kept]
    return rows, loose_rows, splines


POWER_LAYER = "powerlines.layer"
_POWER_HEADER = (
    "// Power lines for the Arma Reforger World Editor: one spline per mapped\n"
    "// line, in local metres from the map SW corner (+X east, +Z north). The\n"
    "// power line generator named after `fq:`, dragged onto a spline as its\n"
    "// child, sets the poles and strings the wires. A trial: the build script\n"
    "// does not import this file yet. Written only with\n"
    "// output.objects.power_wires: true; the poles of these lines are then\n"
    "// not in objects/powerlines.csv.\n"
)
POWER_SPLINE_SEG_M = 25.0     # a spline bows between far points; this keeps it on the line


def write_power_layer(splines, area, reg, path) -> int:
    """Write powerlines.layer (see _POWER_HEADER) in roads.layer's format;
    removes a stale one when there is nothing to write. Returns the splines
    written. Splines whose class names no generator are left out."""
    import shapely
    from shapely.geometry import LineString
    left, bottom, _r, _t = area.bounds
    ents = []
    for sp in splines:
        if not sp.get("generator") or len(sp["pts"]) < 2:
            continue
        ln = shapely.segmentize(LineString(sp["pts"]), POWER_SPLINE_SEG_M)
        pts = [(e - left, _dem_height(reg, area, e, n), n - bottom) for e, n in ln.coords]
        o = pts[0]
        body = [f'SplineShapeEntity Road_Power_{len(ents) + 1} {{ // power line | '
                f'fq: {sp["generator"]}',
                f' coords {o[0]:.3f} {o[1]:.3f} {o[2]:.3f}', ' Points {']
        for j, p in enumerate(pts):
            body.append(f'  ShapePoint sp_{j} {{\n   Position {p[0] - o[0]:.3f} '
                        f'{p[1] - o[1]:.3f} {p[2] - o[2]:.3f}\n  }}')
        body += [' }', '}']
        ents.append("\n".join(body))
    if not ents:
        if os.path.exists(path):
            os.remove(path)
        return 0
    with open(path, "w") as f:
        f.write(_POWER_HEADER + "\n" + "\n".join(ents) + "\n")
    return len(ents)


# ---------------------------------------------------------------------------
# Sites: single structures and camp furniture
# ---------------------------------------------------------------------------
def _camp_spots(poly, n, hv, ok=None):
    """Up to n points inside a camp ground, at least 10 m apart, the same on
    every run. `ok(e, n)` (optional) turns a spot down (a road, a slope,
    water)."""
    import numpy as np
    from shapely.geometry import Point
    rng = np.random.default_rng(hv)
    inner = poly.buffer(-3.0)
    if inner.is_empty:
        inner = poly
    x0, y0, x1, y1 = inner.bounds
    out = []
    for _ in range(300):
        if len(out) >= n:
            break
        p = (float(rng.uniform(x0, x1)), float(rng.uniform(y0, y1)))
        if inner.contains(Point(p)) and all(math.hypot(p[0] - q[0], p[1] - q[1]) >= 10.0
                                            for q in out) and (ok is None or ok(*p)):
            out.append(p)
    if not out:
        rp = poly.representative_point()
        if ok is None or ok(rp.x, rp.y):
            out.append((rp.x, rp.y))
    return out


def _tank_key(width):
    """The tank model of a tank this wide (m)."""
    return ("storage_tank_small" if width < TANK_SMALL_M else
            "storage_tank" if width < TANK_LARGE_M else "storage_tank_large")


def site_instances(sites, area, reg, mapping, *, buildings=None, cap=None, roads=None,
                   waters=None, notes=None):
    """Rows for objects/sites.csv from the mapped sites (geometry + `kind`).

    Returns (rows, structures): `structures` are the geometries of the placed
    lighthouse, water towers, tanks and masts, so the building outline mapped
    under one is not also given a house. `buildings` (footprint geometries):
    a toilet or picnic table mapped inside one is the building itself and is
    left out. Guard rails are not placed here (guardrails.py).

    A structure of the same kind as one already placed and closer than the
    model's width (stockmodels.SITE_WIDTH_M) is the same one mapped twice.
    A tank takes the model of its mapped width: an outline's, or for a point
    inside a building outline that outline's; a point alone is a small
    storage tank or a middle water tank.

    Camp and picnic sites get a picnic table per CAMP_SET_M2 (and a fire only
    when the mapping has a "fireplace" entry). A table keeps CAMP_ROAD_GAP_M
    off the roads (`roads`, a _Roads), CAMP_WATER_GAP_M off the waterways
    (`waters`, a geometry) and stands on ground no steeper than
    CAMP_SLOPE_MAX; a camp site mapped as a point is moved up to
    CAMP_SHIFT_M for it, else left out. `notes` (a dict) gets `camp_moved`,
    `camp_left_out`. cap: rows per map, and the mapping's camp_tables limit:
    tables per camp ground (None: no limit)."""
    import shapely
    from shapely import STRtree
    from shapely.geometry import Point
    notes = {} if notes is None else notes
    cap = limit_of(mapping, "sites") if cap is None else cap
    camp_max = limit_of(mapping, "camp_tables")
    left, bottom, _r, _t = area.bounds
    rows, structures, seen = [], [], []
    if sites is None or len(sites) == 0:
        return rows, structures
    blist = [g for g in (buildings if buildings is not None else []) if g is not None]
    btree = STRtree(blist) if blist else None
    footprints = shapely.unary_union(blist) if blist else None

    def building_at(pt):
        if btree is None:
            return None
        for i in btree.query(pt, predicate="intersects"):
            return blist[int(i)]
        return None

    def put(key, e, n, yaw=None):
        entry = mapping.get(key) or {}
        models = _models(entry)
        if not models or not _on_map(area, e, n):
            return False
        prefab = models[_hash(e, n, key) % len(models)]
        if yaw is None:
            yaw = float(_hash(e, n, "yaw") % 360)
        rows.append({"prefab": prefab, "kind": "sites", "site": key,
                     "x": e - left, "z": n - bottom, "y": _dem_height(reg, area, e, n),
                     "yaw": (yaw + float(entry.get("yaw_offset", 0.0))) % 360.0,
                     "scale": float(entry.get("scale", 1.0))})
        return True

    def camp_ok(e, n):
        if roads is not None and len(roads) and not roads.clear(e, n, CAMP_ROAD_GAP_M):
            return False
        if waters is not None and not waters.is_empty and \
                waters.distance(Point(e, n)) < CAMP_WATER_GAP_M:
            return False
        return _slope(reg, area, e, n) <= CAMP_SLOPE_MAX

    def camp_set(e, n):
        put("picnic_table", e, n)
        r = math.radians(_hash(e, n, "fire") % 360)
        put("fireplace", e + 2.5 * math.sin(r), n + 2.5 * math.cos(r))

    def bump(key):
        notes[key] = notes.get(key, 0) + 1

    # areas before points: a tank drawn as an outline and again as a point is one tank
    order = sorted(range(len(sites)), key=lambda i: sites.geometry.iloc[i].geom_type == "Point")
    kinds = list(sites["kind"])
    tables = [sites.geometry.iloc[i] for i in order if kinds[i] == "picnic_table"]
    for i in order:
        geom, kind = sites.geometry.iloc[i], kinds[i]
        if geom is None or geom.is_empty or kind == "guard_rail":
            continue
        c = geom.centroid
        if kind in SITE_STRUCTURES:
            point = geom.geom_type == "Point"
            shape = geom
            if kind in ("storage_tank", "water_tank"):
                if point:
                    under = building_at(geom)
                    if under is not None:
                        shape = under            # sized by the outline it stands in
                if shape.geom_type == "Point":
                    key = "storage_tank_small" if kind == "storage_tank" else "storage_tank"
                else:
                    key = _tank_key(_footprint_dims(shape)[1])
            else:
                key = kind
            width = stockmodels.SITE_WIDTH_M.get(key, 3.0)
            group = "tank" if key.startswith("storage_tank") else kind
            # mapped twice (an outline and a point on it, or two points), or
            # standing in one already placed
            if any(g == group and (shape.distance(s) < 3.0 if point or s.geom_type == "Point"
                                   else shape.intersects(s))
                   or g == group and c.distance(s.centroid) < max(width, w)
                   for g, s, w in seen):
                continue
            if put(key, c.x, c.y, yaw=0.0 if kind == "lighthouse" else None):
                seen.append((group, shape, width))
                structures.append(shape if shape.geom_type != "Point" else shape.buffer(2.0))
        elif kind in ("toilet", "picnic_table"):
            if geom.geom_type != "Point":
                continue                 # an outline: buildings.csv has it
            if footprints is not None and footprints.contains(geom):
                continue
            put(kind, c.x, c.y)
        elif kind in ("camp_site", "picnic_site"):
            if geom.geom_type == "Point":
                spots = [(c.x, c.y)] + [
                    (c.x + d * math.sin(math.radians(a)), c.y + d * math.cos(math.radians(a)))
                    for d in CAMP_SHIFT_M for a in range(0, 360, 45)]
                spot = next((p for p in spots if camp_ok(*p)), None)
                if spot is None:
                    bump("camp_left_out")
                    continue
                if spot != (c.x, c.y):
                    bump("camp_moved")
                camp_set(*spot)
                continue
            if any(geom.contains(t.centroid) for t in tables):
                continue                 # its tables are mapped one by one
            for poly in (geom.geoms if hasattr(geom, "geoms") else [geom]):
                if poly.geom_type != "Polygon":
                    continue
                n_sets = max(1, round(poly.area / CAMP_SET_M2))
                n_sets = n_sets if camp_max is None else min(camp_max, n_sets)
                pc = poly.centroid
                spots = _camp_spots(poly, n_sets, _hash(pc.x, pc.y), ok=camp_ok)
                if not spots:
                    bump("camp_left_out")
                for e, n in spots:
                    camp_set(e, n)
    if cap is not None and len(rows) > cap:
        notes["left_out"] = len(rows) - cap
        rows = rows[:cap]
    return rows, structures


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def write_object_csv(instances, path):
    """Write the Object Import Tool CSV (Euler layout, space-separated).

    Row: "prefab" PosX PosY PosZ Yaw Pitch Roll Scale  (Pitch=Roll=0), and
    the metres over the ground (under it: negative) of an instance with "dy".
    A file that already holds exactly these rows is not touched, so its time
    stays and a stopped Workbench build of the bundle can still be resumed."""
    if isinstance(instances, ObjectRows):
        text = "".join(instances.csv_chunks())
        _write_if_changed(path, text)
        return path
    text = "".join(f'"{it["prefab"]}" '
                   f'{it["x"]:.3f} {it["y"]:.3f} {it["z"]:.3f} '
                   f'{it["yaw"]:.3f} 0 0 {it["scale"]:g}'
                   + (f' {it["dy"]:.2f}' if it.get("dy") is not None else "") + "\n" for it in instances)
    _write_if_changed(path, text)
    return path


def _csv_rows(path) -> int:
    """How many object rows a CSV holds (0 if it is missing)."""
    try:
        with open(path) as f:
            return sum(1 for line in f if line.startswith('"'))
    except OSError:
        return 0


def _footprints(gdf, area):
    """Every footprint polygon whose middle is on the map, MultiPolygons split,
    with its `building` tag: what buildings.geojson holds and a re-pick reads."""
    import geopandas as gpd
    polys, tags = [], []
    extra = {}                     # a town source's role and height_m (town.py)
    if gdf is not None and len(gdf):
        col = list(gdf["building"]) if "building" in gdf.columns else [None] * len(gdf)
        more = {k: list(gdf[k]) for k in ("role", "height_m") if k in gdf.columns}
        extra = {k: [] for k in more}
        for i, (geom, tag) in enumerate(zip(gdf.geometry, col)):
            if geom is None or geom.is_empty:
                continue
            for poly in (geom.geoms if geom.geom_type == "MultiPolygon" else [geom]):
                if poly.geom_type != "Polygon" or poly.area <= 0:
                    continue
                c = poly.centroid
                if _on_map(area, c.x, c.y):
                    polys.append(poly)
                    tags.append(tag if isinstance(tag, str) else None)
                    for k, v in more.items():
                        x = v[i]
                        if k == "role":
                            x = x if isinstance(x, str) and x else None
                        else:
                            x = float(x) if isinstance(x, (int, float)) and math.isfinite(x) else None
                        extra[k].append(x)
    return gpd.GeoDataFrame({"building": tags, **extra}, geometry=polys, crs=area.crs)


TOWN_KEEPOUT_FILE = "town_keepout.json"


def _model_footprints(instances) -> list:
    """The ground each placed building model covers (grid CRS polygons): a
    town row's model rectangle (town.py), else the outline it was fitted to."""
    out = []
    for it in instances or ():
        g = it.get("rect")
        if g is None:
            g = it.get("poly")
        if g is not None and not g.is_empty:
            out.append(g)
    return out


def write_town_keepout(binst, garden_rows, area, path):
    """objects/town_keepout.json, for the town's trees and garden shrubs
    (towngreen.py, bundle_trees): in local metres (SW corner 0,0) the placed
    model rectangles of a town pick ("models", corner rings), the garden wall
    and fence pieces as laid ("lines", [x0, z0, x1, z1]) and the hedge bushes
    ("hedges", [x, z]) of output.objects.streetscape. Written only for a map
    with a town pick or a streetscape (else removed): returns the path or None."""
    rects = [it["rect"] for it in binst or () if it.get("rect") is not None]
    if not rects and not garden_rows:
        if os.path.exists(path):
            os.remove(path)
        return None
    left, bottom, _r, _t = area.bounds
    models = [[[round(x - left, 2), round(y - bottom, 2)] for x, y in g.exterior.coords]
              for g in rects if g.geom_type == "Polygon"]
    lines = [[round(v, 2) for v in r["seg"]] for r in garden_rows if r.get("seg")]
    hedges = [[round(r["x"], 2), round(r["z"], 2)] for r in garden_rows
              if r.get("garden") and not r.get("seg")]
    _write_if_changed(path, json.dumps({"models": models, "lines": lines, "hedges": hedges},
                                       separators=(",", ":")) + "\n")
    return path


def read_town_keepout(odir) -> dict:
    """objects/town_keepout.json as shapely geometry in local metres:
    {"models": [Polygon], "lines": [LineString], "hedges": (k, 2) array};
    empty lists when the file is missing."""
    import numpy as np
    from shapely.geometry import LineString, Polygon
    out = {"models": [], "lines": [], "hedges": np.zeros((0, 2))}
    p = os.path.join(odir, TOWN_KEEPOUT_FILE)
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    out["models"] = [Polygon(r) for r in d.get("models") or () if len(r) >= 4]
    out["lines"] = [LineString([(a, b), (c, e)]) for a, b, c, e in d.get("lines") or ()]
    h = np.asarray(d.get("hedges") or [], "float64")
    out["hedges"] = h.reshape(-1, 2)
    return out


def write_objects_geojson(footprints, instances, path):
    """Write the footprints as WGS84 GeoJSON. Each carries its own placement:
    the model chosen for it and where its pivot went, or placed = false."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if footprints is None or len(footprints) == 0:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    by_poly = {}
    for it in instances:
        if it.get("poly") is not None:
            by_poly[it["poly"].wkb] = it
            for m in it.get("members") or ():  # a town footprint of two outlines (town.py)
                by_poly[m.wkb] = it
    keep = [k for k in ("building", "role", "height_m") if k in footprints.columns]
    g = footprints[keep + ["geometry"]].copy()
    hit = [by_poly.get(p.wkb) for p in g.geometry]
    g["obj_class"] = "building"
    g["placed"] = [it is not None for it in hit]
    g["bucket"] = [it["bucket"] if it else None for it in hit]
    g["area_m2"] = [round(p.area, 1) for p in g.geometry]
    g["model"] = [it["model"] if it else None for it in hit]
    g["yaw"] = [round(it["yaw"], 2) if it else None for it in hit]
    g["world_x"] = [round(it["x"], 2) if it else None for it in hit]
    g["world_z"] = [round(it["z"], 2) if it else None for it in hit]
    second = {it["outline"].wkb: it for it in instances
              if it.get("part") == 2 and it.get("outline") is not None}
    if second:                         # a town outline's second model (town.py)
        g["model2"] = [second[p.wkb]["model"] if p.wkb in second else None
                       for p in g.geometry]
    _geojson_if_changed(g.to_crs("EPSG:4326"), path)
    return path


def write_vectors_geojson(layers, path):
    """Write the source lines/points as one WGS84 GeoJSON, class-tagged.

    `layers` is a list of (obj_class, gdf); a gdf's `kind` column is kept.
    Empty or None gdfs are skipped."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import geopandas as gpd
    import pandas as pd

    frames = []
    for obj_class, g in layers:
        if g is None or len(g) == 0:
            continue
        gg = g.to_crs("EPSG:4326")[["geometry"]].copy()
        gg["obj_class"] = obj_class
        gg["kind"] = list(g["kind"]) if "kind" in g.columns else None
        frames.append(gg)
    if not frames:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    out = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
    _geojson_if_changed(out, path)
    return path


def _geojson_if_changed(gdf, path):
    """Write gdf as GeoJSON unless path already holds exactly that."""
    tmp = path + ".tmp.geojson"
    if os.path.exists(tmp):
        os.remove(tmp)
    # 9 decimals (0.1 mm): a file read back and written again comes out
    # the same, where full precision drifts in the last digits
    gdf.to_file(tmp, driver="GeoJSON", COORDINATE_PRECISION=9)
    try:
        with open(tmp, "rb") as a, open(path, "rb") as b:
            same = a.read() == b.read()
    except OSError:
        same = False
    if same:
        os.remove(tmp)
    else:
        os.replace(tmp, path)


# vectors.geojson obj_class -> the source it holds
_VECTOR_CLASSES = ("fence", "wall", "powerline", "powertower", "site", "guard_rail")


def read_sources(out_dir, area) -> dict:
    """The sources a previous export left in out_dir: `buildings` (footprints
    from buildings.geojson) and one frame per vectors.geojson class, in the
    grid CRS. A class is missing when its file is."""
    import geopandas as gpd
    out = {}
    path = os.path.join(out_dir, "buildings.geojson")
    if os.path.exists(path):
        try:
            g = gpd.read_file(path)
            if len(g):
                g = g.to_crs(area.crs)
            out["buildings"] = _footprints(g, area)
        except Exception:
            pass
    path = os.path.join(out_dir, "vectors.geojson")
    if os.path.exists(path):
        try:
            g = gpd.read_file(path)
            g = g.to_crs(area.crs) if len(g) else g
            for cls in _VECTOR_CLASSES:
                sub = g[g["obj_class"] == cls] if "obj_class" in g.columns else g.iloc[0:0]
                cols = ["geometry"] + (["kind"] if "kind" in sub.columns else [])
                out[cls] = gpd.GeoDataFrame(sub[cols].reset_index(drop=True), crs=area.crs)
        except Exception:
            pass
    from . import streetscape
    out.update(streetscape.read_sources(out_dir, area))
    from .roadfence import FILE as _RF_FILE
    path = os.path.join(out_dir, _RF_FILE)
    if os.path.exists(path):
        try:
            g = gpd.read_file(path)
            g = g.to_crs(area.crs) if len(g) else g
            out["roadside_fence"] = gpd.GeoDataFrame(
                g[["geometry"]].reset_index(drop=True), crs=area.crs)
        except Exception:
            pass
    return out


def roads_from_layer(layer_path, area):
    """[(LineString in the grid CRS, highway value)] of a roads.layer (the
    value is in each spline's `// <highway> | prefab:` comment). Nothing when
    the file is missing."""
    from shapely.geometry import LineString
    from .guardrails import _splines
    left, bottom, _r, _t = area.bounds
    out = []
    for head, pts in _splines(layer_path) or ():
        m = re.search(r"// ([^|]*?) \|", head)
        hw = m.group(1).strip() if m else ""
        out.append((LineString([(left + x, bottom + z) for x, _y, z in pts]), hw))
    return out


def _roads_of(roads, area):
    """A _Roads from a gdf with `highway` (load_roads) or a list of
    (geometry, highway)."""
    if roads is None:
        return None
    if hasattr(roads, "geometry"):
        hws = list(roads["highway"]) if "highway" in roads.columns else [""] * len(roads)
        roads = [(g, h if isinstance(h, str) else "") for g, h in zip(roads.geometry, hws)
                 if g is not None]
    return _Roads(roads)


def _waters(out_dir, area):
    """The waterway lines and water areas a features export left in out_dir
    (rivers.geojson, water.geojson) as one geometry in the grid CRS, or None."""
    import geopandas as gpd
    import shapely
    geoms = []
    for name in ("rivers.geojson", "water.geojson"):
        path = os.path.join(out_dir, name)
        if not os.path.exists(path):
            continue
        try:
            g = gpd.read_file(path)
            if len(g):
                geoms += [x for x in g.to_crs(area.crs).geometry if x is not None]
        except Exception:
            pass
    return shapely.unary_union(geoms) if geoms else None


MAPPING_USED_FILE = "prefab_mapping.used"   # SHA-256 of the mapping the CSVs were made with


def _note_mapping_used(path):
    """Record which prefab_mapping.json the CSVs were made with: the build
    script warns when the file was edited after that and the CSVs were not
    made again (buildings, fences, walls, poles, sites and rails carry their
    model names in the CSV; the plugin does not read the mapping for them)."""
    import hashlib
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest().upper()
    _write_if_changed(os.path.join(os.path.dirname(path), MAPPING_USED_FILE), digest + "\n")


def place_objects(src, area, reg, mapping, out_dir, *, debug=False, roads=None,
                  waters=None, handplaced=None) -> dict:
    """Choose models for the sources in `src` and write the CSVs, GeoJSON and
    mapping into out_dir. Returns the report dict.

    src: `buildings` (footprints with a `building` tag column), `fence`,
    `wall`, `powerline` (lines, kind line | minor_line), `powertower` (points,
    kind pole | tower), `site` (geometry, kind), `guard_rail` (lines). A class
    that is None could not be read: its CSV is left as it is.

    roads: a gdf with `highway`, or [(geometry, highway)]; None reads the
    roads.layer beside out_dir when there is one. Fences and walls open where
    they cross a road, house models keep off it, filled-in poles and camp
    tables stand clear of it. waters: a geometry camp tables keep clear of;
    None reads rivers.geojson / water.geojson in out_dir.

    The lines and points are written to vectors.geojson first and read back,
    so an export and a later re-pick of the same files (refresh_bundle_objects)
    give the same rows.

    handplaced: {site: text} of the site files (handplaced.py), or None to
    leave objects/handplaced.csv as it is. Their rows go to handplaced.csv,
    and the generated objects make room for them (see handplaced.py)."""
    import shapely
    os.makedirs(out_dir, exist_ok=True)
    settings = mapping.get("_settings") or {}
    report = {"files": {}, "counts": {}, "kept": [], "notes": {}}
    c = report["counts"]
    notes = report["notes"]
    if roads is None:
        layer_path = os.path.join(os.path.dirname(os.path.abspath(out_dir)), "roads.layer")
        roads = roads_from_layer(layer_path, area)
    roads = _roads_of(roads, area)
    if waters is None:
        waters = _waters(out_dir, area)
    src = dict(src)
    site, rails = _split_sites(src)
    report["files"]["vectors_geojson"] = write_vectors_geojson(
        [("fence", src.get("fence")), ("wall", src.get("wall")),
         ("powerline", src.get("powerline")), ("powertower", src.get("powertower")),
         ("site", site), ("guard_rail", rails)], os.path.join(out_dir, "vectors.geojson"))
    back = read_sources(out_dir, area)
    for cls in _VECTOR_CLASSES:
        if src.get(cls) is not None and back.get(cls) is not None:
            src[cls] = back[cls]

    def path(name):
        return os.path.join(out_dir, name)

    def keep(cls, csv_name):
        """A class with no source: say so and count what is already there."""
        report["kept"].append(cls)
        n = _csv_rows(path(csv_name))
        print(f"  objects: no source for {csv_name} this time; "
              + (f"its {n} rows stay as they were" if n else "it stays empty"))
        return n

    footprints = None if src.get("buildings") is None else _footprints(src["buildings"], area)

    # --- objects placed by hand: first, the generated ones make room ---
    from . import handplaced as hp, notches
    hrows, clear, cleared = [], hp.Clearance([]), {}
    if handplaced is not None:
        hrows, hrep = hp.instances(handplaced, area, reg.get("dem"),
                                   cap=limit_of(mapping, "handplaced"),
                                   cuts=notches.cut_in(out_dir))
        clear = hp.Clearance([r["poly"] for r in hrows])
        c["handplaced"] = len(hrows)
        hp.write_rows(hrows, path(hp.CSV))
        report["files"]["handplaced_csv"] = path(hp.CSV)
        hp.write_geojson(hrows, area, path(hp.GEOJSON))
        report["handplaced"] = hrep
        hrep["cleared"] = cleared

    def make_room(cls, rows, **kw):
        if not clear:
            return rows
        rows, gone = clear.keep(rows, area, **kw)
        if gone:
            cleared[cls] = cleared.get(cls, 0) + gone
        return rows

    def piece_shape(r):
        return hp.footprint(r["prefab"], r["x"] + area.bounds[0], r["z"] + area.bounds[1],
                            r["yaw"], r["scale"])

    # --- sites first: a lighthouse or tank replaces the outline under it
    # (sites.csv is written once the street furniture is known, below) ---
    structures = []
    site_rows = None
    if src.get("site") is not None:
        snotes = {}
        site_rows, structures = site_instances(
            src["site"], area, reg, mapping,
            buildings=None if footprints is None else footprints.geometry,
            roads=roads, waters=waters, notes=snotes)
        if snotes:
            notes["sites"] = snotes
        site_rows = make_room("sites", site_rows, shape_of=piece_shape)
        # the keys in the report's order of old (the count is set again below)
        c["sites"] = len(site_rows)
        report["files"]["sites_csv"] = path("sites.csv")
    else:
        c["sites"] = keep("site", "sites.csv")
    all_inst = []

    # --- buildings ---
    binst = []
    if footprints is not None:
        dropped, bnotes = {}, {}
        budget = limit_of(mapping, "building_entities")
        hand_nested = (report.get("handplaced") or {}).get("nested_entities", 0)
        if hand_nested and budget is not None:
            # the hand-placed buildings' doors and furniture count first
            budget = max(0, budget - hand_nested)
        binst = building_instances(
            footprints, area, reg, mapping, dropped=dropped, roads=roads, notes=bnotes,
            budget=budget,
            exclude=shapely.unary_union(structures) if structures else None,
            obstacles=shapely.unary_union([r["poly"] for r in hrows]) if hrows else None)
        if bnotes:
            notes["buildings"] = bnotes
        if hrows:
            # an outline a hand-placed building covers gets no model, and no
            # model stands on a hand-placed footprint
            covered = set(hp.covered_outlines([it["poly"] for it in binst], hrows))
            # (all the models of that outline, a town outline may hold several)
            gone = {binst[i]["poly"].wkb for i in covered if binst[i].get("poly") is not None}
            kept = [it for i, it in enumerate(binst) if i not in covered
                    and not (it.get("part", 1) > 1 and it["outline"].wkb in gone)]
            if len(kept) < len(binst):
                dropped["under_handplaced"] = len(binst) - len(kept)
                cleared["buildings"] = len(binst) - len(kept)
            binst = make_room("buildings", kept, margin=0.0, min_m2=hp.BUILDING_OVERLAP_M2,
                              shape_of=lambda it: _model_rect(
                                  {"e": it["centre"][0], "n": it["centre"][1],
                                   "bearing": it["bearing"]},
                                  {"long": it["long_m"], "short": it["short_m"]}))
        c["buildings"] = len(binst)
        report["files"]["buildings_csv"] = write_object_csv(binst, path("buildings.csv"))
        report["files"]["buildings_geojson"] = write_objects_geojson(
            footprints, binst, path("buildings.geojson"))
        models = {}
        for it in binst:
            models[it["model"]] = models.get(it["model"], 0) + 1
        for r in hrows:                          # the hand-placed buildings too
            if hp.nested(r["prefab"]):
                m = stockmodels.short_name(r["prefab"])
                models[m] = models.get(m, 0) + 1
        report["models"] = dict(sorted(models.items(), key=lambda kv: -kv[1]))
        report["nested_entities"] = sum(it["nested"] for it in binst) + hand_nested
        if any("role" in it for it in binst):
            report["town"] = _town_report(binst)
        report["dropped"] = dropped
        all_inst += binst
    else:
        c["buildings"] = keep("buildings", "buildings.csv")

    # --- the town's streets (streetscape.py, output.objects.streetscape):
    # garden walls into walls.csv, garden fences and hedges into fences.csv,
    # street furniture into sites.csv, no cap; laid after the buildings, so
    # they keep off the placed models (which may reach past their outlines)
    from . import streetscape
    st_walls, st_fences, st_sites = [], [], []
    if src.get("garden") is not None or src.get("street") is not None:
        for key, entry in streetscape.MAPPING.items():
            if key not in mapping:
                mapping[key] = json.loads(json.dumps(entry))
        snotes = {}
        st_walls, st_fences, st_sites = streetscape.place(
            src, area, reg, mapping, roads, snotes, models=_model_footprints(binst))
        report["streetscape"] = {"garden_wall_pieces": len(st_walls),
                                 "garden_fence_pieces": len(st_fences),
                                 "furniture": len(st_sites), **snotes}
        st_walls = make_room("wall", st_walls, shape_of=piece_shape)
        st_fences = make_room("fence", st_fences, shape_of=piece_shape)
        st_sites = make_room("sites", st_sites, shape_of=piece_shape)
    if site_rows is not None:
        rows = site_rows + st_sites
        c["sites"] = len(rows)
        report["files"]["sites_csv"] = write_object_csv(rows, path("sites.csv"))
        all_inst += rows

    # --- fences + walls ---
    near = [it["centre"] for it in binst]
    for cls, csv_name in (("fence", "fences.csv"), ("wall", "walls.csv")):
        if src.get(cls) is None:
            c[cls] = keep(cls, csv_name)
            continue
        lnotes = {}
        inst = line_instances(src[cls], area, reg, mapping.get(cls), kind=cls, near=near,
                              cap=limit_of(mapping, cls + "s"),
                              roads=roads, notes=lnotes)
        if lnotes:
            notes[cls] = lnotes
        inst = make_room(cls, inst, shape_of=piece_shape)
        inst = inst + (st_fences if cls == "fence" else st_walls)
        c[cls] = len(inst)
        report["files"][csv_name] = write_object_csv(inst, path(csv_name))
        all_inst += inst

    # --- what the town's trees and garden shrubs keep clear of (towngreen.py)
    kp = write_town_keepout(binst, st_walls + st_fences, area, path(TOWN_KEEPOUT_FILE))
    if kp:
        report["files"]["town_keepout"] = kp

    # --- road-side fences (roadfence.py): the fences the imagery shows beside
    # main roads, a class of their own (model, cap and CSV), laid whatever
    # happened to the mapped fences' source, so a build and a re-pick agree
    from .roadfence import CSV as _RF_CSV
    if src.get("roadside_fence") is not None:
        rnotes = {}
        entry = mapping.get("roadside_fence") or mapping.get("fence")
        rinst = line_instances(src["roadside_fence"], area, reg, entry, kind="fence",
                               cap=limit_of(mapping, "roadside_fences"), roads=roads, notes=rnotes)
        rinst = make_room("roadside_fence", rinst, shape_of=piece_shape)
        report["roadside_fences"] = {
            "lines": int(len(src["roadside_fence"])),
            "length_m": round(float(src["roadside_fence"].geometry.length.sum()), 1),
            "pieces": len(rinst), **rnotes}
        c["roadside_fence"] = len(rinst)
        report["files"]["roadside_fences_csv"] = write_object_csv(rinst, path(_RF_CSV))
        all_inst += rinst
    elif os.path.exists(path(_RF_CSV)):
        os.remove(path(_RF_CSV))              # the option is off, or none was found

    # --- power: poles along the lines, and poles mapped on no line ---
    layer = os.path.join(os.path.dirname(os.path.abspath(out_dir)), POWER_LAYER)
    if src.get("powerline") is None or src.get("powertower") is None:
        c["powerline"] = keep("powerline", "powerlines.csv")
        c["powertower"] = keep("powertower", "powertowers.csv")
    else:
        pnotes = {}
        pl_inst, pt_inst, splines = power_instances(src["powerline"], src["powertower"],
                                                    area, reg, mapping, roads=roads,
                                                    notes=pnotes)
        if pnotes:
            notes["power"] = pnotes
        pl_inst = make_room("powerline", pl_inst)
        pt_inst = make_room("powertower", pt_inst)
        report["wires"] = 0
        if settings.get("power_wires"):
            # the generator sets its own poles, so ours are left out
            wired = [s for s in splines if s.get("generator")]
            report["wires"] = write_power_layer(wired, area, reg, layer)
            if report["wires"]:
                report["files"]["powerlines_layer"] = layer
                pl_inst = [] if len(wired) == len(splines) else pl_inst
        elif os.path.exists(layer):
            os.remove(layer)
        c["powerline"] = len(pl_inst)
        report["files"]["powerlines_csv"] = write_object_csv(pl_inst, path("powerlines.csv"))
        c["powertower"] = len(pt_inst)
        report["files"]["powertowers_csv"] = write_object_csv(pt_inst, path("powertowers.csv"))
        all_inst += pl_inst + pt_inst

    report["files"]["mapping"] = write_mapping(mapping, path(MAPPING_FILE))
    _note_mapping_used(path(MAPPING_FILE))
    if handplaced is not None:
        # lone trees, bushes and boulders off the hand-placed footprints
        for name, gone in hp.prune_bundle_rows(out_dir, area, clear).items():
            cleared[name[:-4]] = gone
        _print_handplaced(report["handplaced"], out_dir)
    report["placeholders"] = sum(
        1 for it in all_inst if str(it["prefab"]).startswith("PLACEHOLDER"))

    print(f"  objects: {c['buildings']} buildings"
          + (f" ({len(report['models'])} models, {report['nested_entities']} entities inside)"
             if "models" in report else "")
          + f", {c['fence']} fence + {c['wall']} wall pieces, "
          f"{c['powerline'] + c['powertower']} power poles"
          + (f" ({report['wires']} lines with wires)" if report.get("wires") else "")
          + f", {c['sites']} site objects -> {out_dir}")
    if report.get("wires"):
        print(f"           power_wires is on: {layer} holds the lines and their poles "
              "are not in powerlines.csv. The build script does not import that "
              "file yet (a trial for the World Editor).")
    b = notes.get("buildings") or {}
    over = (report.get("dropped") or {}).get("over_budget", 0)
    if b.get("plainer") or over:
        print(f"           the buildings hold more doors, windows and furniture than the "
              f"limit of {limit_of(mapping, 'building_entities')}: {b.get('plainer', 0)} took a plainer model"
              + (f" and {over} of the smallest were left out" if over else "")
              + ". Take the building_entities limit out (output.limits, or "
              "_settings.limits in prefab_mapping.json) for the full models.")
    st = report.get("streetscape")
    if st:
        print(f"           streets: {st['garden_wall_pieces']} garden wall pieces (in walls.csv), "
              f"{st['garden_fence_pieces']} garden fence pieces and hedge bushes (in "
              f"fences.csv), {st['furniture']} lamps, benches and bins (in sites.csv)")
    rf = report.get("roadside_fences")
    if rf:
        print(f"           {rf['pieces']} road-side fence pieces ({rf['lines']} lines, "
              f"{rf['length_m']:.0f} m, from the imagery) -> {_RF_CSV}")
    for label, cap_note in (("mapped fence", (notes.get("fence") or {}).get("left_out_cap")),
                            ("road-side fence", (rf or {}).get("left_out_cap"))):
        if cap_note:
            print(f"           {cap_note} {label} pieces left out: over the class's "
                  "limit (output.limits, or \"max\" in prefab_mapping.json)")
    pw = notes.get("power") or {}
    if pw.get("left_out"):
        print(f"           {pw['left_out']} power poles left out: the map holds more "
              "than the power_poles limit")
    if report["placeholders"]:
        print(f"           {report['placeholders']} rows name a PLACEHOLDER: "
              f"put real prefab names in {report['files']['mapping']}")
    return report


def _town_report(rows) -> dict:
    """The counts of a town pick (town.py) for report.json."""
    from collections import Counter

    def q(vals):
        if not vals:
            return None
        v = sorted(vals)
        return [round(v[min(len(v) - 1, int(f * len(v)))], 3) for f in (0.05, 0.25, 0.5, 0.75, 0.95)]
    first = [r for r in rows if r.get("part") == 1]
    fill = [r["rect"].intersection(r["outline"]).area / r["outline"].area for r in first]
    # with the second models: the outline's share under any model
    by_outline = {}
    for r in rows:
        by_outline.setdefault(r["outline"].wkb, (r["outline"], []))[1].append(r["rect"])
    import shapely
    fill_all = [shapely.unary_union(rs).intersection(o).area / o.area
                for o, rs in by_outline.values()]
    return {"roles": dict(Counter(r.get("role") for r in first).most_common()),
            "model_kinds": dict(Counter(r.get("model_kind") for r in rows).most_common()),
            "second_models": sum(1 for r in rows if r.get("part") == 2),
            "further_models": sum(1 for r in rows if (r.get("part") or 1) > 2),
            "fill_first_q05_25_50_75_95": q(fill),
            "fill_q05_25_50_75_95": q(fill_all),
            "iou_q05_25_50_75_95": q([r["iou"] for r in first]),
            "float_m_q05_25_50_75_95": q([r["float_m"] for r in rows]),
            "bury_m_q05_25_50_75_95": q([r["bury_m"] for r in rows]),
            "floating_gt_0.1m": sum(1 for r in rows if r["float_m"] > 0.1),
            "buried_gt_1.2m": sum(1 for r in rows if r["bury_m"] > 1.2),
            "models_distinct": len({r["model"] for r in rows})}


def _print_handplaced(h, out_dir):
    """The console lines of the hand-placed objects (handplaced.py)."""
    if not h["sites"] and not h.get("problems"):
        return
    print(f"  objects: {h['rows']} hand-placed objects from {len(h['sites'])} site files"
          + (f" ({', '.join(f'{s} {n}' for s, n in h['sites'].items())})" if h["sites"] else "")
          + f" -> {os.path.join(out_dir, 'handplaced.csv')}")
    off = sum(h["outside"].values())
    if off:
        print(f"           {off} hand-placed rows lie off this map square and are left out")
    if h["over_cap"]:
        print(f"           {h['over_cap']} hand-placed rows left out: over the limit of "
              f"{h['cap']} (output.limits.handplaced)")
    if h["unknown_prefabs"]:
        print(f"           {sum(h['unknown_prefabs'].values())} hand-placed rows name a "
              f"prefab Biome Brain does not know ({len(h['unknown_prefabs'])} names): "
              "placed all the same")
    for name, why in h.get("waiting", {}).items():
        print(f"           {name} left out: {why} (docs/bixby-cave.md)")
    cl = {k: v for k, v in h.get("cleared", {}).items() if v}
    if cl:
        print("           made room for them: "
              + ", ".join(f"{n} {k}" for k, n in cl.items()) + " left out")
    for line in h.get("problems", [])[:10]:
        print(f"           {line}")
    if h["errors"]:
        print(f"           {h['errors']} hand-placed rows have errors and are left out "
              "(biome-brain placements <folder> lists them)")


def _kind_col(gdf, col, default):
    """geometry + `kind` from an OSM tag column (None stays None)."""
    import geopandas as gpd
    if gdf is None:
        return None
    kinds = ([v if isinstance(v, str) else default for v in gdf[col]]
             if col in gdf.columns else [default] * len(gdf))
    return gpd.GeoDataFrame({"kind": kinds}, geometry=list(gdf.geometry), crs=gdf.crs)


def gather_objects(area, profile, out_dir, *, source="auto", cache_dir=None,
                   debug=False, use_osm=True):
    """The object sources of an export, without choosing any model: returns
    (src, mapping, meta). src: `buildings` (footprints), `fence`, `wall`,
    `powerline`, `powertower`, `site` (see place_objects); a class no source
    answered is what the last export into out_dir read, or None. meta:
    `source`, `source_used` and, when the buildings did not come from the
    source asked for or from an old copy, `source_notes`.

    use_osm off (--no-osm) asks Overpass nothing: buildings and sites come
    from the Geofabrik extract when the profile uses one (as roads do) or
    Overture, and every other class keeps what the last export read. A
    prefab_mapping.json that does not parse stops here (MappingError),
    before any download."""
    os.makedirs(out_dir, exist_ok=True)
    # let a profile override the prefab mapping / source
    out_cfg = (profile.output or {}).get("objects", {}) if profile else {}
    if not isinstance(out_cfg, dict):
        out_cfg = {}
    source = out_cfg.get("source", source)
    from .limits import object_limits
    limits = object_limits(profile)
    mapping = resolve_mapping(out_dir, {**out_cfg, "limits": limits} if limits else out_cfg)
    if profile is not None:
        from .handplaced import record_source       # where the site files are
        record_source(out_dir, profile)

    shp_dir = None
    if profile is not None:
        from .features import _extract_dir
        shp_dir = _extract_dir(profile, area, cache_dir, debug)
    kw = {"cache_dir": cache_dir, "use_osm": use_osm}
    from . import osm
    snap = osm.snapshot_setting(profile, area) if profile is not None else None
    if snap:
        print(f"  objects: fences, walls, power and sites from the OSM snapshot "
              f"{os.path.basename(snap)} (no Overpass)")

    used, notes = [], []
    bcfg = (profile.sources or {}).get("buildings") if profile is not None else None
    if isinstance(bcfg, dict) and bcfg.get("file"):
        # a town profile's own building file (town.py): footprints, OSM tags,
        # parcels and heights, read from disk; --objects-source is not used
        from .town import load_buildings
        src = {"buildings": load_buildings(area, bcfg, debug=debug)}
        used.append("file")
    else:
        src = {"buildings": load_building_footprints(area, source=source, debug=debug,
                                                     shp_dir=shp_dir, used=used,
                                                     notes=notes, **kw)}
    # fences + walls (OSM barriers; Overture and the Geofabrik extract have none)
    barriers = _fetch_osm(area, {"barrier": ["fence", "wall"]}, "barriers",
                          keep_geom="line", snap=snap, **kw)
    for cls in ("fence", "wall"):
        src[cls] = None if barriers is None else _kind_col(
            _col_eq(barriers, "barrier", cls), "barrier", cls)
    src["powerline"] = _kind_col(
        _fetch_osm(area, {"power": ["line", "minor_line"]}, "powerlines",
                   keep_geom="line", snap=snap, **kw), "power", "line")
    nodes = _fetch_osm(area, {"power": ["tower", "pole"]}, "powertowers", snap=snap, **kw)
    src["powertower"] = _kind_col(
        None if nodes is None else nodes[nodes.geom_type == "Point"], "power", "pole")
    src["site"] = _load_sites(area, shp_dir=shp_dir, snap=snap, **kw)

    # a class no source answered: what the last export into out_dir read
    if any(v is None for v in src.values()):
        prev = read_sources(out_dir, area)
        for cls, v in src.items():
            if v is None and prev.get(cls) is not None and len(prev[cls]):
                print(f"  objects: using the {cls} data of the last export")
                if cls == "buildings":
                    notes.append("the buildings of the last export are used")
                src[cls] = prev[cls]
    if profile is not None:
        from .overhead import add_lidar_lines       # wires the lidar shows
        add_lidar_lines(src, area, profile)
    meta = {"source": source, "source_used": used[-1] if used else source}
    if notes:
        meta["source_notes"] = notes
    return src, mapping, meta


def export_objects(reg, area, profile, out_dir, *, source="auto",
                   cache_dir=None, debug=False, use_osm=True, roads=None):
    """Export buildings, fences, walls, power poles and sites for a World
    Editor import, on the heights of reg["dem"] and the given roads.

    Writes per-class CSVs (Object Import Tool format), buildings.geojson (the
    footprints), vectors.geojson (the mapped lines and points), and an editable
    prefab_mapping.json. Returns a report dict. Safe on an empty area; a source
    that cannot be reached leaves its class as the last export wrote it.
    roads: the map's roads (a gdf with `highway`, see place_objects).

    A bundle build (`run`, `bundle-full`) does not call this: it gathers the
    sources (gather_objects, write_object_sources) and picks the models last,
    on the bundle's own files (place_bundle_objects), as `objects` does."""
    src, mapping, meta = gather_objects(area, profile, out_dir, source=source,
                                        cache_dir=cache_dir, debug=debug, use_osm=use_osm)
    report = place_objects(src, area, reg, mapping, out_dir, debug=debug, roads=roads)
    report.update(meta)
    return report


def _split_sites(src):
    """(site, guard_rail) of src: mapped guard rails that came with the sites
    go to their own class."""
    site = src.get("site")
    rails = src.get("guard_rail")
    if site is not None and "kind" in site.columns:
        if rails is None or len(rails) == 0:
            rails = site[site["kind"] == "guard_rail"]
        site = site[site["kind"] != "guard_rail"]
    return site, rails


def write_object_sources(src, area, out_dir) -> set:
    """Write the sources of gather_objects into out_dir as the files a
    model pick reads (read_sources): buildings.geojson (the footprints, no
    model chosen yet) and vectors.geojson. Returns the classes that had no
    source at all (None): their CSVs stay as they are."""
    os.makedirs(out_dir, exist_ok=True)
    site, rails = _split_sites(src)
    write_vectors_geojson(
        [("fence", src.get("fence")), ("wall", src.get("wall")),
         ("powerline", src.get("powerline")), ("powertower", src.get("powertower")),
         ("site", site), ("guard_rail", rails)], os.path.join(out_dir, "vectors.geojson"))
    unknown = {cls for cls in ("fence", "wall", "powerline", "powertower", "site")
               if src.get(cls) is None}
    if src.get("buildings") is None:
        unknown.add("buildings")
    else:
        write_objects_geojson(_footprints(src["buildings"], area), [],
                              os.path.join(out_dir, "buildings.geojson"))
    return unknown


ROAD_LINES_FILE = "road_lines.geojson"   # objects/: the roads of a bundle without roads.layer


def write_road_lines(roads, area, out_dir) -> None:
    """Keep the road lines the objects keep clear of in out_dir when the
    bundle has no roads.layer (a build without --roads): a later re-pick
    reads the same lines. roads None removes the file (the bundle's
    roads.layer holds the lines)."""
    path = os.path.join(out_dir, ROAD_LINES_FILE)
    if roads is None:
        if os.path.exists(path):
            os.remove(path)
        return
    import geopandas as gpd
    os.makedirs(out_dir, exist_ok=True)
    if len(roads):
        hws = list(roads["highway"]) if "highway" in roads.columns else [""] * len(roads)
        g = gpd.GeoDataFrame({"highway": [h if isinstance(h, str) else "" for h in hws]},
                             geometry=list(roads.geometry), crs=roads.crs or area.crs)
        g = g[g.geometry.notna()]
    else:
        g = gpd.GeoDataFrame({"highway": []}, geometry=[], crs=area.crs)
    if len(g) == 0:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return
    _geojson_if_changed(g.to_crs("EPSG:4326"), path)


def bundle_roads(bundle, area):
    """[(LineString, highway)] the objects of a bundle keep clear of:
    objects/road_lines.geojson when the build exported no roads, else the
    final road lines of roads.layer (corners rounded, short trails left out).
    Nothing when the bundle has neither."""
    path = os.path.join(bundle, "objects", ROAD_LINES_FILE)
    if os.path.exists(path):
        import geopandas as gpd
        g = gpd.read_file(path)
        if not len(g):
            return []
        g = g.to_crs(area.crs)
        hws = list(g["highway"]) if "highway" in g.columns else [""] * len(g)
        return [(geom, h if isinstance(h, str) else "") for geom, h in zip(g.geometry, hws)
                if geom is not None]
    return roads_from_layer(os.path.join(bundle, "roads.layer"), area)


def bundle_ground(bundle, area):
    """The heights a bundle ships: heightmap.asc (river channels cut, sea
    floor), float32, on the grid of `area`."""
    from .bundle_trees import read_asc
    asc = os.path.join(bundle, "heightmap.asc")
    try:
        import rasterio
        with rasterio.open(asc) as ds:           # much faster than parsing the text
            dem = ds.read(1).astype("float32")
    except Exception:
        dem = read_asc(asc).astype("float32")
    if dem.shape != area.shape:
        raise ValueError(f"heightmap.asc is {dem.shape}, manifest grid {area.shape}")
    return dem


def place_bundle_objects(bundle, area=None, *, objects=True, mapping=None, unknown=(),
                         debug=False) -> dict:
    """Choose the object models of a bundle and lay its guard rails, from the
    bundle's own final files: the heights of heightmap.asc (after the river
    channels are cut), the road lines of roads.layer (or road_lines.geojson)
    and the sources in objects/ (buildings.geojson, vectors.geojson).

    The last object step of `run` and `bundle-full` (after the features and
    roads) and all of `objects` (refresh_bundle_objects), so an export and a
    later re-pick with nothing edited give the same CSVs.

    area: the bundle's grid (None: from its manifest.json). objects off: the
    guard rails only (a build with --roads and no --objects). unknown: classes
    the export had no source for (write_object_sources): their CSVs stay.
    Returns place_objects' report, with `guardrails` when roads.layer exists."""
    if area is None:
        from .bundle_trees import bundle_area
        with open(os.path.join(bundle, "manifest.json")) as f:
            area = bundle_area(json.load(f))
    dem = bundle_ground(bundle, area)
    odir = os.path.join(bundle, "objects")
    report = {}
    if objects:
        if mapping is None:
            mapping = resolve_mapping(odir)
        src = read_sources(odir, area)
        for cls in ("buildings",) + _VECTOR_CLASSES:
            src.setdefault(cls, None)
        if src["site"] is None and src["buildings"] is not None:
            import geopandas as gpd              # a bundle from before sites.csv
            src["site"] = gpd.GeoDataFrame({"kind": []}, geometry=[], crs=area.crs)
        for cls in unknown:
            src[cls] = None
        from .handplaced import sync_snapshot
        roads = bundle_roads(bundle, area)
        report = place_objects(src, area, {"dem": dem}, mapping, odir, debug=debug,
                               roads=roads, handplaced=sync_snapshot(bundle))
        # granite outcrops on the headlands and the shore (off unless the
        # profile turns them on: objects/outcrops.json)
        from .outcrops import write_bundle_outcrops
        orep = write_bundle_outcrops(bundle, area, dem, roads=_Roads(roads))
        if orep is not None:
            report["outcrops"] = orep
            print(f"  outcrops: {orep['pieces']} rocks in {sum(orep['groups'].values())} groups "
                  f"({', '.join(f'{k} {n}' for k, n in orep['pieces_by_place'].items())}"
                  + (f"; limit {orep['cap']})" if orep["cap"] is not None else ")"))
    layer = os.path.join(bundle, "roads.layer")
    if os.path.exists(layer):
        from .guardrails import write_guardrails
        rep = write_guardrails(layer, dem, area, odir, mapping=mapping)
        from . import handplaced as hp
        clear = hp.load_clearance(odir, area)
        gpath = os.path.join(odir, "guardrails.csv")
        if clear and rep["pieces"] and os.path.exists(gpath):
            # no rail through an object placed by hand
            kept, gone = clear.keep(hp._read_csv(gpath), area, shape_of=lambda r: hp.footprint(
                r["prefab"], r["x"] + area.bounds[0], r["z"] + area.bounds[1], r["yaw"],
                r["scale"]))
            if gone:
                write_object_csv(kept, gpath)
                rep["pieces"] -= gone
                rep["handplaced_cleared"] = gone
        if rep["pieces"]:
            print(f"  guard rails: {rep['pieces']} pieces on {rep['length_m']:.0f} m of main "
                  f"road with a drop over {rep['drop_m']:g} m beside it")
        report["guardrails"] = rep
    return report


def refresh_bundle_objects(bundle: str) -> dict:
    """Re-pick a built bundle's object models after prefab_mapping.json was
    edited, without a new export or any download: place_bundle_objects (the
    same step the build ends its object export with), then the counts into
    report.json and manifest.json."""
    report = place_bundle_objects(bundle)
    from .bundle_trees import bundle_area
    from .grounding import check_bundle, clear_buildings
    cleared = clear_buildings(bundle)
    with open(os.path.join(bundle, "manifest.json")) as f:
        checked = {**check_bundle(bundle, bundle_area(json.load(f))), "out_of_houses": cleared}
    _update_bundle_report(bundle, {**report, "grounding": checked})
    from .counts import refresh_totals
    report["totals"] = refresh_totals(bundle)
    return report


# manifest.json layer rows the object export and the guard rails write
_OBJECT_LAYERS = ("buildings", "fences", "roadside_fences", "walls", "powerlines",
                  "powertowers", "sites", "handplaced", "guardrails", "outcrops")


def _update_bundle_report(bundle, report):
    """Put a re-pick's counts into the bundle's report.json and manifest.json
    (their object and guard rail rows only), so they and ENFUSION_IMPORT.md
    (`biome-brain enfusion <bundle> --write`) tell what the CSVs now hold. A
    file whose content does not change is not touched (the Workbench build's
    resume signature includes report.json)."""
    from . import manifest as mf
    rpath = os.path.join(bundle, "report.json")
    full = _read_json(rpath)
    if full is None:
        return
    old = full.get("objects") if isinstance(full.get("objects"), dict) else {}
    obj = {k: v for k, v in report.items() if k not in ("files", "guardrails", "grounding")}
    for key in ("source", "source_used"):
        if key in old:
            obj[key] = old[key]
    new = dict(full)
    new["objects"] = {**old, **obj}
    if "outcrops" not in obj:       # outcrops off, outcrops.csv removed: no stale row
        new["objects"].pop("outcrops", None)
    if "grounding" in report:
        new["grounding"] = report["grounding"]
    if "guardrails" in report:
        new["roads"] = {**(full.get("roads") or {}), "guardrails": report["guardrails"]}
    if new != full:
        _write_if_changed(rpath, json.dumps(new, indent=2, default=str))
    mpath = os.path.join(bundle, "manifest.json")
    man = _read_json(mpath)
    if man is None or not isinstance(man.get("layers"), list):
        return
    rows, empty = mf._layers(new)
    fresh = [r for r in rows if r.get("layer") in _OBJECT_LAYERS]
    layers = man["layers"]
    at = next((i for i, r in enumerate(layers) if r.get("layer") in _OBJECT_LAYERS),
              len(layers))
    kept = [r for r in layers if r.get("layer") not in _OBJECT_LAYERS]
    at = min(at, len(kept))
    man2 = dict(man)
    man2["layers"] = kept[:at] + fresh + kept[at:]
    skipped = {k: v for k, v in (man.get("empty_or_skipped") or {}).items()
               if k not in _OBJECT_LAYERS and k != "objects"}
    skipped.update({k: v for k, v in empty.items() if k in _OBJECT_LAYERS or k == "objects"})
    man2["empty_or_skipped"] = skipped
    if man2 != man:
        _write_if_changed(mpath, json.dumps(man2, indent=2, default=str))
