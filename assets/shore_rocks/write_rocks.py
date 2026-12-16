"""Writes Biome Brain's dark coast rocks into enfusion/addon: the game's own
granite models with our colour on them. No new model and no new texture.

    python assets/shore_rocks/write_rocks.py

Each material inherits the stock one (all its textures, masks and layers) and
changes the layer tints only; each prefab is the stock prefab with that
material named for the model's material slot, the way the game's own
Granite*_V2.et prefabs do it. The far model (MLOD) has a slot of its own: left
out, a rock would turn pale grey at a distance. A slot's name is the one in the
model file (SLOTS), seldom the name of the material in it: under a wrong name
the stock material stays.

Colour: TARGET is the albedo of the rock ground (BB_Rock_01), so a rock and the
cliff it stands on read as one. A tint is TARGET over the texture's own mean
(linear, measured in the game's files); for the five-layer materials over the
mean of the stock layers.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bixby"))
from write_resources import meta, write                            # noqa: E402

DATA = "Assets/Rocks/Granite/Data/"
OUT = "Assets/Rocks/BiomeBrain/ShoreRocks_01/Data/"
PREFABS = "Prefabs/Rocks/BiomeBrain/ShoreRocks/"
TARGET = (0.068, 0.060, 0.047)
MEAN = {                                  # linear mean of what a tint multiplies
    "moss": (0.133, 0.129, 0.124), "g01": (0.082, 0.076, 0.056), "g04": (0.161, 0.158, 0.148),
    "g08": (0.129, 0.124, 0.114), "mlod": (0.101, 0.100, 0.098), "slab4_mlod": (0.189, 0.178, 0.162),
    "rock": (0.073, 0.071, 0.064), "slab": (0.044, 0.043, 0.040), "boulder": (0.088, 0.084, 0.075),
}
MULTI, TWO, BASIC = "MatPBRMulti", "MatPBR2Layers", "MatPBRBasic"
# stock material: (its GUID, class, what Color and Color2 multiply, number of ours)
MATERIALS = {
    "GraniteRock_01": ("B87F67F70C7423ED", MULTI, ("rock",), 0x50),
    "GraniteRock_02": ("E6974EB4B3F9ADE2", MULTI, ("rock",), 0x51),
    "GraniteRock_03": ("129F092CBE24C596", MULTI, ("rock",), 0x52),
    "GraniteCliff_01": ("83A0B6696D261FB5", MULTI, ("rock",), 0x53),
    "GraniteCliff_02": ("BD395BF81708EF30", MULTI, ("rock",), 0x54),
    "GraniteCliff_03": ("E3D172BBA885613F", MULTI, ("rock",), 0x55),
    "GraniteSurfaceStone_03": ("6B4FEC58F54E7A43", MULTI, ("slab",), 0x56),
    "GraniteSurfaceStone_04": ("C1AF8283471E9C38", MULTI, ("slab",), 0x57),
    "GraniteBoulder_01": ("58080AE6ED655B26", MULTI, ("boulder",), 0x58),
    "GraniteBoulder_02": ("06E023A552E8D529", MULTI, ("boulder",), 0x59),
    "GraniteBeachStone_01": ("23C89B1E4EA55A31", TWO, ("g01", "moss"), 0x5A),
    "GraniteBeachStone_02": ("7D20B25DF128D43E", TWO, ("g01", "moss"), 0x5B),
    "GraniteBeachStone_03": ("8928F5C5FCF5BC4A", TWO, ("moss", "g01"), 0x5C),
    "GraniteStone_01": ("E9C191F08ACE8804", TWO, ("g04", "g01"), 0x5D),
    "GraniteBeachCluster_01": ("07D55D35AFD218F2", TWO, ("moss", "g08"), 0x5E),
    "Granite_MLOD": ("63464017B17BA928", BASIC, ("mlod",), 0x5F),
    "GraniteRocks_MLOD": ("4FA66503D6766084", BASIC, ("g08",), 0x60),
    "GraniteBeach_MLOD": ("2AFD99B19C3217D6", BASIC, ("g08",), 0x61),
    "GraniteSurfaceStone_04_MLOD": ("D6C68332916162B8", BASIC, ("slab4_mlod",), 0x62),
}
BIG, SMALL = "100 40 20 10 2 1", "100 50 50 30 1 1"
# key in outcrops.OUTCROP_MODELS: (model GUID, model, material, far material, LOD factors, number of ours)
ROCKS = {
    "rock_1": ("C702724E75B4C888", "GraniteRock_01", "GraniteRock_01", "Granite_MLOD", BIG, 0x70),
    "rock_2": ("5E1CCBD76853F918", "GraniteRock_02", "GraniteRock_02", "Granite_MLOD", BIG, 0x71),
    "rock_3": ("2916A35F9CF11668", "GraniteRock_03", "GraniteRock_03", "Granite_MLOD", BIG, 0x72),
    "slab_3": ("94C1E594AE406101", "GraniteSurfaceStone_03", "GraniteSurfaceStone_03", "Granite_MLOD", BIG, 0x73),
    "slab_4": ("E3CB8D1C5AE28E71", "GraniteSurfaceStone_04", "GraniteSurfaceStone_04",
               "GraniteSurfaceStone_04_MLOD", BIG, 0x74),
    "cliff_1": ("76E957436FCA52B6", "GraniteCliff_01", "GraniteCliff_01", "Granite_MLOD", "100 40 20 10 5 2 1", 0x75),
    "cliff_2": ("EFF7EEDA722D6326", "GraniteCliff_02", "GraniteCliff_02", "Granite_MLOD", "100 40 20 10 5 2 1", 0x76),
    "cliff_3": ("98FD8652868F8C56", "GraniteCliff_03", "GraniteCliff_03", "Granite_MLOD", "100 40 20 10 5 2 1", 0x77),
    "boulder_1": ("41C0A899269E25F8", "GraniteBoulder_01", "GraniteBoulder_01", "GraniteRocks_MLOD", SMALL, 0x78),
    "boulder_2": ("D8DE11003B791468", "GraniteBoulder_02", "GraniteBoulder_02", "GraniteRocks_MLOD", SMALL, 0x79),
    "beach_1": ("DD9FEDF7D114F139", "GraniteBeachStone_01", "GraniteBeachStone_01", "GraniteRocks_MLOD", SMALL, 0x7A),
    "beach_2": ("4481546ECCF3C0A9", "GraniteBeachStone_02", "GraniteBeachStone_02", "GraniteBeach_MLOD", SMALL, 0x7B),
    "beach_3": ("338B3CE638512FD9", "GraniteBeachStone_03", "GraniteBeachStone_03", "GraniteBeach_MLOD", SMALL, 0x7C),
    "stone_1": ("E7510118226983E6", "GraniteStone_01", "GraniteStone_01", "GraniteBeach_MLOD", "100 40 20 2 1", 0x7D),
    "stone_3": ("0945D009CB2C5D06", "GraniteStone_03", "GraniteStone_01", "GraniteRocks_MLOD", "100 40 20 2 1", 0x7E),
    "cluster_b1": ("C78A14A3D9C2FF30", "GraniteBeachCluster_01", "GraniteBeachCluster_01", "GraniteRocks_MLOD",
                   "100 50 50 3 1", 0x7F),
    "cluster_b2": ("5E94AD3AC425CEA0", "GraniteBeachCluster_02", "GraniteBeachCluster_01", "GraniteRocks_MLOD",
                   "100 50 50 3 1", 0x80),
}
# the slots of each model, near and far, as its .xob names them (case and all)
PHYSICS, GAME = "Common/Materials/Physics/stone", "Common/Materials/Game/stone"
SLOTS = {
    "rock_1": ("GraniteRock_01", "GraniteRock_01_mlod"), "rock_2": ("GraniteRock_02", "GraniteRock_02_MLOD"),
    "rock_3": ("GraniteRock_03", "GraniteRock_03_MLOD"), "slab_3": (GAME, "MLOD"), "slab_4": (GAME, "MLOD"),
    "cliff_1": ("GraniteCliff_01", "GraniteCliff_01_MLOD"), "cliff_2": ("GraniteCliff_02", "GraniteCliff_02_MLOD"),
    "cliff_3": ("GraniteCliff_03", "GraniteCliff_03_MLOD"),
    "boulder_1": ("GraniteBoulder_01", "GraniteBoulder_01_MLOD"),
    "boulder_2": ("GraniteBoulder_02", "GraniteBoulder_02_MLOD"),
    "beach_1": (PHYSICS, "08__Default"), "beach_2": (PHYSICS, "08__Default"), "beach_3": (PHYSICS, "08__Default"),
    "stone_1": (PHYSICS, "mlod"), "stone_3": (GAME, "mlod"),
    "cluster_b1": (PHYSICS, "08__Default"), "cluster_b2": ("GraniteBeachCluster_02", "08__Default"),
}


def guid(n):
    return f"B1B5B7A1C0DE{n:04X}"


def ours(stock):
    return "BB_" + stock.replace("Granite", "Shore", 1)


def tint(what):
    return " ".join(f"{t / m:.3f}" for t, m in zip(TARGET, MEAN[what])) + " 1"


def emat(stock):
    g, cls, mult, _n = MATERIALS[stock]
    lines = [f"Color{s} {tint(w)}" for s, w in zip(("", "2"), mult)]
    if cls == MULTI and not stock.startswith(("GraniteSurface", "GraniteBoulder")):
        lines.append("DirtOpacity 0.1")                    # the pale moss film of the inland rock
    return f'{cls} : "{{{g}}}{DATA}{stock}.emat" {{\n' + "".join(f" {x}\n" for x in lines) + "}\n"


def prefab_path(key):
    return f"{PREFABS}{ours(ROCKS[key][1])}.et"


def prefab(key):
    mg, model, mat, far, lod, n = ROCKS[key]
    slots = "".join(
        f'    MaterialAssignClass "{{BB0C{0xDE2 + i:04X}{n:08X}}}" {{\n     SourceMaterial "{slot}"\n'
        f'     AssignedMaterial "{{{guid(MATERIALS[m][3])}}}{OUT}{ours(m)}.emat"\n    }}\n'
        for i, (slot, m) in enumerate(zip(SLOTS[key], (mat, far))))
    return f"""SCR_IndestructibleEnvironmentalEntity : "{{B94DDC61F0B7F9D7}}Prefabs/Rocks/Rock_Base.et" {{
 ID "{guid(n)}"
 components {{
  MeshObject "{{BB0C0DE0{n:08X}}}" {{
   Object "{{{mg}}}Assets/Rocks/Granite/{model}.xob"
   Materials {{
{slots}   }}
   LODFactors {{
    {lod}
   }}
  }}
  RigidBody "{{BB0C0DE1{n:08X}}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
 Flags 0x10503 0x80000
}}
"""


def main():
    for stock, (*_r, n) in MATERIALS.items():
        path = f"{OUT}{ours(stock)}.emat"
        write(path, emat(stock))
        write(path + ".meta", meta(guid(n), path, "EMATResourceClass"))
    for key, row in ROCKS.items():
        path = prefab_path(key)
        write(path, prefab(key))
        write(path + ".meta", meta(guid(row[-1]), path, "EntityTemplateResourceClass"))
    print(len(MATERIALS), "materials,", len(ROCKS), "prefabs")


if __name__ == "__main__":
    main()
