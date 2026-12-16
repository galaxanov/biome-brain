"""Writes a leaf sheet's _A.edds ourselves, from pack.py's _A.tif:

    python assets/plants/opacity.py <sheet_A.tif> <sheet_A.edds> [<cells.json>]

The game cuts leaves off at an opacity of about a half. Workbench averages the
smaller levels, so slim twigs fall under the cut and a crown goes bare with distance
(seen in the game, 16 Dec 2026). The game's own leaf sheets rise in opacity level by
level instead; here each level of each cell is raised until the share over the cut is
what it was in the full picture (a little more far away, as in the game's sheets).
The file must exist already: its header is kept (BC4, 12 levels).
"""
import json
import struct
import sys

import lz4.block
import numpy as np
from PIL import Image

CUT = .6
MORE = .04          # more cover per level


def bc4(a):
    """8-bit picture -> BC4 blocks (largest and smallest value and six between)."""
    h, w = a.shape
    H, W = max(4, (h + 3) // 4 * 4), max(4, (w + 3) // 4 * 4)
    a = np.pad(a, ((0, H - h), (0, W - w)), mode="edge")
    b = a.reshape(H // 4, 4, W // 4, 4).swapaxes(1, 2).reshape(-1, 16).astype(np.int32)
    hi, lo = b.max(1), b.min(1)
    flat = hi == lo
    span = np.where(flat, 1, hi - lo)[:, None]
    step = np.rint((hi[:, None] - b) * 7 / span).astype(np.int64)          # 0 = hi ... 7 = lo
    code = np.where(step == 0, 0, np.where(step == 7, 1, step + 1))
    code[flat] = 0
    bits = (code.astype(np.uint64) << (np.arange(16, dtype=np.uint64) * np.uint64(3))).sum(1, dtype=np.uint64)
    out = np.empty((len(b), 8), np.uint8)
    out[:, 0], out[:, 1] = hi, lo
    for i in range(6):
        out[:, 2 + i] = (bits >> np.uint64(8 * i)) & np.uint64(255)
    return out.tobytes()


def packed(raw):
    """LZ4 in linked blocks of 64 kB, as Workbench writes them."""
    out = struct.pack("<I", len(raw))
    for i in range(0, len(raw), 65536):
        part = raw[i:i + 65536]
        c = lz4.block.compress(part, mode="high_compression", store_size=False, **({"dict": raw[max(0, i - 65536):i]} if i else {}))
        out += struct.pack("<I", len(c))[:3] + (b"\x80" if i + 65536 >= len(raw) else b"\0") + c
    return out


def levels(full, boxes):
    out, n = [full], full.shape[0]
    a, k = full.astype(np.float64) / 255, 0
    while n > 1:
        a, n, k = a.reshape(n // 2, 2, n // 2, 2).mean((1, 3)), n // 2, k + 1
        b = a.copy()
        for x0, y0, x1, y1 in boxes:
            q0, q1, r0, r1 = (int(round(v * n)) for v in (x0, x1, y0, y1))
            if q1 - q0 < 2 or r1 - r0 < 2:
                continue
            s = full.shape[0]
            want = (full[int(round(y0 * s)):int(round(y1 * s)), int(round(x0 * s)):int(round(x1 * s))] > CUT * 255).mean() * (1 + MORE * k)
            part = a[r0:r1, q0:q1]
            line = np.quantile(part, max(0.0, 1 - want))                   # what must reach the cut
            b[r0:r1, q0:q1] = part * max(1.0, min(CUT / max(line, 1e-3), 12.0))
        out.append(np.rint(np.clip(b, 0, 1) * 255).astype(np.uint8))
    return out


def main(tif, edds, cells=None):
    full = np.asarray(Image.open(tif).convert("RGB"))[..., 0]
    boxes = [(0, 0, 1, 1)]
    if cells:
        with open(cells) as f:
            boxes = [q["uv"] if isinstance(q, dict) else q for q in json.load(f).values()]
        boxes = [(u0, 1 - v1, u1, 1 - v0) for u0, v0, u1, v1 in boxes]
    with open(edds, "rb") as f:
        head = f.read(148)
    n = struct.unpack("<I", head[28:32])[0]
    assert head[84:88] == b"DX10" and struct.unpack("<I", head[128:132])[0] == 80 and struct.unpack("<2I", head[12:20]) == full.shape
    pics = levels(full, boxes)
    assert len(pics) == n
    body = []
    for p in pics[::-1]:                                                    # the smallest level first
        raw = bc4(p)
        body.append((b"COPY", raw) if len(raw) < 512 else (b"LZ4 ", packed(raw)))
    with open(edds, "wb") as f:
        f.write(head + b"".join(t + struct.pack("<I", len(b)) for t, b in body) + b"".join(b for _t, b in body))
    print(edds.replace("\\", "/").split("/")[-1], "cover at the cut per level:", " ".join("%.3f" % (p > CUT * 255).mean() for p in pics[:8]))


if __name__ == "__main__":
    main(*sys.argv[1:])
