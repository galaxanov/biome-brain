"""Shared pieces of the plant generator: meshes made of numbers, then Blender
objects and .fbx files. Axes as in Blender: +Z up, +Y forward, metres.

Run inside Blender 4.5 (its own Python); nothing is downloaded.
"""
import math
import os

import bpy
import numpy as np

TAU = math.tau


def unit(v):
    v = np.asarray(v, float)
    return v / max(float(np.linalg.norm(v)), 1e-9)


class Mesh:
    """Vertices with a normal and a wind weight (0..1, root to tip) each; faces
    with a material key and a UV per corner."""

    def __init__(self):
        self.v, self.n, self.w, self.f, self.uv, self.m = [], [], [], [], [], []

    def add(self, pts, normals, faces, uvs, mat, wind):
        """uvs: one per point. wind: one (trunk, branch, leaf) or number per point, or one number for all."""
        o = len(self.v)
        self.v += [tuple(map(float, p)) for p in pts]
        self.n += [tuple(map(float, n)) for n in normals]
        if np.ndim(wind) == 0:
            wind = [wind] * len(pts)
        assert len(wind) == len(pts), (len(wind), len(pts))
        self.w += list(wind)
        for f in faces:
            self.f.append(tuple(o + i for i in f))
            self.uv.append([uvs[i] for i in f])
            self.m.append(mat)

    def tris(self):
        return sum(len(f) - 2 for f in self.f)


def stitch(a, b, na, nb):
    """Triangles between two rings of na+1 and nb+1 points (the last point closes
    the ring with its own UV) that start at index a and b."""
    out, i, j = [], 0, 0
    while i < na or j < nb:
        if j >= nb or (i < na and (i + 1) / na <= (j + 1) / nb + 1e-9):
            out.append((a + i, a + i + 1, b + j))
            i += 1
        else:
            out.append((a + i, b + j + 1, b + j))
            j += 1
    return out


def frames(path):
    """A right and an up vector for each point of a path, without twist."""
    p = np.asarray(path, float)
    t = np.gradient(p, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None] + 1e-12
    r = unit(np.cross(t[0], (0, 1, 0) if abs(t[0][1]) < .9 else (1, 0, 0)))
    out = []
    for ti in t:
        r = unit(r - ti * np.dot(r, ti))
        out.append((r, np.cross(ti, r)))
    return t, out


def tube(mesh, path, radius, sides, mat, wind, tile=(1.0, 1.0), shape=None, around=None, cap=False):
    """A tube along `path`. radius, sides and wind: one per point. shape(i, angle)
    multiplies the radius. tile: metres of texture around and along. around: how
    many times the texture goes round (default: from the first radius)."""
    p = np.asarray(path, float)
    _t, fr = frames(p)
    k = around or max(1, round(TAU * radius[0] / tile[0]))
    pts, nor, uvs, w, start, faces, v = [], [], [], [], [], [], 0.0
    for i, (c, (r, u)) in enumerate(zip(p, fr)):
        if i:
            v += float(np.linalg.norm(p[i] - p[i - 1])) / tile[1]
        start.append(len(pts))
        for s in range(sides[i] + 1):
            a = TAU * (s % sides[i]) / sides[i]
            q = radius[i] * (shape(i, a) if shape else 1.0)
            d = r * math.cos(a) + u * math.sin(a)
            pts.append(c + d * q)
            e = 0.01
            slope = 0.0
            if shape:                        # the flutes' own shading
                slope = (shape(i, a + e) - shape(i, a - e)) / (2 * e) / max(shape(i, a), .1)
            nor.append(unit(d - (u * math.cos(a) - r * math.sin(a)) * slope))
            uvs.append((k * s / sides[i], v))
            w.append(wind[i])
        if i:
            faces += stitch(start[i - 1], start[i], sides[i - 1], sides[i])
    if cap:
        pts.append(p[-1])
        nor.append(_t[-1])
        uvs.append((.5 * k / sides[-1], v))
        w.append(wind[-1])
        faces += [(start[-1] + s, start[-1] + s + 1, len(pts) - 1) for s in range(sides[-1])]
    mesh.add(pts, nor, faces, uvs, mat, w)


