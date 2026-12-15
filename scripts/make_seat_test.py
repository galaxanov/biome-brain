"""A small bundle that shows how every kind of object is seated on slopes, for
the Workbench and game test of the seating rule (grounding.py, BB_Seat.c):

    python scripts/make_seat_test.py <out dir>      # writes <out dir>/seat-test

512 m of hillside that rises to the north in bands of 0, 10, 20, 30 and 40
degrees. On every band the same row of models, 12 m apart from x = 20: houses,
sheds, poles, trees, bushes, logs, stumps, props, rocks; then a fence, a wall
and a guard rail, each up the slope, across it and at 45 degrees. Build it with

    Build-EnfusionMap.ps1 -Bundle <out dir>/seat-test -AddonDir <new addon> -World seattest

and look at the check's lines and <World>.floating.txt. docs/workbench-tests/
grounding.md says what has to be seen."""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from biome_brain import grounding as G  # noqa: E402
from biome_brain import outcrops  # noqa: E402
from biome_brain.bundle_trees import bundle_area  # noqa: E402
from biome_brain.model_feet import FEET  # noqa: E402
from biome_brain.objects import default_mapping, piece_rows, walk_pieces, write_object_csv  # noqa: E402

N, CELL = 256, 2.0
LEFT, BOTTOM = 600000.0, 4020000.0
BANDS = ((0, 90), (10, 90), (20, 90), (30, 90), (40, 70))      # degrees, metres of z
SINGLE = ("House_Village_E_1I01.et", "House_Wooden_E_1I01.et", "Barn_E_02.et", "Garage_E_01.et", "Shed_01/",
          "Shed_02_small", "PowerLine_01_pole_small", "WaterTank_01_v1", "PicnicTable_01", "BenchStreet_01",
          "t_pinus_sylvestris", "t_picea_abies_stump_01", "T_trunk_debris_01", "T_trunk_debris_04.et",
          "BranchTrash_dec_01", "b_salix_cinerea_0.et", "b_rosa_canina_0s", "b_juniperus_communis_2w",
          "b_corylus_avellana_1.et", "p_rubus_gracilis_0l", "Granite_Boulder_01", "Granite_BeachStone_01",
          "BarrelMetal_01", "M923A1_wreck")


def heights():
    z = np.arange(N) * CELL
    h, at = np.zeros(N), 0.0
    for i in range(1, N):
        d, start = BANDS[-1][0], 0.0
        for deg, long_m in BANDS:
            if z[i] - CELL / 2 < start + long_m:
                d = deg
                break
            start += long_m
        else:
            d = 0
        at += math.tan(math.radians(d)) * CELL
        h[i] = at
    return np.repeat((20 + h)[::-1, None], N, axis=1)           # row 0 is the north


def main(out):
    bundle = os.path.join(out, "seat-test")
    odir = os.path.join(bundle, "objects")
    os.makedirs(odir, exist_ok=True)
    dem = heights()
    with open(os.path.join(bundle, "heightmap.asc"), "w", newline="\n") as f:
        f.write(f"ncols {N}\nnrows {N}\nxllcorner {LEFT}\nyllcorner {BOTTOM}\ncellsize {CELL}\nNODATA_value -9999\n")
        f.writelines(" ".join(f"{v:.3f}" for v in row) + "\n" for row in dem)
    man = {"crs": "EPSG:26910", "profile": "seat-test", "layers": [],
           "elevation": {"min_m": float(dem.min()), "max_m": float(dem.max())},
           "grid": {"rows": N, "cols": N, "cell_m": CELL,
                    "bounds": [LEFT, BOTTOM, LEFT + N * CELL, BOTTOM + N * CELL]}}
    with open(os.path.join(bundle, "manifest.json"), "w") as f:
        json.dump(man, f, indent=2)
    area, mapping = bundle_area(man), default_mapping()
    with open(os.path.join(odir, "prefab_mapping.json"), "w") as f:
        json.dump(mapping, f, indent=2)
    ground, reg = G.sampler(dem, area), {"dem": dem}
    files = {k: [] for k in ("buildings", "trees", "scrub", "rocks", "canyon", "sites",
                             "powerlines", "fences", "walls", "guardrails")}
    where = {"building": "buildings", "tree": "trees", "bush": "scrub", "mat": "scrub", "rock": "rocks",
             "log": "canyon", "stump": "canyon", "pole": "powerlines", "prop": "sites"}
    z0 = 0.0
    for deg, long_m in BANDS:
        for k, part in enumerate(SINGLE):
            res = next(r for r in FEET if part in r)
            row, col = divmod(k, 12)
            x, z = 20.0 + 20.0 * col, z0 + 16 + 30.0 * row
            files[where[FEET[res][0]]].append(
                {"prefab": res, "x": x, "z": z, "y": float(ground(x, z)),
                 "yaw": float((k * 50) % 360), "scale": 1.0})
        for m, (key, name) in enumerate((("fence", "fences"), ("wall", "walls"), ("guardrail", "guardrails"))):
            entry, x = mapping[key], 300.0 + 65 * m
            lens = [ln for ln in entry["lengths_m"]]
            for a, b in (((x, z0 + 8), (x, z0 + 50)), ((x + 5, z0 + 8), (x + 50, z0 + 8)),
                         ((x + 8, z0 + 14), (x + 44, z0 + 50))):
                got = walk_pieces([(a[0] + LEFT, a[1] + BOTTOM), (b[0] + LEFT, b[1] + BOTTOM)], lens,
                                  tol=entry["slope_tol_m"],
                                  height_at=lambda e, n: float(ground(e - LEFT, n - BOTTOM)))
                files[name] += piece_rows(got, entry, key, area, reg)
        z0 += long_m
    for name, rows in files.items():
        write_object_csv(rows, os.path.join(odir, name + ".csv"))
    rep = {"profile": "seat-test", "grounding": G.check_bundle(bundle, area)}
    # outcrops keep the lean and sink of their rows: this shows whether the plugin
    # turns their pitch and roll the right way (OUTCROP_PITCH_SIGN, _ROLL_SIGN)
    z0, lines = 0.0, []
    for deg, long_m in BANDS:
        for k, key in enumerate(("boulder_1", "beach_1", "boulder_1")):
            x, z, yaw = 270.0 + 9 * k, z0 + 66.0, 60.0 + 110 * k
            got = outcrops.seat(dem, area, key, x, z, yaw, 1.2)
            if got is not None:
                lines.append(f'"{outcrops.OUTCROP_MODELS[key][0]}" {x} {got[2]:.3f} {z} {yaw} {got[0]} {got[1]} 1.2\n')
        z0 += long_m
    with open(os.path.join(odir, "outcrops.csv"), "w", newline="\n") as f:
        f.writelines(lines)
    with open(os.path.join(bundle, "report.json"), "w") as f:
        json.dump(rep, f, indent=2)
    print(json.dumps(rep["grounding"], indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
