"""The shapes of the ranch fence, without Blender (build_fence.py makes the models,
tests/test_wirefence.py checks them).

Metres, as the model has them: x along the fence (the game's +X), y to its side (+Z),
z up; the pivot is on the ground in the middle of the first post. A part is
(points, faces, uv per face corner, material, smooth). Dimensions: wirefence.py.
"""
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from biome_brain import wirefence as wf                          # noqa: E402

WIRES = (0.38, 0.60, 0.81, 1.07)
SAG = 0.02
SIDE = 0.060                       # the wires are stapled to this face of the posts
STRIP = (0.032, 0.036, 0.050)      # the see-through strip of a wire per level: wider far off, or it vanishes
BARB_TILE = 0.635                  # the stock texture holds five barbs, 127 mm apart
WOOD_TILE = 0.8
LODS = 4


def ring(n, r, rng, rough=0.0):
    a0 = rng.uniform(0, 2 * math.pi)
    return [(r * rng.uniform(1 - rough, 1 + rough), a0 + 2 * math.pi * k / n) for k in range(n)]


class Post:
    """One post: where it stands (x, its ground z), how it leans, its outline."""

    def __init__(self, x, z, rng, kind="round", r=None, high=wf.HEIGHT_M, deep=wf.DEPTH_M, lean=1.0):
        self.x, self.z, self.kind, self.high, self.deep = x, z, kind, high, deep
        t, way = math.radians(rng.uniform(0.2, lean)), rng.uniform(0, 2 * math.pi)
        self.dx, self.dy = math.tan(t) * math.cos(way), math.tan(t) * math.sin(way)
        self.r = r or rng.uniform(0.056, 0.062)
        self.seed = rng.random()
        self.cut = rng.uniform(0.15, 0.35)                       # the top is sawn at an angle
        self.cut_way = rng.uniform(0, 2 * math.pi)

    def at(self, h, ox=0.0, oy=0.0):
        """A point beside the post's middle line, h over its ground."""
        return self.x + self.dx * h + ox, self.dy * h + oy, self.z + h

    def outline(self, lod):
        rng = random.Random(self.seed)
        if self.kind == "split":                                 # a wedge of a log, its bark side out
            pts = [(1.15, 0.2), (1.0, 1.15), (1.05, 2.2), (0.95, 3.1), (1.1, 4.75)]
            turn = rng.uniform(0, 2 * math.pi)
            return [(self.r * q, a + turn) for q, a in (pts if lod < 2 else pts[::2])]
        return ring((10, 8, 5, 3)[lod], self.r, rng, 0.07 if lod < 2 else 0.0)

    def parts(self, lod):
        if self.kind == "steel":
            return self.steel(lod)
        line = self.outline(lod)
        n, rng = len(line), random.Random(self.seed + 1)
        u0, v0 = rng.random(), rng.random()
        levels = [(-self.deep if lod < 3 else -0.1, 1.04), (self.high * 0.45, 1.0), (self.high - 0.025, 0.95)]
        if lod > 1:
            levels.pop(1)

        def top(a, r):                                           # the slope of the sawn top
            return math.cos(a - self.cut_way) * r * self.cut
        pts, uv_of = [], []
        for j, (h, q) in enumerate(levels):
            for k in range(n + 1):
                r, a = line[k % n]
                hh = h + (top(a, r * q) if j == len(levels) - 1 else 0.0)
                pts.append(self.at(hh, r * q * math.cos(a), r * q * math.sin(a)))
                uv_of.append((u0 + hh / WOOD_TILE, v0 + 2 * math.pi * self.r * k / n / WOOD_TILE))
        faces = []
        for j in range(len(levels) - 1):
            for k in range(n):
                a = j * (n + 1) + k
                faces.append((a, a + 1, a + n + 2, a + n + 1))
        out = [(pts, faces, [uv_of[i] for f in faces for i in f], "wood", self.kind == "round")]
        # the worn edge and the sawn end, its rings from the stock picture of four
        pts, faces, uv = [], [], []
        edge = [self.at(self.high - 0.025 + top(a, r * 0.95), r * 0.95 * math.cos(a), r * 0.95 * math.sin(a)) for r, a in line]
        flat = [self.at(self.high + top(a, r * 0.8), r * 0.8 * math.cos(a), r * 0.8 * math.sin(a)) for r, a in line]
        cu, cv = rng.choice((0.25, 0.75)), rng.choice((0.25, 0.75))

        def end_uv(k, q):
            return cu + 0.22 * q * math.cos(line[k][1]), cv + 0.22 * q * math.sin(line[k][1])
        if lod == 0:
            pts = edge + flat
            for k in range(n):
                m = (k + 1) % n
                faces.append((k, m, n + m, n + k))
                uv += [end_uv(k, 1), end_uv(m, 1), end_uv(m, 0.85), end_uv(k, 0.85)]
            faces.append(tuple(range(n, 2 * n)))
            uv += [end_uv(k, 0.85) for k in range(n)]
        else:
            pts, faces, uv = edge, [tuple(range(n))], [end_uv(k, 1) for k in range(n)]
        out.append((pts, faces, uv, "ends" if lod < 2 else "wood", False))
        return out

    def steel(self, lod):
        """A rolled T-post: a flange and a stem, 35 mm each."""
        out = []
        bars = [(0.0, 0.0, 0.0175, 0.003), (0.0, 0.017, 0.003, 0.0175)] if lod < 2 else [(0.0, 0.008, 0.016, 0.016)]
        for ox, oy, a, b in bars:
            pts = [self.at(h, ox + i * a, oy + j * b) for h in (-self.deep, self.high) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            faces = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 6, 7)]
            uv = []
            for f in faces:
                uv += [((i % 4) * 0.035, pts[i][2]) for i in f]
            out.append((pts, faces, uv, "steel" if lod < 3 else "wood", False))
        return out

    def hull(self):
        """A closed body for bullets."""
        r = max(self.r, 0.03)
        pts = [self.at(h, i * r, j * r) for h in (-self.deep, self.high) for i, j in ((-.8, -.8), (.8, -.8), (.8, .8), (-.8, .8))]
        return pts, [(3, 2, 1, 0), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 6, 7)]


