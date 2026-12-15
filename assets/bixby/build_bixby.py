"""Bixby Creek Bridge, built from its measures. Runs in Blender 4.5, headless:

    blender -b --python assets/bixby/build_bixby.py -- [--fbx DIR] [--blend FILE]

Writes one FBX per section (South, Arch, North) the way Enfusion Blender Tools
does, and prints the triangles of every level of detail. Change a number below
and run it again. Where each number comes from: docs/bixby-bridge.md.

Everything is built in (s, w, z): metres along the deck's centre line, metres
to its left (west, the sea), and height in metres above sea level; `place`
bends that onto the deck's real line and into a section's own axes (+X north
along the arch, +Y west, +Z up; in the game +X, +Z, +Y).
"""
import importlib.util
import json
import math
import os
import sys

import bmesh
import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
# the one module, not the package: Blender's Python has no GIS libraries
_spec = importlib.util.spec_from_file_location(
    "bridge_models", os.path.join(HERE, "..", "..", "src", "biome_brain", "bridge_models.py"))
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)

SITE = bm.BIXBY
with open(os.path.join(HERE, "site.json")) as f:
    GROUND = json.load(f)

# --- the bridge (metres; heights relative to the road unless said) --------- #
ROAD_HALF = SITE["width_m"] / 2          # 24 ft between curbs
CURB_Z = 0.14
RAIL_IN, RAIL_OUT = 3.92, 4.20           # 27.6 ft over all
PLINTH_Z = -0.25
CORNICE_OUT, CORNICE_Z = 4.32, -0.45
GIRDER_IN, GIRDER_OUT, GIRDER_Z = 3.15, 3.75, -1.20
OPEN_W, OPEN_PITCH, OPEN_SPRING, OPEN_TOP = 0.25, 0.50, 0.67, 0.86
CAP_Z = 1.03
POST_L, POST_Z = 0.56, 1.09
COL_W = 3.45                             # the column lines and the arch ribs under them
COL_TOP, COL_FOOT, COL_TAPER_M = (0.61, 0.51), (0.76, 0.62), 35.0      # along, across
HAUNCH_R = 0.62
RIB_WIDTH = 1.37                         # 4.5 ft
RIB_CROWN, RIB_SPRING = 1.52, 2.74       # 5 ft and 9 ft deep
RISE = 36.58                             # 120 ft
CROWN_AXIS = -3.42                       # the rib's axis under the road at the crown
ARCH_Q = 0.12                            # 0 a parabola; more, fuller shoulders
ARCH_A, ARCH_B = SITE["cuts"]            # 321 ft between the towers' inner faces
STRUTS = {"B2": 1, "B3": 2, "SB1": 2, "SB2": 1, "SB3": 1, "SB8": 1, "SB9": 1, "SB10": 2,
          "B6": 2, "B7": 2, "B8": 1, "B9": 1, "B10": 1}
CROWN_WALLS = ("SB5", "SB6", "SB7")      # solid walls between the columns (1998-2000 retrofit)
T_TOP_Z, T_IN, T_OUT, T_HALF = 1.32, 3.1, 5.35, 1.92
T_STEPS = ((-19.0, 0.16), (-27.5, 0.36)) # setbacks: from this height down, this much wider
T_BATTER = 0.004                         # and this much per metre
T_WINDOW = (-1.6, -6.4)                  # the opening between the shafts under the deck
LINES = ((-3.43, -3.28, "white"), (-0.18, -0.06, "yellow"), (0.06, 0.18, "yellow"),
         (3.28, 3.43, "white"))
TILE_M = 2.5                             # one concrete texture: 11 form boards

# material slots: name, the .emat's GUID (enfusion/addon, written by hand)
MATS = {
    "concrete": ("BB_Bixby_Concrete_01", "B1B5B7A1C0DE0001"),
    "weathered": ("BB_Bixby_Concrete_Weathered_01", "B1B5B7A1C0DE0002"),
    "railfar": ("BB_Bixby_Rail_Far_01", "B1B5B7A1C0DE0003"),
    "asphalt": ("BB_Bixby_Asphalt_01", "B1B5B7A1C0DE0004"),
    "white": ("BB_Bixby_Line_White_01", "B1B5B7A1C0DE0005"),
    "yellow": ("BB_Bixby_Line_Yellow_01", "B1B5B7A1C0DE0006"),
    "c_concrete": ("concrete", "1A05231C3FD1627A"),       # the game's own .gamemat
    "c_asphalt": ("asphalt", "1780FBB7FA2F25FC"),
}
NAME = "BB_BixbyBridge_01"
PARTS = ("South", "Arch", "North")


