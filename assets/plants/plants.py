"""Builds our own plants and writes their .fbx files.

    blender -b --factory-startup -P assets/plants/plants.py -- <work folder> [--fbx] [--bake] [--look] [name ...]

<work folder> holds what sheets.py and pack.py made. --bake photographs each tree
for its far level (then run pack.py on the result and this again with --fbx),
--look and --grove render pictures of the models for ourselves.
"""
import json
import math
import os
import sys

import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plantkit as pk  # noqa: E402
import alder  # noqa: E402
import fern  # noqa: E402
import redwood  # noqa: E402

MODELS = os.path.join(HERE, "..", "..", "enfusion", "models", "Assets", "Vegetation", "BiomeBrain")
G = "B1B5B7A1C0DE06"                          # write_resources.py names the same GUIDs
REDWOOD = {"bark": f"BB_Redwood_Bark_01_{G}30", "leaf": f"BB_Redwood_Spray_01_{G}31", "far": f"BB_Redwood_Far_01_{G}32",
           "hull": "BB_Trunk_0E8D10D017A0FF0D"}
ALDER = {"bark": f"BB_Alder_Bark_01_{G}34", "leaf": f"BB_Alder_Leaf_01_{G}35", "far": f"BB_Alder_Far_01_{G}36",
         "hull": "BB_Trunk_4B22746945A2EF7C"}
# each tree's own child of the leaf material, with the shade inside its crown (write_resources.py SHADED)
SHADED = {**{f: f"BB_Redwood_{f}m_Crown_01_{G}{n}" for f, n in (("15", 37), ("34", 38), ("40", 39), ("55", "3A"))},
          **{f: f"BB_Alder_Crown_01_{f}_{G}{n}" for f, n in (("A", "3B"), ("C", "3C"), ("D", "3D"))}}
FERN = {"leaf": f"BB_SwordFern_Frond_01_{G}33"}


def WIND(w, mat):
    """The vertex colour of a point with the weights w (trunk bend, branch, leaf edge).
    Seen in the game at 4.6 and 12 m/s (16 Dec 2026, assets/plants/windtest): red swings
    the leaf cards; green, blue and alpha do nothing; trunks bend with height by
    themselves; bark MULTIPLIES its colour by red, green and blue, so it must be white."""
    if mat == "bark":
        return 1, 1, 1, 1
    return (LEAF_SWING * w[2] if mat == "leaf" else 0), 0, 0, 1        # still at the twig, most at the tip


LEAF_SWING = .5         # as lively as the stock spruce at 12 m/s; 1 is clearly more
FAR_CELL = {"redwood_far": (256, 1024), "alder_far": (512, 512)}       # of a 2048 x 2048 sheet

REDWOOD_CELLS = {"15": (0, 1, 2), "40": (3, 4, 5), "55": (6, 7, 8), "34": (10, 11, 12)}


def cells(work, name):
    """Where each spray lies on its sheet and how its card is cut. The redwoods keep the
    cut they were tested in the game with (redwood_outline.json), a little inside the
    sprays; delete that file to cut them to the sheet again."""
    fixed = os.path.join(HERE, f"{name}_outline.json")
    with open(fixed if os.path.exists(fixed) else os.path.join(work, f"{name}_cells.json")) as f:
        return json.load(f)


