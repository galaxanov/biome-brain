"""Roads + trails as an Enfusion World Editor layer (`roads.layer`).

Writes one spline-only ``SplineShapeEntity`` per road/trail, placed in local
metres (SW corner = local 0,0, +X east, +Z north — the same frame the object
CSVs use) and following the terrain: each vertex carries a Y sampled from the
DEM. The chosen Arma Reforger road prefab, and its fully-qualified
``{GUID}path.et`` form, are named in every entity's trailing ``//`` comment, so
in Workbench you attach a ``RoadGeneratorEntity`` per surface group (a few
clicks) rather than placing each road by hand. ``roads_reference.csv`` carries
the same per-road data.

Why spline-only, not auto-placed:
  Nesting a ``RoadGeneratorEntity`` child inside the spline in a ``.layer``
  file hangs the World Editor at 4% on world load. The current best public
  generator (tubalainen/arma_reforger_base_map_generator_ng, validated against
  Arma Reforger 1.9) is still spline-only for exactly this reason. Point
  prefabs (buildings) can auto-place via ``<Class> : "{GUID}path.et" {coords}``;
  the spline -> generator -> road hierarchy that roads require cannot.

Prefab names/GUIDs and the simplify/chunk logic are adapted from
tubalainen/arma_reforger_base_map_generator_ng (MIT) and GameRealisticMap
(Julien Etelain, MIT); see NOTICE.
"""

from __future__ import annotations

import math
import os
from typing import NamedTuple

import numpy as np

from .area import TerrainArea
from .rio import open_png

# Workbench chokes on very long splines, so cap vertices and chunk the rest.
MAX_SPLINE_POINTS = 200
# A vertex survives simplification if it moves the line > this far horizontally
# OR lifts/drops it > this far off the chord (so hilltops are not flattened).
H_TOL_M = 2.0
V_TOL_M = 1.0
# OSM draws a straight road with only its two end nodes, sometimes hundreds of
# metres apart. Heights are read every DENSIFY_M along the line before the
# simplification above, so a long straight road follows the dips between its
# nodes instead of bridging them (Workbench's road generator then builds the
# ground up to meet the spline: a raised bank over the road).
DENSIFY_M = 5.0
# OSM lines sit a few metres off the real road, so on a side-hill the 1 m DEM
# under them reads the slope above or below it: Point Sur's light-station road
# came out as a 4-6 m sawtooth (74% "grades"), which the road generator marks as
# invalid segments (red triangles) and cuts into the ground as humps. The height
# profile is de-spiked (running median), smoothed (running mean) and capped at a
# grade a road of its kind can hold before the spline is simplified.
PROFILE_MEDIAN_M = 10.0
PROFILE_MEAN_M = 20.0
MAX_GRADE_ROAD = 0.25
MAX_GRADE_TRAIL = 0.50          # paths, footways and steps (RG_Trail*)
# The editor fits a smooth curve through the spline points, so a short segment
# beside a long one (simplification keeps only the corners: 3 m next to 290 m)
# overshoots into a loop at the corner and the road mesh folds (invalid
# segments). Points from the dense line are put back so no segment is longer.
SPLINE_SEG_MAX_M = 12.0
# ... and none shorter: at Point Sur every road with a spline segment under 4 m
# had invalid segments, and every road without one had none.
SPLINE_SEG_MIN_M = 4.0
# OSM ways turn on a single node (a 90 degree hook at a junction); a road mesh
# a few metres wide cannot, its inner edge folds. Corners sharper than
# CORNER_MIN_DEG are rounded to an arc of CORNER_RADIUS_WIDTHS road widths
# (never under CORNER_RADIUS_MIN_M).
CORNER_MIN_DEG = 30.0
CORNER_RADIUS_WIDTHS = 2.5
CORNER_RADIUS_MIN_M = 6.0
CORNER_ARC_STEP_M = 4.5
# A foot trail shorter than this is a doorstep connector (Point Sur's light station:
# a 9 m footway hooking 135 degrees); its mesh cannot bend that tight and adds
# nothing to walk on, so it is left out.
MIN_TRAIL_M = 20.0
FOOT_TRAILS = {"footway", "path", "steps", "pedestrian", "bridleway"}

ROAD_PREFAB_BASE = "PrefabLibrary/DefaultLibrary/Generators/Roads"

# RG_* road/trail prefab -> its own .et resource GUID, from a stock Reforger
# 1.9 install (tubalainen, validated against the shipped prefabs). Only used to
# build the paste-ready `fq:` comment; a drifted GUID is visible, never silent.
PREFAB_GUIDS = {
    "RG_Road_Asphalt_E_01":            "02AF8C5A31EC3A53",
    "RG_Road_Asphalt_E_01_DashedLine": "5E336AEB0923963F",
    "RG_Road_Asphalt_E_01_Narrow":     "31086BE1AF790FC5",
    "RG_Road_Asphalt_E_02":            "6EFBB8BA8D28B57D",
    "RG_Road_Asphalt_E_03":            "8B67F44381CD2216",
    "RG_Road_Cobblestone_01":          "ABC15429070F8391",
    "RG_Road_Dirt_01":                 "2D9AEF10F5FEA98B",
    "RG_Road_Dirt_02":                 "41CEDBF0493A26A5",
    "RG_Road_Forest_01":               "6C770E9E60A49C05",
    "RG_TrailDirt_01":                 "47E7068FE332800D",
    "RG_TrailGravel_01":               "98DF2267CDD17758",
    "BB_RG_Sidewalk_01":              "B1B5B7A1C0DE00C1",
}
KNOWN_ROAD_PREFABS = frozenset(PREFAB_GUIDS)

PREFAB_SURFACE = {
    "RG_Road_Asphalt_E_01": "asphalt", "RG_Road_Asphalt_E_01_DashedLine": "asphalt",
    "RG_Road_Asphalt_E_01_Narrow": "asphalt", "RG_Road_Asphalt_E_02": "asphalt",
    "RG_Road_Asphalt_E_03": "asphalt", "RG_Road_Cobblestone_01": "cobblestone",
    "RG_Road_Dirt_01": "dirt", "RG_Road_Dirt_02": "dirt",
    "RG_Road_Forest_01": "gravel", "RG_TrailDirt_01": "dirt",
    "RG_TrailGravel_01": "gravel", "BB_RG_Sidewalk_01": "concrete",
}

