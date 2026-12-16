"""The sea cave at the south end of Bixby Creek beach, and the pointed rocks on
the sand before it. Runs in Blender 4.5, headless:

    blender -b --python assets/bixby/build_cave.py -- [--fbx DIR] [--blend FILE] [--check]

Writes one FBX per model the way build_bixby.py does and prints the triangles of
every level of detail. Same numbers and seed, same rock. docs/bixby-cave.md.

The cave's own axes, from its mouth on the sand looking out to sea: +X right,
+Y out, +Z up, in metres (in the game +X, +Z, +Y). The rock is a solid in a
distance field: a nose of rock against the cliff and a skin over the ground the
notch (notches.py) cuts, less the cave; then meshed, and cut down to each level.
"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
import openvdb

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rockform as rf                                            # noqa: E402

ADDON = os.path.join(HERE, "..", "..", "enfusion", "addon")
with open(os.path.join(HERE, "cave_site.json")) as f:
    SITE = json.load(f)
with open(os.path.join(ADDON, "..", "notches", "BB_SeaCave_01.json")) as f:
    NOTCH = json.load(f)

SEED = 8902
FLAKE = 0.09                             # a flake stands out of the face over the mouth this far at most
STEP = 0.16                              # the field's grid
PROUD = 0.55                             # the skin stands this far off the cliff
DIVE = 2.4                               # and goes this deep into it past its edge
FOOT = -1.6                              # everything goes this far under the floor
ROCK_FOOT = 2.2                          # the beach rocks go this deep: they stand on a slope
BEDS = (-0.62, 0.30, 0.72)               # square to the rock's layers: they dip steeply
JOINTS = (0.70, 0.55, 0.45)              # square to the cracks across them

# The mouth as the owner's photo shows it from 5 m inside: height over the
# sand, its left and its right side (looking out).
MOUTH = [(-2, -2.9, 2.9), (0.0, -3.10, 2.80), (0.7, -3.0, 2.45), (1.2, -2.45, 2.20), (1.5, -2.05, 2.06),
         (1.8, -1.75, 2.03), (2.2, -1.70, 1.95), (2.6, -1.58, 1.80), (3.05, -1.25, 1.30), (3.35, -0.92, 0.75),
         (3.52, -0.72, 0.25), (3.75, -0.3, -0.1)]
# The cave behind it: metres in from the mouth, centre line to the side, half
# width at the floor, height.
INSIDE = [(0.0, 0.1, 2.95, 3.75), (1.3, 0.25, 3.10, 4.15), (3.2, 0.1, 3.40, 4.20), (5.2, -0.35, 3.05, 3.70),
          (7.0, -1.45, 2.35, 3.05), (8.6, -3.0, 1.75, 2.45), (9.9, -4.5, 1.05, 1.75)]
DEPTH = 9.9
# Rock added to the cliff's foot: centre, half axes. The nose the mouth is in,
# the bulge north of it that comes out onto the sand, the low one south of it.
LUMPS = [((0.1, -2.6, 1.0), (6.4, 4.3, 6.6)), ((-0.4, -2.2, 5.6), (4.6, 3.6, 2.9)), ((6.9, 0.2, 0.3), (2.9, 3.0, 5.2)), ((7.8, -3.4, 2.0), (3.2, 3.6, 8.0)),
         ((-5.6, -1.4, 0.0), (2.9, 2.7, 3.9)), ((-1.2, -6.0, 3.0), (6.4, 4.6, 7.5)),
         ((8.6, 3.6, -0.6), (2.0, 1.6, 2.9)), ((-4.2, 1.0, -0.5), (1.5, 1.2, 1.5))]
LODS = (20000, 7000, 2400, 900)          # triangles
COLLIDER, FIRE = 3000, 6000

# material slots: name, the .emat's GUID (write_cave.py)
MATS = {"dry": ("BB_SeaCave_Rock_01", "B1B5B7A1C0DE0031"),
        "ochre": ("BB_SeaCave_Ochre_01", "B1B5B7A1C0DE0032"),
        "moss": ("BB_SeaCave_Moss_01", "B1B5B7A1C0DE0033"),
        "in": ("BB_SeaCave_Inside_01", "B1B5B7A1C0DE0034"),
        "cliff": ("BB_SeaCave_Cliff_01", "B1B5B7A1C0DE0037"),   # the cave's dry stone; the beach rocks have Rock_01
        "c_stone": ("stone", "D745FD8FC67DB26A")}          # the game's own .gamemat
TILE_M = 3.2
CAVE, ROCKS = "BB_SeaCave_01", ("BB_BeachRock_01_A", "BB_BeachRock_01_B", "BB_BeachRock_01_C")


# --- the cave's field ------------------------------------------------------ #
def to_map(x, y):
    b = math.radians(SITE["yaw"])
    return (SITE["easting"] + x * math.cos(b) + y * math.sin(b),
            SITE["northing"] - x * math.sin(b) + y * math.cos(b))


GROUND = rf.Ground(SITE["heights"], SITE["e0"], SITE["n0"], SITE["cell_m"])
SILL = float(GROUND.at(*to_map(*NOTCH["sill"])))


def floor_z(y):
    """The cut floor's height over the sill's."""
    return NOTCH["rise"] * np.maximum(NOTCH["sill"][1] - np.asarray(y, float), 0)


BASE = SILL + float(floor_z(0.0))        # the pivot: the floor in the middle of the mouth


def ground(x, y):
    """The uncut ground, over the pivot."""
    return GROUND.at(*to_map(x, y)) - BASE


def track(x, y):
    """Metres in from the mouth, metres to the right of the cave's middle."""
    t = np.linspace(0, DEPTH, 100)
    k = np.array(INSIDE)
    cx = np.interp(t, k[:, 0], k[:, 1])
    for _ in range(12):
        cx[1:-1] = (cx[:-2] + cx[1:-1] * 2 + cx[2:]) / 4
    best = np.full(np.shape(x), 1e9, "float32")
    at, off = np.zeros_like(best), np.zeros_like(best)
    for i in range(len(t)):
        a, b = max(i - 1, 0), min(i + 1, len(t) - 1)
        ux, uy = cx[b] - cx[a], -(t[b] - t[a])
        n = math.hypot(ux, uy)
        dx, dy = x - cx[i], y + t[i]
        d = np.hypot(dx, dy)
        m = d < best
        best = np.where(m, d, best)
        at = np.where(m, t[i] + (dx * ux + dy * uy) / n, at)
        off = np.where(m, (-dx * uy + dy * ux) / n, off)
    return at, off


