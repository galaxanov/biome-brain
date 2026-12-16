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


def test_own_trees_take_the_stock_trees_place(tmp_path):
    import importlib.util
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("own_trees", os.path.join(root, "assets", "plants", "own_trees.py"))
    ot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ot)
    M = ot.MODELS
    for d in ("objects", "handoff"):
        (tmp_path / d).mkdir()
    (tmp_path / "roads.layer").write_text("coords 100 5 100\nPosition 0 0 0\nPosition 0 0 50\n")
    # level at 9 m but for a step down of 4 m east of x = 198
    (tmp_path / "heightmap.asc").write_text("ncols 150\nnrows 150\nxllcorner 0\nyllcorner 0\ncellsize 2\nnodata_value -9999\n"
                                            + (" ".join(["9"] * 100 + ["5"] * 50) + "\n") * 150)
    row = lambda k, x, z, s: f'"{M[k][0]}" {x} 9.00 {z} 40 0 0 {s}'  # noqa: E731
    (tmp_path / "objects" / "canyon.csv").write_text("\n".join([
        "#block 0 0 256 256", row("redwood_3s", 30, 30, "1.00"), row("alder_3s", 102, 120, "1.00"),
        row("ivy_sleeve", 102.3, 120, "0.90"), row("ivy_sleeve", 60, 60, "0.90"), row("alder_2s", 50, 50, "0.50")]) + "\n")
    (tmp_path / "objects" / "trees.csv").write_text(row("redwood_3f", 35, 35, "0.50") + "\n" + row("redwood_3f", 200, 10, "1.00") + "\n" + row("redwood_3s", 199, 30, "1.00") + "\n")
    near_step = tmp_path / "objects" / "trees.csv"
    (tmp_path / "handoff" / "vegetation_outlines.txt").write_text("AREA redwood 3 redwood - 1\n0 0\n9 0\n199 85\n9 9\nAREA riparian 2 x - 0.3\nAREA mixed 2 x - 1\n")
    ot.swap(str(tmp_path))
    c = (tmp_path / "objects" / "canyon.csv").read_text().splitlines()
    assert c[0] == "#block 0 0 256 256" and len(c) == 5
    assert "BB_Redwood_34m_01" in c[1] and c[1].endswith(" 30 9.00 30 40 0 0 0.90")     # 30.5 m high as before
    assert "BB_Alder_01_C" in c[2] or "BB_Alder_01_D" in c[2]                          # upright beside the trail
    assert c[3].startswith('"' + M["ivy_sleeve"][0]) and " 60 " in c[3] and c[4] == row("alder_2s", 50, 50, "0.50")
    t = (tmp_path / "objects" / "trees.csv").read_text().splitlines()
    assert "BB_Redwood_15m_01" in t[0] and t[1] == row("redwood_3f", 200, 10, "1.00")   # far from any redwood: stays
    q = near_step.read_text().splitlines()[2].split()                                  # its foot hangs over the step: it goes down
    assert "BB_Redwood_34m_01" in q[0] and len(q) == 9 and -1.6 < float(q[8]) < -.5
    v = (tmp_path / "handoff" / "vegetation_outlines.txt").read_text()
    assert "AREA redwood_own 3" in v and "AREA riparian_own 2" in v and "AREA mixed 2" in v
    plugin = open(os.path.join(root, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain", "BB_Features.c"), encoding="utf-8").read()
    assert '"redwood_own"' in plugin and '"riparian_own"' in plugin
    for res in [r[0] for r in ot.REDWOOD.values()] + list(ot.ALDER.values()):
        guid, path = res[1:17], res[18:]
        assert guid in open(os.path.join(root, "enfusion", "addon", path + ".meta"), encoding="utf-8").read()