def road(s):
    return float(bm.height(SITE, s))


MID = (ARCH_A + ARCH_B) / 2
CROWN_Z = road(MID) + CROWN_AXIS


def rib(s):
    """(height of the rib's axis, its slope, its depth square to the axis)."""
    h = (ARCH_B - ARCH_A) / 2
    t = (s - MID) / h
    z = CROWN_Z - RISE * ((1 - ARCH_Q) * t * t + ARCH_Q * t ** 4)
    dz = -RISE * (2 * (1 - ARCH_Q) * t + 4 * ARCH_Q * t ** 3) / h
    return z, dz, RIB_CROWN + (RIB_SPRING - RIB_CROWN) * max(0.0, (abs(t) - 0.35) / 0.65) ** 1.6


def rib_top(s):
    z, dz, d = rib(s)
    return z + d / 2 * math.hypot(1, dz)


class Mesh:
    """Faces in (s, w, z) with a material each and box-projected UVs."""

    def __init__(self, lod):
        self.q, self.v, self.f = lod, [], []

    def face(self, pts, mat, uv=None):
        self.f.append((range(len(self.v), len(self.v) + len(pts)), mat, uv))
        self.v += pts

    def prism(self, low, high, mat, top=None, bottom=False, sides=None):
        """Two rings of the same points, counter-clockwise seen from outside the
        `high` end; their sides, and the ends."""
        n = len(low)
        for i in range(n):
            j = (i + 1) % n
            self.face([low[i], low[j], high[j], high[i]], sides[i] if sides else mat)
        if top is not False:
            self.face(list(high), top or mat)
        if bottom:
            self.face(list(low)[::-1], mat)

    def column(self, s, w, z0, z1, a0, b0, a1, b1, mat="concrete", ch=0.05, top=False):
        """An upright of a0 x b0 (along, across) at z0 and a1 x b1 at z1, its
        corners cut on the nearest level of detail."""
        def ring(a, b, z):
            a, b = a / 2, b / 2
            if self.q or not ch:
                p = [(-a, -b), (a, -b), (a, b), (-a, b)]
            else:
                p = [(-a + ch, -b), (a - ch, -b), (a, -b + ch), (a, b - ch), (a - ch, b),
                     (-a + ch, b), (-a, b - ch), (-a, -b + ch)]
            return [(s + x, w + y, z) for x, y in p]
        self.prism(ring(a0, b0, z0), ring(a1, b1, z1), mat, top=None if top else False)

    def box(self, s0, s1, w0, w1, z0, z1, mat="concrete", skip=""):
        """skip: faces left out, of s S w W z Z (low and high ends)."""
        p = {(i, j, k): (s, w, z) for i, s in enumerate((s0, s1)) for j, w in enumerate((w0, w1))
             for k, z in enumerate((z0, z1))}
        for name, q in (("s", ((0, 1, 0), (0, 0, 0), (0, 0, 1), (0, 1, 1))),
                        ("S", ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
                        ("w", ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
                        ("W", ((1, 1, 0), (0, 1, 0), (0, 1, 1), (1, 1, 1))),
                        ("z", ((0, 1, 0), (1, 1, 0), (1, 0, 0), (0, 0, 0))),
                        ("Z", ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)))):
            if name not in skip:
                self.face([p[k] for k in q], mat)

    def sweep(self, prof, st, mats, caps=False):
        """prof [(w, z over the road)] drawn along stations st. A face for each
        pair of points; prof runs so that the outside is on its left going
        along +s (w grows, then z falls: the top first)."""
        for a, b in zip(st, st[1:]):
            for (p, q), m in zip(zip(prof, prof[1:]), mats):
                if m:
                    self.face([(a, p[0], road(a) + p[1]), (b, p[0], road(b) + p[1]),
                               (b, q[0], road(b) + q[1]), (a, q[0], road(a) + q[1])], m)
        if caps:
            for s, d in ((st[0], 1), (st[-1], -1)):
                self.face([(s, w, road(s) + z) for w, z in prof[:-1]][::d], "concrete")


