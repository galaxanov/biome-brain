"""Headlands and rocky slopes: rock paint where the coast is rock, stone
clutter on steep bare grass.

Point Sur is a volcanic knob, 110 m high, joined to the shore by a sand
tombolo: dark rock ribs and buttresses under a low scrub mat, pale cliffs at
the sea. The general rock rule (enfusion.build_surface_masks) paints rock
only from 55 degrees on scrub and grass, and only where the satellite shows
no plants (NDVI under ROCK_NDVI_MAX), so the rock came out a green dome: 1.5
of its 10.3 ha of 30-degree flank painted. With the rule below about 7.4 ha
(70% of that flank) is rock: the ribs and the steepest faces, the gullies
keep their scrub. A headland is a place the profile
names where that rule is replaced:

  * profile `output.headlands`: a list of zones, each a circle
    (`center: [e, n]`, `radius_m`) or a polygon (`polygon: [[e, n], ...]`),
    in the terrain's CRS. Optional per zone: `rock_slope_deg`
    (HEADLAND_ROCK_SLOPE_DEG) and `fade_m` (how far in from the edge the
    rule reaches its full strength; a circle's default is a quarter of its
    radius, a polygon's HEADLAND_FADE_M).
  * inside, rock needs only `rock_slope_deg` and no NDVI gate. The limit is
    lowered on ribs and raised in gullies (HEADLAND_RIB_DEG_PER_M per metre
    the ground stands above or below its mean within HEADLAND_TPI_M), and
    jittered by a smooth noise (HEADLAND_JITTER_DEG at HEADLAND_JITTER_M),
    so the edge of the rock follows the slope but is ragged, and the gullies
    keep their scrub. Rock thinner than HEADLAND_MIN_WIDTH_M (the steep
    face of a beach berm) and patches under HEADLAND_MIN_PATCH_M2 are left
    out. Towards the zone's edge the limit rises until, at the
    edge, no extra rock is painted: the zone ends in no circle.

Outside the headlands two more rules use the satellite NDVI (no NDVI, no
change):

  * scrub cells whose NDVI is under SCRUB_BARE_NDVI_MAX (bare, nothing
    growing) turn to rock from SCRUB_BARE_ROCK_SLOPE_DEG, not from 55;
  * golden grass (dry_grass) on slopes from ROCKY_GRASS_SLOPE_DEG with NDVI
    under ROCKY_GRASS_NDVI_MAX becomes `rocky_grass`: the same grass with
    loose stones in its clutter (BB_RockyGrass_01), not rock paint. The
    edge is jittered like the headland's; patches under ROCKY_GRASS_MIN_M2
    stay grass. Inside a headland the steep cells are rock already; the
    steep bare grass left between its ribs takes the stones too, so the
    rule draws no line at the zone's edge. In Write-SurfaceLayers.ps1 it is in the grass family, so a
    64 m block with more than 5 materials hands it back to golden grass.

The noise is drawn on a lattice in world metres: a window of the map and the
full map give the same edges.
"""
from __future__ import annotations

import numpy as np

HEADLAND_ROCK_SLOPE_DEG = 32.0   # Point Sur: slope median 38, 90th percentile 51 degrees
HEADLAND_RIB_DEG_PER_M = 5.0     # convex ribs take rock this much flatter per metre
HEADLAND_TPI_M = 8.0
HEADLAND_JITTER_DEG = 6.0
HEADLAND_JITTER_M = 10.0
HEADLAND_FADE_M = 100.0
HEADLAND_CORE_SHARE = 0.75       # a circle: full strength out to this share of its radius
HEADLAND_MIN_ELEV_M = 1.0        # the swash and wet sand at the foot stay sand
HEADLAND_MIN_WIDTH_M = 4.0       # rock thinner than this (a beach berm's face) is left out
HEADLAND_MIN_PATCH_M2 = 100.0

SCRUB_BARE_NDVI_MAX = 0.10
SCRUB_BARE_ROCK_SLOPE_DEG = 38.0

ROCKY_GRASS_SLOPE_DEG = 28.0
ROCKY_GRASS_NDVI_MAX = 0.10
ROCKY_GRASS_JITTER_DEG = 3.0
ROCKY_GRASS_MIN_M2 = 400.0
ROCKY_GRASS_FROM = ("dry_grass",)   # masks (and their dry_grass_* splits) it takes cells from


