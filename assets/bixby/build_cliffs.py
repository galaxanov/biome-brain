"""Pieces of Bixby's sea cliff: four for its foot, seven for its face. Runs in
Blender 4.5, headless:

    blender -b --python assets/bixby/build_cliffs.py -- --out DIR [--only NAME ...] [--blend FILE] [--quick]

Writes per piece one FBX (as build_cave.py does), and its baked maps as .npz;
pack_cliffs.py makes the textures of those, write_cliffs.py the materials.
Same numbers and seeds, same rock. docs/bixby-cave.md.

A piece looks out along +Y (game +Z), +X to the right hand of somebody looking
out, +Z up; its pivot is on the sand line, in the middle. The rock is a solid
in a distance field: a leaning face with ribs, cut into blocks along three sets
of cracks (rockform.broken), some of them fallen out. The steep streaks of the
gneiss are the closest of the sets. The edges dive into the hill.
"""
import json
import math
import os
import sys

import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rockform as rf                                            # noqa: E402
from build_cave import BEDS, JOINTS, material, mesh_of, raw, reduced, MATS, collider, export  # noqa: E402

# name: what it is, width, height, depth out of the hill, seed, the .emat's GUID
PIECES = {
    "BB_CliffFoot_01_A": ("foot", 10.0, 4.2, 3.2, 11),
    "BB_CliffFoot_01_B": ("foot", 10.0, 3.8, 3.0, 12),
    "BB_CliffFoot_01_C": ("nose", 6.0, 5.0, 4.5, 13),
    "BB_CliffFoot_01_D": ("rib", 12.0, 2.4, 4.4, 14),
    "BB_CliffFace_01_A": ("face", 16.0, 12.0, 4.0, 21),
    "BB_CliffFace_01_B": ("face", 16.0, 12.0, 4.0, 22),
    "BB_CliffFace_01_C": ("face", 9.0, 8.0, 3.0, 23),
    "BB_CliffFace_01_D": ("face", 9.0, 8.0, 3.0, 24),
    "BB_CliffFace_01_E": ("face", 9.0, 8.0, 3.0, 25),
    "BB_CliffFace_01_F": ("spur", 6.0, 14.0, 4.2, 26),
    "BB_CliffFace_01_G": ("spur", 6.0, 14.0, 4.2, 27),
}
LODS = {"foot": (5000, 1800, 600, 120), "nose": (5000, 1800, 600, 120), "rib": (4500, 1600, 550, 120),
        "face": (8000, 2800, 900, 90), "spur": (7000, 2500, 800, 90)}
SMALL_FACE = (5000, 1800, 600, 90)
LEAN = {"foot": 72.0, "nose": 74.0, "rib": 60.0, "face": 64.0, "spur": 68.0}      # degrees, back into the hill
UNDER = {"foot": 1.4, "nose": 1.5, "rib": 1.2, "face": 1.2, "spur": 1.2}          # metres under the sand line
BEHIND = 1.1                             # the sides and the top dive this deep behind the hill's skin
FLAT = (0.06, 0.12, 0.99)                # the third crack set lies nearly level
MAP = 1024
TILE_M = 3.0                             # one tile of the rock texture
# the sides the rock is seen from: out, half right, half left, up, down, right, left, back
WAYS = np.array([(0, 1, .35), (.85, .5, .2), (-.85, .5, .2), (0, .25, 1), (0, .3, -1), (1, -.4, 0), (-1, -.4, 0), (0, -1, 0)], float)
WAYS /= np.linalg.norm(WAYS, axis=1)[:, None]


def slots():
    """(near material, far material) names of a piece with their GUIDs: the FBX names them."""
    with open(os.path.join(HERE, "cliff_guids.json")) as f:
        return json.load(f)


