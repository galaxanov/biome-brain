"""Alders (white alder, Alnus rhombifolia; red alder stands in the same canyons) in
the shapes of a Big Sur creek: grey trunks that lean to the light from one foot, then
bend up; leaves only outside and on top, as a loose ceiling. Heights, trunk widths
and habit from FEIS and Trees and Shrubs Online.
"""
import math
import random

import numpy as np

import plantkit as pk

TAU = math.tau
FORMS = {
    # trunks: compass of the lean (radians), lean at the foot and at the top (degrees from upright), length, radius
    "A": dict(trunks=[(.2, 17, 5, 15.0, .21), (2.2, 11, 4, 15.6, .18), (4.1, 23, 9, 13.6, .16)], clear=.45, limbs=15, reach=3.4, seed=21),
    "B": dict(trunks=[(0.0, 38, 78, 14.0, .21), (2.9, 14, 6, 11.5, .16)], clear=.42, limbs=17, reach=3.1, seed=33),
    "C": dict(trunks=[(1.0, 9, 3, 18.0, .235), (3.7, 14, 5, 16.6, .195)], clear=.50, limbs=19, reach=3.6, seed=45),
    "D": dict(trunks=[(0.5, 4, 2, 20.0, .23)], clear=.56, limbs=28, reach=3.7, seed=57),
}
NAMES = {k: f"BB_Alder_01_{k}" for k in FORMS}
LODS = 4
FOOT = .30                                     # the trunks share one foot


