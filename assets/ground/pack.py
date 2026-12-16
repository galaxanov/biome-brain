"""Pack CC0 photo textures into the maps an Enfusion terrain material reads.

    python -I assets/ground/pack.py <source folder> <output folder> [name ...]

Layout, read from the game's own files (Terrains/Common/Surfaces/Data) and Enfusion
Blender Tools' texture formats:
  <name>_BCR          colour in sRGB, alpha = roughness (2048)
  <name>_NHO          normal X, normal Y (DirectX, green down), height, occlusion; linear (2048)
  <name>_Middle_BCR   the same two for the far pattern, 1024 at most
  <name>_Middle_NHO
Workbench picks compression and colour space from the suffix. The .tif files are only
its input: put them in an addon's Terrains/BiomeBrain/Data, let Workbench import them
(BB_RegisterResource) and copy the .edds and .edds.meta back; keep the .meta, it holds
the GUID the materials name. Sources and licences (CC0): NOTICE.

The colour is graded to a hue measured in our own photos and to a fixed mean, so the
material's Color sets the brightness alone.
"""
import glob
import os
import sys

import numpy as np
from PIL import Image

# hue: mean linear R:G:B. contrast: 1 keeps the photo's. chroma: how much of the photo's
# own colour differences stay. normal: strength of the bumps. rough: mean roughness (left
# out: the photo's). size, nho: pixels of the two near maps. relief: share of the height and
# occlusion that stays (the game blends two grounds by height: rough sand breaks into
# islands at the waterline). middle: the photo of the far pattern (left out: the material
# keeps a stock one); soft: its blur. Tile sizes are in the .emat files.
TEXTURES = {
    # smooth and buff-grey; the photo's wind ripples are nearly taken out (Bixby's sand has none)
    "BB_DrySand_01": dict(src="Ground055L", hue=(1.09, 1, 0.78), mean=0.36, contrast=0.7, chroma=0.3, normal=0.10,
                          rough=0.86, relief=0.30, size=1024, middle="damp_beach_sand", mid_contrast=0.5, mid_size=512, soft=5),
    "BB_DampSand_01": dict(src="damp_beach_sand", hue=(1.10, 1, 0.78), mean=0.20, contrast=0.6, chroma=0.3, normal=0.6,
                           rough=0.6, relief=0.12, size=1024),
    "BB_GreyRock_01": dict(src="marble_cliff_05", hue=(1.05, 1, 0.84), mean=0.22, contrast=1.15, chroma=0.9, normal=1.3,
                           size=2048, middle="marble_cliff_05", mid_contrast=1.0),
    "BB_RedRock_01": dict(src="rock_face_03", hue=(1.38, 1, 0.66), mean=0.16, contrast=1.0, chroma=0.8, normal=1.0,
                          size=2048, middle="rock_face_03", mid_contrast=1.0),
    # not in the addon: good at arm's length, but no better than BB_GreyRock_01 from 100 m
    "BB_DarkRock_01": dict(src="quarry_wall", hue=(1.06, 1, 0.84), mean=0.12, contrast=1.1, chroma=0.7, normal=1.2,
                           size=2048, middle="quarry_wall", mid_contrast=1.1),
    "BB_Litter_01": dict(src="forest_leaves_04", hue=(1.42, 1, 0.56), mean=0.20, contrast=0.8, chroma=0.7, normal=1.0,
                         relief=0.6, size=1024),
    "BB_TrailSoil_01": dict(src="dry_ground_rocks", hue=(1.60, 1, 0.60), mean=0.20, contrast=0.9, chroma=0.7,
                            normal=1.0, relief=0.6, size=2048, nho=1024),
    "BB_Gravel_01": dict(src="Gravel032", hue=(1.14, 1, 0.77), mean=0.25, contrast=0.9, chroma=0.8, normal=1.0,
                         size=1024),
    "BB_CreekPebbles_01": dict(src="ganges_river_pebbles", hue=(1.15, 1, 0.75), mean=0.20, contrast=0.9, chroma=0.8,
                               normal=1.0, size=2048, nho=1024),
}
MIDDLE = 1024


def lin(v):
    return np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)


def srgb(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= .0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - .055)


def read(folder, *keys):
    """The one map of a folder whose name holds a key, 0..1."""
    for f in sorted(glob.glob(os.path.join(folder, "*"))):
        n = os.path.basename(f).lower()
        if n.endswith((".jpg", ".png")) and any(k in n for k in keys):
            im = Image.open(f)
            return np.asarray(im.convert("RGB") if "nor" in keys[0] or "col" in keys[0] else im.convert("L"),
                              dtype=np.float32) / 255
    raise SystemExit(f"{folder}: no {keys[0]} map")