def face_field(kind, wide, high, deep, seed, x, y, z):
    """The unbroken solid: under 0 in the rock. The hill's skin goes through
    the pivot and leans back by LEAN; the piece stands out of it by its relief
    and comes back under it at its sides and top."""
    back = 1 / math.tan(math.radians(LEAN[kind]))
    up = np.clip(z / high, -0.5, 1.5)
    a = np.abs(x + 0.7 * rf.noise(z / 3.0, 0 * z + seed, 0 * z, seed)) / (wide / 2)
    side = np.clip((1.0 - a) / (0.30 if wide > 8 else 0.42), 0, 1)
    top = np.clip((1.0 - up + 0.16 * rf.noise(x / 2.2, 0 * x + seed, 0 * x, seed + 1)) / 0.28, 0, 1)
    if kind in ("foot", "nose", "rib"):                         # no even top edge: each streak ends at its own height
        b = (x * BEDS[0] + z * BEDS[2]) / 0.75
        torn = 0.25 * rf.noise(b, 0 * x + 0.5, 0 * x, seed + 5) + 0.15 * rf.noise(x / 1.5, 0 * x, 0 * x + 0.5, seed + 6)
        top = np.clip((0.86 - up + torn) / 0.42, 0, 1)
    show = side * side * (3 - 2 * side) * top * top * (3 - 2 * top)
    # ribs along the streaks, gullies between them
    n = np.array(BEDS) / np.linalg.norm(BEDS)
    s = x * n[0] + z * n[2] * 0.55 + 0.6 * rf.noise(x / 5, z / 5, 0 * x, seed + 2)
    rib = np.sin(s * 2 * math.pi / {"foot": 3.6, "nose": 4.5, "rib": 5.0, "face": 4.4, "spur": 5.5}[kind] + seed)
    rib = np.sign(rib) * np.abs(rib) ** 0.7
    big = rf.fbm(x / 4.5, z / 4.5, 0 * x + 0.37 * seed, seed + 3, 2)
    relief = deep * {"foot": 0.36, "nose": 0.40, "rib": 0.36, "face": 0.34, "spur": 0.42}[kind]
    out = relief * (1.0 + 0.45 * rib + 0.5 * big)
    if kind == "nose":
        out = out + 1.5 * np.sqrt(np.clip(1 - (x / 2.7) ** 2, 0, 1)) * np.clip(1.15 - 0.55 * up, 0, 1)
    if kind == "rib":                                           # a low tongue, washed round
        out = out + 1.5 * np.clip(1 - (x / 5.0) ** 2, 0, 1) * np.clip(1.0 - up, 0, 1)
    if kind == "spur":
        out = out + 1.5 * np.clip(1 - (x / 2.2) ** 2, 0, 1)
    if kind in ("foot", "rib"):
        out = out + 0.7 * np.clip(0.4 - up, 0, 1)
    front = -np.maximum(z, -1.0) * back + out * show - BEHIND * (1 - show)
    d = (y - front) / math.sqrt(1 + back * back) * 0.92
    return d.astype("float32"), show.astype("float32")


def solid(name, step):
    kind, wide, high, deep, number = PIECES[name]
    seed = 9100 + number * 37
    lo = (-wide / 2 - 0.6, -high * 1 / math.tan(math.radians(LEAN[kind])) - BEHIND - 0.8, -UNDER[kind] - 0.3)
    hi = (wide / 2 + 0.6, deep + 1.6, high * 1.12 + 0.5)
    ax = [np.arange(a, b, step, dtype="float32") for a, b in zip(lo, hi)]
    x, y, z = np.meshgrid(*ax, indexing="ij")
    d, show = face_field(kind, wide, high, deep, seed, x, y, z)
    d = d - 0.10 * rf.fbm(x / 1.7, y / 1.7, z / 1.7, seed + 9, 2)
    low = kind in ("foot", "nose", "rib")
    # corners are sharp high up and worn round where the waves reach
    worn = (0.03 + 0.12 * np.clip(1.6 - z, 0, 1.4) / 1.4 + (0.10 if kind == "rib" else 0)).astype("float32")
    at = (x, y, z)
    k = {"rib": 0.45, "foot": 0.8, "nose": 0.8}.get(kind, 1.0)
    d, level, gap = rf.broken(d, at, [(BEDS, 0.95, seed + 20), (JOINTS, 1.7, seed + 21), (FLAT, 2.6 if not low else 1.9, seed + 22)],
                              seed + 23, push=0.24 * k, gone=0.13, drop=0.62 * k, worn=worn)
    d, lev2, gap2 = rf.broken(d, at, [(BEDS, 0.27, seed + 30, 0.10, 2.0), (JOINTS, 0.8, seed + 31), (FLAT, 1.3, seed + 32)],
                              seed + 33, push=0.065 * k, gone=0.10, drop=0.17 * k, worn=worn * 0.5, tilt=0.03)
    # the cracks themselves stand open a little, the rock between them is rough
    open_ = 0.07 * np.clip(1 - gap / 0.06, 0, 1) + 0.035 * np.clip(1 - gap2 / 0.04, 0, 1)
    rough = 0.045 * rf.fbm(x / 0.45, y / 0.45, z / 0.45, seed + 40, 3)
    streak = 0.03 * rf.noise((x * BEDS[0] + y * BEDS[1] + z * BEDS[2]) / 0.09, x / 1.6, z / 1.6, seed + 41)
    calm = np.clip(0.35 + z / 2.0, 0.35, 1.0) if low else 1.0
    d = d + (open_ - rough - streak) * calm
    # nothing but the outside: a closed box far behind and below
    d = np.maximum(d, -(y - lo[1] - 0.25))
    d = np.maximum(d, -(z + UNDER[kind]))
    # blades too thin to stand are gone
    d = np.maximum(d, blur(d, 0.30, step) - 0.16)
    v, f = one_rock(*mesh_of(d, lo, step))
    return v, f, seed, kind, (hollow(d, step, 0.30), hollow(d, step, 0.9)), lo


