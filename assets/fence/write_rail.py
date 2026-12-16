"""Writes the text resources of the guard rail on wooden posts into enfusion/addon, as
write_fence.py does for the fence (its post and end materials are used here too).

    python assets/fence/write_rail.py

Run it after build_rail.py; `python scripts/measure_feet.py` only when a size in
src/biome_brain/woodrail.py changed.
"""
import os

from write_fence import IS_METAL, METAL, basic, fbximport, meta, notches, write
from biome_brain import woodrail as wr

# Dull galvanized steel, 0.145 0.147 0.149 in all: at the top of what the game's own materials have
STEEL = basic("0.34 0.345 0.35", "{6E3195AD6C06CB70}" + METAL + "ST_Metal_Galv_01_BCR.edds",
              "{56E92E3FB57199EE}" + METAL + "ST_Metal_Galv_01_NMO.edds", IS_METAL, "Cull none", metal=1)
BASE = "{974224D8D3A81ABD}Prefabs/Structures/Walls/Crashbarrier/CrashBarrier_01/CrashBarrier_01_Base.et"
LOD_FACTORS = "1000 250 100 40"


def model(name):
    return f"{{{wr.model_guid(name)}}}{wr.ASSETS}/{name}.xob"


def prefab(name):
    """The game's own crash barrier with our model: as strong, no more to the server,
    and bent (not gone) when something heavy has hit it."""
    x = dict(wr.PIECES).get(name, wr.END_M) / 2
    return f"""SCR_DestructibleEntity : "{BASE}" {{
 ID "{wr.prefab_guid(name)}"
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
      BeginPoint {x:g} 0 1.5
      EndPoint {x:g} 0 -1.5
     }}
    }}
   }}
  }}
 }}
 FirstDestructionPhase SCR_BaseDestructionPhase "{{5A18F297698A2425}}" {{
  m_sPhaseModel "{model(name)}"
 }}
 DamagePhases {{
  SCR_BaseDestructionPhase "{{5AC4C7A264D329AF}}" {{
   m_sPhaseModel "{model(name + '_dst')}"
  }}
 }}
}}
"""


def main():
    path = f"{wr.ASSETS}/Data/BB_GuardRail_Steel_01.emat"
    write(path, STEEL)
    write(path + ".meta", meta("B1B5FE4CE0000601", path, "EMATResourceClass"))
    known = fbximport.materials_in(notches.ADDON)
    for name in wr.NAMES:
        path = f"{wr.ASSETS}/{name}.xob"
        info = fbximport.read(os.path.join(notches.MODELS, path[:-4] + ".fbx"))
        write(path + ".meta", fbximport.meta_text("model", path, wr.model_guid(name), info, known))
        if name in wr.PLACED:
            path = f"{wr.PREFABS}/{name}.et"
            write(path, prefab(name))
            write(path + ".meta", meta(wr.prefab_guid(name), path, "EntityTemplateResourceClass"))
    print("ready:", all(notches.ready(wr.resource(n)) for n in wr.PLACED))


if __name__ == "__main__":
    main()
