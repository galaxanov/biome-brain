"""Coast rocks: groups of rock models on a headland's rock paint, on the sea
cliffs, at the foot of the bluffs and the ends of beaches, and in the surf off
them (objects/outcrops.csv). Off unless a profile turns it on.

Real Big Sur cliffs are broken rock: buttresses and ledges on the face, piles
of 1-5 m boulders at the foot, stacks and reefs in the surf. The terrain has a
point every 2 m, so paint and heights give a smooth slope; the models give the
broken edge. They are the game's own granite models under Biome Brain's own
tint (assets/shore_rocks/write_rocks.py: the colour of the cliff paint
BB_Rock_01, darker and browner than the game's grey; no new model). Each is an
entity, held by the server and every client: report.json counts them.

Switch: profile `output.objects.outcrops: {enabled: true}` (off by default).
There is no cap; `max: N` sets one. The build writes the setting
and the headland zones (`output.headlands`) to objects/outcrops.json and the
rocks are placed in the bundle's last object step (objects.
place_bundle_objects), from the bundle's own files: heightmap.asc, the rock
paint (handoff/surface_rock.png), the road beds, building footprints and
river beds (handoff/*.png), the road lines, the objects placed by hand.
`biome-brain objects <bundle>` gives the same rows. Switching it off removes
both files at the next build.

Where:
  * headland: rock-painted cells inside a headland zone, where the paint is
    HEAD_MIN_WIDTH_M wide or more (open_width). Group centres at least
    HEAD_GROUP_SPACING_M apart, ribs (ground above its surroundings)
    first. A group is one outcrop (a granite rock or slab; a cliff piece on
    faces steeper than CLIFF_MIN_SLOPE_DEG within CLIFF_MAX_SEA_M of the
    sea) and HEAD_SMALL boulders and stones around it.
  * cliff: rock paint (no red soil, bluffcolor.py) outside the zones on faces
    of FACE_SLOPE_DEG or steeper within FACE_MAX_SEA_M of the sea,
    FACE_MIN_UP_M or more above it. Groups FACE_GROUP_SPACING_M apart, ribs
    first: a cliff piece or a rock grown into the face, FACE_SMALL boulders
    where a ledge holds them.
  * shore: the foot of a steep face (SHORE_STEEP_DEG or steeper, at least
    SHORE_DROP_M higher, within SHORE_REACH_M) within SHORE_MAX_SEA_M of the
    sea, SHORE_MIN_UP_M to SHORE_MAX_UP_M above sea level (out of the swash)
    and on ground under SHORE_MAX_SLOPE_DEG: beach ends and bluff toes.
    Groups SHORE_GROUP_SPACING_M apart of SHORE_GROUP boulders; on sand paint
    (the photo shows a clean beach) only SHORE_ON_SAND of them.
  * surf: sea bed up to SURF_MAX_DEEP_M deep within SURF_REACH_M of a steep
    face: groups SURF_GROUP_SPACING_M apart of SURF_GROUP rocks. A rock whose
    top would not stand SURF_MIN_OUT_M out of the still sea is left out.
A group's small rocks keep (r1 + r2) x SMALL_GAP_SHARE between their centres
and ANCHOR_CLEAR_SHARE of the outcrop's footprint radius off its centre (one
more angle, else left out): no rock stands inside another.
The rocks of headland and cliff groups are sea cliff. None stands on red soil
(SOIL_SHARE or more of its footprint on the cut bank paint), within
ROADSIDE_M of a main road's edge, or above a main road within ROAD_CUT_M of
it on its landward side: that slope is the road's cut, the sea cliff is under
it (a knoll between the road and the sea is sea cliff too).
A road on a bridge has neither. Shore and surf groups are not asked.
Every rock keeps ROAD_GAP_M and its own radius off the roads, BUILDING_GAP_M off buildings, its
own radius off objects placed by hand, and out of river beds. Over a cap whole
groups are left out: surf first, then shore, cliff, headland.

Seating: the rows carry pitch and roll (CSV columns 6 and 7: degrees the
model's +Z end and its +X side are raised), ALIGN_SHARE of the ground's
slope under the rock, and Y is the ground at the rock's middle less the sink
that puts the rock's footprint (OUTCROP_MODELS radius) EMBED_M or more into
the ground all around it. A rock that would sink more than MAX_SINK_SHARE of
its height (MAX_SINK_SHARE_BIG for an outcrop: bedrock) is left out (a
group's outcrop is tried ANCHOR_TRIES times with other models and turns);
none leans more than MAX_TILT_DEG (on steeper ground it sinks deeper
instead). Sizes are the models' bounding boxes, read from the
game's files (Assets/Rocks/Granite/*.xob, Reforger 1.x); no model's pivot
was checked in Workbench.

The Biome Brain Workbench plugin (BB_Features.c) imports outcrops.csv with
those angles and Y less the ground as the sink, and does not re-seat these
rocks when it settles the other objects (they keep clear of the roads whose
generators reshape the ground).
"""
from __future__ import annotations

import json
import math
import os

import numpy as np

SETTINGS_FILE = "outcrops.json"
CSV_FILE = "outcrops.csv"