def hollow(x, y, z):
    """Distance to the cave's walls, under 0 inside it."""
    at, off = track(x[:, :, 0], y[:, :, 0])
    at, off = at[:, :, None], off[:, :, None]
    h = z - floor_z(y)
    k, mo = np.array(INSIDE), np.array(MOUTH)
    half, high = np.interp(at, k[:, 0], k[:, 2]), np.interp(at, k[:, 0], k[:, 3])
    # deeper in: walls that lean together to a ragged top, a little to one side
    q = np.clip(h / high, 0, 1.4)
    lean = 0.45 * np.sin(at * 0.9 + 0.6) * q
    room = half * np.sqrt(np.clip(1.02 - np.clip(q, 0, 1.01) ** 2.6, 0.0, 1))
    left, right = lean - room, lean + room
    over = np.maximum(h - high * 1.0, -room)
    a = np.clip(at / 2.0, 0, 1)                     # the mouth's own outline, gone 2 m in
    a = a * a * (3 - 2 * a)
    ml, mr = np.interp(h, mo[:, 0], mo[:, 1]), np.interp(h, mo[:, 0], mo[:, 2])
    side = np.maximum(left * a + ml * (1 - a) - off, off - right * a - mr * (1 - a)) * 0.86
    side = np.maximum(side, over * a + (h - 3.75) * (1 - a))
    return rf.smax(side, at - DEPTH, 0.5)


