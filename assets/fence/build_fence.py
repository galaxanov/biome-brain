"""The ranch fence's models (the game has no barbed-wire fence on wooden posts).
Blender 4.5, headless:

    blender -b --python assets/fence/build_fence.py -- [--fbx DIR] [--blend FILE]

DIR is enfusion/models/<wirefence.ASSETS>: Build-EnfusionMap.ps1 has Workbench make the
game's models from the files there. The shapes are in fence_shapes.py; after a change run
write_fence.py too.
"""
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fence_shapes as fs                                        # noqa: E402

# material: name and GUID, as write_fence.py writes it (the import reads the GUID in the name)
MATS = {"wood": "BB_WireFence_Post_01_B1B5FE4CE0000301", "ends": "BB_WireFence_End_01_B1B5FE4CE0000302",
        "wire": "BB_WireFence_Wire_01_B1B5FE4CE0000303", "steel": "BB_WireFence_Steel_01_B1B5FE4CE0000304",
        "c_wood": "wood_EA270CE454C419FD"}                       # the game's own .gamemat


def material(key):
    mat = bpy.data.materials.get(MATS[key]) or bpy.data.materials.new(MATS[key])
    mat["bb_key"] = key
    return mat


def mesh(name, coll, parts):
    """One mesh of `parts` (fence_shapes), a slot per material."""
    v, f, uv, slot, smooth, keys = [], [], [], [], [], []
    for pts, faces, uvs, mat, soft in parts:
        k = len(v)
        v += pts
        if mat not in keys:
            keys.append(mat)
        for q in faces:
            f.append([k + i for i in q])
            slot.append(keys.index(mat))
            smooth.append(soft)
        uv += uvs
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    if uv:
        me.uv_layers.new(name="UVMap1").data.foreach_set("uv", [c for q in uv for c in q])
    for m in keys:
        me.materials.append(material(m))
    me.polygons.foreach_set("material_index", slot)
    me.polygons.foreach_set("use_smooth", smooth)
    weld(me)
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


def weld(me):
    """A round post's seam: both sides take the same normal."""
    soft = {i for p in me.polygons if p.use_smooth for i in p.vertices}
    if not soft:
        return
    at, normal = {}, [None] * len(me.loops)
    for p in me.polygons:
        if p.use_smooth:
            for i in p.vertices:
                key = tuple(round(c, 5) for c in me.vertices[i].co)
                at[key] = at.get(key, p.normal * 0) + p.normal * p.area
    for p in me.polygons:
        for li in p.loop_indices:
            key = tuple(round(c, 5) for c in me.vertices[me.loops[li].vertex_index].co)
            normal[li] = at[key].normalized() if p.use_smooth else p.normal
    me.normals_split_custom_set(normal)


def scene(fs=fs, names=fs.wf.NAMES, hit_material=lambda hit: "c_wood"):
    """A collection per model: its levels and its bodies."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name in names:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
        for lod in range(fs.LODS):
            mesh(f"{name}_LOD{lod}", coll, fs.parts(name, lod))
        for hit, pts, faces, usage in fs.colliders(name):
            ob = mesh(hit, coll, [(pts, faces, [(0.0, 0.0)] * sum(map(len, faces)), hit_material(hit), False)])
            ob["usage"] = usage
            ob.display_type = "WIRE"
        print(f"  {name}: {[fs.triangles(name, k) for k in range(fs.LODS)]} triangles, size {fs.size(name)}")


def export(folder):
    """FBX per model with the arguments of Enfusion Blender Tools 1.x."""
    os.makedirs(folder, exist_ok=True)
    for coll in bpy.context.scene.collection.children:
        bpy.ops.export_scene.fbx(
            filepath=os.path.join(folder, coll.name + ".fbx"), collection=coll.name, global_scale=1.0,
            check_existing=False, use_selection=False, object_types={"MESH", "OTHER", "EMPTY", "ARMATURE"},
            use_custom_props=True, add_leaf_bones=False, bake_anim=False)


def save():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    for flag, do in (("--fbx", export),
                     ("--blend", lambda p: bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(p)))):
        if flag in args:
            do(args[args.index(flag) + 1])


if __name__ == "__main__":
    scene()
    save()
