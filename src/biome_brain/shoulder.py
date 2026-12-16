"""The pale gravel shoulders of the main roads, read off the satellite photo.

Highway 1 has a strip of bare pale gravel beside the asphalt, 1-3 m wide and
far wider at a pullout (Hurricane Point, Rocky Point), but not everywhere: none
through the pastures, none that can be seen under trees. So it is painted only
where the photo shows it.

Every STEP_M along a main road the photo is sampled across the road. The asphalt
in the photo lies up to 5 m beside the mapped line, so it is found first: the
grey strip that runs on along the road nearest the line. Its colour over the
stretch is the yardstick: a shoulder starts beside it and is lighter than it,
or about as light and redder, and never greener (`pale`). Where trees or their
shade hide the asphalt there is no yardstick and nothing is painted. The width
found in the photo is then laid beside the road of the map, up to where the
ground gets steep (a bank or the edge of a bluff), because a pale cut slope
looks like gravel from above.

groundedges.py paints the result (layer `shoulder`, BB_Shoulder_01) together
with the road bed along it, so the rim that shows beside the asphalt is the
same gravel and the terrain block needs no further material. Trees and bushes
keep off it (`clear_bushes`, `polygons`).
"""
from __future__ import annotations

import os

import numpy as np

SHOULDER = "shoulder"
STEP_M = 2.0
SIDE_M = 0.5                      # sample spacing across the road
SHIFT_M = 7.0                     # the photo's asphalt lies at most this far off the line
ASPHALT_HALF_M = 3.0              # surely asphalt this far from its middle (two lanes are 7-8 m)
START_M = 4.5                     # the strip begins at most this far beyond that
YARD_M = 120.0                    # the stretch the asphalt's colour is taken over
SAME_AS_YARD = 30.0               # asphalt this far off that colour (0-255): shade, a tree, a car
LIT = 125.0                       # sunlit asphalt is lighter than this (0-255)
DARK_YARD = 95.0                  # a yardstick darker than this is shade, not asphalt
JOIN_M = 1.5                      # a narrower dark line does not end the strip
MIN_M, MAX_M, MIN_RUN_M = 1.0, 20.0, 10.0
GAP_M = 8.0                       # a shorter gap along the road is closed
BED_NEAR_M = 20.0                 # the road bed turns to gravel this far past a shoulder's ends
# the ground a shoulder lies on: no steeper than this between samples 2 m apart
MAX_SLOPE = 0.35

DEFAULTS = {"min_m": MIN_M, "max_m": MAX_M, "min_run_m": MIN_RUN_M}


def pale(colour: np.ndarray, asphalt: np.ndarray) -> np.ndarray:
    """Where `colour` (..., 3) is bare pale ground beside asphalt of the colour
    `asphalt` (broadcast against it): lighter and not greener, or about as
    light, clearly redder and less green."""
    light = colour.mean(-1) - asphalt.mean(-1)
    warm = (colour[..., 0] - colour[..., 2]) - (asphalt[..., 0] - asphalt[..., 2])
    green = (colour[..., 1] - colour[..., 0]) - (asphalt[..., 1] - asphalt[..., 0])
    return ((light >= 8) & (green <= 1.5)) | ((light >= -4) & (warm >= 10) & (green <= -2))


def stations(line, step: float = STEP_M):
    """(distance, x, y, right x, right y) every `step` along a line: the
    direction is taken over 10 m, so a kink does not swing the cross-section."""
    import shapely
    s = np.arange(0.0, line.length, step)
    at = shapely.get_coordinates(shapely.line_interpolate_point(line, s))
    a = shapely.get_coordinates(shapely.line_interpolate_point(line, np.maximum(s - 5.0, 0.0)))
    b = shapely.get_coordinates(shapely.line_interpolate_point(line, np.minimum(s + 5.0, line.length)))
    t = b - a
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    return s, at[:, 0], at[:, 1], t[:, 1], -t[:, 0]