def stations(a, b, lod):
    """Where the deck is cut across: every post, and often on the curves."""
    step = (4.0, 8.0, 12.0, 20.0)[lod]
    cuts = sorted({a, b} | ({g["s"] for g in GROUND.values() if a < g["s"] < b} if lod < 3 else set()))
    out = [a]
    for p, q in zip(cuts, cuts[1:]):
        curved = q > SITE["north"][0] or p < SITE["south"][0]
        n = math.ceil((q - p) / step - 1e-6) if curved else 1
        out += [p + (q - p) * i / n for i in range(1, n + 1)]
    return out


# --- the parts ------------------------------------------------------------- #
def deck(m, a, b, lines=True):
    st = stations(a, b, m.q)
    edge = [(ROAD_HALF, 0), (ROAD_HALF, CURB_Z), (RAIL_OUT, CURB_Z), (RAIL_OUT, PLINTH_Z),
            (CORNICE_OUT, PLINTH_Z - 0.03), (CORNICE_OUT, CORNICE_Z), (GIRDER_OUT, CORNICE_Z),
            (GIRDER_OUT, GIRDER_Z), (GIRDER_IN, GIRDER_Z), (GIRDER_IN, CORNICE_Z)]
    mats = ["concrete"] * 6 + ["weathered"] * 4
    if m.q == 2:
        edge = [(ROAD_HALF, 0), (ROAD_HALF, CURB_Z), (RAIL_OUT, CURB_Z), (CORNICE_OUT, CORNICE_Z),
                (GIRDER_OUT, CORNICE_Z), (GIRDER_OUT, GIRDER_Z), (GIRDER_IN, GIRDER_Z),
                (GIRDER_IN, CORNICE_Z)]
        mats = ["concrete"] * 4 + ["weathered"] * 4
    if m.q == 3:
        edge = [(ROAD_HALF, 0), (CORNICE_OUT, 0), (CORNICE_OUT, CORNICE_Z), (GIRDER_OUT, GIRDER_Z)]
        mats = ["concrete"] * 2 + ["weathered"] * 2
    prof = edge + [(-w, z) for w, z in edge[::-1]]
    m.sweep(prof, st, mats[:-1] + ["weathered"] + mats[:-1][::-1])
    # the roadway, its painted lines cut into it (nothing lies on anything)
    strips = [(-ROAD_HALF, "asphalt")]
    for w0, w1, mat in LINES if lines and m.q < 3 else ():
        strips += [(w0, mat), (w1, "asphalt")]
    strips.append((ROAD_HALF, None))
    for p, q in zip(st, st[1:]):
        for (w0, mat), (w1, _m) in zip(strips, strips[1:]):
            m.face([(p, w0, road(p)), (q, w0, road(q)), (q, w1, road(q)), (p, w1, road(p))], mat,
                   [((w + ROAD_HALF) / (2 * ROAD_HALF), s / 8.0) for s, w in
                    ((p, w0), (q, w0), (q, w1), (p, w1))])


def posts(a, b):
    """Rail posts: one over every support, one at each end of the bridge."""
    skip = ("A1", "A11", "T4", "T5")
    p = [g["s"] for k, g in GROUND.items() if k not in skip]
    for t in ("T4", "T5"):
        p += [GROUND[t]["s"] - T_HALF - POST_L / 2 + .02, GROUND[t]["s"] + T_HALF + POST_L / 2 - .02]
    p += [SITE["s0"] + POST_L / 2, SITE["s1"] - POST_L / 2]
    return sorted(q for q in p if a - 1 <= q <= b + 1)