def cover(x, y):
    """1 over the ground the cut can open (the polygon, two cells round it and
    a metre more), 0 from DIVE farther out."""
    p = np.array(NOTCH["polygon"], float)
    q = np.roll(p, -1, 0)
    d, inside = np.full(x.shape, 1e9), np.zeros(x.shape, bool)
    for (ax, ay), (bx, by) in zip(p, q):
        ex, ey = bx - ax, by - ay
        t = np.clip(((x - ax) * ex + (y - ay) * ey) / (ex * ex + ey * ey), 0, 1)
        d = np.minimum(d, np.hypot(x - ax - t * ex, y - ay - t * ey))
        inside ^= ((ay > y) != (by > y)) & (x < (bx - ax) * (y - ay) / (by - ay + 1e-12) + ax)
    d = np.where(inside, 0, d)
    ragged = np.clip(0.5 + rf.fbm(x / 2.3, y / 2.3, 0 * x, SEED + 12, 2), 0, 1.2)           # wider, never less
    t = np.clip((d - 2 * SITE["cell_m"] * 1.05 - 1.0 - ragged) / DIVE, 0, 1)
    return 1 - t * t * (3 - 2 * t)


def relief(x, y, z, k=1.0):
    """What the weather did to the rock: how far its skin stands out (m). Beds
    with a lip each, cut across by joints into blocks, worn and cracked."""
    edge, bed = rf.layers(x, y, z, BEDS, 0.85, SEED)
    fine, thin = rf.layers(x, y, z, (BEDS[0], BEDS[1] + 0.2, BEDS[2] - 0.1), 0.27, SEED + 40)
    joint, block = rf.layers(x, y, z, JOINTS, 1.7, SEED + 50)
    where = np.clip(0.95 + 0.9 * rf.noise(x / 3.1, y / 3.1, z / 3.1, SEED + 9), 0.3, 1.6)
    out = 0.36 * rf.fbm(x / 2.7, y / 2.7, z / 2.3, SEED + 5, 2) + 0.35 * rf.noise(x / 5.3, y / 5.3, z / 4.1, SEED + 6)
    out = out + where * (0.34 * edge + 0.16 * bed - 0.2) + 0.17 * block + 0.12 * joint - 0.06
    out = out + (0.13 * fine + 0.06 * thin - 0.04) * where
    crack = np.abs(rf.noise(x / 1.5 + 5, y / 1.5, z / 2.2, SEED + 21))
    out = out - 0.14 * np.clip(1 - crack / 0.07, 0, 1)
    return k * (out + 0.09 * rf.noise(x / 0.62, y / 0.62, z / 0.62, SEED + 31))


def mesh_of(d, lo, step):
    g = openvdb.FloatGrid(3.0)
    g.copyFromArray(np.clip(d / step, -3, 3).astype("float32"))
    p, t, q = g.convertToPolygons(isovalue=0.0, adaptivity=0.0)
    return p * step + np.array(lo), np.vstack([q[:, [0, 1, 2]], q[:, [0, 2, 3]]] + ([t] if len(t) else []))


