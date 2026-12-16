"""Biome Brain's own redwoods and alders in a finished bundle, in place of the stock
spruce and alder: own_trees.py <bundle>. Optional, no build calls it.

objects/canyon.csv: every standing spruce and every alder of 0.65 of its size or more.
objects/trees.csv: the lone spruces within NEAR_M of a redwood forest or of the canyon's
own trees. handoff/vegetation_outlines.txt: the types redwood and riparian become
redwood_own and riparian_own, which the Workbench plugin fills with the same models.
Each tree keeps its place, its heading and its height. Ivy round an alder's trunk goes
with it (the sleeve fits the stock trunk). Run it after the last objects step: that
writes the stock trees again."""
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "src")]
from biome_brain.canyonplants import MODELS  # noqa: E402

P = "Prefabs/Vegetation/BiomeBrain/"
# height in metres at scale 1
REDWOOD = {"15": ("{B1B5B7A1C0DE0660}" + P + "BB_Redwood_15m_01.et", 15.0), "34": ("{B1B5B7A1C0DE066A}" + P + "BB_Redwood_34m_01.et", 34.0),
           "40": ("{B1B5B7A1C0DE0661}" + P + "BB_Redwood_40m_01.et", 40.0), "55": ("{B1B5B7A1C0DE0662}" + P + "BB_Redwood_55m_01.et", 55.0)}
ALDER = {k: "{B1B5B7A1C0DE066%d}" % n + P + f"BB_Alder_01_{k}.et" for k, n in zip("ABCD", (3, 4, 5, 6))}
ALDER_H = {'A': 17.1, 'B': 12.8, 'C': 19.2, 'D': 21.7}   # Alder(form).h of alder.py
NEAR_M = 60.0
TRAIL_M = 6.0              # nearer a road or trail only the upright alders (C, D) stand
ALDER_LEAST = 0.65         # a smaller one is thicket brush and stays
ROW = re.compile(r'^"([^"]+)" (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+)(.*)$')


def redwood(h, odd):
    k = "15" if h < 21 else "34" if h < (36 if odd else 33) else "40" if h < 47 else "55"
    return REDWOOD[k][0], h / REDWOOD[k][1]


def alder_pick(h, n, near_trail):
    """The upright ones beside a trail; the arched one only for small crowns in the open."""
    forms = "CD" if near_trail else "ABC" if h < 15 else "ACD"
    k = forms[n % len(forms)]
    return ALDER[k], h / ALDER_H[k]


def road_points(bundle):
    """Points of all roads and trails, about 2 m apart, from roads.layer."""
    out, origin, last = [], None, None
    with open(os.path.join(bundle, "roads.layer"), encoding="utf-8") as f:
        for line in f:
            t = line.split()
            if len(t) == 4 and t[0] == "coords":
                origin, last = (float(t[1]), float(t[3])), None
            elif len(t) == 4 and t[0] == "Position" and origin:
                q = np.array((origin[0] + float(t[1]), origin[1] + float(t[3])))
                a = q if last is None else last
                n = max(1, int(np.hypot(*(q - a)) / 2))
                out += [a + (q - a) * (i + 1) / n for i in range(n)]
                last = q
    return np.array(out)


def swap(bundle):
    from scipy.spatial import cKDTree
    done = {}
    stock = {v[0]: (k, v[1]) for k, v in MODELS.items() if k.startswith(("redwood_3", "alder_"))}
    roads = cKDTree(road_points(bundle))
    obj = os.path.join(bundle, "objects")
    read = lambda p: open(p, encoding="utf-8", newline="").read().splitlines()          # noqa: E731
    write = lambda p, l: open(p, "w", encoding="utf-8", newline="").write("\n".join(l) + "\n")  # noqa: E731

    def line(m, prefab, scale):
        done[prefab] = done.get(prefab, 0) + 1
        return f'"{prefab}" ' + " ".join(m.groups()[1:7]) + f" {scale:.2f}" + m.group(9)

    path = os.path.join(obj, "canyon.csv")
    rows, where, changed = read(path), [], []
    for n, l in enumerate(rows):
        m = ROW.match(l)
        if not m or m.group(1) not in stock:
            continue
        kind, tall = stock[m.group(1)]
        x, z, s = float(m.group(2)), float(m.group(4)), float(m.group(8))
        if kind.startswith("redwood"):
            rows[n] = line(m, *redwood(tall * s, n % 2))
        elif s >= ALDER_LEAST:
            rows[n] = line(m, *alder_pick(tall * s, int(x * 7 + z * 13), roads.query((x, z))[0] < TRAIL_M))
            changed.append((x, z))
        where.append((x, z))
    if changed:
        near, keep = cKDTree(changed), []
        for l in rows:
            m = ROW.match(l)
            if m and m.group(1) == MODELS["ivy_sleeve"][0] and near.query((float(m.group(2)), float(m.group(4))))[0] < 1.2:
                done["ivy sleeves left out"] = done.get("ivy sleeves left out", 0) + 1
                continue
            keep.append(l)
        rows = keep
    write(path, rows)

    path, own = os.path.join(bundle, "handoff", "vegetation_outlines.txt"), False
    rows = read(path)
    for n, l in enumerate(rows):
        t = l.split()
        if t and t[0] == "AREA":
            own = t[1] in ("redwood", "redwood_own")
            rows[n] = re.sub(r"^AREA (redwood|riparian) ", r"AREA \1_own ", l)
            done["areas"] = done.get("areas", 0) + (rows[n] != l)
        elif own and len(t) == 2:
            where.append((float(t[0]), float(t[1])))
    write(path, rows)

    path = os.path.join(obj, "trees.csv")
    rows = read(path)
    if where:
        near = cKDTree(where)
        for n, l in enumerate(rows):
            m = ROW.match(l)
            if m and stock.get(m.group(1), ("",))[0].startswith("redwood") and near.query((float(m.group(2)), float(m.group(4))))[0] < NEAR_M:
                rows[n] = line(m, *redwood(stock[m.group(1)][1] * float(m.group(8)), n % 2))
    write(path, rows)
    return done


if __name__ == "__main__":
    for k, v in sorted(swap(sys.argv[1]).items()):
        print(f"{v:6d} {k}")
