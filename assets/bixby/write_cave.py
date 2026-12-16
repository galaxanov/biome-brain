"""Writes the text resources of the sea cave, the beach rocks and the footbridge into
enfusion/addon: materials, prefabs and their .meta files.

    python assets/bixby/write_cave.py

Run it again once Workbench has made the models (.xob and .xob.meta): it then
names them in the prefabs, which is what turns them on (notches.ready).
"""
import os

from write_resources import meta, model_ref as _ref, plain, write

ASSETS = "Assets/Rocks/BiomeBrain/BixbyCave_01"
PREFABS = "Prefabs/Rocks/BiomeBrain"
STOCK = "Assets/Rocks/Granite/Data/"
TEX = {                                   # stock textures: colour, normal
    "cracked": ("{808840ED6C676545}" + STOCK + "Granite_04_BCR.edds", "{B850FB7FB51037DB}" + STOCK + "Granite_04_NMO.edds"),
    "rough": ("{7E8800A899350909}" + STOCK + "Granite_05_BCR.edds", "{4650BB3A40425B97}" + STOCK + "Granite_05_NMO.edds"),
    "stained": ("{C1B825901DFF5ACA}" + STOCK + "Granite_08_BCR.edds", "{F9609E02C4880854}" + STOCK + "Granite_08_NMO.edds"),
    "moss": ("{41982383B642E38C}" + STOCK + "Granite_01_BCR.edds", "{794098116F35B112}" + STOCK + "Granite_01_NMO.edds"),
}
# The stock ramp, white at one end and black at the other. The models' second UV
# set runs along it, so a point picks how much of layer 2 it shows.
# FLIP turns it round: set it if the cliff's foot comes out light and its top dark.
RAMP = "{1383888729CF538E}Assets/Structures/Walls/BarbedWire/Data/ST_GradientBW_Mask1.edds"
FLIP = False

# name: GUID, then for each layer (texture, colour, roughness, tiles per UV unit), then ambient light
# DRY is the beach rocks' stone (albedo 0.070 0.060 0.048; the cliff paint BB_Rock_01: 0.057 0.052 0.042).
# The cave's face stands nearly upright and sees half the sky the cliff beside it does: with DRY it was
# a third darker and browner than that cliff. CLIFF is lighter and cooler for it (0.094 0.090 0.080), its
# stain paler; the wet foot and the inside keep their own dark stone.
DRY, WET = ("cracked", (0.43, 0.38, 0.32), 1.1, 1.0), ("rough", (0.36, 0.33, 0.27), 0.6, 1.0)
CLIFF = ("cracked", (0.58, 0.565, 0.54), 1.1, 1.0)
MATERIALS = {
    "BB_SeaCave_Rock_01": ("B1B5B7A1C0DE0031", DRY, WET, 1.0),
    "BB_SeaCave_Ochre_01": ("B1B5B7A1C0DE0032", CLIFF, ("stained", (0.68, 0.57, 0.38), 1.2, 1.3), 1.0),
    "BB_SeaCave_Moss_01": ("B1B5B7A1C0DE0033", WET, ("moss", (1.0, 1.1, 0.6), 1.0, 1.4), 0.8),
    "BB_SeaCave_Inside_01": ("B1B5B7A1C0DE0034", WET, ("rough", (0.27, 0.265, 0.24), 0.6, 1.3), 0.6),
    "BB_SeaCave_Cliff_01": ("B1B5B7A1C0DE0037", CLIFF, WET, 1.0),
}
MODELS = {"BB_SeaCave_01": "B1B5B7A1C0DE0021", "BB_BeachRock_01_A": "B1B5B7A1C0DE0022",
          "BB_BeachRock_01_B": "B1B5B7A1C0DE0023", "BB_BeachRock_01_C": "B1B5B7A1C0DE0024"}
# the timber models of build_footbridge.py: prefab GUID, the model's own GUID
TIMBER = {"BB_Footbridge_01": ("B1B5B7A1C0DE0025", "C24EA1D83289C212"),
          "BB_DoorStep_01": ("B1B5B7A1C0DE0026", "B1B5B7A1C0DE0027")}
BRIDGE_ASSETS = "Assets/Structures/BiomeBrain/Footbridge_01"
# The stock grey planks in the weathered grey-brown, and the dark brown of its posts
# The tint multiplies the planks' own linear colour (0.185 0.177 0.166): about 0.118 0.104 0.081 and
# 0.07 0.045 0.035. Weathered wood is 0.1 to 0.2; the stock duckboard is about 0.08. A tint over 1
# is nearly always wrong: 1.7 1.4 1.5 made the planks white in the sun. Blue as strong as red (0.62
# 0.585 0.63) read violet in the shade, where the sky lights the wood; the stock duckboard's blue is
# about 0.6 of its red, these planks' 0.69.
WOODS = {"BB_Footbridge_Wood_01": ("B1B5B7A1C0DE0035", "0.64 0.59 0.49"),
         "BB_Footbridge_DarkWood_01": ("B1B5B7A1C0DE0036", "0.36 0.25 0.21")}
