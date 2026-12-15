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
    the cells this adds come in patches of SCRUB_BARE_MIN_PATCH_M2 or more
    (single noisy NDVI pixels made thousands of rock crumbs, each one more
    material in its terrain block);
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
HEADLAND_MIN_WIDTH_M = 6.0       # rock thinner than this (a beach berm's face) is left out
HEADLAND_MIN_PATCH_M2 = 100.0

SCRUB_BARE_NDVI_MAX = 0.10
SCRUB_BARE_ROCK_SLOPE_DEG = 38.0
SCRUB_BARE_MIN_PATCH_M2 = 300.0
# ...and its edge frays into the scrub over this band (enfusion.fray_edges, in
# world-fixed clumps), on ground of SCRUB_BARE_FRAY_MIN_DEG or steeper only:
# with a hard rim a bare patch on a sage hill read as a pale stamped disc
# (f09, Little Sur, the window overview in the second ground batch)
SCRUB_BARE_FRAY_M = 12.0
SCRUB_BARE_FRAY_MIN_DEG = 30.0

ROCKY_GRASS_SLOPE_DEG = 28.0
ROCKY_GRASS_NDVI_MAX = 0.10
ROCKY_GRASS_JITTER_DEG = 3.0
ROCKY_GRASS_MIN_M2 = 400.0
NOISE_CHUNK = 1 << 20             # cells per noise_at call in rocky_grass
ROCKY_GRASS_FROM = ("dry_grass",)   # masks (and their dry_grass_* splits) it takes cells from


def headland_zones(output) -> list[dict]:
    """The profile's `output.headlands`, checked: a list of dicts with either
    `center` + `radius_m` or `polygon`. Raises ValueError on a bad entry."""
    raw = (output or {}).get("headlands") or []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        raise ValueError("output.headlands must be a list of zones")
    zones = []
    for i, z in enumerate(raw):
        if not isinstance(z, dict):
            raise ValueError(f"output.headlands[{i}] is not a mapping")
        zz = dict(z)
        try:
            if "polygon" in zz:
                pts = zz["polygon"]
                if not isinstance(pts, (list, tuple)) or len(pts) < 3:
                    raise ValueError("polygon needs 3 points or more")
                zz["polygon"] = [(float(p[0]), float(p[1])) for p in pts]
            elif "center" in zz:
                c = zz["center"]
                zz["center"] = (float(c[0]), float(c[1]))
                zz["radius_m"] = float(zz.get("radius_m", 0))
                if not zz["radius_m"] > 0:
                    raise ValueError("needs radius_m > 0")
            else:
                raise ValueError("needs center + radius_m or polygon")
            if zz.get("rock_slope_deg") is not None:
                zz["rock_slope_deg"] = float(zz["rock_slope_deg"])
                if not 0 < zz["rock_slope_deg"] < 90:
                    raise ValueError("rock_slope_deg must be between 0 and 90")
            if zz.get("fade_m") is not None:
                zz["fade_m"] = float(zz["fade_m"])
                if not zz["fade_m"] > 0:
                    raise ValueError("fade_m must be over 0")
        except (TypeError, ValueError, IndexError) as e:
            raise ValueError(f"output.headlands[{i}]: {e}") from None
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


def zone_window(area, zones, margin_m: float = 0.0):
    """(r0, r1, c0, c1): the rows and columns of the grid the zones cover
    (their bounds plus margin_m), or None when no zone reaches the grid.
    The headland rules work in this window only: on a 20 km map the zones
    are a few hundred metres across."""
    t = area.transform
    cell = float(area.cell_m)
    win = None
    for z in zones:
        if "polygon" in z:
            xs, ys = [p[0] for p in z["polygon"]], [p[1] for p in z["polygon"]]
            b = (min(xs), min(ys), max(xs), max(ys))
        else:
            (cx, cy), r = z["center"], z["radius_m"]
            b = (cx - r, cy - r, cx + r, cy + r)
        c0 = int(np.floor((b[0] - margin_m - t.c) / cell))
        c1 = int(np.ceil((b[2] + margin_m - t.c) / cell))
        r0 = int(np.floor((t.f - (b[3] + margin_m)) / cell))
        r1 = int(np.ceil((t.f - (b[1] - margin_m)) / cell))
        c0, c1 = max(c0, 0), min(c1, area.cols)
        r0, r1 = max(r0, 0), min(r1, area.rows)
        if r0 >= r1 or c0 >= c1:
            continue
        win = (r0, r1, c0, c1) if win is None else (min(win[0], r0), max(win[1], r1),
                                                    min(win[2], c0), max(win[3], c1))
    return win


def _cell_xy(area, window=None):
    """World x of the window's columns and y of its rows (cell centres)."""
    r0, r1, c0, c1 = window or (0, area.rows, 0, area.cols)
    t = area.transform
    return (t.c + (np.arange(c0, c1) + 0.5) * t.a, t.f + (np.arange(r0, r1) + 0.5) * t.e)


