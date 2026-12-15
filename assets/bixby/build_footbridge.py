"""A plank footbridge without rails and a few wooden steps with a handrail, for
the creek by the cabin (the game has neither). Blender 4.5, headless:

    blender -b --python assets/bixby/build_footbridge.py -- [--fbx DIR] [--blend FILE]

Metres, +Y across the creek, the pivot on the planks in the middle of the span;
the steps climb the far (-Y) bank. docs/bixby-cave.md.
"""
import math
import os
import random
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_cave as bc                                          # noqa: E402

NAME = "BB_Footbridge_01"
HALF, WIDE = 5.4, 1.1                     # half the span, the walkway's width
STEPS, RISE, RUN = 7, 0.22, 0.29
bc.MATS.update(wood=("BB_Footbridge_Wood_01", "B1B5B7A1C0DE0035"), c_wood=("wood", "EA270CE454C419FD"))


def boxes(lod):
    """(centre, half sizes, turn about x) of every timber."""
    rng = random.Random(7)
    out = []
    n = (5, 5, 1, 1)[lod]
    w = WIDE / n
    for i in range(n):                                           # planks, laid along the span
        x = -WIDE / 2 + w * (i + 0.5)
        cut = rng.uniform(-1.2, 1.2)
        for a, b in ((-HALF, cut), (cut, HALF)) if lod < 2 else ((-HALF, HALF),):
            z = -0.03 + (rng.uniform(-0.008, 0.008) if lod < 2 else 0)
            out.append(((x, (a + b) / 2, z), (w / 2 - (0.008 if lod < 2 else 0), (b - a) / 2 - 0.004, 0.03), 0))
    for x in (-0.36, 0.36):                                      # stringers
        out.append(((x, 0, -0.17), (0.09, HALF - 0.05, 0.11), 0))
    if lod < 3:
        for y in (-1.9, 1.8):                                    # two trestles in the creek
            out.append(((0, y, -0.36), (0.72, 0.09, 0.08), 0))
            for x in (-0.55, 0.55):
                out.append(((x, y, -1.4), (0.08, 0.08, 1.0), 0))
        for y in (-HALF + 0.15, HALF - 0.15):                    # sills in the banks
            out.append(((0, y, -0.55), (0.8, 0.15, 0.3), 0))
    for x in (-0.82, 0.82):                                      # gate posts on the near bank
        out.append(((x, HALF + 0.15, 0.45), (0.085, 0.085, 1.25), 0))
    run, rise = STEPS * RUN, STEPS * RISE
    tilt = math.atan2(rise, -run)
    for k in range(STEPS):
        out.append(((0, -HALF - RUN * (k + 0.5), RISE * (k + 1) - 0.03), (0.52, RUN / 2 + 0.02, 0.03), 0))
    for x in (-0.5, 0.5):
        out.append(((x, -HALF - run / 2, rise / 2 - 0.1), (0.035, math.hypot(run, rise) / 2 + 0.1, 0.13), tilt))
    if lod < 3:
        for k in (0.2, 3.5, 6.8):                                # handrail, on the creek's downstream side
            out.append(((0.58, -HALF - RUN * k, RISE * k + 0.4), (0.045, 0.045, 0.75), 0))
        out.append(((0.58, -HALF - run / 2, rise / 2 + 1.08), (0.04, math.hypot(run, rise) / 2 + 0.15, 0.045), tilt))
    return out


def mesh(parts, name, coll, mat):
    v, f, uv = [], [], []
    for (cx, cy, cz), (a, b, c), t in parts:
        co, si = math.cos(t), math.sin(t)
        if co < 0:
            co, si = -co, -si
        k = len(v)
        for x, y, z in ((i, j, m) for i in (-a, a) for j in (-b, b) for m in (-c, c)):
            v.append((cx + x, cy + y * co - z * si, cz + y * si + z * co))
        long = b if b >= max(a, c) else (c if c >= a else a)
        for q in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            f.append([k + i for i in q])
            # the grain (U) runs along the timber
            size = (a, b, c)
            for i in q:
                s = [(1 if i & 4 else -1) * a, (1 if i & 2 else -1) * b, (1 if i & 1 else -1) * c]
                main = size.index(long)
                side = [s[m] for m in range(3) if m != main]
                uv.append((s[main] * 0.5 + k * 0.071, (side[0] + side[1]) * 0.8 + k * 0.137))
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.uv_layers.new(name="UVMap1").data.foreach_set("uv", [c for p in uv for c in p])
    me.materials.append(bc.material(mat))
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.data.collections.new(NAME)
    bpy.context.scene.collection.children.link(coll)
    for lod in range(4):
        ob = mesh(boxes(lod), f"{NAME}_LOD{lod}", coll, "wood")
        print(f"  {ob.name}: {2 * len(ob.data.polygons)} triangles")
    # walked on: one slab, and a ramp over the steps (no edge to trip on)
    run, rise = STEPS * RUN, STEPS * RISE
    tilt = math.atan2(rise, run)
    n = (0, math.sin(tilt), math.cos(tilt))
    ramp = ((0, -HALF - run / 2 - 0.09 * n[1], rise / 2 + RISE / 2 - 0.09 * n[2]),
            (0.52, math.hypot(run, rise) / 2, 0.09), math.pi - tilt)
    solid = [((0, 0, -0.14), (WIDE / 2, HALF, 0.14), 0), ramp] + [b for b in boxes(2) if b[1][2] > 0.5]
    for usage, tail in (("Building", ""), ("FireView", "_FireGeo")):
        ob = mesh(solid if not tail else boxes(2), f"UTM_{NAME}{tail}", coll, "c_wood")
        ob["usage"] = usage
        ob.display_type = "WIRE"


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    scene()
    for flag, do in (("--fbx", bc.export),
                     ("--blend", lambda p: bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(p)))):
        if flag in args:
            do(args[args.index(flag) + 1])