def cave_mesh():
    lo, hi = (-12.5, -18.5, FOOT - 0.5), (12.5, 8.0, 38.0)
    ax = [np.arange(a, b, STEP, dtype="float32") for a, b in zip(lo, hi)]
    x, y, z = np.meshgrid(*ax, indexing="ij", sparse=False)
    gx, gy = x[:, :, 0], y[:, :, 0]
    t = ground(gx, gy)
    soft = sum(ground(gx + a, gy + b) for a in (-.9, 0, .9) for b in (-.9, 0, .9)) / 9
    sy, sx = np.gradient(soft, STEP, axis=1), np.gradient(soft, STEP, axis=0)
    slope = np.sqrt(1 + sx ** 2 + sy ** 2)
    wide = cover(gx, gy)
    # on the open sand the cut takes next to nothing: no rock there
    high = np.max([ground(gx + a, gy + b) for a in (-1.6, 0, 1.6) for b in (-1.6, 0, 1.6)], axis=0) - floor_z(gy)
    m = np.clip((high - 0.35) / 0.8, 0, 1)
    m = wide * m * m * (3 - 2 * m)
    skin = (z - soft[..., None]) / slope[..., None] - (PROUD * m - DIVE * 0.6 * (1 - m))[..., None]
    lumps = np.full(x.shape, 50.0, "float32")
    for c, r in LUMPS:
        q = np.sqrt(sum(((v - o) / s) ** 2 for v, o, s in zip((x, y, z), c, r)))
        lumps = rf.smin(lumps, ((q - 1) * min(r)).astype("float32"), 0.9)
    room = hollow(x, y, z)
    shell = rf.smax(room - 1.25, y - 0.5, 0.8)            # never less than this much rock round the cave
    solid = rf.smin(rf.smin(skin, lumps, 1.3), shell, 0.7)
    r = relief(x, y, z)
    flat = np.clip(m, 0.25, 1)[..., None]
    solid = solid - r * flat
    # the skin must stay over the ground it hides
    solid = np.minimum(solid, np.where(m[..., None] > 0.6, (z - t[..., None] - 0.12) / slope[..., None], 9))
    solid = np.maximum(solid, -(room + r - 0.30))
    # the way out to the sand: the cliff north of the mouth steps back from it
    way = np.maximum(np.maximum(x - 3.0 - 0.33 * y, -x - 3.1 - 0.33 * y), np.maximum(1.1 - y, z - 3.5 - 0.3 * y))
    solid = np.maximum(solid, -(way + 0.8 * r - 0.15))
    # fill what is only a narrow pit, keep the ridges; on the face of the cliff wider pits too
    out = np.clip((room - 0.7) / 0.6, 0, 1)
    for turns, where, deep in ((6, 1.0, 0.035), (60, out, -0.02)):
        soft = solid.copy()
        for k in range(turns):
            soft = np.moveaxis(soft, k % 3, 0)
            soft[1:-1] = (soft[:-2] + 2 * soft[1:-1] + soft[2:]) / 4
            soft = np.moveaxis(soft, 0, k % 3)
        solid = np.minimum(solid, soft + deep + 9 * (1 - where))
    # and plane off the thin flakes the beds leave standing out of the face over the mouth
    soft = solid.copy()
    for k in range(45):
        soft = np.moveaxis(soft, k % 3, 0)
        soft[1:-1] = (soft[:-2] + 2 * soft[1:-1] + soft[2:]) / 4
        soft = np.moveaxis(soft, 0, k % 3)
    up = np.clip((z - 2.6) / 1.0, 0, 1) * np.clip((room - 0.25) / 0.5, 0, 1)
    # and lower down beside the mouth: a thin blade stood on the right foot of the cliff
    up = np.maximum(up, np.clip((z - 0.7) / 0.6, 0, 1) * np.clip((room - 1.3) / 0.8, 0, 1))
    solid = np.where(up > 0, np.maximum(solid, soft - FLAKE - 3 * (1 - up)), solid)
    # (never below the ground it hides)
    solid = np.minimum(solid, np.where(m[..., None] > 0.6, (z - t[..., None] - 0.12) / slope[..., None], 9) + 4 * (1 - up))
    solid = np.maximum(solid, -(room + r - 0.30))         # and never into the cave or the way out
    solid = np.maximum(solid, -(way + 0.8 * r - 0.15))
    solid = np.maximum(solid, FOOT - z)
    v, f = mesh_of(solid, lo, STEP)
    # drop what nobody can see: under ground the notch leaves alone, and under the floor
    deep = np.where(cover(v[:, 0], v[:, 1]) < 0.55, ground(v[:, 0], v[:, 1]) - 1.2, FOOT + 0.35)
    keep = ~((v[:, 2] < np.maximum(deep, FOOT + 0.35))[f].any(1))
    return v, f[keep]


