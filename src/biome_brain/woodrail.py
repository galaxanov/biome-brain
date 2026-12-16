"""Biome Brain's own guard rail: a galvanized W-beam on wooden posts and blocks, as
along Highway 1 (rail top 0.79 m, a post every 1.905 m, a 6 x 8 in post with a
12 in block behind the rail; Caltrans construction manual 4-83, Wisconsin drawing
14B42). Its ends are turned down into the ground, away from the road.

The game's crash barriers stand on steel posts. A profile turns this one on with
`output.objects.guardrail_model: wood` (guardrails.csv).

A piece runs along the model's +X from a joint of the rail; joints lie halfway
between posts. The rail faces +Z, so the road has to be on the left of the way a
piece runs: guardrails.py turns the lines of an entry with `faces_road`. START and
END are pieces of END_M that rise from the ground and go back into it.

The shapes are in assets/fence/rail_shapes.py, the models are built by
assets/fence/build_rail.py, the text files by assets/fence/write_rail.py.
No imports here beyond the standard library: Blender reads this file too.
"""
from __future__ import annotations

PREFABS = "Prefabs/Structures/Walls/BiomeBrain/GuardRail_01"
ASSETS = "Assets/Structures/BiomeBrain/GuardRail_01"
POST_EVERY_M = 1.905
POST_Y = -0.405                    # the posts' middle behind the rail's back
DEPTH_M = 1.0
HEIGHT_M = 0.80
END_M = 3.81
TURN_M = 0.6                       # an end goes this far away from the road
PIECES = [("BB_GuardRail_01_7m6", 7.62), ("BB_GuardRail_01_3m8", 3.81), ("BB_GuardRail_01_1m9", 1.905)]
START, END = "BB_GuardRail_01_Start", "BB_GuardRail_01_End"
PLACED = [p[0] for p in PIECES] + [START, END]
NAMES = PLACED + [n + "_dst" for n in PLACED]               # _dst: hit hard, no prefab of its own


def prefab_guid(name):
    return f"B1B5FE4CE0{0x0400 + NAMES.index(name):06X}"


def model_guid(name):
    return f"B1B5FE4CE0{0x0500 + NAMES.index(name):06X}"


def resource(name):
    return f"{{{prefab_guid(name)}}}{PREFABS}/{name}.et"


def down(x):
    """How far an end has gone down and away (0..1), x metres from its high side."""
    t = min(max((x - 0.5) / (END_M - 0.7), 0.0), 1.0)
    return t * t * (3 - 2 * t)


def entry(cap=None, drop_m=None) -> dict:
    """The guard rail's entry for prefab_mapping.json."""
    out = {"prefab": [resource(n) for n, _ in PIECES], "lengths_m": [p[1] for p in PIECES],
           "slope_tol_m": 0.25, "yaw_offset": 270.0, "scale": 1.0, "faces_road": True,
           "start": resource(START), "end": resource(END), "end_m": END_M}
    for k, v in (("max", cap), ("drop_m", drop_m)):
        if v is not None:
            out[k] = v
    return out


def posts(length):
    """Where a piece's posts stand along it."""
    return [POST_EVERY_M * (k + 0.5) for k in range(round(length / POST_EVERY_M))]


def feet() -> dict:
    """The rows of model_feet.FEET: (kind, height, (from, to), feet, doors)."""
    out = {}
    for name in PLACED:
        ln = dict(PIECES).get(name, END_M)
        rows = []
        for x in posts(ln):
            q = 0.0 if name in dict(PIECES) else down(x if name == END else END_M - x)
            rows.append((round(x, 2), round(POST_Y - TURN_M * q, 2), -DEPTH_M))
        out[resource(name)] = ("piece", HEIGHT_M, (0.0, ln), tuple(rows), ())
    return out
