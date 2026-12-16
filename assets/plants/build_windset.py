"""The wind test: one 10 m tree, exported with its root-to-tip weight in a
different place each time. Which one moves in the game's wind is the layout.

    blender -b --factory-startup -P assets/plants/build_windset.py

None has no vertex colours; R, G, B, A carry the weight (0 at the root, 1 at
the top) in that channel and 0 in the others. UV2 and UV3 (no colours) carry it
in both axes of the second and third UV set, so one game slot answers both
questions. Materials are children of the game's own spruce trunk and crown.
"""
import math
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plantkit as pk  # noqa: E402

OUT = os.path.join(HERE, "windtest", "Assets", "BB_WindTest")
MATS = {"trunk": "BB_WindTest_Trunk_B1B5B7A1C0DE0601", "crown": "BB_WindTest_Crown_B1B5B7A1C0DE0602"}
SET = {"None": None, "R": 0, "G": 1, "B": 2, "A": 3, "UV2": "UV2", "UV3": "UV3"}
H = 10.0


def tree():
    m = pk.Mesh()
    z = [-.3 + (H + .3) * i / 12 for i in range(13)]
    w = [max(0.0, q / H) for q in z]
    pk.tube(m, [(0, 0, q) for q in z], [.22 - .019 * max(q, 0) for q in z], [8] * 13, "trunk", w, tile=(1, 1))
    for i in range(30):                      # whorls of five, the cards bare planes
        h, a = 3 + 1.15 * (i // 5), pk.TAU * (i % 5 + .5 * (i // 5 % 2)) / 5
        d = (math.cos(a), math.sin(a), .1)
        root = (0, 0, h)
        n = 2.4 - .22 * (i // 5)
        pk.card(m, root, d, (-d[1], d[0], 0), n, n * .6, (0, 0, 1, .5), "crown",
                lambda t, h=h: (h + .1 * t) / H, lambda p: (p[0], p[1], .6), droop=.3)
    return m


def main():
    pk.reset()
    for name, ch in SET.items():
        coll = pk.collection(f"BB_WindTest_{name}")
        m = tree()
        col = (lambda w, _mat, ch=ch: tuple(w if i == ch else 0.0 for i in range(4))) if isinstance(ch, int) else None
        ob = pk.to_object(m, f"BB_WindTest_{name}_LOD0", coll, MATS, col)
        if isinstance(ch, str):
            for n in ("UV2", "UV3"):
                lay = ob.data.uv_layers.new(name=n, do_init=False)
                lay.data.foreach_set("uv", [m.w[i] if n == ch else 0.0 for f in m.f for i in f for _ in (0, 1)])
            ob.data.uv_layers.active_index = 0
        t = pk.Mesh()
        pk.tube(t, [(0, 0, -.2), (0, 0, 8)], [.25, .1], [6, 6], "trunk", [0, 0], cap=True)
        pk.to_object(t, f"UTM_BB_WindTest_{name}", coll, MATS, usage="TreeFireView")
        pk.export(coll, os.path.join(OUT, f"BB_WindTest_{name}.fbx"))
    print("triangles", m.tris())


main()
