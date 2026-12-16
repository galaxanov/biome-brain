"""Leaf sheets: every spray, frond and leaf is modelled here as small blades, laid
flat and photographed from above by Blender. Nothing comes from a photo, a scan or
another model.

    blender -b --factory-startup -P assets/plants/sheets.py -- <work folder> [sheet ...]

Writes <sheet>_col, _nrm and _val .npy (linear, with alpha) and <sheet>_cells.json;
pack.py turns them into the game's maps.
"""
import json
import math
import os
import random
import sys

import bpy
import numpy as np

# Albedo is linear. Measured means of the game's own sheets (leaf parts): spruce
# 0.048 0.054 0.032, alder 0.065 0.078 0.034, male fern 0.064 0.081 0.026.
WOOD = 1.0          # the thickness map (B of NTC): the game's own sheets have twigs at 1 ...
LEAF = 0.06         # ... and leaves near 0


class Sheet:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.v, self.n, self.f, self.c, self.t = [], [], [], [], []
        self.z = 0.0

    def blade(self, p, ang, length, outline, col, curve=0.0, lift=.35, thick=LEAF, vein=0.0, teeth=0):
        """A leaf from p along ang. outline: [(t, half width left, half width right)] in
        metres. It is folded along its rib, so its halves shade apart; `vein` lightens the
        rib; curve bends it sideways (radians over its length)."""
        self.z += 2e-6
        z = self.z
        o = len(self.v)
        x, y, t0, a = p[0], p[1], 0.0, ang
        for t, wl, wr in outline:
            a = ang + curve * t
            x += math.cos(a) * length * (t - t0)
            y += math.sin(a) * length * (t - t0)
            t0 = t
            s, c = math.sin(a), math.cos(a)
            rib = [q * (1 + vein) for q in col]
            for w, k, cc in ((wl, 1, col), (0, 0, rib), (-wr, -1, col)):
                self.v.append((x - s * w, y + c * w, z + (1e-6 if k == 0 else 0)))
                self.n.append((-s * k * lift, c * k * lift, 1.0))
                self.c.append(cc)
                self.t.append(thick)
        for i in range(len(outline) - 1):
            b = o + i * 3
            self.f += [(b, b + 1, b + 4, b + 3), (b + 1, b + 2, b + 5, b + 4)]
        return x, y, a

    def twig(self, pts, r0, r1, col):
        """A round stick: three strips whose normals turn over it."""
        self.z += 2e-6
        o = len(self.v)
        n = len(pts)
        for i, (x, y) in enumerate(pts):
            a = pts[min(i + 1, n - 1)]
            b = pts[max(i - 1, 0)]
            d = math.hypot(a[0] - b[0], a[1] - b[1]) or 1
            s, c = (a[1] - b[1]) / d, (a[0] - b[0]) / d
            r = r0 + (r1 - r0) * i / max(n - 1, 1)
            q = self.r.uniform(.85, 1.15)
            for k in (1, .4, -.4, -1):
                self.v.append((x - s * r * k, y + c * r * k, self.z))
                self.n.append((-s * k * 1.5, c * k * 1.5, 1.0))
                self.c.append([u * q for u in col])
                self.t.append(WOOD)
        for i in range(n - 1):
            for k in range(3):
                b = o + i * 4 + k
                self.f.append((b, b + 1, b + 5, b + 4))

    def tone(self, col, spread=.12, own=.05):
        q = math.exp(self.r.gauss(0, spread))
        return [c * q * math.exp(self.r.gauss(0, own)) for c in col]


def line(p, ang, length, n, curve=0.0, wobble=0.0, r=None):
    pts, a = [tuple(p)], ang
    for _ in range(n):
        a += curve / n + (r.gauss(0, wobble) if r else 0)
        p = (p[0] + math.cos(a) * length / n, p[1] + math.sin(a) * length / n)
        pts.append(p)
    return pts


def along(pts, t):
    i = min(int(t * (len(pts) - 1)), len(pts) - 2)
    u = t * (len(pts) - 1) - i
    a, b = pts[i], pts[i + 1]
    return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u), math.atan2(b[1] - a[1], b[0] - a[0])