def _asphalt_middle(diff: np.ndarray, off: np.ndarray) -> np.ndarray:
    """Offset of the photo's asphalt per station: the path along the road whose
    7 m wide strip differs least from the asphalt's colour, near the line and
    without jumps (at most SIDE_M per station)."""
    from scipy import ndimage
    cost = ndimage.uniform_filter1d(np.minimum(diff, 40.0), int(7.0 / SIDE_M) + 1, axis=1)
    cand = np.flatnonzero(np.abs(off) <= SHIFT_M)
    cost = cost[:, cand] + 0.15 * np.abs(off[cand])
    total, back = cost.copy(), np.zeros(cost.shape, "int8")
    wall = np.array([1e9])
    for i in range(1, len(total)):
        prev = total[i - 1]
        ways = np.stack([np.r_[wall, prev[:-1]] + 1.5, prev, np.r_[prev[1:], wall] + 1.5])
        k = ways.argmin(0)
        total[i] += ways[k, np.arange(len(cand))]
        back[i] = k - 1
    j, path = int(total[-1].argmin()), np.zeros(len(total), int)
    for i in range(len(total) - 1, -1, -1):
        path[i] = j
        j += int(back[i, j])
    return ndimage.gaussian_filter1d(off[cand[path]], 4.0, mode="nearest")


def _runs(width: np.ndarray, min_run_m: float) -> np.ndarray:
    """Widths along the road without single odd stations: median over 14 m,
    gaps under GAP_M closed, runs under min_run_m dropped."""
    from scipy import ndimage
    w = ndimage.median_filter(width, size=7, mode="constant")
    on = w > 0
    idx = np.flatnonzero(on)
    for a, b in zip(idx, idx[1:]):
        if 1 < b - a and (b - a) * STEP_M < GAP_M:
            w[a + 1:b] = min(w[a], w[b])
    lab, n = ndimage.label(w > 0)
    for k in range(1, n + 1):
        here = lab == k
        if here.sum() * STEP_M < min_run_m:
            w[here] = 0
    return w


def measure(photo: np.ndarray, to_px, line, *, max_m: float = MAX_M, min_m: float = MIN_M,
            min_run_m: float = MIN_RUN_M) -> np.ndarray:
    """Shoulder width in metres per station of `line` (stations()), one column
    left, one right of its direction; 0 where the photo shows none. photo: H x
    W x 3; to_px(x, y) gives its (row, col) in pixel centres."""
    from scipy import ndimage
    s, x, y, rx, ry = stations(line)
    out = np.zeros((len(s), 2))
    if len(s) < 10:
        return out
    reach = SHIFT_M + ASPHALT_HALF_M + START_M + max_m
    off = np.arange(-reach, reach + 1e-6, SIDE_M)
    row, col = to_px(x[:, None] + rx[:, None] * off, y[:, None] + ry[:, None] * off)
    inside = (row >= 0) & (row <= photo.shape[0] - 1) & (col >= 0) & (col <= photo.shape[1] - 1)
    if isinstance(photo, np.ndarray):
        c = np.stack([ndimage.map_coordinates(photo[..., k], [row, col], order=1, mode="nearest",
                                              output="float32") for k in range(3)], -1)
    else:
        c = photo.sample(row, col)                   # phototiles.PhotoTiles
    c = ndimage.gaussian_filter1d(c, 1.0, axis=0, mode="nearest")
    i = np.arange(len(s))

    def at_middle(diff):
        mid = np.rint((_asphalt_middle(diff, off) - off[0]) / SIDE_M).astype(int)
        mid = np.clip(mid, 2, len(off) - 3)
        return mid, np.mean([c[i, mid + k] for k in (-2, -1, 0, 1, 2)], axis=0)

    # asphalt is the greyest strip along the road that is not shade: that gives
    # its colour, and its colour then gives its place
    _mid, yard = at_middle(c.max(-1) - c.min(-1) + np.maximum(LIT - c.mean(-1), 0.0))
    yard = ndimage.median_filter(yard, size=(int(YARD_M / STEP_M) | 1, 1), mode="nearest")
    mid, own = at_middle(np.abs(c - yard[:, None]).max(-1))
    light = pale(c, yard[:, None]) & inside
    seen = (np.abs(own - yard).max(-1) <= SAME_AS_YARD) & (yard.mean(-1) >= DARK_YARD)
    n = int(round((START_M + max_m) / SIDE_M))
    for side, sign in enumerate((-1, 1)):
        k = mid[:, None] + sign * (int(round(ASPHALT_HALF_M / SIDE_M)) + np.arange(n))
        strip = light[i[:, None], np.clip(k, 0, len(off) - 1)] & (k >= 0) & (k < len(off))
        first = strip[:, :int(START_M / SIDE_M)]
        start = np.where(first.any(1) & seen, first.argmax(1), n)
        # on to the first JOIN_M that are not pale (a rut, a kerb of grass)
        gone = ~strip
        for j in range(1, int(JOIN_M / SIDE_M)):
            gone &= ~np.c_[strip[:, j:], np.zeros((len(s), j), bool)]
        gone &= np.arange(n) >= start[:, None]
        end = np.where(gone.any(1), gone.argmax(1), n)
        w = np.minimum(np.maximum(end - start, 0) * SIDE_M, max_m)
        out[:, side] = _runs(np.where(w >= min_m, w, 0.0), min_run_m)
    return out


