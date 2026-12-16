"""Our own plants (assets/plants): what can be checked without Workbench. Colours within
the game's own brightness, every resource named is real, each level at least a third
lighter than the one before, and the parts carry the names the importer reads."""
import glob
import json
import os
import re

import pytest

from biome_brain import fbximport

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
ADDON = os.path.join(ROOT, "enfusion", "addon")
OWN = "Assets/Vegetation/BiomeBrain"
FBX = sorted(glob.glob(os.path.join(ROOT, "enfusion", "models", OWN, "*", "*.fbx")))
TREES = [f for f in FBX if "SwordFern" not in f]
REF = re.compile(r'"\{([0-9A-F]{16})\}([^"]+)"')
# linear mean of the stock bark colours, measured from the game's files
MEAN = {"bark_tilia_cordata_BCR": (.098, .100, .067), "bark_carpinus_betulus_BCR": (.117, .110, .081)}


def text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def files():
    out = [f for f in glob.glob(os.path.join(ADDON, OWN, "**", "*"), recursive=True) if f.endswith((".emat", ".meta"))]
    out += glob.glob(os.path.join(ADDON, "Prefabs", "Vegetation", "BiomeBrain", "*"))
    return out + glob.glob(os.path.join(ADDON, "Configs", "Clutter", "BiomeBrain", "BB_c_sword_fern*"))


def test_every_resource_is_real():
    stock = json.load(open(os.path.join(ROOT, "tests", "stock_resources.json"), encoding="utf-8"))
    own = {}
    for f in glob.glob(os.path.join(ADDON, "**", "*.meta"), recursive=True):
        guid, path = re.search(r'Name "\{([0-9A-F]{16})\}([^"]+)"', text(f)).groups()
        assert guid not in own, (guid, path, own.get(guid))
        own[guid] = path
        assert os.path.normcase(os.path.join(ADDON, path)) == os.path.normcase(f[:-5])
    seen = 0
    for f in files():
        for guid, path in REF.findall(text(f)):
            assert own.get(guid) == path or stock.get(path) == guid, (os.path.basename(f), guid, path)
            seen += 1
    assert seen > 150


def test_bark_is_no_brighter_than_the_game_s():
    n = 0
    for f in glob.glob(os.path.join(ADDON, OWN, "*", "Data", "*_Bark_*.emat")):
        tint = [float(v) for v in re.search(r"^ Color (\S+) (\S+) (\S+) 1$", text(f), re.M).groups()]
        albedo = [a * b for a, b in zip(tint, MEAN[re.search(r'BCRMap "[^"]*/(\w+)\.edds', text(f)).group(1)])]
        assert max(tint) <= 1 and .02 < max(albedo) < .15, (f, albedo)
        n += 1
    assert n == 2


def triangles(path):
    """{object: triangles} of one .fbx (all faces are triangles)."""
    with open(path, "rb") as f:
        buf = f.read()
    import struct
    wide = struct.unpack_from("<I", buf, 23)[0] >= 7500
    geo, name, link = {}, {}, []
    for top, _p, span in fbximport._nodes(buf, 27, len(buf), wide):
        for kind, p, inner in fbximport._nodes(buf, *span, wide) if top in ("Objects", "Connections") else ():
            if kind == "Geometry":
                for n, q, _s in fbximport._nodes(buf, *inner, wide):
                    if n == "PolygonVertexIndex":
                        geo[p[0]] = q[0][1] // 3
            elif kind == "Model":
                name[p[0]] = p[1].split("\x00")[0]
            elif kind == "C":
                link.append(p[1:3])
    return {name[b]: geo[a] for a, b in link if a in geo and b in name}


@pytest.mark.parametrize("path", FBX, ids=os.path.basename)
def test_levels_and_parts(path):
    stem = os.path.basename(path)[:-4]
    tris, info = triangles(path), fbximport.read(path)
    lods = [tris[f"{stem}_LOD{i}"] for i in range(sum("_LOD" in n for n in tris))]
    assert all(b <= .65 * a for a, b in zip(lods, lods[1:])) and lods[-1] <= 400, lods
    assert lods[0] <= (800 if path not in TREES else 13000)
    for n, q in info["meshes"].items():
        assert all(fbximport.GUID_TAIL.search(m) for m in q["materials"]), q
        assert (q["usage"] == "TreeFireView") == n.startswith("UTM_")
    assert len(lods) == (5 if path in TREES else 4) and (f"UTM_{stem}" in tris) == (path in TREES)
    assert os.path.exists(os.path.join(ADDON, OWN, os.path.basename(os.path.dirname(path)), stem + ".xob.meta"))


def test_all_are_there():
    data = glob.glob(os.path.join(ADDON, OWN, "*", "Data", "*.edds.meta"))
    assert len(data) == 15 and all(os.path.exists(f[:-5]) for f in data)      # made by Workbench from the .tif
    for f in FBX:
        with open(f, "rb") as h:
            assert b"LayerElementColor" in h.read(), f       # the wind weights (plants.py WIND)
    assert len(FBX) == 11 and len(TREES) == 8