def card(mesh, root, axis, side, length, width, cell, mat, wind, normal, segs=2, fold=.26, droop=0.0, half=False):
    """A leaf card: a strip along `axis`, folded down along its middle rib by
    `fold` (radians) and bent down by `droop` (radians at the tip).
    cell: (u0, v0, u1, v1), the stem at u0, or an outline from pack.py, which cuts
    the card to its leaves. normal(point) gives the shading."""
    axis, side = unit(axis), unit(side)
    up = unit(np.cross(axis, side))
    if up[2] < 0:
        up = -up
    if isinstance(cell, dict):
        u0, v0, u1, v1 = cell["uv"]
        t, down, over = cell["t"], cell["down"], cell["up"]
    else:
        (u0, v0, u1, v1), t, down, over = cell, [i / segs for i in range(segs + 1)], [.5] * (segs + 1), [.5] * (segs + 1)
    mid = cell.get("axis", .5) if isinstance(cell, dict) else .5                          # the stem's height in the cell
    if isinstance(cell, dict) and segs == 1:  # one piece: straight edges round the whole outline
        def cover(e):
            m = max(e[0], (e[1] - e[2] * t[1]) / (1 - t[1]) if t[1] < 1 else 0)
            return [m, e[2]] if m < top else [top, max(e[2], (e[1] - top * (1 - t[1])) / t[1])]
        top = mid
        down = cover(down)
        top = 1 - mid
        t, over = [0.0, 1.0], cover(over)
    pts, uvs, faces, w = [], [], [], []
    cols = (-1, 1) if half else (-1, 0, 1)
    c, was = np.asarray(root, float), 0.0
    for i, q0 in enumerate(t):
        if i:
            a = droop * (was + q0) / 2
            d = unit(axis * math.cos(a) + np.array((0, 0, -1.0)) * math.sin(a))
            c = c + d * length * (q0 - was)
            was = q0
        for q in cols:
            e = {-1: -down[i], 0: 0.0, 1: over[i]}[q]
            pts.append(c + side * e * width * math.cos(fold) - up * abs(e) * width * math.sin(fold))
            uvs.append((u0 + (u1 - u0) * q0, v0 + (v1 - v0) * (mid + e)))
            w.append(wind(q0) if callable(wind) else wind)
    k = len(cols)
    for i in range(len(t) - 1):
        for q in range(k - 1):
            a = i * k + q
            faces += [(a, a + k, a + k + 1), (a, a + k + 1, a + 1)]
    nor = [unit(normal(p)) for p in pts]
    a, b, c0 = (np.array(pts[i]) for i in faces[0])
    if np.dot(np.cross(b - a, c0 - a), np.sum(nor, axis=0)) < 0:     # the front is the lit side
        faces = [f[::-1] for f in faces]
    mesh.add(pts, nor, faces, uvs, mat, w)


def frond(mesh, path, side, width, cell, mat, wind, normal, fold=.3):
    """A long leaf that follows `path`, folded in a shallow V along its stalk and cut
    to the leaf's own width."""
    p = np.asarray(path, float)
    n = len(p) - 1
    run = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    run = run / run[-1]
    half, (u0, v0, u1, v1) = np.array(cell["half"]), cell["uv"]
    x = (np.arange(len(half)) + .5) / len(half)
    t, _ = frames(p)
    pts, uvs, w = [], [], []
    for i in range(n + 1):
        near = (x >= run[max(i - 1, 0)]) & (x <= run[min(i + 1, n)])
        e = float(np.mean(np.sort(half[near])[-max(1, near.sum() // 2):])) if 0 < i < n else .30 if n == 1 else (.10 if i == 0 else .06)
        s = unit(side - t[i] * np.dot(side, t[i]))
        up = np.cross(s, t[i])
        up = up if up[2] >= 0 or abs(up[2]) < .05 else -up
        for q in (-1, 0, 1):
            pts.append(p[i] + s * q * e * width * math.cos(fold) + up * abs(q) * e * width * math.sin(fold))
            uvs.append((u0 + (u1 - u0) * run[i], v0 + (v1 - v0) * (.5 + q * e)))
            w.append(wind(run[i]))
    nor = [unit(normal(q)) for q in pts]
    faces = []
    for i in range(n):
        for q in (0, 1):
            a = i * 3 + q
            faces += [(a, a + 3, a + 4), (a, a + 4, a + 1)]
    a, b, c = (np.array(pts[i]) for i in faces[len(faces) // 2])
    if np.dot(np.cross(b - a, c - a), nor[len(nor) // 2]) < 0:
        faces = [f[::-1] for f in faces]
    mesh.add(pts, nor, faces, uvs, mat, w)


# --- Blender --------------------------------------------------------------- #
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"


def collection(name):
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def material(name):
    return bpy.data.materials.get(name) or bpy.data.materials.new(name)


def to_object(mesh, name, coll, mats, colours=None, usage=None):
    """mats: {key: material name with its GUID at the end}. colours(w, material key)
    gives the RGBA of a wind weight; None writes no vertex colours."""
    me = bpy.data.meshes.new(name)
    me.from_pydata(mesh.v, [], mesh.f)
    keys = list(dict.fromkeys(mesh.m))
    for k in keys:
        me.materials.append(material(mats[k]))
    me.polygons.foreach_set("material_index", [keys.index(m) for m in mesh.m])
    if usage is None:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.uv_layers.new(name="UVMap").data.foreach_set("uv", [c for f in mesh.uv for q in f for c in q])
        if colours:
            at = me.color_attributes.new(name="Color", type="FLOAT_COLOR", domain="CORNER")
            at.data.foreach_set("color", [min(1.0, float(c)) for f, k in zip(mesh.f, mesh.m) for i in f for c in colours(mesh.w[i], k)])
        me.normals_split_custom_set_from_vertices(mesh.n)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    if usage:
        ob["usage"] = usage
        ob.display_type = "WIRE"
    return ob


def export(coll, path):
    """As Enfusion Blender Tools does it, with the vertex colours as plain
    numbers: Blender's default would bend them along the sRGB curve."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    has = any(o.type == "MESH" and o.data.color_attributes for o in coll.objects)
    bpy.ops.export_scene.fbx(
        filepath=path, collection=coll.name, global_scale=1.0, check_existing=False, use_selection=False,
        object_types={"MESH", "OTHER", "EMPTY", "ARMATURE"}, use_custom_props=True, add_leaf_bones=False,
        bake_anim=False, colors_type="LINEAR" if has else "NONE")
    print(f"  {os.path.basename(path)}: {os.path.getsize(path) / 1e3:.0f} kB")
