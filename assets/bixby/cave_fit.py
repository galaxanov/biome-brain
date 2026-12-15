"""The ground the sea cave is built against, read off a heightmap.

    python assets/bixby/cave_fit.py <heightmap.tif of a build without the cave>

Reads the cave's place and facing from its row in
placements/point-sur-20k/bixby-beach.csv and writes assets/bixby/cave_site.json
(kept in the repo): that place, and the terrain vertices around it the way the
game holds them (handplaced.ground_at), before and after the notch. Run it again, then build_cave.py, when
the cave is moved or turned, or its notch changed: its outer rock is shaped to the cliff it stands in.
"""
import json
import os
import sys
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO, "src"))

SITE = os.path.join(REPO, "placements", "point-sur-20k", "bixby-beach.csv")
HALF_M = 34.0


def main(path):
    import rasterio
    from biome_brain import handplaced as hp, notches
    with open(SITE, encoding="utf-8") as f:
        rows, _problems = hp.parse_site(f.read(), "bixby-beach")
    row = next(r for r in rows if r["prefab"] == notches.CAVE)
    with rasterio.open(path) as ds:
        z, b, cell = ds.read(1), ds.bounds, ds.res[0]
    c0 = int((row["e"] - HALF_M - b.left) // cell)
    r0 = int((row["n"] - HALF_M - b.bottom) // cell)           # rows counted from the south
    n = int(2 * HALF_M / cell) + 2
    grid = z[::-1][r0:r0 + n, c0:c0 + n]
    area = types.SimpleNamespace(bounds=tuple(b), cell_m=cell, shape=z.shape)
    r, c, floor = notches.cut(z, area, row, notches.of(notches.CAVE))
    after = z.copy()
    after[r, c] = np.fmin(after[r, c], np.where(np.isnan(floor), np.inf, floor))
    after = after[::-1][r0:r0 + n, c0:c0 + n]
    out = {"easting": row["e"], "northing": row["n"], "yaw": row["yaw"], "cell_m": cell,
           "e0": b.left + c0 * cell, "n0": b.bottom + r0 * cell,
           "heights": [[round(float(v), 2) for v in r] for r in grid],
           "cut": [[round(float(v), 2) for v in r] for r in after]}
    with open(os.path.join(HERE, "cave_site.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"))
        f.write("\n")
    print(f"cave at {row['e']:.1f}, {row['n']:.1f}, facing {row['yaw']:.0f}; "
          f"{n} x {n} vertices, {grid.min():.1f} to {grid.max():.1f} m")


if __name__ == "__main__":
    main(sys.argv[1])