# --- coast redwood --------------------------------------------------------- #
NEEDLE = [(0, .25, .25), (.15, 1, 1), (.7, .95, .95), (1, .1, .1)]


def shoot(s, p, ang, length, col, size, curve, dense=1.0, bare=0.0):
    """One season's shoot: flat needles in two rows, short at both ends."""
    n = max(3, int(length / .02))
    pts = line(p, ang, length, n, curve, .03, s.r)
    count = int(length / .0024 * dense)
    for i in range(count):
        t = (i + .5) / count
        if t < bare:
            continue
        q, a = along(pts, t)
        for side in (1, -1):
            if s.r.random() < .04:
                continue
            ln = size * (.45 + .55 * min(1, t / .12)) * min(1, (1.06 - t) / .2) * s.r.uniform(.85, 1.1)
            c = s.tone(col, .10)
            if t > .8:                       # the soft tip is lighter
                c = [u * v for u, v in zip(c, (1.25, 1.25, 1.1))]
            if s.r.random() < .012:
                c = s.tone((.12, .065, .03), .15)
            w = .00155 if size > .012 else .0019
            s.blade(q, a + side * s.r.gauss(1.08 - .35 * t, .07), ln, [(a0, b * w, d * w) for a0, b, d in NEEDLE],
                    c, curve=-side * .25, lift=.45)
    s.twig(pts, .0013, .0007, (.055, .062, .028) if length < .16 else (.085, .055, .032))
    return pts


def redwood(s, length, width, col, size=.021, gap=.048, dense=1.0, dead=False, hang=0.0):
    """A flat spray from (0, 0) along +x."""
    r = s.r
    main = line((0, 0), r.uniform(-.04, .04), length * .93, 26, r.uniform(-.10, .10), .025, r)
    n = int(length * .86 / gap)
    sides = []
    for i in range(n):
        t = .07 + .9 * (i + r.uniform(.2, .8)) / n
        side = 1 if i % 2 else -1
        # the outline: widest a third of the way out, then a long taper
        half = width / 2 * min(1, .35 + t / .28) * (1 - max(0, t - .3) / .74) ** .8
        ln = half / math.sin(.9) * r.uniform(.72, 1.08)
        if r.random() < .06:
            ln *= .4
        sides.append((t, side, max(ln, .05)))
    for t, side, ln in sorted(sides, key=lambda q: r.random()):
        p, a = along(main, t)
        ang = a + side * r.gauss(.93 - .25 * t, .09) - hang * side * .3
        sub = line(p, ang, ln, max(3, int(ln / .03)), -side * r.uniform(.15, .5), .03, r)
        if dead:
            s.twig(sub, .0022, .0007, s.tone((.075, .052, .038), .2))
            for k in range(int(ln / .05)):
                q, b = along(sub, r.uniform(.2, 1))
                s.twig(line(q, b + r.choice((-1, 1)) * .8, r.uniform(.03, .09), 3, 0, .1, r), .0011, .0005,
                       s.tone((.08, .055, .04), .2))
                if r.random() < .35:
                    shoot(s, q, b + r.choice((-1, 1)) * .7, r.uniform(.03, .07), (.12, .062, .03), size * .8, 0, .6)
            continue
        k = max(1, int(ln / .038))
        for j in range(k):                   # the shoots of the side twig
            u = .18 + .8 * (j + r.uniform(.2, .8)) / k
            q, b = along(sub, u)
            sd = 1 if j % 2 else -1
            m = min(.115, ln * .55) * (1.05 - .6 * u) * r.uniform(.8, 1.2)
            shoot(s, q, b + sd * r.gauss(.80, .1), max(m, .03), s.tone(col, .10), size, -sd * .3, dense)
        shoot(s, p, ang, ln, s.tone(col, .08), size, -side * .2, dense, bare=.05)
        s.twig(sub, .0019, .0008, (.080, .056, .032))
    if not dead:
        shoot(s, main[-5], along(main, .9)[1], length * .2, col, size, 0, dense)
    s.twig(main, .0052 if length > 1 else .003, .0012, s.tone((.092, .054, .034), .1))


