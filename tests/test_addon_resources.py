"""Biome Brain's own Enfusion resources (enfusion/addon): every file ships
with its .meta, so its GUID holds in every addon, and every Biome Brain
"{GUID}path" the plugin or a resource names points at one of them. A wrong
GUID only shows in Workbench (no clutter, a default ocean), so catch it here."""

from __future__ import annotations

import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..", "enfusion")
ADDON = os.path.join(ROOT, "addon")
REF = re.compile(r"""\{([0-9A-F]{16})\}((?:Terrains|Configs)/[^"'\s,]*BiomeBrain/[^"'\s,]+)""")


def _own():
    out = {}
    for d, _dirs, files in os.walk(ADDON):
        for f in files:
            if f.endswith(".meta"):
                continue
            rel = os.path.relpath(os.path.join(d, f), ADDON).replace(os.sep, "/")
            out[rel] = os.path.join(d, f)
    return out


def test_every_own_resource_has_a_meta_naming_it():
    for rel, path in _own().items():
        meta = path + ".meta"
        assert os.path.exists(meta), f"{rel} has no .meta"
        name = re.search(r'Name "\{[0-9A-F]{16}\}([^"]+)"', open(meta, encoding="utf-8").read())
        assert name and name.group(1) == rel, f"{rel}.meta names {name and name.group(1)}"


def test_every_biome_brain_reference_points_at_a_shipped_resource():
    guids = {}
    for rel, path in _own().items():
        g = re.search(r'Name "\{([0-9A-F]{16})\}', open(path + ".meta", encoding="utf-8").read())
        guids[rel] = g.group(1)
    sources = [os.path.join(ROOT, "scripts", "WorkbenchGame", "BiomeBrain", f)
               for f in os.listdir(os.path.join(ROOT, "scripts", "WorkbenchGame", "BiomeBrain"))]
    sources += [os.path.join(ROOT, "tools", f) for f in os.listdir(os.path.join(ROOT, "tools"))
                if f.endswith(".ps1")]
    sources += list(_own().values())
    seen = 0
    for src in sources:
        for guid, rel in REF.findall(open(src, encoding="utf-8", errors="replace").read()):
            seen += 1
            assert rel in guids, f"{os.path.basename(src)} names {rel}, not in enfusion/addon"
            assert guids[rel] == guid, f"{os.path.basename(src)}: {rel} is {{{guids[rel]}}}, not {{{guid}}}"
    assert seen >= 8          # plugin ocean, red soil clutter, clutter chain, surface defaults


def test_chaparral_ground_carries_the_shrub_clutter():
    soil = open(os.path.join(ADDON, "Terrains", "BiomeBrain", "BB_RedSoil_01.emat"), encoding="utf-8").read()
    assert "BB_c_set_Chaparral_01.conf" in soil
    assert re.search(r"SatMapBlend\s+0\.[5-9]", soil)     # far slopes take the photo's brush colour


def test_road_beds_take_the_red_soil_without_the_shrub_clutter():
    # BB_RedSoil_01 under the roads grew chaparral shrubs through the asphalt
    # (seen in the game on Highway 1, 2026-12-11): road beds take a bare copy
    d = os.path.join(ADDON, "Terrains", "BiomeBrain")
    soil = open(os.path.join(d, "BB_RedSoil_01.emat"), encoding="utf-8").read()
    bare = open(os.path.join(d, "BB_RedSoilBare_01.emat"), encoding="utf-8").read()
    assert "ClutterConfig" not in bare and "Data/BB_TrailSoil_01_BCR.edds" in bare      # soil, not leaf mulch
    # all but the near ground (and the tint that keeps its far colour) is the red soil's
    own = ("ClutterConfig", "Color", "BCRMap", "NHOMap", "ScaleUV", "MiddleColor")
    rest = lambda t: [l for l in t.splitlines() if l.split()[0] not in own]
    assert rest(soil) == rest(bare)
    meta = open(os.path.join(d, "BB_RedSoilBare_01.emat.meta"), encoding="utf-8").read()
    guid = re.search(r"\{([0-9A-F]{16})\}Terrains/BiomeBrain/BB_RedSoilBare_01\.emat", meta).group(1)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from biome_brain.profile import load_profile
    for name in ("big-sur", "point-sur-20k"):
        prof = load_profile(os.path.join(root, "profiles", name + ".yaml"))
        bed = prof.output["surface_materials"]["road_bed"] if isinstance(prof.output, dict) else prof.output.surface_materials["road_bed"]
        assert bed == "{%s}Terrains/BiomeBrain/BB_RedSoilBare_01.emat" % guid, name
