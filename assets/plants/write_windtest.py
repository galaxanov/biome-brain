"""Writes the materials, prefabs and .meta files of the wind test (build_windset.py)
beside its models, as a folder to copy into any test addon:

    python assets/plants/write_windtest.py

These are not part of the product: nothing here goes into enfusion/addon.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))
from biome_brain import fbximport  # noqa: E402

ROOT = os.path.join(HERE, "windtest")
DIR = "Assets/BB_WindTest"
SPRUCE = "Assets/Vegetation/Tree/Picea_Abies/Data/t_picea_abies_3s_"
MATERIALS = {"BB_WindTest_Trunk": ("B1B5B7A1C0DE0601", "MatPBRTreeTrunk", "{FA65246C2AA600F7}" + SPRUCE + "bark.emat"),
             "BB_WindTest_Crown": ("B1B5B7A1C0DE0602", "MatPBRTreeCrown", "{79B0F2099EAA8BAB}" + SPRUCE + "polyplane.emat")}
SET = ("None", "R", "G", "B", "A", "UV2", "UV3")


def meta(guid, path, cls):
    others = ("XBOX_ONE", "XBOX_SERIES", "PS4", "PS5", "HEADLESS")
    return (f'MetaFileClass {{\n Name "{{{guid}}}{path}"\n Configurations {{\n  {cls} PC {{\n  }}\n'
            + "".join(f"  {cls} {o} : PC {{\n  }}\n" for o in others) + " }\n}")


def put(path, text):
    path = os.path.join(ROOT, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    named = {}
    for name, (guid, cls, parent) in MATERIALS.items():
        path = f"{DIR}/{name}.emat"
        named[guid] = path
        put(path, f'{cls} : "{parent}" {{\n}}\n')
        put(path + ".meta", meta(guid, path, "EMATResourceClass"))
    for i, n in enumerate(SET):
        name = f"BB_WindTest_{n}"
        xob, guid = f"{DIR}/{name}.xob", f"B1B5B7A1C0DE061{i}"
        info = fbximport.read(os.path.join(ROOT, xob[:-4] + ".fbx"))
        put(xob + ".meta", fbximport.meta_text("model", xob, guid, info, named))
        et = f"{DIR}/{name}.et"
        put(et, f'''Tree : "{{DFC775FB2F47DF2D}}Prefabs/Vegetation/Tree/Tree_Coniferous_Base.et" {{
 ID "B1B5B7A1C0DE062{i}"
 components {{
  MeshObject "{{66A2B262FF2447EF}}" {{
   Object "{{{guid}}}{xob}"
  }}
  RigidBody "{{66A2B262FB4A3A28}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
}}
''')
        put(et + ".meta", meta(f"B1B5B7A1C0DE062{i}", et, "EntityTemplateResourceClass"))


main()