def rock_mesh(which):
    """A pointed rock on the beach: a leaning blade of the same layered rock."""
    seed = SEED + 100 * (which + 1)
    #        half axes at the foot, height, lean of the top, shoulders (x, y, r, h)
    size, high, lean, humps = [((0.85, 0.65), 1.85, (-0.15, 0.05), [(0.85, -0.1, 0.6, 0.95)]),
                               ((1.15, 0.85), 2.35, (0.30, 0.1), [(-0.95, 0.2, 0.75, 1.15)]),
                               ((1.75, 1.15), 1.55, (0.45, -0.1), [(-1.35, 0.25, 0.75, 0.8), (1.2, -.5, .8, .75)])][which]
    s = 0.07
    ax = [np.arange(a, b, s, dtype="float32") for a, b in ((-3.2, 3.2), (-2.6, 2.6), (-2.7, 3.0))]
    x, y, z = np.meshgrid(*ax, indexing="ij")
    q = np.clip(z / high, -0.4, 1)
    r = np.clip(1 - np.maximum(q, 0), 0.02, 1) ** 0.62
    d = (np.sqrt(((x - lean[0] * q * high) / (size[0] * r)) ** 2 + ((y - lean[1] * q * high) / (size[1] * r)) ** 2) - 1)
    d = np.maximum(d * min(size) * r, (z - high) * 0.7)
    for hx, hy, hr, hh in humps:
        e = np.sqrt(((x - hx) / hr) ** 2 + ((y - hy) / hr) ** 2 + (np.maximum(z, 0) / hh) ** 2) - 1
        d = rf.smin(d, e * min(hr, hh), 0.25)
    k = 2.1
    edge, bed = rf.layers(x * k, y * k, z * k, (0.75, 0.25, 0.45), 0.62, seed)
    d = d - (0.15 * rf.fbm(x / 1.1, y / 1.1, z / 1.1, seed, 2) + 0.12 * edge + 0.10 * bed - 0.08)
    d = np.maximum(d, -ROCK_FOOT - 0.1 - z)
    v, f = mesh_of(d, (-3.2, -2.6, -2.7), s)
    return v, f[~(v[:, 2] < -ROCK_FOOT)[f].any(1)]


# --- paint ----------------------------------------------------------------- #
def paint(v, n, cave=True):
    """(slot, mix) per point: mix 0-1 is how much of the slot's second layer
    shows. Slots meet where both show the same wet dark rock (1 on `dry`, 0 on
    the others) or the same dry rock (0 on `dry` and `ochre`)."""
    x, y, z = v.T
    big = rf.fbm(x / 1.9, y / 1.9, z / 1.4, SEED + 60, 3)
    up = z + 1.1 * big + 0.5 * rf.noise(x / 0.7, y / 0.7, z / 0.7, SEED + 61)
    if not cave:
        wet = np.clip(1.15 - up / 0.95, 0, 1)
        return np.zeros(len(v), int), np.clip(wet + 0.25 * np.maximum(big, 0) - 0.05 * n[:, 2], 0, 1)
    at, off = track(x, y)
    k = np.array(INSIDE)
    room = (at > -0.25) & (np.abs(off) < np.interp(at, k[:, 0], k[:, 2]) + 1.1) & (z < np.interp(at, k[:, 0], k[:, 3]) + 1.2)
    # its walls look at the cave's middle, the cliff's face does not
    mid = np.c_[np.interp(np.clip(at, 0.6, DEPTH - 1), k[:, 0], k[:, 1]), -np.clip(at, 0.6, DEPTH - 1), 0 * z + 1.7]
    room &= ((mid - v) * n).sum(1) > 0
    slot = np.zeros(len(v), int)
    wet = np.clip(1.25 - up / 2.1, 0, 1)                                 # the foot of the cliff, where spray reaches
    near = np.clip(1 - (y + 0.25) / 1.2, 0, 1) * np.clip((np.interp(x, [-4.5, -2.5, 2.5, 4.5], [0, 1, 1, 0])), 0, 1) \
        * np.clip(1 - (z - 3.3) / 1.4, 0, 1)
    mix = np.maximum(wet, near)
    seep = np.clip(rf.noise(x / 1.1, y / 1.1, z / 5.0, SEED + 71) * 2.4 - 0.6, 0, 1)
    mix = np.maximum(mix, 0.65 * seep)
    ochre = np.clip(rf.fbm(x / 2.3, y / 2.3, z / 3.1, SEED + 80, 2) * 2.0 - 0.15, 0, 1) * (1 - np.clip(mix * 1.6, 0, 1))
    slot = np.where(ochre > 0.04, 1, slot)
    mix = np.where(slot == 1, ochre, mix)
    deep = np.clip((at - 0.4) / 6.5, 0, 1) ** 0.8
    slot = np.where(room, 3, slot)
    mix = np.where(room, np.clip(deep + 0.12 * big, 0, 1), mix)
    moss = np.clip(rf.fbm(x / 1.6, y / 2.2, z / 1.2, SEED + 91, 2) * 2.6 - 0.75, 0, 1) \
        * np.clip((z - 1.3) / 0.7, 0, 1) * np.clip(1.4 - at / 6, 0, 1) * np.where(off < 1.0, 1, 0.35)
    m = room & (moss > 0.05)
    slot = np.where(m, 2, slot)
    mix = np.where(m, moss, mix)
    return slot, mix