def posts_of(name, length, rise, look):
    """The posts of a piece; the first stands where the last piece's wires end, so it leans little."""
    rng = random.Random(f"{name}")
    n, x1 = round(length / wf.POST_EVERY_M), wf.ahead(length, rise)
    out = [Post(0.0, 0.0, rng, "split" if look == "B" else "round", lean=1.0)]
    for k in range(1, n):
        x = x1 * k / n
        steel = look == "B" or abs(rise) == 0.30                 # about one in five of those laid
        out.append(Post(x, x * rise, rng, "steel" if steel else "split" if rise else "round",
                        high=1.12 if steel else rng.uniform(1.16, 1.24), deep=0.5 if steel else wf.DEPTH_M,
                        lean=1.5 if steel else 3.0))
    return out


def wire(path, lod, rng):
    """A wire along `path`: two crossed see-through strips, one far off."""
    half, u0, out = STRIP[min(lod, 2)] / 2, rng.random(), []
    dirs = [(half * 0.707, half * 0.707), (half * 0.707, -half * 0.707)] if lod < 2 else [(0.0, half)]
    for dy, dz in dirs:
        pts, uv, faces, s = [], [], [], 0.0
        for i, p in enumerate(path):
            if i:
                s += math.dist(p, path[i - 1])
            pts += [(p[0], p[1] - dy, p[2] - dz), (p[0], p[1] + dy, p[2] + dz)]
        s = [0.0]
        for a, b in zip(path, path[1:]):
            s.append(s[-1] + math.dist(a, b))
        for i in range(len(path) - 1):
            faces.append((2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1))
            a, b = u0 + s[i] / BARB_TILE, u0 + s[i + 1] / BARB_TILE
            uv += [(a, 1.0), (b, 1.0), (b, 0.0), (a, 0.0)]
        out.append((pts, faces, uv, "wire", False))
    return out