SHADE, SUN, DEEP = (.036, .056, .022), (.050, .068, .025), (.023, .037, .017)


def feather(s, p, ang, length, width, col, size=.015, curve=0.0):
    """A drooping branchlet: short shoots in two rows along a thin twig, widest near its
    foot, the tip drawn out. It stays a finger of its own in the small levels."""
    r = s.r
    sub = line(p, ang, length, max(4, int(length / .04)), curve, .035, r)
    n = max(3, int(length / .030))
    for i in range(n):
        t = .05 + .9 * (i + r.uniform(.2, .8)) / n
        m = width / 2 / math.sin(.80) * min(1, .5 + t / .25) * (1 - t) ** .55 * r.uniform(.75, 1.15)
        q, b = along(sub, t)
        sd = 1 if i % 2 else -1
        shoot(s, q, b + sd * r.gauss(.80, .08), max(m, .022), s.tone(col, .08), size, -sd * .3, .75)
    shoot(s, p, ang, length, s.tone(col, .08), size, curve, .75, bare=.04)
    s.twig(sub, .0021, .0008, (.080, .056, .032))


def hanging(s, length, depth, seed_step):
    """A bough from the side: the limb level, its branchlets hanging from it like a
    ragged curtain, a dark row behind a lighter one, short ones standing on top."""
    r = s.r
    main = line((0, 0), .05, length, 30, -.16, .02, r)
    for col, step, deep, size in ((DEEP, .10, .92, .017), (SHADE, seed_step, 1.0, .016)):
        n = int(length * .95 / step)
        for i in range(n):
            t = .05 + .93 * (i + r.uniform(.1, .9)) / n
            p, a = along(main, t)
            ln = depth * deep * (min(1, .55 + t / .5) * (1 - max(0, t - .45) / .62) ** .7) * r.uniform(.50, 1.10)
            if r.random() < .12:
                ln *= .5
            feather(s, p, a - r.uniform(.75, 1.25) + .35 * t, max(ln, .12), r.uniform(.095, .135) * min(1, .55 + ln), col, size, -r.uniform(.05, .40))
    for i in range(int(length / .12)):
        t = .12 + .85 * (i + r.random()) * .12 / length
        p, a = along(main, min(t, .98))
        feather(s, p, a + r.uniform(.45, .9), r.uniform(.08, .17), .075, SHADE, .014, -.4)
    feather(s, main[-3], along(main, .95)[1], .26, .10, SHADE, .015, -.3)
    s.twig(main, .013, .003, s.tone((.092, .054, .034), .1))


def flat(s, length, width, col, step=.105, size=.016):
    """A bough from above: branchlets to both sides, curving forward."""
    r = s.r
    main = line((0, 0), r.uniform(-.04, .04), length * .95, 24, r.uniform(-.1, .1), .02, r)
    n = int(length * .92 / step) * 2
    for i in sorted(range(n), key=lambda _: r.random()):
        t = .05 + .92 * (i + r.uniform(.2, .8)) / n
        sd = 1 if i % 2 else -1
        half = width / 2 * min(1, .5 + t / .35) * (1 - max(0, t - .35) / .72) ** .75
        p, a = along(main, t)
        feather(s, p, a + sd * r.gauss(.92, .1), max(.10, half / math.sin(.8) * r.uniform(.6, 1.02)), r.uniform(.085, .12) * min(1, .6 + half), s.tone(col, .12), size, -sd * r.uniform(.1, .5))
    feather(s, main[-4], along(main, .93)[1], length * .16, .09, col, size)
    s.twig(main, .007, .002, s.tone((.092, .054, .034), .1))


