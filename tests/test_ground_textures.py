"""Own ground textures (assets/ground, CC0 photos packed by pack.py): what ships and what it is."""
import os
import re
import struct

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GROUND = os.path.join(ROOT, "enfusion", "addon", "Terrains", "BiomeBrain")
DATA = os.path.join(GROUND, "Data")
# linear mean of a texture's colour: our own from pack.py, the game's measured in its files
MEAN = {"BB_DrySand_01": (0.410, 0.376, 0.294), "BB_DampSand_01": (0.229, 0.208, 0.163),
        "BB_GreyRock_01": (0.240, 0.228, 0.192), "BB_RedRock_01": (0.218, 0.158, 0.104),
        "BB_Litter_01": (0.286, 0.201, 0.113), "BB_TrailSoil_01": (0.300, 0.188, 0.113),
        "BB_Gravel_01": (0.294, 0.258, 0.198), "BB_CreekPebbles_01": (0.238, 0.207, 0.155)}
USED_BY = {"BB_Sand_01": "BB_DrySand_01", "BB_WetSand_01": "BB_DampSand_01", "BB_Rock_01": "BB_GreyRock_01",
           "BB_CanyonWall_01": "BB_GreyRock_01", "BB_CutBank_01": "BB_RedRock_01",
           "BB_RedwoodFloor_01": "BB_Litter_01", "BB_RedSoilBare_01": "BB_TrailSoil_01",
           "BB_Shoulder_01": "BB_Gravel_01", "BB_RiverBed_01": "BB_CreekPebbles_01"}


def _emat(name):
    with open(os.path.join(GROUND, name + ".emat"), encoding="utf-8") as f:
        return f.read()


def albedo(name):
    """Linear colour of a material near by: its Color times its texture's mean."""
    t = _emat(name)
    tint = [float(v) for v in re.search(r"^ Color (\S+) (\S+) (\S+) 1$", t, re.M).groups()]
    return np.array(tint) * MEAN[re.search(r'^ BCRMap ".*/(\w+)_BCR\.edds"', t, re.M).group(1)]


def test_each_material_names_its_textures_by_their_own_guid():
    named = set()
    for emat, tex in USED_BY.items():
        for guid, file in re.findall(r'"\{(\w{16})\}Terrains/BiomeBrain/Data/(\w+\.edds)"', _emat(emat)):
            with open(os.path.join(DATA, file + ".meta"), encoding="utf-8") as f:
                assert f'Name "{{{guid}}}Terrains/BiomeBrain/Data/{file}"' in f.read(), (emat, file)
            named.add(file)
        assert f"/{tex}_BCR.edds" in _emat(emat) and f"/{tex}_NHO.edds" in _emat(emat)
    # nothing ships that no material reads, and no source picture ships
    assert {f for f in os.listdir(DATA) if not f.endswith(".meta")} == named


def test_the_textures_are_packed_as_the_games_own():
    """BC7 with every mip: colour as sRGB (99), normal-height-occlusion linear (98); 2K at most, far maps 1K."""
    total = 0
    for f in os.listdir(DATA):
        if not f.endswith(".edds"):
            continue
        with open(os.path.join(DATA, f), "rb") as fh:
            head = fh.read(148)
        h, w = struct.unpack("<2I", head[12:20])
        mips, fmt = struct.unpack("<I", head[28:32])[0], struct.unpack("<I", head[128:132])[0]
        assert fmt == (99 if f.endswith("_BCR.edds") else 98) and w == h and 2 ** (mips - 1) == w, f
        assert w <= (1024 if "_Middle_" in f else 2048), f
        total += os.path.getsize(os.path.join(DATA, f))
    assert total < 55 * 2 ** 20                   # every addon carries them


def test_the_grounds_are_as_bright_as_ground_is():
    """Between wet dark soil and the 0.15 of stock concrete: a tint is judged with its texture."""
    for name in USED_BY:
        a = albedo(name)
        assert 0.02 < a.min() and a.max() < 0.17 and a[0] > a[1] > a[2], (name, a)


def test_every_source_photo_is_credited():
    with open(os.path.join(ROOT, "NOTICE"), encoding="utf-8") as f:
        notice = f.read()
    with open(os.path.join(ROOT, "assets", "ground", "pack.py"), encoding="utf-8") as f:
        photos = set(re.findall(r'(?:src|middle)="(\w+)"', f.read()))
    assert len(photos) == 9 and "CC0" in notice
    assert all(p in notice for p in photos)
