"""Where each model touches the ground, read from its mesh: makes
src/biome_brain/model_feet.py and the Workbench plugin's copy of it,
enfusion/scripts/WorkbenchGame/BiomeBrain/BB_ModelFeet.c (read-only on the
game's .pak files; needs lz4).

    python scripts/measure_feet.py [resource | file with resource names ...]

Measures every prefab named in the sources, the plugin, docs/site-prefabs.md,
placements/ and the table made before, and the ones given. Run it again when a
new model is used: a model that is not in the table is seated by its bounding
box, which knows no foundation.

A foot is a place on the outer edge of the part of the model that reaches its
own ground line (y = 0 of the model, TOUCH_M over it at most), with the lowest
point of the mesh there: a wall's foundation, a post's end, a tree's root, the
underside of a bench's leg. What hangs higher (eaves, crowns, rails) is no
foot."""
from __future__ import annotations

import glob
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, os.path.join(ROOT, "src")]
import meshread  # noqa: E402
import pakread as P  # noqa: E402
from biome_brain import grounding, wirefence, woodrail  # noqa: E402

TOUCH_M = 0.1
RES = re.compile(r"\{[0-9A-F]{16}\}Prefab[^\s`'\"|,)*]+?\.et")
SKIP = re.compile(r"WEGenerators|/World/|/Bridges?/|BB_SeaCave|BB_Footbridge|BB_DoorStep|BB_WireFence|BB_GuardRail|/Characters/|/Vehicles/")
OUT = os.path.join(ROOT, "src", "biome_brain", "model_feet.py")


def _cloud(t, h):
    """Points on the triangles `t`, at most `h` apart."""
    e = np.linalg.norm(t[:, [1, 2, 0]] - t, axis=2).max(1)
    n = np.clip(np.ceil(e / h), 1, 80).astype(int)
    out = [t.reshape(-1, 3)]
    for k in np.unique(n[n > 1]):
        q = t[n == k]
        i, j = np.meshgrid(np.arange(k + 1), np.arange(k + 1))
        on = i + j <= k
        i, j = i[on] / k, j[on] / k
        out.append((q[:, None, 0] * (1 - i - j)[None, :, None] + q[:, None, 1] * i[None, :, None]
                    + q[:, None, 2] * j[None, :, None]).reshape(-1, 3))
    return np.concatenate(out)


def _under(t, h):
    """Middle (x, z) and lowest y of every h x h square the model touches the ground in."""
    p = _cloud(t[t[:, :, 1].min(1) <= TOUCH_M], h)
    p = p[p[:, 1] <= TOUCH_M]
    c, inv = np.unique(np.floor(p[:, [0, 2]] / h).astype(int), axis=0, return_inverse=True)
    y = np.full(len(c), np.inf)
    np.minimum.at(y, inv.ravel(), p[:, 1])
    return (c + 0.5) * h, y


