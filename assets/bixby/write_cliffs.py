"""Textures, materials and prefabs of the Bixby cliff pieces (build_cliffs.py).

    python assets/bixby/write_cliffs.py --from DIR [--tif DIR]

--from: the folder build_cliffs.py wrote its .npz and .json to. --tif: where
the packed .tif files go, Workbench's input; git gets the .edds it makes of
them. Without --tif only the text files are written.

The materials are laid out as the game's own granite: MatPBRMulti with tiling
layers on the first texture set and the piece's own maps on the second
  _NMO   normal (green down), occlusion
  _MASK  red: red-brown earth, green: wet dark foot, blue: algae or lichen
  _MCR   large colour (0.5 changes nothing, less is darker, over it burns out), roughness
and one flat material with its own small colour map for the last level.

Another rock texture: put its two maps into TEX and name it in ROCK. A texture
of ours that is not in the addon yet is passed over for the next in the list.
"""
import argparse
import json
import os
import sys

from write_resources import REPO, meta, write

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(REPO, "enfusion", "addon")
ASSETS = "Assets/Rocks/BiomeBrain/BixbyCliff_01"
PREFABS = "Prefabs/Rocks/BiomeBrain/BixbyCliff_01"
GRANITE, GROUND = "Assets/Rocks/Granite/Data/", "Terrains/Common/Surfaces/Data/"
OURS = "Terrains/BiomeBrain/Data/"
# colour map, normal map, mean colour (linear), width of one tile in metres
TEX = {
    "GreyRock": ("{}" + OURS + "BB_GreyRock_01_BCR.edds", "{}" + OURS + "BB_GreyRock_01_NHO.edds", (0.234, 0.225, 0.196), 4.0),
    "Granite_04": ("{808840ED6C676545}" + GRANITE + "Granite_04_BCR.edds", "{B850FB7FB51037DB}" + GRANITE + "Granite_04_NMO.edds", (0.158, 0.156, 0.145), 2.0),
    "Granite_05": ("{7E8800A899350909}" + GRANITE + "Granite_05_BCR.edds", "{4650BB3A40425B97}" + GRANITE + "Granite_05_NMO.edds", (0.146, 0.142, 0.132), 2.0),
    "Moss": ("{6927291AAAA083F0}" + GRANITE + "Granite_moss_01_BCR.edds", "{51FF928873D7D16E}" + GRANITE + "Granite_moss_01_NMO.edds", (0.080, 0.086, 0.040), 1.5),
    "Soil": ("{C1B825901DFF5ACA}" + GRANITE + "Granite_08_BCR.edds", "{F9609E02C4880854}" + GRANITE + "Granite_08_NMO.edds", (0.128, 0.123, 0.113), 2.0),
}
ROCK = ("GreyRock", "Granite_04")        # the first that is there
WET = ("GreyRock", "Granite_05")
EDGE = "{EDBC56194C78A396}" + GRANITE + "Granite_05_MASK.edds"     # frays the layers into each other
# the colours aimed at (linear albedo). DRY is measured: beside the rock ground (BB_Rock_01 with
# BB_GreyRock_01) in the game, the same at noon, in the evening and in mist
DRY, EARTH, DARK, GREEN = (0.097, 0.091, 0.089), (0.080, 0.057, 0.043), (0.025, 0.024, 0.023), (0.045, 0.048, 0.036)
BIG = 0.41                               # mean of the large colour map: the game doubles it, and burns to white over 0.5
TILE_M = 3.0                             # metres of one unit of the first texture set (build_cliffs.py)
LOD = "20 10 3 1"
KIND = {"BCR": "TextureColorMap", "NMO": "TextureNType", "MASK": "TextureMask", "MCR": "TextureMCRMap"}


def guid_of(path):
    """The GUID in the .meta of a file of our addon, or None."""
    import re
    try:
        with open(os.path.join(ADDON, path + ".meta"), encoding="utf-8") as f:
            return re.search(r'Name "\{([0-9A-F]{16})\}', f.read()).group(1)
    except OSError:
        return None


