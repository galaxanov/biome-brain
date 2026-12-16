"""A notch in the terrain for a model placed by hand that needs one: a cave.

A height field cannot hold a cave: the ground above it would fill it. So a model
may come with a notch, a small polygon where the ground is cut down to the
model's floor; the model itself is then the roof, the walls and the piece of
cliff the cut took away. (Workbench has a terrain hole tool, but no shipped map
uses it and scripts cannot reach it: docs/bixby-cave.md.)

The notch belongs to the model, not to a map: enfusion/notches/<prefab name>.json
(not in the addon: the game does not need it), in the model's own metres (x right, z ahead, as in a
placements row at yaw 0):

    {"polygon": [[x, z], ...],   the floor
     "sill": [x, z],             the floor's height is the ground's here, outside the cut
     "rise": 0.03,               and it rises this much a metre going away from the sill
     "surface": "sand",          the ground paint on the floor
     "max_cell_m": 2}            terrain coarser than this gets no notch and no model

Every placements row of that prefab (handplaced.py) then cuts it where the row
puts the model, so moving the row moves the notch. Ground is only ever lowered,
at the vertices of the cells the polygon touches and nowhere else. Without the
model's .xob (Workbench makes it) the row is left out and nothing is cut.

The cut is the last step on the heights (after the sea floor and the shore, and
held after the bridge banks and the river channels: hold), so
a window and the tiled full map get the same one, and roads, objects and the
placed model all stand on the cut ground. objects/notches.json in the bundle
says what was cut; a re-pick leaves out a model whose notch is not there.
"""
from __future__ import annotations

import json
import math
import os
import re

import numpy as np

from .bridge_models import ADDON

MODELS = os.path.join(os.path.dirname(ADDON), "models")     # .fbx files the build has Workbench import
CAVE = "{B1B5B7A1C0DE0021}Prefabs/Rocks/BiomeBrain/BB_SeaCave_01.et"
FILE = "notches.json"                  # in the bundle's objects folder
MAX_AREA_M2 = 400.0                    # a larger polygon is a mistake
MAX_DROP_M = 40.0                      # and so is a deeper cut
KEYS = {"polygon", "sill", "rise", "surface", "max_cell_m"}


def own_model(prefab: str) -> bool:
    """A model of Biome Brain's own, which is only there once imported."""
    return "/BiomeBrain/" in prefab and prefab.endswith(".et")


def ready(prefab: str, addon: str | None = None) -> bool:
    """True when the prefab names a model by its GUID, and the model is the game's own
    (a stock rock in our colour), its file is there, or the .fbx and the .meta the build
    has Workbench make it from are (enfusion/models, OwnModels.ps1)."""
    models = os.path.join(addon, "..", "models") if addon else MODELS
    addon = addon or ADDON
    try:
        with open(os.path.join(addon, prefab.split("}", 1)[-1]), encoding="utf-8") as f:
            m = re.search(r'Object "\{[0-9A-F]{16}\}([^"]+\.xob)"', f.read())
    except OSError:
        return False
    if not m:
        return False
    xob = os.path.join(addon, m.group(1))
    return "/BiomeBrain/" not in m.group(1) or os.path.exists(xob) or (
        os.path.exists(xob + ".meta") and os.path.exists(os.path.join(models, m.group(1)[:-4] + ".fbx")))


def check(d) -> dict:
    """A notch file's content, checked. ValueError says what is wrong."""
    import shapely
    if not isinstance(d, dict) or set(d) - KEYS:
        raise ValueError(f"keys are {', '.join(sorted(KEYS))}")
    poly = shapely.Polygon(d["polygon"])
    if not poly.is_valid or not 0 < poly.area <= MAX_AREA_M2:
        raise ValueError(f"polygon must be a plain outline of at most {MAX_AREA_M2:.0f} m2")
    rise, cell = float(d.get("rise", 0)), float(d.get("max_cell_m", 2))
    if not abs(rise) <= 0.3 or not cell > 0:
        raise ValueError("rise is at most 0.3 and max_cell_m over 0")
    sill = [float(v) for v in d["sill"]]
    if len(sill) != 2 or not all(map(math.isfinite, sill)):
        raise ValueError("sill is one point, [x, z]")
    return {"polygon": [list(map(float, p)) for p in d["polygon"]], "sill": sill, "rise": rise,
            "surface": d.get("surface"), "max_cell_m": cell}