def railing(m, a, b, solid=False):
    """Balustrade with round-headed openings between the posts."""
    st = stations(a, b, m.q)
    wi, wo = RAIL_IN + 0.05, RAIL_OUT - 0.04
    for side in (1, -1):
        def ring(pts):
            return [(side * w, z) for w, z in (pts if side > 0 else pts[::-1])]
        if m.q >= 2 or solid:
            z = CURB_Z if m.q < 3 else 0.0
            p = ring([(RAIL_IN, z), (RAIL_IN, CAP_Z), (RAIL_OUT, CAP_Z), (RAIL_OUT, z)])
            m.sweep(p, st, ["railfar", "concrete", "railfar"])
            continue
        ci, co, c = RAIL_IN - 0.03, RAIL_OUT + 0.04, 0.03
        cap = [(ci, OPEN_TOP), (ci, CAP_Z - c), (ci + c, CAP_Z), (co - c, CAP_Z), (co, CAP_Z - c),
               (co, OPEN_TOP), (ci, OPEN_TOP)] if m.q == 0 else \
              [(ci, OPEN_TOP), (ci, CAP_Z), (co, CAP_Z), (co, OPEN_TOP), (ci, OPEN_TOP)]
        m.sweep(ring(cap), st, ["concrete"] * (len(cap) - 1))
        ps = posts(a, b)
        for p in ps:
            if a <= p <= b:
                r = road(p)
                m.column(p, side * (RAIL_IN + RAIL_OUT) / 2, r + PLINTH_Z, r + POST_Z,
                         POST_L, 0.40, POST_L, 0.40, ch=0.035, top=True)
        for p, q in zip(ps, ps[1:]):
            lo, hi = p + POST_L / 2 - .02, q - POST_L / 2 + .02
            lo, hi = max(lo, a), min(hi, b)
            if hi - lo < 0.6 or any(abs(GROUND[t]["s"] - (lo + hi) / 2) < T_HALF for t in ("T4", "T5")):
                if hi > lo:
                    m.box(lo, hi, *sorted((side * wi, side * wo)), road(lo) + CURB_Z,
                          road(lo) + OPEN_TOP, skip="sSzZ")
                continue
            n = max(1, round((hi - lo) / OPEN_PITCH))
            pitch, half = (hi - lo) / n, OPEN_W / 2
            mids = [lo + pitch * (i + .5) for i in range(n)]
            edges = [lo] + [x + d * half for x in mids for d in (-1, 1)] + [hi]

            def quad(x0, x1, x2, x3, z0, z1, z2, z3, w, out):
                pts = [(x0, z0), (x1, z1), (x2, z2), (x3, z3)]
                pts = [(x, side * w, road(x) + z) for x, z in pts]
                m.face(pts if (out > 0) == (side < 0) else pts[::-1], "concrete")
            segs = 4 if m.q == 0 else 0
            spring = OPEN_SPRING if segs else OPEN_TOP
            for w, out in ((wi, -1), (wo, 1)):
                for x0, x1 in zip(edges[::2], edges[1::2]):
                    quad(x0, x1, x1, x0, CURB_Z, CURB_Z, spring, spring, w, out)
                    if segs:
                        quad(x0, x1, x1, x0, spring, spring, OPEN_TOP, OPEN_TOP, w, out)
                for x in mids if segs else ():
                    arc = [(x - half * math.cos(math.pi * k / segs),
                            spring + half * math.sin(math.pi * k / segs)) for k in range(segs + 1)]
                    for (x0, z0), (x1, z1) in zip(arc, arc[1:]):
                        quad(x0, x1, x1, x0, z0, z1, OPEN_TOP, OPEN_TOP, w, out)
            for x in mids:                       # the openings' own sides and heads
                arc = [(x - half, CURB_Z)] + [(x - half * math.cos(math.pi * k / segs),
                       spring + half * math.sin(math.pi * k / segs)) for k in range(segs + 1)] \
                    + [(x + half, CURB_Z)] if segs else None
                runs = list(zip(arc, arc[1:])) if arc else \
                    [((x - half, CURB_Z), (x - half, spring)), ((x + half, spring), (x + half, CURB_Z))]
                for (x0, z0), (x1, z1) in runs:
                    pts = [(x0, side * wi, road(x0) + z0), (x1, side * wi, road(x1) + z1),
                           (x1, side * wo, road(x1) + z1), (x0, side * wo, road(x0) + z0)]
                    m.face(pts if side < 0 else pts[::-1], "concrete")


