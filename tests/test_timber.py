"""The footbridge and the cabin's door step (assets/bixby/timber.py): planks as in the
owner's photo, every step low enough to walk, and an import the build does by itself."""
import math
import os
import re
import shutil
import subprocess
import sys

import pytest

from biome_brain import fbximport, notches, prefab_sizes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "assets", "bixby"))
import timber as t                                               # noqa: E402

ASSETS = "Assets/Structures/BiomeBrain/Footbridge_01"
PREFABS = {t.BRIDGE: "{B1B5B7A1C0DE0025}", t.STEP: "{B1B5B7A1C0DE0026}"}
PS = shutil.which("powershell") or shutil.which("pwsh")


def _res(name):
    return f"{PREFABS[name]}Prefabs/Structures/BiomeBrain/{name}.et"


def test_no_step_of_the_bridge_is_over_a_quarter_metre():
    for x in (-0.55, 0, 0.55):
        assert 0 <= -t.ground(t.NEAR, x) <= 0.25                 # bank to planks
        assert t.ground(t.FAR, x) <= 0                           # no earth over the planks
        last_y, last_z = t.TREADS[-1]
        assert 0 <= last_z - t.ground(last_y - t.RUN, x) <= 0.15  # last tread to the bank
        for y, z in t.TREADS:
            assert z > t.ground(y - t.RUN, x)
    tops = [0.0] + [z for _y, z in t.TREADS]
    assert all(0.1 < b - a <= 0.2 for a, b in zip(tops, tops[1:]))


def test_the_walked_body_is_one_line_from_bank_to_bank():
    line = t.walk()
    assert all(a[0] > b[0] for a, b in zip(line, line[1:]))
    assert all(abs(math.degrees(math.atan2(b[1] - a[1], a[0] - b[0]))) < 36 for a, b in zip(line, line[1:]))
    assert line[0][1] < t.ground(line[0][0]) and line[-1][1] < t.ground(line[-1][0])      # both ends in the ground


def test_planks_lie_across_and_no_two_are_alike():
    p = t.planks(0)
    assert all(a > 2 * b for _c, (a, b, _h), *_ in p)            # longer across than along
    assert len({(round(q[1][0], 3), round(q[1][1], 3)) for q in p}) > 0.95 * len(p)
    edge = [(c[1] + h[1], c[1] - h[1]) for c, h, *_ in p]
    assert all(0.005 < a[1] - b[0] < 0.03 for a, b in zip(edge, edge[1:]))
    posts = t.posts()
    assert min(abs(q[0][0]) - q[1][0] for q in posts) > max(c[1][0] for c in p[:3])       # clear of the planks


@pytest.mark.parametrize("name, parts", [(t.BRIDGE, t.bridge), (t.STEP, t.step)])
def test_the_files_the_build_imports_from(name, parts):
    assert prefab_sizes.MEASURED[_res(name)] == pytest.approx(t.size(parts(0)), abs=0.011)
    assert notches.ready(_res(name))
    info = fbximport.read(os.path.join(notches.MODELS, ASSETS, name + ".fbx"))
    assert fbximport.choose(info) == "model"
    assert info["meshes"][f"UTM_{name}"]["usage"] == "Building"
    meta = open(os.path.join(notches.ADDON, ASSETS, name + ".xob.meta"), encoding="utf-8").read()
    for m in info["meshes"][f"{name}_LOD0"]["materials"]:
        guid = re.search(rf'SourceMaterial "{m}"\s+AssignedMaterial "\{{([0-9A-F]{{16}})\}}([^"]+)"', meta)
        assert m.endswith(guid.group(1)) and os.path.exists(os.path.join(notches.ADDON, guid.group(2)))
    model = re.search(r'Name "(\{[0-9A-F]{16}\}[^"]+)"', meta).group(1)
    assert f'Object "{model}"' in open(os.path.join(notches.ADDON, _res(name)[18:]), encoding="utf-8").read()


def test_a_model_that_waits_for_its_import_counts_as_ready(tmp_path):
    a = tmp_path / "addon"
    (a / "Prefabs" / "BiomeBrain").mkdir(parents=True)
    (a / "Assets" / "BiomeBrain").mkdir(parents=True)
    (tmp_path / "models" / "Assets" / "BiomeBrain").mkdir(parents=True)
    (a / "Prefabs" / "BiomeBrain" / "T.et").write_text('Object "{0123456789ABCDEF}Assets/BiomeBrain/T.xob"')
    res = "{0123456789ABCDE0}Prefabs/BiomeBrain/T.et"
    (tmp_path / "models" / "Assets" / "BiomeBrain" / "T.fbx").write_bytes(b"x")
    assert not notches.ready(res, str(a))                        # no .meta: Workbench would ask
    (a / "Assets" / "BiomeBrain" / "T.xob.meta").write_text("x")
    assert notches.ready(res, str(a))


@pytest.mark.skipif(PS is None, reason="needs PowerShell")
def test_the_build_has_workbench_make_the_models(tmp_path):
    models, addon = tmp_path / "models", tmp_path / "addon"
    for d in (models / "A", addon / "A"):
        d.mkdir(parents=True)
    for n in ("New", "Old", "Bad", "NoMeta"):
        (models / "A" / f"{n}.fbx").write_bytes(b"x")
        if n != "NoMeta":
            (addon / "A" / f"{n}.xob.meta").write_text("m")
    for n in ("Old", "Bad"):
        (addon / "A" / f"{n}.xob").write_bytes(b"old")
        os.utime(addon / "A" / f"{n}.xob", (1e9, 1e9))
    script = os.path.join(ROOT, "enfusion", "tools", "OwnModels.ps1")
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", f"""
$ErrorActionPreference = 'Stop'
. '{script}'
$script:n = 0
Import-BBOwnModels '{models}' '{addon}' {{ param($fn, $p)
    if ($fn -ne 'BB_ImportSource' -or -not (Test-Path $p.AbsPath)) {{ throw 'wrong call' }}
    if ($p.OutPath -match 'Bad') {{ throw 'BB_ImportSource : ERROR: broken' }}
    $script:n++; if ($script:n -eq 1) {{ return 'ERROR: Workbench does not see it yet' }}
    Set-Content $p.OutPath 'new'; 'ok'
}} 10"""], capture_output=True, text=True, timeout=120)
    out = r.stdout.splitlines()
    assert r.returncode == 0, r.stderr
    assert "New: made from its .fbx" in out and "Old: made from its .fbx" in out
    assert any(s.startswith("WARNING: Bad: the model already in the addon stays") for s in out)
    assert any(s.startswith("WARNING: NoMeta: no model") for s in out)
    assert (addon / "A" / "Old.xob").read_text().strip() == "new" and (addon / "A" / "Bad.xob").read_bytes() == b"old"
    assert not (addon / "A" / "NoMeta.fbx").exists()             # never shown to Workbench without its .meta
    build = open(os.path.join(ROOT, "enfusion", "tools", "Build-EnfusionMap.ps1"), encoding="utf-8").read()
    assert build.index("BB_RegisterResource") < build.index("Import-BBOwnModels $ownModels") < build.index("if ($imported) {")
