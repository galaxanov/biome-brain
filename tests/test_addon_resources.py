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
