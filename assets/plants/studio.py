"""Pictures of our own plants, by Blender: the far level's photographs (bake) and
renders for ourselves (look). A render is not the game."""
import math
import os

import bpy
import numpy as np


def nodes(name):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    return mat, mat.node_tree


def image(path, data=False):
    im = bpy.data.images.load(path, check_existing=True)
    im.colorspace_settings.name = "Non-Color" if data else "sRGB"
    im.alpha_mode = "CHANNEL_PACKED"
    return im


def picture(nt, path, data=False):
    n = nt.nodes.new("ShaderNodeTexImage")
    n.image = image(path, data)
    return n


def multiply(nt, a, rgb):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type, m.blend_type = "RGBA", "MULTIPLY"
    m.inputs[0].default_value = 1
    nt.links.new(a, m.inputs[6])
    m.inputs[7].default_value = (*rgb, 1)
    return m.outputs[2]


def cut(nt, shader, alpha):
    """Holes where the leaf is not, cut as the game cuts them (at a half)."""
    th = nt.nodes.new("ShaderNodeMath")
    th.operation = "GREATER_THAN"
    th.inputs[1].default_value = .45
    nt.links.new(alpha, th.inputs[0])
    mix, hole, out = (nt.nodes.new(k) for k in ("ShaderNodeMixShader", "ShaderNodeBsdfTransparent", "ShaderNodeOutputMaterial"))
    nt.links.new(th.outputs[0], mix.inputs[0])
    nt.links.new(hole.outputs[0], mix.inputs[1])
    nt.links.new(shader, mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs[0])


def dress(t, work, leafy="leaf"):
    """The plant's materials for our renders, close to what the .emat files say."""
    mats = t["mats"]
    if "bark" in mats:
        _m, nt = nodes(mats["bark"])
        p, o = nt.nodes.new("ShaderNodeBsdfPrincipled"), nt.nodes.new("ShaderNodeOutputMaterial")
        tex = picture(nt, os.path.join(work, t["bark"] + ".png"))
        nt.links.new(multiply(nt, tex.outputs[0], t["tint"]), p.inputs["Base Color"])
        bump, bw = nt.nodes.new("ShaderNodeBump"), nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(tex.outputs[0], bw.inputs[0])
        nt.links.new(bw.outputs[0], bump.inputs["Height"])
        bump.inputs["Distance"].default_value = .05
        nt.links.new(bump.outputs[0], p.inputs["Normal"])
        p.inputs["Roughness"].default_value = .9
        nt.links.new(p.outputs[0], o.inputs[0])
    for key, sheet in (("leaf", t["sheet"]), ("far", t.get("atlas"))):
        f = os.path.join(work, f"{sheet}_look.png")
        if key not in mats or not sheet or not os.path.exists(f):
            continue
        _m, nt = nodes(mats[key])
        tex = picture(nt, f)
        p, tr, mix = (nt.nodes.new(k) for k in ("ShaderNodeBsdfPrincipled", "ShaderNodeBsdfTranslucent", "ShaderNodeMixShader"))
        nt.links.new(tex.outputs[0], p.inputs["Base Color"])
        nt.links.new(multiply(nt, tex.outputs[0], (1.4, 1.5, .8)), tr.inputs[0])
        p.inputs["Roughness"].default_value = .65
        p.inputs["Specular IOR Level"].default_value = .25
        mix.inputs[0].default_value = .35
        nt.links.new(p.outputs[0], mix.inputs[1])
        nt.links.new(tr.outputs[0], mix.inputs[2])
        cut(nt, mix.outputs[0], tex.outputs[1])


