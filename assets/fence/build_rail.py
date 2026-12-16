"""The models of the guard rail on wooden posts. Blender 4.5, headless:

    blender -b --python assets/fence/build_rail.py -- [--fbx DIR] [--blend FILE]

DIR is enfusion/models/<woodrail.ASSETS>. The shapes are in rail_shapes.py; after a
change run write_rail.py too.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_fence as bf                                         # noqa: E402
import rail_shapes as rs                                         # noqa: E402

bf.MATS.update(rail="BB_GuardRail_Steel_01_B1B5FE4CE0000601", c_metal="metal_CE9253778DD8FBDE")

if __name__ == "__main__":
    bf.scene(rs, rs.wr.NAMES, lambda hit: "c_wood" if "_Post" in hit else "c_metal")
    bf.save()