def piece(name, length, rise, look, lod):
    posts, out = posts_of(name, length, rise, look), []
    for p in posts:
        out += p.parts(lod)
    if lod == 3:
        return out
    x1 = wf.ahead(length, rise)
    for k, h in enumerate(WIRES):
        rng = random.Random(f"{name} {k}")
        # held at the posts; a piece's two ends are the same on every model, so wires meet
        held = [(0.0, SIDE, h)]
        for p in posts[1:]:
            x, y, z = p.at(h + rng.uniform(-0.012, 0.012))
            held.append((x, y + (SIDE if p.kind != "steel" else 0.036), z))
        held.append((x1, SIDE, x1 * rise + h))
        path = [held[0]]
        for a, b in zip(held, held[1:]):
            if lod == 0:
                for t in (1 / 3, 2 / 3):
                    path.append(tuple(a[i] + (b[i] - a[i]) * t for i in range(2))
                                + (a[2] + (b[2] - a[2]) * t - SAG * 0.89 + rng.uniform(-0.012, 0.012),))
            path.append(b)
        out += wire(path, lod, rng)
    if look == "A" and lod == 0 and length > 4:                  # a stay: a stick woven between the wires
        rng = random.Random(name + " stay")
        x = x1 * rng.uniform(0.22, 0.28)
        p = Post(x, x * rise + 0.28, rng, "round", r=0.011, high=0.86, deep=0.0, lean=4)
        p.dy = 0.0
        pts = [p.at(z, i * 0.011, SIDE + j * 0.011) for z in (0, 0.86) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        faces = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        out.append((pts, faces, [((i // 4) * 1.07, (i % 4) * 0.03) for f in faces for i in f], "wood", False))
    return out


def heavy(x, seed):
    """A corner, end or brace post: thicker and taller than the line posts, so it hides the one it stands on."""
    return Post(x, 0.0, random.Random(seed), "round", r=0.086, high=1.35, deep=0.9, lean=0.6)


def end_post(lod):
    return heavy(0.0, "end").parts(lod)


def bar(a, b, r, lod, tile=WOOD_TILE, sawn=False):
    """A round bar lying between two points, its ends closed if they are seen."""
    n = (8, 6, 4, 3)[lod]
    d = [b[i] - a[i] for i in range(3)]
    ln = math.hypot(*d)
    ux, uy, uz = (c / ln for c in d)
    side, up = (-uy, ux, 0.0), (-uz * ux, -uz * uy, ux * ux + uy * uy)
    q = math.hypot(*side)
    side = tuple(c / q for c in side)
    q = math.hypot(*up)
    up = tuple(c / q for c in up)
    pts, uv_of = [], []
    for e, u in ((a, 0.0), (b, ln / tile)):
        for k in range(n + 1):
            t = 2 * math.pi * (k + 0.5) / n
            pts.append(tuple(e[i] + r * (math.cos(t) * side[i] + math.sin(t) * up[i]) for i in range(3)))
            uv_of.append((u, 2 * math.pi * r * k / n / tile))
    faces = [(k, k + 1, k + n + 2, k + n + 1) for k in range(n)]
    out = [(pts, faces, [uv_of[i] for f in faces for i in f], "wood", n > 4)]
    if sawn:
        for k, way in ((0, -1), (n + 1, 1)):
            ring_, t = pts[k:k + n], [2 * math.pi * (j + 0.5) / n for j in range(n)]
            uv = [(0.25 + 0.22 * math.cos(q), 0.25 + 0.22 * math.sin(q)) for q in t]
            out.append((ring_[::way], [tuple(range(n))], uv[::way], "ends" if lod < 2 else "wood", False))
    return out


def brace(lod):
    """An H-brace: two heavy posts, a bar 0.2 m under their tops, and the twisted wire
    from the top of the near one to the foot of the far one."""
    out = heavy(0.0, "brace a").parts(lod) + heavy(wf.BRACE_M, "brace b").parts(lod)
    out += bar((0.05, 0.0, 1.12), (wf.BRACE_M - 0.05, 0.0, 1.10), 0.05, lod)
    if lod < 3:
        out += wire([(wf.BRACE_M, 0.0, 1.0), (0.0, 0.0, 0.10)], lod, random.Random(4))
    return out


def stump():
    p = Post(0.0, 0.0, random.Random("stump"), "round", r=0.06, high=0.30, lean=6)
    p.cut = 1.2
    return p


def broken(lod):
    """What is left when a vehicle ran through: the first post's stump, splintered."""
    return stump().parts(lod) + bar((0.25, 0.22, 0.05), (1.12, 0.45, 0.07), 0.058, lod, sawn=True)


def parts(name, lod):
    if name == wf.END:
        return end_post(lod)
    if name == wf.BRACE:
        return brace(lod)
    if name == wf.BROKEN:
        return broken(lod)
    return piece(*next(p for p in wf.PIECES if p[0] == name), lod)


def colliders(name):
    """[(name, points, faces, usage)]: closed convex bodies. People and vehicles meet the
    whole fence, bullets and eyes only the posts, as with the game's own pole fence."""
    box = [(3, 2, 1, 0), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 6, 7)]
    if name == wf.BROKEN:
        return [(f"UCX_{name}", *stump().hull(), "FireView")]
    if name in (wf.END, wf.BRACE):
        posts = [heavy(0.0, "end")] if name == wf.END else [heavy(0.0, "brace a"), heavy(wf.BRACE_M, "brace b")]
        x0, x1, rise, wide, top = -0.09, (0.09 if name == wf.END else wf.BRACE_M + 0.09), 0.0, 0.09, 1.35
    else:
        _n, length, rise, look = next(p for p in wf.PIECES if p[0] == name)
        posts = posts_of(name, length, rise, look)
        x0, x1, wide, top = 0.0, wf.ahead(length, rise), 0.07, 1.12
    body = [(x, y, x * rise + z) for z in (-0.3, top) for x, y in ((x0, -wide), (x1, -wide), (x1, wide), (x0, wide))]
    out = [(f"UCX_{name}", body, box, "Building")]
    for i, p in enumerate(posts):
        out.append((f"UCX_{name}_Post{i + 1}", *p.hull(), "FireView"))
    return out


def triangles(name, lod):
    return sum(len(f) - 2 for _p, faces, *_ in parts(name, lod) for f in faces)


def size(name):
    """(width, length, middle x, middle y, height over the pivot), as prefab_sizes.py has it."""
    p = [q for pts, *_ in parts(name, 0) for q in pts]
    lo, hi = [min(q[i] for q in p) for i in range(3)], [max(q[i] for q in p) for i in range(3)]
    return tuple(round(v, 2) for v in (hi[0] - lo[0], hi[1] - lo[1], (hi[0] + lo[0]) / 2, (hi[1] + lo[1]) / 2, hi[2]))