class Alder:
    def __init__(self, form):
        self.p = p = FORMS[form]
        self.r = r = random.Random(p["seed"])
        self.trunks, self.limbs, self.twigs, self.sprays = [], [], [], []
        for k, (a, l0, l1, ln, rad) in enumerate(p["trunks"]):
            n, path = 14, []
            q = np.array((math.cos(a), math.sin(a), 0)) * FOOT * (.25 if len(p["trunks"]) > 1 else 0) + np.array((0, 0, -.45))
            path.append(q)
            wob = r.uniform(0, TAU)
            for i in range(n):
                t = (i + .5) / n
                if form == "B" and k == 0:       # the arch: over, level, and the tip turned up
                    lean = math.radians(l0 + (l1 - l0) * min(1, t * 1.6) - 60 * max(0, t - .72) / .28)
                else:
                    lean = math.radians(l0 + (l1 - l0) * t)
                b = a + .30 * math.sin(t * 5 + wob) * (1 if form != "B" else .5)
                lean += math.radians(3.5) * math.sin(t * 9 + wob)
                q = q + np.array((math.sin(lean) * math.cos(b), math.sin(lean) * math.sin(b), math.cos(lean))) * ln / n
                path.append(q)
            self.trunks.append(dict(p=path, r=rad, len=ln))
        self.h = max(float(q[2]) for t in self.trunks for q in t["p"])
        for t in self.trunks:
            self.crown(t, form)
        self.h = max([self.h] + [float(s["p"][2]) + .8 for s in self.sprays])
        pts = np.array([s["p"] for s in self.sprays])
        self.mid = pts.mean(0) - np.array((0, 0, 1.5))
        self.half = float(np.abs(pts[:, :2]).max()) + 1.5

    @staticmethod
    def on(path, s):
        s = min(max(s, 0), .9999) * (len(path) - 1)
        k = int(s)
        return path[k] + (path[k + 1] - path[k]) * (s - k), pk.unit(path[k + 1] - path[k])

    def radius(self, t, s):
        return t["r"] * (1 - .80 * s ** 1.15) * (1 + .85 * math.exp(-s * t["len"] / .5))

    def crown(self, t, form):
        r, p = self.r, self.p
        turn = r.uniform(0, TAU)
        for i in range(p["limbs"]):
            s = p["clear"] + (1 - p["clear"]) * (i + r.uniform(.15, .85)) / p["limbs"]
            turn += 2.4 + r.uniform(-.4, .4)
            root, d = self.on(t["p"], s)
            x = (s - p["clear"]) / (1 - p["clear"])
            ln = p["reach"] * min(1, .72 + x) * (1 - max(0, x - .45) / 1.0) * r.uniform(.75, 1.15)
            el = math.radians(22 + 34 * x + r.gauss(0, 7))
            out = np.array((math.cos(turn) * math.cos(el), math.sin(turn) * math.cos(el), math.sin(el)))
            out = pk.unit(out + d * .15)
            side = pk.unit(np.cross((0, 0, 1.0), out))
            bow = r.uniform(-.14, .14) * ln
            pts = [root + out * ln * k / 3 + side * bow * math.sin(k) + np.array((0, 0, -.10 * ln * (k / 3) ** 2)) for k in range(4)]
            limb = dict(p=pts, r=min(.012 + .015 * ln, self.radius(t, s) * .7), rank=r.random(), len=ln)
            self.limbs.append(limb)
            for k in range(5):                  # the twigs that carry the leaves
                u = .22 + .74 * (k + r.uniform(.2, .8)) / 5
                q, dd = self.on(pts, u)
                sd = 1 if k % 2 else -1
                a = pk.unit(dd + side * sd * r.uniform(.6, 1.1) + np.array((0, 0, r.uniform(-.05, .35))))
                tl = ln * r.uniform(.28, .42)
                tip = q + a * tl
                self.twigs.append(dict(p=[q, tip], r=.011, rank=r.random()))
                for j in range(4):
                    self.spray(q + a * tl * r.uniform(.35, .95), a + side * r.uniform(-.7, .7), x)
            self.spray(pts[3] - out * .25, out, x, .25)
            for j in range(5):                  # the middle of the crown, between the limbs
                self.spray(self.on(pts, r.uniform(.12, .6))[0], out * .4 + np.array((r.gauss(0, .6), r.gauss(0, .6), r.gauss(.1, .5))), x)
            self.spray(self.on(pts, r.uniform(.5, .8))[0], out + side * r.uniform(-.8, .8), x)
        tip, d = t["p"][-1], self.on(t["p"], .99)[1]
        for k in range(4):
            a = k * TAU / 4 + turn
            self.spray(tip - d * .4, np.array((math.cos(a), math.sin(a), .75)), 1, .2)

    def spray(self, p, d, x, rank=None):
        r = self.r
        d = pk.unit(np.array((d[0], d[1], d[2] * .6 + r.uniform(-.75, .60))))       # every way, or the crown falls into level fans
        self.sprays.append(dict(p=p, d=d, len=r.uniform(1.15, 1.75), cell=r.choice(("full_a", "full_b", "full_a", "full_b", "thin", "cones")),
                                rank=r.random() if rank is None else rank * r.random(), droop=r.uniform(.1, .5), roll=r.uniform(-1.35, 1.35)))

    def wind(self, z, branch=0.0, leaf=0.0):
        return (max(0.0, z / self.h) ** 1.5, branch, leaf)

    def build(self, lod, cells):
        m = pk.Mesh()
        sides = (12, 8, 5, 3)[lod]
        take = [range(15), (0, 1, 2, 4, 6, 8, 10, 12, 14), (0, 2, 5, 9, 14), (0, 5, 14)][lod]
        for t in self.trunks:
            path = [t["p"][i] for i in take]
            f = self.r.random
            lump = [pk.TAU * ((i * .37) % 1) for i in range(15)]
            pk.tube(m, path, [self.radius(t, i / 14) for i in take], [sides if i < 10 else max(3, int(sides * .6)) for i in take], "bark",
                    [self.wind(q[2]) for q in path], tile=(1.0, 1.0), around=1,
                    shape=(lambda i, a: 1 + .05 * math.sin(2 * a + lump[i])) if lod < 2 else None)
        if lod < 3:
            for b in self.limbs:
                if lod == 2 and b["rank"] > .6:
                    continue
                keep = (0, 1, 2, 3) if lod == 0 else (0, 2, 3) if lod == 1 else (0, 3)
                pk.tube(m, [b["p"][k] for k in keep], [b["r"] * (1 - .8 * k / 3) for k in keep], [4 if lod == 0 else 3] * len(keep), "bark",
                        [self.wind(b["p"][k][2], k / 3) for k in keep], tile=(1, 1), around=1)
        if lod == 0:
            for b in self.twigs:
                pk.tube(m, b["p"], [b["r"], .004], [3, 3], "bark", [self.wind(q[2], 1) for q in b["p"]], tile=(1, 1), around=1)
        share, grow, segs = [(1, 1, 1), (.72, 1.15, 1), (.34, 1.6, 1), (.14, 2.3, 1)][lod]
        for s in self.sprays:
            if s["rank"] > share:
                continue
            d = s["d"]
            side = pk.unit(np.cross((0, 0, 1.0), d))
            side = side * math.cos(s["roll"]) + np.cross(d, side) * math.sin(s["roll"])
            z = float(s["p"][2])

            def normal(q):
                o = pk.unit((np.asarray(q) - self.mid) * (1, 1, .8))
                return o * .75 + np.array((0, 0, .55))
            ln = s["len"] * grow
            pk.card(m, s["p"], d, side, ln, ln, cells[s["cell"]], "leaf", lambda t: self.wind(z, 1, t), normal,
                    segs=segs, fold=.22, droop=s["droop"], half=lod >= 1 or s["rank"] > .5)
        return m

    def collider(self):
        m = pk.Mesh()
        for t in self.trunks:
            take = (0, 2, 5, 8, 11)
            pk.tube(m, [t["p"][i] for i in take], [self.radius(t, i / 14) for i in take], [6] * 5, "bark", [0] * 5, cap=True)
        return m
