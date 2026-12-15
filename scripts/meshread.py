"""The triangles of a game model's finest level of detail, read from its .xob
file in the game's .pak archives (read-only; see pakread.py). Needs lz4.

    from meshread import read
    tris, bounds, got, of = read("Assets/.../Shed_01.xob")   # (n, 3, 3) model metres

An .xob is FORM chunks: HEAD holds the bounds, the materials and one `LZO4`
record per level of detail with its submeshes' counts; LODS holds the levels,
coarsest first, each a chain of LZ4 blocks. In a level each submesh has its
indices (uint16) and then its positions (3 x float32). The layout was worked
out from the files; a submesh that does not read as one is left out and
counted.
"""
from __future__ import annotations

import struct

import numpy as np

import pakread as P


def chunks(d: bytes) -> dict:
    out, p = {}, 12
    while p + 8 <= len(d):
        n = struct.unpack(">I", d[p + 4:p + 8])[0]
        out[d[p:p + 4]] = d[p + 8:p + 8 + n]
        p += 8 + n
    return out


def _finest(lods: bytes) -> bytes:
    """The last (finest) level of LODS, unpacked."""
    import lz4.block
    p, out = 0, bytearray()
    while p < len(lods) - 4:
        out = bytearray()
        while True:
            n = lods[p] | lods[p + 1] << 8 | lods[p + 2] << 16
            last = lods[p + 3] & 0x80
            p += 4
            out += lz4.block.decompress(lods[p:p + n], uncompressed_size=65536, dict=bytes(out[-65536:]))
            p += n
            if last:
                break
    return bytes(out)


def _submeshes(head: bytes) -> list:
    """(indices, vertices) of each submesh of the finest level."""
    i = head.find(b"LZO4")
    j = head.find(b"LZO4", i + 4)
    rec = head[i:j if j > 0 else len(head)]
    out = []
    for k in range(8, len(rec) - 12):
        t, a, b, z = struct.unpack("<4H", rec[k:k + 8])
        if z == 0 and t > 0 and a > 2 and a <= b <= a * 1.6 + 9 \
                and rec[k - 8:k] == b"\0" * 8 and rec[k + 10:k + 12] == b"\xff\xff":
            out.append((t, a))
    return out


def _starts(o: bytes, t: int, a: int, size: float, p: int) -> np.ndarray:
    """Offsets from `p` on where 3 t indices under `a` and then 3 a coordinates
    within `size` can start: indices and positions are packed back to back."""
    out = []
    for al in (0, 2):
        f = np.frombuffer(o, "<f4", (len(o) - al) // 4, al)
        with np.errstate(invalid="ignore"):
            bad = np.r_[0, np.cumsum(~(np.abs(f) < size))]
        s = np.arange(0, len(f) - 3 * a + 1)
        out.append(s[bad[s + 3 * a] == bad[s]] * 4 + al)
    q = np.sort(np.concatenate(out)) - 12 * t
    q = q[q >= p]
    u = np.frombuffer(o, "<u2", len(o) // 2)
    bad = np.r_[0, np.cumsum(u >= a)]
    return q[bad[q // 2 + 3 * t] == bad[q // 2]]


def read(xob: str):
    """(triangles (n, 3, 3), bounds (6,), submeshes read, submeshes in the file)."""
    c = chunks(P.read(xob))
    bounds = np.array(struct.unpack_from("<6f", c[b"HEAD"], 4))
    lo, hi = bounds[:3] - 0.05, bounds[3:] + 0.05
    o = _finest(c[b"LODS"])
    size = np.abs(bounds).max() + 0.05
    subs = _submeshes(c[b"HEAD"])
    tris, p, got = [], 0, 0
    for t, a in subs:
        for q in _starts(o, t, a, size, p).tolist():
            first = np.frombuffer(o, "<f4", 9, q + 12 * t).reshape(-1, 3)
            if (first < lo).any() or (first > hi).any() or (np.abs(first).sum(1) < 1e-4).any():
                continue
            pos = np.frombuffer(o, "<f4", 3 * a, q + 12 * t).reshape(-1, 3)
            if (pos < lo).any() or (pos > hi).any() \
                    or (np.abs(pos).sum(1) > 1e-4).mean() < 0.9 or np.median(np.abs(pos)) < 1e-3:
                continue
            idx = np.frombuffer(o, "<u2", 3 * t, q)
            if idx.max() < a * 0.5:
                continue
            tris.append(pos[idx.reshape(-1, 3)])
            p = q + 12 * t + 12 * a
            got += 1
            break
    return (np.concatenate(tris) if tris else np.zeros((0, 3, 3), "f4")), bounds, got, len(subs)
