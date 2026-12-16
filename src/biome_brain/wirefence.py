"""Biome Brain's own ranch fence: wooden posts and four barbed wires, as along
Highway 1 (NRCS California, conservation practice 382A: top wire 1.07 m, posts
of 11 cm or more that show 1.2 m, two-strand wire with barbs every 13 cm).

The game has no such fence; its pole fences stand in without this one. A
profile turns it on with `output.objects.fence_model: wire`: mapped fences
(fences.csv) and road-side fences (roadside_fences.csv) are then laid from it.

A piece runs along the model's +X from the middle of its first post; its wires
end in the middle of the next piece's. Every length is made for seven slopes:
the wires follow the ground and the posts stand upright. The seating rule
(grounding.py, kind "fence") tilts a piece only by what the ground differs from
its own slope, so the posts lean 4 degrees at most between two of the slopes.
Both lengths are measured along the slope, as walk_pieces lays them.

The shapes are in assets/fence/fence_shapes.py, the models are built by
assets/fence/build_fence.py, the text files by assets/fence/write_fence.py.
No imports here beyond the standard library: Blender reads this file too.
"""
from __future__ import annotations

import math

PREFABS = "Prefabs/Structures/Walls/BiomeBrain/WireFence_01"
ASSETS = "Assets/Structures/BiomeBrain/WireFence_01"
POST_EVERY_M = 4.0
DEPTH_M = 0.6                      # a line post's end under the ground
HEIGHT_M = 1.2
RISES = (0.0, 0.15, -0.15, 0.30, -0.30, 0.45, -0.45)      # metres up per metre ahead
LOOKS = ("A", "B")                 # two sets of posts for the common slopes
BRACE_M = 2.4


def _suffix(rise):
    return "" if not rise else f"_{'U' if rise > 0 else 'D'}{abs(round(rise * 100))}"


def _pieces():
    """[(name, length along the slope, rise, look)]"""
    out = [(f"BB_WireFence_01_8m_{look}{_suffix(r)}", 8.0, r, look)
           for r in RISES for look in (LOOKS if abs(r) < 0.2 else LOOKS[:1])]
    return out + [(f"BB_WireFence_01_4m_A{_suffix(r)}", 4.0, r, "A") for r in RISES]


PIECES = _pieces()
END, BRACE, BROKEN = "BB_WireFence_01_End", "BB_WireFence_01_Brace", "BB_WireFence_01_dst"
NAMES = [p[0] for p in PIECES] + [END, BRACE, BROKEN]       # BROKEN has no prefab of its own


def prefab_guid(name):
    return f"B1B5FE4CE0{0x0100 + NAMES.index(name):06X}"


def model_guid(name):
    return f"B1B5FE4CE0{0x0200 + NAMES.index(name):06X}"


def resource(name):
    return f"{{{prefab_guid(name)}}}{PREFABS}/{name}.et"


def ahead(length, rise):
    """How far a piece reaches over the ground (its model's X)."""
    return length / math.hypot(1.0, rise)


def entry(cap=None) -> dict:
    """The fence's entry for prefab_mapping.json."""
    out = {"prefab": [resource(n) for n, *_ in PIECES], "lengths_m": [p[1] for p in PIECES],
           "rises": [p[2] for p in PIECES], "slope_tol_m": 0.3, "yaw_offset": 270.0, "scale": 1.0,
           "end_post": resource(END), "end_brace": resource(BRACE)}
    if cap is not None:
        out["max"] = cap
    return out


def feet() -> dict:
    """The rows of model_feet.FEET: (kind, height, (from, to, rise), feet, doors)."""
    out = {}
    for name, length, rise, _look in PIECES:
        n, x1 = round(length / POST_EVERY_M), ahead(length, rise)
        at = [x1 * k / n for k in range(n)]
        out[resource(name)] = ("fence", HEIGHT_M, (0.0, round(x1, 3), rise),
                               tuple((round(x, 2), 0.0, round(x * rise - DEPTH_M, 2)) for x in at), ())
    out[resource(END)] = ("pole", 1.35, (-0.09, 0.09), ((0.0, 0.0, -0.9),), ())
    out[resource(BRACE)] = ("fence", 1.35, (0.0, BRACE_M, 0.0), ((0.0, 0.0, -0.9), (BRACE_M, 0.0, -0.9)), ())
    return out