def _level_m(height, x, y, rx, ry, sign: int, half: float, want: np.ndarray) -> np.ndarray:
    """How far past the paved edge the ground stays level enough, per station,
    at most `want`. height(x, y) is the ground, NaN off the map."""
    far = float(want.max())
    d = half + np.arange(-2.0, far + 2.0, 2.0)
    z = height(x[:, None] + sign * rx[:, None] * d, y[:, None] + sign * ry[:, None] * d)
    steep = ~(np.abs(np.diff(z, axis=1)) <= MAX_SLOPE * 2.0)        # NaN: not level
    first = np.where(steep.any(1), steep.argmax(1), steep.shape[1])
    return np.minimum(want, np.maximum((first - 1) * 2.0, 0.0))


def strips(line, half: float, width: np.ndarray, height=None, min_m: float = MIN_M) -> tuple[list, list, np.ndarray]:
    """(shoulder polygons, stretches of road whose bed turns to gravel, the
    widths laid: `width` where the ground allows it) for a road of drawn half width `half` and the
    widths of measure()."""
    import shapely
    from scipy import ndimage
    s, x, y, rx, ry = stations(line)
    polys, near, laid = [], np.zeros(len(s), bool), np.zeros(width.shape)
    for side, sign in enumerate((-1, 1)):
        w = width[:, side]
        if not (w > 0).any():
            continue
        if height is not None:
            w = np.where(w > 0, _level_m(height, x, y, rx, ry, sign, half, w), 0.0)
            w = np.where(w >= min_m, w, 0.0)
        lab, n = ndimage.label(w > 0)
        for k in range(1, n + 1):
            g = np.flatnonzero(lab == k)
            if len(g) < 3:
                continue
            o = half + ndimage.gaussian_filter1d(np.maximum(w[g], 1.5), 1.5, mode="nearest")
            px, py = x[g], y[g]
            inner = np.c_[px, py]
            outer = np.c_[px + sign * rx[g] * o, py + sign * ry[g] * o]
            # piece by piece: one ring of the whole run crosses itself in a bend
            quads = shapely.polygons(np.stack([inner[:-1], inner[1:], outer[1:], outer[:-1]], 1))
            polys.append(shapely.union_all(shapely.make_valid(quads)))
            near[g] = True
            laid[g, side] = w[g]
    bed = []
    if near.any():
        near = ndimage.binary_dilation(near, iterations=int(BED_NEAR_M / STEP_M))
        lab, n = ndimage.label(near)
        for k in range(1, n + 1):
            g = np.flatnonzero(lab == k)
            if len(g) > 1:
                bed.append(shapely.linestrings(np.c_[x[g], y[g]]))
    return polys, bed, laid