def headland_zones(output) -> list[dict]:
    """The profile's `output.headlands`, checked: a list of dicts with either
    `center` + `radius_m` or `polygon`. Raises ValueError on a bad entry."""
    raw = (output or {}).get("headlands") or []
    if isinstance(raw, dict):
        raw = [raw]
    zones = []
    for i, z in enumerate(raw):
        if not isinstance(z, dict):
            raise ValueError(f"output.headlands[{i}] is not a mapping")
        zz = dict(z)
        if "polygon" in zz:
            pts = zz["polygon"]
            if not isinstance(pts, (list, tuple)) or len(pts) < 3:
                raise ValueError(f"output.headlands[{i}].polygon needs 3 points or more")
            zz["polygon"] = [(float(p[0]), float(p[1])) for p in pts]
        elif "center" in zz:
            c = zz["center"]
            zz["center"] = (float(c[0]), float(c[1]))
            zz["radius_m"] = float(zz.get("radius_m", 0))
            if zz["radius_m"] <= 0:
                raise ValueError(f"output.headlands[{i}] needs radius_m > 0")
        else:
            raise ValueError(f"output.headlands[{i}] needs center + radius_m or polygon")
        zz.setdefault("name", f"headland_{i + 1}")
        zones.append(zz)
    return zones


def _zone_geom(z):
    from shapely.geometry import Point, Polygon
    if "polygon" in z:
        return Polygon(z["polygon"])
    return Point(z["center"]).buffer(z["radius_m"], 64)


def _fade_m(z) -> float:
    if z.get("fade_m") is not None:
        return max(float(z["fade_m"]), 1e-6)
    if "radius_m" in z:
        return z["radius_m"] * (1.0 - HEADLAND_CORE_SHARE)
    return HEADLAND_FADE_M


def headland_strength(area, zones) -> tuple[np.ndarray, np.ndarray]:
    """(strength, limit): per cell 0..1, how fully the headland rule holds
    (1 in a zone's core, falling to 0 at its edge over its fade_m), and the
    zone's rock_slope_deg there (the strongest zone wins)."""
    from rasterio.features import rasterize
    from scipy.ndimage import distance_transform_edt
    shape = area.shape
    w = np.zeros(shape, "float32")
    lim = np.full(shape, HEADLAND_ROCK_SLOPE_DEG, "float32")
    cell = float(area.cell_m)
    for z in zones:
        inside = rasterize([(_zone_geom(z), 1)], out_shape=shape, transform=area.transform,
                           fill=0, dtype="uint8").astype(bool)
        if not inside.any():
            continue
        # metres to the zone's edge, measured inside; cells past the window's
        # edge count as inside (a zone the window cuts keeps its strength)
        pad = np.pad(inside, 1, constant_values=True)
        dist = distance_transform_edt(pad)[1:-1, 1:-1] * cell - cell / 2
        wz = np.where(inside, np.clip(dist / _fade_m(z), 0.0, 1.0), 0.0).astype("float32")
        better = wz > w
        w = np.where(better, wz, w)
        lim = np.where(better, float(z.get("rock_slope_deg", HEADLAND_ROCK_SLOPE_DEG)), lim)
    return w, lim


def _hash01(ix, iz, seed):
    """A repeatable pseudo-random number in [0, 1) per integer lattice point."""
    with np.errstate(over="ignore"):
        h = (ix.astype("int64") * 73856093) ^ (iz.astype("int64") * 19349663) ^ (seed * 83492791)
        h = (h ^ (h >> 13)) * 1274126177
        h = h ^ (h >> 16)
        return (h & 0xFFFFFF).astype("float64") / float(0x1000000)


def world_noise(area, scale_m: float, seed: int = 0) -> np.ndarray:
    """Smooth value noise in [-1, 1] on a lattice of `scale_m` in world metres
    (the same value at the same place in any window of the map)."""
    rows, cols = area.shape
    t = area.transform
    x = t.c + (np.arange(cols) + 0.5) * t.a
    y = t.f + (np.arange(rows) + 0.5) * t.e
    X, Y = np.meshgrid(x / scale_m, y / scale_m)
    ix, iz = np.floor(X), np.floor(Y)
    fx, fz = X - ix, Y - iz
    fx, fz = fx * fx * (3 - 2 * fx), fz * fz * (3 - 2 * fz)
    a = _hash01(ix, iz, seed)
    b = _hash01(ix + 1, iz, seed)
    c = _hash01(ix, iz + 1, seed)
    d = _hash01(ix + 1, iz + 1, seed)
    v = (a * (1 - fx) + b * fx) * (1 - fz) + (c * (1 - fx) + d * fx) * fz
    return (2.0 * v - 1.0).astype("float32")


