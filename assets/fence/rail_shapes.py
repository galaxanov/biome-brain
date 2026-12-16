"""The shapes of the guard rail on wooden posts, without Blender (build_rail.py makes the
models, tests/test_woodrail.py checks them). Axes and parts as in fence_shapes.py: x along
the rail, y toward the road, z up; the pivot is on the ground under the rail's back, at a
joint. Dimensions: woodrail.py.
"""
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from biome_brain import woodrail as wr                           # noqa: E402

LODS = 4
# height over the rail's lower edge and depth toward the road, mm
W = ((0, 0), (40, 30), (50, 83), (80, 83), (135, 5), (176, 5), (231, 83), (261, 83), (271, 30), (311, 0))
W_FAR = ((0, 0), (65, 83), (155, 5), (246, 83), (311, 0))
LOW = 0.476                        # the rail's lower edge: its top is at 0.787
SPLICE_M = 0.32                    # two rails overlap this far at a joint
STEEL_TILE, WOOD_TILE = 1.0, 0.8
POST_W, POST_D, BLOCK_D, BLOCK_LOW = 0.15, 0.20, 0.305, 0.44


def way(name, length):
    """x -> (down, away) of the rail there: its ends sink and turn off."""
    base = name.removesuffix("_dst")
    bent = name.endswith("_dst")

    def at(x):
        q = wr.down(x if base == wr.END else length - x) if base in (wr.START, wr.END) else 0.0
        dz, dy = -0.86 * q, -wr.TURN_M * q
        if bent:                                                 # pushed out and down in the middle
            b = math.sin(math.pi * min(max(x / length, 0), 1)) ** 2
            dz, dy = dz - 0.16 * b * (1 - q), dy - min(0.45, 0.08 * length) * b
        return dz, dy
    return at


def rail(name, length, lod):
    at, flat = way(name, length), name in dict(wr.PIECES)
    line = W if lod < 2 else W_FAR if lod == 2 else (W[0], W[-1])
    n = 1 if flat else ((8, 4, 2, 1) if length > 3 else (4, 3, 2, 1))[lod]
    xs = [length * k / n for k in range(n + 1)]
    out = [sheet(at, line, xs, 0.0, lod == 3)]
    if lod == 0:                                                 # the rail before it lies over this one's start
        out.append(sheet(at, W, [0.0, SPLICE_M], 0.003))
    return out


def sheet(at, line, xs, lift, middle=False):
    v = [0.0]
    for a, b in zip(line, line[1:]):
        v.append(v[-1] + math.dist(a, b) / 1000)
    pts, uv_of, m = [], [], len(line)
    for x in xs:
        dz, dy = at(x)
        for (h, d), w in zip(line, v):
            pts.append((x, d / 1000 + dy + lift + (0.04 if middle else 0), LOW + h / 1000 + dz))
            uv_of.append((x / STEEL_TILE + lift * 90, w / STEEL_TILE))
    # seen from the road (+y) the corners run counter-clockwise
    faces = [(i * m + k + m, i * m + k, i * m + k + 1, i * m + k + m + 1)
             for i in range(len(xs) - 1) for k in range(m - 1)]
    return pts, faces, [uv_of[i] for f in faces for i in f], "rail", not middle