def redwood_sheet(s):
    """3 m x 3 m: two hanging boughs over the whole width, two flat ones, a sunny top
    spray, a dead one and a shoot of the trunk. name: (left, bottom, width, height, stem height)."""
    todo = [("hang_a", (0, 0, 3, .75, .84), lambda: hanging(s, 2.80, .60, .115)), ("hang_b", (0, .75, 3, .75, .84), lambda: hanging(s, 2.70, .56, .135)),
            ("flat_a", (0, 1.5, 1.5, .75, .5), lambda: flat(s, 1.44, .70, SHADE)), ("flat_b", (1.5, 1.5, 1.5, .75, .5), lambda: flat(s, 1.42, .66, SHADE, .12)),
            ("sun", (0, 2.25, 1.5, .75, .5), lambda: flat(s, 1.40, .56, SUN, .095, .013)),
            ("dead", (1.5, 2.25, 1.5, .375, .5), lambda: redwood(s, 1.36, .34, SHADE, dead=True)),
            ("shoot", (1.5, 2.625, 1.5, .375, .5), lambda: redwood(s, 1.25, .34, SUN, .018, gap=.06))]
    cells = {}
    for name, (x, y, w, h, axis), do in todo:
        k = len(s.v)
        do()
        s.v[k:] = [(a + x + .03, min(max(b, -h * axis + .004), h * (1 - axis) - .004) + y + h * axis, c) for a, b, c in s.v[k:]]
        cells[name] = {"uv": [x / 3, y / 3, (x + w) / 3, (y + h) / 3], "axis": axis}
    return (2048, 2048), 3.0, cells


# --- western sword fern ---------------------------------------------------- #
def pinna(r, length, width, up):
    """A leaflet's outline: lance-shaped, bent like a sickle, finely toothed, with the
    small ear at its foot on the side of the frond's tip."""
    out, n = [(0, .0012, .0012)], 15
    for i in range(1, n + 1):
        t = i / (n + .6)
        w = width / 2 * min(1, .55 + t * 3) * (1 - t ** 2.6) ** .9
        tooth = 1 + (.16 if i % 2 else -.10)
        ear = width * .55 * math.exp(-((t - .075) / .05) ** 2)
        a, b = w * tooth * r.uniform(.94, 1.06) + ear, w * tooth * r.uniform(.94, 1.06)
        out.append((t, a, b) if up else (t, b, a))
    return out + [(1, .0002, .0002)]