def bent(m, name):
    """Two columns under the deck with their heads, struts and beams."""
    g = GROUND[name]
    s, r, arch = g["s"], road(g["s"]), name.startswith("SB")
    zt = r + GIRDER_Z
    for side, key in ((1, "west"), (-1, "east")):
        w = side * COL_W
        z0 = rib_top(s) - 0.9 if arch else g[key]["foot"]
        f = min(1.0, (zt - z0) / COL_TAPER_M)
        a0, b0 = (COL_TOP[i] + (COL_FOOT[i] - COL_TOP[i]) * f for i in (0, 1))
        m.column(s, w, z0, zt + 0.05, a0, b0, *COL_TOP)
        if m.q == 3:
            continue
        if arch and zt - rib_top(s) > 3:             # a pedestal where it stands on the rib
            z = rib_top(s)
            m.column(s, w, z - 1.2, z + 0.95, a0 + .26, b0 + .24, a0 + .26, b0 + .24)
            if m.q == 0:
                m.column(s, w, z + 0.95, z + 1.08, a0 + .26, b0 + .24, a0 + .02, b0 + .02)
        if m.q < 2:                                  # head: fillets, pilaster, bracket
            n = 5 if m.q == 0 else 2
            for d in (1, -1):
                arc = [(HAUNCH_R * (1 - math.cos(math.pi / 2 * k / n)),
                        -HAUNCH_R * (1 - math.sin(math.pi / 2 * k / n))) for k in range(n + 1)]
                at = COL_TOP[0] / 2
                w0, w1 = w - COL_TOP[1] / 2, w + COL_TOP[1] / 2
                for (x0, y0), (x1, y1) in zip(arc, arc[1:]):
                    q = [(s + d * (at + x0), w0, zt + y0), (s + d * (at + x1), w0, zt + y1),
                         (s + d * (at + x1), w1, zt + y1), (s + d * (at + x0), w1, zt + y0)]
                    m.face(q[::-1] if d > 0 else q, "weathered")
                    for ww, out in ((w0, -1), (w1, 1)):
                        q = [(s + d * (at + x0), ww, zt + y0), (s + d * (at + x1), ww, zt + y1),
                             (s + d * (at + x1), ww, zt + .01), (s + d * (at + x0), ww, zt + .01)]
                        m.face(q if (out < 0) == (d > 0) else q[::-1], "concrete")
            o = GIRDER_OUT + 0.06
            m.box(s - .30, s + .30, *sorted((side * (GIRDER_OUT - .1), side * o)), zt - .02,
                  r + CORNICE_Z, skip="Z" + ("w" if side > 0 else "W"))
            br = [(o - .01, CORNICE_Z), (CORNICE_OUT + .02, CORNICE_Z), (CORNICE_OUT + .02, -.56),
                  (4.10, -.66), (3.93, -.84), (o - .01, -1.08)]
            if m.q:
                br = [br[0], br[1], br[2], br[5]]
            br = [(side * y, r + z) for y, z in br]
            lo = [(s - .19, y, z) for y, z in br]
            hi = [(s + .19, y, z) for y, z in br]
            m.prism(*((hi, lo) if side > 0 else (lo, hi)), "weathered", bottom=True)
    if m.q == 3:
        return
    inner = COL_W - COL_TOP[1] / 2 + .02
    m.box(s - .22, s + .22, -GIRDER_IN - .02, GIRDER_IN + .02, zt - .12, r + CORNICE_Z + .02,
          "weathered", skip="wWZ")
    base = (rib(s)[0] + 1.0) if arch else max(g["west"]["high"], g["east"]["high"])
    n = STRUTS.get(name, 0)
    for k in range(n):
        z = zt + (base - zt) * (k + 1) / (n + 1)
        m.box(s - .24, s + .24, -inner, inner, z - .38, z + .38, "weathered", skip="wW")
    if arch:
        z, dz, d = rib(s)                            # the beam that ties the two ribs
        m.box(s - .35, s + .35, -COL_W + .6, COL_W - .6, z - d * .34, z + d * .34, "weathered",
              skip="wW")
    if name in CROWN_WALLS:
        m.box(s - .17, s + .17, -inner, inner, rib(s)[0], zt - .1, "weathered", skip="wWzZ")