BRIDGE_PREFAB = "Prefabs/Structures/BiomeBrain"
WOOD = "Assets/_SharedData/Wood/ST_WoodPlanks_01_"


def emat(one, two, ambient):
    def layer(lay, n):
        (tex, color, rough, tiles), s = lay, "" if n == 1 else "2"
        out = [f"Color{s} {' '.join(f'{c:g}' for c in color)} 1", f"RoughnessScale{s} {rough:g}",
               f"MetalnessScale{s} 0", f'BCRMap{s} "{TEX[tex][0]}"', f'NMOMap{s} "{TEX[tex][1]}"', f"NormalPower{s} 1.5"]
        if tiles != 1:                        # only layer 2 can have tiles of its own
            out += [f'BCRMap2UVTransform MatUVTransform "{{B1B5B7A1C0DE0131}}" {{', f" TilingU {tiles:g}",
                    f" TilingV {tiles:g}", "}"]
        return out
    lines = ['SurfaceProperties "{D745FD8FC67DB26A}Common/Materials/Game/stone.gamemat"']
    if ambient != 1:
        lines += [f"{k}IBL {ambient:g} {ambient:g} {ambient:g} 1" for k in ("Diffuse", "Specular")]
    lines += layer(one, 1) + [f'MaskMap "{RAMP}"', 'UVSrcMaskMap "UV set 2"']
    if FLIP:
        lines += ['MaskMapUVTransform MatUVTransform "{B1B5B7A1C0DE0132}" {', " Rotation 180", "}"]
    lines += ["MaskScale 1"] + layer(two, 2)
    return "MatPBR2Layers {\n" + "".join(f" {x}\n" for x in lines) + "}\n"


def prefab(name, guid):
    """One rock that stands still, as the game's own: nothing is replicated."""
    return f"""SCR_IndestructibleEnvironmentalEntity : "{{B94DDC61F0B7F9D7}}Prefabs/Rocks/Rock_Base.et" {{
 ID "{guid}"
 components {{
  MeshObject "{{BB0C0DE0{guid[8:]}}}" {{
   Object "{_ref(name, ASSETS)}"
  }}
  RigidBody "{{BB0C0DE1{guid[8:]}}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
 Flags 0x10503 0x80000
}}
"""


def timber_prefab(name, guid):
    return f"""GenericEntity : "{{10C26F96EF7A8CF5}}Prefabs/Props/Core/Props_Base.et" {{
 ID "{guid}"
 components {{
  MeshObject "{{5872F0EB7FA40561}}" {{
   Object "{_ref(name, BRIDGE_ASSETS)}"
  }}
  RigidBody "{{5872F0EB7DFB5A9D}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
}}
"""


def main():
    from biome_brain import fbximport, notches
    for name, (guid, color) in WOODS.items():
        path = f"{BRIDGE_ASSETS}/Data/{name}.emat"
        write(path, plain(color, f'"{{0ACA2159A24651D1}}{WOOD}BCR.edds"',
                          f' NMOMap "{{32129ACB7B31034F}}{WOOD}NMO.edds"\n'
                          ' SurfaceProperties "{EA270CE454C419FD}Common/Materials/Game/wood.gamemat"\n'))
        write(path + ".meta", meta(guid, path, "EMATResourceClass"))
    for name, (guid, model) in TIMBER.items():
        path = f"{BRIDGE_ASSETS}/{name}.xob"       # Workbench makes it from this file, as the .meta says
        info = fbximport.read(os.path.join(notches.MODELS, path[:-4] + ".fbx"))
        write(path + ".meta", fbximport.meta_text("model", path, model, info, fbximport.materials_in(notches.ADDON)))
        path = f"{BRIDGE_PREFAB}/{name}.et"
        write(path, timber_prefab(name, guid))
        write(path + ".meta", meta(guid, path, "EntityTemplateResourceClass"))
    for name, (guid, *spec) in MATERIALS.items():
        path = f"{ASSETS}/Data/{name}.emat"
        write(path, emat(*spec))
        write(path + ".meta", meta(guid, path, "EMATResourceClass"))
    for name, guid in MODELS.items():
        path = f"{PREFABS}/{name}.et"
        write(path, prefab(name, guid))
        write(path + ".meta", meta(guid, path, "EntityTemplateResourceClass"))
    print("models in place:", {n: notches.ready(f"{{{g}}}{PREFABS}/{n}.et") for n, g in MODELS.items()},
          {n: notches.ready(f"{{{g}}}{BRIDGE_PREFAB}/{n}.et") for n, (g, _m) in TIMBER.items()})


if __name__ == "__main__":
    main()
