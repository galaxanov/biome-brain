"""Writes the tan boulders of the Bixby turnout into enfusion/addon: the game's
granite beach stones with a tan material of ours. No new model, no new texture.

    python assets/bixby/write_boulders.py

Each material inherits the stone's own (its masks and normal maps) and changes the
two layers: the lighter granite (Granite_04) in place of Granite_01, and the tints.
A tint is the wanted colour (linear 0.14 0.11 0.075) over the texture's own mean.
The hue is the pale tan of Street View's boulders; the colour a photo shows in the
sun (0.22 0.17 0.11) holds the light too and was about twice the stock granite. The names a prefab gives the
materials' places are the ones in the model file, as the game's own
Granite_ForestStone prefabs do it; the far model has a place of its own.
"""
from write_resources import meta, write

STOCK = "Assets/Rocks/Granite/"
OUT = "Assets/Rocks/BiomeBrain/TanBoulder_01/Data/"
PREFABS = "Prefabs/Rocks/BiomeBrain/ShoreRocks/"     # this folder is seated like the stock rocks (kind_of, BB_Seat.c)
TAN, PATCH, FAR = "0.89 0.7 0.5 1", "0.88 0.69 0.5 1", "0.98 0.78 0.59 1"
LIGHT = ("{808840ED6C676545}" + STOCK + "Data/Granite_04_BCR.edds", "{B850FB7FB51037DB}" + STOCK + "Data/Granite_04_NMO.edds")
# number: (model, its material, the layer Granite_01 is on)
STONES = {1: ("DD9FEDF7D114F139", "23C89B1E4EA55A31", ""), 2: ("4481546ECCF3C0A9", "7D20B25DF128D43E", ""),
          3: ("338B3CE638512FD9", "8928F5C5FCF5BC4A", "2")}
FAR_STOCK, FAR_GUID = "2AFD99B19C3217D6", "B1B5B7A1C0DE0090"


def emat(n):
    _model, stock, light = STONES[n]
    other = "2" if light == "" else ""
    return (f'MatPBR2Layers : "{{{stock}}}{STOCK}Data/GraniteBeachStone_0{n}.emat" {{\n'
            f' Color{light} {TAN}\n BCRMap{light} "{LIGHT[0]}"\n NMOMap{light} "{LIGHT[1]}"\n'
            f' Color{other} {PATCH}\n}}\n')


def prefab(n):
    slots = "".join(
        f'    MaterialAssignClass "{{BB0C0DE{2 + i}000000A{n}}}" {{\n     SourceMaterial "{slot}"\n'
        f'     AssignedMaterial "{{{guid}}}{OUT}{name}.emat"\n    }}\n'
        for i, (slot, guid, name) in enumerate((
            ("Common/Materials/Physics/stone", f"B1B5B7A1C0DE009{n}", f"BB_TanBoulder_0{n}"),
            ("08__Default", FAR_GUID, "BB_TanBoulder_MLOD"))))
    return f"""SCR_IndestructibleEnvironmentalEntity : "{{B94DDC61F0B7F9D7}}Prefabs/Rocks/Rock_Base.et" {{
 ID "B1B5B7A1C0DE00A{n}"
 components {{
  MeshObject "{{BB0C0DE0000000A{n}}}" {{
   Object "{{{STONES[n][0]}}}{STOCK}GraniteBeachStone_0{n}.xob"
   Materials {{
{slots}   }}
   LODFactors {{
    100 50 50 30 1 1
   }}
  }}
  RigidBody "{{BB0C0DE1000000A{n}}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
 Flags 0x10503 0x80000
}}
"""


def main():
    files = [(OUT + "BB_TanBoulder_MLOD.emat", FAR_GUID, "EMATResourceClass",
              f'MatPBRBasic : "{{{FAR_STOCK}}}{STOCK}Data/GraniteBeach_MLOD.emat" {{\n Color {FAR}\n}}\n')]
    for n in STONES:
        files += [(f"{OUT}BB_TanBoulder_0{n}.emat", f"B1B5B7A1C0DE009{n}", "EMATResourceClass", emat(n)),
                  (f"{PREFABS}BB_TanBoulder_0{n}.et", f"B1B5B7A1C0DE00A{n}", "EntityTemplateResourceClass",
                   prefab(n))]
    for path, guid, cls, text in files:
        write(path, text)
        write(path + ".meta", meta(guid, path, cls))
    print(len(files), "files")


if __name__ == "__main__":
    main()
