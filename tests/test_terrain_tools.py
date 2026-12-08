"""The offline Enfusion terrain tools on a small 2 m terrain: the addon factory,
the height writer's clamp and the ground-paint writer. Run in Windows
PowerShell; skipped where there is none."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess

import numpy as np
import pytest
from PIL import Image

from biome_brain import rio

PS = shutil.which("powershell")
TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools"))
FLOOR = -204.78125


@pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
def test_2m_terrain_clamps_the_sea_floor_and_paints(tmp_path):
    n = 128
    heights = np.full((n, n), 50.0)
    heights[:, :32] = -450.0                       # deeper than a terrain can hold
    asc = tmp_path / "heightmap.asc"
    with open(asc, "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\n"
                "NODATA_value -9999\n")
        for row in heights:
            f.write(" ".join(f"{v:g}" for v in row) + "\n")
    hand = tmp_path / "handoff"
    hand.mkdir()
    rock = np.zeros((n, n), np.uint8)
    rock[:, n // 2:] = 255                         # east half rock on a grass base
    Image.fromarray(np.full((n, n), 255, np.uint8)).save(hand / "surface_grass.png")
    Image.fromarray(rock).save(hand / "surface_rock.png")
    layers = [{"order": i, "surface": s, "mask": f"surface_{s}.png",
               "material_prefab": "{%016X}Terrains/Common/Surfaces/%s.emat" % (i + 1, s)}
              for i, s in enumerate(("grass", "rock"))]
    (hand / "surface_layers.json").write_text(json.dumps({"layers": layers}))

    addon, terr = tmp_path / "addon", tmp_path / "addon" / "Terrain"
    script = f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -Cells {n} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{asc}' -TerrainDir '{terr}' -NoBackup
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{hand}'
"""
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert "2 m cells" in r.stdout and "cell 2 m" in r.stdout

    head = (terr / "Terrain.terr").read_bytes()
    assert struct.unpack_from("<f", head, 48)[0] == 2.0
    assert b"rock.emat" in head and b"SeaBed_01.emat" in head
    floats = np.frombuffer((terr / ".EditorData" / "Terrain_0.bterr").read_bytes(),
                           "<f4", count=129 * 129, offset=32)
    shorts = np.frombuffer((terr / ".Data" / "Terrain_0.ttile").read_bytes(),
                           "<u2", count=129 * 129, offset=32)
    assert floats.min() == FLOOR and floats.max() == 50.0       # editor heights
    assert FLOOR + shorts.min() * 0.03125 == FLOOR              # game tiles agree
    assert (terr / ".Data" / "Terrain_0_layer.edds").stat().st_size > 256 * 256 * 4
    # what the headless import checks instead of reading heightmap.asc: the file's
    # own heights (not the clamped ones) at SW, SE, NW, NE and the centre
    assert (tmp_path / "heights_check.txt").read_text().splitlines() == [
        "ncols 128", "nrows 128", "cellsize 2",
        "height -450 2 2", "height 50 125 2", "height -450 2 125",
        "height 50 125 125", "height 50 64 64"]


def test_open_png_reads_our_own_masks_past_pillows_guard(tmp_path, monkeypatch):
    p = tmp_path / "mask.png"
    Image.fromarray(np.zeros((20, 20), np.uint8)).save(p)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)      # as if the map were huge
    with pytest.raises(Image.DecompressionBombError):
        Image.open(p)
    with rio.open_png(str(p)) as im:
        assert im.size == (20, 20)
    assert Image.MAX_IMAGE_PIXELS == 10                     # the guard is back