_G = "Prefabs/Rocks/BiomeBrain/ShoreRocks/BB_Shore"
# key -> (resource, footprint radius m, model y min, model y max); at scale 1
OUTCROP_MODELS = {
    "rock_1": ("{B1B5B7A1C0DE0070}" + _G + "Rock_01.et", 7.9, -0.7, 7.2),
    "rock_2": ("{B1B5B7A1C0DE0071}" + _G + "Rock_02.et", 8.4, -0.7, 8.5),
    "rock_3": ("{B1B5B7A1C0DE0072}" + _G + "Rock_03.et", 12.5, -1.1, 6.8),
    "slab_3": ("{B1B5B7A1C0DE0073}" + _G + "SurfaceStone_03.et", 10.0, -1.5, 3.4),
    "slab_4": ("{B1B5B7A1C0DE0074}" + _G + "SurfaceStone_04.et", 10.8, -3.0, 3.5),
    "cliff_1": ("{B1B5B7A1C0DE0075}" + _G + "Cliff_01.et", 9.0, -1.3, 21.8),
    "cliff_2": ("{B1B5B7A1C0DE0076}" + _G + "Cliff_02.et", 11.3, -2.3, 21.8),
    "cliff_3": ("{B1B5B7A1C0DE0077}" + _G + "Cliff_03.et", 13.5, -1.6, 22.4),
    "boulder_1": ("{B1B5B7A1C0DE0078}" + _G + "Boulder_01.et", 2.1, -1.0, 2.7),
    "boulder_2": ("{B1B5B7A1C0DE0079}" + _G + "Boulder_02.et", 1.9, -2.0, 2.3),
    "beach_1": ("{B1B5B7A1C0DE007A}" + _G + "BeachStone_01.et", 2.0, -1.0, 1.8),
    "beach_2": ("{B1B5B7A1C0DE007B}" + _G + "BeachStone_02.et", 2.2, -0.5, 1.5),
    "beach_3": ("{B1B5B7A1C0DE007C}" + _G + "BeachStone_03.et", 2.3, -0.7, 1.3),
    "stone_1": ("{B1B5B7A1C0DE007D}" + _G + "Stone_01.et", 1.7, -0.8, 1.0),
    "stone_3": ("{B1B5B7A1C0DE007E}" + _G + "Stone_03.et", 0.9, -0.6, 1.0),
    "cluster_b1": ("{B1B5B7A1C0DE007F}" + _G + "BeachCluster_01.et", 2.7, -0.4, 0.7),
    "cluster_b2": ("{B1B5B7A1C0DE0080}" + _G + "BeachCluster_02.et", 4.0, -0.3, 0.6),
}
# (key, odds, scale range)
HEAD_BIG = (("rock_1", 3, (0.3, 0.5)), ("rock_2", 3, (0.3, 0.5)), ("rock_3", 2, (0.25, 0.4)),
            ("slab_3", 3, (0.35, 0.6)), ("slab_4", 2, (0.3, 0.5)))
HEAD_CLIFF = (("cliff_1", 1, (0.35, 0.55)), ("cliff_2", 1, (0.35, 0.5)), ("cliff_3", 1, (0.3, 0.45)))
HEAD_SMALLS = (("boulder_1", 3, (0.3, 0.8)), ("boulder_2", 3, (0.3, 0.8)), ("stone_1", 3, (0.6, 1.4)),
               ("stone_3", 2, (0.8, 1.6)), ("beach_2", 1, (0.4, 0.8)))
SHORE_ROCKS = (("beach_1", 4, (0.5, 1.2)), ("beach_2", 4, (0.5, 1.2)), ("beach_3", 3, (0.5, 1.2)),
               ("boulder_1", 3, (0.4, 1.0)), ("boulder_2", 3, (0.4, 1.0)),
               ("cluster_b1", 2, (0.8, 1.2)), ("cluster_b2", 1, (0.8, 1.2)))
SHORE_ANCHOR = (("rock_1", 1, (0.2, 0.35)), ("rock_2", 1, (0.2, 0.35)), ("slab_3", 1, (0.25, 0.4)))
SHORE_ANCHOR_ODDS = 0.4

HEAD_GROUP_SPACING_M = 22.0
HEAD_MIN_WIDTH_M = 6.0        # group centres only on rock paint at least this wide
HEAD_SMALL = (2, 6)
HEAD_SMALL_REACH_M = (2.5, 8.0)
CLIFF_MIN_SLOPE_DEG = 50.0
CLIFF_MAX_SEA_M = 40.0

SHORE_STEEP_DEG = 35.0
SHORE_DROP_M = 5.0
SHORE_REACH_M = 25.0
SHORE_MAX_SEA_M = 30.0
SHORE_MIN_UP_M = 1.0
SHORE_MAX_UP_M = 8.0
SHORE_MAX_SLOPE_DEG = 30.0
SHORE_GROUP_SPACING_M = 22.0      # was 60: the owner's photos show a pile at every bluff toe
SHORE_ON_SAND = 0.3               # ...but this share of the groups on a sand beach (it is mostly clean)
SHORE_GROUP = (3, 12)
SHORE_GROUP_REACH_M = (2.0, 10.0)

