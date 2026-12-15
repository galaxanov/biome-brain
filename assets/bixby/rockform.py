"""Rock as a solid: noise and distance fields on a grid of points, for
build_cave.py. NumPy only (Blender's Python)."""
import numpy as np


def _hash(ix, iy, iz, seed):
    h = (ix * 374761393 + iy * 668265263 + iz * 2147483647 + seed * 974711) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return (h ^ (h >> 16)) & 0xFFFFFFFF


def noise(x, y, z, seed=0):
    """Gradient noise, about -1 to 1, the same for the same point and seed."""
    x, y, z = (np.asarray(a, "float32") for a in (x, y, z))
    fx, fy, fz = np.floor(x), np.floor(y), np.floor(z)
    ix, iy, iz = fx.astype("int64"), fy.astype("int64"), fz.astype("int64")
    x, y, z = x - fx, y - fy, z - fz
    u, v, w = (t * t * t * (t * (t * 6 - 15) + 10) for t in (x, y, z))
    out = 0.0
    for i in (0, 1):
        for j in (0, 1):
            for k in (0, 1):
                h = _hash(ix + i, iy + j, iz + k, seed)
                a = (h & 0xFFFF).astype("float32") * (2 * np.pi / 65536)
                c = (h >> 16).astype("float32") / 32768 - 1
                r = np.sqrt(np.maximum(0, 1 - c * c))
                g = r * np.cos(a) * (x - i) + r * np.sin(a) * (y - j) + c * (z - k)
                out = out + g * (u if i else 1 - u) * (v if j else 1 - v) * (w if k else 1 - w)
    return out * 1.5


def fbm(x, y, z, seed=0, octaves=3, gain=0.5):
    out, a, f = 0.0, 1.0, 1.0
    for o in range(octaves):
        out = out + a * noise(x * f, y * f, z * f, seed + 17 * o)
        a, f = a * gain, f * 2.03
    return out


def smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def smax(a, b, k):
    return -smin(-a, -b, k)


def layers(x, y, z, normal, thick, seed):
    """Layered rock: 0 in the cracks between two beds, 1 on a bed's edge, each
    bed with its own width, folded; and a number for each bed (-1 to 1)."""
    n = np.asarray(normal, float) / np.linalg.norm(normal)
    fold = 0.9 * noise(x / 4.1, y / 4.1, z / 4.1, seed) + 0.28 * noise(x / 1.3, y / 1.3, z / 1.3, seed + 1)
    s = (x * n[0] + y * n[1] + z * n[2] + fold) / thick
    s = s + 0.55 * noise(s * 0.37, 0 * s + 3.1, 0 * s, seed + 2)        # uneven beds
    i = np.floor(s)
    t = s - i
    bed = _hash(i.astype("int64"), 0 * i.astype("int64"), 0 * i.astype("int64"), seed + 3) / 2**31 - 1
    edge = np.minimum(1.0, np.minimum(t / 0.72, (1 - t) / 0.28))           # saw-like: a lip and a slope
    return edge.astype("float32"), bed.astype("float32")


class Ground:
    """The terrain as the game draws it: heights on vertices `cell` apart."""

    def __init__(self, heights, e0, n0, cell):
        self.z, self.e0, self.n0, self.cell = np.asarray(heights, "float32"), e0, n0, cell

    def at(self, e, n):
        fc = np.clip((np.asarray(e, float) - self.e0) / self.cell, 0, self.z.shape[1] - 1.001)
        fr = np.clip((np.asarray(n, float) - self.n0) / self.cell, 0, self.z.shape[0] - 1.001)
        c, r = fc.astype(int), fr.astype(int)
        a, b = fc - c, fr - r
        q = self.z
        return ((q[r, c] * (1 - a) + q[r, c + 1] * a) * (1 - b)
                + (q[r + 1, c] * (1 - a) + q[r + 1, c + 1] * a) * b)
