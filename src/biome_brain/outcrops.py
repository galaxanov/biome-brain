"""Outcrop rocks: groups of the game's granite rocks on a headland's rock
paint, at the foot of sea bluffs and at the ends of beaches (objects/
outcrops.csv). Off unless a profile turns it on.

Point Sur's rock shows outcrops and 0.5-3 m boulders poking through its scrub,
and the beaches end in groups of 3-15 dark boulders of 1-5 m at the foot of
the bluffs. Ground paint cannot make either, so these are entities, each one
held by the server and every client: in groups and
nowhere else (open slopes take stones in the ground cover instead:
headland.py, rocky_grass).

Switch: profile `output.objects.outcrops: {enabled: true}` (off by default;
no count limit unless `max` or output.limits.outcrops sets one). The build writes the setting
and the headland zones (`output.headlands`) to objects/outcrops.json and the
rocks are placed in the bundle's last object step (objects.
place_bundle_objects), from the bundle's own files: heightmap.asc, the rock
paint (handoff/surface_rock.png), the road beds, building footprints and
river beds (handoff/*.png), the road lines. `biome-brain objects <bundle>`
gives the same rows. Switching it off removes both files at the next build.

Where:
  * headland: rock-painted cells inside a headland zone, where the paint is
    HEAD_MIN_WIDTH_M wide or more (open_width). Group centres at least
    HEAD_GROUP_SPACING_M apart, ribs (ground above its surroundings)
    first. A group is one outcrop (a granite rock or slab; a cliff piece on
    faces steeper than CLIFF_MIN_SLOPE_DEG within CLIFF_MAX_SEA_M of the
    sea) and HEAD_SMALL boulders and stones around it.
  * shore: the foot of a steep face (SHORE_STEEP_DEG or steeper, at least
    SHORE_DROP_M higher, within SHORE_REACH_M) within SHORE_MAX_SEA_M of the
    sea, SHORE_MIN_UP_M to SHORE_MAX_UP_M above sea level (out of the swash)
    and on ground under SHORE_MAX_SLOPE_DEG: beach ends and bluff toes.
    Groups SHORE_GROUP_SPACING_M apart of SHORE_GROUP boulders.
A group's small rocks keep (r1 + r2) x SMALL_GAP_SHARE between their centres
and ANCHOR_CLEAR_SHARE of the outcrop's footprint radius off its centre (one
more angle, else left out): no rock stands inside another.
Every rock keeps ROAD_GAP_M off road beds, BUILDING_GAP_M off buildings and
out of river beds and the sea. Over a limit whole groups are left out,
headland groups last.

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

from .limits import count_limit, profile_limits

SETTINGS_FILE = "outcrops.json"
CSV_FILE = "outcrops.csv"

_G = "Prefabs/Rocks/Granite/"
# key -> (resource, footprint radius m, model y min, model y max); at scale 1
OUTCROP_MODELS = {
    "rock_1": ("{9633134198F3AB1A}" + _G + "GraniteRock_01.et", 7.9, -0.7, 7.2),
    "rock_2": ("{FA6727A124372434}" + _G + "GraniteRock_02.et", 8.4, -0.7, 8.5),
    "rock_3": ("{1FFB6B5828D2B35F}" + _G + "GraniteRock_03.et", 12.5, -1.1, 6.8),
    "slab_3": ("{7813FBBE77324674}" + _G + "GraniteSurfaceStone_03.et", 10.0, -1.5, 3.4),
    "slab_4": ("{4527DE86025ECF43}" + _G + "GraniteSurfaceStone_04.et", 10.8, -3.0, 3.5),
    "cliff_1": ("{3F68EE5DCB004B10}" + _G + "GraniteCliff_01.et", 9.0, -1.3, 21.8),
    "cliff_2": ("{533CDABD77C4C43E}" + _G + "GraniteCliff_02.et", 11.3, -2.3, 21.8),
    "cliff_3": ("{B6A096447B215355}" + _G + "GraniteCliff_03.et", 13.5, -1.6, 22.4),
    "boulder_1": ("{735E970ACBB1B473}" + _G + "Granite_Boulder_01.et", 2.1, -1.0, 2.7),
    "boulder_2": ("{1F0AA3EA77753B5D}" + _G + "Granite_Boulder_02.et", 1.9, -2.0, 2.3),
    "beach_1": ("{07FBB9A2F51332E4}" + _G + "Granite_BeachStone_01.et", 2.0, -1.0, 1.8),
    "beach_2": ("{6BAF8D4249D7BDCA}" + _G + "Granite_BeachStone_02.et", 2.2, -0.5, 1.5),
    "beach_3": ("{8E33C1BB45322AA1}" + _G + "Granite_BeachStone_03.et", 2.3, -0.7, 1.3),
    "stone_1": ("{038844285FEE0D7A}" + _G + "GraniteStone_01.et", 1.7, -0.8, 1.0),
    "stone_3": ("{8A403C31EFCF153F}" + _G + "GraniteStone_03.et", 0.9, -0.6, 1.0),
    "cluster_b1": ("{45BE489A63A25CA6}" + _G + "Granite_BeachCluster_01.et", 2.7, -0.4, 0.7),
    "cluster_b2": ("{29EA7C7ADF66D388}" + _G + "Granite_BeachCluster_02.et", 4.0, -0.3, 0.6),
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
SHORE_GROUP_SPACING_M = 60.0
SHORE_GROUP = (3, 12)
SHORE_GROUP_REACH_M = (2.0, 10.0)

ROAD_GAP_M = 3.0
BUILDING_GAP_M = 4.0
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
    number of 0 or more, or none (no limit)."""
    oc = (output or {}).get("objects") if isinstance(output, dict) else None
    s = oc.get("outcrops") if isinstance(oc, dict) else None
    if s is None or isinstance(s, bool):
        return
    if not isinstance(s, dict):
        raise ValueError("output.objects.outcrops must be a mapping ({enabled: true, max: N})")
    if "enabled" in s and not isinstance(s["enabled"], bool):
        raise ValueError("output.objects.outcrops.enabled must be true or false")
    if "max" in s:
        count_limit(s["max"], "output.objects.outcrops.max")


