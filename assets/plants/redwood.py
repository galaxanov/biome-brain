"""Coast redwoods (Sequoia sempervirens) of 15, 34, 40 and 55 m, made from measures:
trunk, crown share and habit from USFS Silvics and conifers.org, crown width from
NC State, the tallest in Big Sur about 61 m (UC Press).

Each level is built anew from the same skeleton: fewer sides, fewer and larger
sprays. build(form, lod) gives the mesh; plants.py exports it.
"""
import math
import random

import numpy as np

import plantkit as pk

TAU = math.tau
FORMS = {  # height, trunk at breast height, first green branch, crown radius, branches, seed
    "15": dict(h=15.0, d=.30, base=1.2, r=2.1, n=112, seed=3, rise=(-14, 46), tile=.9),
    "34": dict(h=34.0, d=.80, base=9.0, r=3.5, n=176, seed=12, rise=(-30, 42), tile=1.1),
    "40": dict(h=40.0, d=1.05, base=13.0, r=4.0, n=205, seed=5, rise=(-32, 40), tile=1.15),
    "55": dict(h=55.0, d=2.0, base=19.0, r=5.2, n=215, seed=8, rise=(-34, 30), tile=1.3),
}
NAMES = {"15": "BB_Redwood_15m_01", "34": "BB_Redwood_34m_01", "40": "BB_Redwood_40m_01", "55": "BB_Redwood_55m_01"}
LODS = 4


def flutes(rng, n):
    """n rounded lobes of uneven width with sharp creases between them: f(angle), 0 in
    a crease, 1 on a ridge."""
    w = np.array([rng.uniform(.55, 1.45) for _ in range(n)])
    edge = np.concatenate([[0], np.cumsum(w / w.sum())]) * TAU
    deep = [rng.uniform(.55, 1) for _ in range(n)]

    def f(a):
        a %= TAU
        k = min(int(np.searchsorted(edge, a, "right")) - 1, n - 1)
        x = (a - edge[k]) / (edge[k + 1] - edge[k])
        return 1 - deep[k] * (1 - math.sin(math.pi * x) ** .55)
    return f