def feet_of(tris, bounds, kind):
    """The feet [(x, z, y)] of a mesh."""
    floor = bounds[1]
    if floor > TOUCH_M:                              # a wreck on its wheels: no triangle that low
        tris = tris - np.array([0, floor, 0], "f4")
    xz, y = _under(tris, 0.25)
    size = max(np.ptp(xz[:, 0]), np.ptp(xz[:, 1])) + 0.1
    h = float(np.clip(size / 40, 0.03, 0.25))
    xz, y = _under(tris, h)
    if kind == "piece":
        # posts and stretches along the piece (model X), both faces of a wide wall
        x0, x1 = bounds[0], bounds[3]
        bins = np.linspace(x0, x1, 10)
        out = []
        wide = np.ptp(xz[:, 1]) > 0.5
        for a, b in zip(bins, bins[1:]):
            on = (xz[:, 0] >= a) & (xz[:, 0] < b)
            for side in ((xz[:, 1] >= 0), (xz[:, 1] < 0)) if wide else (np.ones(len(xz), bool),):
                k = np.nonzero(on & side)[0]
                if len(k):
                    # in a bin the part that goes into the ground carries: a paling between
                    # two posts may end at the ground line
                    deep = k[np.argmin(y[k])]
                    z = xz[k, 1][np.argmax(np.abs(xz[k, 1]))] if wide else xz[deep, 1]
                    out.append((xz[deep, 0], z, y[deep]))
        # posts stand in the ground; palings and netting between them end over it
        posts = [f for f in out if f[2] < -0.15]
        return posts or out
    mid = (xz.min(0) + xz.max(0)) / 2
    half = np.maximum((xz.max(0) - xz.min(0)) / 2, h)
    u = (xz - mid) / half
    n = 16 if size > 2.5 else 8
    sector = np.round(np.arctan2(u[:, 0], u[:, 1]) / (2 * np.pi / n)).astype(int) % n
    far = np.hypot(u[:, 0], u[:, 1])
    share = grounding.FOOT_SHARE.get(kind, 1.0)
    out = []
    for s in range(n):
        k = np.nonzero(sector == s)[0]
        if not len(k):
            continue
        at = mid + (xz[k[np.argmax(far[k])]] - mid) * share
        near = np.hypot(xz[:, 0] - at[0], xz[:, 1] - at[1]) <= max(0.06 * size, 1.5 * h)
        if not near.any():
            continue
        out.append((at[0], at[1], y[near].min()))
    if kind == "building":                           # a ramp or step that only lies on the ground
        out = [f for f in out if f[2] < -0.02] or out
    return out