def timber(x0, x1, y0, y1, z0, z1, lean=(0.0, 0.0), rng=None, sides="lrfbt", top="wood"):
    """An upright box, the grain along z; sides: left, right, front (+y), back, top, under."""
    box = [(x, y, z) for z in (z0, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    pts = [(x + lean[0] * (z - max(z0, 0)), y + lean[1] * (z - max(z0, 0)), z) for x, y, z in box]
    side = {"b": (0, 1, 5, 4), "r": (1, 2, 6, 5), "f": (2, 3, 7, 6), "l": (3, 0, 4, 7), "t": (4, 5, 6, 7), "u": (3, 2, 1, 0)}
    u0, v0 = (rng.random(), rng.random()) if rng else (0.0, 0.0)
    out = []
    for mat in ("wood", "ends"):
        faces = [side[s] for s in sides if (s in "tu" and top == "ends") == (mat == "ends")]
        uv = []
        for f in faces:
            wide = math.dist(box[f[0]], box[f[1]])
            if mat == "ends":
                uv += [(0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)]
            else:
                for i, (a, b) in enumerate(((0, 0), (0, 1), (1, 1), (1, 0))):
                    deep = math.dist(box[f[0]], box[f[3]])
                    uv.append((u0 + a * deep / WOOD_TILE, v0 + b * wide / WOOD_TILE))
        if faces:
            out.append((pts, faces, uv, mat, False))
    return out


def bolt(x, y, z, r=0.022):
    """A round head on the rail's face: five sides, no back."""
    rim = [(x + r * math.cos(t), y, z + r * math.sin(t)) for t in (-2 * math.pi * k / 5 for k in range(5))]
    return rim + [(x, y + 0.014, z)], [(k, (k + 1) % 5, 5) for k in range(5)], \
        [(0.5 + 0.02 * k, 0.5 + 0.02 * j) for k in range(5) for j in range(3)], "rail", True


def posts(name, length, lod):
    """[(x, down, y shift at the ground, lean)]; the posts of a bent rail are pushed over with it."""
    at, sound, rng, out = way(name, length), way(name.removesuffix("_dst"), length), random.Random(name), []
    for x in wr.posts(length):
        (dz, dy), (_z, dy0) = at(x), sound(x)
        lean = (math.radians(rng.uniform(-1.2, 1.2)), math.radians(rng.uniform(-1.2, 1.2)))
        if name.endswith("_dst"):
            lean = lean[0], (dy - dy0) / max(LOW + 0.155 + dz, 0.6)
        out.append((x, dz, dy0, lean))
    return out


def parts(name, lod):
    length = dict(wr.PIECES).get(name.removesuffix("_dst"), wr.END_M)
    out, rng = rail(name, length, lod), random.Random(name + " wood")
    for x, dz, dy, lean in posts(name, length, lod):
        top = wr.HEIGHT_M + dz + rng.uniform(-0.015, 0.015)
        y1, y0 = dy - BLOCK_D, dy - BLOCK_D - POST_D
        a, b = x - POST_W / 2, x + POST_W / 2
        block = top > 0.45                                       # none where the rail is nearly down
        deep = -wr.DEPTH_M if lod < 3 else -0.15
        top = max(top, 0.12)
        if lod < 2:
            out += timber(a, b, y0, y1, deep, top, lean, rng, top="ends")
            if block:
                low = (lean[0] * BLOCK_LOW, lean[1] * BLOCK_LOW)
                out += timber(a + low[0], b + low[0], y1 + low[1], dy + low[1], BLOCK_LOW + dz, top - 0.01,
                              lean, rng, sides="lrftu")
        elif lod == 2:
            out += timber(a, b, y0, y1, deep, top, lean, rng, sides="lrfb")
            if block:
                out += timber(a, b, y1, dy, BLOCK_LOW + dz, top, lean, rng, sides="lr")
        else:
            out += timber(a, b, y0, y1, deep, top, lean, rng, sides="bf")
        if lod == 0 and block:
            _dz, dy2 = way(name, length)(x)
            out.append(bolt(x, dy2 + 0.006, LOW + 0.155 + dz))
    if lod == 0:
        dz, dy = way(name, length)(SPLICE_M / 2)
        for x in (0.06, 0.26):
            for h in (0.065, 0.246):
                out.append(bolt(x, dy + 0.084, LOW + h + dz, 0.016))
    return out


def colliders(name):
    """[(name, points, faces, usage)]: the rail with its blocks, which stops everything,
    and a body per post. An end's rail is two bodies, so a car can ride up on it."""
    faces = [(3, 2, 1, 0), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 6, 7)]
    length = dict(wr.PIECES).get(name.removesuffix("_dst"), wr.END_M)
    at, out = way(name, length), []
    n = 1 if name in dict(wr.PIECES) else 2
    for k in range(n):
        x0, x1 = length * k / n, length * (k + 1) / n
        (z0, y0), (z1, y1) = at(x0), at(x1)
        ends = [(x0, y0 - 0.03, z0), (x1, y1 - 0.03, z1), (x1, y1 + 0.083, z1), (x0, y0 + 0.083, z0)]
        pts = [(x, y, z + h) for h in (LOW, LOW + 0.311) for x, y, z in ends]
        out.append((f"UCX_{name}" + (f"_{k + 1}" if k else ""), pts, faces, "BuildingView"))
    for i, (x, dz, dy, lean) in enumerate(posts(name, length, 0)):
        top = max(wr.HEIGHT_M + dz, 0.12)
        y1 = dy if top > 0.45 else dy - BLOCK_D
        pts = timber(x - POST_W / 2, x + POST_W / 2, dy - BLOCK_D - POST_D, y1, -0.3, top)[0][0]
        out.append((f"UCX_{name}_Post{i + 1}", pts, faces, "BuildingView"))
    return out


def triangles(name, lod):
    return sum(len(f) - 2 for _p, faces, *_ in parts(name, lod) for f in faces)


def size(name):
    p = [q for pts, *_ in parts(name, 0) for q in pts]
    lo, hi = [min(q[i] for q in p) for i in range(3)], [max(q[i] for q in p) for i in range(3)]
    return tuple(round(v, 2) for v in (hi[0] - lo[0], hi[1] - lo[1], (hi[0] + lo[0]) / 2, (hi[1] + lo[1]) / 2, hi[2]))