def one_rock(v, f):
    """Only the rock itself: crumbs that hang loose beside it are dropped."""
    lab = np.arange(len(v))
    while True:
        new = lab.copy()
        low = lab[f].min(1)
        for k in range(3):
            np.minimum.at(new, f[:, k], low)
        new = new[new]
        if (new == lab).all():
            break
        lab = new
    keep = lab[f[:, 0]] == np.bincount(lab).argmax()
    f = f[keep]
    used, f = np.unique(f, return_inverse=True)
    return v[used], f.reshape(-1, 3)


def blur(a, metres, step):
    """Mean over about `metres` each way."""
    for k in range(3):
        for _ in range(2):
            n = max(1, int(round(metres / step)))
            b = np.moveaxis(a, k, 0)
            b = np.concatenate([b[:1]] * (n + 1) + [b] + [b[-1:]] * n)
            c = np.cumsum(b, 0, dtype="float64")
            a = np.moveaxis(((c[2 * n + 1:] - c[:-2 * n - 1]) / (2 * n + 1)).astype("float32"), 0, k)
    return a


def hollow(d, step, reach):
    """How much rock is round each point, 0..1: about 0.5 on an even face."""
    return blur(np.clip(0.5 - d / step, 0, 1).astype("float32"), reach / 2, step)


def light(v, n, rocks, lo, step):
    """Occlusion 0..1 at the points of a mesh: low in cracks, under ledges and in gullies."""
    out = np.ones(len(v), "float32")
    for occ, (reach, much) in zip(rocks, ((0.30, 1.5), (0.9, 1.5))):
        q = np.clip(((v + n * reach * 0.5 - lo) / step).round().astype(int), 0, np.array(occ.shape) - 1)
        o = occ[q[:, 0], q[:, 1], q[:, 2]]
        out *= np.clip(1.0 - much * np.clip(o - 0.24, 0, 1), 0.15, 1)
    return out


def skin_y(kind, z):
    return -np.maximum(z, -1.0) / math.tan(math.radians(LEAN[kind]))


