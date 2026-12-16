"""Writes the text resources of our own plants into enfusion/addon: materials,
prefabs, ground cover configs and the .meta files of these, of the textures
(pack.py) and of the models (plants.py --fbx).

    python assets/plants/write_resources.py

The .tif textures are Workbench's input and are not in git: make.sh puts them beside
the models (enfusion/models, the same folders as in the addon), Workbench makes the
.edds in the addon, beside their .meta here.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))
from biome_brain import fbximport  # noqa: E402

ROOT = os.path.join(HERE, "..", "..", "enfusion")
ADDON, MODELS = os.path.join(ROOT, "addon"), os.path.join(ROOT, "models")
OWN = "Assets/Vegetation/BiomeBrain"
G = "B1B5B7A1C0DE06"
BARKS = "Assets/Vegetation/_Barks/bark_"
# texture sheet: (folder, first GUID of its three maps)
SHEETS = {"BB_Redwood_Spray_01": ("Redwood_01", 0x40), "BB_Redwood_Far_01": ("Redwood_01", 0x43),
          "BB_SwordFern_Frond_01": ("SwordFern_01", 0x46), "BB_Alder_Leaf_01": ("Alder_01", 0x49), "BB_Alder_Far_01": ("Alder_01", 0x4C)}
# Workbench's own settings per kind of texture, as it writes them itself for these suffixes
KINDS = {
    "BCR": ("TextureColorMap", dict(PC="EAB5DE3219F9CBA8", XBOX_ONE="91D862F89991BFBE", XBOX_SERIES="5FEAED1642ECE679",
                                    PS4="12273E1A0928F0C4", PS5="531A0D167B1ABD97", HEADLESS="BEAF5CD0C438676E")),
    "NTC": ("TextureNType", dict(PC="A968DA7F9A1E3A3E", XBOX_ONE="7F6A4D372443A88D", XBOX_SERIES="065D289C7FF8B20D",
                                 PS4="29DF4A6CBBABE916", PS5="DED3C8CA8494EA99", HEADLESS="AFD658E4D0EB5FBC")),
    "A": ("TextureOneChannel", dict(PC="6B149ECE3A72EF45", XBOX_ONE="DC95471339A9BC2B", XBOX_SERIES="C2F053ADC70F3804",
                                    PS4="19FBA5E0ACB1C98E", PS5="EE57BA009CACD0D1", HEADLESS="6866463573917E52")),
}
TRUNK = {"0E8D10D017A0FF0D": "Common/Materials/Game/Tree/tree_picea_abies.gamemat",
         "4B22746945A2EF7C": "Common/Materials/Game/Tree/tree_alnus_glutinosa.gamemat"}


def put(path, text, root=ADDON):
    path = os.path.join(root, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def meta(guid, path, cls):
    others = ("XBOX_ONE", "XBOX_SERIES", "PS4", "PS5", "HEADLESS")
    return (f'MetaFileClass {{\n Name "{{{guid}}}{path}"\n Configurations {{\n  {cls} PC {{\n  }}\n'
            + "".join(f"  {cls} {o} : PC {{\n  }}\n" for o in others) + " }\n}")


def texture_path(name, kind):
    folder, first = SHEETS[name]
    return f"{G}{first + list(KINDS).index(kind):02X}", f"{OWN}/{folder}/Data/{name}_{kind}.edds"


def texture_meta(name, kind):
    guid, path = texture_path(name, kind)
    conf, ids = KINDS[kind]
    return (f'MetaFileClass {{\n Name "{{{guid}}}{path}"\n Configurations {{\n'
            + "".join(f'  TIFFResourceClass {p} : "{{{i}}}Configs/System/ResourceTypes/{p}/{conf}.conf" {{\n  }}\n' for p, i in ids.items())
            + " }\n}")


def maps(name):
    r = {k: "{%s}%s" % texture_path(name, k) for k in KINDS}
    return f' BCRMap "{r["BCR"]}"\n OpacityMap "{r["A"]}"\n NTCMap "{r["NTC"]}"\n'


def bark(tint, colour, normal):
    """A stock bark with its colour turned. The tint multiplies in linear light."""
    return f"""MatPBRTreeTrunk : "{{A68AAB1ACF2741E8}}Assets/Vegetation/_Data/trunk_base.emat" {{
 Color {tint} 1
 CastShadow 1
 ReceiveShadow 1
 SpecularMul 0.5
 DielectricReflectance 0.02
 GlobalAOPower 0.65
 BCRMap "{colour}"
 NormalPower 1.5
 NTCMap "{normal}"
 WindSmoothness 1
 WindObjectScale 0.8
}}
"""


def crown(name, thick=.7, sss=.25, length=.075, extra="", base='"{43AE18CB72CB7084}Assets/Vegetation/_Data/crown_base.emat"', spec=.2, sky="0.261 0.275 0.209", tint=None):
    """Leaves: the values of the game's own spruce and alder, without the shading
    boxes those fit to one tree each (ours share a material between sizes). sky: how
    much of the sky the leaves mirror (SpecularIBL); left out, they turn blue-grey.
    tint multiplies the sheet: measured in the game beside the stock twin at noon."""
    return f"""MatPBRTreeCrown : {base} {{
{f" Color {tint} 1{chr(10)}" if tint else ""} CastShadow 1
 ReceiveShadow 1
 SpecularMul {spec:g}
 SpecularIBL {sky} 1
 DielectricReflectance 0.02
 GlobalAOPower 0.65
{maps(name)} NormalPower 1.5
 WindSmoothness 1
 WindLocalBranchLength {length:g}
 WindObjectScale 0.8
 FadeFaces 0.3
 ThicknessScale {thick:g}
 SSSIndirectionIntensity 0.9
 SSSBackScattering 0.05
 SSSColor {sss:g} {sss:g} {sss:g} 1
 SSSColorMultiply 1
{extra}}}
"""


def far(name, tint=None):
    return f"""MatPBRTreeCrown {{
{f" Color {tint} 1{chr(10)}" if tint else ""} CastShadow 1
 ReceiveShadow 1
 SpecularMul 0
 SpecularIBL 0.196 0.196 0.196 1
 WetnessScale 0
 PorosityScale 0
 DielectricReflectance 0.02
{maps(name)} WindSmoothness 1
 WindObjectScale 0.8
 GeometryAOIntensity 0
 NormalsToCamera 1
 ThicknessScale 0.4
 SSSBackScattering 0.05
 SSSColor 0.157 0.157 0.157 1
 SSSColorMultiply 1
}}
"""


FERN = """ WindStiffness 0.5
 WindLocalBranchSpeed 0.8
 ObstacleFlatteningAffection 0.5
 ObstacleFlatten 1
 ObstaclePerVertex 0
 GeometryAOHeight 0.4
 GeometryAOWidth 0.478
 GeometryAODistance 0.1
 GeometryAOIntensity 0.2