def of(prefab: str, addon: str | None = None) -> dict | None:
    """The notch a model comes with, or None."""
    if not prefab.endswith(".et"):
        return None
    path = os.path.join(addon or ADDON, "..", "notches", os.path.basename(prefab)[:-3] + ".json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        try:
            return check(json.load(f))
        except (ValueError, KeyError, TypeError) as e:
            raise ValueError(f"{path}: {e}") from e


def to_map(row: dict, pts) -> np.ndarray:
    """Points in the model's metres (x, z) to easting, northing."""
    p = np.atleast_2d(np.asarray(pts, float)) * row.get("scale", 1.0)
    b = math.radians(row["yaw"])
    return np.c_[row["e"] + p[:, 0] * math.cos(b) + p[:, 1] * math.sin(b),
                 row["n"] - p[:, 0] * math.sin(b) + p[:, 1] * math.cos(b)]


def cut(dem, area, row: dict, notch: dict):
    """Where and how deep: (row slice, column slice, floor height or nan) on the
    terrain's own vertices, which stand at the samples (handplaced.ground_at).
    None when the notch is not on the map or the terrain is too coarse."""
    import shapely
    from .handplaced import ground_at
    left, bottom, right, top = area.bounds
    cell, (rows, _cols) = area.cell_m, dem.shape
    poly = shapely.Polygon(to_map(row, notch["polygon"]))
    e0, n0, e1, n1 = poly.buffer(3 * cell).bounds
    if cell > notch["max_cell_m"] + 1e-6 or e0 < left or n0 < bottom or e1 > right or n1 > top:
        return None
    sill = to_map(row, [notch["sill"]])[0]
    base = ground_at(dem, area, *sill)
    c = np.arange(int((e0 - left) // cell), int((e1 - left) // cell) + 1)
    s = np.arange(int((n0 - bottom) // cell), int((n1 - bottom) // cell) + 1)      # from the south
    e, n = np.meshgrid(left + c * cell, bottom + s * cell)
    box = shapely.box(e, n, e + cell, n + cell)                # the cell north-east of each vertex
    touched = shapely.intersects(box, poly)
    hit = touched.copy()
    hit[1:] |= touched[:-1]
    hit[:, 1:] |= touched[:, :-1]
    hit[1:, 1:] |= touched[:-1, :-1]
    b = math.radians(row["yaw"])
    inward = -((e - sill[0]) * math.sin(b) + (n - sill[1]) * math.cos(b))
    floor = np.where(hit, base + notch["rise"] * np.maximum(inward, 0.0), np.nan)
    r = rows - 1 - s
    return slice(r[-1], r[0] + 1), slice(c[0], c[-1] + 1), floor[::-1]


def apply(grids, area, rows, *, addon=None) -> list[dict]:
    """Cut every notch of `rows` (handplaced.parse_site) into `grids`, height
    arrays of one map (the first is measured), in place. Returns what was cut."""
    done = []
    for row in rows:
        notch = of(row["prefab"], addon)
        if notch is None or not ready(row["prefab"], addon):
            continue
        got = cut(grids[0], area, row, notch)
        if got is None:
            continue
        r, c, floor = got
        drop = np.nanmax(np.where(np.isnan(floor), np.nan, grids[0][r, c] - floor))
        if drop > MAX_DROP_M:
            raise ValueError(f"the notch of {row['prefab']} would cut {drop:.0f} m deep "
                             f"(at most {MAX_DROP_M:.0f}): is it in the right place?")
        for g in grids:
            g[r, c] = np.where(np.isnan(floor), g[r, c], np.fmin(g[r, c], floor))
        done.append({"prefab": row["prefab"], "easting": row["e"], "northing": row["n"],
                     "yaw": row["yaw"], "scale": row["scale"], "surface": notch["surface"],
                     "vertices": int(np.isfinite(floor).sum()), "deepest_m": round(float(drop), 2),
                     "window": [int(v) for v in (r.start, r.stop, c.start, c.stop)],
                     "floor": [[None if math.isnan(v) else round(float(v), 3) for v in q] for q in floor]})
    return done


def placed(profile) -> list[dict]:
    """The rows of the profile's site files whose model comes with a notch."""
    from . import handplaced as hp
    folder = hp.profile_dir(profile)
    out = []
    for site, text in (hp.read_folder(folder) if folder else {}).items():
        out += [r for r in hp.parse_site(text, site)[0] if of(r["prefab"]) is not None]
    return out


def step(profile, area, out_dir, grids, *, objects=True) -> list[dict]:
    """A build's notch step: cut what the site files ask for and note it in the
    bundle (no file when there is nothing to note)."""
    done = apply(grids, area, placed(profile)) if objects else []
    path = os.path.join(out_dir, "objects", FILE)
    if done:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(done, f)
        for d in done:
            print(f"  notch  : {d['vertices']} terrain points cut for "
                  f"{os.path.basename(d['prefab'])[:-3]}, up to {d['deepest_m']:.1f} m")
    elif os.path.exists(path):
        os.remove(path)
    return done


def hold(out_dir, done) -> int:
    """Put the notches of `done` back to their floor in a bundle's heightmap.tif
    and .asc, after the steps that change the written heights (the banks graded
    to a bridge's deck, the river channels): the notch is the last height step.
    Lowering only. Returns the vertices that had moved."""
    tif = os.path.join(out_dir, "heightmap.tif")
    if not done or not os.path.exists(tif):
        return 0
    import rasterio
    from rasterio.windows import Window
    from .rio import write_asc_from_tif
    n = 0
    with rasterio.open(tif, "r+") as ds:
        for d in done:
            r0, r1, c0, c1 = d["window"]
            win = Window(c0, r0, c1 - c0, r1 - r0)
            g = ds.read(1, window=win)
            floor = np.array([[np.inf if v is None else v for v in q] for q in d["floor"]])
            high = g > floor + 0.002
            if high.any():
                ds.write(np.where(high, floor, g).astype(g.dtype), 1, window=win)
                n += int(high.sum())
    if n:
        write_asc_from_tif(tif, os.path.splitext(tif)[0] + ".asc")
        print(f"  notch  : {n} terrain points lowered again after the bridges and rivers")
    return n


def cut_in(objects_dir) -> list[dict]:
    """What the bundle's heights were cut for."""
    try:
        with open(os.path.join(objects_dir, FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def missing(row: dict, cuts) -> str | None:
    """Why a hand-placed row of Biome Brain's own models must stay out of this
    bundle, or None."""
    if not own_model(row["prefab"]):
        return None
    if not ready(row["prefab"]):
        return "its model is not imported in Workbench yet"
    if of(row["prefab"]) is None:
        return None
    for d in cuts:
        if d["prefab"] == row["prefab"] and d["scale"] == row["scale"] and d["yaw"] == row["yaw"] \
                and math.hypot(d["easting"] - row["e"], d["northing"] - row["n"]) < 0.01:
            return None
    return "the terrain of this bundle was not cut for it here: export the map again"