FACE_ROCKS = (("cliff_1", 3, (0.3, 0.6)), ("cliff_2", 3, (0.3, 0.55)), ("cliff_3", 2, (0.25, 0.5)),
              ("rock_1", 2, (0.4, 0.8)), ("rock_2", 2, (0.4, 0.8)), ("rock_3", 2, (0.3, 0.6)))
FACE_SLOPE_DEG = 42.0
FACE_MAX_SEA_M = 90.0
FACE_MIN_UP_M = 3.0
FACE_GROUP_SPACING_M = 20.0
FACE_SMALL = (0, 3)
FACE_SMALL_REACH_M = (4.0, 10.0)

SURF_ROCKS = (("rock_1", 3, (0.25, 0.6)), ("rock_2", 3, (0.25, 0.6)), ("rock_3", 2, (0.25, 0.5)),
              ("boulder_2", 3, (0.8, 1.6)), ("boulder_1", 3, (0.8, 1.6)))
SURF_MAX_DEEP_M = 2.5
SURF_REACH_M = 40.0
SURF_GROUP_SPACING_M = 30.0
SURF_GROUP = (1, 4)
SURF_GROUP_REACH_M = (3.0, 9.0)
SURF_MIN_OUT_M = 0.4
KINDS = ("headland", "cliff", "shore", "surf")       # over a cap the last go first

ROAD_GAP_M = 3.0
BUILDING_GAP_M = 4.0
SOIL_SHARE = 0.3
ROADSIDE_M = 10.0
ROAD_CUT_M = 45.0
MAIN_ROADS = ("motorway", "trunk", "primary", "secondary", "tertiary")
ALIGN_SHARE = 0.8             # of the ground's slope; cliff pieces stand upright
MAX_TILT_DEG = 35.0           # on steeper ground a rock leans no more and sinks deeper
EMBED_M = 0.1                 # plus EMBED_PER_M per metre of footprint radius
EMBED_PER_M = 0.03
MAX_SINK_SHARE = 0.45
MAX_SINK_SHARE_BIG = 0.65     # an outcrop (rock, slab, cliff) is bedrock: deep in the ground is right
BIG = ("rock", "slab", "cliff")
ANCHOR_TRIES = 3              # a group's outcrop that cannot sit: another model, another turn
SMALL_GAP_SHARE = 0.5         # small rocks of a group: centres (r1 + r2) x this apart at least
ANCHOR_CLEAR_SHARE = 0.6      # and this share of the outcrop's footprint radius off its centre
SMALL_TRIES = 2               # a small rock that lands on another: one more angle
STRIP_ROWS = 1024


# --------------------------------------------------------------------------- #
# settings: profile -> objects/outcrops.json
# --------------------------------------------------------------------------- #
def outcrop_setting(profile) -> dict | None:
    """The profile's output.objects.outcrops when it is on, else None."""
    oc = (getattr(profile, "output", None) or {}).get("objects")
    s = oc.get("outcrops") if isinstance(oc, dict) else None
    if s is True:
        s = {"enabled": True}
    if not isinstance(s, dict) or not s.get("enabled", False):
        return None
    return s


def check_outcrop_setting(output) -> None:
    """Raise ValueError when output.objects.outcrops is malformed (profile
    load, not the end of a long build): `enabled` a bool, `max` a whole
    number of 0 or more."""
    oc = (output or {}).get("objects") if isinstance(output, dict) else None
    s = oc.get("outcrops") if isinstance(oc, dict) else None
    if s is None or isinstance(s, bool):
        return
    if not isinstance(s, dict):
        raise ValueError("output.objects.outcrops must be a mapping ({enabled: true, max: N})")
    if "enabled" in s and not isinstance(s["enabled"], bool):
        raise ValueError("output.objects.outcrops.enabled must be true or false")
    if "max" in s:
        m = s["max"]
        if isinstance(m, bool) or not isinstance(m, int) or m < 0:
            raise ValueError(f"output.objects.outcrops.max must be a whole number of 0 or more "
                             f"(left out: no cap), not {m!r}")


def write_outcrop_settings(odir: str, profile) -> bool:
    """objects/outcrops.json for the bundle's object step when the profile has
    outcrops on (cap, headland zones); removed when it is off. True when on."""
    from .headland import headland_zones
    path = os.path.join(odir, SETTINGS_FILE)
    s = outcrop_setting(profile)
    if s is None:
        if os.path.exists(path):
            os.remove(path)
        return False
    cap = int(s["max"]) if s.get("max") is not None else None
    zones = headland_zones(getattr(profile, "output", None))
    os.makedirs(odir, exist_ok=True)
    from .objects import _write_if_changed
    cut = (getattr(profile, "output", None) or {}).get("cut_bank")
    named = [z for z in (cut.get("include") if isinstance(cut, dict) else None) or ()]   # named raw slopes
    _write_if_changed(path, json.dumps({"max": cap, "headlands": zones, "soil": named}, indent=2))
    return True


# --------------------------------------------------------------------------- #
# placement
# --------------------------------------------------------------------------- #
def _hash01(ix, iz, salt=0):
    with np.errstate(over="ignore"):
        h = (np.asarray(ix, "int64") * 73856093) ^ (np.asarray(iz, "int64") * 19349663) ^ (salt * 83492791)
        h = (h ^ (h >> 13)) * 1274126177
        h = h ^ (h >> 16)
        return (h & 0xFFFFFF).astype("float64") / float(0x1000000)