def ribs(m):
    n = (44, 24, 16, 10)[m.q]
    # even steps along the curve, a little way into the towers
    t = [-1 + 2 * i / n for i in range(n + 1)]
    h = (ARCH_B - ARCH_A) / 2
    st = [MID + h * x * (1.0 + 0.16 * (1 - x * x)) for x in t]
    st = [st[0] - 1.6] + st + [st[-1] + 1.6]         # their ends stand inside the towers
    ring, dist = [], 0.0
    for i, s in enumerate(st):
        z, dz, d = rib(s)
        k = math.hypot(1, dz)
        ns, nz = -dz / k, 1 / k
        if i:
            dist += math.hypot(s - st[i - 1], z - rib(st[i - 1])[0])
        ring.append((s, z, ns, nz, d, dist))
    e = 0.06 if m.q == 0 else 0.0
    for side in (1, -1):
        w0, w1 = side * COL_W - RIB_WIDTH / 2, side * COL_W + RIB_WIDTH / 2
        for p, q in zip(ring, ring[1:]):
            def at(r, f, w):                         # f: -1 underside .. 1 top
                s, z, ns, nz, d, _ = r
                y = f * d / 2
                return s + ns * y, w, z + nz * y
            fe, fq = 1 - 2 * e / p[4], 1 - 2 * e / q[4]
            u0, u1 = p[5] / TILE_M, q[5] / TILE_M
            for w, out in ((w0, -1), (w1, 1)):
                f = [at(p, -fe, w), at(q, -fq, w), at(q, fq, w), at(p, fe, w)]
                uv = [(u0, -fe * p[4] / 2 / TILE_M), (u1, -fq * q[4] / 2 / TILE_M),
                      (u1, fq * q[4] / 2 / TILE_M), (u0, fe * p[4] / 2 / TILE_M)]
                m.face(f if out < 0 else f[::-1], "concrete", uv if out < 0 else uv[::-1])
            for top in (1, -1):
                f = [at(p, top, w0 + e), at(q, top, w0 + e), at(q, top, w1 - e), at(p, top, w1 - e)]
                uv = [(u0, 0), (u1, 0), (u1, RIB_WIDTH / TILE_M), (u0, RIB_WIDTH / TILE_M)]
                m.face(f if top > 0 else f[::-1], "weathered", uv if top > 0 else uv[::-1])
                if e:
                    for w, we, out in ((w0, w0 + e, -1), (w1, w1 - e, 1)):
                        f = [at(p, top * fe, w), at(q, top * fq, w), at(q, top, we), at(p, top, we)]
                        uv = [(u0, 0), (u1, 0), (u1, .03), (u0, .03)]
                        flip = (out < 0) != (top > 0)
                        m.face(f[::-1] if flip else f, "concrete", uv[::-1] if flip else uv)


