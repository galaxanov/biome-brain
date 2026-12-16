"""The timbers of the plank footbridge and of the cabin's door step, without Blender
(build_footbridge.py makes the models, tests/test_timber.py walks over them).

Metres, as the model has them: x across, y ahead (the game's +Z), z up; the pivot is
on the planks. A timber is (centre, half sizes, turn about x, turn about z, wood):
wood "wood" is the weathered grey-violet, "dark" the posts and the frame.
"""
import math
import random

BRIDGE, STEP = "BB_Footbridge_01", "BB_DoorStep_01"

# The ground along the bridge (y, height over the planks at x -0.55, 0, +0.55), from
# the shipped 2 m heights at the row in placements/point-sur-20k/bixby-footbridge.csv.
# The length and every step are fitted to it: moving the row means new numbers here.
GROUND = [(8.0, -.10, -.12, -.09), (7.0, -.21, -.13, -.09), (6.5, -.18, -.10, -.06), (6.0, -.15, -.07, -.02),
          (5.5, -.12, -.04, -.01), (5.0, -.27, -.26, -.23), (4.5, -.46, -.47, -.44), (4.0, -.67, -.68, -.66),
          (3.0, -.91, -.91, -.84), (2.0, -.95, -.96, -.91), (1.0, -.95, -.95, -.96), (0.0, -.90, -.91, -.92),
          (-1.0, -.75, -.75, -.80), (-2.0, -.48, -.54, -.61), (-3.0, -.29, -.36, -.42), (-4.0, -.11, -.18, -.25),
          (-4.5, -.02, -.09, -.15), (-5.0, .17, .11, .05), (-5.5, .37, .31, .28), (-6.0, .57, .53, .50),
          (-6.5, .79, .75, .72), (-7.0, .98, .95, .91), (-7.5, 1.18, 1.14, 1.10), (-8.0, 1.37, 1.33, 1.29)]
NEAR, FAR = 5.8, -4.4                     # the planks' ends: the level west bank, the foot of the east bank
RUN, STEPS = 0.45, 7
HALF = 0.64                               # half the width that is walked on
POST_Y = 5.35                             # the two posts at the entrance


def ground(y, x=0.0):
    col = 1 if x < -0.3 else 3 if x > 0.3 else 2
    for a, b in zip(GROUND, GROUND[1:]):
        if b[0] <= y <= a[0]:
            return a[col] + (b[col] - a[col]) * (a[0] - y) / (a[0] - b[0])
    raise ValueError(y)


# each tread lies 3 cm over the higher side of the ground at its back edge
TREADS = [(FAR - RUN * k, round(ground(FAR - RUN * (k + 1), -0.55) + 0.03, 3)) for k in range(STEPS)]


def box(x, y, z, a, b, c, wood="wood", tilt=0.0, turn=0.0):
    return (x, y, z), (a, b, c), tilt, turn, wood


def planks(lod):
    """Crosswise, as in the owner's photo: no two alike in width, length or lie, a dark gap
    between them, three broad boards at the entrance."""
    if lod > 1:                           # one slab; the texture has the planks
        return [box(0, (NEAR + FAR) / 2, -0.025, HALF, (NEAR - FAR) / 2, 0.025, "slab")]
    rng, out, y = random.Random(11), [], NEAR
    while y - FAR > 0.05:
        n = len(out)
        wide = rng.uniform(0.29, 0.33) if n < 3 else rng.uniform(0.14, 0.21)
        if y - wide - FAR < 0.12:
            wide = y - FAR
        long = rng.uniform(0.76, 0.81) if n < 3 else rng.uniform(0.60, 0.70) + (0.10 if rng.random() < 0.12 else 0)
        gap = rng.uniform(0.010, 0.024)
        out.append(box(rng.uniform(-0.05, 0.05) if n > 2 else 0, y - wide / 2, -0.025 - rng.uniform(0, 0.012),
                       long, (wide - gap) / 2, 0.025, turn=rng.uniform(-0.013, 0.013)))
        y -= wide
    return out


def rail_z(y):
    """The line over the treads' middles that the handrails follow."""
    y0, y1 = TREADS[0][0] - RUN / 2, TREADS[-1][0] - RUN / 2
    return TREADS[0][1] + (TREADS[-1][1] - TREADS[0][1]) * (y0 - y) / (y0 - y1)