def _height(dem, area, x, z):
    """Height at local x, z (metres from the SW corner) as the Workbench terrain
    holds it (grounding.corner_weights); NaN off the grid."""
    from .grounding import corner_weights
    cell = float(area.cell_m)
    fc = np.asarray(x, float) / cell
    fr = area.rows - 1 - np.asarray(z, float) / cell
    c0, r0 = np.floor(fc).astype(int), np.floor(fr).astype(int)
    tc, tr = fc - c0, fr - r0
    c0c, c1c = np.clip(c0, 0, area.cols - 1), np.clip(c0 + 1, 0, area.cols - 1)
    r0c, r1c = np.clip(r0, 0, area.rows - 1), np.clip(r0 + 1, 0, area.rows - 1)
    sw, se, nw, ne = corner_weights(tc, 1 - tr)          # rows run from the north
    v = nw * dem[r0c, c0c] + ne * dem[r0c, c1c] + sw * dem[r1c, c0c] + se * dem[r1c, c1c]
    off = (fc < 0) | (fr < -1) | (fc > area.cols) | (fr > area.rows - 1)
    return np.where(off, np.nan, v)


def seat(dem, area, key, x, z, yaw, scale):
    """Pitch, roll (degrees the model's +Z end and +X side are raised) and the
    origin height that set a rock on the ground (module docstring), or None
    when it would sink more than MAX_SINK_SHARE of its height or stands off
    the grid. It leans at most MAX_TILT_DEG."""
    _res, rad, _ymin, ymax = OUTCROP_MODELS[key]
    r = max(rad * scale * 0.8, 0.5)
    ang = np.radians(np.arange(8) * 45.0)
    px, pz = x + r * np.sin(ang), z + r * np.cos(ang)
    ring = _height(dem, area, px, pz)
    g0 = float(_height(dem, area, np.array([x]), np.array([z]))[0])
    if not np.isfinite(g0) or not np.all(np.isfinite(ring)):
        return None
    gx = (ring[2] - ring[6]) / (2 * r)          # east minus west
    gz = (ring[0] - ring[4]) / (2 * r)          # north minus south
    align = 0.0 if key.startswith("cliff") else ALIGN_SHARE
    lean = math.hypot(gx, gz) * align
    cap = math.tan(math.radians(MAX_TILT_DEG))
    if lean > cap:                  # steeper ground: lean no more, sink deeper
        align *= cap / lean
    gx, gz = align * gx, align * gz
    yr = math.radians(yaw)
    fwd = gx * math.sin(yr) + gz * math.cos(yr)
    right = gx * math.cos(yr) - gz * math.sin(yr)
    pitch, roll = math.degrees(math.atan(fwd)), math.degrees(math.atan(right))
    # the tilted ground line through the origin must stay under the ground all round
    plane = gx * (px - x) + gz * (pz - z)
    y = min(g0, float(np.min(ring - plane))) - (EMBED_M + EMBED_PER_M * r)
    share = MAX_SINK_SHARE_BIG if key.startswith(BIG) else MAX_SINK_SHARE
    if g0 - y > share * ymax * scale + EMBED_M + EMBED_PER_M * r:
        return None
    return round(pitch, 2), round(roll, 2), y


def _pick(table, rng):
    odds = np.array([w for _, w, _ in table], float)
    k, _w, (lo, hi) = table[int(rng.choice(len(table), p=odds / odds.sum()))]
    return k, round(float(rng.uniform(lo, hi)), 2)