def headland_strength(area, zones, window=None) -> tuple[np.ndarray, np.ndarray]:
    """(strength, limit) on `window` (r0, r1, c0, c1; default the whole
    grid): per cell 0..1, how fully the headland rule holds (1 in a zone's
    core, falling to 0 at its edge over its fade_m), and the zone's
    rock_slope_deg there (the strongest zone wins). The distance to the edge
    is measured on the zone itself, not on the grid: a window that cuts a
    zone gives the same strength as the full map."""
    r0, r1, c0, c1 = window or (0, area.rows, 0, area.cols)
    shape = (r1 - r0, c1 - c0)
    w = np.zeros(shape, "float32")
    lim = np.full(shape, HEADLAND_ROCK_SLOPE_DEG, "float32")
    x, y = _cell_xy(area, (r0, r1, c0, c1))
    for z in zones:
        if "polygon" in z:
            import shapely
            poly = _zone_geom(z)
            X, Y = np.meshgrid(x, y)
            inside = shapely.contains_xy(poly, X, Y)
            dist = np.zeros(shape, "float64")
            if inside.any():
                dist[inside] = shapely.distance(poly.boundary, shapely.points(X[inside], Y[inside]))
            del X, Y
        else:
            (cx, cy), rad = z["center"], z["radius_m"]
            dist = rad - np.hypot((x - cx)[None, :], (y - cy)[:, None])
            inside = dist > 0
        if not inside.any():
            continue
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


def noise_at(x, y, scale_m: float, seed: int = 0) -> np.ndarray:
    """Smooth value noise in [-1, 1] at world points x, y (arrays of one
    shape), on a lattice of `scale_m` in world metres."""
    X, Y = np.asarray(x, "float64") / scale_m, np.asarray(y, "float64") / scale_m
    ix, iz = np.floor(X), np.floor(Y)
    fx, fz = X - ix, Y - iz
    fx, fz = fx * fx * (3 - 2 * fx), fz * fz * (3 - 2 * fz)
    a = _hash01(ix, iz, seed)
    b = _hash01(ix + 1, iz, seed)
    c = _hash01(ix, iz + 1, seed)
    d = _hash01(ix + 1, iz + 1, seed)
    v = (a * (1 - fx) + b * fx) * (1 - fz) + (c * (1 - fx) + d * fx) * fz
    return (2.0 * v - 1.0).astype("float32")


def world_noise(area, scale_m: float, seed: int = 0, window=None) -> np.ndarray:
    """noise_at on the cells of `window` (default the whole grid): the same
    value at the same place in any window of the map. Callers keep the
    window small (zone_window) or use noise_at on the cells they need."""
    x, y = _cell_xy(area, window)
    X, Y = np.meshgrid(x, y)
    return noise_at(X, Y, scale_m, seed)


def local_relief(elev, cell_m: float, radius_m: float = HEADLAND_TPI_M) -> np.ndarray:
    """Metres the ground stands above (+, a rib) or below (-, a gully) its mean
    within radius_m."""
    from scipy.ndimage import uniform_filter
    e = np.nan_to_num(np.asarray(elev, "float32"), nan=0.0)
    k = max(3, int(round(2 * radius_m / max(cell_m, 1e-6))) | 1)
    return e - uniform_filter(e, size=k, mode="nearest")


def open_width(mask, width_m: float, cell_m: float) -> np.ndarray:
    """`mask` less the strips narrower than width_m: a binary opening with a
    square of width_m (at least one cell), the same width in metres on a 1 m
    and a 2 m grid."""
    from scipy.ndimage import binary_opening
    n = max(1, int(round(width_m / float(cell_m))))
    if n == 1 or not mask.any():
        return mask
    return binary_opening(mask, structure=np.ones((n, n), bool))


def headland_rock(area, zones, slope, elev, land, *, seed: int = 11) -> np.ndarray:
    """Cells the headland rule paints rock (module docstring). All False with
    no zones. Works on the zones' window only (zone_window)."""
    shape = area.shape
    out = np.zeros(shape, bool)
    if not zones or slope is None:
        return out
    cell = float(area.cell_m)
    # margin: the relief's reach and the opening's, so the window's edge is
    # far from any cell the rule can paint
    win = zone_window(area, zones, HEADLAND_TPI_M + HEADLAND_MIN_WIDTH_M + 4 * cell)
    if win is None:
        return out
    r0, r1, c0, c1 = win
    w, base = headland_strength(area, zones, win)
    if not (w > 0).any():
        return out
    s = np.nan_to_num(np.asarray(slope[r0:r1, c0:c1], "float32"), nan=0.0)
    eff = s + HEADLAND_JITTER_DEG * world_noise(area, HEADLAND_JITTER_M, seed, win)
    if elev is not None:
        e = elev[r0:r1, c0:c1]
        eff += HEADLAND_RIB_DEG_PER_M * local_relief(e, cell)
    # full strength: the zone's limit; at the edge: 90 degrees, nothing extra
    limit = base + (90.0 - base) * (1.0 - w)
    rock = np.asarray(land[r0:r1, c0:c1], bool) & (w > 0) & (eff >= limit)
    if elev is not None:
        rock &= np.nan_to_num(np.asarray(e, "float32"), nan=-1e9) >= HEADLAND_MIN_ELEV_M
    # no thin lines (the steep face of a beach berm) and no crumbs
    from scipy.ndimage import label
    rock = open_width(rock, HEADLAND_MIN_WIDTH_M, cell)
    if rock.any():
        lab, _n = label(rock, structure=np.ones((3, 3), bool))
        sizes = np.bincount(lab.ravel()) * cell ** 2
        keep = sizes >= HEADLAND_MIN_PATCH_M2
        keep[0] = False
        rock = keep[lab]
    out[r0:r1, c0:c1] = rock
    return out