def texture(names):
    """The first texture of the list that exists: (colour, normal, mean, tile)."""
    for n in names if isinstance(names, tuple) else (names,):
        c, k, mean, tile = TEX[n]
        if not c.startswith("{}"):
            return c, k, mean, tile
        gc, gk = guid_of(c[2:]), guid_of(k[2:])
        if gc and gk and os.path.exists(os.path.join(ADDON, c[2:])):
            return "{" + gc + "}" + c[2:], "{" + gk + "}" + k[2:], mean, tile
    raise SystemExit(f"no texture of {names}")


def near(name, number):
    from biome_brain.fbximport import guid_for

    def own(k):
        p = f"{ASSETS}/Data/{name}_{k}.edds"
        return f'"{{{guid_for(p)}}}{p}"'
    out = ["Color 1 1 1 1", 'SurfaceProperties "{D745FD8FC67DB26A}Common/Materials/Game/stone.gamemat"',
           "Specular 0.706 0.706 0.706 1", "RoughnessScale 1", "MetalnessScale 0", "DielectricReflectance 0.03",
           "CavityFromAO 0.5", "OverlayWhitePower 0.1", f"GlobalMCRMap {own('MCR')}", 'UVSrcGlobalMaps "UV set 2"', f"MaskMap {own('MASK')}",
           "NormalPower 1", f"GlobalNMOMap {own('NMO')}", 'UVSrcGlobNormal "UV set 2"']
    layers = ((ROCK, DRY, 1.05, 0), (("Soil",), EARTH, 1.25, 1), (WET, DARK, 0.5, 0), (("Moss",), GREEN, 1.0, 1))
    for i, (tex, aim, rough, fray) in reversed(list(enumerate(layers, 1))):
        c, n, mean, tile = texture(tex)
        if i > 1:
            out.append(f"Enabled_{i} 1")
        out += [f"Color_{i} " + " ".join(f"{a / m / (2 * BIG):.3f}" for a, m in zip(aim, mean)) + " 1",
                f'BCR_{i} "{c}"', f'NMO_{i} "{n}"']
        if fray:
            out += [f"MaskSharpness_{i} 2", f'Mask_{i} "{EDGE}"']
        out += [f'UVTransform_{i} MatUVTransform "{{B1B5B7A1C0D{i}{number:04X}}}" {{', f" TilingU {TILE_M / tile:g}",
                f" TilingV {TILE_M / tile:g}", "}", f"DetNormal_{i} 1.2", f"Roughness_{i} {rough:g}", f"Metalness_{i} 0"]
    return "MatPBRMulti {\n" + "".join(f" {x}\n" for x in out) + "}\n"


def far(name):
    from biome_brain.fbximport import guid_for
    p = [f"{ASSETS}/Data/{name}_{k}.edds" for k in ("Far_BCR", "NMO")]
    return ('MatPBRBasic {\n Color 1 1 1 1\n RoughnessScale 1\n MetalnessScale 0\n'
            f' BCRMap "{{{guid_for(p[0])}}}{p[0]}"\n'
            ' SurfaceProperties "{D745FD8FC67DB26A}Common/Materials/Game/stone.gamemat"\n}\n')


def texture_meta(path):
    from biome_brain.fbximport import guid_for
    with open(os.path.join(HERE, "texture_import.json")) as f:
        conf = json.load(f)
    kind = KIND[path.rsplit("_", 1)[1][:-5]]
    out = [f'MetaFileClass {{\n Name "{{{guid_for(path)}}}{path}"\n Configurations {{\n']
    for p in ("PC", "XBOX_ONE", "XBOX_SERIES", "PS4", "PS5", "HEADLESS"):
        out.append(f'  TIFFResourceClass {p} : "{{{conf[kind][p]}}}Configs/System/ResourceTypes/{p}/{kind}.conf" {{\n  }}\n')
    return "".join(out) + " }\n}"


def prefab(name, guid):
    from biome_brain.fbximport import guid_for
    xob = f"{ASSETS}/{name}.xob"
    return f"""SCR_IndestructibleEnvironmentalEntity : "{{B94DDC61F0B7F9D7}}Prefabs/Rocks/Rock_Base.et" {{
 ID "{guid}"
 components {{
  MeshObject "{{BB0C0DE0{guid[8:]}}}" {{
   Object "{{{guid_for(xob)}}}{xob}"
   LODFactors {{
    {LOD}
   }}
  }}
  RigidBody "{{BB0C0DE1{guid[8:]}}}" {{
   ModelGeometry 1
   Static 1
  }}
 }}
 Flags 0x10503 0x80000
}}
"""


