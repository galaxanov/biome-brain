"""How deep a loose rock goes into the ground so that no side of it hangs in
the air.

A rock placed with a fixed sink (0.25 m) is right on a gravel bar and wrong on
a canyon side: on ground of 35 degrees the downhill half of a 2.7 m boulder
stands 0.7 m clear. So a rock goes down until the widest part of it is level
with the lowest ground under it, and one that would then be all but buried
(ground too steep for its size) is left out: no rock lies there."""
from __future__ import annotations

import os

import numpy as np

REST_SHARE = 0.75        # of the footprint radius: where the underside has to reach the ground
MIN_SINK_M = 0.25        # in the gravel, not on it (BB_Features.c ROCK_SINK_M)
MAX_SINK_SHARE = 0.75    # of the height over the pivot: deeper, and nothing is left to see
# what the PLACEHOLDER_ROCK_* keys stand for, as sized in outcrops.OUTCROP_MODELS
ROCK_KEYS = {"PLACEHOLDER_ROCK_A": "beach_1", "PLACEHOLDER_ROCK_B": "beach_2",
             "PLACEHOLDER_ROCK_C": "boulder_1"}


def drop(ground, x, z, reach) -> np.ndarray:
    """Metres the ground falls from each point to the lowest place on two rings
    round it, at `reach` and half of it. ground(x, z) -> heights."""
    x, z, reach = (np.asarray(v, float) for v in (x, z, reach))
    g0 = ground(x, z)
    low = g0.copy()
    for share in (0.5, 1.0):
        for a in np.arange(8) * np.pi / 4:
            low = np.minimum(low, ground(x + share * reach * np.sin(a), z + share * reach * np.cos(a)))
    return g0 - low


def seat(ground, x, z, radius, height, *, least=MIN_SINK_M, most=MAX_SINK_SHARE):
    """(sink in metres, fits) for rocks with this footprint radius and this
    height over the pivot, scale included."""
    sink = np.maximum(drop(ground, x, z, REST_SHARE * np.asarray(radius, float)), least)
    return sink, sink <= np.maximum(most * np.asarray(height, float), least)


def seat_rocks(bundle: str, area) -> dict:
    """Seat the boulders of a bundle's objects/rocks.csv on its final heights:
    each gets its sink as the row's 9th number (the Workbench plugin keeps it),
    those on ground too steep for them go, and so do the bushes of scrub.csv.
    Returns {"rocks", "too_steep", "bushes_too_steep"}."""
    from .canyonplants import _sampler
    from .handplaced import _read_csv
    from .objects import write_object_csv
    from .outcrops import OUTCROP_MODELS
    path = os.path.join(bundle, "objects", "rocks.csv")
    ground = _sampler(bundle, area)
    from .grounding import too_steep
    scrub = os.path.join(bundle, "objects", "scrub.csv")
    bushes = list(_read_csv(scrub)) if os.path.exists(scrub) else []
    steep = too_steep(bushes, ground)
    if steep.any():
        write_object_csv([b for b, s in zip(bushes, steep) if not s], scrub)
    rows = list(_read_csv(path)) if os.path.exists(path) else []
    mine = [r for r in rows if r["prefab"] in ROCK_KEYS]
    if not mine:
        return {"bushes_too_steep": int(steep.sum())} if steep.any() else {}
    size = np.array([OUTCROP_MODELS[ROCK_KEYS[r["prefab"]]][1::2] for r in mine], float)
    s = np.array([r["scale"] for r in mine], float)
    x, z = np.array([r["x"] for r in mine], float), np.array([r["z"] for r in mine], float)
    sink, fits = seat(ground, x, z, s * size[:, 0], s * size[:, 1])
    for r, d in zip(mine, sink):
        r["dy"] = -float(d)
    fits &= ~too_steep(mine, ground, file="rocks")
    g = ground(x, z)
    for r, d, ok, y in zip(mine, sink, fits, g):
        r["fits"] = bool(ok)
        r["y"], r["dy"] = float(y - d), -float(d)
    for r in rows:
        r.setdefault("dy", 0.0)      # beach stairs and driftwood: on the ground, also after settling
    write_object_csv([r for r in rows if r.get("fits", True)], path)
    rep = {"rocks": int(fits.sum()), "too_steep": int((~fits).sum())}
    if steep.any():
        rep["bushes_too_steep"] = int(steep.sum())
    print(f"  rocks  : {rep['rocks']} boulders seated in the ground, {rep['too_steep']} left out on "
          "ground too steep for them")
    return rep