def scrub_bare_rock(slope, ndvi, is_scrub, land, *, rock=None, cell_m: float = 0.0) -> np.ndarray:
    """Scrub cells that are bare in the satellite (NDVI under
    SCRUB_BARE_NDVI_MAX) and SCRUB_BARE_ROCK_SLOPE_DEG or steeper. All False
    without NDVI. With `cell_m`, the cells it adds to `rock` (the rock the
    other rules paint) come only in patches of SCRUB_BARE_MIN_PATCH_M2 or
    more: no crumbs."""
    if ndvi is None or slope is None:
        return np.zeros(np.shape(is_scrub), bool)
    n = np.asarray(ndvi, "float32")
    bare = np.isfinite(n) & (n < SCRUB_BARE_NDVI_MAX)
    out = land & is_scrub & bare & (np.nan_to_num(slope, nan=0.0) >= SCRUB_BARE_ROCK_SLOPE_DEG)
    if cell_m > 0 and out.any():
        from scipy.ndimage import label
        new = out if rock is None else out & ~rock
        lab, _n = label(new, structure=np.ones((3, 3), bool))
        sizes = np.bincount(lab.ravel()) * cell_m ** 2
        small = sizes < SCRUB_BARE_MIN_PATCH_M2
        small[0] = False
        out &= ~small[lab]
    return out


def fray_bare_scrub(bare, area, slope, *, allowed=None, seed: int = 26) -> np.ndarray:
    """The bare-scrub rock cells `bare` with their edges dithered into the
    scrub across SCRUB_BARE_FRAY_M (enfusion.fray_edges): growing only onto
    `allowed` cells of SCRUB_BARE_FRAY_MIN_DEG or steeper. Worked in the box
    of the patches; world-fixed, so a window and the full map agree."""
    if not bare.any():
        return bare
    from .enfusion import clump_random, fray_edges
    cell = float(area.cell_m)
    rr, cc = np.nonzero(bare)
    p = int(np.ceil(SCRUB_BARE_FRAY_M / cell)) + 2
    rows, cols = bare.shape
    b = (slice(max(rr.min() - p, 0), min(rr.max() + 1 + p, rows)),
         slice(max(cc.min() - p, 0), min(cc.max() + 1 + p, cols)))
    ok = np.nan_to_num(np.asarray(slope[b], "float32"), nan=0.0) >= SCRUB_BARE_FRAY_MIN_DEG
    if allowed is not None:
        ok &= allowed[b]
    out = np.zeros_like(bare)
    out[b] = fray_edges(bare[b], cell, SCRUB_BARE_FRAY_M,
                        clump_random(area.transform, b[0], b[1], seed=seed), allowed=ok | bare[b])
    return out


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
    # the jitter only where it can tip a cell: within ROCKY_GRASS_JITTER_DEG
    # of the limit (the noise at those cells alone, no full-grid float array;
    # a NaN slope or NDVI compares False)
    sl = np.asarray(slope)
    m = grass
    m &= sl >= ROCKY_GRASS_SLOPE_DEG - ROCKY_GRASS_JITTER_DEG
    m &= np.asarray(ndvi) < ROCKY_GRASS_NDVI_MAX
    if exclude is not None:
        m &= ~exclude
    rr, cc = np.nonzero(m)
    t = area.transform
    for i in range(0, len(rr), NOISE_CHUNK):       # in chunks: the noise takes ~100 B a point
        r, c = rr[i:i + NOISE_CHUNK], cc[i:i + NOISE_CHUNK]
        jit = noise_at(t.c + (c + 0.5) * t.a, t.f + (r + 0.5) * t.e, HEADLAND_JITTER_M, seed)
        m[r, c] = sl[r, c] + ROCKY_GRASS_JITTER_DEG * jit >= ROCKY_GRASS_SLOPE_DEG
    if not len(rr) or not m.any():
        return m
    # patches: labelled on the candidates' bounding box only
    r0, r1, c0, c1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1
    lab, _k = label(m[r0:r1, c0:c1], structure=np.ones((3, 3), bool))
    sizes = np.bincount(lab.ravel()) * float(area.cell_m) ** 2
    keep = sizes >= ROCKY_GRASS_MIN_M2
    keep[0] = False
    m[r0:r1, c0:c1] = keep[lab]
    return m
