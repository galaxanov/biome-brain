"""The ground-paint writer (Write-SurfaceLayers.ps1) works a tile row at a time."""

from __future__ import annotations

import json
import os
import shutil

import numpy as np
import pytest

from biome_brain import enfusion as E

PS = shutil.which("powershell")
TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "enfusion", "tools"))


@pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
@pytest.mark.parametrize("mask_px, surface, reach", [(256, "rock", 3), (100, "rock", 3), (256, "riverbed", 1),
                                                     (256, "shoulder", 1)])
def test_the_paint_is_the_whole_maps_across_tile_rows(tmp_path, mask_px, surface, reach):
    # the writer works out one tile row of each layer at a time; the weights it
    # writes are those of the whole layer resampled and blurred in one piece,
    # also at the seam between two tile rows and at the map's edges. Loose stones
    # (creek pebbles, shoulder gravel) are softened over 1 pixel, the rest over 3
    import subprocess
    from PIL import Image
    n = 256                                           # 2 x 2 tiles of 128 cells
    asc = tmp_path / "heightmap.asc"
    with open(asc, "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\nNODATA_value -9999\n")
        for _ in range(n):
            f.write(" ".join(["50"] * n) + "\n")
    hand = tmp_path / "handoff"; hand.mkdir()
    rng = np.random.default_rng(5)
    mask = np.where(rng.random((mask_px, mask_px)) < 0.4, 255, 0).astype(np.uint8)
    mask[:, 0] = 255; mask[0] = 255                   # something on the edges
    Image.fromarray(np.zeros_like(mask)).save(hand / "surface_grass.png")
    Image.fromarray(mask).save(hand / f"surface_{surface}.png")
    (hand / "surface_layers.json").write_text(json.dumps({"layers": [
        {"order": i, "surface": s, "mask": f"surface_{s}.png", "gray": 100, "material_prefab": ""}
        for i, s in enumerate(("grass", surface))]}))
    addon, terr = tmp_path / "addon", tmp_path / "addon" / "Terrain"
    script = f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -Cells {n} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{asc}' -TerrainDir '{terr}' -NoBackup
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{hand}'
"""
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    size = 512                                        # 256 layer pixels per tile
    at = np.arange(size)
    g = mask.astype(float)

    def axis(p):
        i = np.clip(np.floor(p).astype(int), 0, mask_px - 2)
        return i, np.clip(p - i, 0, 1)
    ix, fx = axis((at + 0.5) * mask_px / size - 0.5)
    iy, fy = axis((size - 1 - at + 0.5) * mask_px / size - 0.5)
    fy = fy[:, None]
    up = g[iy] * (1 - fy) + g[iy + 1] * fy
    whole = np.rint(up[:, ix] * (1 - fx) + up[:, ix + 1] * fx).astype(int)
    for ax in (1, 0):
        pad = np.pad(whole, [(reach, reach) if a == ax else (0, 0) for a in (0, 1)], mode="edge")
        n = 2 * reach + 1
        whole = (sum(np.take(pad, at + i, axis=ax) for i in range(n)) + n // 2) // n
    got = np.zeros((size, size), int)
    for tz in range(2):
        for tx in range(2):
            raw = (terr / ".Data" / f"Terrain_{tz * 2 + tx}_layer.edds").read_bytes()[-256 * 256 * 4:]
            got[tz * 256:tz * 256 + 256, tx * 256:tx * 256 + 256] = \
                np.frombuffer(raw, np.uint8).reshape(256, 256, 4)[:, :, 0]
    assert whole.min() < 60 < 200 < whole.max()
    assert np.abs(got - whole).max() <= 1             # rounding of half values