class Redwood:
    def __init__(self, form):
        self.p = p = FORMS[form]
        self.rng = r = random.Random(p["seed"])
        self.h, self.d, self.old = p["h"], p["d"], form == "55"
        self.f = flutes(r, {"15": 6, "34": 8, "40": 9, "55": 12}[form])
        self.roots = flutes(r, {"15": 4, "34": 5, "40": 6, "55": 7}[form])
        self.burls = [(r.uniform(0, TAU), r.uniform(.3, 1.9), r.uniform(.10, .2)) for _ in range(0 if form == "15" else 3)]
        self.lean = (r.uniform(-1, 1) * .006 * self.h, r.uniform(-1, 1) * .006 * self.h)
        self.bend = r.uniform(0, TAU)
        self.stems = [dict(z0=-.5, z1=self.h * (.80 if self.old else 1), x=(0, 0), r=p["r"])]
        if self.old:                       # the old top broke: three leaders took over
            for k, (top, out) in enumerate(((1.0, .5), (.93, .9), (.87, 1.0))):
                a = self.bend + k * 2.2
                self.stems.append(dict(z0=self.h * (.70 + .025 * k), z1=self.h * top, a=a, out=out))
        self.skeleton()

    # --- the trunk --- #
    def axis(self, z):
        t = max(z, 0) / self.h
        s = math.sin(t * 5 + self.bend) * .004 * self.h * t
        return np.array((self.lean[0] * t * t + s, self.lean[1] * t * t - s * .6, z))

    def radius(self, z):
        """A column: hardly thinner until the crown, then to a point."""
        z1, r = self.stems[0]["z1"], self.d / 2
        t = min(max(z - 1.37, 0) / (z1 - 1.37), 1)
        body = 1 - .62 * t - .22 * t ** 3 - (.13 if not self.old else .0) * t ** 8
        flare = .42 * math.exp(-max(z, -.3) / (.35 + .55 * self.d)) if z < 12 else 0
        return r * (body + flare)

    def shape(self, z):
        near = math.exp(-max(z, 0) / (.5 + .7 * self.d))
        groove = .07 + .10 * math.exp(-max(z, 0) / (3 * self.d + 1))
        groove *= max(0, 1 - z / (self.h * .8))
        turn = .05 * z / self.d / 3

        def f(a):
            q = 1 + groove * (self.f(a + turn) - .75) * 2 + .30 * near * (self.roots(a) - .6)
            for b, bz, size in self.burls:
                da = (a - b + math.pi) % TAU - math.pi
                q += size * math.exp(-(da / .28) ** 2 - ((z - bz) / (.22 * self.d + .1)) ** 2)
            return q
        return f

    def trunk(self, m, lod):
        z1 = self.stems[0]["z1"]
        if lod == 0:
            zs = [-.5, 0, .18, .45, .8, 1.2, 1.7, 2.4, 3.4, 5] if self.d > .5 else [-.4, 0, .15, .4, .9, 1.8, 3]
            zs += list(np.linspace(zs[-1], z1, 13 if self.d > .5 else 8)[1:])
            big = {"15": 14, "34": 30, "40": 34, "55": 44}[self.form]
            sides = [big if z < 2 else int(big * .72) if z < 6 else max(8, int(big * .42)) if z < self.p["base"] else 8 if z < z1 * .8 else 5 for z in zs]
        else:
            n = (0, 9, 6, 4)[lod]
            zs = [-.5, 0, .7, 2.2] + list(np.linspace(6 if self.d > .5 else 4, z1, n - 2)) if lod < 3 else [-.5, 1.2, z1]
            sides = [{1: 14, 2: 7, 3: 4}[lod] if z < 6 else {1: 8, 2: 5, 3: 3}[lod] for z in zs]
        rad = [self.radius(z) for z in zs]
        around = max(2, round(TAU * self.d / 2 / self.p["tile"])) if self.d > .5 else 1
        shapes = [self.shape(z) if lod < 2 else (lambda a: 1.0) for z in zs]
        pk.tube(m, [self.axis(z) for z in zs], rad, sides, "bark", [self.wind(z) for z in zs],
                tile=(self.p["tile"], self.p["tile"] * 2), shape=lambda i, a: shapes[i](a), around=around, cap=self.old)
        for s in self.stems[1:]:
            path, rr = self.leader(s, 5 if lod == 0 else 3 if lod < 3 else 2)
            pk.tube(m, path, rr, [{0: 7, 1: 5}.get(lod, 3)] * len(path), "bark", [self.wind(q[2]) for q in path],
                    tile=(self.p["tile"], self.p["tile"] * 2), around=1)

    def leader(self, s, n):
        c, path = self.axis(s["z0"]), []
        for i in range(n):
            t = i / (n - 1)
            o = s["out"] * self.p["r"] * .42 * (1 - (1 - t) ** 2.2)
            path.append(c + np.array((math.cos(s["a"]) * o, math.sin(s["a"]) * o, (s["z1"] - s["z0"]) * t)))
        r0 = self.d * .17
        return path, [r0 * (1 - .93 * i / (n - 1)) for i in range(n)]

    def wind(self, z, branch=0.0, leaf=0.0):
        return (max(0.0, z / self.h) ** 1.5, branch, leaf)

    # --- branches and sprays, once for all levels --- #
    def outline(self, t):
        """Crown radius, 0 at its foot to 1 at the top."""
        if self.old:
            return min(1, .55 + t * 2.2) * (1 - max(0, t - .55) / .62) ** .8
        if self.d < .5:
            return min(1, .75 + t) * (1 - t) ** .75 + .06
        return min(1, .5 + t * 2.4) * (1 - max(0, t - .22) / .80) ** .85 + .04

    def skeleton(self):
        r, p = self.rng, self.p
        self.form = str(int(self.h))
        base, self.limbs, self.sprays = p["base"], [], []
        gap = [(r.uniform(base, self.h * .9), r.uniform(0, TAU)) for _ in range(4)]
        turn, i = r.uniform(0, TAU), 0
        while len(self.limbs) < p["n"]:
            i += 1
            u = r.random() if i % 3 else len(self.limbs) / p["n"]
            t = u ** .9 * .985
            z = base + (self.h - base) * t
            turn += 2.4 + r.uniform(-.35, .35)
            a = turn
            if self.d > .5 and any(abs(z - gz) < 1.5 and abs((a - ga + math.pi) % TAU - math.pi) < .9 for gz, ga in gap):
                continue                    # sky between the branches
            root, size = self.axis(z), self.radius(z)
            if self.old and z > self.h * .72:
                s = r.choice([q for q in self.stems[1:] if q["z1"] > z + .5] or self.stems[1:2])
                path, rr = self.leader(s, 5)
                q = min(max((z - s["z0"]) / (s["z1"] - s["z0"]), 0), .999) * 4
                k = int(q)
                root, size = path[k] + (path[k + 1] - path[k]) * (q - k), rr[k]
            ln = p["r"] * self.outline(t) * r.uniform(.62, 1.12)
            ln *= .7 if self.old and z > self.h * .78 else 1
            lo, hi = p["rise"]
            el = math.radians(lo + (hi - lo) * t ** 1.2 + r.gauss(0, 7))
            self.limb(root, a, el, max(ln, .35), size, t)
        # the leader's own tip, short shoots on the bare trunk, dead stubs
        for s in ([self.stems[0]] if not self.old else self.stems[1:]):
            tip = self.axis(self.h) if not self.old else self.leader(s, 5)[0][-1]
            for k in range(4):
                a = k * TAU / 4
                self.sprays.append(dict(p=tip - np.array((0, 0, .8)), d=(math.cos(a) * .22, math.sin(a) * .22, 1), len=1.15 if self.d > .5 else .85,
                                        cell="sun", b=1.0, rank=r.random(), droop=0, top=True))
        if self.d > .5:
            for k in range(34 if not self.old else 46):
                z, a = r.uniform(1.0, base) if k % 4 else r.uniform(.2, 2.5), r.uniform(0, TAU)
                q = self.axis(z) + np.array((math.cos(a), math.sin(a), 0)) * self.radius(z) * .92
                self.sprays.append(dict(p=q, d=(math.cos(a), math.sin(a), r.uniform(-.2, .8)), len=r.uniform(.45, .95), cell="shoot",
                                        b=.2, rank=.55 + .45 * r.random(), droop=.5, trunk=True))
            for k in range(9):
                z, a = r.uniform(base * .35, base * 1.1), r.uniform(0, TAU)
                self.limb(self.axis(z), a, r.uniform(-.5, .05), r.uniform(.6, 1.7), self.radius(z), 0, dead=True)

    def limb(self, root, a, el, ln, size, t, dead=False):
        r = self.rng
        d = np.array((math.cos(a) * math.cos(el), math.sin(a) * math.cos(el), math.sin(el)))
        side = np.array((-math.sin(a), math.cos(a), 0.0))
        pts = [root + d * size * .6]
        sag = r.uniform(.10, .26) * (1 - .6 * t) * ln
        up = r.uniform(.05, .22) * ln if not dead else -.08 * ln
        sway = r.uniform(-.12, .12) * ln
        for k in (1, 2, 3):
            s = k / 3
            pts.append(root + d * (size * .6 + ln * s) + np.array((0, 0, -sag * math.sin(s * 2.6) + up * s ** 3)) + side * sway * s * s)
        r0 = min(.012 + .017 * ln + .012 * self.d, size * .6)
        limb = dict(p=pts, r=r0, rank=r.random(), len=ln, dead=dead)
        self.limbs.append(limb) if not dead else self.__dict__.setdefault("stubs", []).append(limb)
        if dead:
            for s in (.45, .8):
                self.sprays.append(dict(p=self.on(pts, s), d=d + side * r.choice((-.8, .8)), len=r.uniform(.8, 1.3), cell="dead",
                                        b=s, rank=.5 + .5 * r.random(), droop=.25))
            return
        # boughs standing along the limb like curtains, flat ones over them, and dark
        # short ones close to the trunk, so that no sky shows through the middle
        top = t > .93
        small = t > .70
        up = np.array((0, 0, 1.0))

        def bough(s, yaw, length, cell, lift=0.0, **more):
            q = d * math.cos(yaw) + side * math.sin(yaw) + up * lift
            self.sprays.append(dict(p=self.on(pts, s), d=q, len=length, cell=cell, b=s, **more))
        hang = ["hang_a", "hang_b"]
        r.shuffle(hang)
        full = ln + (.45 if not small else .62)
        if not top:
            bough(.02, r.uniform(-.08, .08), full * r.uniform(.95, 1.1), hang[0], hang=True, rank=.45 * r.random(), droop=r.uniform(.05, .22), roll=r.uniform(-.35, .35))
            bough(.22, r.choice((-1, 1)) * r.uniform(.25, .55), full * r.uniform(.62, .85), hang[1], hang=True, rank=.15 + .85 * r.random(), droop=r.uniform(.1, .3), roll=r.uniform(-.5, .5))
            if r.random() < (.35 if small else .75):
                bough(.0, r.choice((-1, 1)) * r.uniform(.6, 1.1), min(full * .62, 2.2), r.choice(hang), hang=True, rank=.2 + .8 * r.random(), droop=.2, roll=r.uniform(-.5, .5), inner=True)
        flat = ["flat_a", "flat_b"]
        r.shuffle(flat)
        high = "sun" if t > .55 else flat[0]
        bough(.12 if small else .18, r.uniform(-.2, .2), full * (1.0 if small else .80), high, rank=.5 * r.random(), droop=r.uniform(.15, .45) * (1 - .6 * t), roll=r.gauss(0, .40))
        for k in (-1, 1):
            bough(r.uniform(.25, .50), k * r.uniform(.45, .85), full * r.uniform(.48, .66), "sun" if small else r.choice(flat), lift=r.uniform(-.25, .05),
                  rank=.2 + .8 * r.random(), droop=r.uniform(.2, .5) * (1 - .6 * t), roll=k * r.uniform(.15, .9))

    @staticmethod
    def on(pts, s):
        s = min(s, .9999) * (len(pts) - 1)
        k = int(s)
        return pts[k] + (pts[k + 1] - pts[k]) * (s - k)

    def build(self, lod, cells):
        m = pk.Mesh()
        self.trunk(m, lod)
        for b in self.limbs + self.__dict__.get("stubs", []):
            if lod == 3 or lod == 2 and (b["dead"] or b["len"] < self.p["r"] * .62) or lod == 1 and b["dead"] and b["rank"] > .5:
                continue
            keep = (0, 1, 2, 3) if lod == 0 else (0, 2, 3) if lod == 1 else (0, 3)
            path = [b["p"][k] for k in keep]
            pk.tube(m, path, [b["r"] * (1 - .85 * k / 3) for k in keep], [4 if lod == 0 and b["r"] > .06 else 3] * len(path), "bark",
                    [self.wind(q[2], k / 3) for q, k in zip(path, keep)], tile=(.9, 1.8), around=1)
        share, grow, segs = [(1, 1, 2), (.80, 1.08, 2), (.48, 1.28, 1), (.27, 1.65, 1)][lod]
        for s in self.sprays:
            if s["rank"] > share and not (s.get("top") and lod < 3):
                continue
            g = 1 if s.get("top") else grow if not s.get("trunk") else 1.1
            ln = s["len"] * g
            d = pk.unit(s["d"])
            side = np.cross((0, 0, 1.0), d) if abs(d[2]) < .9 else np.array((1.0, 0, 0))
            if s.get("top"):
                side = np.cross(d, (d[1], -d[0], .2))
            side = pk.unit(side)
            roll = s.get("roll", 0)
            side = side * math.cos(roll) + np.cross(d, side) * math.sin(roll)
            if s.get("hang"):                    # the sheet stands upright, its upper edge up
                side = pk.unit(np.array((0, 0, 1.0)) - d * d[2])
                side = side * math.cos(roll) + np.cross(d, side) * math.sin(roll)
            root, z = np.asarray(s["p"]), s["p"][2]

            def normal(q):
                o = q - self.axis(q[2])
                flat = math.hypot(o[0], o[1]) or 1
                return (o[0] / flat * .75, o[1] / flat * .75, .62 + .25 * (z / self.h))
            wide = min(.42, 1.05 / ln) if s.get("hang") else .25 if s["cell"] in ("dead", "shoot") else .5
            pk.card(m, root, d, side, ln, ln * wide, cells[s["cell"]], "leaf",
                    lambda t: self.wind(z, s["b"], t), normal, segs=segs if s.get("hang") or lod == 0 and s["rank"] < .3 else 1, fold=.0 if s.get("hang") else .30,
                    droop=s["droop"], half=bool(s.get("hang")) or lod >= 1 or s["rank"] > .6)
        return m

    def collider(self):
        """The trunk alone: people, bullets and sight meet the same shape."""
        m = pk.Mesh()
        z1 = self.stems[0]["z1"]
        zs = [-.5, .05, .9, 2.5, self.h * .35, min(z1, self.h * .8)]
        pk.tube(m, [self.axis(z) for z in zs], [self.radius(z) * .98 for z in zs], [8] * 6, "bark", [0] * 6, cap=True)
        return m