SLOTS = ("dry", "ochre", "moss", "in")


# --- into Blender ---------------------------------------------------------- #
def material(key):
    name = "_".join(MATS[key])
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat["bb_key"] = key
    return mat


def raw(v, f, name):
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", np.asarray(v, "float32").ravel())
    me.loops.add(len(f) * 3)
    me.loops.foreach_set("vertex_index", np.asarray(f, "int32").ravel())
    me.polygons.add(len(f))
    me.polygons.foreach_set("loop_start", np.arange(0, 3 * len(f), 3, dtype="int32"))
    me.update()
    me.validate()
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)
    # only the rock itself: crumbs the noise cut loose go
    bm.verts.index_update()
    seen, best = set(), []
    for s in bm.verts:
        if s.index in seen:
            continue
        part, todo = [], [s]
        seen.add(s.index)
        while todo:
            q = todo.pop()
            part.append(q)
            for e in q.link_edges:
                o = e.other_vert(q)
                if o.index not in seen:
                    seen.add(o.index)
                    todo.append(o)
        best.append(part)
    best.sort(key=len)
    bmesh.ops.delete(bm, geom=[q for p in best[:-1] for q in p], context="VERTS")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    return me


def reduced(me, triangles, name, weight=None):
    ob = bpy.data.objects.new(name, me.copy())
    bpy.context.scene.collection.objects.link(ob)
    mod = ob.modifiers.new("d", "DECIMATE")
    mod.ratio = min(1.0, triangles / max(1, len(me.polygons)))
    mod.use_collapse_triangulate = True
    if weight is not None:
        g = ob.vertex_groups.new(name="keep")
        for w in np.unique(np.round(weight, 1)):
            g.add(np.flatnonzero(np.round(weight, 1) == w).tolist(), float(min(w, 0.95)), "REPLACE")
        mod.vertex_group, mod.vertex_group_factor, mod.invert_vertex_group = "keep", 3.0, True
    new = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    old = ob.data
    bpy.data.objects.remove(ob)
    bpy.data.meshes.remove(old)
    new.name = name
    return new