def resize(a, size):
    """Box filter: a tile stays a tile."""
    n = a.shape[0] // size
    return a if n <= 1 else a.reshape(size, n, size, n, *a.shape[2:]).mean((1, 3))


def blur(a, sigma):
    """Gaussian that wraps round the tile."""
    f = np.fft.fftfreq(a.shape[0])
    g = np.exp(-2 * (np.pi * sigma) ** 2 * (f[:, None] ** 2 + f[None] ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(a, axes=(0, 1)) * (g if a.ndim == 2 else g[..., None]), axes=(0, 1)))


def grade(rgb, hue, mean, contrast, chroma, flat=0.0):
    """Linear colour to a hue and mean; flat takes out that share of the blotches that show as a repeat."""
    y = rgb.mean(2)
    tint = rgb / np.maximum(y, 1e-4)[..., None]
    tint = 1 + chroma * (tint / tint.mean((0, 1)) - 1)
    if flat:
        y = y / (1 + flat * (blur(y, y.shape[0] / 12) / y.mean() - 1))
    y = (y / y.mean()) ** contrast
    hue = np.array(hue) / np.mean(hue)
    out = y[..., None] * tint * hue
    return np.clip(out * (mean * hue / out.mean((0, 1))), 0, 1)


def normal(rgb, strength):
    n = rgb * 2 - 1
    n[..., :2] = (n[..., :2] - n[..., :2].mean((0, 1))) * strength      # no lean over the whole tile
    n[..., 2] = np.maximum(n[..., 2], 0.05)
    return n / np.linalg.norm(n, axis=2, keepdims=True) * .5 + .5


def stretch(h):
    lo, hi = np.percentile(h, [1, 99])
    return np.clip((h - lo) / max(hi - lo, 1e-3), 0, 1)


def level(rough, mean):
    return rough if mean is None else np.clip(rough - rough.mean() + mean, 0, 1)


def save(path, *channels):
    a = np.dstack(channels)
    Image.fromarray((np.clip(a, 0, 1) * 255 + .5).astype(np.uint8), "RGBA").save(path, compression="tiff_lzw")
    print(os.path.basename(path), a.shape[:2], "mean", (a.reshape(-1, 4).mean(0) * 255).round().tolist())


def pack(src, out, name):
    t = TEXTURES[name]

    def maps(folder, size):
        d = os.path.join(src, folder)
        n = read(d, "nor_dx", "normaldx")
        return (resize(lin(read(d, "color", "_diff_")), size), resize(read(d, "rough"), size), resize(n, size),
                resize(read(d, "disp"), size), resize(read(d, "_ao_", "ambientocc"), size))

    rgb, rough, n, h, ao = maps(t["src"], t["size"])
    c = grade(rgb, t["hue"], t["mean"], t["contrast"], t["chroma"], flat=0.7)
    share = ((srgb(c) < 30 / 255) | (srgb(c) > 240 / 255)).any(2).mean()
    print(f"{name}: linear mean {c.mean((0, 1)).round(3).tolist()}, {share:.1%} outside 30..240")
    save(os.path.join(out, f"{name}_BCR.tif"), srgb(c), level(rough, t.get("rough")))
    z, k = t.get("nho", t["size"]), t.get("relief", 1)
    h, ao = .5 + k * (stretch(h) - .5), 1 - k * (1 - ao)
    save(os.path.join(out, f"{name}_NHO.tif"), *(resize(m, z) for m in (normal(n, t["normal"])[..., :2], h, ao)))
    if "middle" in t:
        rgb, rough, n, h, ao = maps(t["middle"], t.get("mid_size", MIDDLE))
        if t.get("soft"):
            rgb, n, h = blur(rgb, t["soft"]), blur(n, t["soft"]), blur(h, t["soft"])
        c = grade(rgb, t["hue"], t["mean"], t["mid_contrast"], t["chroma"], flat=0.3)
        save(os.path.join(out, f"{name}_Middle_BCR.tif"), srgb(c), level(rough, t.get("rough")))
        save(os.path.join(out, f"{name}_Middle_NHO.tif"), normal(n, 1.0)[..., :2], stretch(h), ao)


if __name__ == "__main__":
    os.makedirs(sys.argv[2], exist_ok=True)
    for name in sys.argv[3:] or TEXTURES:
        pack(sys.argv[1], sys.argv[2], name)