def rails(lod):
    out = []
    a, b = FAR - 0.1, FAR - RUN * STEPS + 0.1
    tilt = math.atan((rail_z(b) - rail_z(a)) / (b - a))
    for x in (-0.68, 0.68):
        for y in (a, (a + b) / 2, b):
            out.append(box(x, y, rail_z(y) + 0.22, 0.032, 0.032, 0.70))
        out.append(box(x, (a + b) / 2, rail_z((a + b) / 2) + 0.95, 0.035, math.hypot(a - b, rail_z(b) - rail_z(a)) / 2 + 0.12,
                       0.022, tilt=tilt))
    return out


def posts():
    """The square posts of the entrance; the one on the right is chest high."""
    return [box(0.93, POST_Y, 0.35, 0.09, 0.09, 1.35, "dark"), box(-0.93, POST_Y, 0.10, 0.09, 0.09, 1.10, "dark")]


def bridge(lod):
    out = planks(lod) + posts()
    mid, half = (NEAR + FAR) / 2, (NEAR - FAR) / 2
    for x in (-0.42, 0.42):                                       # stringers
        out.append(box(x, mid, -0.175, 0.08, half - 0.06, 0.12, "dark"))
    rng = random.Random(5)
    for y, z in TREADS:
        out.append(box(0 if lod > 1 else rng.uniform(-0.02, 0.02), y - RUN / 2, z - 0.025, HALF, RUN / 2 + 0.01, 0.025))
    out += rails(lod)
    if lod < 3:
        for (_y, below), (y, z) in zip([(0, 0)] + TREADS, TREADS):   # boards that close the steps' fronts
            out.append(box(0, y - 0.03, (z + below) / 2 - 0.10, HALF - 0.04, 0.015, (z - below) / 2 + 0.07, "dark"))
        for y in (3.2, -1.7):                                     # two trestles beside the creek
            out.append(box(0, y, -0.37, 0.70, 0.08, 0.075, "dark"))
            for x in (-0.52, 0.52):
                out.append(box(x, y, -1.22, 0.075, 0.075, 0.80, "dark"))
        for y in (NEAR - 0.20, FAR + 0.12):                       # sills in the banks
            out.append(box(0, y, -0.42, 0.70, 0.12, 0.13, "dark"))
    return out


def walk():
    """The walked line (y, z), west to east: the planks, then through the middle of every tread;
    both ends run on down into the ground, so no edge stands up anywhere."""
    last_y, last_z = TREADS[-1]
    return [(NEAR + 0.5, -0.25), (NEAR, 0.0), (FAR + 0.2, 0.0)] + [(y - RUN / 2, z) for y, z in TREADS] + \
        [(last_y - RUN, last_z), (last_y - RUN - 0.35, last_z - 0.22)]


def step(lod):
    """Two boards on two sleepers; x along the wall, y away from it, the pivot on the boards."""
    out = [box(0.01, -0.105, -0.025, 0.90, 0.098, 0.025, turn=0.004), box(-0.02, 0.105, -0.028, 0.87, 0.100, 0.025, turn=-0.006)]
    for x in (-0.62, 0.62):
        out.append(box(x, 0, -0.24, 0.08, 0.185, 0.19, "dark"))
    return out


STEP_SOLID = [box(0, 0, -0.215, 0.90, 0.205, 0.215)]


def corners(t):
    (cx, cy, cz), (a, b, c), tilt, turn, _w = t
    co, si, ct, st = math.cos(tilt), math.sin(tilt), math.cos(turn), math.sin(turn)
    out = []
    for x in (-a, a):
        for y in (-b, b):
            for z in (-c, c):
                y2, z2 = y * co - z * si, y * si + z * co
                out.append((cx + x * ct - y2 * st, cy + x * st + y2 * ct, cz + z2))
    return out


def size(parts):
    """(width, length, middle x, middle y, height over the pivot), as prefab_sizes.py has it."""
    p = [c for t in parts for c in corners(t)]
    lo, hi = [min(q[i] for q in p) for i in range(3)], [max(q[i] for q in p) for i in range(3)]
    return tuple(round(v, 2) for v in (hi[0] - lo[0], hi[1] - lo[1], (hi[0] + lo[0]) / 2, (hi[1] + lo[1]) / 2, hi[2] - lo[2]))