def write_outcrop_settings(odir: str, profile) -> bool:
    """objects/outcrops.json for the bundle's object step when the profile has
    outcrops on (count limit, headland zones); removed when it is off. True when on."""
    from .headland import headland_zones
    path = os.path.join(odir, SETTINGS_FILE)
    s = outcrop_setting(profile)
    if s is None:
        if os.path.exists(path):
            os.remove(path)
        return False
    cap = count_limit(s["max"] if "max" in s else profile_limits(profile).get("outcrops"))
    zones = headland_zones(getattr(profile, "output", None))
    os.makedirs(odir, exist_ok=True)
    from .objects import _write_if_changed
    _write_if_changed(path, json.dumps({"limit": cap, "headlands": zones}, indent=2))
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


def _bilinear(dem, area, x, z):
    """Height at local x, z (metres from the SW corner) as the Workbench terrain
    holds it: bilinear between its vertices (grounding.sampler); NaN off the grid."""
    cell = float(area.cell_m)
    fc = np.asarray(x, float) / cell
    fr = area.rows - 1 - np.asarray(z, float) / cell
    c0, r0 = np.floor(fc).astype(int), np.floor(fr).astype(int)
    tc, tr = fc - c0, fr - r0
    c0c, c1c = np.clip(c0, 0, area.cols - 1), np.clip(c0 + 1, 0, area.cols - 1)
    r0c, r1c = np.clip(r0, 0, area.rows - 1), np.clip(r0 + 1, 0, area.rows - 1)
    v = (dem[r0c, c0c] * (1 - tc) * (1 - tr) + dem[r0c, c1c] * tc * (1 - tr)
         + dem[r1c, c0c] * (1 - tc) * tr + dem[r1c, c1c] * tc * tr)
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
    ring = _bilinear(dem, area, px, pz)
    g0 = float(_bilinear(dem, area, np.array([x]), np.array([z]))[0])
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


def _shore_candidates(dem, area, sea_level, blocked):
    """Bool grid: the foot of steep faces by the sea (module docstring)."""
    from scipy import ndimage
    cell = float(area.cell_m)
    reach = max(1, int(round(SHORE_REACH_M / cell)))
    sea_r = max(1, int(round(SHORE_MAX_SEA_M / cell)))
    halo = max(reach, sea_r) + 2
    out = np.zeros(area.shape, bool)
    for r0 in range(0, area.rows, STRIP_ROWS):
        a0, a1 = max(0, r0 - halo), min(area.rows, r0 + STRIP_ROWS + halo)
        g = np.array(dem[a0:a1], "float32")
        sea = ~np.isfinite(g) | (g <= sea_level + 0.5)
        g[~np.isfinite(g)] = sea_level
        slope = _slope_deg(g, cell)
        steep = (slope >= SHORE_STEEP_DEG) & ~sea
        near_steep = ndimage.maximum_filter(steep.view("uint8"), size=2 * reach + 1) > 0
        near_sea = ndimage.maximum_filter(sea.view("uint8"), size=2 * sea_r + 1) > 0
        high = ndimage.maximum_filter(np.where(steep, g, -1e9), size=2 * reach + 1)
        up = g - sea_level
        m = (near_steep & near_sea & ~sea & (up >= SHORE_MIN_UP_M) & (up <= SHORE_MAX_UP_M)
             & (slope < SHORE_MAX_SLOPE_DEG) & (high - g >= SHORE_DROP_M))
        n = min(STRIP_ROWS, area.rows - r0)
        out[r0:r0 + n] = m[r0 - a0:r0 - a0 + n]
    return out & ~blocked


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