"""
ALDER_TINT = "0.68 0.6 0.46"        # below 1: light shines through nearly every leaf
# name: (folder, GUID, text). Bark: tint x stock mean = 0.093 0.050 0.032 (redwood), 0.108 0.105 0.081 (alder)
MATERIALS = {
    "BB_Redwood_Bark_01": ("Redwood_01", "30", bark("0.95 0.5 0.48", "{401FBBBCAA638213}" + BARKS + "tilia_cordata_BCR.edds",
                                                    "{78C7002E7314D08D}" + BARKS + "tilia_cordata_NMO.edds")),
    "BB_Redwood_Spray_01": ("Redwood_01", "31", crown("BB_Redwood_Spray_01")),
    "BB_Redwood_Far_01": ("Redwood_01", "32", far("BB_Redwood_Far_01")),
    "BB_SwordFern_Frond_01": ("SwordFern_01", "33", crown("BB_SwordFern_Frond_01", thick=.3, sss=.2, tint="0.72 0.66 0.72", length=.005, extra=FERN, spec=.5, sky="0.671 0.708 0.535",
                                                          base='"{554A9EE44921BB14}Assets/Clutter/_Data/crown_clutter_base.emat"')),
    "BB_Alder_Bark_01": ("Alder_01", "34", bark("0.92 0.95 1", "{D8EC74585959AF35}" + BARKS + "carpinus_betulus_BCR.edds",
                                                "{E034CFCA802EFDAB}" + BARKS + "carpinus_betulus_NMO.edds")),
    "BB_Alder_Leaf_01": ("Alder_01", "35", crown("BB_Alder_Leaf_01", sss=.22, tint=ALDER_TINT, length=.1, spec=.5, sky="0.433 0.456 0.346")),
    "BB_Alder_Far_01": ("Alder_01", "36", far("BB_Alder_Far_01", ALDER_TINT)),
}
# The inside of a crown is darker: the game's GeometryAO, an upright box of shade per
# tree (its pine 3f and alder 3s), so each tree has its own child of the leaf material.
# tree: (GUID, leaf material, middle of the crown east / up / north, half its height, its radius)
SHADED = {"BB_Redwood_15m_01": ("37", "BB_Redwood_Spray_01", (0, 7.8, 0), 7.5, 1.6), "BB_Redwood_34m_01": ("38", "BB_Redwood_Spray_01", (0, 21, 0), 13.3, 2.6),
          "BB_Redwood_40m_01": ("39", "BB_Redwood_Spray_01", (0, 26, 0), 14, 3), "BB_Redwood_55m_01": ("3A", "BB_Redwood_Spray_01", (0, 36, 0), 19, 4.4),
          "BB_Alder_01_A": ("3B", "BB_Alder_Leaf_01", (0, 10.9, 0), 6, 5.2), "BB_Alder_01_C": ("3C", "BB_Alder_Leaf_01", (0, 13.1, 0), 6.5, 4.8),
          "BB_Alder_01_D": ("3D", "BB_Alder_Leaf_01", (0, 15.9, 0), 6, 3.8)}         # not B: no box fits the arch
AO = {"Redwood_01": " GeometryAOIntensity 1", "Alder_01": " GeometryAOIntensity 0.5"}      # 1 made the alders too dark in the game
for _tree, (_n, _of, _mid, _high, _wide) in SHADED.items():
    _folder, _g, _t = MATERIALS[_of]
    MATERIALS[_tree.replace("_01", "_Crown_01")] = (_folder, _n, f"""MatPBRTreeCrown : "{{{G}{_g}}}{OWN}/{_folder}/Data/{_of}.emat" {{
 GeometryAOCenter {_mid[0]:g} {_mid[1]:g} {_mid[2]:g}
 GeometryAOHeight {_high:g}
 GeometryAOWidth {_wide:g}
 GeometryAOOffset 0.8
{AO[_folder]}
}}
""")
# name: (folder, number of its model 065x and prefab 066x, parent prefab, height of the leaves, level factors)
CONIFER, LEAFY = "{DFC775FB2F47DF2D}Prefabs/Vegetation/Tree/Tree_Coniferous_Base.et", "{8146D5DE15931232}Prefabs/Vegetation/Tree/Tree_Leafy_Base.et"
TREES = {"BB_Redwood_15m_01": ("Redwood_01", 0, CONIFER, 2), "BB_Redwood_40m_01": ("Redwood_01", 1, CONIFER, 13), "BB_Redwood_34m_01": ("Redwood_01", "A", CONIFER, 9),
         "BB_Redwood_55m_01": ("Redwood_01", 2, CONIFER, 19), "BB_Alder_01_A": ("Alder_01", 3, LEAFY, 7), "BB_Alder_01_B": ("Alder_01", 4, LEAFY, 5),
         "BB_Alder_01_C": ("Alder_01", 5, LEAFY, 9), "BB_Alder_01_D": ("Alder_01", 6, LEAFY, 11)}
LOD_FACTORS = "350 30 6 8 1"                        # the game's own 3s spruce, which has five levels as ours
CLUTTER = {"BB_SwordFern_S_01": (7, .6), "BB_SwordFern_M_01": (8, .75), "BB_SwordFern_L_01": (9, .9)}


def tree(guid, model, parent, leaves):
    """Stands until something far over a tank hits it: a felled redwood needs stump
    and top models of its own, and without them the game would show a pine's."""
    return f"""Tree : "{parent}" {{
 ID "{guid}"
 components {{
  MeshObject "{{66A2B262FF2447EF}}" {{
   Object "{model}"
   LODFactors {{
    {LOD_FACTORS}
   }}
  }}
  RigidBody "{{66A2B262FB4A3A28}}" {{
   ResponseIndex "Normal"
   ModelGeometry 1
   Static 1
  }}
 }}
 MaxHealth 1000000
 DamageThreshold 100000
 FirstDestructionPhase SCR_BaseDestructionPhase "{{5EA30A303A8696D4}}" {{
  m_sPhaseModel "{model}"
 }}
 m_iFoliageHeight {leaves}
}}
"""