def trees(work):
    c = cells(work, "redwood")
    for i, form in enumerate(redwood.FORMS):
        t = redwood.Redwood(form)
        yield dict(name=redwood.NAMES[form], folder="Redwood_01", mats={**REDWOOD, "leaf": SHADED[form]}, sheet="redwood", bark="bark_tilia_cordata", tint=(.95, .50, .48),
                   flat=(.093, .050, .032), h=t.h, half=t.p["r"] * 1.3, far=[(256 * (k % 8), 1024 * (k // 8)) for k in REDWOOD_CELLS[form]],
                   top=(256, 1024 + 256 * i, 256), atlas="redwood_far", build=lambda lod, t=t: t.build(lod, c), lods=redwood.LODS,
                   collider=t.collider, usage="TreeFireView")
    c = cells(work, "alder")
    for i, form in enumerate(alder.FORMS):
        t = alder.Alder(form)
        yield dict(name=alder.NAMES[form], folder="Alder_01", mats={**ALDER, "leaf": SHADED.get(form, ALDER["leaf"])}, sheet="alder", bark="bark_carpinus_betulus", tint=(.92, .95, 1.0),
                   flat=(.108, .105, .081), h=t.h, half=t.half, far=[(512 * k, 512 * i) for k in range(3)], top=(1536, 512 * i, 512),
                   atlas="alder_far", build=lambda lod, t=t: t.build(lod, c), lods=alder.LODS, collider=t.collider, usage="TreeFireView")
    c = cells(work, "fern")
    for form in fern.FORMS:
        t = fern.Fern(form)
        yield dict(name=fern.NAMES[form], folder="SwordFern_01", mats=FERN, sheet="fern", h=t.h, half=t.len, far=None, collider=None,
                   build=lambda lod, t=t: t.build(lod, c), lods=fern.LODS)


def far_height(t):
    """Metres the atlas cell is high: the tree's height, or more if its crown is wide."""
    w, h = FAR_CELL[t["atlas"]]
    return max(t["h"] + .5, 2 * t["half"] * h / w)


def far_mesh(t):
    """Three upright pictures crossed, and one seen from above for helicopters."""
    m = pk.Mesh()
    cw, ch = FAR_CELL[t["atlas"]]
    h = far_height(t)
    w = h * cw / ch
    top = min(1.0, (t["h"] + .5) / h)            # no empty sky above a wide tree
    for k in range(3):
        a = math.pi * k / 3
        d = np.array((math.cos(a), math.sin(a), 0))
        x, y = t["far"][k]
        u0, u1, v0, v1 = x / 2048, (x + cw) / 2048, 1 - (y + ch) / 2048, 1 - y / 2048
        v1 = v0 + (v1 - v0) * top
        pts = [p + np.array((0, 0, z)) for p, z in zip((-d * w / 2, d * w / 2, d * w / 2, -d * w / 2), (-.3, -.3, h * top - .3, h * top - .3))]
        nor = [pk.unit(np.array(p) * (1, 1, 0) * 1.2 / w + np.array((0, 0, .5))) for p in pts]
        m.add(pts, nor, [(0, 1, 2), (0, 2, 3)], [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], "far",
              [(max(0.0, p[2] / t["h"]) ** 1.5, 0, 0) for p in pts])     # bends as the trunk does
    (x, y, c), r = t["top"], t["half"]
    u0, u1, v0, v1 = x / 2048, (x + c) / 2048, 1 - (y + c) / 2048, 1 - y / 2048
    z = t["h"] * (.62 if c == 256 else .8)
    m.add([(-r, -r, z), (r, -r, z), (r, r, z), (-r, r, z)], [(0, 0, 1)] * 4, [(0, 1, 2), (0, 2, 3)],
          [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], "far", [((z / t["h"]) ** 1.5, 0, 0)] * 4)
    return m


def scene(work, names, look=False):
    out = []
    for t in trees(work):
        if names and not any(n in t["name"] for n in names):
            continue
        coll = pk.collection(t["name"])
        col = None if look else WIND
        obs = []
        for lod in range(t["lods"]):
            m = t["build"](lod)
            obs.append(pk.to_object(m, f"{t['name']}_LOD{lod}", coll, t["mats"], col))
        if t["far"]:
            obs.append(pk.to_object(far_mesh(t), f"{t['name']}_LOD{t['lods']}", coll, t["mats"], col))
            t["far_h"] = far_height(t)
        if t["collider"]:
            m = t["collider"]()
            m.m = ["hull"] * len(m.m)
            pk.to_object(m, f"UTM_{t['name']}", coll, t["mats"], usage=t["usage"])
        print(f"  {t['name']}: triangles " + " / ".join(str(len(o.data.polygons)) for o in obs))
        out.append((t, coll, obs))
    return out


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    work, names = args[0], [a for a in args[1:] if not a.startswith("--")]
    pk.reset()
    made = scene(work, names, look="--look" in args)
    if "--fbx" in args:
        for t, coll, _o in made:
            pk.export(coll, os.path.join(MODELS, t["folder"], t["name"] + ".fbx"))
    if {"--look", "--bake", "--grove"} & set(args):
        import studio
        if "--bake" in args:
            studio.bake(made, work, FAR_CELL)
        if "--look" in args:
            studio.look(made, work)
        if "--grove" in args:
            studio.grove(made, work)
