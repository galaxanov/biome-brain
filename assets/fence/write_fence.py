"""Writes the text resources of the ranch fence into enfusion/addon: materials, prefabs and
their .meta files, and the .meta the build needs to make the models from their .fbx.

    python assets/fence/write_fence.py

Run it after build_fence.py; then scripts/measure_feet.py's table needs `python
scripts/measure_feet.py` only when a size in src/biome_brain/wirefence.py changed.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "..", "src"), os.path.join(HERE, "..", "bixby"), HERE]
from biome_brain import fbximport, notches, wirefence as wf      # noqa: E402
from write_resources import meta, write                          # noqa: E402

WOOD, METAL = "Assets/_SharedData/Wood/", "Assets/_SharedData/Metal/"
IS_WOOD = '"{EA270CE454C419FD}Common/Materials/Game/wood.gamemat"'
IS_METAL = '"{CE9253778DD8FBDE}Common/Materials/Game/metal.gamemat"'


def basic(color, bcr, nmo, surface, *more, rough=1.2, metal=0):
    lines = [f"Color {color} 1", *more, f"RoughnessScale {rough:g}", f"MetalnessScale {metal:g}",
             f'BCRMap "{bcr}"', f'NMOMap "{nmo}"', f"SurfaceProperties {surface}"]
    return "MatPBRBasic {\n" + "".join(f" {x}\n" for x in lines) + "}\n"


# Tint times the texture's own linear colour: posts 0.108 0.091 0.072 (old redwood, grey; the
# stock pole fence is 0.091 0.072 0.050), their sawn ends 0.110 0.095 0.077, the wire 0.120
# 0.110 0.100 (stock barbed wire: 0.149), the steel posts 0.092 0.050 0.032.
MATERIALS = {
    "BB_WireFence_Post_01": ("B1B5FE4CE0000301", basic(
        "0.20 0.168 0.132", "{12F7DB7333E60620}" + WOOD + "ST_WoodPlain_Rough_01_BCR.edds",
        "{6E8CE1807D694599}" + WOOD + "ST_WoodPlain_Rough_01_NMO.edds", IS_WOOD, "NormalPower 1.5")),
    "BB_WireFence_End_01": ("B1B5FE4CE0000302", basic(
        "0.31 0.31 0.30", "{38C1CFD352601073}" + WOOD + "ST_Wood_Ends_01_BCR.edds",
        "{001974418B1742ED}" + WOOD + "ST_Wood_Ends_01_NMO.edds", IS_WOOD)),
    "BB_WireFence_Wire_01": ("B1B5FE4CE0000303", basic(
        "0.26 0.24 0.22", "{24821812279D2726}" + METAL + "ST_barb_wire_BCR.edds",
        "{1C5AA380FEEA75B8}" + METAL + "ST_barb_wire_NMO.edds", IS_METAL, "Cull none", "OccludeRain 0",
        "OccludeWetness 0", "NoDecals 1", "AlphaTest 0.25",
        'OpacityMap "{38824F4765623B30}' + METAL + 'ST_barb_wire_A.edds"', metal=1)),
    "BB_WireFence_Steel_01": ("B1B5FE4CE0000304", basic(
        "0.55 0.6 0.7", "{D9F47D76A9247FD3}" + METAL + "ST_Metal_Rust_01_BCR.edds",
        "{E12CC6E470532D4D}" + METAL + "ST_Metal_Rust_01_NMO.edds", IS_METAL)),
}
BASE = "{8D24DF30E947CE31}Prefabs/Structures/Walls/Pole/PoleFence_02/PoleFence_02_Base.et"
# how many of its triangles a level counts for when the engine chooses one: the stock
# 8 m pole fence (1,136 triangles times 250, 50, 30 ...) holds its levels about as far
LOD_FACTORS = "900 250 150 60"


def model(name):
    return f"{{{wf.model_guid(name)}}}{wf.ASSETS}/{name}.xob"


def prefab(name):
    """The game's own light wooden fence with our model: a vehicle breaks it, a soldier
    climbs it, the AI knows both, and the server pays what it paid for the stock piece."""
    rise = next((p[2] for p in wf.PIECES if p[0] == name), 0.0)
    x = 1.5 if name not in (wf.END, wf.BRACE) else 0.0 if name == wf.END else 1.2
    y = round(x * rise, 2)
    return f"""SCR_DestructibleEntity : "{BASE}" {{
 ID "{wf.prefab_guid(name)}"
 components {{
  MeshObject "{{56DE7C8DCD0F4E0A}}" {{
   Object "{model(name)}"
   LODFactors {{
    {LOD_FACTORS}
   }}
  }}
  NavmeshCustomLinkComponent "{{5088C72B466E73FA}}" {{
   LinkType NavmeshJumpLink "{{5088C72B44859B28}}" {{
    "Navmesh setting presets" {{
     NavmeshCustomLinkSetting "{{5C90EA9654F713FE}}" {{
      BeginPoint {x:g} {y:g} 1.5
      EndPoint {x:g} {y:g} -1.5
     }}
    }}
   }}
  }}
 }}
 FirstDestructionPhase SCR_BaseDestructionPhase "{{5A18F297698A2425}}" {{
  m_sPhaseModel "{model(name)}"
 }}
 LastDestructionPhase SCR_BaseDestructionPhase "{{5A18F297606BF928}}" {{
  m_sPhaseModel "{model(wf.BROKEN)}"
 }}
}}
"""


def main():
    for name, (guid, text) in MATERIALS.items():
        path = f"{wf.ASSETS}/Data/{name}.emat"
        write(path, text)
        write(path + ".meta", meta(guid, path, "EMATResourceClass"))
    known = fbximport.materials_in(notches.ADDON)
    for name in wf.NAMES:
        path = f"{wf.ASSETS}/{name}.xob"
        info = fbximport.read(os.path.join(notches.MODELS, path[:-4] + ".fbx"))
        write(path + ".meta", fbximport.meta_text("model", path, wf.model_guid(name), info, known))
        if name != wf.BROKEN:
            path = f"{wf.PREFABS}/{name}.et"
            write(path, prefab(name))
            write(path + ".meta", meta(wf.prefab_guid(name), path, "EntityTemplateResourceClass"))
    print("ready:", all(notches.ready(wf.resource(n)) for n in wf.NAMES[:-1]))


if __name__ == "__main__":
    main()