def place_outcrops(dem, area, *, rock=None, zones=(), sea_level=0.0, blocked=None,
                   roads=None, cap=None) -> tuple[list[dict], dict]:
    """Rows for outcrops.csv and a report. dem: heights on the grid of `area`;
    rock: the rock paint (bool grid); zones: headland zones (headland.py);
    blocked: where no rock goes; roads: objects._Roads or None; cap: rocks at
    most (None: no limit)."""
    from .headland import headland_strength, local_relief, open_width, zone_window
    cell = float(area.cell_m)
    size_x, size_z = area.cols * cell, area.rows * cell
    if blocked is None:
        blocked = np.zeros(area.shape, bool)
    left, bottom = area.bounds[0], area.bounds[1]
    groups = []          # (priority, tie, kind, rows)

    def ok_at(x, z):
        if not (1.0 < x < size_x - 1.0 and 1.0 < z < size_z - 1.0):
            return False
        c, r = int(x // cell), area.rows - 1 - int(z // cell)
        if blocked[r, c]:
            return False
        g = dem[r, c]
        if not np.isfinite(g) or g <= sea_level + 0.5:
            return False
        if roads is not None and len(roads) and not roads.clear(left + x, bottom + z, ROAD_GAP_M):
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
        if not ok_at(x, z):
            return False
        s = seat(dem, area, key, x, z, yaw, scale)
        if s is None:
            return False
        pitch, roll, y = s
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

    # shore groups
    shore = _shore_candidates(dem, area, sea_level, blocked)
    shore_cands = int(shore.sum())
    if shore_cands:
        rr, cc = np.nonzero(shore)
        wx, wz = _world_cell(area, rr, cc)
        keep = _hash01(wx, wz, 3) < 0.25            # thin the candidates first: they are many
        rr, cc, wx, wz = rr[keep], cc[keep], wx[keep], wz[keep]
        for (r, c) in _space((rr, cc), _hash01(wx, wz, 4), area, SHORE_GROUP_SPACING_M):
            gx, gz = _world_cell(area, r, c)
            rng = np.random.default_rng(int(gx) * 1000003 + int(gz) + 29)
            x, z = (c + 0.5) * cell, (area.rows - r - 0.5) * cell
            rows = []
            if rng.random() < SHORE_ANCHOR_ODDS:
                for _ in range(ANCHOR_TRIES):
                    k, sc = _pick(SHORE_ANCHOR, rng)
                    if put(rows, k, x, z, rng.uniform(0, 360), sc, "shore"):
                        break
            for _ in range(int(rng.integers(SHORE_GROUP[0], SHORE_GROUP[1] + 1))):
                put_small(rows, SHORE_ROCKS, SHORE_GROUP_REACH_M, x, z, rng, "shore")
            if rows:
                groups.append((1, float(_hash01(gx, gz, 2)), "shore", rows))

    # a limit: whole groups, shore groups go first
    groups.sort(key=lambda g: (g[0], g[1]))
    out, left_out, kept = [], 0, {"headland": 0, "shore": 0}
    for _p, _t, kind, rows in groups:
        if cap is None or len(out) + len(rows) <= cap:
            out += rows
            kept[kind] += 1
        else:
            left_out += len(rows)
    out.sort(key=lambda r: (r["z"], r["x"]))
    by_kind = {k: sum(1 for r in out if r["kind"] == k) for k in ("headland", "shore")}
    models = {}
    for r in out:
        models[r["key"]] = models.get(r["key"], 0) + 1
    report = {"pieces": len(out), "cap": cap, "left_out_cap": left_out, "groups": kept,
              "pieces_by_place": by_kind, "models": dict(sorted(models.items())),
              "candidate_cells": {"headland": head_cands, "shore": shore_cands}}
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
    rows, rep = place_outcrops(dem, area, rock=None if rock is None else rock > 0, zones=zones,
                               sea_level=bundle_sea_level(bundle),
                               blocked=_blocked(bundle, area), roads=roads,
                               # a build before 2026-12-15 wrote the old built-in
                               # limit as "max": 1500 when nobody had set one
                               cap=s.get("limit", None if s.get("max") == 1500 else s.get("max")))
    write_outcrops_csv(rows, cpath)
    rep["file"] = CSV_FILE
    return rep