def finish(me, name, coll, cave, smooth, inward=False):
    """Texture coordinates, materials and normals on one level of detail."""
    n = len(me.vertices)
    v = np.empty(n * 3, "float32")
    me.vertices.foreach_get("co", v)
    v = v.reshape(-1, 3)
    vn = np.empty(n * 3, "float32")
    me.vertices.foreach_get("normal", vn)
    vn = vn.reshape(-1, 3)
    tri = np.empty(len(me.loops), "int32")
    me.loops.foreach_get("vertex_index", tri)
    tri = tri.reshape(-1, 3)
    slot, mix = paint(v, vn, cave)
    fs = np.max(slot[tri], axis=1)                                   # a face takes the last slot of its corners
    used = [s for s in range(4) if (fs == s).any()]
    me.materials.clear()
    for s in used:
        me.materials.append(material("cliff" if cave and SLOTS[s] == "dry" else SLOTS[s]))
    me.polygons.foreach_set("material_index", np.searchsorted(used, fs).astype("int32"))
    # a corner from another slot shows what the two slots have in common there
    own = slot[tri] == fs[:, None]
    other = np.where(fs[:, None] == 1, 0.0, 0.0)
    cm = np.where(own, mix[tri], other)
    # box-projected, 1 = TILE_M; each side turned so that the layers run along it
    fn = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
    an = np.abs(fn) * (1.0, 1.0, 1.15)
    side = np.argmax(an, 1)
    c = v[tri] / TILE_M
    u = np.where(side[:, None] == 0, c[..., 1] + .37, c[..., 0])
    w = np.where(side[:, None] == 2, c[..., 1] + .61, c[..., 2])
    a = np.radians(np.array([24.0, -28.0, 12.0]))[side][:, None]
    uv = np.stack([u * np.cos(a) - w * np.sin(a), u * np.sin(a) + w * np.cos(a)], -1)
    me.uv_layers.new(name="UVMap1").data.foreach_set("uv", uv.astype("float32").ravel())
    # second set: straight into the stock black-to-white ramp, so `mix` is the mask
    uv2 = np.stack([np.full(cm.shape, 0.5), 0.06 + 0.88 * cm], -1)
    me.uv_layers.new(name="UVMap2").data.foreach_set("uv", uv2.astype("float32").ravel())
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    me.set_sharp_from_angle(angle=math.radians(smooth))
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def collider(me, usage, name, coll):
    me.materials.clear()
    me.materials.append(material("c_stone"))
    me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), "int32"))
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    ob["usage"] = usage
    ob.display_type = "WIRE"
    return ob


def importance(v):
    """Where the cave's triangles go: its mouth and what is seen from the sand."""
    x, y, z = v.T
    at, off = track(x, y)
    k = np.array(INSIDE)
    room = (at > -1.0) & (np.abs(off) < np.interp(at, k[:, 0], k[:, 2]) + 1.3) & (z < np.interp(at, k[:, 0], k[:, 3]) + 1.5)
    w = np.where(room, 0.85, 0.35) * np.where(z < -0.25, 0.25, 1.0)
    return np.clip(np.where(room & (at < 1.6), 1.0, w) - 0.03 * np.maximum(z - 6, 0), 0, 1)


