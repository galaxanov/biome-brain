"""The plank footbridge over Bixby Creek and the plank step before the cabin's door
(the game has neither). Blender 4.5, headless:

    blender -b --python assets/bixby/build_footbridge.py -- [--fbx DIR] [--blend FILE]

The FBX files belong in enfusion/models (the folder of the model in the addon):
Build-EnfusionMap.ps1 has Workbench make the game's models from them. The shapes are in
timber.py; after a change run write_cave.py too. docs/bixby-cave.md.
"""
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_cave as bc                                          # noqa: E402
import timber                                                    # noqa: E402

bc.MATS.update(wood=("BB_Footbridge_Wood_01", "B1B5B7A1C0DE0035"), dark=("BB_Footbridge_DarkWood_01", "B1B5B7A1C0DE0036"),
               c_wood=("wood", "EA270CE454C419FD"))
TILE, ROWS = 1.8, 8                       # the stock plank texture: 8 boards in 1.8 m, the grain along U
FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def face_uv(half, face, n):
    """Every timber shows one board of the texture, never the dark line between two."""
    s = [[(1 if i & bit else -1) * h for bit, h in zip((4, 2, 1), half)] for i in face]
    flat = [m for m in range(3) if len({q[m] for q in s}) > 1]
    flat.sort(key=lambda m: -half[m])
    u, v = flat
    row = (n * 5 + FACES.index(face)) % ROWS
    share = min(half[v] * 2 / (TILE / ROWS), 1) * 0.88
    return [(q[u] / TILE + n * 0.377, (row + 0.5 + q[v] / half[v] * share / 2) / ROWS) for q in s]


def add(name, coll, verts, faces, uvs, mats, slot):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.uv_layers.new(name="UVMap1").data.foreach_set("uv", [c for q in uvs for c in q])
    for m in mats:
        me.materials.append(bc.material(m))
    me.polygons.foreach_set("material_index", slot)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def boxes(parts, name, coll, only=None, under=True):
    v, f, uv, slot = [], [], [], []
    for n, t in enumerate(parts):
        k = len(v)
        v += timber.corners(t)
        for q in FACES:
            if q == (0, 2, 6, 4) and not under:
                continue                  # nobody sees the undersides from afar
            f.append([k + i for i in q])
            if t[4] == "slab":            # far away: the texture's own boards lie across
                uv += [(v[k + i][0] / TILE, v[k + i][1] / TILE) for i in q]
            else:
                uv += face_uv(t[1], q, n)
            slot.append(int(t[4] == "dark" and not only))
    return add(name, coll, v, f, uv, [only] if only else ["wood", "dark"], slot)


def solid(name, coll, line, extra):
    """One unbroken body under the walked line, and the boxes a body bumps into."""
    v, f = [], []
    for y, z in line:
        v += [(x, y, z - d) for d in (0, 0.3) for x in (-timber.HALF, timber.HALF)]
    for k in range(0, len(v) - 4, 4):                             # y falls from one station to the next
        f += [(k, k + 4, k + 5, k + 1), (k + 2, k + 3, k + 7, k + 6), (k, k + 2, k + 6, k + 4), (k + 1, k + 5, k + 7, k + 3)]
    n = len(v) - 4
    f += [(0, 1, 3, 2), (n, n + 2, n + 3, n + 1)]
    for t in extra:
        k = len(v)
        v += timber.corners(t)
        f += [tuple(k + i for i in q) for q in FACES]
    return add(name, coll, v, f, [(0, 0)] * (4 * len(f)), ["c_wood"], [0] * len(f))


def model(name, parts, body, lods=4):
    coll = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(coll)
    for lod in range(lods):
        ob = boxes(parts(lod), f"{name}_LOD{lod}", coll, under=lod < 1)
        print(f"  {ob.name}: {2 * len(ob.data.polygons)} triangles")
    hit = boxes(parts(min(2, lods - 1)), f"UTM_{name}_FireGeo", coll, "c_wood")
    for ob, usage in ((body(coll), "Building"), (hit, "FireView")):
        ob["usage"] = usage
        ob.display_type = "WIRE"
    print(f"  {name}: size {timber.size(parts(0))}")


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    b, s = timber.BRIDGE, timber.STEP
    model(b, timber.bridge, lambda c: solid(f"UTM_{b}", c, timber.walk(), timber.posts() + timber.rails(2)))
    model(s, timber.step, lambda c: boxes(timber.STEP_SOLID, f"UTM_{s}", c, "c_wood"), 2)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    scene()
    for flag, do in (("--fbx", bc.export),
                     ("--blend", lambda p: bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(p)))):
        if flag in args:
            do(args[args.index(flag) + 1])
