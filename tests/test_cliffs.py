"""The Bixby cliff pieces: their files name each other, and nothing places them yet."""
import glob
import json
import os
import re

from biome_brain import fbximport
from biome_brain.prefab_sizes import MEASURED

REPO = os.path.join(os.path.dirname(__file__), "..")
ADDON = os.path.join(REPO, "enfusion", "addon")
A, P = "Assets/Rocks/BiomeBrain/BixbyCliff_01", "Prefabs/Rocks/BiomeBrain/BixbyCliff_01"
with open(os.path.join(REPO, "assets", "bixby", "cliff_guids.json")) as f:
    NAMES = json.load(f)


def text(path):
    with open(os.path.join(ADDON, path), encoding="utf-8") as f:
        return f.read()


def ref_of(path):
    return re.search(r'Name "(\{[0-9A-F]{16}\}[^"]+)"', text(path + ".meta")).group(1)


def test_each_piece_has_model_materials_and_prefab():
    for name, ((near, g), (far, gf)) in NAMES.items():
        info = fbximport.read(os.path.join(REPO, "enfusion", "models", A, name + ".fbx"))
        assert {f"{near}_{g}", f"{far}_{gf}"} <= set(info["materials"])
        meshes = " ".join(info["meshes"])
        assert all(f"{name}_LOD{i}" in meshes for i in range(4)) and f"UTM_{name}" in meshes
        et = text(f"{P}/{name}.et")
        assert f'Object "{ref_of(f"{A}/{name}.xob")}"' in et
        assert ref_of(f"{P}/{name}.et") in MEASURED
        meta = text(f"{A}/{name}.xob.meta")
        assert ref_of(f"{A}/Data/{near}.emat") in meta and ref_of(f"{A}/Data/{far}.emat") in meta


def test_materials_name_their_textures_and_never_brighten():
    for name in NAMES:
        for tail, maps in (("", ("NMO", "MASK", "MCR")), ("_Far", ("Far_BCR",))):
            t = text(f"{A}/Data/{name}{tail}.emat")
            for m in maps:
                assert ref_of(f"{A}/Data/{name}_{m}.edds") in t
            for c in re.findall(r"Color(?:_\d)? ([\d.]+ [\d.]+ [\d.]+) 1", t):
                assert max(map(float, c.split())) <= 1


def test_the_proposed_rows_are_the_ones_on_this_branch():
    def rows(*p):
        with open(os.path.join(REPO, *p), encoding="utf-8") as f:
            return [x for x in f.read().splitlines() if x and not x.startswith("#")]
    on = rows("placements", "point-sur-20k", "bixby-cliffs.csv")
    assert on == rows("assets", "bixby", "proposed-bixby-cliffs.csv") and len(on) == 14