# OSM highway -> typical width (m), surface, and the closest Atlas 2 prefab.
# residential and unclassified roads are bare asphalt: of those whose lines OSM
# knows, 96% and 95% have none (taginfo, 15 December 2026: lane_markings=no on
# 1,297,393 and 408,399 ways, yes on 56,988 and 19,557). One that has them
# (`residential:lined`) gets LINED_PREFAB.
OSM_ROAD_TAGS = {
    "motorway":       {"width": 14,  "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_03"},
    "motorway_link":  {"width": 8,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "trunk":          {"width": 10,  "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "trunk_link":     {"width": 7,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "primary":        {"width": 8,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "primary_link":   {"width": 6,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "secondary":      {"width": 7,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "secondary_link": {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "tertiary":       {"width": 6,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "tertiary_link":  {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "residential":    {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "unclassified":   {"width": 4,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "living_street":  {"width": 4,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "service":        {"width": 3.5, "surface": "gravel",      "prefab": "RG_Road_Forest_01"},
    "cycleway":       {"width": 2,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "track":          {"width": 3,   "surface": "gravel",      "prefab": "RG_TrailGravel_01"},
    "path":           {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "footway":        {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "pedestrian":     {"width": 2,   "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "bridleway":      {"width": 2,   "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "steps":          {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
}
# Default for an OSM-style highway value not in the table above.
_DEFAULT_TAG = {"width": 4, "surface": "asphalt", "prefab": "RG_Road_Asphalt_E_01_Narrow"}


# A road that is not what its class says (roadsurface.py) carries its surface in
# its `highway` value: `class:surface[:width]`, `unclassified:dirt:5.5`. `paved` is
# asphalt without painted lines, `lined` asphalt with them. The unpaved looks of the game, all drawn over the
# bare road bed: Road_Forest_01, tan with two wheel tracks; Road_Dirt_02, grey and
# stony; Road_Dirt_01, with a strip of grass in the middle.
SURFACE_PREFAB = {"dirt": "RG_Road_Forest_01", "gravel": "RG_Road_Dirt_02",
                  "grass": "RG_Road_Dirt_01"}
LINED_PREFAB = "RG_Road_Asphalt_E_01_DashedLine"
# A paved foot way (`footway:paved`, townstreets.pave_walks): a row of square concrete
# slabs with joints, the game's flat "Not-a-road" decal RG_ConcretePanelRow_01_A (it
# moves no ground and is no road to an AI driver), at the width of a village sidewalk.
# Biome Brain's copy (enfusion/addon/Prefabs/Generators) has a darker, weathered
# colour: in the California sun the stock slabs were the brightest thing in the street.
PAVED_WALK = "BB_RG_Sidewalk_01"
PAVED_WALK_M = 2.25
MIN_WALK_M = 2.0              # (a dirt trail: MIN_TRAIL_M)
# How wide an unpaved road of a class is (RoadWidth, m) where OSM does not say: a
# county dirt road lets two cars pass slowly, one and a half to two lanes.
UNPAVED_ROAD_M = {"motorway": 7.0, "trunk": 7.0, "primary": 7.0, "secondary": 6.5,
                  "tertiary": 6.0, "unclassified": 5.5, "residential": 5.0,
                  "living_street": 4.5, "service": 4.5, "track": 4.0}


def road_word(highway: str, surface: str, width_m: float | None = None) -> str:
    return f"{highway}:{surface}" + (f":{width_m:g}" if width_m else "")


def base_class(highway) -> str:
    """The OSM road class of a `highway` value, without a surface behind it."""
    return (highway or "").strip().split(":")[0]


def _surface_word(highway) -> tuple[str | None, float | None]:
    """(surface, width) behind the class of a `highway` value, or (None, None)."""
    w = (highway or "").strip().split(":")
    if len(w) < 2 or (w[1] not in ("paved", "lined") and w[1] not in SURFACE_PREFAB):
        return None, None
    try:
        return w[1], (float(w[2]) if len(w) > 2 else None)
    except ValueError:
        return w[1], None


def is_unpaved_road(highway) -> bool:
    """A road its `highway` value says is unpaved against its class."""
    return _surface_word(highway)[0] in SURFACE_PREFAB


def class_paved(highway) -> bool:
    """Does the rule by class alone draw this road in asphalt?"""
    return tag_for_highway(base_class(highway))["prefab"] in STOCK_ROAD_WIDTH_M


def tag_for_highway(highway: str) -> dict:
    """Width, surface, and validated prefab for an OSM highway value. Geofabrik
    emits track_grade1..5 for unpaved tracks; fold them onto `track`. A surface
    behind the class (road_word) goes before the class's own."""
    key = base_class(highway)
    if key.startswith("track_grade") or key.startswith("track_"):
        key = "track"
    t = dict(OSM_ROAD_TAGS.get(key, _DEFAULT_TAG))
    surface, width = _surface_word(highway)
    if surface in SURFACE_PREFAB:
        t.update(prefab=SURFACE_PREFAB[surface], surface=surface,
                 width=width or UNPAVED_ROAD_M.get(key, 5.0))
    elif surface == "paved" and key in FOOT_TRAILS:
        t.update(prefab=PAVED_WALK, surface="concrete", width=width or PAVED_WALK_M)
    elif surface == "lined":
        t.update(prefab=LINED_PREFAB, width=width or t["width"])
    elif surface:
        t.update(prefab="RG_Road_Asphalt_E_01_Narrow" if t["prefab"] not in STOCK_ROAD_WIDTH_M
                 else t["prefab"],
                 surface="asphalt", width=width or t["width"])
    t["prefab"] = validate_road_prefab(t["prefab"])
    return t


def validate_road_prefab(name: str) -> str:
    """Return `name` if it is a stock Atlas 2 road prefab, else a safe fallback.
    Prevents emitting a name that does not exist in a stock Reforger install (the
    road generator would silently drop at world load)."""
    if name in KNOWN_ROAD_PREFABS:
        return name
    return "RG_Road_Asphalt_E_01_Narrow"


def fully_qualified_road_prefab(prefab_name: str) -> str | None:
    """`{GUID}PrefabLibrary/.../<subdir>/<prefab>.et`, or None if uncatalogued.
    Asphalt -> Asphalt/, cobblestone -> Cobblestone/, everything else -> Dirt/."""
    guid = PREFAB_GUIDS.get(prefab_name)
    if guid is None:
        return None
    surface = PREFAB_SURFACE.get(prefab_name, "asphalt")
    if prefab_name == PAVED_WALK:
        return f"{{{guid}}}{WALK_PREFAB_BASE}/{prefab_name}.et"
    subdir = {"asphalt": "Asphalt", "cobblestone": "Cobblestone"}.get(surface, "Dirt")
    return f"{{{guid}}}{ROAD_PREFAB_BASE}/{subdir}/{prefab_name}.et"


# --------------------------------------------------------------------------- #
# Painted lines (road_markings.layer)
# --------------------------------------------------------------------------- #
# The game's road textures carry no US markings: RG_Road_Asphalt_E_02/E_03 are
# bare asphalt, E_01 the same without lines, and E_01_DashedLine has thin
# white edge lines and a white dashed centre baked in (European style, fixed
# at 10.5% of the width from each edge). Painted lines come from the game's own
# runway line generators instead: RoadGeneratorEntity prefabs of type
# "Not-a-road" (no height map change) whose MatPBRRoad material draws one solid
# line across the full width of its spline (Runway_Lines_01_A, worn edges),
# white or yellow, sorted over the asphalt (SortBias 4 / 3 over the road's 1).
# Each line is a spline of its own beside the road, its generator's RoadWidth
# set to the line's width. Lines are written to road_markings.layer, not
# roads.layer, so nothing that reads roads.layer (rails, corridors, fences,
# forests) takes them for roads, and a plugin without markings ignores them.
MARKINGS_FILE = "road_markings.layer"
WALK_PREFAB_BASE = "Prefabs/Generators/BiomeBrain"
LINE_PREFAB_BASE = "PrefabLibrary/DefaultLibrary/Generators/Decals/Runway"
LINE_PREFAB_GUIDS = {                       # game resourceDatabase.rdb
    "RG_Runway_Line50_01":        "84A7EE8056C08185",   # white, SortBias 4
    "RG_Runway_Line50_01_Yellow": "C7A5A7BD517534DA",   # yellow, SortBias 3
}
LINE_PAINT = {"white": "RG_Runway_Line50_01", "yellow": "RG_Runway_Line50_01_Yellow"}
# The generators' RoadWidth (asphalt prefabs: the mesh across). The opacity map
# keeps the outer 6% of each side faded: the asphalt one sees is ASPHALT_SHARE
# of it (E_01/E_02 0.885, E_03 0.87; read from *_A.edds at alpha 0.7).
STOCK_ROAD_WIDTH_M = {
    "RG_Road_Asphalt_E_01": 12.0, "RG_Road_Asphalt_E_01_DashedLine": 12.0,
    "RG_Road_Asphalt_E_01_Narrow": 8.0, "RG_Road_Asphalt_E_02": 8.0,
    "RG_Road_Asphalt_E_03": 8.0,
}
ASPHALT_SHARE = 0.885
# ... and of the unpaved prefabs
UNPAVED_WIDTH_M = {"RG_Road_Forest_01": 4.5, "RG_Road_Dirt_01": 4.0, "RG_Road_Dirt_02": 4.5,
                   "RG_Road_Cobblestone_01": 8.0, "RG_TrailDirt_01": 1.75,
                   "RG_TrailGravel_01": 1.75}
# US practice (MUTCD; Highway 1 at Point Sur: two lanes, white edge lines,
# yellow centre): 0.10-0.15 m lines, a double centre line's two lines 0.10 m
# or more apart, 3.6 m lanes.
CENTRE_LINE_W_M = 0.12
CENTRE_GAP_M = 0.12
EDGE_LINE_W_M = 0.15
LANE_M = 3.6
EDGE_MIN_INSET_M = 0.3        # an edge line stays this far inside the asphalt one sees
# Which roads are striped. centre: none | yellow | double_yellow; edges:
# none | white (a one-way road gets no centre line; its left edge is yellow).
# road / road_width_m: the road generator and its RoadWidth for a striped
# road (None: the class's own prefab at its stock width). Highway 1 (primary)
# was RG_Road_Asphalt_E_02 at 8 m: 7.1 m of asphalt, narrow beside the real
# 9-10 m. E_01 at 10 m gives 8.85 m: two 3.6 m lanes and 0.8 m shoulders.
# A profile changes it per class: output.road_stripes: {primary: {...},
# tertiary: false}; output.road_stripes: false turns every line off.
ROAD_STRIPES = {
    "motorway":  {"centre": "none", "edges": "white"},           # divided: one-way carriageways
    "trunk":     {"centre": "double_yellow", "edges": "white",
                  "road": "RG_Road_Asphalt_E_01", "road_width_m": 10.0},
    "primary":   {"centre": "double_yellow", "edges": "white",
                  "road": "RG_Road_Asphalt_E_01", "road_width_m": 10.0},
    "secondary": {"centre": "double_yellow", "edges": "none"},
    "tertiary":  {"centre": "yellow", "edges": "none"},
}
_STRIPE_KEYS = {"centre", "edges", "road", "road_width_m"}
_CENTRES = ("none", "yellow", "double_yellow")
_EDGES = ("none", "white")
# The RoadWidth every other asphalt class is drawn at (the plugin sets it from
# the `width:` of its roads.layer line). The stock E_01 / E_01_DashedLine are
# 12 m across (10.6 m of asphalt): wider than Highway 1, so a lane to a ranch
# read as the main road. 7 m shows 6.2 m of asphalt (two 3.1 m lanes), still
# over the OSM class width; secondary 8 m (7.1 m). A striped class's
# road_width_m wins; motorway keeps E_03's own 8 m per carriageway.
ROAD_WIDTH_M = {
    "secondary": 8.0, "primary_link": 7.0, "secondary_link": 7.0,
    "tertiary": 7.0, "tertiary_link": 7.0, "residential": 7.0,
    "unclassified": 7.0, "living_street": 6.0,
}
# Lines stop at junctions: a road (not a foot trail or a track) that meets or
# crosses a striped road opens its edge line on that side over the side
# road's width plus JUNCTION_MARGIN_M each way (wider at a slant); a road
# crossing it opens every line. A line ending where its road ends (not at
# another road, not at the map edge) stops END_TRIM_M short.
JUNCTION_TOUCH_M = 2.5            # the road's spline is simplified 2 m off its nodes
JUNCTION_MARGIN_M = 2.0
LANE_MIN_SIN = 0.5                 # an unpaved lane that leaves under 30 degrees is a turnout
# (a shaped side road may run in along the main one before it leaves it)
SHAPED_SIDE = {"reach_m": (8.0, 15.0, 25.0, 40.0), "clear_m": 2.0}
JUNCTION_MIN_SIN = 0.35
# the side road's direction: from the junction to a point this far along it
# (the next reach when that point still lies on the striped road)
JUNCTION_SIDE_REACH_M = (8.0, 15.0)
# another way of the same class meeting a line's end within this angle of
# straight on is the same road going on (its lines join); any other road is
# a junction
CONTINUE_MAX_DEG = 45.0
# A road whose texture carries its own lines (E_01_DashedLine: white edges
# and a dashed centre) and that ends on a striped road stops at that road's
# asphalt edge, overlapping it by this much: run on to the centreline, its
# lines were painted across the main road's lane. Its spline end moves back
# (half - this) / sin(angle) from the junction, at most a third of the road.
BAKED_LINE_PREFABS = frozenset({"RG_Road_Asphalt_E_01_DashedLine"})
SIDE_END_OVERLAP_M = 0.3
NO_JUNCTION = FOOT_TRAILS | {"track", "cycleway"}
END_TRIM_M = 2.0
MIN_LINE_M = SPLINE_SEG_MIN_M
MITER_MAX = 2.0


def fully_qualified_line_prefab(prefab_name: str) -> str | None:
    guid = LINE_PREFAB_GUIDS.get(prefab_name)
    return f"{{{guid}}}{LINE_PREFAB_BASE}/{prefab_name}.et" if guid else None


def road_stripes(overrides=None) -> dict:
    """The stripe table (ROAD_STRIPES) with a profile's output.road_stripes
    laid over it: per class a dict (keys changed), false (no lines) or a whole
    new class. False or "none" for the whole: no lines at all. Raises
    ValueError on an unknown key or value."""
    if overrides is None or overrides is True:
        overrides = {}
    if overrides is False or overrides == "none":
        return {}
    if not isinstance(overrides, dict):
        raise ValueError("output.road_stripes must be a mapping of road class -> "
                         f"settings, or false (got {overrides!r})")
    table = {k: dict(v) for k, v in ROAD_STRIPES.items()}
    for cls, spec in overrides.items():
        cls = str(cls)
        if cls not in OSM_ROAD_TAGS:
            raise ValueError(f"output.road_stripes.{cls}: not a road class "
                             f"(use one of {sorted(OSM_ROAD_TAGS)})")
        if spec is False or spec is None or spec == "none":
            table.pop(cls, None)
            continue
        if not isinstance(spec, dict):
            raise ValueError(f"output.road_stripes.{cls} must be a mapping or false")
        bad = set(spec) - _STRIPE_KEYS
        if bad:
            raise ValueError(f"output.road_stripes.{cls}: unknown key(s) {sorted(bad)} "
                             f"(use {sorted(_STRIPE_KEYS)})")
        table[cls] = {**table.get(cls, {"centre": "none", "edges": "none"}), **spec}
    def word(v):                     # YAML no / false -> none
        return "none" if v is False or v is None else str(v)

    for cls, spec in table.items():
        c, e = word(spec.get("centre", "none")), word(spec.get("edges", "none"))
        if c not in _CENTRES:
            raise ValueError(f"output.road_stripes.{cls}.centre {c!r}: use one of {_CENTRES}")
        if e not in _EDGES:
            raise ValueError(f"output.road_stripes.{cls}.edges {e!r}: use one of {_EDGES}")
        road = spec.get("road")
        if road is not None and road not in STOCK_ROAD_WIDTH_M:
            raise ValueError(f"output.road_stripes.{cls}.road {road!r} is not a stock asphalt "
                             f"road generator ({sorted(STOCK_ROAD_WIDTH_M)})")
        w = spec.get("road_width_m")
        if w is not None:
            try:
                w = float(w)
            except (TypeError, ValueError):
                raise ValueError(f"output.road_stripes.{cls}.road_width_m {w!r} "
                                 "is not a number") from None
            if not 3.0 <= w <= 30.0:
                raise ValueError(f"output.road_stripes.{cls}.road_width_m {w:g}: "
                                 "use 3 to 30 m")
            spec["road_width_m"] = w
        spec["centre"], spec["edges"] = c, e
    return table


def _oneway(v) -> int:
    """1: one way along the digitised direction (OSM oneway=yes/true/1,
    Geofabrik F); -1: against it (OSM -1/reverse, Geofabrik T); 0: both."""
    if v is None or isinstance(v, float):
        return 0
    v = str(v).strip().lower()
    return 1 if v in ("yes", "true", "1", "f") else -1 if v in ("-1", "reverse", "t") else 0


def _is_oneway(v) -> bool:
    return _oneway(v) != 0


def _grade_separated(row) -> bool:
    """A bridge, a tunnel or a way on another OSM layer: a road crossing it
    there passes over or under, it does not meet it."""
    if _is_bridge(row.get("bridge")) or _is_bridge(row.get("tunnel")):
        return True
    lv = row.get("layer")
    try:
        return lv is not None and not (isinstance(lv, float) and math.isnan(lv)) \
            and int(float(lv)) != 0
    except (TypeError, ValueError):
        return False


def road_generator(hw: str, table: dict) -> tuple[str, float | None]:
    """(prefab, RoadWidth or None for the prefab's own) a road class is drawn
    with: a striped class's own `road` / `road_width_m`, else the class prefab
    at ROAD_WIDTH_M (asphalt prefabs only). A paved road without its class's
    lines (`tertiary:paved`) keeps the class's `road` and width."""
    spec = table.get(hw) or {}
    surface, tagged = _surface_word(hw)
    if surface in ("paved", "lined") and class_paved(hw):
        spec = dict(table.get(base_class(hw)) or {})
        if surface == "lined" or spec.get("road") in BAKED_LINE_PREFABS:
            spec.pop("road", None)
        if tagged:
            spec.pop("road_width_m", None)
    prefab = spec.get("road") or tag_for_highway(hw)["prefab"]
    w = spec.get("road_width_m")
    if w is None and (is_unpaved_road(hw) or prefab == PAVED_WALK):
        w = tag_for_highway(hw)["width"]
    elif w is None and prefab in STOCK_ROAD_WIDTH_M:
        w = ROAD_WIDTH_M.get(base_class(hw))
        seen = _surface_word(hw)[1] or (None if w else tag_for_highway(hw)["width"])
        if ":" in hw and seen:               # the asphalt one sees is that wide
            w = round(seen / ASPHALT_SHARE, 1)
    return prefab, (float(w) if w else None)


def drawn_half_width(hw: str, table: dict | None = None) -> float:
    """Half the asphalt one sees of a road class in the game (its generator's
    RoadWidth x ASPHALT_SHARE), never under half its OSM class width;
    non-asphalt prefabs: half the class width."""
    table = road_stripes(None) if table is None else table
    prefab, w = road_generator(hw, table)
    half = float(tag_for_highway(hw)["width"]) / 2
    if prefab in STOCK_ROAD_WIDTH_M:
        share = 0.87 if prefab == "RG_Road_Asphalt_E_03" else ASPHALT_SHARE
        half = max(half, (w or STOCK_ROAD_WIDTH_M[prefab]) * share / 2)
    return half


def road_width(hw: str, table: dict | None = None) -> float:
    """The RoadWidth a class's road is drawn with in the game: the mesh across."""
    prefab, w = road_generator(hw, road_stripes(None) if table is None else table)
    return float(w or STOCK_ROAD_WIDTH_M.get(prefab) or UNPAVED_WIDTH_M.get(prefab)
                 or tag_for_highway(hw)["width"])


def surface_half(hw: str, table: dict | None = None) -> float:
    """Half the road surface that lies on the ground: the mesh of road_width."""
    return road_width(hw, table) / 2


def stripe_lines(spec: dict, prefab: str, road_width_m: float | None,
                 oneway: int = 0) -> list[tuple[str, str, float, float]]:
    """[(kind, paint, offset_m, width_m)] of one striped road: offset to the
    left of the spline's direction (negative: right). Edge lines sit LANE_M
    plus half a line from the centre, kept EDGE_MIN_INSET_M inside the
    asphalt one sees. A one-way road (oneway 1 along the spline, -1 against
    it) has no centre line; the edge on the left of travel is yellow."""
    out = []
    centre, edges = spec.get("centre", "none"), spec.get("edges", "none")
    if centre != "none" and not oneway:
        if centre == "double_yellow":
            o = (CENTRE_GAP_M + CENTRE_LINE_W_M) / 2
            out += [("centre_l", "yellow", o, CENTRE_LINE_W_M),
                    ("centre_r", "yellow", -o, CENTRE_LINE_W_M)]
        else:
            out.append(("centre", "yellow", 0.0, CENTRE_LINE_W_M))
    if edges != "none":
        full = road_width_m or STOCK_ROAD_WIDTH_M.get(prefab, 8.0)
        seen = full * ASPHALT_SHARE / 2
        e = min(LANE_M + EDGE_LINE_W_M / 2, seen - EDGE_MIN_INSET_M - EDGE_LINE_W_M / 2)
        if e > 1.0:
            out += [("edge_l", "yellow" if oneway > 0 else "white", e, EDGE_LINE_W_M),
                    ("edge_r", "yellow" if oneway < 0 else "white", -e, EDGE_LINE_W_M)]
    return out


def _cum(xz: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])


class Way(NamedTuple):
    """Another road a striped line may meet (local metres): its line, half
    the asphalt one sees (drawn_half_width), its class when that class is
    striped (else None), whether it is grade separated (a bridge, a
    tunnel, another OSM layer), and whether it is a paved street (no drive)."""
    line: object
    half: float
    cls: str | None
    level: bool
    paved: bool = True


def continuations(line, others, cls) -> tuple:
    """(start, end): per end of `line`, the index in `others` of the way of
    the same striped class that goes on straight from it (within
    CONTINUE_MAX_DEG; the straightest when there are more), or None."""
    from shapely.geometry import Point
    xy = np.asarray(line.coords, float)[:, :2]
    out = []
    for k, (end, nxt) in enumerate(((xy[0], xy[1]), (xy[-1], xy[-2]))):
        d = end - nxt                         # out of the line through this end
        d = d / (np.hypot(*d) or 1.0)
        best, best_dot = None, math.cos(math.radians(CONTINUE_MAX_DEG))
        pe = Point(end)
        for i, w in enumerate(others):
            if cls is None or w.cls != cls:
                continue
            for oe, inner in ((w.line.coords[0], 1), (w.line.coords[-1], -1)):
                if Point(oe).distance(pe) > JUNCTION_TOUCH_M:
                    continue
                t = min(5.0, w.line.length)
                q = w.line.interpolate(t if inner == 1 else w.line.length - t)
                v = np.array([q.x - oe[0], q.y - oe[1]], float)     # away from the joint
                n = float(np.hypot(*v))
                if n > 1e-6 and float(d @ (v / n)) > best_dot:
                    best, best_dot = i, float(d @ (v / n))
        out.append(best)
    return tuple(out)


def continuation_dirs(line, others, cont=None) -> tuple:
    """(in, out): the direction the way that continues `line` (continuations)
    comes in by at its start and goes on by at its end (unit x, z), or None."""
    cont = continuations(line, others, None) if cont is None else cont
    out = []
    for k, i in enumerate(cont):
        if i is None:
            out.append(None)
            continue
        o = others[i].line
        end = line.coords[0] if k == 0 else line.coords[-1]
        a, b = o.coords[0], o.coords[-1]
        start = math.dist(a[:2], end[:2]) <= math.dist(b[:2], end[:2])
        t = min(5.0, o.length)
        q = o.interpolate(t if start else o.length - t)
        oe = a if start else b
        v = np.array([q.x - oe[0], q.y - oe[1]], float)
        v = v / (np.hypot(*v) or 1.0)
        out.append(v if k == 1 else -v)
    return tuple(out)


def _junction_cuts(line, others, *, on_edge, cont=(None, None),
                   level: bool = False, reach_m=JUNCTION_SIDE_REACH_M,
                   clear_m: float = 0.5, lane_m: float | None = None) -> list[dict]:
    """Where other roads meet `line` (a LineString, local metres): a list of
    {"s": metres along the line, "b": {side: (cot, reach)}} per junction, a
    side ("l"/"r", of the line's direction) for each branch of the other road
    leaving it there: the branch's cot (its angle to the line) and the half
    length of the opening, measured on the line; and {"s", "end": True} where
    the road ends in nothing (a dead end). others: [Way]; cont: the indexes
    of the ways that continue the line at its start and end (continuations),
    no junction. A crossing of a grade-separated way (a bridge over, a
    tunnel under) is none either. A branch is looked at the first of reach_m
    metres along it where it is clear_m off the line. lane_m: an unpaved lane is
    looked at where it is this far off the line (clear of the asphalt); it opens
    its own width only, and nothing where it gets there flatter than
    LANE_MIN_SIN, or never (a gravel turnout: the edge line goes on past it)."""
    from shapely.geometry import Point
    L = line.length
    cuts = []
    a, b = line.coords[0], line.coords[-1]
    for i, w in enumerate(others):
        o = w.line
        if o.distance(line) > JUNCTION_TOUCH_M:
            continue
        hits = []
        inter = line.intersection(o)
        for g in getattr(inter, "geoms", [inter]):
            if g.is_empty:
                continue
            if g.geom_type == "Point":
                hits.append(g)
            else:                                # an overlap: its ends
                hits += [Point(g.coords[0]), Point(g.coords[-1])]
        for end in (o.coords[0], o.coords[-1]):
            p = Point(end)
            if p.distance(line) <= JUNCTION_TOUCH_M:
                hits.append(line.interpolate(line.project(p)))
        seen = []
        for j in hits:
            s0 = line.project(j)
            if any(abs(s0 - t) < 2.0 for t in seen):
                continue
            seen.append(s0)
            o_end = min(Point(o.coords[0]).distance(j), Point(o.coords[-1]).distance(j))
            if o_end <= JUNCTION_TOUCH_M:
                if s0 <= JUNCTION_TOUCH_M and cont[0] == i:
                    continue                     # the way before, same road
                if s0 >= L - JUNCTION_TOUCH_M and cont[1] == i:
                    continue                     # the way after
            elif (level or w.level) and JUNCTION_TOUCH_M < s0 < L - JUNCTION_TOUCH_M:
                continue                         # passes over or under
            p0 = line.interpolate(max(0.0, s0 - 1.0))
            p1 = line.interpolate(min(L, s0 + 1.0))
            tx, tz = p1.x - p0.x, p1.y - p0.y
            n = math.hypot(tx, tz) or 1.0
            tx, tz = tx / n, tz / n
            t0 = o.project(j)
            branches = {}
            for sgn in (-1.0, 1.0):              # both ways along the other road
                for d in reach_m:
                    t = min(max(t0 + sgn * d, 0.0), o.length)
                    if abs(t - t0) < 3.0:
                        break                    # it ends here
                    q = o.interpolate(t)
                    lane = lane_m is not None and not w.paved
                    if q.distance(line) < (lane_m if lane else clear_m):
                        continue                 # still on the line: further
                    ux, uz = q.x - j.x, q.y - j.y
                    du = math.hypot(ux, uz) or 1.0
                    ux, uz = ux / du, uz / du
                    sin = tx * uz - tz * ux      # > 0: on the left
                    cos = tx * ux + tz * uz
                    sf = math.copysign(max(abs(sin), JUNCTION_MIN_SIN), sin)
                    side = "l" if sin > 0 else "r"
                    reach = (w.half + JUNCTION_MARGIN_M) / abs(sf)
                    if lane:
                        if abs(sin) < LANE_MIN_SIN:
                            break
                        reach = w.half / abs(sf)
                    cot = cos / sf
                    old = branches.get(side)
                    if old is None or reach > old[1]:
                        branches[side] = (cot, reach)
                    break
            if branches:
                cuts.append({"s": s0, "b": branches})
    # a dead end: lines stop short (not at a junction or the map edge)
    for s_end, pt in ((0.0, a), (L, b)):
        p = Point(pt)
        if on_edge(pt) or any(w.line.distance(p) <= JUNCTION_TOUCH_M for w in others):
            continue
        cuts.append({"s": s_end, "end": True})
    return cuts


def trim_at_striped(line, ways):
    """`line` (a LineString, local metres) with each end that touches a
    striped road (ways: [Way], .cls set) moved back to that road's asphalt
    edge (drawn half width less SIDE_END_OVERLAP_M, along the line, by the
    angle it meets it at), never more than a third of the line."""
    from shapely.geometry import Point
    from shapely.ops import substring
    L = line.length
    cut = [0.0, 0.0]
    for k, (end, inner) in enumerate(((line.coords[0], min(5.0, L)),
                                      (line.coords[-1], max(0.0, L - 5.0)))):
        pe = Point(end)
        best = None
        for w in ways:
            if w.cls is None:
                continue
            d = w.line.distance(pe)
            if d <= JUNCTION_TOUCH_M and (best is None or d < best[0]):
                best = (d, w)
        if best is None:
            continue
        w = best[1]
        t0 = w.line.project(pe)
        p0 = w.line.interpolate(max(0.0, t0 - 2.0))
        p1 = w.line.interpolate(min(w.line.length, t0 + 2.0))
        tx, tz = p1.x - p0.x, p1.y - p0.y
        q = line.interpolate(inner)
        ux, uz = q.x - end[0], q.y - end[1]
        nt, nu = math.hypot(tx, tz), math.hypot(ux, uz)
        if nt < 1e-6 or nu < 1e-6:
            continue
        sin = abs(tx * uz - tz * ux) / (nt * nu)
        reach = max(0.0, w.half - SIDE_END_OVERLAP_M) / max(sin, JUNCTION_MIN_SIN)
        cut[k] = min(reach, L / 3)
    if cut == [0.0, 0.0]:
        return line
    return substring(line, cut[0], L - cut[1])


# roadshape's `joins`: a road ends at the asphalt edge of the bigger road it
# meets (SIDE_END_OVERLAP_M inside it), and no corner of it reaches its painted
# edge line. What is left of a road between two cuts is drawn from MIN_PIECE_M.
JOIN_STEP_M = 0.25            # 0.5 m ended side roads 0.1 m short of the asphalt
JOIN_NEAR_M = 14.0
JOIN_PAST_M = 25.0            # a slanting road gives way this far past the asphalt at most
# Where neither road carries painted lines (a town's lanes) a slanting road
# runs on until its far corner is on the asphalt too, to this near the bigger
# road's middle: stopped by the near corner, it left a wedge of earth.
PLAIN_JOIN_MIN_M = 0.5
MIN_PIECE_M = 5.0
SAME_LINE_M = 1.0             # two unpaved roads this near each other ...
SAME_LINE_RUN_M = 8.0         # ... for this long are the same road drawn twice


def trim_joins(lines: list, ways: list, table: dict) -> tuple[list, dict]:
    """Each of `lines` ([LineStrings] per row, local metres) without its parts on
    a bigger road. ways: per row (road number: the smaller goes first, highway,
    grade separated, may be cut, one way). Returns (lines, counts)."""
    import shapely
    from shapely.geometry import LineString
    from shapely.ops import substring
    flat, whose = [], []
    for r, ls in enumerate(lines):
        for ln in ls:
            flat.append(ln)
            whose.append(r)
    tree = shapely.STRtree(flat)
    info = []
    for hw in (w[1] for w in ways):
        prefab, _w = road_generator(hw, table)
        half, paved = drawn_half_width(hw, table), prefab in STOCK_ROAD_WIDTH_M
        paint = [abs(o) + w / 2 for _k, _p, o, w in stripe_lines(table[hw], prefab, _w)] \
            if hw in table else []
        plain = not paint and prefab not in BAKED_LINE_PREFABS
        info.append((half, paved, max(paint, default=half * 0.8), road_width(hw, table) / 2, plain))
    out, n = [], {"cut": 0, "dropped": 0, "metres": 0.0}
    for r, ls in enumerate(lines):
        num, hw, apart, may, oneway = ways[r]
        if not may or apart:
            out.append(list(ls))
            continue
        keep = []
        for ln in ls:
            L = ln.length
            m = max(2, int(math.ceil(L / JOIN_STEP_M)) + 1)
            s = np.linspace(0.0, L, m)
            pts = shapely.line_interpolate_point(ln, s)
            xy = shapely.get_coordinates(pts)
            d = np.gradient(xy, axis=0)
            d /= np.maximum(np.hypot(*d.T), 1e-9)[:, None]
            gone = np.zeros(m, bool)
            per_m = (m - 1) / L
            for k in tree.query(ln, predicate="dwithin", distance=JOIN_NEAR_M):
                o = whose[k]
                onum, ohw, oapart, _m, ooneway = ways[o]
                if onum >= num:
                    continue
                half, paved, paint, _h, plain = info[o]
                big = flat[k]
                shapely.prepare(big)
                near = np.flatnonzero(shapely.dwithin(big, pts, JOIN_NEAR_M))
                if not len(near):
                    continue
                p, dist = xy[near], np.full(m, np.inf)
                at = shapely.line_locate_point(big, pts[near])
                foot, a, b = (shapely.get_coordinates(shapely.line_interpolate_point(big, np.clip(
                    at + by, 0.0, big.length))) for by in (0.0, -0.5, 0.5))
                dist[near] = np.hypot(*(p - foot).T)
                if not paved or (hw == ohw and oneway and ooneway):
                    # unpaved, or the two carriageways of one road: only a road drawn twice
                    gone |= _runs(dist < SAME_LINE_M, SAME_LINE_RUN_M * per_m)
                    continue
                t = (b - a) / np.maximum(np.hypot(*(b - a).T), 1e-9)[:, None]
                # past the big road's end (its next way, or nothing, is there)
                on = ((p - foot) * t).sum(axis=1)
                past = ((at <= 0.01) & (on < -0.3)) | ((at >= big.length - 0.01) & (on > 0.3))
                dist[near[past]] = np.inf
                cos = np.zeros(m)
                cos[near] = np.abs((t * d[near]).sum(axis=1))
                if oapart:          # over or under it, unless the road ends on it
                    dist[np.r_[dist[0] > JUNCTION_TOUCH_M, dist[-1] > JUNCTION_TOUCH_M]
                         [(s > L / 2).astype(int)] | (np.minimum(s, L - s) > JOIN_PAST_M)] = np.inf
                inner = half - SIDE_END_OVERLAP_M
                if is_unpaved_road(hw):
                    # dirt lies under the asphalt and its paint: it runs on until both
                    # its corners are under there, so no bare wedge stays between
                    gone |= dist < np.maximum(inner - info[r][3] * cos, SIDE_END_OVERLAP_M)
                    continue
                elif plain and info[r][4]:
                    gone |= dist < np.maximum(inner - info[r][3] * cos, PLAIN_JOIN_MIN_M)
                    continue
                core = dist < inner
                wide = dist < np.maximum(inner, paint + info[r][3] * cos)
                gone |= core | _touching(wide, core, JOIN_PAST_M * per_m)
            if not gone.any():
                keep.append(ln)
                continue
            edge = np.flatnonzero(np.diff(np.r_[False, ~gone, False].astype(int)))
            left = [(s[a], s[b - 1]) for a, b in zip(edge[::2], edge[1::2])]
            parts = [(a, b) for a, b in left if b - a >= min(MIN_PIECE_M, L * 0.999)]
            n["cut"] += 1
            n["dropped"] += not parts
            n["metres"] += L - sum(b - a for a, b in parts)
            keep += [LineString(substring(ln, a, b).coords) for a, b in parts]
        out.append(keep)
    n["metres"] = round(n["metres"], 1)
    return out, n


FLUSH_M = 0.3                 # spline ends this near each other are one road


def flush_ends(drawn: list[dict]) -> None:
    """Marks (d["flush"] = [start, end], in place) the ends of the splines of one
    roads.layer that get no end piece: the game's road thins out over its last
    4 m, which left a strip of dirt across the road wherever one spline takes
    over from the next (a long way is cut in parts, a way changes its tags) and
    before the asphalt a side road ends on. drawn: {"pts", "deck", "prefab",
    "paved", "dirt": is_unpaved_road, "half": drawn half width, "flush"} per spline. An end is flush where a
    spline of the same prefab, or both paved, goes on from it, and a paved end on
    the asphalt of another road. A driveway or track keeps its fade on asphalt; a dirt
    road does not (it goes under the edge), nor where it goes on in asphalt."""
    import shapely
    from shapely.geometry import LineString, Point
    from .roadshape import catmull
    ok = [i for i, d in enumerate(drawn) if not d["deck"] and len(d["pts"]) > 1]
    if not ok:
        return
    xz = {i: np.array([(p["x"], p["z"]) for p in drawn[i]["pts"]], float) for i in ok}
    lines = [LineString(catmull(xz[i], 2.0)) for i in ok]
    tree = shapely.STRtree(lines)
    widest = max(drawn[i]["half"] for i in ok)
    for i in ok:
        d, q = drawn[i], xz[i]
        for k, (end, inner) in enumerate(((q[0], q[1]), (q[-1], q[-2]))):
            if d["flush"][k]:
                continue
            for j in tree.query(Point(end), predicate="dwithin", distance=widest + d["half"]):
                o, oq = drawn[ok[j]], xz[ok[j]]
                if ok[j] == i:
                    continue
                both = d["paved"] and o["paved"]
                dirt = d.get("dirt") and o["paved"] or d["paved"] and o.get("dirt")
                if both or dirt or d["prefab"] == o["prefab"]:
                    out = end - inner
                    if any(np.hypot(*(a - end)) <= FLUSH_M and float((b - a) @ out) > 0
                           for a, b in ((oq[0], oq[1]), (oq[-1], oq[-2]))):
                        d["flush"][k] = True           # it goes on there
                # (a slanting one ends when its near corner is on it: trim_joins)
                if (both or d.get("dirt") and o["paved"]) and \
                        lines[j].distance(Point(end)) <= o["half"] + d["half"] - 0.3:
                    d["flush"][k] = True               # on the other road's asphalt
                if d["flush"][k]:
                    break


def _runs(mask, least: float):
    """`mask` without its runs shorter than `least` points."""
    out = np.zeros(len(mask), bool)
    e = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int)))
    for a, b in zip(e[::2], e[1::2]):
        out[a:b] = b - a >= least
    return out


def _touching(wide, core, reach: float):
    """The points of `wide` joined to `core` through `wide`, at most `reach` away."""
    out = np.zeros(len(wide), bool)
    e = np.flatnonzero(np.diff(np.r_[False, wide | core, False].astype(int)))
    for a, b in zip(e[::2], e[1::2]):
        c = np.flatnonzero(core[a:b])
        if len(c):
            i = np.arange(b - a)
            near = np.searchsorted(c, i).clip(0, len(c) - 1)
            gap = np.minimum(np.abs(i - c[near]), np.abs(i - c[np.maximum(near - 1, 0)]))
            out[a:b] = gap <= reach
    return out


def _gap(cut, side, off):
    """(from, to) of the opening a junction cut makes in a line `off` metres
    to the left of the road: centred where the branch on `side` crosses that
    line (s + off x cot), its half length the branch's reach."""
    cot, reach = cut["b"][side]
    c = cut["s"] + off * cot
    return c - reach, c + reach



def _mitre(n0: np.ndarray, n1: np.ndarray) -> np.ndarray:
    """The offset direction at a vertex between two segment normals: their
    bisector, lengthened so the offset line keeps its distance (capped)."""
    m = n0 + n1
    lm = float(np.hypot(*m))
    if lm < 1e-6:
        return n1
    m = m / lm
    return m / max(float(m @ n1), 1.0 / MITER_MAX)


def _offset_piece(xz: np.ndarray, y: np.ndarray, s: np.ndarray, s_a: float, s_b: float,
                  off: float, end_dirs=(None, None), even_m: float | None = None) -> list[dict]:
    """The centreline between s_a and s_b moved `off` to its left (mitred
    vertex normals), points kept SPLINE_SEG_MIN_M..SPLINE_SEG_MAX_M apart.
    end_dirs: the direction (unit x, z) the road comes in by at its start and
    goes on by at its end, when another way of it continues there: the line's
    end is then mitred like a bend, so the next way's line meets it."""
    seg = np.diff(xz, axis=0)
    seg_len = np.maximum(np.hypot(*seg.T), 1e-9)
    d = seg / seg_len[:, None]
    nseg = np.stack([-d[:, 1], d[:, 0]], axis=1)          # left of travel (x east, z north)

    def left(v):
        return np.array([-v[1], v[0]], float)

    def normal_at_vertex(i):
        if i == 0:
            return nseg[0] if end_dirs[0] is None else _mitre(left(end_dirs[0]), nseg[0])
        if i == len(xz) - 1:
            return nseg[-1] if end_dirs[1] is None else _mitre(nseg[-1], left(end_dirs[1]))
        return _mitre(nseg[i - 1], nseg[i])

    def at(sv):
        if sv <= 1e-6:
            return xz[0] + normal_at_vertex(0) * off, float(y[0])
        if sv >= s[-1] - 1e-6:
            return xz[-1] + normal_at_vertex(len(xz) - 1) * off, float(y[-1])
        k = int(np.clip(np.searchsorted(s, sv, "right") - 1, 0, len(seg) - 1))
        t = (sv - s[k]) / seg_len[k]
        p = xz[k] + seg[k] * t
        return p + nseg[k] * off, float(y[k] + (y[k + 1] - y[k]) * t)

    pts = []
    p, yy = at(s_a)
    pts.append((p, yy))
    for i in range(len(xz)):
        if s_a + 1e-6 < s[i] < s_b - 1e-6:
            pts.append((xz[i] + normal_at_vertex(i) * off, float(y[i])))
    p, yy = at(s_b)
    pts.append((p, yy))
    if even_m:                        # a fine curve: points evenly along the line
        from .roadshape import spaced
        q = spaced(np.array([(p[0], yy, p[1]) for p, yy in pts])[:, [0, 2, 1]], even_m)
        return [{"x": float(a), "y": float(c), "z": float(b)} for a, b, c in q]
    # spacing: no segment under the minimum (the end stays), none over the maximum
    keep = [pts[0]]
    for q in pts[1:-1]:
        if np.hypot(*(q[0] - keep[-1][0])) >= SPLINE_SEG_MIN_M:
            keep.append(q)
    if len(keep) > 1 and np.hypot(*(pts[-1][0] - keep[-1][0])) < SPLINE_SEG_MIN_M:
        keep.pop()
    keep.append(pts[-1])
    out = [keep[0]]
    for q in keep[1:]:
        gap = float(np.hypot(*(q[0] - out[-1][0])))
        n = math.ceil(gap / SPLINE_SEG_MAX_M - 1e-9)
        a = out[-1]
        for k in range(1, n):
            f = k / n
            out.append((a[0] + (q[0] - a[0]) * f, a[1] + (q[1] - a[1]) * f))
        out.append(q)
    return [{"x": float(p[0]), "y": float(yy), "z": float(p[1])} for p, yy in out]


def road_markings(pts: list[dict], lines: list, cuts: list,
                  end_dirs=(None, None),
                  even_m: float | None = None) -> list[tuple[str, str, float, float, list[dict]]]:
    """[(kind, paint, offset, width, points)] of one road's lines: each line
    split where the junction cuts (_junction_cuts) open it, pieces under
    MIN_LINE_M dropped. even_m: pts are a fine curve; each line takes points
    this far apart on it."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    y = np.array([p["y"] for p in pts], float)
    s = _cum(xz)
    L = float(s[-1])
    out = []
    for kind, paint, off, width in lines:
        side = "l" if off > 0 else "r"
        gaps = [(c["s"] - END_TRIM_M, c["s"] + END_TRIM_M) for c in cuts if c.get("end")]
        joins = [c for c in cuts if not c.get("end")]
        if kind.startswith("centre"):
            # a centre line opens only where a road crosses (a side road's
            # mouth is painted over, as on the real road): one road over it,
            # or two ways meeting it from both sides at the same place
            def at(c):
                return _gap(c, side if side in c["b"] else next(iter(c["b"])), off)
            gaps += [at(c) for c in joins if len(c["b"]) == 2]
            ones = [c for c in joins if len(c["b"]) == 1]
            for c1 in ones:
                for c2 in ones:
                    if "l" in c1["b"] and "r" in c2["b"]:
                        g1, g2 = at(c1), at(c2)
                        if min(g1[1], g2[1]) > max(g1[0], g2[0]):
                            gaps += [g1, g2]
        else:
            # an edge line opens on its own side, where the side road's
            # centreline crosses it, by the side road's half width + margin
            gaps += [_gap(c, side, off) for c in joins if side in c["b"]]
        gaps = sorted((max(0.0, a), min(L, b)) for a, b in gaps)
        runs, cur = [], 0.0
        for a, b in gaps:
            if b <= cur:
                continue
            if a > cur:
                runs.append((cur, a))
            cur = max(cur, b)
        if cur < L:
            runs.append((cur, L))
        for a, b in runs:
            if b - a >= MIN_LINE_M:
                out.append((kind, paint, off, width,
                            _offset_piece(xz, y, s, a, b, off, end_dirs, even_m)))
    return out


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #
def _sample_dem(dem: np.ndarray, area: TerrainArea, east: float, north: float) -> float:
    """Elevation at a CRS point via the area transform; 0.0 off-grid / nodata."""
    inv = ~area.transform
    col, row = inv * (east, north)
    eps = 1e-6                                # a point on the map edge (clipped roads end there)
    if -eps <= row <= area.rows + eps and -eps <= col <= area.cols + eps:
        r = min(max(int(row), 0), area.rows - 1)
        c = min(max(int(col), 0), area.cols - 1)
        v = float(dem[r, c])
        if math.isfinite(v) and v != area.nodata:
            return v
    return 0.0


def _smooth_profile(pts: list[dict], max_grade: float,
                    median_m: float = PROFILE_MEDIAN_M,
                    mean_m: float = PROFILE_MEAN_M) -> list[dict]:
    """Heights along a densified line, de-spiked, smoothed and grade-capped.
    Windows are measured along the line, so uneven vertex spacing is fine."""
    n = len(pts)
    if n < 3:
        return pts
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    y = np.array([p["y"] for p in pts], float)

    def window(i, half, at_least=1):
        lo = int(np.searchsorted(s, s[i] - half, "left"))
        hi = int(np.searchsorted(s, s[i] + half, "right"))
        while hi - lo < min(at_least, n):           # the line's ends: reach inward
            if lo > 0 and (hi >= n or i - lo <= hi - 1 - i):
                lo -= 1
            else:
                hi += 1
        return lo, hi

    med = np.empty(n)
    for i in range(n):
        lo, hi = window(i, median_m / 2, at_least=5)
        med[i] = np.median(y[lo:hi])
    mean = np.empty(n)
    for i in range(n):
        lo, hi = window(i, mean_m / 2)
        w = 1.0 - np.abs(s[lo:hi] - s[i]) / (mean_m / 2 + 1e-9)   # triangular
        mean[i] = float(np.sum(w * med[lo:hi]) / np.sum(w))
    # cap the grade: alternate forward and backward passes until both hold
    y = mean
    for _ in range(50):
        before = y.copy()
        for i in range(1, n):
            d = (s[i] - s[i - 1]) * max_grade
            y[i] = min(max(y[i], y[i - 1] - d), y[i - 1] + d)
        for i in range(n - 2, -1, -1):
            d = (s[i + 1] - s[i]) * max_grade
            y[i] = min(max(y[i], y[i + 1] - d), y[i + 1] + d)
        if np.allclose(before, y, atol=1e-3):
            break
    return [{**p, "y": float(v)} for p, v in zip(pts, y)]


def _simplify(pts: list[dict], max_pts: int = MAX_SPLINE_POINTS,
              h_tol: float = H_TOL_M, v_tol: float = V_TOL_M) -> list[dict]:
    """Ramer-Douglas-Peucker on horizontal AND vertical error, so a vertex that
    holds the road on a rise is kept even when the plan view barely moves.

    The tolerances are never loosened to fit `max_pts`: a long road keeps every
    vertex it needs and `_chunk` splits it into several splines. (Loosening the
    vertical tolerance let long roads bridge dips, and Workbench's road
    generator then raised the ground to meet them.)"""
    if len(pts) < 3:
        return pts

    def rdp(points, ht, vt):
        if len(points) <= 2:
            return list(points)
        for i in range(1, len(points) - 1):         # a rounded corner's arc stays whole
            if points[i].get("keep"):
                return rdp(points[:i + 1], ht, vt)[:-1] + rdp(points[i:], ht, vt)
        ax, ay, az = points[0]["x"], points[0]["y"], points[0]["z"]
        bx, by, bz = points[-1]["x"], points[-1]["y"], points[-1]["z"]
        dx, dz = bx - ax, bz - az
        seg = dx * dx + dz * dz
        worst, idx = 0.0, 0
        for i in range(1, len(points) - 1):
            p = points[i]
            if seg == 0:
                t = 0.0
                h = math.hypot(p["x"] - ax, p["z"] - az)
            else:
                t = max(0.0, min(1.0, ((p["x"] - ax) * dx + (p["z"] - az) * dz) / seg))
                h = math.hypot(p["x"] - (ax + t * dx), p["z"] - (az + t * dz))
            v = abs(p["y"] - (ay + t * (by - ay)))
            ratio = max(h / ht if ht > 0 else 0.0, v / vt if vt > 0 else 0.0)
            if ratio > worst:
                worst, idx = ratio, i
        if worst > 1.0:
            return rdp(points[:idx + 1], ht, vt)[:-1] + rdp(points[idx:], ht, vt)
        return [points[0], points[-1]]

    return rdp(pts, h_tol, v_tol)


def _round_corners(dense: list[dict], kept: list[dict], radius: float) -> list[dict]:
    """Replace each sharp corner of the simplified line (`kept`, dicts of `dense`)
    with an arc of `radius` through the dense line, heights read off the dense
    profile by distance along the line. Returns a new dense list."""
    pos = {id(p): i for i, p in enumerate(dense)}
    try:
        idx = [pos[id(p)] for p in kept]
    except KeyError:
        return dense
    if len(idx) < 3:
        return dense
    s = np.concatenate([[0.0], np.cumsum([math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                                          for p, q in zip(dense, dense[1:])])])
    ys = np.array([p["y"] for p in dense])
    cuts = []                                    # (s_from, s_to, arc points)
    for j in range(1, len(idx) - 1):
        a, c, b = (dense[idx[j - 1]], dense[idx[j]], dense[idx[j + 1]])
        u = np.array([c["x"] - a["x"], c["z"] - a["z"]]); lu = np.hypot(*u)
        v = np.array([b["x"] - c["x"], b["z"] - c["z"]]); lv = np.hypot(*v)
        if lu < 1e-6 or lv < 1e-6:
            continue
        u, v = u / lu, v / lv
        turn = math.acos(max(-1.0, min(1.0, float(u @ v))))
        if math.degrees(turn) < CORNER_MIN_DEG or turn > math.radians(170):
            continue
        # cut back along both legs, never past half a leg or the last cut
        d = min(radius * math.tan(turn / 2), 0.5 * lu, 0.5 * lv)
        sc = s[idx[j]]
        if cuts and sc - d < cuts[-1][1]:
            continue
        r = d / math.tan(turn / 2)
        cx, cz = c["x"], c["z"]
        p0 = np.array([cx, cz]) - u * d
        normal = np.array([-u[1], u[0]]) * (1 if (u[0] * v[1] - u[1] * v[0]) > 0 else -1)
        centre = p0 + normal * r
        a0 = math.atan2(*(p0 - centre)[::-1])
        sweep = turn * (1 if (u[0] * v[1] - u[1] * v[0]) > 0 else -1)
        n = max(2, math.floor(r * turn / CORNER_ARC_STEP_M))
        arc = []
        for k in range(n + 1):
            t = a0 + sweep * k / n
            px, pz = centre[0] + r * math.cos(t), centre[1] + r * math.sin(t)
            arc.append({**c, "x": float(px), "z": float(pz), "keep": True,
                        "y": float(np.interp(sc - d + 2 * d * k / n, s, ys))})
        cuts.append((sc - d, sc + d, arc))
    if not cuts:
        return dense
    out, k, done = [], 0, set()
    for i, p in enumerate(dense):
        while k < len(cuts) and s[i] > cuts[k][1]:
            k += 1
        if k < len(cuts) and s[i] >= cuts[k][0]:      # inside a cut: the arc instead
            if k not in done:
                out.extend(cuts[k][2])
                done.add(k)
            continue
        out.append(p)
    # two corners cut back to the same leg midpoint: one point there, not two
    return [p for i, p in enumerate(out)
            if i == 0 or math.hypot(p["x"] - out[i - 1]["x"], p["z"] - out[i - 1]["z"]) > 1e-3]


def _even_out(dense: list[dict], kept: list[dict], max_seg: float = SPLINE_SEG_MAX_M) -> list[dict]:
    """Put back dense points between simplified vertices so no spline segment is
    longer than `max_seg` (spread evenly along each stretch). `kept` must be
    the very dicts of `dense` that `_simplify` kept."""
    pos = {id(p): i for i, p in enumerate(dense)}
    try:
        idx = [pos[id(p)] for p in kept]
    except KeyError:
        return kept
    s = [0.0]
    for p, q in zip(dense, dense[1:]):
        s.append(s[-1] + math.hypot(q["x"] - p["x"], q["z"] - p["z"]))
    chosen = [idx[0]]
    for a, b in zip(idx, idx[1:]):
        cur = a
        while s[b] - s[cur] > max_seg + 1e-9:
            left = s[b] - s[cur]
            target = s[cur] + left / math.ceil(left / max_seg - 1e-9)
            reach = [m for m in range(cur + 1, b) if s[m] - s[cur] <= max_seg + 1e-9]
            if not reach:                       # a dense gap longer than max_seg
                break
            cur = min(reach, key=lambda m: abs(s[m] - target))
            chosen.append(cur)
        chosen.append(b)
    # no segment under SPLINE_SEG_MIN_M: drop the later point (the line's last
    # point stays; the one before it goes instead)
    keep = [chosen[0]]
    for i in chosen[1:]:
        if s[i] - s[keep[-1]] >= SPLINE_SEG_MIN_M:
            keep.append(i)
    if keep[-1] != chosen[-1]:
        if len(keep) > 1 and s[chosen[-1]] - s[keep[-1]] < SPLINE_SEG_MIN_M:
            keep.pop()
        keep.append(chosen[-1])
    return [dense[i] for i in keep]


def _chunk(pts: list[dict], max_pts: int = MAX_SPLINE_POINTS) -> list[list[dict]]:
    """Split an over-long line into splines that share their boundary vertex, so
    the parts meet exactly with no seam to clean up."""
    if len(pts) <= max_pts:
        return [pts]
    chunks, start = [], 0
    while start < len(pts) - 1:
        end = min(start + max_pts, len(pts))
        chunks.append(pts[start:end])
        if end >= len(pts):
            break
        start = end - 1          # shared vertex
    return chunks


def _iter_lines(geom):
    """Yield each LineString coordinate list from a (Multi)LineString, or the
    lines of a GeometryCollection (what clipping a road can leave)."""
    gt = getattr(geom, "geom_type", None)
    if gt == "LineString":
        yield list(geom.coords)
    elif gt in ("MultiLineString", "GeometryCollection"):
        for part in geom.geoms:
            yield from _iter_lines(part)


# --------------------------------------------------------------------------- #
# Writer
# --------------------------------------------------------------------------- #
_HEADER = (
    "// Roads + trails layer for the Arma Reforger World Editor.\n"
    "// One spline-only SplineShapeEntity per road/trail, in local metres from\n"
    "// the map SW corner (+X east, +Z north), Y sampled from the heightmap.\n"
    "//\n"
    "// To place the roads: in Workbench search the Resource Browser for the\n"
    "// `fq:` prefab named on each entity (or just `RG_`), and drag a\n"
    "// RoadGeneratorEntity onto the SplineShapeEntity (it must be a direct\n"
    "// child). Do it once per surface group. A nested generator cannot be\n"
    "// written into this file: it hangs the editor at 4% on world load.\n"
    "// Per-road detail is in Reference/roads_reference.csv.\n"
)


def _is_bridge(v) -> bool:
    """True for a road row's `bridge` value that says bridge (Geofabrik "T",
    OSM "yes", "viaduct", ...); False for none, "F", "no" and blanks."""
    if v is None or isinstance(v, float):      # NaN: the tag is absent
        return False
    return str(v).strip().lower() not in ("", "f", "no", "false", "0", "none", "nan")


def _guardrails(layer_path: str, dem: np.ndarray, area: TerrainArea, ref_csv_path: str) -> dict:
    """objects/guardrails.csv for the roads just written (guardrails.py): crash
    barriers where a main road has a drop beside it."""
    from .guardrails import write_guardrails
    rep = write_guardrails(layer_path, dem, area, os.path.dirname(os.path.abspath(ref_csv_path)))
    if rep["pieces"]:
        print(f"  guard rails: {rep['pieces']} pieces on {rep['length_m']:.0f} m of main road "
              f"with a drop over {rep['drop_m']:g} m beside it")
    return rep


def surface_report(roads) -> dict:
    """The roads (no foot trails) by what they are drawn as and by where that comes
    from (roadsurface.resolve), in number and km: {"drawn": {...}, "from": {...}}."""
    rep = {"drawn": {}, "from": {}}
    if roads is None or not len(roads):
        return rep
    froms = list(roads["surface_from"]) if "surface_from" in roads.columns else ["class"] * len(roads)
    for hw, g, src in zip(roads["highway"], roads.geometry, froms):
        hw = hw if isinstance(hw, str) else ""
        if base_class(hw) in FOOT_TRAILS or g is None or g.is_empty:
            continue
        for part, key in (("drawn", tag_for_highway(hw)["surface"]),
                          ("from", src if isinstance(src, str) else "class")):
            d = rep[part].setdefault(key, {"roads": 0, "km": 0.0})
            d["roads"] += 1
            d["km"] += g.length / 1000
    for part in rep.values():
        for d in part.values():
            d["km"] = round(d["km"], 1)
    return rep


_MARKINGS_HEADER = (
    "// Painted road lines for the Arma Reforger World Editor (Biome Brain).\n"
    "// One SplineShapeEntity per line, beside its road in roads.layer (`of:`),\n"
    "// local metres from the map SW corner (+X east, +Z north). Each names a\n"
    "// stock line generator (`fq:`) and its RoadWidth (`width:`, metres).\n"
    "// The Biome Brain plugin puts that generator under each spline.\n"
)


def _write_markings(path: str, entities: list[str]) -> None:
    with open(path, "w") as f:
        if entities:
            f.write(_MARKINGS_HEADER + "\n" + "\n".join(entities) + "\n")
        else:
            f.write(_MARKINGS_HEADER + "// No painted lines in this area.\n")


def _spline_entity(name: str, head: str, chunk: list[dict]) -> str:
    origin = chunk[0]
    body = [f"SplineShapeEntity {name} {{ // {head}",
            f' coords {origin["x"]:.3f} {origin["y"]:.3f} {origin["z"]:.3f}',
            ' Points {']
    for j, p in enumerate(chunk):
        body.append(
            f'  ShapePoint sp_{j} {{\n'
            f'   Position {p["x"] - origin["x"]:.3f} '
            f'{p["y"] - origin["y"]:.3f} {p["z"] - origin["z"]:.3f}\n'
            f'  }}')
    body.append(' }')
    body.append('}')
    return "\n".join(body)


def write_roads_layer(roads_gdf, area: TerrainArea, dem: np.ndarray, out_path: str,
                      *, ref_csv_path: str | None = None, debug: bool = False,
                      guardrails: bool = True, stripes=None,
                      bridges: dict | None = None, shape: dict | None = None) -> dict:
    """Write `roads.layer` (and an optional reference CSV) from road LINES in the
    grid CRS (as `roads.load_roads` returns). Returns a report dict with counts,
    the output files, and how many splines were skipped or chunked. With
    ref_csv_path and `guardrails` on, objects/guardrails.csv on `dem` too (a
    bundle build lays them later, on its final heights: place_bundle_objects).

    road_markings.layer beside it holds the painted lines of the striped
    roads (ROAD_STRIPES, with a profile's output.road_stripes as `stripes`);
    a striped class may take another generator and RoadWidth (`width:` on
    its roads.layer line).

    `bridges` (bridges.settings of the profile; None = off): a bridge way over a
    gap gets a straight deck spline marked `bridge: deck`, and objects/bridges.csv.
    A deck gets no painted lines: the stock deck carries its own asphalt (no
    centre line), and a line spline on it would lie in the deck's plane.

    `shape` (roadshape.settings): roads_gdf came through roadshape.shape_roads.
    With `curve` the splines keep that curve, their points evenly apart, and the
    painted lines are cut from it; with `joins` a road stops at the asphalt edge
    of the bigger road it meets. report["bad_segments"] counts the segments the
    game will call invalid (roadshape.bad_segments)."""
    from . import roadshape
    from . import bridges as bridgemod
    planner = bridgemod.Planner(bridges, dem, area) if bridges else None
    report = {"counts": {"roads": 0, "trails": 0, "splines": 0},
              "files": {}, "skipped": 0, "chunked": 0,
              "markings": {"roads": 0, "lines": 0, "length_m": 0.0},
              "bad_segments": {"roads": 0, "segments": 0},
              "surfaces": surface_report(roads_gdf)}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    table = road_stripes(stripes)
    markings_path = os.path.join(os.path.dirname(os.path.abspath(out_path)), MARKINGS_FILE)

    if roads_gdf is None or len(roads_gdf) == 0:
        with open(out_path, "w") as f:
            f.write(_HEADER + "// No roads or trails found in this area.\n")
        _write_markings(markings_path, [])
        report["files"]["roads.layer"] = os.path.basename(out_path)
        report["files"][MARKINGS_FILE] = MARKINGS_FILE
        bridgemod.finish(planner, report, out_path, ref_csv_path)
        if ref_csv_path and guardrails:       # no roads: no rails either
            report["guardrails"] = _guardrails(out_path, dem, area, ref_csv_path)
        return report

    import shapely
    from shapely import affinity
    from shapely.geometry import LineString, box

    left, bottom, right, top = area.bounds
    # clip to the map: a vertex past the edge has no ground under it (height 0)
    inside = box(left, bottom, right, top)

    def clip(g):                      # a line that crosses itself comes back in pieces
        return g if inside.contains(g) else g.intersection(inside)

    drawn: list[dict] = []                # the splines, written once all ends are known
    marks: list[str] = []
    csv_rows = ["road_index,highway,surface,width_m,prefab,fq,point_count,surface_from,"
                "generator_width_m,markings,bridge"]
    idx = 0

    # every road a line may meet, in local metres: (row, Way), its half
    # width the asphalt drawn in the game (a side road's mouth opens that wide)
    others = []
    if table:
        for rno, (_, row) in enumerate(roads_gdf.iterrows()):
            hw = str(row.get("highway", "") or "")
            g = row.geometry
            if base_class(hw) in NO_JUNCTION or g is None or g.is_empty:
                continue
            g = affinity.translate(clip(g), -left, -bottom)
            for c in _iter_lines(g):
                if len(c) >= 2:
                    others.append((rno, Way(LineString([(x, z) for x, z, *_ in c]),
                                            drawn_half_width(hw, table),
                                            hw if hw in table else None,
                                            _grade_separated(row),
                                            # (a paved drive or turnout is a lane too)
                                            "Asphalt" in road_generator(hw, table)[0]
                                            and class_paved(hw))))
    size_x, size_z = right - left, top - bottom
    joins = bool(shape and shape["joins"] and "bb_order" in roads_gdf.columns)
    curve = bool(shape and shape["curve"])

    def on_edge(pt):
        """No dead end: the map's edge, or a deck (the painted lines run up to it)."""
        x, z = pt[0], pt[1]
        return min(x, z, size_x - x, size_z - z) <= 0.5 or (planner is not None and any(
            math.hypot(x - e["x"], z - e["z"]) <= 0.2
            for deck in planner.decks for e in (deck["line"][0], deck["line"][-1])))

    # every line clipped to the map; a road whose texture carries its own lines
    # stops at a striped road's asphalt edge (a bridge way keeps its ends: its
    # deck is laid on the way as mapped)
    geoms = []
    for rno, (_, row) in enumerate(roads_gdf.iterrows()):
        geom = row.geometry
        if geom is None or geom.is_empty:
            geoms.append(None)
            continue
        geom = clip(geom)
        prefab = road_generator(str(row.get("highway", "") or ""), table)[0]
        if not joins and prefab in BAKED_LINE_PREFABS and others and not (
                planner and _is_bridge(row.get("bridge"))):
            striped = [w for r, w in others if r != rno and w.cls is not None]
            if striped:
                parts = [trim_at_striped(LineString([(x - left, z - bottom) for x, z, *_ in c]),
                                         striped) for c in _iter_lines(geom) if len(c) >= 2]
                geom = affinity.translate(shapely.MultiLineString(parts) if len(parts) > 1
                                          else parts[0], left, bottom) if parts else geom
        geoms.append(geom)
    if joins:
        lines, ways = [], []
        for rno, (_, row) in enumerate(roads_gdf.iterrows()):
            g = geoms[rno]
            lines.append([] if g is None else
                         [LineString([(c[0] - left, c[1] - bottom) for c in co])
                          for co in _iter_lines(g) if len(co) >= 2])
            level = _grade_separated(row)
            ways.append((int(row["bb_order"]), str(row.get("highway", "") or ""), level,
                         not level, _is_oneway(row.get("oneway"))))
        lines, report["joins"] = trim_joins(lines, ways, table)
        geoms = [affinity.translate(shapely.MultiLineString(ls), left, bottom) if ls else None
                 for ls in lines]

    planned = None
    if planner:                       # the decks first: they set the ground at their ends
        planned = iter(planner.plan(bridgemod.road_lines(roads_gdf, area, geoms)))
        dem = bridgemod.grade_dem(planner.decks, area, dem)

    for rno, (_, row) in enumerate(roads_gdf.iterrows()):
        hw = str(row.get("highway", "") or "")
        tag = tag_for_highway(hw)
        spec = table.get(hw)
        prefab, gen_width = road_generator(hw, table)
        origin = row.get("surface_from")
        origin = origin if isinstance(origin, str) else "class"
        fq = fully_qualified_road_prefab(prefab) or ""
        is_bridge = int(_is_bridge(row.get("bridge")))
        level = _grade_separated(row)
        lines = stripe_lines(spec, prefab, gen_width, _oneway(row.get("oneway"))) if spec else []
        geom = geoms[rno]
        if geom is None or geom.is_empty:
            continue
        geom = shapely.segmentize(geom, DENSIFY_M)
        runs = []                     # (points, deck: None = a whole way, else is it a deck)
        for coords in _iter_lines(geom):
            if len(coords) < 2:
                continue
            if planned:               # road, deck, road for a bridge way over a gap (bridges.py)
                runs += [(pts if deck else
                          [{**p, "y": _sample_dem(dem, area, p["x"] + left, p["z"] + bottom)}
                           for p in pts], deck) for pts, deck in next(planned)]
                continue
            runs.append(([{"x": e - left, "y": _sample_dem(dem, area, e, n), "z": n - bottom}
                          for e, n in ((float(c[0]), float(c[1])) for c in coords)], None))
        for pts, deck in runs:
            bridge = is_bridge if deck is None else int(deck)
            flush = planner.ends(pts) if planner and not deck and len(pts) > 1 else ""
            if not deck:
                pts = _smooth_profile(pts, MAX_GRADE_TRAIL if prefab.startswith("RG_Trail")
                                      or prefab == PAVED_WALK
                                      else MAX_GRADE_ROAD)
                if planner and len(pts) > 1:
                    pts = planner.meet(pts)
            if base_class(hw) in FOOT_TRAILS and sum(
                    math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                    for p, q in zip(pts, pts[1:])) < (MIN_WALK_M if prefab == PAVED_WALK
                                                      else MIN_TRAIL_M):
                report["skipped"] += 1
                continue
            even_m = None
            if curve and not deck:            # a smooth line already: only space its points
                even_m = roadshape.KINDS[roadshape.kind_of(hw)].point_m
                q = roadshape.spaced(np.array([(p["x"], p["z"], p["y"]) for p in pts]), even_m)
                pts = [{"x": float(a), "y": float(c), "z": float(b)} for a, b, c in q]
            else:
                radius = max(CORNER_RADIUS_MIN_M, CORNER_RADIUS_WIDTHS * float(tag["width"]))
                pts = _round_corners(pts, _simplify(pts), radius)
                pts = _even_out(pts, _simplify(pts))
            if len(pts) < 2:
                report["skipped"] += 1
                continue
            chunks = _chunk(pts)
            if len(chunks) > 1:
                report["chunked"] += 1
            first = idx + 1
            pieces = []
            # a deck carries no painted line (the stock deck has none; see the doc)
            mlines = [] if deck else lines
            if mlines:
                # the curve the game draws through the road's points
                fine = [{"x": float(a), "y": float(b), "z": float(c)} for a, b, c in
                        roadshape.catmull(np.array([(p["x"], p["y"], p["z"]) for p in pts]))] \
                    if even_m else pts
                centre = LineString([(p["x"], p["z"]) for p in fine])
                shapely.prepare(centre)
                near = [w for r, w in others
                        if r != rno and centre.dwithin(w.line, 2 * JUNCTION_TOUCH_M)]
                cont = continuations(centre, near, hw)
                pieces = road_markings(fine, mlines,
                                       _junction_cuts(centre, near, on_edge=on_edge,
                                                      cont=cont, level=level,
                                                      **({**SHAPED_SIDE, "lane_m":
                                                          drawn_half_width(hw, table) + 1.0}
                                                         if even_m else {})),
                                       continuation_dirs(centre, near, cont), even_m)
            kinds = "+".join(k for k, *_ in mlines)
            # `width:`, `flush:` (the ends at a deck, bridges.Planner.ends, or on
            # another road, flush_ends) and the deck mark go before `fq:`: the plugin reads the prefab to the line's end
            for part, chunk in enumerate(chunks):
                idx += 1
                name = f"Road_{idx}" + (f"_part{part + 1}" if len(chunks) > 1 else "")
                drawn.append({
                    "name": name, "pts": chunk, "deck": bool(deck), "prefab": prefab,
                    "half": drawn_half_width(hw, table), "paved": prefab in STOCK_ROAD_WIDTH_M,
                    "dirt": is_unpaved_road(hw),
                    "flush": [part == 0 and flush in ("start", "both"),
                              part == len(chunks) - 1 and flush in ("end", "both")],
                    "head": (f'{hw or "road"} | prefab: {prefab}'
                             + (f" | {bridgemod.MARK}" if deck else ""),
                             (f" | width: {gen_width:g}" if gen_width else "")
                             + (f" | fq: {fq}" if fq else ""))})
                bad = 0 if deck else roadshape.bad_segments([(p["x"], p["z"]) for p in chunk],
                                                            road_width(hw, table))
                if bad:
                    report["bad_segments"]["roads"] += 1
                    report["bad_segments"]["segments"] += bad
                report["counts"]["splines"] += 1
                csv_rows.append(f'{idx},{base_class(hw)},{tag["surface"]},{tag["width"]},'
                                f'{prefab},{fq},{len(chunk)},{origin},'
                                f'{f"{gen_width:g}" if gen_width else ""},{kinds},{bridge}')
            if mlines:
                report["markings"]["roads"] += 1
            count = {}
            for kind, paint, _off, width, mpts in pieces:
                lprefab = LINE_PAINT[paint]
                lfq = fully_qualified_line_prefab(lprefab)
                for chunk in _chunk(mpts):
                    count[kind] = count.get(kind, 0) + 1
                    mname = f"Road_{first}_{kind}{count[kind]}"
                    marks.append(_spline_entity(
                        mname, f"marking {kind} | of: Road_{first} | paint: {paint} | "
                        f"prefab: {lprefab} | width: {width:g} | fq: {lfq}", chunk))
                    report["markings"]["lines"] += 1
                report["markings"]["length_m"] += float(sum(
                    math.hypot(q["x"] - p["x"], q["z"] - p["z"]) for p, q in zip(mpts, mpts[1:])))
            if tag["prefab"].startswith("RG_TrailDirt") or prefab == PAVED_WALK:
                report["counts"]["trails"] += 1
            else:
                report["counts"]["roads"] += 1

    flush_ends(drawn)
    entities = []
    for d in drawn:
        here = "+".join(k for k, on in zip(("start", "end"), d["flush"]) if on)
        entities.append(_spline_entity(
            d["name"], d["head"][0] + (f" | flush: {here}" if here else "") + d["head"][1], d["pts"]))
    with open(out_path, "w") as f:
        f.write(_HEADER + "\n" + "\n".join(entities) + "\n")
    report["files"]["roads.layer"] = os.path.basename(out_path)
    _write_markings(markings_path, marks)
    report["files"][MARKINGS_FILE] = MARKINGS_FILE
    report["markings"]["length_m"] = round(report["markings"]["length_m"], 1)
    bridgemod.finish(planner, report, out_path, ref_csv_path)

    if ref_csv_path:
        os.makedirs(os.path.dirname(os.path.abspath(ref_csv_path)), exist_ok=True)
        with open(ref_csv_path, "w") as f:
            f.write("\n".join(csv_rows) + "\n")
        report["files"]["roads_reference.csv"] = os.path.basename(ref_csv_path)
        if guardrails:
            report["guardrails"] = _guardrails(out_path, dem, area, ref_csv_path)

    if debug:
        c = report["counts"]
        print(f"    roads.layer: {c['splines']} splines "
              f"({c['roads']} roads, {c['trails']} trails), "
              f"{report['chunked']} chunked, {report['skipped']} skipped")
    mk = report["markings"]
    if mk["lines"]:
        print(f"  road lines: {mk['lines']} painted lines ({mk['length_m'] / 1000:.1f} km) "
              f"on {mk['roads']} striped roads -> {MARKINGS_FILE}")
    return report


# --------------------------------------------------------------------------- #
# Rivers
# --------------------------------------------------------------------------- #
# OSM waterway kind -> water width (m). Ditches and drains are too small to
# carry a water surface and are left out.
RIVER_WIDTH_M = {"river": 8.0, "canal": 6.0, "stream": 3.0}
# Spline Y is the channel bed: the lowest ground within this many metres of the
# OSM line (mapped centre-lines wander a few metres off the real channel).
RIVER_BED_SEARCH_M = 4.0
# Creeks are mapped worse than rivers: Big Sur's ran up to 10 m up the side of
# their gullies, and carving at the gully floor's level cut 3-11 m trenches.
# Each stream point moves sideways onto the lowest ground within this reach
# (a nearer low wins over a slightly lower one further off, so it does not
# jump into the next gully), smoothed along the stream.
RIVER_SNAP_M = {"river": 0.0, "canal": 0.0, "stream": 15.0}
RIVER_SNAP_PREFER_NEAR = 0.05   # metres of height a metre of distance is worth
RIVER_SNAP_SMOOTH = 5           # points in the running median and mean of the shift
# Straightening and rounding the line afterwards pulls it a few metres back up
# a narrow gully's side, so the final points snap once more, a short way.
RIVER_SNAP_FINAL_M = {"river": 0.0, "canal": 0.0, "stream": 5.0}
# Safety net under the cut: no cell goes deeper than this below the uncarved
# ground plus the channel depth (where a line still runs over a bump, the water
# goes under it rather than through a trench).
RIVER_MAX_CUT_M = 1.5
RIVER_MIN_M = 30.0            # shorter pieces (a clipped corner) are left out
# Every creek holds water, steep gullies included (the user, 2026-12-09: a
# ribbon down a steep reach may look like a water slide or a waterfall; dry
# gullies looked wrong). STREAM_WET_MAX_GRADE (measured over
# STREAM_GRADE_SPAN_M) can bring back dry rocky gullies: reaches steeper than
# it stay dry, and reaches shorter than STREAM_MIN_RUN_M take their
# neighbours' state. None = no limit. A wet
# reach's header carries `water: <m>`, the water ribbon's width: the creek's
# width (STREAM_WATER_SHARE of the lidar channel, held to STREAM_WATER_M) plus
# STREAM_RIBBON_MARGIN_M; `width:` stays the forest/bank ribbon.
# Mapped waterway lines are drawn coarsely: long straight runs across real
# bends. Each is re-traced as the cheapest path through the ground within
# TRACE_CORRIDOR_M of it, so it follows the actual channel bottom in the lidar
# (meanders included, under canopy too). A cell costs 1 on the channel bed,
# plus (height above the bed / TRACE_REL_M)^2, plus TRACE_PULL x (distance from
# the mapped line / corridor)^2 so a wide flat floor keeps to the mapped side.
# The path is smoothed over TRACE_SMOOTH_M; its ends stay on the mapped ends.
TRACE_CORRIDOR_M = {"river": 40.0, "canal": 0.0, "stream": 20.0}
TRACE_REL_M = 0.5
TRACE_PULL = 1.0
TRACE_SMOOTH_M = 8.0
TRACE_MAX_DETOUR = 2.0        # a trace longer than this x the mapped line is a wrong turn
STREAM_WET_MAX_GRADE = None  # was 0.10 (10 %) until 2026-12-09
STREAM_GRADE_SPAN_M = 50.0
STREAM_MIN_RUN_M = 60.0
STREAM_WATER_M = (1.0, 3.0)
STREAM_WATER_SHARE = 0.6
# A wet creek reach is carved to its water width (never under one grid cell)
# and STREAM_WET_DEPTH_M deep, and its water ribbon is STREAM_RIBBON_MARGIN_M
# wider than that cut so the banks hide its edges: a ribbon narrower than its
# channel hangs in the air over it.
STREAM_WET_DEPTH_M = 0.25
STREAM_RIBBON_MARGIN_M = 1.0
RIVER_PREFAB = ""             # "" = the plugin default, R_RiverMedium_01 (BB_Features.c)

# Channel carving. The water ribbon sits RIVER_LEVEL_UP above the spline (the
# generator's SplineOffsetUp), and a lidar bed is not flat: on Big Sur village
# half the 8 m ribbon was under the banks and the river showed as a thin
# strip. So the channel is cut into heightmap.asc: across a width measured from
# the DEM (the span within RIVER_SPAN_UP_M of the water), clamped per kind,
# smoothed along the river, RIVER_DEPTH_M deep in the middle and just under the
# water at the edges, with banks blending back to the ground over RIVER_BANK_M.
# The ribbon is made wider than the widest cut, so the banks trim it and the
# water's width follows the real channel. Only lowering: a re-run gives the
# same ground.
RIVER_LEVEL_UP = 0.139                                    # R_RiverMedium_01 SplineOffsetUp
RIVER_CHANNEL_M = {"river": (6.0, 16.0), "canal": (4.0, 8.0), "stream": (2.0, 5.0)}
# shallow like the Big Sur River at the village (riffles, the bed seen everywhere)
RIVER_DEPTH_M = {"river": 0.6, "canal": 0.8, "stream": 0.4}
RIVER_SPAN_UP_M = 0.3          # Big Sur River: 7-19 m (median 16); at 0.6 m the gravel bars count too
RIVER_EDGE_M = 0.1            # the cut's edge sits this far under the water
RIVER_BANK_M = 5.0           # low, soft banks, not trench walls
RIVER_RIBBON_MARGIN_M = 2.0
RIVER_WIDTH_SMOOTH = 7        # points in the running median along the river
# Pebble ground (handoff/surface_riverbed.png): the cut, plus on rivers the
# gravel bars, low ground this far past the water and under RIVER_BAR_UP_M above it
RIVER_BAR_M = {"river": 8.0, "canal": 0.0, "stream": 0.0}
RIVER_BAR_UP_M = 0.8
# Boulders (objects/rocks.csv), so the clear water shows a rocky bed as on the
# Big Sur River at the village: big rounded granite in the water, many breaking
# the surface, cobbles along the edges. A cluster (RIVER_ROCK_CLUSTER) every
# RIVER_ROCK_EVERY_M along the channel, RIVER_ROCK_STEEP_X times as often where
# it falls faster than RIVER_ROCK_STEEP_GRADE; a cobble every
# RIVER_COBBLE_EVERY_M at the water's edge. Canals are dug channels and get
# none. No count limit unless the profile sets output.limits.river_boulders.
RIVER_ROCK_EVERY_M = {"river": 7.0, "canal": 0.0, "stream": 20.0}
RIVER_ROCK_CLUSTER = {"river": (1, 4), "canal": (1, 1), "stream": (1, 3)}
RIVER_ROCK_STEEP_GRADE = 0.02
RIVER_ROCK_STEEP_X = 3.0
RIVER_ROCK_SCALE = {"river": (0.5, 1.2), "canal": (0.5, 1.0), "stream": (0.4, 0.9)}
RIVER_ROCK_ON_BAR = 0.25      # share of a river's stones up on the gravel bars
RIVER_COBBLE_EVERY_M = {"river": 4.0, "canal": 0.0, "stream": 0.0}
RIVER_COBBLE_SCALE = (0.3, 0.6)
# Bank trees (vegetation_outlines 'riparian': alder and crack willow): about
# this far beyond each side of the water, a thin broken line hugging the bank
# as on the Big Sur River. Streams only where no forest stands already. The
# outer edge is ragged: it wanders between RIPARIAN_RAGGED times the width.
RIPARIAN_M = {"river": 7.0, "canal": 0.0, "stream": 6.0}
RIPARIAN_RAGGED = (0.55, 1.35)
# Culverts. Where a waterway crosses or runs onto a road of roads.layer (not a
# foot trail or a track: those ford the creek), the water passes under the road
# as through a culvert: its spline is cut in two, open over the road's drawn
# half width plus CULVERT_MARGIN_M on each side (or more, so the edge of a wide
# water ribbon stays CULVERT_SHOULDER_M off the road; each piece keeps its flow
# direction, bed heights and 4-12 m points; pieces under CULVERT_MIN_PIECE_M
# go), and the road bed (drawn half width plus CULVERT_SHOULDER_M) gets no
# pebble paint, no boulder and no channel cut: the ground there stays as the
# road was laid on it. A bridge deck (bridges.py: a spline marked `bridge:
# deck`, laid with the game's concrete bridge on piers) is a real bridge: the
# water flows under it whole, its channel cut, pebbles and boulders kept, and
# its spline gives no road bed (the approach roads at its ends do, as any
# road). A mapped bridge with no deck whose spline stands BRIDGE_DECK_UP_M or
# more over the water is left alone too, and so is any mapped bridge over a
# river with no deck (its road is not lifted: cut, it would read as a dam
# across the river). Only the stretch of water that holds
# a crossing, or that ends on the road (a creek running onto it), is opened:
# where a waterway only runs beside a road its spline stays whole, and the road
# bed still gets no cut, pebbles or boulders.
CULVERT_MARGIN_M = 3.0
DECK_MARK = "| bridge: deck"      # bridges.MARK on a roads.layer line
DECK_HALF_M = 5.0                 # bridges.DECK_HALF_WIDTH_M: the stock deck, 10 m wide
DECK_CLEAR_M = 1.0                # road_corridors: no tree or bush this much past its edge
CULVERT_SHOULDER_M = 1.5
CULVERT_MIN_PIECE_M = 15.0
BRIDGE_DECK_UP_M = 2.0
FORD_CLASSES = FOOT_TRAILS | {"track"}
RIVER_ROCKS = (("PLACEHOLDER_ROCK_A", 0.5), ("PLACEHOLDER_ROCK_B", 0.4),
               ("PLACEHOLDER_ROCK_C", 0.10))     # C, the big boulder: now and then

_RIVER_HEADER = (
    "// Rivers layer for the Arma Reforger World Editor.\n"
    "// One SplineShapeEntity per waterway, in local metres from the map SW\n"
    "// corner (+X east, +Z north), points in flow direction. Y is the channel\n"
    "// bed and never rises downstream. The Biome Brain Workbench plugin adds a\n"
    "// river generator under each river and canal spline, and under each creek\n"
    "// reach marked `water: <m>` (the water width; an unmarked creek reach\n"
    "// stays dry). `width:` is the ribbon, the widest cut plus 2 m.\n"
)


def _snap_to_floor(pts: list[dict], area: TerrainArea, dem: np.ndarray, reach: float,
                   smooth: int = RIVER_SNAP_SMOOTH) -> list[dict]:
    """Move each point sideways (across the line) onto the lowest ground
    within `reach`, the gully floor the mapped line missed; the shift is
    smoothed along the line so the channel does not zigzag."""
    if reach <= 0 or len(pts) < 3:
        return pts
    xy = np.array([[p["x"], p["z"]] for p in pts], float)
    d = np.gradient(xy, axis=0)
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    step = max(0.5, float(area.cell_m))
    offs = np.arange(-reach, reach + step / 2, step)
    shift = np.zeros(len(pts))
    for i in range(len(pts)):
        g = _sample(dem, area, xy[i, 0] + nrm[i, 0] * offs, xy[i, 1] + nrm[i, 1] * offs)
        if np.all(np.isnan(g)):
            continue
        shift[i] = offs[int(np.nanargmin(g + RIVER_SNAP_PREFER_NEAR * np.abs(offs)))]
    k = smooth // 2
    shift = np.array([np.median(shift[max(0, i - k): i + k + 1]) for i in range(len(shift))])
    shift = np.array([shift[max(0, i - k): i + k + 1].mean() for i in range(len(shift))])
    shift[0] = shift[-1] = 0.0     # the ends stay put: they meet the map edge or another water
    return [{**p, "x": float(xy[i, 0] + nrm[i, 0] * shift[i]),
             "z": float(xy[i, 1] + nrm[i, 1] * shift[i])} for i, p in enumerate(pts)]


def _trace_channel(pts: list[dict], area: TerrainArea, dem: np.ndarray,
                   corridor_m: float) -> list[dict]:
    """The waterway re-traced along the channel bottom in `dem`: the cheapest
    8-connected path between the mapped ends through the cells within
    corridor_m of the mapped line (see TRACE_CORRIDOR_M), smoothed and
    resampled every DENSIFY_M. Returns the points unchanged when there is no
    corridor, the ends are off the grid, or the trace is a wrong turn."""
    if corridor_m <= 0 or len(pts) < 3:
        return pts
    import rasterio.features
    from affine import Affine
    from scipy.ndimage import median_filter
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    from scipy.spatial import cKDTree
    from shapely.geometry import LineString

    cell = float(area.cell_m)
    xy = np.array([[p["x"], p["z"]] for p in pts], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
    length = float(s[-1])
    if length < 3 * cell:
        return pts
    ss = np.arange(0.0, length + cell / 4, cell / 2)
    line = np.column_stack([np.interp(ss, s, xy[:, 0]), np.interp(ss, s, xy[:, 1])])
    # the corridor, as grid cells
    c0 = max(0, int((line[:, 0].min() - corridor_m) // cell))
    c1 = min(area.cols, int((line[:, 0].max() + corridor_m) // cell) + 1)
    r0 = max(0, area.rows - 1 - int((line[:, 1].max() + corridor_m) // cell))
    r1 = min(area.rows, area.rows - int((line[:, 1].min() - corridor_m) // cell))
    if c1 - c0 < 3 or r1 - r0 < 3:
        return pts
    tr = Affine(cell, 0, c0 * cell, 0, -cell, (area.rows - r0) * cell)
    mask = rasterio.features.rasterize([LineString(line).buffer(corridor_m)],
                                       out_shape=(r1 - r0, c1 - c0), transform=tr,
                                       fill=0, default_value=1, dtype="uint8").astype(bool)
    win = dem[r0:r1, c0:c1].astype(float)
    mask &= np.isfinite(win) & (win != area.nodata)
    rr, cc = np.nonzero(mask)
    if len(rr) < 3:
        return pts
    h = win[rr, cc]
    cx, cz = (c0 + cc + 0.5) * cell, (area.rows - (r0 + rr) - 0.5) * cell
    dist, near = cKDTree(line).query(np.column_stack([cx, cz]))
    # the bed along the line: the lowest ground across the corridor at each
    # station, then a running median so one pit does not set a whole reach
    bed = np.full(len(line), np.inf)
    np.minimum.at(bed, near, h)
    ok = np.isfinite(bed)
    if not ok.any():
        return pts
    bed = np.interp(np.arange(len(line)), np.nonzero(ok)[0], bed[ok])
    bed = median_filter(bed, size=max(3, int(round(10.0 / (cell / 2)))), mode="nearest")
    rel = np.maximum(h - bed[near], 0.0)
    cost = 1.0 + (rel / TRACE_REL_M) ** 2 + TRACE_PULL * (dist / corridor_m) ** 2
    # 8-connected graph over the corridor cells
    idx = np.full(mask.shape, -1, int)
    idx[rr, cc] = np.arange(len(rr))
    a_list, b_list, w_list = [], [], []
    pairs = ((idx[:, :-1], idx[:, 1:], 1.0),                 # east
             (idx[:-1, :], idx[1:, :], 1.0),                 # south
             (idx[:-1, :-1], idx[1:, 1:], math.sqrt(2)),     # south-east
             (idx[:-1, 1:], idx[1:, :-1], math.sqrt(2)))     # south-west
    for src, dst, step in pairs:
        both = (src >= 0) & (dst >= 0)
        a, b = src[both], dst[both]
        a_list.append(a); b_list.append(b)
        w_list.append((cost[a] + cost[b]) / 2 * cell * step)
    a = np.concatenate(a_list); b = np.concatenate(b_list); w = np.concatenate(w_list)
    graph = coo_matrix((w, (a, b)), shape=(len(rr), len(rr))).tocsr()

    tree = cKDTree(np.column_stack([cx, cz]))

    def node(x, z):
        # the corridor cell nearest the end: a line clipped at the map edge ends
        # ON the edge (one cell past the grid), a river mouth often on nodata sea
        d_end, k = tree.query((x, z))
        return int(k) if d_end <= 2 * cell else -1
    start, end = node(*xy[0]), node(*xy[-1])
    if start < 0 or end < 0:
        return pts
    d, pred = dijkstra(graph, directed=False, indices=start, return_predecessors=True)
    if not np.isfinite(d[end]):
        return pts
    path = [end]
    while path[-1] != start:
        path.append(pred[path[-1]])
    path = path[::-1]
    P = np.column_stack([cx[path], cz[path]])
    P[0], P[-1] = xy[0], xy[-1]                   # the ends stay on the mapped ends
    k = max(1, int(round(TRACE_SMOOTH_M / cell / 2)))
    if len(P) > 2 * k + 2:
        sm = np.array([P[max(0, i - k): i + k + 1].mean(axis=0) for i in range(len(P))])
        sm[0], sm[-1] = P[0], P[-1]
        P = sm
    ps = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    if ps[-1] > TRACE_MAX_DETOUR * length:
        return pts
    n = max(2, int(math.ceil(ps[-1] / DENSIFY_M)) + 1)
    q = np.linspace(0.0, ps[-1], n)
    X, Z = np.interp(q, ps, P[:, 0]), np.interp(q, ps, P[:, 1])
    y0 = pts[0]["y"]
    return [{**pts[0], "x": float(x), "y": y0, "z": float(z)} for x, z in zip(X, Z)]


def _downhill_fit(y: np.ndarray) -> np.ndarray:
    """The closest never-rising profile to `y` in least squares (pool adjacent
    violators): it cuts the humps and fills the dips by equal measure, where a
    running minimum only ever cuts."""
    blocks = []                                   # [mean, weight]
    for v in y:
        blocks.append([float(v), 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            m2, w2 = blocks.pop()
            m1, w1 = blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2])
    return np.concatenate([np.full(w, m) for m, w in blocks])


def _creek_bed(pts: list[dict], area: TerrainArea, dem: np.ndarray) -> list[dict]:
    """A creek's bed on its traced centre line: the ground there fitted to a
    never-rising profile (_downhill_fit), so the water runs on unbroken where
    a running minimum would leave humps above it (dry spots) after a pit."""
    if len(pts) < 3:
        return pts
    g = _sample(dem, area, np.array([p["x"] for p in pts]), np.array([p["z"] for p in pts]))
    y = np.array([p["y"] for p in pts], float)
    g = np.where(np.isfinite(g), g, y)
    if g[-1] > g[0]:                              # keep the flow direction _bed_profile chose
        return pts
    return [{**p, "y": float(v)} for p, v in zip(pts, _downhill_fit(g))]


def _bed_profile(pts: list[dict], area: TerrainArea, dem: np.ndarray) -> list[dict]:
    """Y = the lowest ground near each point, then made to never rise
    downstream (water cannot run uphill; a bridge deck or a culvert fill in the
    DEM would otherwise dam the river)."""
    inv = ~area.transform
    rad = max(1, int(round(RIVER_BED_SEARCH_M / float(area.cell_m))))
    left, bottom = area.bounds[0], area.bounds[1]
    out = []
    for p in pts:
        col, row = inv * (p["x"] + left, p["z"] + bottom)
        r, c = int(row), int(col)
        r0, r1 = max(r - rad, 0), min(r + rad + 1, area.rows)
        c0, c1 = max(c - rad, 0), min(c + rad + 1, area.cols)
        win = dem[r0:r1, c0:c1] if r1 > r0 and c1 > c0 else np.empty(0)
        ok = win[np.isfinite(win) & (win != area.nodata)] if win.size else win
        out.append({**p, "y": float(ok.min()) if ok.size else p["y"]})
    y = np.array([p["y"] for p in out], float)
    # OSM draws waterways downstream, but not every mapper does: a line that
    # climbs from its first tenth to its last runs backwards, and holding it
    # downhill-only from the low end would sink the whole river underground
    k = max(1, len(y) // 10)
    if np.median(y[-k:]) > np.median(y[:k]):
        out, y = out[::-1], y[::-1]
    y = np.minimum.accumulate(y)
    return [{**p, "y": float(v)} for p, v in zip(out, y)]


def _sample(dem: np.ndarray, area: TerrainArea, x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """DEM height at local x, z (metres from the SW corner), nearest cell;
    NaN off the grid or on nodata."""
    cell = float(area.cell_m)
    c = np.floor(np.asarray(x) / cell).astype(int)
    r = area.rows - 1 - np.floor(np.asarray(z) / cell).astype(int)
    ok = (c >= 0) & (c < area.cols) & (r >= 0) & (r < area.rows)
    out = np.full(np.shape(c), np.nan)
    v = dem[r[ok], c[ok]].astype(float)
    v[~np.isfinite(v) | (v == area.nodata)] = np.nan
    out[ok] = v
    return out


def _wet_runs(pts: list[dict], *, max_grade: float | None = STREAM_WET_MAX_GRADE,
              span_m: float = STREAM_GRADE_SPAN_M,
              min_run_m: float = STREAM_MIN_RUN_M) -> list[tuple[int, int, bool]]:
    """A creek split into reaches by how steeply its bed falls: (first, last,
    wet) point indices, neighbours sharing their boundary point. Each segment's
    grade is the bed's fall over span_m around it; a segment is wet under
    max_grade. Reaches shorter than min_run_m merge into the reach before them
    (the first into the one after). max_grade None: one wet reach, the whole
    creek."""
    n = len(pts)
    if n < 2:
        return [(0, max(0, n - 1), False)]
    if max_grade is None:
        return [(0, n - 1, True)]
    xz = np.array([[p["x"], p["z"]] for p in pts], float)
    y = np.array([p["y"] for p in pts], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    mid = (s[:-1] + s[1:]) / 2
    a = np.interp(mid - span_m / 2, s, y)
    b = np.interp(mid + span_m / 2, s, y)
    run = np.minimum(mid + span_m / 2, s[-1]) - np.maximum(mid - span_m / 2, 0.0)
    wet = (a - b) / np.maximum(run, 1e-6) < max_grade
    runs = []                                  # [first segment, last segment, wet]
    for j, w in enumerate(wet):
        if runs and runs[-1][2] == w:
            runs[-1][1] = j
        else:
            runs.append([j, j, bool(w)])
    def length(r):
        return s[r[1] + 1] - s[r[0]]
    merged = True
    while merged and len(runs) > 1:
        merged = False
        for i, r in enumerate(runs):
            if length(r) < min_run_m:
                k = i - 1 if i > 0 else i + 1
                lo, hi = sorted((i, k))
                runs[lo] = [runs[lo][0], runs[hi][1], runs[k][2]]
                del runs[hi]
                # join with a same-state neighbour the merge now touches
                for m in (lo - 1, lo):
                    if 0 <= m < len(runs) - 1 and runs[m][2] == runs[m + 1][2]:
                        runs[m] = [runs[m][0], runs[m + 1][1], runs[m][2]]
                        del runs[m + 1]
                merged = True
                break
    return [(r[0], r[1] + 1, r[2]) for r in runs]


def _stream_water_m(channel_widths) -> float:
    """Water width of a wet creek reach from its lidar channel width, in 0.5 m
    steps within STREAM_WATER_M."""
    lo, hi = STREAM_WATER_M
    w = STREAM_WATER_SHARE * float(np.median(channel_widths))
    return float(np.clip(round(w * 2) / 2, lo, hi))


def _channel_widths(pts: list[dict], area: TerrainArea, dem: np.ndarray, kind: str) -> np.ndarray:
    """Channel width at each point: the unbroken span across the river where
    the ground is within RIVER_SPAN_UP_M of the water, clamped to the kind's
    range and smoothed along the river."""
    lo, hi = RIVER_CHANNEL_M[kind]
    xy = np.array([[p["x"], p["z"]] for p in pts], float)
    d = np.gradient(xy, axis=0) if len(xy) > 1 else np.array([[1.0, 0.0]])
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    step = max(0.5, float(area.cell_m))
    offs = np.arange(-hi, hi + step / 2, step)
    mid = len(offs) // 2
    widths = np.empty(len(pts))
    for i, p in enumerate(pts):
        g = _sample(dem, area, p["x"] + nrm[i, 0] * offs, p["z"] + nrm[i, 1] * offs)
        low = np.nan_to_num(g - (p["y"] + RIVER_LEVEL_UP), nan=1e9) < RIVER_SPAN_UP_M
        a = b = mid
        while a > 0 and low[a - 1]:
            a -= 1
        while b < len(offs) - 1 and low[b + 1]:
            b += 1
        widths[i] = (b - a + 1) * step
    k = RIVER_WIDTH_SMOOTH // 2
    smooth = np.array([np.median(widths[max(0, i - k): i + k + 1]) for i in range(len(widths))])
    return np.clip(smooth, lo, hi)


def _channel_segments(channels: list, area: TerrainArea, extra_m: float):
    """Per channel segment, the grid window around it and each cell's place
    relative to it. Yields (kind, depth, (r0, r1, c0, c1), dist, half, water):
    distance from the centre line, the half width and the water level, all
    interpolated along the segment. `extra_m` widens the window past the water."""
    cell = float(area.cell_m)
    for ch in channels:
        pts, widths, depth = ch[:3]
        kind = ch[3] if len(ch) > 3 else "river"
        P = np.array([[p["x"], p["z"], p["y"] + RIVER_LEVEL_UP] for p in pts], float)
        half = np.asarray(widths, float) / 2
        for j in range(len(P) - 1):
            (x0, z0, w0), (x1, z1, w1) = P[j], P[j + 1]
            h0, h1 = half[j], half[j + 1]
            reach = max(h0, h1) + extra_m
            c0 = max(0, int((min(x0, x1) - reach) / cell)); c1 = min(area.cols, int((max(x0, x1) + reach) / cell) + 1)
            zr0, zr1 = min(z0, z1) - reach, max(z0, z1) + reach
            r0 = max(0, area.rows - 1 - int(zr1 / cell)); r1 = min(area.rows, area.rows - int(zr0 / cell))
            if c1 <= c0 or r1 <= r0:
                continue
            cc, rr = np.meshgrid(np.arange(c0, c1), np.arange(r0, r1))
            cx = (cc + 0.5) * cell
            cz = (area.rows - rr - 0.5) * cell
            sx, sz = x1 - x0, z1 - z0
            L2 = sx * sx + sz * sz
            t = np.clip(((cx - x0) * sx + (cz - z0) * sz) / L2, 0, 1) if L2 > 0 else np.zeros_like(cx)
            dist = np.hypot(cx - (x0 + t * sx), cz - (z0 + t * sz))
            yield (kind, depth, (r0, r1, c0, c1), dist,
                   h0 + t * (h1 - h0), w0 + t * (w1 - w0))


def carve_channels(channels: list, area: TerrainArea, dem: np.ndarray,
                   ground: np.ndarray, *, inplace: bool = False) -> np.ndarray:
    """`ground` with every channel cut into it (see RIVER_CHANNEL_M). Each
    channel is (pts with x, y, z in local metres, widths, depth[, kind]); `dem`
    is the uncarved ground the banks blend back to. Lowers cells, except
    beside a wet creek (depth STREAM_WET_DEPTH_M): its fitted water level can
    stand over a dip, so the banks there are first raised to just above the
    water for STREAM_RIBBON_MARGIN_M past the cut, so its water never hangs in
    the air. With `inplace`, `ground` itself is cut (no full-map copy: a 16 km
    map is 268 million cells)."""
    out = ground if inplace else ground.astype(float).copy()
    wet = [c for c in channels if len(c) > 3 and c[3] == "stream" and c[2] == STREAM_WET_DEPTH_M]
    ring_m = STREAM_RIBBON_MARGIN_M + float(area.cell_m)     # at least one cell wide
    for _kind, _depth, (r0, r1, c0, c1), dist, h, w in _channel_segments(wet, area, ring_m):
        sub = out[r0:r1, c0:c1]
        lift = w + 0.05
        ring = (dist > h) & (dist <= h + ring_m) & np.isfinite(sub) & \
            (sub != area.nodata) & (sub < lift)
        sub[ring] = lift[ring]
    for kind, depth, (r0, r1, c0, c1), dist, h, w in _channel_segments(channels, area, RIVER_BANK_M):
        edge = w - RIVER_EDGE_M
        bed = edge - (depth - RIVER_EDGE_M) * (1 - np.clip(dist / np.maximum(h, 1e-6), 0, 1) ** 2)
        s = np.clip((dist - h) / RIVER_BANK_M, 0, 1)
        orig = dem[r0:r1, c0:c1].astype(float)
        bank = np.where(np.isfinite(orig), edge * (1 - s) + orig * s, np.inf)
        tgt = np.where(dist <= h, bed, np.where(dist < h + RIVER_BANK_M, bank, np.inf))
        tgt = np.maximum(tgt, np.where(np.isfinite(orig), orig - depth - RIVER_MAX_CUT_M, np.inf))
        if kind == "stream" and depth == STREAM_WET_DEPTH_M:
            tgt = np.where((dist > h) & (dist <= h + ring_m), np.inf, tgt)   # the raised banks stay
        sub = out[r0:r1, c0:c1]
        ok = np.isfinite(sub) & (sub != area.nodata) & (tgt < sub)
        sub[ok] = tgt[ok]
    return out


def riverbed_mask(channels: list, area: TerrainArea, dem: np.ndarray) -> np.ndarray:
    """Cells painted with river pebbles: every channel's cut (water plus a
    metre of wet edge), and on rivers the gravel bars, the low ground within
    RIVER_BAR_M of the water that stands under RIVER_BAR_UP_M above it (the
    ground a winter flood scours bare)."""
    mask = np.zeros(dem.shape, bool)
    for kind, _depth, (r0, r1, c0, c1), dist, h, w in _channel_segments(
            channels, area, max(RIVER_BAR_M.values()) + 1.0):
        sub = dist <= h + 1.0
        bar = RIVER_BAR_M.get(kind, 0.0)
        if bar > 0:
            orig = dem[r0:r1, c0:c1].astype(float)
            low = np.isfinite(orig) & (orig != area.nodata) & (orig <= w + RIVER_BAR_UP_M)
            sub |= (dist <= h + bar) & low
        mask[r0:r1, c0:c1] |= sub
    return mask


def river_rocks(channels: list, area: TerrainArea, dem: np.ndarray, *, seed: int = 7,
                max_count: int | None = None) -> list[dict]:
    """Boulders for objects/rocks.csv: a few in each channel and, on rivers,
    on the gravel bars beside it. A spot every RIVER_ROCK_EVERY_M along the
    channel, RIVER_ROCK_STEEP_X times as often where it falls faster than
    RIVER_ROCK_STEEP_GRADE (riffles and cascades); each spot a cluster of
    RIVER_ROCK_CLUSTER, plus cobbles along a river's edges; at most
    `max_count` of them (None: no limit). Rows use the PLACEHOLDER_ROCK_* keys mapped in
    prefab_mapping.json."""
    rng = np.random.default_rng(seed)
    size = area.cols * float(area.cell_m)
    looks = [k for k, _ in RIVER_ROCKS]
    odds = np.array([p for _, p in RIVER_ROCKS], float)
    odds /= odds.sum()
    out = []
    for ch in channels:
        pts, widths, _depth = ch[:3]
        kind = ch[3] if len(ch) > 3 else "river"
        every = RIVER_ROCK_EVERY_M.get(kind, 0.0)
        if every <= 0 or len(pts) < 2:
            continue
        xy = np.array([[p["x"], p["z"]] for p in pts], float)
        y = np.array([p["y"] for p in pts], float)
        seg = np.hypot(*np.diff(xy, axis=0).T)
        s = np.concatenate([[0.0], np.cumsum(seg)])
        if s[-1] <= 0:
            continue
        pos = rng.uniform(0, every / 2)
        while pos < s[-1]:
            j = min(int(np.searchsorted(s, pos, side="right")) - 1, len(seg) - 1)
            f = (pos - s[j]) / max(seg[j], 1e-9)
            px, pz = xy[j] + f * (xy[j + 1] - xy[j])
            water = y[j] + f * (y[j + 1] - y[j]) + RIVER_LEVEL_UP
            d = (xy[j + 1] - xy[j]) / max(seg[j], 1e-9)
            nx, nz = -d[1], d[0]
            half = (widths[j] + f * (widths[j + 1] - widths[j])) / 2
            # fall over the next and last 20 m along the channel
            a, b = np.interp([pos - 20, pos + 20], s, y)
            steep = (a - b) / 40.0 > RIVER_ROCK_STEEP_GRADE
            lo_n, hi_n = RIVER_ROCK_CLUSTER.get(kind, (1, 3))
            for _ in range(int(rng.integers(lo_n, hi_n + 1))):
                on_bar = RIVER_BAR_M.get(kind, 0.0) > 0 and rng.random() < RIVER_ROCK_ON_BAR
                if on_bar:
                    off = rng.choice([-1, 1]) * (half + rng.uniform(0.5, RIVER_BAR_M[kind]))
                else:
                    off = rng.uniform(-0.8, 0.8) * half
                along = rng.uniform(-3, 3)
                rx, rz = px + nx * off + d[0] * along, pz + nz * off + d[1] * along
                if not (1.0 < rx < size - 1.0 and 1.0 < rz < size - 1.0):
                    continue
                g = float(_sample(dem, area, np.array([rx]), np.array([rz]))[0])
                if on_bar and not (np.isfinite(g) and g <= water + RIVER_BAR_UP_M):
                    continue        # not a bar here: a bank or a cliff
                look = looks[int(rng.choice(len(looks), p=odds))]
                lo, hi = RIVER_ROCK_SCALE[kind]
                out.append({"prefab": look, "kind": "rock", "x": rx, "z": rz,
                            "y": water if not np.isfinite(g) else min(g, water),
                            "yaw": float(rng.uniform(0, 360)),
                            "scale": round(float(rng.uniform(lo, hi)), 2)})
            pos += every / (RIVER_ROCK_STEEP_X if steep else 1.0) * rng.uniform(0.6, 1.4)
        out += _edge_cobbles(xy, y, widths, s, seg, kind, area, dem, size, rng)
    if max_count is not None and len(out) > max_count:
        keep = np.sort(rng.choice(len(out), max_count, replace=False))
        out = [out[i] for i in keep]
    return out


def _edge_cobbles(xy, y, widths, s, seg, kind, area, dem, size, rng) -> list[dict]:
    """Small water-worn stones along both edges of a river's water."""
    every = RIVER_COBBLE_EVERY_M.get(kind, 0.0)
    if every <= 0:
        return []
    looks = [k for k, _ in RIVER_ROCKS[:2]]      # the beach stones, not the boulder
    out = []
    pos = rng.uniform(0, every)
    while pos < s[-1]:
        j = min(int(np.searchsorted(s, pos, side="right")) - 1, len(seg) - 1)
        f = (pos - s[j]) / max(seg[j], 1e-9)
        px, pz = xy[j] + f * (xy[j + 1] - xy[j])
        water = y[j] + f * (y[j + 1] - y[j]) + RIVER_LEVEL_UP
        d = (xy[j + 1] - xy[j]) / max(seg[j], 1e-9)
        half = (widths[j] + f * (widths[j + 1] - widths[j])) / 2
        off = rng.choice([-1, 1]) * (half - rng.uniform(0.0, 1.2))
        rx, rz = px - d[1] * off, pz + d[0] * off
        if 1.0 < rx < size - 1.0 and 1.0 < rz < size - 1.0:
            g = float(_sample(dem, area, np.array([rx]), np.array([rz]))[0])
            lo, hi = RIVER_COBBLE_SCALE
            out.append({"prefab": looks[int(rng.integers(len(looks)))], "kind": "rock",
                        "x": rx, "z": rz,
                        "y": water if not np.isfinite(g) else min(g, water),
                        "yaw": float(rng.uniform(0, 360)),
                        "scale": round(float(rng.uniform(lo, hi)), 2)})
        pos += every * rng.uniform(0.5, 1.5)
    return out


def write_riverbed_surface(mask: np.ndarray, handoff: str) -> bool:
    """Add the riverbed to a bundle's terrain paint: handoff/surface_riverbed.png
    and a 'riverbed' layer in surface_layers.json, over rock and under the road
    beds. False (nothing written) without a surface_layers.json or a mask of
    another size. Running it again replaces the layer."""
    import json
    from PIL import Image
    path = os.path.join(handoff, "surface_layers.json")
    if not os.path.exists(path) or not mask.any():
        return False
    with open(path) as f:
        doc = json.load(f)
    layers = [lyr for lyr in doc.get("layers", []) if lyr.get("surface") != "riverbed"]
    first = next((lyr for lyr in layers if os.path.exists(os.path.join(handoff, lyr["mask"]))), None)
    if first is not None:
        with open_png(os.path.join(handoff, first["mask"])) as im:
            if im.size != (mask.shape[1], mask.shape[0]):
                return False
    Image.fromarray(np.where(mask, 255, 0).astype("uint8"), mode="L").save(
        os.path.join(handoff, "surface_riverbed.png"))
    at = next((i for i, lyr in enumerate(layers) if lyr.get("surface") == "road_bed"), len(layers))
    layers.insert(at, {"order": 0, "surface": "riverbed", "mask": "surface_riverbed.png",
                       "gray": 170, "material_prefab": ""})
    for i, lyr in enumerate(layers):
        lyr["order"] = i
    doc["layers"] = layers
    with open(path, "w") as f:
        json.dump(doc, f, indent=2)
    return True


def _layer_splines(layer_path: str):
    """(header line, [(x, z), ...] in local metres) of each spline in a .layer;
    nothing when the file is missing."""
    import re
    if not os.path.exists(layer_path):
        return
    with open(layer_path) as f:
        text = f.read()
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text):
        o = re.search(r"coords ([-\d. ]+)", block)
        if not o:
            continue
        ox, _oy, oz = (float(v) for v in o.group(1).split())
        pts = [(ox + float(a), oz + float(c)) for a, _b, c in
               (ln.split()[1:4] for ln in block.splitlines() if ln.strip().startswith("Position "))]
        if len(pts) >= 2:
            yield block.split("\n", 1)[0], pts


# The water of every river and canal at its local width (the cut), in local
# metres, written beside rivers.layer. A spline's `width:` is its WIDEST
# point plus a margin, so clearing trees by it left a bare strip several
# metres wide wherever the channel is narrower than that.
RIVER_WATER_FILE = "rivers_water.geojson"


def _water_polygon(channels: list):
    """The water of the river and canal channels (pts, widths, depth, kind):
    each segment buffered by its local half width. None without any."""
    import shapely
    from shapely.geometry import LineString
    parts = []
    for ch in channels:
        kind = ch[3] if len(ch) > 3 else "river"
        if kind not in ("river", "canal"):
            continue
        pts, widths = ch[0], np.asarray(ch[1], float)
        for j in range(len(pts) - 1):
            a, b = pts[j], pts[j + 1]
            parts.append(LineString([(a["x"], a["z"]), (b["x"], b["z"])]).buffer(
                max(widths[j], widths[j + 1]) / 2, quad_segs=4))
    return shapely.unary_union(parts) if parts else None


def write_water_polygon(channels: list, path: str, minus=None) -> bool:
    """rivers_water.geojson (see RIVER_WATER_FILE); removes a stale one when
    there is no river water. `minus`: a polygon (the road beds over culverts)
    taken out of it. True when written."""
    import json
    from shapely.geometry import mapping
    poly = _water_polygon(channels)
    if poly is not None and minus is not None and not minus.is_empty:
        poly = poly.difference(minus)
    if poly is None or poly.is_empty:
        if os.path.exists(path):
            os.remove(path)
        return False
    with open(path, "w") as f:
        json.dump({"type": "FeatureCollection", "note": "local metres, SW corner = 0,0",
                   "features": [{"type": "Feature", "properties": {},
                                 "geometry": mapping(poly)}]}, f)
    return True


def river_water(layer_path: str):
    """The river water polygon written beside `layer_path`, or None."""
    import json
    from shapely.geometry import shape
    path = os.path.join(os.path.dirname(os.path.abspath(layer_path)), RIVER_WATER_FILE)
    if not os.path.exists(path):
        return None
    with open(path) as f:
        feats = json.load(f).get("features") or []
    return shape(feats[0]["geometry"]) if feats else None


def road_corridors(layer_path: str, *, margin_m: float = 1.0):
    """The roads and trails of a roads.layer as one polygon in local metres: each
    spline buffered by half its highway width plus margin_m. None if the file
    is missing or has no roads. Forest outlines are cut by it, so no tree stands
    on a road; the margin is small so that trees still crowd the verge. A
    bridge deck (DECK_MARK) is as wide as the stock deck plus DECK_CLEAR_M:
    at its ends the ground lies just under it, and the outlines' 2 m steps
    reached 0.1 m into its edge (scrub growing through the deck)."""
    import re
    import shapely
    from shapely.geometry import LineString
    parts = []
    for head, pts in _layer_splines(layer_path):
        m = re.search(r"// (\S+) \| prefab", head)
        tag = tag_for_highway(m.group(1) if m else "")
        half = float(tag["width"]) / 2
        if DECK_MARK in head:
            half = max(half, DECK_HALF_M + DECK_CLEAR_M)
        parts.append(LineString(pts).buffer(half + margin_m))
    return shapely.unary_union(parts) if parts else None


def river_channels(layer_path: str, *, margin_m: float = 1.0, kinds=("// river", "// canal")):
    """The water of a rivers.layer as one polygon in local metres (SW corner =
    0,0): each river and canal spline (not streams: a creek runs under the
    canopy) buffered by half its `width:` plus margin_m. None if the
    file is missing or has no rivers. Forest outlines are cut by it, so no
    tree stands in the water. With rivers_water.geojson beside the layer, the
    water at its local width instead (no bare strip where it narrows)."""
    import re
    import shapely
    from shapely.geometry import LineString
    if set(kinds) <= {"// river", "// canal"}:
        water = river_water(layer_path)
        if water is not None:
            return water.buffer(margin_m)
    parts = []
    for head, pts in _layer_splines(layer_path):
        m = re.search(r"width: ([\d.]+)", head)
        if m and any(k in head for k in kinds):
            parts.append(LineString(pts).buffer(float(m.group(1)) / 2 + margin_m))
    return shapely.unary_union(parts) if parts else None


def _ragged_strip(line, half: float, width: float, rng, water=None, edge=None):
    """The water (`half` each side of `line`) plus bank trees `width` beyond it
    on average: a solid core of RIPARIAN_RAGGED[0] x width, then overlapping
    discs along each bank whose outer edge wanders out to RIPARIAN_RAGGED[1]
    x width, so the strip ends in a broken, uneven line rather than a wall.
    With `water` (this piece of the river's real outline), the strip follows
    it: `half` is then the local distance from the line to `edge` (the whole
    outline's boundary, so a piece's cut ends do not count as banks)."""
    import shapely
    from shapely.geometry import Point
    lo, hi = RIPARIAN_RAGGED
    parts = [water.buffer(width * lo) if water is not None else line.buffer(half + width * lo)]
    if water is not None and edge is None:
        edge = water.boundary
    step = max(3.0, width * 0.8)
    length = line.length
    d = 0.0
    while d <= length:
        p = line.interpolate(d)
        a, b = line.interpolate(max(0.0, d - 0.5)), line.interpolate(min(length, d + 0.5))
        tx, ty = b.x - a.x, b.y - a.y
        n = float(np.hypot(tx, ty))
        if n > 0:
            nx, ny = -ty / n, tx / n
            if edge is not None:
                half = min(float(edge.distance(p)), 30.0)
            for side in (1.0, -1.0):
                reach = width * rng.uniform(lo, hi)        # outer edge, beyond the water
                r = width * rng.uniform(0.35, 0.6)
                c = side * (half + reach - r)
                parts.append(Point(p.x + nx * c, p.y + ny * c).buffer(r, quad_segs=4))
        d += step
    return shapely.unary_union(parts)


def riparian_strip(layer_path: str, veg=None, bounds=None):
    """The bank trees of a rivers.layer as one polygon in local metres (SW
    corner = 0,0): about RIPARIAN_M[kind] beyond each side of the water (the
    spline's `width:` / 2), with a ragged outer edge (_ragged_strip). Along streams only where no tree forest grows
    already (`veg`, the forest polygons in the map CRS with `bounds`): a creek
    under redwoods keeps its redwoods. None without rivers."""
    import re
    import shapely
    from shapely.geometry import LineString
    if not os.path.exists(layer_path):
        return None
    with open(layer_path) as f:
        text = f.read()
    water = river_water(layer_path)
    by_kind = {}
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text):
        head = block.split("\n", 1)[0]
        m = re.search(r"width: ([\d.]+)", head)
        o = re.search(r"coords ([-\d. ]+)", block)
        k = re.search(r"// (\w+)", head)
        if not (m and o and k) or RIPARIAN_M.get(k.group(1), 0) <= 0:
            continue
        ox, _oy, oz = (float(v) for v in o.group(1).split())
        pts = [(ox + float(a), oz + float(c)) for a, _b, c in
               (ln.split()[1:4] for ln in block.splitlines() if ln.strip().startswith("Position "))]
        if len(pts) >= 2:
            half = float(m.group(1)) / 2 - RIVER_RIBBON_MARGIN_M / 2   # the water, not the ribbon
            rng = np.random.default_rng(int(abs(ox * 31.0 + oz * 17.0)) % (2 ** 32))
            line = LineString(pts)
            local = near_edge = None
            if water is not None and k.group(1) in ("river", "canal"):
                local = water.intersection(line.buffer(half + 2.0))   # this piece's water
                local = None if local.is_empty else local
                # its banks: the water within 40 m (the clip's own edge is
                # always farther from the line than a real bank)
                near_edge = water.intersection(line.buffer(half + 40.0)).boundary                     if local is not None else None
            by_kind.setdefault(k.group(1), []).append(
                _ragged_strip(line, half, RIPARIAN_M[k.group(1)], rng, water=local,
                              edge=near_edge))
    if not by_kind:
        return None
    parts = by_kind.get("river", []) + by_kind.get("canal", [])
    streams = shapely.unary_union(by_kind.get("stream", [])) if by_kind.get("stream") else None
    if streams is not None and veg is not None and len(veg) and bounds is not None:
        from shapely import affinity
        from .enfusion import TREE_FOREST_TYPES
        ft = veg["forest_type"].fillna("").astype(str) if "forest_type" in veg.columns else None
        trees = [g for g, f in zip(veg.geometry, ft if ft is not None else [""] * len(veg))
                 if g is not None and f in TREE_FOREST_TYPES and f != "riparian"]
        if trees:
            # only the tree forests that touch a creek strip (a spatial index:
            # merging all ~26,000 of a 20 km map took 128 s)
            local = affinity.translate(streams, xoff=bounds[0], yoff=bounds[1])
            tree_index = shapely.STRtree(trees)
            near = tree_index.query(local, predicate="intersects")
            if len(near):
                forest = affinity.translate(
                    shapely.unary_union([shapely.make_valid(trees[i]) for i in sorted(set(near))]),
                    xoff=-bounds[0], yoff=-bounds[1])
                streams = streams.difference(forest)
    if streams is not None and not streams.is_empty:
        parts.append(streams)
    out = shapely.unary_union(parts) if parts else None
    return None if out is None or out.is_empty else out


def road_bed_half(head: str) -> float:
    """Half the width a roads.layer line is drawn at: its `width:` (the
    RoadWidth the plugin sets), else its asphalt generator's stock RoadWidth,
    else (gravel, dirt) its class width; never under half the class width."""
    import re
    m = re.search(r"// (\S+) \| prefab", head)
    tag = tag_for_highway(m.group(1) if m else "")
    pm = re.search(r"\| prefab: (\S+)", head)
    wm = re.search(r"\| width: ([\d.]+)", head)
    prefab = pm.group(1) if pm else tag["prefab"]
    full = (float(wm.group(1)) if wm else STOCK_ROAD_WIDTH_M.get(prefab, float(tag["width"])))
    return max(full, float(tag["width"])) / 2


def culvert_roads(layer_path: str | None, objects_dir: str | None = None) -> list[dict]:
    """The roads of a roads.layer a waterway passes under (not FORD_CLASSES):
    per spline its line and points in local metres, drawn half width
    (road_bed_half) and whether roads_reference.csv marks it a bridge."""
    import re
    from shapely.geometry import LineString
    from .guardrails import _bridge_roads, _splines
    if not layer_path:
        return []
    bridges = _bridge_roads(objects_dir) if objects_dir else set()
    out = []
    for head, p in _splines(layer_path):
        m = re.search(r"// (\S+) \| prefab", head)
        hw = m.group(1) if m else ""
        if hw in FORD_CLASSES:
            continue
        n = re.match(r"SplineShapeEntity Road_(\d+)", head)
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p[:, [0, 2]], axis=0).T))])
        out.append({"line": LineString(p[:, [0, 2]]), "y": p[:, 1], "s": s, "hw": hw,
                    "half": road_bed_half(head),
                    "bridge": bool(n) and int(n.group(1)) in bridges,
                    "deck": DECK_MARK in head})
    return out


def _culvert_gaps(pts: list[dict], roads: list[dict], counts: dict,
                  reach: float = 30.0, water_half: float = 0.0,
                  kind: str = "stream") -> tuple[list, list]:
    """([(s0, s1)] stretches of a channel to leave open, merged, for the
    culvert roads it crosses or runs onto (its water, `water_half` either side
    of the line, reaching the road bed; see CULVERT_MARGIN_M): only a stretch
    that holds a crossing or reaches an end of the channel, none where the
    water only runs beside the road; and the beds of the culvert roads within
    `reach` of it (the cut there is undone) as polygons clipped to that reach.
    A bridge left alone (high enough, or any mapped bridge over a `river`)
    gives neither."""
    import shapely
    from shapely.geometry import LineString, Point
    xz = np.array([[p["x"], p["z"]] for p in pts], float)
    river = LineString(xz)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    y = np.array([p["y"] for p in pts], float)
    gaps, beds = [], []
    if len(roads) > 8:                # a big map: only the roads near this channel
        tree = shapely.STRtree([r["line"] for r in roads])
        near = tree.query(river, predicate="dwithin", distance=reach)
        roads = [roads[i] for i in sorted(near)]
    for r in roads:
        d = river.distance(r["line"])
        if d > reach:
            continue
        if r.get("deck"):             # on its piers, over the water: it flows under
            if d <= r["half"] + CULVERT_SHOULDER_M + water_half:
                counts["decks_over"] = counts.get("decks_over", 0) + 1
            continue
        bed = r["line"].buffer(r["half"] + CULVERT_SHOULDER_M).intersection(river.buffer(reach))
        if d > r["half"] + CULVERT_SHOULDER_M + water_half:
            beds.append(bed)          # beside the road: its banks keep off the bed
            continue
        cross = shapely.get_coordinates(river.intersection(r["line"]))
        if r["bridge"]:
            deck = [float(np.interp(r["line"].project(Point(c)), r["s"], r["y"])
                          - np.interp(river.project(Point(c)), s, y)) for c in cross]
            if kind == "river" or not deck or max(deck) >= BRIDGE_DECK_UP_M:
                counts["bridges_left"] = counts.get("bridges_left", 0) + 1
                continue
            counts["bridges_cut"] = counts.get("bridges_cut", 0) + 1
        sx = sorted(river.project(Point(c)) for c in cross)
        found = []
        for g in shapely.get_parts(river.intersection(
                r["line"].buffer(r["half"] + max(CULVERT_MARGIN_M,
                                                 CULVERT_SHOULDER_M + water_half)))):
            ss = [river.project(Point(c)) for c in shapely.get_coordinates(g)]
            if not ss:
                continue
            a, b = min(ss), max(ss)
            # a crossing in it, or the channel ends in it: else only beside
            if any(a - 1e-6 <= v <= b + 1e-6 for v in sx) or a <= 1e-6 or b >= s[-1] - 1e-6:
                found.append((a, b))
        key = "crossings" if len(cross) else ("touches" if found else "beside")
        counts[key] = counts.get(key, 0) + 1
        gaps += found
        beds.append(bed)
    gaps.sort()
    merged = []
    for a, b in gaps:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged, beds


def _cut_reach(pts: list[dict], widths: np.ndarray, gaps: list,
               counts: dict | None = None) -> list[tuple]:
    """The pieces of a channel left between its culvert gaps: [(points,
    widths)], each in flow direction with its bed heights, an end point added
    at a gap's edge where that leaves no segment under SPLINE_SEG_MIN_M (else
    the piece ends at its last point before the gap), pieces under
    CULVERT_MIN_PIECE_M left out (counted in counts["pieces_left_out"])."""
    if not gaps:
        return [(pts, widths)]
    xz = np.array([[p["x"], p["z"]] for p in pts], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    widths = np.asarray(widths, float)

    def at(v):
        j = min(int(np.searchsorted(s, v, side="right")) - 1, len(s) - 2)
        f = (v - s[j]) / max(s[j + 1] - s[j], 1e-9)
        q = {k: pts[j][k] + f * (pts[j + 1][k] - pts[j][k]) for k in ("x", "y", "z")}
        return q, widths[j] + f * (widths[j + 1] - widths[j])

    keep, lo = [], 0.0
    for a, b in gaps:
        keep.append((lo, a))
        lo = b
    keep.append((lo, s[-1]))
    out = []
    for a, b in keep:
        if b - a <= 1e-6:
            continue                  # the channel starts or ends in the gap
        if b - a < CULVERT_MIN_PIECE_M:
            if counts is not None:
                counts["pieces_left_out"] = counts.get("pieces_left_out", 0) + 1
            continue
        idx = [i for i in range(len(pts)) if a - 1e-6 <= s[i] <= b + 1e-6]
        piece = [(pts[i], widths[i], s[i]) for i in idx]
        if a > 1e-6 and (not piece or piece[0][2] - a >= SPLINE_SEG_MIN_M):
            q, w = at(a)
            piece.insert(0, (q, w, a))
        if b < s[-1] - 1e-6 and (not piece or b - piece[-1][2] >= SPLINE_SEG_MIN_M):
            q, w = at(b)
            piece.append((q, w, b))
        if len(piece) < 2 or piece[-1][2] - piece[0][2] < CULVERT_MIN_PIECE_M:
            if counts is not None:
                counts["pieces_left_out"] = counts.get("pieces_left_out", 0) + 1
            continue
        out.append(([p for p, _w, _s in piece], np.array([w for _p, w, _s in piece])))
    return out


def _cells_in(poly, area: TerrainArea):
    """(r0, r1, c0, c1, mask) of the grid cells whose centres lie in `poly`
    (local metres), over its bounding window; nothing off the grid."""
    import shapely
    cell = float(area.cell_m)
    x0, z0, x1, z1 = poly.bounds
    c0, c1 = max(0, int(x0 / cell)), min(area.cols, int(x1 / cell) + 1)
    r0, r1 = max(0, area.rows - 1 - int(z1 / cell)), min(area.rows, area.rows - int(z0 / cell))
    if c1 <= c0 or r1 <= r0:
        return None
    cc, rr = np.meshgrid(np.arange(c0, c1), np.arange(r0, r1))
    return r0, r1, c0, c1, shapely.contains_xy(poly, (cc + 0.5) * cell, (area.rows - rr - 0.5) * cell)


def write_rivers_layer(lines_gdf, area: TerrainArea, dem: np.ndarray, out_path: str,
                       *, debug: bool = False, carve_asc: str | None = None,
                       rocks_csv: str | None = None, handoff: str | None = None,
                       roads_layer: str | None = None, max_rocks: int | None = None) -> dict:
    """Write `rivers.layer` from waterway LINES in the grid CRS (a `kind` column
    holds the OSM waterway value). With `carve_asc` (the bundle's
    heightmap.asc), the channels are also cut into it (carve_channels) and its
    heightmap.tif twin rewritten. With `rocks_csv`, boulders in and beside the
    channels (river_rocks, at most `max_rocks`); with `handoff` (a bundle's handoff folder), the
    pebble riverbed is added to its terrain paint (write_riverbed_surface).
    With `roads_layer` (this build's roads.layer), the water passes under its
    roads through culverts (CULVERT_MARGIN_M). Returns a report dict."""
    report = {"counts": {"rivers": 0, "splines": 0}, "files": {}, "skipped": 0}
    channels = []
    roads = culvert_roads(roads_layer, os.path.join(os.path.dirname(os.path.abspath(out_path)),
                                                    "objects")) if roads_layer else []
    culv = {"crossings": 0, "touches": 0, "beside": 0, "bridges_left": 0, "bridges_cut": 0,
            "decks_over": 0,
            "pieces_left_out": 0}
    beds: list = []
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    entities: list[str] = []
    if lines_gdf is not None and len(lines_gdf):
        import shapely
        from shapely.geometry import box
        left, bottom, right, top = area.bounds
        inside = box(left, bottom, right, top)
        idx = 0
        for _, row in lines_gdf.iterrows():
            kind = str(row.get("kind", "") or "")
            width = RIVER_WIDTH_M.get(kind)
            geom = row.geometry
            if width is None or geom is None or geom.is_empty:
                report["skipped"] += 1
                continue
            name = row.get("name")
            name = name if isinstance(name, str) and name.strip() else ""
            geom = shapely.segmentize(geom.intersection(inside), DENSIFY_M)
            for coords in _iter_lines(geom):
                pts = [{"x": float(c[0]) - left, "y": 0.0, "z": float(c[1]) - bottom}
                       for c in coords]
                if len(pts) < 2 or sum(math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                                       for p, q in zip(pts, pts[1:])) < RIVER_MIN_M:
                    report["skipped"] += 1
                    continue
                traced = _trace_channel(pts, area, dem, TRACE_CORRIDOR_M.get(kind, 0.0))
                if traced is not pts:
                    report["counts"]["traced"] = report["counts"].get("traced", 0) + 1
                    pts = traced                      # already on the channel bottom
                else:
                    pts = _snap_to_floor(pts, area, dem, RIVER_SNAP_M.get(kind, 0.0))
                pts = _bed_profile(pts, area, dem)
                radius = max(CORNER_RADIUS_MIN_M, CORNER_RADIUS_WIDTHS * width)
                pts = _round_corners(pts, _simplify(pts), radius)
                pts = _even_out(pts, _simplify(pts))
                if len(pts) < 2:
                    report["skipped"] += 1
                    continue
                if RIVER_SNAP_FINAL_M.get(kind, 0.0) > 0:
                    pts = _bed_profile(_snap_to_floor(pts, area, dem, RIVER_SNAP_FINAL_M[kind],
                                                      smooth=3), area, dem)
                if kind == "stream":
                    pts = _creek_bed(pts, area, dem)
                widths = _channel_widths(pts, area, dem, kind)
                # creeks: wet reaches and dry ones; rivers and canals are all water
                reaches = (_wet_runs(pts, max_grade=STREAM_WET_MAX_GRADE) if kind == "stream"
                           else [(0, len(pts) - 1, True)])
                pieces = []                            # (points, channel widths, wet, water m)
                for first, last, wet in reaches:
                    rw = widths[first:last + 1]
                    depth = RIVER_DEPTH_M[kind]
                    water_m = 0.0
                    if kind == "stream" and wet:
                        # the water fills the whole lidar channel; its ribbon a
                        # margin wider so the banks hide its edges
                        rw = np.maximum(rw, float(area.cell_m))
                        depth = STREAM_WET_DEPTH_M
                        water_m = 1.0
                    parts = [(pts[first:last + 1], rw)]
                    if roads and last > first:
                        gaps, rbeds = _culvert_gaps(
                            pts[first:last + 1], roads, culv,
                            reach=float(np.max(rw)) / 2 + RIVER_BANK_M
                            + max(RIVER_BAR_M.values()) + 2.0,
                            water_half=(float(np.max(rw)) + RIVER_RIBBON_MARGIN_M) / 2,
                            kind=kind)
                        beds += rbeds
                        if gaps:
                            parts = _cut_reach(pts[first:last + 1], rw, gaps, culv)
                            culv["gap_m"] = round(culv.get("gap_m", 0.0)
                                                  + sum(b - a for a, b in gaps), 1)
                    for ppts, prw in parts:
                        channels.append((ppts, prw, depth, kind))
                        start = 0
                        for chunk in _chunk(ppts):
                            pieces.append((chunk, prw[start:start + len(chunk)], wet, water_m))
                            start += len(chunk) - 1    # chunks share their end point
                for chunk, cw, wet, water_m in pieces:
                    idx += 1
                    o = chunk[0]
                    # the ribbon covers the widest cut in this piece; banks trim it
                    ribbon = math.ceil(float(cw.max()) + RIVER_RIBBON_MARGIN_M)
                    water = ""
                    if water_m > 0:
                        water = f" | water: {math.ceil(float(cw.max()) * 2) / 2 + STREAM_RIBBON_MARGIN_M:g}"
                        report["counts"]["wet_stream_m"] = report["counts"].get("wet_stream_m", 0) + round(
                            sum(math.hypot(q["x"] - p["x"], q["z"] - p["z"]) for p, q in zip(chunk, chunk[1:])))
                    body = [f"SplineShapeEntity River_{idx} {{ // {kind}"
                            + (f" | {name}" if name else "")
                            + f" | width: {ribbon:g}" + water
                            + (f" | fq: {RIVER_PREFAB}" if RIVER_PREFAB else ""),
                            f' coords {o["x"]:.3f} {o["y"]:.3f} {o["z"]:.3f}',
                            " Points {"]
                    for j, p in enumerate(chunk):
                        body.append(f"  ShapePoint sp_{j} {{\n"
                                    f'   Position {p["x"] - o["x"]:.3f} '
                                    f'{p["y"] - o["y"]:.3f} {p["z"] - o["z"]:.3f}\n'
                                    f"  }}")
                    body += [" }", "}"]
                    entities.append("\n".join(body))
                    report["counts"]["splines"] += 1
                report["counts"]["rivers"] += 1
    with open(out_path, "w") as f:
        f.write(_RIVER_HEADER + ("\n" + "\n".join(entities) + "\n" if entities
                                 else "// No rivers or streams in this area.\n"))
    report["files"]["rivers.layer"] = os.path.basename(out_path)
    bed_cells = []                    # the road beds the water passes under, as grid windows
    if beds:
        import shapely
        beds = shapely.unary_union(beds)
        bed_cells = [w for w in (_cells_in(g, area) for g in shapely.get_parts(beds)
                                 if not g.is_empty) if w is not None]
    else:
        beds = None
    if roads:
        report["culverts"] = culv
    if write_water_polygon(channels, os.path.join(os.path.dirname(os.path.abspath(out_path)),
                                                  RIVER_WATER_FILE), minus=beds):
        report["files"][RIVER_WATER_FILE] = RIVER_WATER_FILE
    if carve_asc and channels and os.path.exists(carve_asc):
        tif = os.path.splitext(carve_asc)[0] + ".tif"
        if os.path.exists(tif):
            # the GeoTIFF twin: read in float32 (a large map's .asc is gigabytes
            # of text), carve in place, write it back and stream the .asc from it
            import rasterio
            from .rio import write_asc_from_tif
            with rasterio.open(tif) as ds:
                ground = ds.read(1).astype("float32")
                tnd = ds.nodata
            if tnd is not None:
                ground[ground == tnd] = area.nodata
            ground[~np.isfinite(ground)] = area.nodata
            if ground.shape == dem.shape:
                before = ground.copy()
                carve_channels(channels, area, dem, ground, inplace=True)
                for r0, r1, c0, c1, m in bed_cells:   # no cut under a road
                    ground[r0:r1, c0:c1][m] = before[r0:r1, c0:c1][m]
                np.subtract(before, ground, out=before)
                report["carve"] = {"cells": int((before > 0.005).sum()),
                                   "deepest_m": round(float(before.max()), 2)}
                del before
                with rasterio.open(tif, "r+") as ds:
                    ds.write(np.where(ground == area.nodata, ds.nodata if ds.nodata is not None
                                      else area.nodata, ground).astype("float32"), 1)
                write_asc_from_tif(tif, carve_asc)
        else:
            from .bundle_trees import read_asc
            from .rio import write_heightmap
            ground = read_asc(carve_asc).astype(float)
            ground[~np.isfinite(ground)] = area.nodata
            if ground.shape == dem.shape:
                carved = carve_channels(channels, area, dem, ground)
                for r0, r1, c0, c1, m in bed_cells:   # no cut under a road
                    carved[r0:r1, c0:c1][m] = ground[r0:r1, c0:c1][m]
                cut = ground - carved
                report["carve"] = {"cells": int((cut > 0.005).sum()),
                                   "deepest_m": round(float(cut.max()), 2)}
                write_heightmap(carved, area, carve_asc)
    if rocks_csv:
        from .objects import write_object_csv
        rocks = river_rocks(channels, area, dem, max_count=max_rocks)
        if beds is not None and rocks:
            import shapely
            on = shapely.contains_xy(beds, [r["x"] for r in rocks], [r["z"] for r in rocks])
            culv["rocks_left_out"] = int(on.sum())
            rocks = [r for r, o in zip(rocks, on) if not o]
        write_object_csv(rocks, rocks_csv)
        report["counts"]["rocks"] = len(rocks)
        report["files"]["rocks.csv"] = os.path.basename(rocks_csv)
    if handoff and channels:
        bed = riverbed_mask(channels, area, dem)
        for r0, r1, c0, c1, m in bed_cells:           # no pebbles on a road
            bed[r0:r1, c0:c1][m] = False
        if write_riverbed_surface(bed, handoff):
            report["counts"]["riverbed_cells"] = int(bed.sum())
    if debug:
        c = report["counts"]
        print(f"    rivers.layer: {c['splines']} splines ({c['rivers']} waterways), "
              f"{report['skipped']} skipped"
              + (f"; carved {report['carve']['cells']} cells, deepest "
                 f"{report['carve']['deepest_m']} m" if "carve" in report else "")
              + (f"; {c['rocks']} boulders" if "rocks" in c else "")
              + (f"; {c['riverbed_cells']} pebble cells" if "riverbed_cells" in c else "")
              + (f"; culverts under {culv['crossings']} road crossings"
                 f" ({culv['touches']} touching, {culv['beside']} beside,"
                 f" {culv['bridges_left']} bridges left, {culv['decks_over']} under decks)"
                 if "culverts" in report else ""))
    return report
