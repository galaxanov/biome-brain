"""Write src/biome_brain/preview_palette.json: the average colour of every
terrain and grass-blade texture `biome-brain preview` needs, and the colour
lines of the stock materials Write-SurfaceLayers.ps1 paints with.

Reads the installed game's .pak files (read only, nothing downloaded):

    python enfusion/tools/make_preview_palette.py [--game "<Arma Reforger dir>"]

A texture's colour is the mean of its 8x8 mip (BC7, decoded by Pillow),
alpha-weighted for blade textures. Run it again after a game update or when a
Biome Brain material names a texture the palette does not hold (the preview
then prints which).
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import re
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(REPO, "src", "biome_brain", "preview_palette.json")
DEFAULT_GAME = r"C:/Program Files (x86)/Steam/steamapps/common/Arma Reforger"

# the stock materials Write-SurfaceLayers.ps1 can name, and their blades
STOCK_EMATS = [
    "Terrains/Common/Surfaces/Grass_01.emat",
    "Terrains/Common/Surfaces/Grass_03.emat",
    "Terrains/Common/Surfaces/Grass_03_coastal.emat",
    "Terrains/Common/Surfaces/ForestPine_01_Base.emat",
    "Terrains/Common/Surfaces/ForestDeciduous_01_Base.emat",
    "Terrains/Common/Surfaces/Rock_01.emat",
    "Terrains/Common/Surfaces/Crop_Field_01.emat",
    "Terrains/Common/Surfaces/Heather_01.emat",
    "Terrains/Common/Surfaces/BeachGrass_01.emat",
    "Terrains/Common/Surfaces/Dirt_01.emat",
    "Terrains/Common/Surfaces/SeaBed_01.emat",
    "Assets/Clutter/Procedural/cp_grass_01.emat",
    "Assets/Clutter/Procedural/cp_grass_03.emat",
    "Assets/Clutter/Procedural/cp_grass_03_coastal.emat",
    "Assets/Clutter/Procedural/cp_grass_beach.emat",
    "Assets/Clutter/Procedural/cp_MountainGrass_01.emat",
    "Assets/Clutter/Procedural/cp_MountainGrass_01_ForHeather.emat",
    "Assets/Clutter/Procedural/cp_wheat_01.emat",
]
TEXTURE_RE = re.compile(r"(Terrains/Common/Surfaces/Data/[^/]*_BCR\.edds"
                        r"|Assets/Clutter/Procedural/Data/[^/]*_BCR\.edds"
                        r"|Assets/Vegetation/_Polyplanes/polyplane_(wheat|MountainGrass)[^/]*_BCR\.edds)$")


def pak_entries(path):
    f = open(path, "rb")
    off, size = 12, os.path.getsize(path)
    b = b""
    while off < size:
        f.seek(off)
        t = f.read(4)
        n = struct.unpack(">I", f.read(4))[0]
        if t == b"FILE":
            b = f.read(n)
            break
        off += 8 + n
    pos = 0

    def walk(prefix):
        nonlocal pos
        typ = b[pos]
        ln = b[pos + 1]
        name = b[pos + 2:pos + 2 + ln].decode("utf-8", "replace")
        pos += 2 + ln
        if typ == 0:
            cnt = struct.unpack("<I", b[pos:pos + 4])[0]
            pos += 4
            p = prefix + name + "/" if name else prefix
            for _ in range(cnt):
                yield from walk(p)
        else:
            o, c, u = struct.unpack("<III", b[pos:pos + 12])
            comp = b[pos + 18]
            pos += 24
            yield prefix + name, o, c, u, comp
    if b:
        yield from walk("")


def pak_read(path, o, c, u, comp):
    with open(path, "rb") as f:
        f.seek(o)
        d = f.read(c)
    return zlib.decompress(d) if comp else d


def edds_mean(data: bytes, alpha: bool):
    """Mean sRGB colour (0-1) of an .edds texture's 8x8 mip."""
    import numpy as np
    from PIL import Image
    fmt = struct.unpack("<I", data[128:132])[0]
    o = 148
    chunks = []
    while data[o:o + 4] in (b"COPY", b"LZ4 "):
        chunks.append((data[o:o + 4], struct.unpack("<I", data[o + 4:o + 8])[0]))
        o += 8
    pos, mips = o, []
    for t, n in chunks:
        mips.append((t, data[pos:pos + n]))
        pos += n
    big_h, big_w = struct.unpack("<2I", data[12:20])
    n = len(mips)
    pick = None
    for i in range(n):                       # smallest mip first
        lvl = n - 1 - i
        w, h = max(1, big_w >> lvl), max(1, big_h >> lvl)
        if min(w, h) >= 8:
            pick = (i, w, h)
            break
    if pick is None:
        return None
    i, w, h = pick
    t, d = mips[i]
    if t != b"COPY":
        return None
    hdr = (b"DDS " + struct.pack("<7I", 124, 0x1007, h, w, len(d), 0, 1) + b"\0" * 44
           + struct.pack("<2I", 32, 4) + b"DX10" + b"\0" * 20 + struct.pack("<5I", 0x1000, 0, 0, 0, 0))
    dx10 = struct.pack("<5I", fmt, 3, 0, 1, 0)
    im = np.asarray(Image.open(io.BytesIO(hdr + dx10 + d)).convert("RGBA"), float) / 255.0
    px = im.reshape(-1, 4)
    if alpha:
        wgt = px[:, 3]
        if wgt.sum() < 1e-6:
            wgt = np.ones(len(px))
        return [round(float(v), 4) for v in (px[:, :3] * wgt[:, None]).sum(0) / wgt.sum()]
    return [round(float(v), 4) for v in px[:, :3].mean(0)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", default=DEFAULT_GAME)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)
    paks = [p for p in sorted(glob.glob(os.path.join(a.game, "addons", "*", "*.pak")))
            if "shaders" not in p]
    if not paks:
        sys.exit(f"no .pak files under {a.game}/addons")
    emats, textures = {}, {}
    want = set(STOCK_EMATS)
    for pak in paks:
        for name, o, c, u, comp in pak_entries(pak):
            if name in want:
                emats[name] = pak_read(pak, o, c, u, comp).decode("utf-8", "replace")
            elif TEXTURE_RE.search(name):
                blade = name.startswith("Assets/")
                try:
                    m = edds_mean(pak_read(pak, o, c, u, comp), alpha=blade)
                except Exception as e:          # noqa: BLE001 - one texture, keep going
                    print(f"skip {name}: {e}", file=sys.stderr)
                    continue
                if m is not None:
                    textures[name] = m
    out = {"note": "Made by enfusion/tools/make_preview_palette.py from the installed game's "
                   "paks: mean sRGB colour (0-1) of each texture's 8x8 mip (blade textures "
                   "alpha-weighted), and the stock materials' text.",
           "textures": dict(sorted(textures.items())),
           "materials": dict(sorted(emats.items()))}
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1)
    print(f"{a.out}: {len(textures)} textures, {len(emats)} materials "
          f"(missing: {sorted(want - set(emats)) or 'none'})")


if __name__ == "__main__":
    main()