def flat(t, work, what):
    """Materials that show one kind of data without light, for the far level."""
    for key in ("bark", "leaf"):
        if key not in t["mats"]:
            continue
        _m, nt = nodes(t["mats"][key])
        em = nt.nodes.new("ShaderNodeEmission")
        tex = picture(nt, os.path.join(work, t["sheet"] + "_look.png")) if key == "leaf" else None
        if what == "col":
            if tex:
                nt.links.new(tex.outputs[0], em.inputs[0])
            else:                             # our own bark noise, no game texture in our pictures
                no, ramp, co, mp = (nt.nodes.new(k) for k in ("ShaderNodeTexNoise", "ShaderNodeMapRange", "ShaderNodeTexCoord", "ShaderNodeMapping"))
                mp.inputs["Scale"].default_value = (3, 3, .4)
                nt.links.new(co.outputs["Object"], mp.inputs[0])
                nt.links.new(mp.outputs[0], no.inputs[0])
                ramp.inputs[3].default_value, ramp.inputs[4].default_value = .5, 1.5
                nt.links.new(no.outputs[0], ramp.inputs[0])
                em.inputs[0].default_value = (*t["flat"], 1)
                nt.links.new(ramp.outputs[0], em.inputs[1])
        elif what == "nrm":
            geo, vt, half = (nt.nodes.new(k) for k in ("ShaderNodeNewGeometry", "ShaderNodeVectorTransform", "ShaderNodeVectorMath"))
            vt.vector_type, vt.convert_from, vt.convert_to = "NORMAL", "WORLD", "CAMERA"
            half.operation = "MULTIPLY_ADD"
            half.inputs[1].default_value, half.inputs[2].default_value = (.5, .5, -.5), (.5, .5, .5)
            at = nt.nodes.new("ShaderNodeVertexColor")
            at.layer_name = "own_normal"     # not the geometry's: a leaf seen from behind would turn it
            un = nt.nodes.new("ShaderNodeVectorMath")
            un.operation = "MULTIPLY_ADD"
            un.inputs[1].default_value, un.inputs[2].default_value = (2, 2, 2), (-1, -1, -1)
            nt.links.new(at.outputs[0], un.inputs[0])
            nt.links.new(un.outputs[0], vt.inputs[0])
            nt.links.new(vt.outputs[0], half.inputs[0])
            nt.links.new(half.outputs[0], em.inputs[0])
        else:
            em.inputs[0].default_value = (.06 if key == "leaf" else 1, 0, 0, 1)
        if tex:
            cut(nt, em.outputs[0], tex.outputs[1])
        else:
            nt.links.new(em.outputs[0], nt.nodes.new("ShaderNodeOutputMaterial").inputs[0])


def settings(size, samples, bounces, transparent):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device, sc.cycles.samples, sc.cycles.use_denoising = "CPU", samples, False
    sc.cycles.max_bounces, sc.cycles.transparent_max_bounces = bounces, 64
    sc.cycles.pixel_filter_type, sc.cycles.filter_width = "BOX", 1.0
    sc.render.film_transparent = transparent
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    return sc


def camera(sc, at, to, ortho=None, lens=35):
    from mathutils import Vector
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    cam.location = at
    d = Vector(to) - Vector(at)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_end = 2000
    if ortho:
        cam.data.type, cam.data.ortho_scale = "ORTHO", ortho
    else:
        cam.data.lens = lens
    sc.camera = cam
    return cam


def grab(sc, path):
    sc.view_settings.view_transform = "Raw"
    im = sc.render.image_settings
    im.file_format, im.color_depth, im.color_mode = "OPEN_EXR", "32", "RGBA"
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    a = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(a)
    w, h = img.size
    bpy.data.images.remove(img)
    os.remove(path)
    return a.reshape(h, w, 4)[::-1]