def local_relief(elev, cell_m: float, radius_m: float = HEADLAND_TPI_M) -> np.ndarray:
    """Metres the ground stands above (+, a rib) or below (-, a gully) its mean
    within radius_m."""
    from scipy.ndimage import uniform_filter
    e = np.nan_to_num(np.asarray(elev, "float32"), nan=0.0)
    k = max(3, int(round(2 * radius_m / max(cell_m, 1e-6))) | 1)
    return e - uniform_filter(e, size=k, mode="nearest")


def headland_rock(area, zones, slope, elev, land, *, seed: int = 11) -> np.ndarray:
    """Cells the headland rule paints rock (module docstring). All False with
    no zones."""
    shape = area.shape
    if not zones or slope is None:
        return np.zeros(shape, bool)
    w, base = headland_strength(area, zones)
    if not (w > 0).any():
        return np.zeros(shape, bool)
    s = np.nan_to_num(np.asarray(slope, "float32"), nan=0.0)
    eff = s + HEADLAND_JITTER_DEG * world_noise(area, HEADLAND_JITTER_M, seed)
    if elev is not None:
        eff += HEADLAND_RIB_DEG_PER_M * local_relief(elev, area.cell_m)
    # full strength: the zone's limit; at the edge: 90 degrees, nothing extra
    limit = base + (90.0 - base) * (1.0 - w)
    rock = land & (w > 0) & (eff >= limit)
    if elev is not None:
        rock &= np.nan_to_num(np.asarray(elev, "float32"), nan=-1e9) >= HEADLAND_MIN_ELEV_M
    # no thin lines (the steep face of a beach berm) and no crumbs
    from scipy.ndimage import binary_opening, label
    k = max(1, int(round(HEADLAND_MIN_WIDTH_M / (2 * float(area.cell_m)))))
    rock = binary_opening(rock, structure=np.ones((3, 3), bool), iterations=k)
    if rock.any():
        lab, _n = label(rock, structure=np.ones((3, 3), bool))
        sizes = np.bincount(lab.ravel()) * float(area.cell_m) ** 2
        keep = sizes >= HEADLAND_MIN_PATCH_M2
        keep[0] = False
        rock = keep[lab]
    return rock


def scrub_bare_rock(slope, ndvi, is_scrub, land) -> np.ndarray:
    """Scrub cells that are bare in the satellite (NDVI under
    SCRUB_BARE_NDVI_MAX) and SCRUB_BARE_ROCK_SLOPE_DEG or steeper. All False
    without NDVI."""
    if ndvi is None or slope is None:
        return np.zeros(np.shape(is_scrub), bool)
    n = np.asarray(ndvi, "float32")
    bare = np.isfinite(n) & (n < SCRUB_BARE_NDVI_MAX)
    return land & is_scrub & bare & (np.nan_to_num(slope, nan=0.0) >= SCRUB_BARE_ROCK_SLOPE_DEG)


def rocky_grass(area, masks: dict, slope, ndvi, *, exclude=None, seed: int = 12) -> np.ndarray:
    """Cells of the golden-grass masks (ROCKY_GRASS_FROM, and their dry_grass_*
    splits) that turn to rocky_grass: ROCKY_GRASS_SLOPE_DEG or steeper (edge
    jittered), NDVI under ROCKY_GRASS_NDVI_MAX, not in `exclude` (headlands,
    rock), in patches of ROCKY_GRASS_MIN_M2 or more. All False without NDVI."""
    shape = area.shape
    if ndvi is None or slope is None:
        return np.zeros(shape, bool)
    from scipy.ndimage import label
    grass = np.zeros(shape, bool)
    for name, m in masks.items():
        if name in ROCKY_GRASS_FROM or any(name.startswith(f + "_") for f in ROCKY_GRASS_FROM):
            grass |= m > 0
    if not grass.any():
        return grass
    n = np.asarray(ndvi, "float32")
    s = np.nan_to_num(np.asarray(slope, "float32"), nan=0.0)
    s = s + ROCKY_GRASS_JITTER_DEG * world_noise(area, HEADLAND_JITTER_M, seed)
    m = grass & np.isfinite(n) & (n < ROCKY_GRASS_NDVI_MAX) & (s >= ROCKY_GRASS_SLOPE_DEG)
    if exclude is not None:
        m &= ~exclude
    if not m.any():
        return m
    lab, k = label(m, structure=np.ones((3, 3), bool))
    sizes = np.bincount(lab.ravel()) * float(area.cell_m) ** 2
    keep = sizes >= ROCKY_GRASS_MIN_M2
    keep[0] = False
    return keep[lab]
