"""Western sword fern (Polystichum munitum) in three sizes, as ground cover: even
rosettes of arching fronds in three rings, with the brown ones of last year lying
flat under them. Sizes after FEIS: in the redwood forest nearest to Big Sur the
fronds are about knee high, so S and M are the common ones.
"""
import math
import random

import numpy as np

import plantkit as pk

TAU = math.tau
#        frond length, green fronds, dead fronds, seed: height about .45, .75 and 1.1 m
FORMS = {"S": (.62, 15, 2, 2), "M": (.98, 22, 4, 4), "L": (1.42, 31, 6, 9)}
NAMES = {k: f"BB_SwordFern_{k}_01" for k in FORMS}
LODS = 4


class Fern:
    def __init__(self, form):
        self.len, n, dead, seed = FORMS[form]
        self.r = r = random.Random(seed)
        self.h = self.len * .8
        self.fronds = []
        turn = r.uniform(0, TAU)
        for i in range(n):
            ring = (i + .5) / n                        # 0 the heart, 1 the skirt
            turn += 2.4 + r.uniform(-.25, .25)
            self.fronds.append(dict(
                a=turn, el=math.radians(82 - 48 * ring ** .9 + r.gauss(0, 4)), bend=math.radians(52 + 38 * ring + r.gauss(0, 9)),
                len=self.len * (.80 + .28 * math.sin(math.pi * min(1, ring + .25))) * r.uniform(.84, 1.1), twist=r.gauss(0, .22),
                cell="fresh" if ring < .25 else r.choice(("old_a", "old_b", "old_a", "old_b", "short")), rank=(i * .618) % 1, r=.015 + .035 * ring))
        for i in range(dead):
            self.fronds.append(dict(a=r.uniform(0, TAU), el=math.radians(r.uniform(10, 24)), bend=math.radians(r.uniform(35, 55)),
                                    len=self.len * r.uniform(.6, .85), twist=r.gauss(0, .4), cell="dead", rank=.3 + .7 * r.random(), r=.05))

    def build(self, lod, cells):
        m = pk.Mesh()
        share, segs, grow = [(1, 5, 1), (.80, 3, 1.12), (.48, 2, 1.4), (.24, 1, 1.9)][lod]
        # evenly round the plant, so that no side goes bald with distance
        ring = sorted((f for f in self.fronds if lod < 2 or f["cell"] != "dead"), key=lambda f: f["a"] % TAU)
        n = max(5, round(share * len(self.fronds)))
        for f in [ring[int(i * len(ring) / n)] for i in range(min(n, len(ring)))]:
            c, s = math.cos(f["a"]), math.sin(f["a"])
            out = np.array((c, s, 0))
            side = np.array((-s, c, 0)) * math.cos(f["twist"]) + np.array((0, 0, 1)) * math.sin(f["twist"])
            p = out * f["r"] * self.len + np.array((0, 0, -.05))
            fine, path = 20, [p]
            for k in range(fine):
                t = (k + .5) / fine
                e = f["el"] - f["bend"] * t ** 1.35 * 1.15
                p = p + (out * math.cos(e) + np.array((0, 0, math.sin(e)))) * f["len"] / fine
                p[2] = max(p[2], .012 + .02 * t) if t > .2 else p[2]
                path.append(p)
            path = [path[round(i * fine / segs)] for i in range(segs + 1)]
            mid = np.array((0, 0, self.h * .25))

            def normal(q):
                d = pk.unit(np.asarray(q) - mid)
                return d * .7 + np.array((0, 0, .75))
            cell = dict(cells[f["cell"]])
            pk.frond(m, path, side, f["len"] * .2 * grow, cell, "leaf",
                     lambda t: (max(0.0, t) ** 1.5, t, t), normal, fold=.34)
        return m