def _space(cands_rc, score, area, spacing_m) -> list[tuple[int, int]]:
    """Greedy Poisson-disc pick: candidates by score (high first), each at
    least spacing_m from those taken."""
    order = np.argsort(-score, kind="stable")
    cell = float(area.cell_m)
    b = max(spacing_m, 1.0)
    taken, grid = [], {}
    for i in order:
        r, c = int(cands_rc[0][i]), int(cands_rc[1][i])
        x, z = (c + 0.5) * cell, (area.rows - r - 0.5) * cell
        gi, gj = int(x // b), int(z // b)
        ok = True
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for (ox, oz) in grid.get((gi + di, gj + dj), ()):
                    if (ox - x) ** 2 + (oz - z) ** 2 < spacing_m ** 2:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            grid.setdefault((gi, gj), []).append((x, z))
            taken.append((r, c))
    return taken


def _world_cell(area, r, c):
    """Integer world cell indices (the same in any window of the map)."""
    t = area.transform
    return (np.floor((t.c + (np.asarray(c) + 0.5) * t.a) / area.cell_m).astype("int64"),
            np.floor((t.f + (np.asarray(r) + 0.5) * t.e) / area.cell_m).astype("int64"))


def _slope_deg(g, cell):
    gy, gx = np.gradient(g, cell)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def _coast_candidates(dem, area, sea_level, blocked, rock=None):
    """Bool grids {"shore", "cliff", "surf"} (module docstring): the foot of
    steep faces by the sea, the rock-painted faces, the sea bed off them."""
    from scipy import ndimage
    cell = float(area.cell_m)
    reach = max(1, int(round(SHORE_REACH_M / cell)))
    sea_r = max(1, int(round(SHORE_MAX_SEA_M / cell)))
    face_r = max(1, int(round(FACE_MAX_SEA_M / cell)))
    surf_r = max(1, int(round(SURF_REACH_M / cell)))
    halo = max(reach, sea_r, face_r, surf_r) + 2
    out = {k: np.zeros(area.shape, bool) for k in ("shore", "cliff", "surf")}
    near = lambda m, r: ndimage.maximum_filter(m.view("uint8"), size=2 * r + 1) > 0
    for r0 in range(0, area.rows, STRIP_ROWS):
        a0, a1 = max(0, r0 - halo), min(area.rows, r0 + STRIP_ROWS + halo)
        g = np.array(dem[a0:a1], "float32")
        sea = ~np.isfinite(g) | (g <= sea_level + 0.5)
        if not sea.any():
            continue
        bed = np.isfinite(g) & (g <= sea_level - 0.3) & (g >= sea_level - SURF_MAX_DEEP_M)
        g[~np.isfinite(g)] = sea_level
        slope = _slope_deg(g, cell)
        steep = (slope >= SHORE_STEEP_DEG) & ~sea
        high = ndimage.maximum_filter(np.where(steep, g, -1e9), size=2 * reach + 1)
        up = g - sea_level
        n = min(STRIP_ROWS, area.rows - r0)
        inner = slice(r0 - a0, r0 - a0 + n)
        out["shore"][r0:r0 + n] = (near(steep, reach) & near(sea, sea_r) & ~sea & (up >= SHORE_MIN_UP_M)
                                   & (up <= SHORE_MAX_UP_M) & (slope < SHORE_MAX_SLOPE_DEG)
                                   & (high - g >= SHORE_DROP_M))[inner]
        if bed.any():
            tall = steep & (up >= SHORE_DROP_M)
            out["surf"][r0:r0 + n] = (bed & near(tall, surf_r))[inner]
        if rock is not None:
            face = (slope >= FACE_SLOPE_DEG) & (up >= FACE_MIN_UP_M) & ~sea & near(sea, face_r)
            out["cliff"][r0:r0 + n] = face[inner] & rock[r0:r0 + n]
    for m in out.values():
        m &= ~blocked
    return out


def _blocked(bundle, area):
    """Bool grid where no rock goes: road beds (ROAD_GAP_M round them),
    buildings (BUILDING_GAP_M), river beds."""
    from scipy import ndimage
    from .bundle_trees import _png_mask
    hoff = os.path.join(bundle, "handoff")
    out = np.zeros(area.shape, bool)
    for name, gap in (("surface_road_bed.png", ROAD_GAP_M), ("buildings_mask.png", BUILDING_GAP_M),
                      ("surface_riverbed.png", 0.0)):
        m = _png_mask(os.path.join(hoff, name), area.shape)
        if m is None or not m.any():
            continue
        m = m > 0
        k = int(round(gap / area.cell_m))
        if k > 0:
            m = ndimage.binary_dilation(m, iterations=k)
        out |= m
    return out


def _no_sea_cliff(dem, area, roads, red, bed, sea_level=0.0):
    """f(x, z, footprint radius) -> True where a dark sea-cliff rock is out of
    place: on red soil, beside a main road or on the cut above one. red, bed:
    the cut bank and the road bed paint (bool grids) or None; a road without
    bed paint under it is on a bridge."""
    from shapely.geometry import Point
    cell = float(area.cell_m)
    left, bottom = area.bounds[0], area.bounds[1]
    ang = np.radians(np.arange(8) * 45.0)
    ring_x, ring_z = np.r_[0.0, np.sin(ang)], np.r_[0.0, np.cos(ang)]
    main = [k.split(":")[0].replace("_link", "") in MAIN_ROADS for k in roads.kinds] \
        if roads is not None and len(roads) else []

    def at(m, x, z):
        return m[np.clip(area.rows - 1 - (np.asarray(z) // cell).astype(int), 0, area.rows - 1),
                 np.clip((np.asarray(x) // cell).astype(int), 0, area.cols - 1)]

    def to_sea(x, z, x0, z0):
        """metres from x, z to the nearest sea, looked for round x0, z0"""
        k = int((FACE_MAX_SEA_M + 2 * ROAD_CUT_M) // cell) + 1
        r, c = area.rows - 1 - int(z0 // cell), int(x0 // cell)
        a, b = max(r - k, 0), max(c - k, 0)
        g = dem[a:r + k + 1, b:c + k + 1]
        rr, cc = np.nonzero(~np.isfinite(g) | (g <= sea_level + 0.5))
        if not len(rr):
            return math.inf
        return float(np.hypot((cc + b + 0.5) * cell - x, (area.rows - rr - a - 0.5) * cell - z).min())

    def out(x, z, rad):
        if red is not None and at(red, x + 0.7 * rad * ring_x, z + 0.7 * rad * ring_z).mean() >= SOIL_SHARE:
            return True
        if not any(main):
            return False
        p = Point(left + x, bottom + z)
        g = float(_height(dem, area, np.array([x]), np.array([z]))[0])
        for i in roads.near(p, ROAD_CUT_M):
            if not main[i]:
                continue
            ln = roads.lines[i]
            q = ln.interpolate(ln.project(p))
            qx, qz = np.array([q.x - left]), np.array([q.y - bottom])
            if bed is not None and not at(bed, qx, qz)[0]:
                continue                                  # a bridge
            if p.distance(q) - roads.half[i] <= ROADSIDE_M:
                return True
            if g >= float(_height(dem, area, qx, qz)[0]) - 1.0 \
                    and to_sea(x, z, x, z) >= to_sea(float(qx[0]), float(qz[0]), x, z):
                return True
        return False
    return out


def place_outcrops(dem, area, *, rock=None, zones=(), sea_level=0.0, blocked=None, roads=None,
                   cap=None, soil=None, clear=None, sand=None, red=None, bed=None) -> tuple[list[dict], dict]:
    """Rows for outcrops.csv and a report. dem: heights on the grid of `area`;
    rock: the rock paint (bool grid); zones: headland zones (headland.py);
    blocked: where no rock goes; roads: objects._Roads or None; cap: None for
    no cap; soil: a function that says which cells of a
    bool grid are red soil (no cliff piece on it); sand, red, bed: the sand, cut
    bank and road bed paint; clear: handplaced.Clearance or None."""
    from .headland import headland_strength, local_relief, open_width, zone_window
    cell = float(area.cell_m)
    size_x, size_z = area.cols * cell, area.rows * cell
    if blocked is None:
        blocked = np.zeros(area.shape, bool)
    left, bottom = area.bounds[0], area.bounds[1]
    groups = []          # (priority, tie, kind, rows)
    no_cliff = _no_sea_cliff(dem, area, roads, red, bed, sea_level)
    off_place = [0]

    def ok_at(x, z, surf=False, rad=0.0):
        if not (1.0 < x < size_x - 1.0 and 1.0 < z < size_z - 1.0):
            return False
        c, r = int(x // cell), area.rows - 1 - int(z // cell)
        if blocked[r, c]:
            return False
        g = dem[r, c]
        if not np.isfinite(g) or (g <= sea_level + 0.5) != surf:
            return False
        if roads is not None and len(roads) and not roads.clear(left + x, bottom + z, ROAD_GAP_M + rad):
            return False
        return True

    def crowded(rows, key, x, z, scale):
        """A small rock that would stand in another of its group, or inside
        the group's outcrop (an entity nobody sees)."""
        rad = OUTCROP_MODELS[key][1] * scale
        for o in rows:
            orad = OUTCROP_MODELS[o["key"]][1] * o["scale"]
            gap = orad * ANCHOR_CLEAR_SHARE if o["key"].startswith(BIG) else (rad + orad) * SMALL_GAP_SHARE
            if (o["x"] - x) ** 2 + (o["z"] - z) ** 2 < gap * gap:
                return True
        return False

    def put_small(rows, table, reach, x, z, rng, kind):
        k2, s2 = _pick(table, rng)
        yaw = rng.uniform(0, 360)
        for _ in range(SMALL_TRIES):
            a, d = rng.uniform(0, 2 * math.pi), rng.uniform(*reach)
            px, pz = x + d * math.sin(a), z + d * math.cos(a)
            if not crowded(rows, k2, px, pz, s2):
                return put(rows, k2, px, pz, yaw, s2, kind)
        return False

    def put(rows, key, x, z, yaw, scale, kind):
        rad = OUTCROP_MODELS[key][1] * scale
        if not ok_at(x, z, kind == "surf", rad):
            return False
        if clear and clear.hits(left + x, bottom + z, margin=rad):
            return False
        s = seat(dem, area, key, x, z, yaw, scale)
        if s is None:
            return False
        if kind in ("headland", "cliff") and no_cliff(x, z, rad):
            off_place[0] += 1
            return False
        pitch, roll, y = s
        if kind == "surf" and y + OUTCROP_MODELS[key][3] * scale < sea_level + SURF_MIN_OUT_M:
            return False
        rows.append({"prefab": OUTCROP_MODELS[key][0], "key": key, "kind": kind,
                     "x": float(x), "y": float(y), "z": float(z), "yaw": round(float(yaw) % 360, 2),
                     "pitch": pitch, "roll": roll, "scale": scale})
        return True

    # headland groups
    head_cands = 0
    win = zone_window(area, zones, HEAD_MIN_WIDTH_M + 2 * cell) if (rock is not None and zones) else None
    if win is not None:              # the zones' window only: they are small, the map is not
        wr0, wr1, wc0, wc1 = win
        w, _lim = headland_strength(area, zones, win)
        cand = rock[wr0:wr1, wc0:wc1] & (w > 0) & ~blocked[wr0:wr1, wc0:wc1]
        # not on a thin line of paint (a beach berm's face)
        cand = open_width(cand, HEAD_MIN_WIDTH_M, cell)
        if cand.any():
            rr, cc = np.nonzero(cand)
            rr, cc = rr + wr0, cc + wc0
            r0, r1 = max(0, rr.min() - 8), min(area.rows, rr.max() + 9)
            c0, c1 = max(0, cc.min() - 8), min(area.cols, cc.max() + 9)
            sub = np.array(dem[r0:r1, c0:c1], "float32")
            sea = ~np.isfinite(sub) | (sub <= sea_level + 0.5)
            sub[~np.isfinite(sub)] = sea_level
            from scipy.ndimage import distance_transform_edt
            dsea = distance_transform_edt(~sea) * cell
            slope = _slope_deg(sub, cell)
            rel = local_relief(sub, cell)
            lr, lc = rr - r0, cc - c0
            wx, wz = _world_cell(area, rr, cc)
            score = rel[lr, lc] + 1.5 * _hash01(wx, wz, 1)
            head_cands = len(rr)
            for (r, c) in _space((rr, cc), score, area, HEAD_GROUP_SPACING_M):
                gx, gz = _world_cell(area, r, c)
                rng = np.random.default_rng(int(gx) * 1000003 + int(gz) + 17)
                x, z = (c + 0.5) * cell, (area.rows - r - 0.5) * cell
                sl = slope[r - r0, c - c0]
                gy_, gx_ = np.gradient(sub[max(0, r - r0 - 1):r - r0 + 2, max(0, c - c0 - 1):c - c0 + 2])
                down = math.degrees(math.atan2(-float(np.mean(gx_)), float(np.mean(gy_))))  # downhill bearing
                cliff = sl >= CLIFF_MIN_SLOPE_DEG and dsea[r - r0, c - c0] <= CLIFF_MAX_SEA_M
                rows = []
                for _ in range(ANCHOR_TRIES):
                    key, scale = _pick(HEAD_CLIFF if cliff else HEAD_BIG, rng)
                    yaw = (down if cliff else rng.uniform(0, 360)) + rng.uniform(-25, 25)
                    if put(rows, key, x, z, yaw, scale, "headland"):
                        break
                for _ in range(int(rng.integers(HEAD_SMALL[0], HEAD_SMALL[1] + 1))):
                    put_small(rows, HEAD_SMALLS, HEAD_SMALL_REACH_M, x, z, rng, "headland")
                if rows:
                    groups.append((0, float(_hash01(gx, gz, 2)), "headland", rows))

    # the coast outside the zones: cliff faces, bluff toes, surf
    coast = _coast_candidates(dem, area, sea_level, blocked, rock)
    if win is not None:
        coast["cliff"][wr0:wr1, wc0:wc1] &= w <= 0
    if soil is not None:
        coast["cliff"] &= ~soil(coast["cliff"])
    counts = {"headland": head_cands, **{k: int(m.sum()) for k, m in coast.items()}}

    def centres(kind, share, spacing, salt, score=None):
        """(x, z, uphill bearing, group's random source) of the groups of a kind"""
        rr, cc = np.nonzero(coast[kind])
        if not len(rr):
            return
        wx, wz = _world_cell(area, rr, cc)
        keep = _hash01(wx, wz, salt) < share         # thin the candidates first: they are many
        rr, cc, wx, wz = rr[keep], cc[keep], wx[keep], wz[keep]
        sc = _hash01(wx, wz, salt + 1)
        if score is not None and len(rr):
            sc = sc + score(rr, cc)
        for (r, c) in _space((rr, cc), sc, area, spacing):
            gx, gz = _world_cell(area, r, c)
            rng = np.random.default_rng(int(gx) * 1000003 + int(gz) + 26 + salt)
            x, z = (c + 0.5) * cell, (area.rows - r - 0.5) * cell
            q = np.nan_to_num(dem[max(0, r - 1):r + 2, max(0, c - 1):c + 2], nan=sea_level)
            gy_, gx_ = np.gradient(q) if min(q.shape) > 1 else (np.zeros(1), np.zeros(1))
            yield x, z, math.degrees(math.atan2(-float(np.mean(gx_)), float(np.mean(gy_)))), rng, (gx, gz)

    def anchor(rows, table, x, z, rng, kind, down=None):
        for _ in range(ANCHOR_TRIES):
            k, sc = _pick(table, rng)
            yaw = down + rng.uniform(-25, 25) if down is not None and k.startswith("cliff") else rng.uniform(0, 360)
            if put(rows, k, x, z, yaw, sc, kind):
                return True
        return False

    def rib(rr, cc):
        """ribs first: the ground over the mean of the cells 8 m around"""
        k = max(1, int(round(8.0 / cell)))
        at = lambda dr, dc: np.nan_to_num(dem[np.clip(rr + dr, 0, area.rows - 1),
                                              np.clip(cc + dc, 0, area.cols - 1)], nan=sea_level)
        return at(0, 0) - sum(at(i, j) for i in (-k, 0, k) for j in (-k, 0, k)) / 9.0

    for x, z, down, rng, g in centres("cliff", 0.5, FACE_GROUP_SPACING_M, 5, rib):
        rows = []
        anchor(rows, FACE_ROCKS, x, z, rng, "cliff", down)
        for _ in range(int(rng.integers(FACE_SMALL[0], FACE_SMALL[1] + 1))):
            put_small(rows, HEAD_SMALLS, FACE_SMALL_REACH_M, x, z, rng, "cliff")
        if rows:
            groups.append((1, float(_hash01(*g, 2)), "cliff", rows))
    for x, z, _d, rng, g in centres("shore", 0.25, SHORE_GROUP_SPACING_M, 3):
        rows = []
        if sand is not None and sand[area.rows - 1 - int(z // cell), int(x // cell)] \
                and _hash01(*g, 9) >= SHORE_ON_SAND:
            continue
        if rng.random() < SHORE_ANCHOR_ODDS:
            anchor(rows, SHORE_ANCHOR, x, z, rng, "shore")
        for _ in range(int(rng.integers(SHORE_GROUP[0], SHORE_GROUP[1] + 1))):
            put_small(rows, SHORE_ROCKS, SHORE_GROUP_REACH_M, x, z, rng, "shore")
        if rows:
            groups.append((2, float(_hash01(*g, 2)), "shore", rows))
    for x, z, _d, rng, g in centres("surf", 0.25, SURF_GROUP_SPACING_M, 7):
        rows = []
        anchor(rows, SURF_ROCKS, x, z, rng, "surf")
        for _ in range(int(rng.integers(SURF_GROUP[0], SURF_GROUP[1] + 1)) - 1):
            put_small(rows, SURF_ROCKS, SURF_GROUP_REACH_M, x, z, rng, "surf")
        if rows:
            groups.append((3, float(_hash01(*g, 2)), "surf", rows))

    # a cap leaves out whole groups
    cap = None if cap is None else max(0, int(cap))
    groups.sort(key=lambda g: (g[0], g[1]))
    out, left_out, kept = [], 0, {k: 0 for k in KINDS}
    for _p, _t, kind, rows in groups:
        if cap is None or len(out) + len(rows) <= cap:
            out += rows
            kept[kind] += 1
        else:
            left_out += len(rows)
    out.sort(key=lambda r: (r["z"], r["x"]))
    by_kind = {k: sum(1 for r in out if r["kind"] == k) for k in KINDS}
    models = {}
    for r in out:
        models[r["key"]] = models.get(r["key"], 0) + 1
    report = {"pieces": len(out), "cap": cap, "left_out_cap": left_out, "groups": kept,
              "pieces_by_place": by_kind, "models": dict(sorted(models.items())),
              "left_out_road_or_soil": off_place[0], "candidate_cells": counts}
    return out, report


def write_outcrops_csv(rows, path) -> str:
    """outcrops.csv: "prefab" X Y Z Yaw Pitch Roll Scale (objects.
    write_object_csv's layout, with the pitch and roll filled in)."""
    from .objects import _write_if_changed
    text = "".join(f'"{r["prefab"]}" {r["x"]:.3f} {r["y"]:.3f} {r["z"]:.3f} '
                   f'{r["yaw"]:.3f} {r["pitch"]:.2f} {r["roll"]:.2f} {r["scale"]:g}\n' for r in rows)
    _write_if_changed(path, text)
    return path


def bundle_sea_level(bundle) -> float:
    """The build's sea level: handoff/forest_inputs.json, else manifest.json, else 0."""
    from .bundle_trees import _sea_level
    from .enfusion import _read_forest_inputs
    v = _read_forest_inputs(os.path.join(bundle, "handoff")).get("sea_level_m")
    return float(v) if isinstance(v, (int, float)) else _sea_level(bundle, None)


def write_bundle_outcrops(bundle, area, dem, roads=None) -> dict | None:
    """The bundle's outcrops.csv from objects/outcrops.json (written by the
    build when the profile has outcrops on). Without that file an old
    outcrops.csv is removed and None returned."""
    from .bundle_trees import _png_mask
    odir = os.path.join(bundle, "objects")
    spath, cpath = os.path.join(odir, SETTINGS_FILE), os.path.join(odir, CSV_FILE)
    try:
        with open(spath, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = None
    if not isinstance(s, dict):
        if os.path.exists(cpath):
            os.remove(cpath)
        return None
    from .headland import headland_zones
    zones = headland_zones({"headlands": s.get("headlands") or []})
    rock = _png_mask(os.path.join(bundle, "handoff", "surface_rock.png"), area.shape)
    sand = np.zeros(area.shape, bool)
    for name in ("surface_sand.png", "surface_wet_sand.png"):
        m = _png_mask(os.path.join(bundle, "handoff", name), area.shape)
        if m is not None:
            sand |= m > 0
    red, bed = (_png_mask(os.path.join(bundle, "handoff", f"surface_{n}.png"), area.shape)
                for n in ("cut_bank", "road_bed"))
    from .bluffcolor import bundle_soil
    named = [(float(z["x"]), float(z["y"]), float(z["r_m"])) for z in s.get("soil") or ()]

    def soil(where):
        out = bundle_soil(bundle, area, dem, where)
        r, c = np.nonzero(where)
        x, y = area.transform * (c + 0.5, r + 0.5)
        for e, n, rad in named:
            near = np.hypot(x - e, y - n) <= rad
            out[r[near], c[near]] = True
        return out
    from .handplaced import load_clearance
    rows, rep = place_outcrops(dem, area, rock=None if rock is None else rock > 0, zones=zones,
                               sea_level=bundle_sea_level(bundle),
                               blocked=_blocked(bundle, area), roads=roads,
                               cap=s.get("max"), soil=soil,
                               clear=load_clearance(odir, area), sand=sand,
                               red=None if red is None else red > 0, bed=None if bed is None else bed > 0)
    write_outcrops_csv(rows, cpath)
    rep["file"] = CSV_FILE
    return rep