def _doors(xob, feet):
    """The outside doors [(x, z, sill y)] of a building, from its door sockets:
    the place in front of the house, half a metre out, where one stands."""
    import struct
    h = meshread.chunks(P.read(xob))[b"HEAD"]
    i, j = h.find(b"Scene_Root\0"), h.find(b"LZO4")
    if i < 0:
        return []
    names, k = [], i
    while True:
        m = re.match(rb"([\x20-\x7e]{1,90})\0", h[k:k + 92])
        if not m:
            break
        names.append(m[1].decode())
        k += len(m[0])
    best = []
    for s in range(k, min(k + 400, j)):              # 36 bytes a bone: ids, position, turn
        got, q = [], s
        while q + 36 <= j:
            f = struct.unpack_from("<7f", h, q + 4)
            if not abs(sum(v * v for v in f[3:]) - 1) < 1e-3 or max(map(abs, f[:3])) > 100:
                break
            got.append(f)
            q += 36
        if len(got) > len(best):
            best = got
        if len(best) > 1:
            break
    pts = np.array(feet, float)[:, :2]
    lo, hi = pts.min(0), pts.max(0)
    out = []
    for name, f in zip(names, best):
        low = name.lower()
        if "door" not in low or "int" in low:
            continue
        # the side of the house the door is in: the nearest edge of its ground
        d = [f[0] - lo[0], hi[0] - f[0], f[2] - lo[1], hi[1] - f[2]]
        s = int(np.argmin(d))
        if d[s] > 3.5:                               # (a porch may lie before it)
            continue
        at = [f[0], f[2]]
        at[s // 2] = (lo, hi)[s % 2][s // 2] + (0.5 if s % 2 else -0.5)
        out.append((at[0], at[1], f[1]))
    return out


def _own_mesh(res):
    """The game's mesh one of our own prefabs shows (the shore rocks)."""
    with open(os.path.join(ROOT, "enfusion", "addon", *res.split("}")[1].split("/")), encoding="utf-8") as f:
        m = re.search(r'Object "\{[0-9A-F]+\}(Assets/[^"]+\.xob)"', f.read())
    return m[1] if m and "/BiomeBrain/" not in m[1] else None


def wanted(args):
    names = {}

    def add(text):
        for r in RES.findall(text):
            if not SKIP.search(r):
                names.setdefault(r[1:17], r)
    for pat in ("src/biome_brain/*.py", "enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c",
                "docs/site-prefabs.md", "placements/**/*.csv"):
        for p in sorted(glob.glob(os.path.join(ROOT, pat), recursive=True)):
            with open(p, encoding="utf-8") as f:
                add(re.sub(r'"\s*\+\s*_\w+\s*\+\s*"', "", f.read()))
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from biome_brain import canyonplants, outcrops, stockmodels
    add("\n".join(stockmodels.all_resources() + list(canyonplants.PREFABS.values())
                  + [v[0] for v in outcrops.OUTCROP_MODELS.values()]))
    for a in args:
        if os.path.exists(a):
            with open(a, encoding="utf-8") as f:
                add(f.read())
        else:
            add(a)
    return sorted(names.values())


def _num(v):
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def main(argv):
    rows, gone = [], []
    for res in wanted(argv):
        try:
            xob = P.mesh_of(res) if "/BiomeBrain/" not in res else _own_mesh(res)
            if not xob or xob.endswith("Default.xob"):
                raise KeyError("no mesh of its own")
            tris, bounds, got, of = meshread.read(xob)
            if not len(tris):
                raise KeyError("mesh not readable")
        except (KeyError, IndexError, ValueError) as e:
            gone.append((res, e))
            continue
        kind = grounding.kind_of(res, bounds)
        feet = feet_of(tris, bounds, kind)
        lift = max(0.0, bounds[1]) if bounds[1] > TOUCH_M else 0.0
        feet = [(a, b, c + lift) for a, b, c in feet]
        if not feet:
            gone.append((res, "touches no ground"))
            continue
        doors = _doors(xob, feet) if kind == "building" else []
        rows.append((res, kind, bounds, grounding.span_of(res, kind, bounds), feet, doors))
    # our own fence and guard rail: from their scripts' numbers, their meshes are made by the build
    rows = sorted(rows + [(res, kind, [0, 0, 0, 0, high], span, feet, doors)
                          for res, (kind, high, span, feet, doors) in {**wirefence.feet(), **woodrail.feet()}.items()])
    head = open(OUT, encoding="utf-8").read().split("FEET = {")[0] if os.path.exists(OUT) else HEAD
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + "FEET = {\n")
        for res, kind, b, span, feet, doors in rows:
            ft = ", ".join("(" + ", ".join(_num(v) for v in p) + ")" for p in feet)
            dr = ", ".join("(" + ", ".join(_num(v) for v in p) + ")" for p in doors)
            f.write(f'    "{res}":\n        ("{kind}", {_num(b[4])}, ({", ".join(_num(v) for v in span)}),\n'
                    f'         ({ft},),\n         ({dr}{"," if dr else ""})),\n')
        f.write("}\n")
    print(f"{len(rows)} models -> {OUT}")
    for res, why in gone:
        print("not measured:", res, "-", why)
    import importlib
    from biome_brain import model_feet
    importlib.reload(model_feet)
    grounding.write_plugin_table()


HEAD = '''"""Where each model touches the ground: made by scripts/measure_feet.py from the
game's own meshes (Arma Reforger 1.x), used by grounding.py and, as
BB_ModelFeet.c, by the Workbench plugin. Do not edit by hand.

resource: (kind, height over the pivot m, (from, to), feet, doors)
  from, to: where a piece of a fence, wall or rail starts and ends on the
        model's X, or a log on its Z (the two places its ends meet the ground);
        a third number is the slope a piece of our own fence is made for
  feet: (x, z, y) in model metres: the outer edge of what reaches the ground,
        and the lowest point of the mesh there (a foundation, a post's end, a root)
  doors: (x, z, sill y) of a building's outside doors: where one stands
        before it, half a metre out of the model's ground, and the sill
"""

'''

if __name__ == "__main__":
    main(sys.argv[1:])