def scene(only=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    counts = {}
    for i, name in enumerate((CAVE, *ROCKS)):
        if only and name not in only:
            continue
        cave = i == 0
        v, f = cave_mesh() if cave else rock_mesh(i - 1)
        me = raw(v, f, "full")
        p = np.empty(len(me.vertices) * 3, "float32")
        me.vertices.foreach_get("co", p)
        w = importance(p.reshape(-1, 3)) if cave else None
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
        c = counts[name] = {"full": len(me.polygons)}
        scale = 1 if cave else (0.095, 0.12, 0.13)[i - 1]
        for lod, n in enumerate(LODS):
            n = max(n * scale, (0, 0, 0, 60)[lod])
            ob = finish(reduced(me, n, f"{name}_LOD{lod}", w if lod < 2 else None), f"{name}_LOD{lod}", coll, cave, 70)
            c[f"LOD{lod}"] = len(ob.data.polygons)
        for usage, n, tail in (("Building", COLLIDER, ""), ("FireView", FIRE, "_FireGeo")):
            ob = collider(reduced(me, n * scale, f"UTM_{name}{tail}", None), usage, f"UTM_{name}{tail}", coll)
            c[usage] = len(ob.data.polygons)
        bpy.data.meshes.remove(me)
    return counts


def export(folder):
    """FBX per model with the arguments of Enfusion Blender Tools 1.x."""
    os.makedirs(folder, exist_ok=True)
    for coll in bpy.context.scene.collection.children:
        path = os.path.join(folder, coll.name + ".fbx")
        bpy.ops.export_scene.fbx(
            filepath=path, collection=coll.name, global_scale=1.0, check_existing=False,
            use_selection=False, object_types={"MESH", "OTHER", "EMPTY", "ARMATURE"},
            use_custom_props=True, add_leaf_bones=False, bake_anim=False)
        print(f"  {path}: {os.path.getsize(path) / 1e6:.2f} MB")


def gaps(rays=60000):
    """Looks for holes: rays from the sand, from inside, from above and from the
    bridge must meet the rock's outside or ground the notch did not steepen.
    Returns, per level of detail, the share of rays that did not, and where."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    cell, z = SITE["cell_m"], np.array(SITE["cut"], float)
    h, w = z.shape
    hit = z < GROUND.z - 0.3
    e, n = np.meshgrid(GROUND.e0 + cell * np.arange(w), GROUND.n0 + cell * np.arange(h))
    b = math.radians(SITE["yaw"])
    de, dn = e - SITE["easting"], n - SITE["northing"]
    pts = np.stack([de * math.cos(b) - dn * math.sin(b), de * math.sin(b) + dn * math.cos(b), z - BASE], -1).reshape(-1, 3)
    i = np.arange(h * w).reshape(h, w)
    # the game splits a cell from its south-east to its north-west corner (seen in the game)
    tris = np.vstack([np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, :-1]], -1).reshape(-1, 3),
                      np.stack([i[:-1, 1:], i[1:, 1:], i[1:, :-1]], -1).reshape(-1, 3)])
    ground_tree = BVHTree.FromPolygons(pts.tolist(), tris.tolist())
    cut_wall = hit.ravel()[tris].any(1) & (np.ptp(pts[tris][:, :, 2], axis=1) > 0.6)
    rng = np.random.default_rng(1)
    eyes = {"sand": [(-7, 8, 1.6), (0, 14, 1.6), (8, 12, 1.6), (-2, 5, 1.6), (3, 4, 1.6)],
            "inside": [(0, 1, 1.6), (0.2, -2, 1.6), (-.2, -5, 1.6), (-1.5, -7, 1.2)],
            "above": [(0, 18, 30), (-15, 5, 35), (14, 0, 45), (0, -12, 45)],
            "bridge": [(200 * math.sin(math.radians(a)), 200 * math.cos(math.radians(a)), 78) for a in (68, 75)]}
    out = {}
    for lod in range(4):
        me = bpy.data.objects[f"{CAVE}_LOD{lod}"].data
        tree = BVHTree.FromPolygons([tuple(v.co) for v in me.vertices], [tuple(p.vertices) for p in me.polygons])
        for place, who in eyes.items():
            bad = []
            for k in range(rays // 16):
                o = Vector(who[k % len(who)])
                t = Vector((rng.uniform(-11, 11), rng.uniform(-14, 4), rng.uniform(-0.5, 26))) if place != "inside" \
                    else o + Vector(rng.normal(size=3))
                d = (t - o).normalized()
                if place == "bridge":            # a ray that comes out of the hill beside the patch sees nothing
                    q = o + d * max(0.0, (o.x - 22) / -d.x)
                    if q.z < float(ground(q.x, q.y)):
                        continue
                p, nor, _i, r = tree.ray_cast(o, d)
                _p, _n, gi, gr = ground_tree.ray_cast(o, d)
                if p is not None and (gr is None or r < gr):
                    if nor.dot(d) > 0.02:
                        bad.append(tuple(round(c, 1) for c in p))
                elif gr is not None and cut_wall[gi]:
                    bad.append(tuple(round(c, 1) for c in _p))
            out[lod, place] = (len(bad) / (rays // 16), bad[:6])
    return out


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    for part, c in scene().items():
        print(f"  {part}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    if "--check" in args:
        for (lod, place), (share, where) in gaps().items():
            print(f"  gaps LOD{lod} from {place}: {share:.2%} {where if share else ''}")
    for flag, do in (("--fbx", export),
                     ("--blend", lambda p: bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(p)))):
        if flag in args:
            do(args[args.index(flag) + 1])