def fern(s, length, width, col, pairs=44, dead=False, broken=1.0, bare=.13):
    r = s.r
    main = line((0, 0), r.uniform(-.02, .02), length, 30, r.uniform(-.07, .07), .008, r)
    for i in range(pairs * 2):
        t = bare + (1 - bare) * ((i // 2) + .5 * (i % 2) + r.uniform(-.08, .08)) / pairs
        if t > broken or t >= .995 or r.random() < (.10 if dead else .015):
            continue
        x = max(0, (t - bare) / (1 - bare))
        ln = width / 2 * (.42 + .58 * min(1, x / .28)) * (1 - max(0, x - .35) / .66) ** .85
        p, a = along(main, t)
        side = 1 if i % 2 else -1
        ang = a + side * (1.42 - .55 * x ** 1.5 + r.gauss(0, .16 if dead else .045))
        ln = max(ln, .006) * r.uniform(.94, 1.05)
        c = s.tone(col, .16 if dead else .09)
        if not dead and r.random() < .03:
            c = s.tone((.11, .10, .025), .15)
        wide = min(.0165, ln * .24) * (.7 if dead else 1)
        s.blade(p, ang, ln, pinna(r, ln, wide, side < 0), c, curve=-side * (.22 + (.5 * r.random() if dead else 0)), lift=.4, vein=.35)
    s.twig(main[:max(3, int(len(main) * min(broken + .03, 1)))], .0026, .0007, (.12, .075, .04) if dead else (.075, .080, .030))


def fern_sheet(s):
    """5 rows, 1 m long and 0.2 m wide."""
    todo = [("old_a", lambda: fern(s, .95, .185, (.034, .060, .018))), ("old_b", lambda: fern(s, .93, .175, (.040, .067, .020), pairs=40)),
            ("fresh", lambda: fern(s, .95, .165, (.060, .092, .024), pairs=46)),
            ("short", lambda: fern(s, .95, .180, (.046, .070, .021), broken=.74)), ("dead", lambda: fern(s, .95, .160, (.120, .070, .034), dead=True))]
    cells = {}
    for i, (name, do) in enumerate(todo):
        k = len(s.v)
        do()
        s.v[k:] = [(a + .02, b + .1 + .2 * i, c) for a, b, c in s.v[k:]]
        cells[name] = [0, i / 5, 1, (i + 1) / 5]
    return (2048, 2048), 1.0, cells


# --- alder ------------------------------------------------------------------ #
def alder_leaf(s, p, ang, length, col):
    """Egg-shaped, toothed, with straight side veins."""
    r, n = s.r, 18
    width = length * r.uniform(.52, .66)
    x, y = p[0] + math.cos(ang) * length * .16, p[1] + math.sin(ang) * length * .16
    s.twig([p, (x, y)], .0011, .0009, (.075, .070, .030))
    out = [(0, .0015, .0015)]
    for i in range(1, n):
        t = i / n
        w = width / 2 * math.sin(math.pi * t ** .78) ** .72
        k = 1 + (.07 if i % 2 else -.05)
        out.append((t, w * k * r.uniform(.96, 1.04), w * k * r.uniform(.96, 1.04)))
    out.append((1, .0003, .0003))
    curve = r.uniform(-.25, .25)
    c = s.tone(col, .16)
    s.blade((x, y), ang, length, out, c, curve=curve, lift=r.uniform(.25, .55), vein=.30)
    light = [q * 1.30 for q in c]
    for i in range(1, 8):
        t = i / 8.6
        a = ang + curve * t
        q = (x + math.cos(ang + curve * t / 2) * length * t, y + math.sin(ang + curve * t / 2) * length * t)
        w = width / 2 * math.sin(math.pi * t ** .78) ** .72
        for side in (1, -1):
            s.blade(q, a + side * .85, w / math.sin(.85) * .9, [(0, .0005, .0005), (1, .0002, .0002)], light, lift=.2)


def alder(s, length, width, col, twigs, gap=.10, cones=False):
    """A branch, not a leaf: small leaves in clumps along the twigs, with sky between
    the clumps wide enough (5 cm and more) to stay open in the small texture levels.
    A filled outline read as one leaf a metre long in the game."""
    r = s.r
    main = line((0, 0), r.uniform(-.06, .06), length * .88, 16, r.uniform(-.2, .2), .03, r)
    spots = []
    for i in range(twigs):
        t = .14 + .82 * (i + r.uniform(.25, .75)) / twigs
        side = 1 if i % 2 else -1
        ln = width / 2 * min(1, .6 + t) * (1 - max(0, t - .5) / .75) * r.uniform(.55, 1.15)
        p, a = along(main, t)
        ln = max(.12, min(ln, .53 - abs(p[1]) * .8))
        sub = line(p, a + side * r.uniform(.60, 1.0), ln, 7, -side * r.uniform(.1, .6), .08, r)
        s.twig(sub, .0030, .0014, s.tone((.075, .065, .045), .1))
        n = max(1, round(ln / gap))
        for k in range(n):
            if k < n - 1 and r.random() < .10:
                continue                                                # a gap, for a ragged edge
            q, b = along(sub, min(.99, (k + 1) / n - r.uniform(.1, .5) / n if k < n - 1 else .99))
            if k < n - 1:                                               # on a spur beside the twig
                c = b + (1 if (k + i) % 2 else -1) * r.uniform(.6, 1.0)
                e = (q[0] + math.cos(c) * .03, q[1] + math.sin(c) * .03)
                s.twig([q, e], .0016, .0012, (.075, .065, .045))
                q, b = e, c
            spots.append((q, b))
        if cones:
            for _ in range(2):
                q, b = along(sub, r.uniform(.3, .9))
                e = (q[0] + math.cos(b + .9) * .02, q[1] + math.sin(b + .9) * .02)
                s.twig([q, e], .0007, .0007, (.07, .06, .04))
                s.twig([e, (e[0] + .004, e[1] - .006), (e[0] + .006, e[1] - .018)], .006, .003, s.tone((.055, .035, .02), .1))
    s.twig(main, .0060, .0020, (.085, .078, .060))
    spots.append((main[-1], along(main, .98)[1]))
    r.shuffle(spots)
    taken = []
    for q, a in spots:
        o = (q[0] + math.cos(a) * .03, q[1] + math.sin(a) * .03)        # the middle of the clump
        if any(math.dist(o, e) < gap * .92 for e in taken):
            continue
        taken.append(o)
        c = s.tone(col, .16)
        for k in range(r.choice((4, 5, 5, 6))):
            alder_leaf(s, q, a + (k - 2.2) * r.uniform(.60, .85), r.uniform(.052, .088), c)


def alder_sheet(s):
    """4 cells of 1.2 m x 1.2 m: two full sprays, a thin one, one with cones."""
    todo = [("full_a", lambda: alder(s, 1.14, 1.10, (.046, .070, .020), 17)), ("full_b", lambda: alder(s, 1.12, 1.06, (.054, .079, .022), 16)),
            ("thin", lambda: alder(s, 1.14, 1.0, (.060, .087, .024), 13, .11)), ("cones", lambda: alder(s, 1.12, .98, (.049, .073, .021), 14, .11, True))]
    cells = {}
    for i, (name, do) in enumerate(todo):
        k = len(s.v)
        do()
        s.v[k:] = [(a + i % 2 * 1.2 + .02, b + i // 2 * 1.2 + .6, c) for a, b, c in s.v[k:]]
        cells[name] = [i % 2 / 2, i // 2 / 2, i % 2 / 2 + .5, i // 2 / 2 + .5]
    return (2048, 2048), 2.4, cells


SHEETS = {"redwood": (redwood_sheet, 11), "fern": (fern_sheet, 7), "alder": (alder_sheet, 5)}


# --- the photograph --------------------------------------------------------- #
def shoot_passes(s, size, width, out):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    me = bpy.data.meshes.new("sheet")
    me.from_pydata(s.v, [], s.f)
    n = np.array(s.n)
    n /= np.linalg.norm(n, axis=1)[:, None]
    val = np.zeros((len(s.v), 3))
    val[:, 0] = s.t
    for name, a in (("col", np.array(s.c)), ("nrm", n * .5 + .5), ("val", val)):
        at = me.color_attributes.new(name=name, type="FLOAT_COLOR", domain="POINT")
        at.data.foreach_set("color", np.hstack([a, np.ones((len(a), 1))]).astype(np.float32).ravel())
    ob = bpy.data.objects.new("sheet", me)
    sc.collection.objects.link(ob)
    mat = bpy.data.materials.new("flat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    vc, em, o = (nt.nodes.new(k) for k in ("ShaderNodeVertexColor", "ShaderNodeEmission", "ShaderNodeOutputMaterial"))
    nt.links.new(vc.outputs[0], em.inputs[0])
    nt.links.new(em.outputs[0], o.inputs[0])
    me.materials.append(mat)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type, cam.data.ortho_scale = "ORTHO", width
    cam.location = (width / 2, width * size[1] / size[0] / 2, 5)
    sc.render.engine = "CYCLES"
    sc.cycles.device, sc.cycles.samples, sc.cycles.use_denoising = "CPU", 48, False
    sc.cycles.max_bounces, sc.cycles.pixel_filter_type = 0, "BOX"
    sc.cycles.filter_width = 1.0
    sc.render.film_transparent = True
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.view_settings.view_transform = "Raw"
    im = sc.render.image_settings
    im.file_format, im.color_depth, im.color_mode = "OPEN_EXR", "32", "RGBA"
    for name in ("col", "nrm", "val"):
        vc.layer_name = name
        sc.render.filepath = f"{out}_{name}.exr"
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(sc.render.filepath)
        a = np.empty(size[0] * size[1] * 4, np.float32)
        img.pixels.foreach_get(a)
        np.save(f"{out}_{name}.npy", a.reshape(size[1], size[0], 4)[::-1].astype(np.float16))
        bpy.data.images.remove(img)
        os.remove(sc.render.filepath)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    os.makedirs(args[0], exist_ok=True)
    for name in args[1:] or SHEETS:
        make, seed = SHEETS[name]
        sheet = Sheet(seed)
        size, width, cells = make(sheet)
        print(name, "faces", len(sheet.f))
        out = os.path.join(args[0], name)
        shoot_passes(sheet, size, width, out)
        with open(out + "_cells.json", "w") as f:
            json.dump(cells, f, indent=1)