def tower(m, name):
    g = GROUND[name]
    s, r, foot = g["s"], road(g["s"]), g["all"]["foot"]
    levels = [T_TOP_Z] + [z for z, _ in T_STEPS] + [foot - r]
    groove, deep = (0.34, 0.30) if m.q < 2 else (0, 0)

    def ring(side, z, more):
        more += T_BATTER * (T_TOP_Z - z)
        h, o, i = T_HALF + more, T_OUT + more, T_IN - more / 2
        c = 0.07 if m.q == 0 else 0.0
        if groove:
            x = groove
            out = [(h, o - c), (h - c, o), (x, o), (x, o - deep), (-x, o - deep), (-x, o),
                   (-h + c, o), (-h, o - c)] if c else \
                  [(h, o), (x, o), (x, o - deep), (-x, o - deep), (-x, o), (-h, o)]
        else:
            out = [(h, o), (-h, o)]
        p = [(-h, i), (h, i)] + out
        p = [(s + x, side * y, r + z) for x, y in p]
        return p if side > 0 else p[::-1]

    for side in (1, -1):
        more = 0.0
        for k, (z1, z0) in enumerate(zip(levels, levels[1:])):
            if m.q == 3 and k:
                more = T_STEPS[-1][1] / 2
            elif k:
                was, more = more, T_STEPS[k - 1][1]
                m.prism(ring(side, z1, more), ring(side, z1 + (more - was) * 1.2, was),
                        "weathered", top=False)
            if k == 0:                               # over the deck only the pylon outside the rail
                m.prism(ring(side, z0, 0), ring(side, CORNICE_Z - .02, 0), "concrete", top="concrete")
                full = ring(side, CORNICE_Z - .02, 0)
                top = ring(side, T_TOP_Z, 0)
                cut = side * (RAIL_OUT - .02)
                both = [[(x, cut if abs(y) < RAIL_OUT else y, z) for x, y, z in q]
                        for q in (full, top)]
                if m.q == 0:                         # a blunt cap: the edges drawn in
                    c = 0.10
                    mid = [(x, y, r + T_TOP_Z - c) for x, y, z in both[1]]
                    cy = side * (T_OUT + RAIL_OUT) / 2
                    cap = [(s + (x - s) * (1 - c / T_HALF), cy + (y - cy) * (1 - c / .58), z)
                           for x, y, z in both[1]]
                    m.prism(both[0], mid, "concrete", top=False)
                    m.prism(mid, cap, "weathered", top="weathered")
                else:
                    m.prism(*both, "concrete", top="weathered")
            else:
                m.prism(ring(side, z0, more), ring(side, z1, more), "concrete", top=False)
    # the wall between the shafts, set back, with the opening under the deck
    hw, w = T_HALF - 0.75, T_IN + .1
    z0, z1 = r + T_WINDOW[1], r + T_WINDOW[0]
    m.box(s - hw, s + hw, -w, w, foot, z0, "weathered", skip="wWz")
    m.box(s - hw, s + hw, -w, w, z1, r + CORNICE_Z + .02, "weathered", skip="wWZ")
    if m.q < 2:                                      # upright strips and ledges on the wall
        for d in (1, -1):
            f0, f1 = sorted((s + d * (hw - .02), s + d * (hw + .28)))
            sk = "wWz" + ("s" if d > 0 else "S")
            for y0, y1 in ((-w, -w + .95), (w - .95, w)):
                m.box(f0, f1, y0, y1, foot, r + CORNICE_Z, "concrete", skip="zZ" + sk[-1])
            for z in (z0 - .45, r - 19.0):
                m.box(f0, f1 - .1 if d > 0 else f1, -w + .9, w - .9, z, z + .45, "weathered", skip=sk)


def abutment(m, name):
    g = GROUND[name]
    s, r = g["s"], road(g["s"])
    a, b = (SITE["s0"], SITE["s0"] + 3.2) if name == "A1" else (SITE["s1"] - 3.2, SITE["s1"])
    foot = g["all"]["foot"]
    m.box(a, b, -RAIL_OUT, RAIL_OUT, foot, r + PLINTH_Z - .12, "weathered", skip="zZ")


def build(part, lod, collider=""):
    """One section at one level of detail (lod 0-3), or its collision mesh:
    "Building" (what stands and drives on it: the rail a solid wall) or
    "FireView" (what stops bullets: the rail's openings open)."""
    i = PARTS.index(part)
    sec = bm.sections(SITE)[i]
    m = Mesh(lod)
    deck(m, sec["a"], sec["b"], lines=not collider)
    railing(m, sec["a"], sec["b"], solid=collider == "Building")
    for name, g in GROUND.items():
        if name[0] == "T":
            if part == ("South" if name == "T4" else "North"):
                tower(m, name)
        elif sec["a"] < g["s"] < sec["b"]:
            (abutment if name[0] == "A" else bent)(m, name)
    if part == "Arch":
        ribs(m)
    return m, sec


# --- into Blender ---------------------------------------------------------- #
def material(key):
    name = "_".join(MATS[key])
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat["bb_key"] = key
    return mat


def place(sec, p):
    """(s, w, z) to the section's own axes."""
    s, w, z = p
    d = 0.01
    (e0, n0), (e1, n1) = bm.axis(SITE, [s - d, s + d])
    ue, un = (e1 - e0) / (2 * d), (n1 - n0) / (2 * d)
    e, n = (e0 + e1) / 2 - un * w - sec["e"], (n0 + n1) / 2 + ue * w - sec["n"]
    b = math.radians(SITE["bearing"])
    return (e * math.sin(b) + n * math.cos(b), -e * math.cos(b) + n * math.sin(b), z - sec["y"])


