"""Writes the text resources of the Bixby model into enfusion/addon: materials,
prefabs and their .meta files. Run after a change to the sections in
bridge_models.py or to the materials below:

    python assets/bixby/write_resources.py

The models (.xob) and their .meta are Workbench's to make. Once they exist in
enfusion/addon, run this again: it reads each model's GUID from its .meta and
names it in the prefab, which is what turns the model on (bridge_models.ready).
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO, "src"))
from biome_brain import bridge_models as bm                       # noqa: E402

import numpy as np                                                # noqa: E402

ASSETS = "Assets/Structures/BiomeBrain/BixbyBridge_01"
CONCRETE = "Assets/_SharedData/Concrete/"
WOOD = '"{A2A79511EE59A8AD}' + CONCRETE + 'ST_Concrete_Wood_01_BCR.edds"'     # board-formed
WOOD_N = '"{9A7F2E83372EFA33}' + CONCRETE + 'ST_Concrete_Wood_01_NMO.edds"'
CLEAN = '"{029A84113517FD09}' + CONCRETE + 'ST_Concrete_Clean_01_BCR.edds"'
CLEAN_N = '"{3A423F83EC60AF97}Assets/_SharedData/Concrete/ST_Concrete_Clean_01_NMO.edds"'
MID = '"{0C9E95518A613FB7}' + CONCRETE + 'ST_Concrete_Mid_01_BCR.edds"'
LEAKS = '"{68CF530039E6EFAD}Assets/_SharedData/DetailMask/ST_Leaks_02_Mask1.edds"'
ROADS = "Assets/Structures/Infrastructure/Roads/Data/Road_Asphalt_E_01_"


def streaked(color, stain, scale):
    """Two layers: board-formed concrete, and stained concrete in run-down
    streaks (the mask once over 10 m)."""
    return f"""MatPBR2Layers {{
 Color {color} 1
 RoughnessScale 1.2
 MetalnessScale 0
 BCRMap {WOOD}
 NMOMap {WOOD_N}
 MaskMap {LEAKS}
 MaskMapUVTransform MatUVTransform "{{B1B5B7A1C0DE0101}}" {{
  TilingU 0.23
  TilingV 0.23
 }}
 MaskScale {scale}
 Color2 {stain} 1
 RoughnessScale2 1.5
 MetalnessScale2 0
 BCRMap2 {CLEAN}
 NMOMap2 {CLEAN_N}
}}
"""


def plain(color, tex, extra="", rough=1.2):
    return f"MatPBRBasic {{\n Color {color} 1\n RoughnessScale {rough:g}\n MetalnessScale 0\n BCRMap {tex}\n{extra}}}\n"


# The tint multiplies the texture's own colour in linear light. Keep the product near the
# game's own concrete (its bridge 0.06, its walls 0.09 to 0.12): these come to about 0.10.
# The deck takes the tints of the stock road (Road_Asphalt_E_01) and of its painted lines.
MATERIALS = {
    "BB_Bixby_Concrete_01": ("B1B5B7A1C0DE0001", streaked("0.29 0.263 0.225", "0.12 0.105 0.085", 0.65)),
    "BB_Bixby_Concrete_Weathered_01": ("B1B5B7A1C0DE0002",
                                       streaked("0.265 0.24 0.205", "0.1 0.088 0.07", 0.7)),
    "BB_Bixby_Rail_Far_01": ("B1B5B7A1C0DE0003", plain("0.235 0.213 0.182", WOOD, f" NMOMap {WOOD_N}\n")),
    "BB_Bixby_Asphalt_01": ("B1B5B7A1C0DE0004", plain(
        "0.753 0.753 0.753", f'"{{BD1F5882DBFD56B5}}{ROADS}BCR.edds"',
        f' NMOMap "{{85C7E310028A042B}}{ROADS}NMO.edds"\n DielectricReflectance 0.035\n CavityFromAO 1\n', 1.05)),
    "BB_Bixby_Line_White_01": ("B1B5B7A1C0DE0005", plain("0.49 0.459 0.424", MID)),
    "BB_Bixby_Line_Yellow_01": ("B1B5B7A1C0DE0006", plain("0.333 0.204 0", MID)),
}


def meta(guid, path, cls):
    others = ("XBOX_ONE", "XBOX_SERIES", "PS4", "PS5", "HEADLESS")
    return (f'MetaFileClass {{\n Name "{{{guid}}}{path}"\n Configurations {{\n  {cls} PC {{\n  }}\n'
            + "".join(f"  {cls} {o} : PC {{\n  }}\n" for o in others) + " }\n}")


def model_ref(name, assets=ASSETS):
    path = f"{assets}/{name}.xob"
    try:
        with open(os.path.join(bm.ADDON, path + ".meta"), encoding="utf-8") as f:
            return re.search(r'Name "(\{[0-9A-F]{16}\}[^"]+)"', f.read()).group(1)
    except OSError:
        return path                          # not imported yet: no GUID, no model


def prefab(site, sec):
    """The stock concrete bridge's own prefab, with this model and this road."""
    name = os.path.basename(sec["prefab"])[:-3]
    n = max(1, round((sec["b"] - sec["a"]) / 8))
    s = np.linspace(sec["a"], sec["b"], n + 1)
    b = np.radians(site["bearing"])
    d = bm.axis(site, s) - (sec["e"], sec["n"])
    x = d[:, 0] * np.sin(b) + d[:, 1] * np.cos(b)            # +X north along the arch
    z = -d[:, 0] * np.cos(b) + d[:, 1] * np.sin(b)           # +Z west
    y = bm.height(site, s) - sec["y"]
    pts = " ".join(f"{v:.3f}" for p in zip(x, y, z) for v in p).replace("-0.000", "0.000")
    return f"""SCR_DestructibleBuildingEntity : "{{A43A100E3C377DB2}}Prefabs/Structures/Core/Building_Base.et" {{
 ID "{sec['prefab'][1:17]}"
 components {{
  MeshObject "{{506EDA9D46FC6C06}}" {{
   Object "{model_ref(name)}"
   ClutterOccluder 0
  }}
  RoadNetworkBridgeComponent "{{5CCE97D5ED9A7BC7}}" {{
   Points {{
    {pts}
   }}
   BridgeWidth {site['width_m'] - 0.3:.1f}
  }}
 }}
 Flags 0x403 0x80000
 HouseNumber -3
 IsBuilding 0
}}
"""


def write(path, text):
    full = os.path.join(bm.ADDON, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    for name, (guid, text) in MATERIALS.items():
        path = f"{ASSETS}/Data/{name}.emat"
        write(path, text)
        write(path + ".meta", meta(guid, path, "EMATResourceClass"))
    for sec in bm.sections(bm.BIXBY):
        guid, path = sec["prefab"][1:17], sec["prefab"][18:]
        write(path, prefab(bm.BIXBY, sec))
        write(path + ".meta", meta(guid, path, "EntityTemplateResourceClass"))
    print("models in place:", bm.ready(bm.BIXBY))


if __name__ == "__main__":
    main()