def colour(v, n, kind, seed):
    """(earth, wet, green) 0..1 per point of the fine model: the layers over the dry rock."""
    x, y, z = v.T
    depth = y - skin_y(kind, z)                                  # metres it stands out of the hill
    big = rf.fbm(x / 2.1, y / 2.1, z / 1.6, seed + 60, 3)
    # the waves wet some streaks higher than others
    streak = rf.noise((x * BEDS[0] + y * BEDS[1] + z * BEDS[2]) / 0.45, x / 2.5, z / 2.5, seed + 62)
    up = z + 1.9 * big + 0.9 * streak + 0.45 * rf.noise(x / 0.5, y / 0.5, z / 0.5, seed + 61)
    # red-brown earth lies in the gullies and on what faces up, away from the waves
    mid = {"foot": 0.75, "nose": 1.0, "rib": 0.5, "face": 1.0, "spur": 1.1}[kind]
    earth = np.clip((mid - depth) * 1.1 + 0.9 * big, 0, 1) * np.clip(n[:, 2] * 1.6 + 0.35, 0, 1)
    earth = np.maximum(earth, np.clip(n[:, 2] * 2.4 - 1.25 + 0.5 * big, 0, 1) * (0.3 if kind == "spur" else 0.85))
    earth *= np.clip((z - (1.7 if kind in ("foot", "nose", "rib") else 0.6)) / 1.0 + 0.4 * big, 0, 1)
    if kind in ("foot", "nose", "rib"):                         # the waves wash most of it off
        earth *= 0.35
    if kind == "spur":                                          # a rib stands clear of the hill's soil
        earth *= 0.35
    wet = np.zeros(len(v))
    if kind in ("foot", "nose", "rib"):
        line = 1.05 if kind != "rib" else 0.55
        wet = np.clip((line - up) / 0.9 + 0.5, 0, 1)
    seep = np.clip(rf.noise(x / 0.9, y / 0.9, z / 6.0, seed + 71) * 2.6 - 0.95, 0, 1) * np.clip((3.4 - z) / 1.2, 0, 1)
    wet = np.maximum(wet, 0.8 * seep * (kind in ("foot", "nose")))
    green = np.clip(rf.fbm(x / 1.0, y / 1.0, z / 0.8, seed + 80, 2) * 2.2 - 0.7, 0, 1)
    if kind in ("foot", "nose"):
        green = green * np.clip(seep * 2.5, 0, 1) * np.clip((2.4 - z) / 0.8, 0, 1)
    elif kind == "rib":
        green = 0 * green
    else:                                                        # lichen on the old faces high up
        green = green * 0.6 * np.clip((z - 3.0) / 3.0, 0, 1) * (1 - earth)
    return np.c_[earth * (1 - wet), wet, green * (1 - 0.5 * earth)].astype("float32")


def charts(me, least=0.006):
    """A part number per face: big parts that each look one way (the rock's
    small steps do not count), none smaller than `least` of the surface."""
    n = len(me.polygons)
    vi = np.empty(n * 3, "int32")
    me.loops.foreach_get("vertex_index", vi)
    tri = vi.reshape(-1, 3)
    p = verts(me)[tri]
    nv = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]).astype(float)
    area = np.linalg.norm(nv, axis=1) / 2
    e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    face = np.tile(np.arange(n), 3)
    code = e[:, 0].astype("int64") * len(me.vertices) + e[:, 1]
    o = np.argsort(code, kind="stable")
    same = code[o][1:] == code[o][:-1]
    a, b = face[o][:-1][same], face[o][1:][same]
    soft = nv.copy()
    for _ in range(6):
        new = soft.copy()
        np.add.at(new, a, soft[b])
        np.add.at(new, b, soft[a])
        soft = new / 4
    soft /= np.maximum(np.linalg.norm(soft, axis=1), 1e-9)[:, None]
    part = np.argmax(soft @ WAYS.T + 0.12 * (np.arange(len(WAYS)) == 0), 1)
    long = np.linalg.norm(verts(me)[e[o][:-1][same][:, 0]] - verts(me)[e[o][:-1][same][:, 1]], axis=1)
    while True:
        lab = np.arange(n)                                       # connected faces of one part
        link = part[a] == part[b]
        while True:
            new = lab.copy()
            np.minimum.at(new, a[link], lab[b[link]])
            np.minimum.at(new, b[link], lab[a[link]])
            new = new[new]
            if (new == lab).all():
                break
            lab = new
        ids, lab = np.unique(lab, return_inverse=True)
        size = np.bincount(lab, area)
        alone = np.setdiff1d(np.arange(len(ids)), np.r_[lab[a[lab[a] != lab[b]]], lab[b[lab[a] != lab[b]]]])
        size[alone] = 1e9                                        # a loose stone has no neighbour to join
        small = np.flatnonzero(size < least * area.sum())
        part = lab
        if not len(small) or len(ids) == 1:
            return part, a, b
        k = small[np.argmin(size[small])]
        m = (lab[a] == k) != (lab[b] == k)
        other = np.where(lab[a[m]] == k, lab[b[m]], lab[a[m]])
        part[lab == k] = np.argmax(np.bincount(other, long[m]))