def bake(made, work, cells, up=2):
    """The atlas of the far level: three sides and the top of each tree."""
    by = {}
    for m in made:
        if m[0].get("far"):
            by.setdefault(m[0]["atlas"], []).append(m)
    for atlas, group in by.items():
        cell = cells[atlas]
        sheets = {k: np.zeros((2048, 2048, 4), np.float32) for k in ("col", "nrm", "val")}
        for t, _c, obs in group:
            for o in bpy.data.objects:
                o.hide_render = o is not obs[0]
            me = obs[0].data
            if "own_normal" not in me.color_attributes:
                nn = np.empty(len(me.loops) * 3, np.float32)
                me.corner_normals.foreach_get("vector", nn)
                at = me.color_attributes.new(name="own_normal", type="FLOAT_COLOR", domain="CORNER")
                at.data.foreach_set("color", np.hstack([nn.reshape(-1, 3) * .5 + .5, np.ones((len(nn) // 3, 1))]).astype(np.float32).ravel())
            h = t["far_h"]
            for what, sheet in sheets.items():
                flat(t, work, what)
                for k in range(3):
                    a = math.pi * k / 3
                    sc = settings((cell[0] * up, cell[1] * up), 24, 0, True)
                    n = (math.sin(a), -math.cos(a))
                    mid = h / 2 - .3
                    camera(sc, (n[0] * 100, n[1] * 100, mid), (0, 0, mid), ortho=h)
                    px = grab(sc, os.path.join(work, "bake.exr"))
                    px = px.reshape(cell[1], up, cell[0], up, 4).mean((1, 3))
                    x, y = t["far"][k]
                    sheet[y:y + cell[1], x:x + cell[0]] = px
                x, y, c = t["top"]
                sc = settings((c * up, c * up), 24, 0, True)
                cam = camera(sc, (0, 0, 200), (0, 0, 0), ortho=2 * t["half"])
                cam.rotation_euler = (0, 0, 0)
                px = grab(sc, os.path.join(work, "bake.exr")).reshape(c, up, c, up, 4).mean((1, 3))
                sheet[y:y + c, x:x + c] = px
        for k, s in sheets.items():
            np.save(os.path.join(work, f"{atlas}_{k}.npy"), s.astype(np.float16))
        print("  baked", atlas)


def daylight(sc, ground=True, sun=3.2, elevation=48, sky=.75):
    w = bpy.data.worlds.new("sky")
    sc.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (.50, .66, .90, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = sky
    s = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    s.data.energy, s.data.angle = sun, .01
    s.rotation_euler = (math.radians(90 - elevation), 0, math.radians(35))
    sc.collection.objects.link(s)
    if ground:
        bpy.ops.mesh.primitive_plane_add(size=600)
        g = bpy.context.object
        mat, nt = nodes("ground")
        p, o = nt.nodes.new("ShaderNodeBsdfDiffuse"), nt.nodes.new("ShaderNodeOutputMaterial")
        p.inputs[0].default_value = (.06, .045, .03, 1)
        nt.links.new(p.outputs[0], o.inputs[0])
        g.data.materials.append(mat)


def man(x, y):
    bpy.ops.mesh.primitive_cylinder_add(radius=.22, depth=1.8, location=(x, y, .9))
    mat, nt = nodes("man")
    p, o = nt.nodes.new("ShaderNodeBsdfDiffuse"), nt.nodes.new("ShaderNodeOutputMaterial")
    p.inputs[0].default_value = (.5, .12, .05, 1)
    nt.links.new(p.outputs[0], o.inputs[0])
    bpy.context.object.data.materials.append(mat)


def snap(sc, at, to, path, size, lens=35, samples=48):
    sc = settings(size, samples, 4, False)
    sc.cycles.use_denoising = False
    camera(sc, at, to, lens=lens)
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.exposure = .9
    im = sc.render.image_settings
    im.file_format, im.color_mode = "PNG", "RGB"
    im.color_depth = "8"
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


def look(made, work):
    """One picture of all, then per plant: its levels side by side, its foot, and the
    view from under it (ground cover: from standing height)."""
    sc = bpy.context.scene
    daylight(sc)
    small = made[0][0]["h"] < 3
    x = 0.0
    for t, _c, obs in made:
        dress(t, work)
        step = t["half"] * 2 * (1.2 if small else 1) + (.2 if small else 1.5)
        for k, o in enumerate(obs):
            o.location = (x + step / 2, 0, 0)
            o.hide_render = k > 0
        x += step
    for o in bpy.data.objects:
        if o.name.startswith("UTM_"):
            o.hide_render = True
    man(x + .5 if small else x / 2, 0 if small else -4)
    hi = max(t["h"] for t, _c, _o in made)
    if small:
        snap(sc, (x / 2, -x * 1.1, 1.7), (x / 2 + .3, 0, .4), os.path.join(work, "look_ground.png"), (1500, 800), lens=34)
    else:
        snap(sc, (x / 2, -hi * 1.15 - x * .3, hi * .40), (x / 2, 0, hi * .49), os.path.join(work, f"look_{made[0][0]['sheet']}_all.png"),
             (1200, 1300) if hi > 30 else (1700, 900), lens=38 if hi > 30 else 44)
    bpy.data.objects["Cylinder"].hide_render = True
    for t, _c, obs in made:
        for o in bpy.data.objects:
            if o.type == "MESH" and o.name.startswith("BB_"):
                o.hide_render = o not in obs
        n = len(obs)
        if t.get("far") and not os.path.exists(os.path.join(work, f"{t['atlas']}_look.png")):
            n -= 1
            obs[-1].hide_render = True
        w = t["half"] * 2 + min(1, t["h"] * .2)
        for k, o in enumerate(obs):
            o.location = (k * w, 0, 0)
        mid, total, h = w * (n - 1) / 2, w * n, t["h"]
        dist = max(h * 1.5, total * 1.02) * 1.2
        snap(sc, (mid, -dist, h * (1.8 if small else .45)), (mid, 0, h * .49), os.path.join(work, f"look_{t['name']}_levels.png"), (1500, 1100 if h > 25 else 600), lens=42)
        for k, o in enumerate(obs):
            o.hide_render = k > 0
            o.location = (0, 0, 0)
        if small:
            snap(sc, (h * 2.0, -h * 2.6, h * 2.2), (0, 0, h * .35), os.path.join(work, f"look_{t['name']}_foot.png"), (900, 900), lens=35)
            continue
        near = max(2.2, h * .10 + 1.5)
        snap(sc, (near * .75, -near, 1.65), (0, 0, min(1.9, h * .12 + .4)), os.path.join(work, f"look_{t['name']}_foot.png"), (900, 900), lens=26)
        snap(sc, (h * .14 + 1.5, -h * .24 - 2, 1.7), (0, 0, h * .62), os.path.join(work, f"look_{t['name']}_up.png"), (900, 1200), lens=22)


def grove(made, work):
    """All our plants together on a canyon floor, from eye height and from the air."""
    import random
    r = random.Random(4)
    sc = bpy.context.scene
    daylight(sc, sun=4.2, elevation=58, sky=.95)
    near, far = {}, {}
    for t, coll, obs in made:
        dress(t, work)
        near[t["name"]], far[t["name"]] = obs[0].data, obs[-1].data
        for o in list(coll.objects):
            o.hide_render = True

    def put(name, x, y, s=1.0):
        o = bpy.data.objects.new("g", near[name])
        o.location, o.rotation_euler, o.scale = (x, y, 0), (0, 0, r.uniform(0, 6.28)), (s, s, s)
        sc.collection.objects.link(o)
        return o
    taken = [(0, -18), (3, -10)]
    for k in range(400):
        x, y = r.uniform(-34, 34), r.uniform(-6, 70)
        if abs(x - 1.5 * math.sin(y / 9)) < 4.2 or any((x - a) ** 2 + (y - b) ** 2 < 22 for a, b in taken):
            continue
        taken.append((x, y))
        put(r.choice(["BB_Redwood_55m_01", "BB_Redwood_40m_01", "BB_Redwood_34m_01", "BB_Redwood_34m_01", "BB_Redwood_15m_01"]), x, y, r.uniform(.92, 1.06))
        if len(taken) > 52:
            break
    put("BB_Alder_01_A", -4.8, 3)
    put("BB_Alder_01_C", 5.6, 12)
    put("BB_Alder_01_D", -5.4, 19)
    put("BB_Alder_01_B", 5.2, 24).rotation_euler = (0, 0, 2.9)
    for k in range(420):
        x, y = r.gauss(0, 9), r.uniform(-15, 45)
        if abs(x - 1.5 * math.sin(y / 9)) < 1.1:
            continue
        put(r.choice(["BB_SwordFern_S_01", "BB_SwordFern_M_01", "BB_SwordFern_M_01", "BB_SwordFern_L_01"]), x, y, r.uniform(.85, 1.15))
    man(.6, 2)
    snap(sc, (-.6, -14, 1.7), (.6, 12, 7.0), os.path.join(work, "grove_eye.png"), (1600, 1200), lens=20, samples=96)
    snap(sc, (-60, -62, 62), (0, 28, 16), os.path.join(work, "grove_air.png"), (1600, 1000), lens=32, samples=64)
