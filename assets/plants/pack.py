"""Turns the photographs of sheets.py and far.py into the game's maps (.tif, the
input of Workbench, which makes the .edds):

    python assets/plants/pack.py <work folder> <name> <output path without suffix>

_BCR colour in sRGB + roughness, _NTC normal (DirectX: green down), thickness (the
game's own sheets: twigs 255, leaves near 0), cavity; _A opacity.
"""
import json
import os
import sys

import numpy as np
from PIL import Image


def srgb(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= .0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - .055)


def spread(a, alpha):
    """Colour under the holes: each from the nearest coarser level that has leaves,
    so no dark rim shows and the far mips keep the leaf's colour."""
    w = np.clip(alpha, 0, 1)[..., None]
    levels = [(a * w, w)]
    while min(levels[-1][0].shape[:2]) > 1:
        p, q = levels[-1]
        h, v = p.shape[0] // 2, p.shape[1] // 2
        levels.append((p.reshape(h, 2, v, 2, -1).mean((1, 3)), q.reshape(h, 2, v, 2, -1).mean((1, 3))))
    out = levels[-1][0] / np.maximum(levels[-1][1], 1e-6)
    for p, q in reversed(levels[:-1]):
        up = out.repeat(2, 0).repeat(2, 1)
        k = np.clip(q * 4, 0, 1)
        out = p / np.maximum(q, 1e-6) * k + up * (1 - k)
    return out


def pack(work, name, out, rough=.68, grow=1.25):
    col, nrm, val = (np.load(os.path.join(work, f"{name}_{k}.npy")).astype(np.float32) for k in ("col", "nrm", "val"))
    al = col[..., 3]
    un = [q[..., :3] / np.maximum(q[..., 3:], 1e-4) for q in (col, nrm, val)]
    c, n, v = (spread(q, al) for q in un)
    n = n * 2 - 1
    n /= np.linalg.norm(n, axis=2)[..., None] + 1e-6
    os.makedirs(os.path.dirname(out), exist_ok=True)
    s = srgb(c) * 255
    s = np.clip(s, 30, 240)
    r = np.full(al.shape, rough * 255) + (v[..., 0] * 50)
    bcr = np.dstack([s, np.clip(r, 0, 250)])
    ntc = np.dstack([127.5 + 127.5 * n[..., 0], 127.5 - 127.5 * n[..., 1], v[..., 0] * 255, 235 + 15 * np.clip(al, 0, 1)])
    a = np.clip(al * grow, 0, 1) * 255
    Image.fromarray(np.rint(bcr).astype(np.uint8), "RGBA").save(out + "_BCR.tif", compression="tiff_lzw")
    Image.fromarray(np.rint(ntc).astype(np.uint8), "RGBA").save(out + "_NTC.tif", compression="tiff_lzw")
    a = np.rint(a).astype(np.uint8)
    Image.fromarray(np.dstack([a] * 3 + [np.full_like(a, 255)]), "RGBA").save(out + "_A.tif", compression="tiff_lzw")
    # for our own renders
    Image.fromarray(np.dstack([np.rint(s).astype(np.uint8), a]), "RGBA").save(os.path.join(work, name + "_look.png"))
    cells = os.path.join(work, name + "_cells.json")
    if os.path.exists(cells):
        with open(cells) as f:
            q = json.load(f)
        q = {k: outline(al, u["uv"], u.get("axis", .5)) if isinstance(u, dict) else outline(al, u) for k, u in q.items()}
        with open(cells, "w") as f:
            json.dump(q, f, indent=1)
    k = al > .5
    print(name, "cover %.2f" % k.mean(), "albedo of the leaves", (c[k].mean(0)).round(3))


def outline(al, uv, axis=.5):
    """The card that covers a cell's leaves with the least empty area: the stations
    0, m, 1 along the cell and how far it reaches down and up from its middle line
    there, as shares of the cell's height."""
    h, w = al.shape
    u0, v0, u1, v1 = uv
    part = al[int(round((1 - v1) * h)):int(round((1 - v0) * h)), int(round(u0 * w)):int(round(u1 * w))][::-1] > .3
    n, k = part.shape[0], 64
    cols = part.reshape(n, k, -1).any(2)
    hit = cols.any(0)
    lo = np.where(hit, axis - cols.argmax(0) / n, 0)
    hi = np.where(hit, 1 - cols[::-1].argmax(0) / n - axis, 0)
    x = (np.arange(k) + .5) / k
    g = np.linspace(0, max(axis, 1 - axis), 26)
    best = None
    for m in np.linspace(.2, .8, 13):
        total, got = 0, []
        for need in (lo, hi):
            left, right = x < m, x >= m
            b, a = np.meshgrid(g, g)                                   # a at the end, b at m
            t = (x / m)[left]
            ok0 = ((a[..., None] * (1 - t) + b[..., None] * t) >= need[left] - .004).all(2)
            t = ((x - m) / (1 - m))[right]
            ok1 = ((b[..., None] * (1 - t) + a[..., None] * t) >= need[right] - .004).all(2)
            e0 = np.where(ok0, a, 9).min(0)
            e1 = np.where(ok1, a, 9).min(0)
            area = (e0 + g) * m + (g + e1) * (1 - m)
            i = int(area.argmin())
            total += float(area[i])
            got.append((float(e0[i]), float(g[i]), float(e1[i])))
        if best is None or total < best[0]:
            best = (total, float(m), got)
    _a, m, (d, u) = best
    end = float(x[hit].max() + .5 / k)
    return {"uv": uv, "t": [0.0, m, 1.0], "down": d, "up": u, "end": end, "axis": axis,
            "half": [round(float(q), 4) for q in np.maximum(lo, hi)]}


if __name__ == "__main__":
    pack(*sys.argv[1:4])