def srgb(v):
    import numpy as np
    v = np.clip(v, 0, 1)
    return np.where(v <= .0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - .055)


def half(a, size):
    k = a.shape[0] // size
    return a if k <= 1 else a[:size * k, :size * k].reshape(size, k, size, k, -1).mean((1, 3))


def pack(name, src, out):
    """The four .tif files of a piece."""
    import numpy as np
    from PIL import Image
    z = np.load(os.path.join(src, name + ".npz"))
    n, ao, mask = (z[k].astype("float32")[..., :3] for k in ("normal", "ao", "mask"))
    empty = ao.max(-1) < 0.01                                    # no rock on this bit of the map
    ao[empty] = 0.8, 0.5, 0.5
    ones = np.ones((*n.shape[:2], 1), "float32")

    def save(kind, a, size):
        a = half(np.concatenate(a, -1), size)
        Image.fromarray((np.clip(a, 0, 1) * 255 + .5).astype("uint8"), "RGBA").save(
            os.path.join(out, f"{name}_{kind}.tif"), compression="tiff_lzw")
    shade, tone, rust = ao[..., :1], ao[..., 1:2], ao[..., 2:3]
    save("NMO", (n[..., :1], 1 - n[..., 1:2], 0 * ones, shade), 1024)
    save("MASK", (mask, ones), 512)
    # the streaks: lighter and darker bands, some of them rusty
    big = BIG * (1 + 0.55 * (tone - 0.5)) * (0.84 + 0.16 * shade)
    warm = (rust - 0.5) * (1 - mask[..., 1:2])
    big = np.minimum(np.concatenate([big * (1 + .22 * warm), big, big * (1 - .30 * warm)], -1), 0.5)
    rough = 0.88 - 0.40 * mask[..., 1:2]
    save("MCR", (big, rough), 512)
    c = np.array(DRY) * ones
    for i, aim in enumerate((EARTH, DARK, GREEN)):
        c = c * (1 - mask[..., i:i + 1]) + np.array(aim) * mask[..., i:i + 1]
    c = c * 2 * big * (0.45 + 0.55 * shade)
    save("Far_BCR", (srgb(c), rough), 256)


def main():
    from biome_brain import fbximport, notches
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src")
    ap.add_argument("--tif")
    a = ap.parse_args()
    with open(os.path.join(HERE, "cliff_guids.json")) as f:
        names = json.load(f)
    done = []
    for i, (name, ((_n, g_near), (_f, g_far))) in enumerate(names.items()):
        fbx = os.path.join(notches.MODELS, ASSETS, name + ".fbx")
        if not os.path.exists(fbx):
            continue
        for tail, g, text in (("", g_near, near(name, i + 1)), ("_Far", g_far, far(name))):
            path = f"{ASSETS}/Data/{name}{tail}.emat"
            write(path, text)
            write(path + ".meta", meta(g, path, "EMATResourceClass"))
        for k in ("NMO", "MASK", "MCR", "Far_BCR"):
            path = f"{ASSETS}/Data/{name}_{k}.edds"
            write(path + ".meta", texture_meta(path))
        path = f"{ASSETS}/{name}.xob"
        info = fbximport.read(fbx)
        write(path + ".meta", fbximport.meta_text("model", path, fbximport.guid_for(path), info, fbximport.materials_in(ADDON)))
        guid = f"B1B5B7A1C0DE03{0x30 + i:02X}"
        path = f"{PREFABS}/{name}.et"
        write(path, prefab(name, guid))
        write(path + ".meta", meta(guid, path, "EntityTemplateResourceClass"))
        if a.src and a.tif:
            os.makedirs(a.tif, exist_ok=True)
            pack(name, a.src, a.tif)
        done.append(f"{{{guid}}}{path}")
    print("\n".join(done))


if __name__ == "__main__":
    sys.exit(main())