def across(n):
    """The two directions of a flat map that looks along -n, the rock upright on it."""
    n = np.asarray(n, float) / max(np.linalg.norm(n), 1e-12)
    if not np.linalg.norm(n) > 0.5:
        n = WAYS[0]
    up = np.array([0.0, 0, 1]) if abs(n[2]) < 0.9 else np.array([0.0, -np.sign(n[2]), 0])
    u = np.cross(up, n)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


def corners(me):
    vi = np.empty(len(me.loops), "int32")
    me.loops.foreach_get("vertex_index", vi)
    return verts(me)[vi].reshape(-1, 3, 3).astype(float)


def tiled(me):
    """The first texture set, for the tiling rock: each face from the side it
    looks to, so that nothing is stretched; 1 = TILE_M."""
    p = corners(me)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-9)[:, None]
    k = np.argmax(n @ WAYS.T + 0.15 * (np.arange(len(WAYS)) == 0), 1)
    uv = np.empty((len(p), 3, 2))
    for i, w in enumerate(WAYS):
        uv[k == i] = np.stack([p[k == i] @ a for a in across(w)], -1) / TILE_M + 0.37 * i
    me.uv_layers[0].data.foreach_set("uv", uv.astype("float32").ravel())


def apart(p, n, part, a, b, cell=0.04):
    """The parts so cut that no face lies over another on the flat map: a face
    that looks away, or falls on one already laid, starts a part of its own."""
    near = [[] for _ in range(len(p))]
    for i, j in zip(a.tolist(), b.tolist()):
        near[i].append(j)
        near[j].append(i)
    g = (np.arange(7) + 0.5) / 7
    s, t = (v[np.add.outer(g, g) < 1] for v in np.meshgrid(g, g))
    s, t = (1 / 3 + (v - 1 / 3) * 0.8 for v in (s, t))
    size = np.linalg.norm(n, axis=1)
    unit = n / np.maximum(size, 1e-12)[:, None]
    out, left, count = np.full(len(p), -1), np.ones(len(p), bool), 0
    todo = [set(np.flatnonzero(part == i).tolist()) for i in np.unique(part)]
    while todo:
        mine = todo.pop()
        f = np.fromiter(mine, int)
        way = n[f].sum(0)
        if np.linalg.norm(way) < 1e-9:
            way = n[f[np.argmax(size[f])]]
        way = way / max(np.linalg.norm(way), 1e-12)
        u, v = across(way)
        faces_it = unit @ way
        first = f[np.argmax(faces_it[f] * size[f])]
        queue, seen, laid = [first], {first}, {}
        while queue:
            now, queue = queue, []
            for i in now:
                q = p[i, 0] + np.outer(s, p[i, 1] - p[i, 0]) + np.outer(t, p[i, 2] - p[i, 0])
                cells = set(zip((q @ u // cell).astype(int).tolist(), (q @ v // cell).astype(int).tolist()))
                if i != first and (faces_it[i] < 0.2 or sum(c in laid for c in cells) > 0.34 * len(cells)):
                    continue
                laid.update(dict.fromkeys(cells))
                out[i] = count
                left[i] = False
                for j in near[i]:
                    if j in mine and j not in seen:
                        seen.add(j)
                        queue.append(j)
        count += 1
        rest = {i for i in mine if left[i]}
        while rest:                                                  # what is left, in connected lots
            lot, queue = set(), [rest.pop()]
            while queue:
                i = queue.pop()
                lot.add(i)
                for j in near[i]:
                    if j in rest:
                        rest.discard(j)
                        queue.append(j)
            todo.append(lot)
    return out


def own_maps_only(me):
    """The last level's plain material reads the first texture set only: the piece's own map goes there."""
    uv = np.empty(len(me.loops) * 2, "float32")
    me.uv_layers[1].data.foreach_get("uv", uv)
    me.uv_layers[0].data.foreach_set("uv", uv)


def unwrap(me):
    """Two texture sets: UVMap1 tiled; UVMap2, the piece's own maps: its parts
    beside each other, each seen straight on, upright and at one scale.
    Returns the metres one width of that map is."""
    while me.uv_layers:
        me.uv_layers.remove(me.uv_layers[0])
    me.uv_layers.new(name="UVMap1")
    me.uv_layers.new(name="UVMap2")
    tiled(me)
    p = corners(me)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    part = apart(p, n, *charts(me))
    uv = np.zeros((len(p), 3, 2))
    at = 0.0
    for i in np.unique(part):
        m = part == i
        q = np.stack([p[m] @ a for a in across(n[m].sum(0))], -1)
        uv[m] = q - q.reshape(-1, 2).min(0) + (at, 0)
        at += np.ptp(q[..., 0]) + 1.0
    me.uv_layers[1].data.foreach_set("uv", uv.astype("float32").ravel())
    me.uv_layers.active_index = 1
    me.uv_layers[1].active_render = True
    ob = bpy.data.objects.new("u", me)
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(rotate=False, scale=True, margin=0.004, shape_method="CONCAVE", margin_method="FRACTION")
    bpy.ops.object.mode_set(mode="OBJECT")
    w = np.empty(len(me.loops) * 2, "float32")
    me.uv_layers[1].data.foreach_get("uv", w)
    w = w.reshape(-1, 3, 2)
    bpy.data.objects.remove(ob)
    big = np.linalg.norm(uv[:, 1] - uv[:, 0], axis=1).sum() / np.linalg.norm(w[:, 1] - w[:, 0], axis=1).sum()
    used = np.abs((w[:, 1, 0] - w[:, 0, 0]) * (w[:, 2, 1] - w[:, 0, 1])
                  - (w[:, 1, 1] - w[:, 0, 1]) * (w[:, 2, 0] - w[:, 0, 0])).sum() / 2
    return float(big), len(np.unique(part)), float(used)


def bake(low, high, size, reach):
    """Normal, occlusion and the colour mask of the fine model on the map of the plain one."""
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    obs = []
    for me in (high, low):
        ob = bpy.data.objects.new(me.name + "_bake", me)
        sc.collection.objects.link(ob)
        obs.append(ob)
    h, lo = obs
    mh = bpy.data.materials.new("mask")
    mh.use_nodes = True
    t = mh.node_tree
    t.nodes.clear()
    at, em, out = (t.nodes.new(k) for k in ("ShaderNodeAttribute", "ShaderNodeEmission", "ShaderNodeOutputMaterial"))
    t.links.new(at.outputs["Color"], em.inputs["Color"])
    t.links.new(em.outputs[0], out.inputs["Surface"])
    high.materials.clear()
    high.materials.append(mh)
    ml = bpy.data.materials.new("target")
    ml.use_nodes = True
    node = ml.node_tree.nodes.new("ShaderNodeTexImage")
    ml.node_tree.nodes.active = node
    low.materials.clear()
    low.materials.append(ml)
    low.polygons.foreach_set("material_index", np.zeros(len(low.polygons), "int32"))
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    h.select_set(True)
    lo.select_set(True)
    bpy.context.view_layer.objects.active = lo
    r = {}
    for kind, what in (("NORMAL", None), ("EMIT", "ao"), ("EMIT", "mask")):
        at.attribute_name = what or "mask"
        im = bpy.data.images.new(kind, size, size, alpha=True, float_buffer=True)
        im.colorspace_settings.name = "Non-Color"
        node.image = im
        sc.cycles.samples = 4
        bpy.ops.object.bake(type=kind, use_selected_to_active=True, cage_extrusion=reach, max_ray_distance=reach * 2.2,
                            margin=12, margin_type="EXTEND", normal_space="TANGENT", use_clear=True)
        a = np.empty(size * size * 4, "float32")
        im.pixels.foreach_get(a)
        r[what or "normal"] = a.reshape(size, size, 4)[::-1].astype("float16")       # row 0 on top
        bpy.data.images.remove(im)
    for o in obs:
        bpy.data.objects.remove(o)
    return r


def verts(me, what="co"):
    a = np.empty(len(me.vertices) * 3, "float32")
    me.vertices.foreach_get(what, a)
    return a.reshape(-1, 3)


def smooth(me, angle):
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    if angle:
        me.set_sharp_from_angle(angle=math.radians(angle))


def importance(v, kind):
    """Few triangles for what goes under the sand or into the hill."""
    z, depth = v[:, 2], v[:, 1] - skin_y(kind, v[:, 2])
    return np.clip(np.where((z < -0.5) | (depth < -0.45), 0.1, 0.8), 0, 1)


def build(name, out, quick=False):
    step = 0.12 if quick else (0.055 if "Foot" in name else 0.075)
    v, f, seed, kind, rocks, lo = solid(name, step)
    # what nobody can see: the back, and all that lies deep in the hill or the sand
    deep = (v[:, 1] < skin_y(kind, v[:, 2]) - 0.85) | (v[:, 2] < -UNDER[kind] + 0.06)
    me = raw(v, f[~deep[f].all(1)], "full")
    c = {"full": len(me.polygons)}
    v, n = verts(me), verts(me, "normal")
    smooth(me, 0)
    rgb = np.ones((len(v), 4), "float32")
    for what, a in (("mask", colour(v, n, kind, seed)), ("ao", light(v, n, rocks, np.array(lo), step)[:, None])):
        rgb[:, :3] = a
        me.color_attributes.new(what, "FLOAT_COLOR", "POINT").data.foreach_set("color", rgb.ravel())
    numbers = SMALL_FACE if kind == "face" and PIECES[name][1] < 10 else LODS[kind]
    coll = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(coll)
    bare = me.copy()
    while bare.color_attributes:
        bare.color_attributes.remove(bare.color_attributes[0])
    low = reduced(bare, numbers[0], f"{name}_LOD0", importance(v, kind))
    smooth(low, 0)
    metres, parts, used = unwrap(low)
    low.name = "low"
    maps = bake(low, me, 512 if quick else MAP, 0.22)
    np.savez_compressed(os.path.join(out, name + ".npz"), **maps)
    near, far = slots()[name]
    prev = low
    for lod, want in enumerate(numbers):
        m = low.copy() if lod == 0 else reduced(prev, want, f"{name}_LOD{lod}")
        m.name = f"{name}_LOD{lod}"
        if lod < len(numbers) - 1:
            tiled(m)
        else:
            own_maps_only(m)
        m.materials.clear()
        MATS.update({name: near, name + "_far": far})
        m.materials.append(material(name + ("_far" if lod == len(numbers) - 1 else "")))
        m.polygons.foreach_set("material_index", np.zeros(len(m.polygons), "int32"))
        smooth(m, 0)
        ob = bpy.data.objects.new(m.name, m)
        coll.objects.link(ob)
        c[f"LOD{lod}"] = len(m.polygons)
        if lod:
            prev = m
    for usage, want, tail in (("Building", 500, ""), ("FireView", 2200, "_FireGeo")):
        m = reduced(bare, want, f"UTM_{name}{tail}")
        ob = collider(m, usage, f"UTM_{name}{tail}", coll)
        c[usage] = len(m.polygons)
    info = {"metres": round(metres, 3), "parts": parts, "used": round(used, 3), "triangles": c,
            "kind": kind, "size": [round(float(q), 2) for q in np.ptp(v, axis=0)],
            "low": [round(float(q), 2) for q in v.min(0)], "high": [round(float(q), 2) for q in v.max(0)]}
    bpy.data.meshes.remove(me)
    return info


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []

    def opt(key):
        return argv[argv.index(key) + 1] if key in argv else None
    out = opt("--out")
    os.makedirs(out, exist_ok=True)
    only = []
    if "--only" in argv:
        for a in argv[argv.index("--only") + 1:]:
            if a.startswith("--"):
                break
            only.append(a)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    for name in PIECES:
        if only and name not in only:
            continue
        doc = build(name, out, "--quick" in argv)
        print(name, json.dumps(doc), flush=True)
        with open(os.path.join(out, name + ".json"), "w") as f:
            json.dump(doc, f, indent=1)
    if opt("--fbx"):
        export(opt("--fbx"))
    if opt("--blend"):
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(opt("--blend")))


if __name__ == "__main__":
    main()
