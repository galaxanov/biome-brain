"""The ground under every support of the Bixby model, read off the lidar.

    python assets/bixby/site_fit.py <1 m lidar .tif> [<a built bundle's heightmap.tif>]

Writes assets/bixby/site.json (kept in the repo, so the model can be rebuilt
without the lidar): for each support the road's height there, the lowest and
highest ground under its footprint, and the height its foundation goes down to
(BURY_M under the lowest ground of either height map).
"""
import importlib.util
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
# the one module, not the package: Blender's Python has no GIS libraries
_spec = importlib.util.spec_from_file_location(
    "bridge_models", os.path.join(HERE, "..", "..", "src", "biome_brain", "bridge_models.py"))
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)

FT = 0.3048
BURY_M = 1.5
SITE = bm.BIXBY
T_S, T_N = -80.0, 23.1                     # tower centres: 338 ft apart
MID = (T_S + T_N) / 2
# the LLNL drawing's bents (ft from a tower's centre); SB: 30 ft apart on the arch
SUPPORTS = {
    "A1": SITE["s0"] + 1.6, "B2": T_S - 84 * FT, "B3": T_S - 45 * FT, "T4": T_S,
    **{f"SB{i + 1}": MID + (i - 4.5) * 30 * FT for i in range(10)},
    "T5": T_N, "B6": T_N + 45.5 * FT, "B7": T_N + 84.5 * FT, "B8": T_N + 123.5 * FT,
    "B9": T_N + 162.5 * FT, "B10": T_N + 201 * FT, "A11": SITE["s1"] - 1.6,
}


def footprint(name):
    """Half length along the bridge, and the w positions of a support's foot."""
    if name[0] == "T":
        return 3.0, np.arange(-6.0, 6.1, 1.0)
    if name[0] == "A":
        return 1.6, np.arange(-4.5, 4.6, 1.0)
    return 0.8, None


def sample(path, pts):
    import rasterio
    with rasterio.open(path) as ds:
        v = np.array([q[0] for q in ds.sample(pts)], float)
        v[v == ds.nodata] = np.nan
    return v


def main(argv):
    out = {}
    for name, s in SUPPORTS.items():
        half, ws = footprint(name)
        d = 0.05
        c = bm.axis(SITE, [s, s + d])
        u = (c[1] - c[0]) / d
        left = np.array([-u[1], u[0]])
        sides = {"all": ws} if ws is not None else {"west": np.array([2.8, 3.45, 4.1]),
                                                    "east": np.array([-2.8, -3.45, -4.1])}
        out[name] = {"s": round(s, 3), "road": round(float(bm.height(SITE, s)), 2)}
        for side, w in sides.items():
            pts = [tuple(c[0] + u * a + left * b) for a in np.arange(-half, half + .01, half)
                   for b in w]
            g = np.vstack([sample(p, pts) for p in argv])
            lo, hi = float(np.nanmin(g)), float(np.nanmax(g))
            out[name][side] = {"low": round(lo, 2), "high": round(hi, 2),
                               "foot": round(lo - BURY_M, 2)}
    with open(os.path.join(HERE, "site.json"), "w", newline="\n") as f:
        json.dump(out, f, indent=1)
    for k, v in out.items():
        print(k, v)


if __name__ == "__main__":
    main(sys.argv[1:])