def to_object(m, sec, name, coll, collider=""):
    keys = []
    me = bpy.data.meshes.new(name)
    cache = {}

    def pl(p):
        k = tuple(round(v, 4) for v in p)
        if k not in cache:
            cache[k] = place(sec, p)
        return cache[k]

    def key(mat):
        k = mat if not collider else "c_asphalt" if mat == "asphalt" else "c_concrete"
        if k not in keys:
            keys.append(k)
        return keys.index(k)
    me.from_pydata([pl(p) for p in m.v], [], [list(i) for i, _m, _u in m.f])
    idx = [key(mat) for _i, mat, _u in m.f]
    for k in keys:
        me.materials.append(material(k))
    me.polygons.foreach_set("material_index", idx)
    if not collider:
        uv = me.uv_layers.new(name="UVMap")
        for poly, (ids, _mat, given) in zip(me.polygons, m.f):
            pts = [m.v[i] for i in ids]
            if given is None:
                a = [pts[1][i] - pts[0][i] for i in range(3)]
                b = [pts[-1][i] - pts[0][i] for i in range(3)]
                n = [abs(a[1] * b[2] - a[2] * b[1]), abs(a[2] * b[0] - a[0] * b[2]),
                     abs(a[0] * b[1] - a[1] * b[0])]
                if n[2] >= max(n[0], n[1]):
                    given = [(p[0] / TILE_M, p[1] / TILE_M) for p in pts]
                elif n[1] >= n[0]:
                    given = [(p[0] / TILE_M, p[2] / TILE_M) for p in pts]
                else:
                    given = [(p[1] / TILE_M + .37, p[2] / TILE_M) for p in pts]
            for li, q in zip(poly.loop_indices, given):
                uv.data[li].uv = q
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    bmx = bmesh.new()
    bmx.from_mesh(me)
    bmesh.ops.remove_doubles(bmx, verts=bmx.verts, dist=0.0005)
    bmesh.ops.dissolve_degenerate(bmx, edges=bmx.edges, dist=0.0005)
    bmesh.ops.triangulate(bmx, faces=bmx.faces)
    bmx.to_mesh(me)
    bmx.free()
    if collider:
        ob["usage"] = collider
        ob.display_type = "WIRE"
    else:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.set_sharp_from_angle(angle=math.radians(50))
        mod = ob.modifiers.new("wn", "WEIGHTED_NORMAL")
        mod.keep_sharp = True
        dg = bpy.context.evaluated_depsgraph_get()
        new = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
        ob.modifiers.clear()
        ob.data = new
        new.name = name
    return ob


def scene():
    """All sections, as one collection each; {part: {what: triangles}}."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    counts = {}
    for part in PARTS:
        name = f"{NAME}_{part}"
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
        counts[part] = {}
        for lod in range(4):
            m, sec = build(part, lod)
            ob = to_object(m, sec, f"{name}_LOD{lod}", coll)
            counts[part][f"LOD{lod}"] = len(ob.data.polygons)
        for usage, lod, tail in (("Building", 2, ""), ("FireView", 1, "_FireGeo")):
            m, sec = build(part, lod, usage)
            ob = to_object(m, sec, f"UTM_{name}{tail}", coll, usage)
            counts[part][usage] = len(ob.data.polygons)
    return counts


def export(folder):
    """FBX per section with the arguments of Enfusion Blender Tools 1.x."""
    os.makedirs(folder, exist_ok=True)
    for part in PARTS:
        name = f"{NAME}_{part}"
        path = os.path.join(folder, name + ".fbx")
        bpy.ops.export_scene.fbx(
            filepath=path, collection=name, global_scale=1.0, check_existing=False,
            use_selection=False, object_types={"MESH", "OTHER", "EMPTY", "ARMATURE"},
            use_custom_props=True, add_leaf_bones=False, bake_anim=False)
        print(f"  {path}: {os.path.getsize(path) / 1e6:.2f} MB")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    for part, c in scene().items():
        print(f"  {part}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    for flag, do in (("--fbx", export),
                     ("--blend", lambda p: bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(p)))):
        if flag in args:
            do(args[args.index(flag) + 1])