def main():
    named = dict(TRUNK)
    for name, (folder, n, text) in MATERIALS.items():
        path = f"{OWN}/{folder}/Data/{name}.emat"
        named[G + n] = path
        put(path, text)
        put(path + ".meta", meta(G + n, path, "EMATResourceClass"))
    for name in SHEETS:
        for kind in KINDS:
            put(texture_path(name, kind)[1] + ".meta", texture_meta(name, kind))
    jobs = [(n, f, k) for n, (f, k, *_r) in TREES.items()] + [(n, "SwordFern_01", k) for n, (k, _o) in CLUTTER.items()]
    for name, folder, k in jobs:
        path, guid = f"{OWN}/{folder}/{name}.xob", f"{G}5{k}"
        fbx = os.path.join(MODELS, path[:-4] + ".fbx")
        if not os.path.exists(fbx):
            print("no model yet:", name)
            continue
        put(path + ".meta", fbximport.meta_text("model", path, guid, fbximport.read(fbx), named))
        ref, own = f"{{{guid}}}{path}", f"{G}6{k}"
        if name in TREES:
            et = f"Prefabs/Vegetation/BiomeBrain/{name}.et"
            put(et, tree(own, ref, *TREES[name][2:]))
        else:
            et = f"Prefabs/Vegetation/BiomeBrain/{name}.et"
            put(et, f'StaticModelEntity : "{{6C98E4E8DE0A7F79}}Prefabs/Vegetation/Plant/Clutter_base.et" {{\n ID "{own}"\n components {{\n'
                    f'  MeshObject "{{60CC826A01ED0B5B}}" {{\n   Object "{ref}"\n  }}\n }}\n}}\n')
            conf = f"Configs/Clutter/BiomeBrain/{name.replace('BB_SwordFern', 'BB_c_sword_fern')}.conf"
            put(conf, f'ClutterConfig {{\n Model "{ref}"\n MinScale 0.85\n MaxScale 1.15\n UseTerrainNormal 1\n ZenithOffset 0\n'
                      f' Overlap {CLUTTER[name][1]:g}\n Density 1\n LodBias 3\n}}\n')
            put(conf + ".meta", meta(f"{G}7{k}", conf, "CONFResourceClass"))
        put(et + ".meta", meta(own, et, "EntityTemplateResourceClass"))
    print(len(MATERIALS), "materials,", 3 * len(SHEETS), "textures,", len(jobs), "models")


if __name__ == "__main__":
    main()