def shoulder_mask(bundle: str, area, settings: dict, bed: np.ndarray,
                  report: dict | None = None) -> np.ndarray:
    """The cells of a bundle's map that are shoulder (with the road bed beside
    them). `report` gets road_side_m, pullout_m (side with 5 m or more) and
    roads_m."""
    import shapely
    from shapely.affinity import translate
    from . import rio
    from .guardrails import RAIL_CLASSES, _ground
    from .roadlayer import culvert_roads
    out = np.zeros(area.shape, bool)
    rep = {"roads_m": 0, "road_side_m": 0, "pullout_m": 0}
    left, bottom, _r, _t = area.bounds
    groups: dict = {}
    for r in culvert_roads(os.path.join(bundle, "roads.layer"), os.path.join(bundle, "objects")):
        if r["hw"] in RAIL_CLASSES and not r["bridge"]:
            groups.setdefault((r["hw"], r["half"]), []).append(r["line"])
    if not groups:
        return out
    # only the photo along the roads: whole, a 20 km map's takes gigabytes
    from .phototiles import photo_at
    at = np.concatenate([shapely.get_coordinates(shapely.segmentize(ln, 50.0))
                         for lines in groups.values() for ln in lines])
    photo, to_px = photo_at(bundle, area, at[:, 0] + left, at[:, 1] + bottom, 100.0)
    if photo is None:
        return out
    import rasterio
    tif = os.path.join(bundle, "heightmap.tif")
    dem = None
    if os.path.exists(tif):
        with rasterio.open(tif) as ds:
            if (ds.height, ds.width) == area.shape:
                dem = ds.read(1).astype("float32")
                if ds.nodata is not None:
                    dem[dem == ds.nodata] = np.nan
    height = None if dem is None else lambda x, y: _ground(dem, area, x - left, y - bottom)
    polys, beds = [], []
    for (_hw, half), lines in groups.items():
        merged = shapely.line_merge(shapely.union_all(lines))
        for ln in getattr(merged, "geoms", [merged]):
            ln = translate(ln, left, bottom)
            rep["roads_m"] += ln.length
            w = measure(photo, to_px, ln, max_m=float(settings["max_m"]),
                        min_m=float(settings["min_m"]), min_run_m=float(settings["min_run_m"]))
            p, b, laid = strips(ln, half, w, height, float(settings["min_m"]))
            polys += p
            beds += [g.buffer(half + 1.0, cap_style="flat") for g in b]
            rep["road_side_m"] += int((laid > 0).sum()) * STEP_M
            rep["pullout_m"] += int((laid >= 5.0).sum()) * STEP_M
    if polys:
        out |= rio.rasterize_mask(polys, area)
        if dem is not None:                      # a cell on the foot of a bank is the bank's
            r, c = np.nonzero(out & ~bed)
            at = lambda dr, dc: dem[np.clip(r + dr, 0, area.rows - 1), np.clip(c + dc, 0, area.cols - 1)]
            rise = np.hypot(at(1, 0) - at(-1, 0), at(0, 1) - at(0, -1)) / (2.0 * area.cell_m)
            steep = rise > MAX_SLOPE
            out[r[steep], c[steep]] = False
        out |= bed & rio.rasterize_mask(beds, area)
    if report is not None:
        report["shoulder"] = {k: int(round(v)) for k, v in rep.items()}
    return out


def mask_of(bundle: str, shape) -> np.ndarray | None:
    """The shoulder cells painted in a bundle, or None."""
    from .groundedges import _png
    m = _png(os.path.join(bundle, "handoff", f"surface_{SHOULDER}.png"), shape)
    return m >= 128 if m is not None and (m >= 128).any() else None


def polygons(bundle: str, area):
    """The painted shoulders as one geometry in local metres (the forest areas
    are cut back from them), or None."""
    import rasterio.features
    import shapely
    from rasterio.transform import from_origin
    from shapely.geometry import shape as to_shape
    m = mask_of(bundle, area.shape)
    if m is None:
        return None
    local = from_origin(0.0, area.rows * area.cell_m, area.cell_m, area.cell_m)
    return shapely.union_all([to_shape(g) for g, _v in rasterio.features.shapes(
        m.astype("uint8"), mask=m, transform=local)]).simplify(area.cell_m / 2)


def clear_bushes(bundle: str, area) -> int:
    """Take the rows of objects/scrub.csv off the shoulders; returns how many.
    Called wherever scrub.csv is written again (as brush.clear_cut_banks)."""
    path = os.path.join(bundle, "objects", "scrub.csv")
    m = mask_of(bundle, area.shape) if os.path.exists(path) else None
    if m is None:
        return 0
    from .bundle_trees import _read_rows
    from .objects import write_object_csv
    rows, cell = _read_rows(path), float(area.cell_m)
    kept = [r for r in rows
            if not m[min(max(int((area.rows * cell - r["z"]) / cell), 0), area.rows - 1),
                     min(max(int(r["x"] / cell), 0), area.cols - 1)]]
    if len(kept) < len(rows):
        write_object_csv(kept, path)
    return len(rows) - len(kept)
