"""Road-side fences: the fence lines beside main roads that the aerial
imagery shows and the map data (OSM) leaves out.

Main roads through pasture usually have a post-and-wire fence on each side, a
few metres past the shoulder, that nobody mapped. In NAIP greenness (NDVI) at
1 m such a fence is a straight line parallel to the road: a step in greenness
(grazed on one side, not on the other) or a thin line (the fence track). Blind
line finding in open fields is mostly wrong (field edges, tracks, shadows),
so this only looks beside main roads, and only puts a fence where the
imagery confirms one along a fair share of a stretch of grassland.

The method, per main road and side:
  1. A straightened corridor: NDVI sampled every 1 m along the road line and
     every 1 m across it (to `reach_m` each side), so a fence at a constant
     distance from a curving road is one straight column of the image.
     NDVI is read at 1 m only in tiles along the main roads (TILE_M), through
     the same NAIP path and cache as the satellite refine.
  2. A matched filter along that image: a Gaussian derivative across the
     line (sigma `sigma_m`), its mean over `along_m` along it. A step needs
     `step_min` NDVI per metre, a thin line (second derivative) `line_k` x
     that. Crests that hold for `min_line_m` (counting the filter's own
     length) at a near-constant offset are lines. Only offsets from
     `edge_clear_m` past the road's half width out to `max_offset_m` from the
     centreline count: the pavement and shoulder edge is not a fence.
  3. Runs of grassland beside the road (grass biomes; a run ends at forest,
     scrub, water, the sea, buildings, the map edge). A run is fenced when
     lines were found on `min_share` of it and on `min_confirmed_m` at least.
     The whole run then gets the fence, at the measured offset where it was
     found, carried across the gaps and smoothed. Unconfirmed runs get none.
  4. Left out: stretches where a mapped fence runs along within
     `mapped_reach_m`, water and stream crossings, the shore, ground steeper
     than `max_slope_deg`, the inside of curves too tight for the offset.
     Junctions and driveways are opened by the fence placement itself
     (objects._Roads.crossings), like any mapped fence.

The lines are computed once, when the object sources are gathered, and
written to objects/roadside_fences.geojson; the fence placement
(objects.place_objects) lays their pieces into fences.csv with a cap of their
own, so a build and `biome-brain objects <bundle>` give the same rows.

Switch: profile `output.objects.roadside_fences` (off by default). It needs
`sources.imagery.enabled`; without imagery no road-side fence is placed.
"""
from __future__ import annotations

import math
import os
from collections import OrderedDict

import numpy as np

FILE = "roadside_fences.geojson"     # objects/: the road-side fence lines
KIND = "roadside_fence"
TILE_M = 512                         # NDVI is read at 1 m in tiles this big
TILE_CACHE = 64                      # tiles kept in memory at once

DEFAULTS = {
    "roads": ["motorway", "trunk", "primary", "secondary", "tertiary"],
    "reach_m": 45.0,          # the corridor reaches this far each side
    "edge_clear_m": 7.0,      # a line counts from half width + this out
    "max_offset_m": 35.0,     # ... to this far from the centreline
    "shoulder_m": 5.0,        # the main road's surface is half width + this
    "sigma_m": 1.2,           # the filter's Gaussian across the line
    "along_m": 50.0,          # ... and its mean along it
    "step_min": 0.02,         # NDVI per metre for a step
    "line_k": 0.45,           # a thin line needs this x step_min (2nd derivative)
    "min_line_m": 100.0,      # a line is at least this long
    "max_wander_m": 2.5,      # ... and its offset varies no more than this (RMS)
    "min_run_m": 50.0,        # shorter grassland runs are left alone
    "run_gap_m": 10.0,        # a gap this short in the grassland does not end a run
    "min_share": 0.30,        # share of a run the imagery must confirm
    "min_confirmed_m": 100.0, # ... and at least this much of it
    "smooth_m": 40.0,         # the fence's offset is smoothed over this
    "mapped_reach_m": 12.0,   # a mapped fence this close and parallel: none here
    "built_m": 20.0,          # this close to a building is built-up, not pasture
    "water_m": 8.0,           # the fence stops this far from a waterway
    "shore_m": 10.0,          # ... and from the sea
    "max_slope_deg": 35.0,    # steeper ground gets no fence
    "min_piece_m": 12.0,      # shorter bits of fence are left out
}

# class raster bits
_GRASS, _ROAD, _WATER, _BUILT, _SEA, _SHORE = 1, 2, 4, 8, 16, 32


def objects_on(profile) -> bool:
    """Whether a profile turns the object export on by itself:
    `output.objects: true`, or a settings dict without `enabled: false`
    (a dict with `enabled: false` only holds settings for a build that
    asks for objects, `--objects`)."""
    v = (getattr(profile, "output", None) or {}).get("objects") if profile else None
    if isinstance(v, dict):
        return bool(v) and bool(v.get("enabled", True))
    return bool(v)


def settings(profile) -> dict | None:
    """The road-side fence settings of a profile (DEFAULTS with its
    `output.objects.roadside_fences` on top), or None when it is off."""
    out = ((getattr(profile, "output", None) or {}).get("objects")) if profile else None
    if not isinstance(out, dict):
        return None
    rs = out.get("roadside_fences")
    if rs is True:
        rs = {}
    if not isinstance(rs, dict) or not rs.get("enabled", True):
        return None
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in rs.items() if k != "enabled"})
    cfg["roads"] = [str(r) for r in (cfg.get("roads") or [])]
    return cfg


# --------------------------------------------------------------------------- #
# NDVI at 1 m, in tiles along the roads
# --------------------------------------------------------------------------- #
class NdviTiles:
    """NDVI at 1 m from `reader(tile_area) -> array | None` (imagery.ndvi_grid
    with the profile's year and cache), read in TILE_M tiles aligned on the
    map's north-west corner, only where asked. NaN where nothing was read."""

    def __init__(self, area, reader, tile_m=TILE_M):
        self.area, self.reader, self.tile = area, reader, int(tile_m)
        left, bottom, right, top = area.bounds
        self.left, self.top, self.right, self.bottom = left, top, right, bottom
        self.cache = OrderedDict()
        self.read_any = False
        self.tiles_read = 0

    def _tile(self, i, j):
        key = (i, j)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        from rasterio.transform import from_origin
        from .area import TerrainArea
        x0, y0 = self.left + i * self.tile, self.top - j * self.tile
        cols = int(min(self.tile, math.ceil(self.right - x0)))
        rows = int(min(self.tile, math.ceil(y0 - self.bottom)))
        arr = None
        if cols > 0 and rows > 0:
            ta = TerrainArea(crs=self.area.crs, transform=from_origin(x0, y0, 1.0, 1.0),
                             cell_m=1.0, rows=rows, cols=cols, nodata=self.area.nodata)
            arr = self.reader(ta)
            self.tiles_read += 1
            if arr is not None:
                arr = np.asarray(arr, "float32")
                if arr.shape != (rows, cols) or not np.isfinite(arr).any():
                    arr = None
        if arr is not None:
            self.read_any = True
        self.cache[key] = arr
        while len(self.cache) > TILE_CACHE:
            self.cache.popitem(last=False)
        return arr

    def sample(self, x, y):
        """NDVI at the points (x, y) (arrays, map CRS), bilinear."""
        from scipy import ndimage as ndi
        x = np.asarray(x, "float64")
        y = np.asarray(y, "float64")
        out = np.full(x.shape, np.nan, "float32")
        inside = (x >= self.left) & (x < self.right) & (y > self.bottom) & (y <= self.top)
        i = np.floor((x - self.left) / self.tile).astype(np.int64)
        j = np.floor((self.top - y) / self.tile).astype(np.int64)
        for ti, tj in sorted(set(zip(i[inside].tolist(), j[inside].tolist()))):
            sel = inside & (i == ti) & (j == tj)
            arr = self._tile(ti, tj)
            if arr is None:
                continue
            cc = x[sel] - (self.left + ti * self.tile) - 0.5
            rr = (self.top - tj * self.tile) - y[sel] - 0.5
            out[sel] = ndi.map_coordinates(arr, [rr, cc], order=1, mode="nearest")
        return out


def naip_reader(profile, dem_path=None):
    """reader(tile_area) for NdviTiles from the profile's imagery settings,
    or None when imagery is off."""
    img = (getattr(profile, "sources", None) or {}).get("imagery") or {}
    if not img.get("enabled"):
        return None
    from .imagery import ndvi_grid
    cache = img.get("cache_dir") or os.path.join(
        os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data", "naip_cache")
    year = img.get("year")

    def read(ta):
        return ndvi_grid(ta, cache_dir=cache, year=year, max_tiles=8)
    return read


# --------------------------------------------------------------------------- #
# the ground around the roads
# --------------------------------------------------------------------------- #
def class_raster(area, *, grass, roads=(), main=(), cfg=None, waters=None, buildings=None,
                 ocean=None):
    """One uint8 raster on the map grid: grass biomes (_GRASS), road surfaces
    (_ROAD: every road's half width, main roads' + shoulder_m, other roads'
    + 2.5 m), waterways and water (_WATER, + water_m), buildings (_BUILT, +
    built_m), the sea (_SEA) and the shore (_SHORE, the sea + shore_m).
    grass: a bool array; roads: [(LineString, half width)]; main: their
    indexes that are main roads."""
    from rasterio import features
    from scipy import ndimage as ndi
    cfg = cfg or DEFAULTS
    cls = np.where(np.asarray(grass, bool), _GRASS, 0).astype("uint8")
    main = set(main)

    def burn(shapes, bit):
        shapes = [(g, 1) for g in shapes if g is not None and not g.is_empty]
        if not shapes:
            return
        m = features.rasterize(shapes, out_shape=area.shape, transform=area.transform,
                               fill=0, dtype="uint8", all_touched=True)
        cls[m > 0] |= bit
    burn([ln.buffer(h + (cfg["shoulder_m"] if k in main else 2.5))
          for k, (ln, h) in enumerate(roads)], _ROAD)
    if waters is not None and not waters.is_empty:
        burn([waters.buffer(float(cfg["water_m"]))], _WATER)
    if buildings is not None and len(buildings):
        burn([g.buffer(float(cfg["built_m"])) for g in buildings], _BUILT)
    if ocean is not None:
        sea = np.asarray(ocean, bool)
        cls[sea] |= _SEA
        r = max(1, int(round(float(cfg["shore_m"]) / area.cell_m)))
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        shore = ndi.binary_dilation(sea, structure=(xx * xx + yy * yy) <= r * r)
        cls[shore] |= _SHORE
    return cls


def _sample_cls(cls, area, x, y):
    inv = ~area.transform
    c, r = inv * (np.asarray(x, "float64"), np.asarray(y, "float64"))
    c = np.floor(c).astype(np.int64)
    r = np.floor(r).astype(np.int64)
    ok = (r >= 0) & (r < area.rows) & (c >= 0) & (c < area.cols)
    out = np.zeros(np.shape(x), "uint8")
    out[ok] = cls[r[ok], c[ok]]
    return out, ok


def _sample_dem(dem, area, x, y):
    if dem is None:
        return np.zeros(np.shape(x), "float32")
    from scipy import ndimage as ndi
    inv = ~area.transform
    c, r = inv * (np.asarray(x, "float64"), np.asarray(y, "float64"))
    return ndi.map_coordinates(np.asarray(dem, "float32"), [r - 0.5, c - 0.5], order=1,
                               mode="nearest")


# --------------------------------------------------------------------------- #
# one road line
# --------------------------------------------------------------------------- #
def _stations(line, step=1.0):
    """Points every `step` m along `line`, the left normal at each (from the
    tangent over 10 m) and the curvature (1/m, + turning left)."""
    import shapely
    n = max(int(line.length // step) + 1, 2)
    s = np.linspace(0.0, line.length, n)

    def at(d):
        return shapely.get_coordinates(shapely.line_interpolate_point(line, d))[:, :2]
    pts = at(s)
    a = at(np.maximum(s - 5.0, 0.0))
    b = at(np.minimum(s + 5.0, line.length))
    t = b - a
    tl = np.hypot(t[:, 0], t[:, 1])
    tl[tl == 0] = 1.0
    t /= tl[:, None]
    nrm = np.column_stack([-t[:, 1], t[:, 0]])
    head = np.unwrap(np.arctan2(t[:, 1], t[:, 0]))
    curv = np.gradient(head, s) if n > 2 else np.zeros(n)
    return s, pts, nrm, curv


def _runs(flag, min_len, gap):
    """[(i0, i1)] maximal runs of True in `flag` (1 m stations), gaps up to
    `gap` bridged, at least `min_len` long; i1 exclusive."""
    idx = np.flatnonzero(flag)
    if not len(idx):
        return []
    out, a, prev = [], idx[0], idx[0]
    for k in idx[1:]:
        if k - prev > gap + 1:
            out.append((a, prev + 1))
            a = k
        prev = k
    out.append((a, prev + 1))
    return [(a, b) for a, b in out if b - a >= min_len]


def detect_lines(img, ok, offsets, cfg):
    """Lines parallel to the road in a straightened corridor image.

    img: NDVI [station, offset] (1 m both ways), ok: where it may be used,
    offsets: the offset of each column (m, + left). Returns, per side
    ("left", "right"), an array with the offset (m from the centreline,
    positive) of the nearest confirmed line at each station, NaN where none."""
    from scipy import ndimage as ndi
    f = np.where(np.isfinite(img), img, 0.0).astype("float32")
    okf = (ok & np.isfinite(img)).astype("float32")
    sig = float(cfg["sigma_m"])
    L = max(int(round(float(cfg["along_m"]))), 1)
    cover = ndi.uniform_filter1d(okf, L, axis=0, mode="constant")
    resp = {}
    for kind, order in (("step", 1), ("line", 2)):
        d = ndi.gaussian_filter1d(f, sig, axis=1, order=order, mode="nearest")
        r = np.abs(ndi.uniform_filter1d(d * okf, L, axis=0, mode="constant"))
        r[cover < 0.9] = 0.0
        resp[kind] = r
    t_step = float(cfg["step_min"])
    t_line = t_step * float(cfg["line_k"])
    out = {}
    min_rows = max(float(cfg["min_line_m"]) - 0.6 * L, 1.0)
    for side, sl in (("left", offsets >= 0), ("right", offsets <= 0)):
        cols = np.flatnonzero(sl)
        k = np.abs(offsets[cols])
        order = np.argsort(k)
        cols, k = cols[order], k[order]
        rs, rl = resp["step"][:, cols], resp["line"][:, cols]
        hit = np.zeros(rs.shape, bool)
        for r, thr in ((rs, t_step), (rl, t_line)):
            crest = np.ones(r.shape, bool)
            for dd in (1, 2):
                crest[:, dd:] &= r[:, dd:] >= r[:, :-dd]
                crest[:, :-dd] &= r[:, :-dd] >= r[:, dd:]
            hit |= (r > thr) & crest
        strength = np.maximum(rs / t_step, rl / t_line)
        hit &= ok[:, cols]
        hit[:, k < float(cfg["_inner"])] = False
        hit[:, k > float(cfg["max_offset_m"])] = False
        best = np.full(img.shape[0], np.nan)
        if hit.any():
            lab, n = ndi.label(ndi.binary_dilation(hit, structure=np.ones((3, 3), bool)),
                               structure=np.ones((3, 3), bool))
            lab = np.where(hit, lab, 0)
            for i, sl2 in enumerate(ndi.find_objects(lab), start=1):
                if sl2 is None:
                    continue
                rr, cc = np.nonzero(lab[sl2] == i)
                rr = rr + sl2[0].start
                cc = cc + sl2[1].start
                if rr.max() - rr.min() + 1 < min_rows:
                    continue
                if np.std(k[cc]) > float(cfg["max_wander_m"]):
                    continue
                w = strength[rr, cc]
                num = np.bincount(rr, weights=w * k[cc], minlength=img.shape[0])
                den = np.bincount(rr, weights=w, minlength=img.shape[0])
                have = den > 0
                off = np.full(img.shape[0], np.nan)
                off[have] = num[have] / den[have]
                closer = have & ~(best <= off)          # the line nearest the road
                best[closer] = off[closer]
        out[side] = best
    return out


def _smooth_offsets(off, conf, smooth_m):
    """The fence offset along a run: the confirmed offsets (median over
    25 m), carried across the gaps, held at the ends, smoothed over smooth_m."""
    from scipy import ndimage as ndi
    n = len(off)
    idx = np.flatnonzero(conf)
    vals = off[idx]
    med = np.array([np.median(vals[(idx >= i - 12) & (idx <= i + 12)]) for i in idx])
    full = np.interp(np.arange(n), idx, med)
    w = max(int(round(smooth_m)), 1)
    return ndi.uniform_filter1d(full, w, mode="nearest")


def analyse_line(line, half, ctx, cfg):
    """The road-side fences of one road line, both sides.

    ctx: dict with `area`, `cls` (class_raster), `ndvi` (NdviTiles), `dem`,
    `mapped` (STRtree, segments, bearings of the mapped fences or None).
    Returns ([(LineString, side, offset_m)], {side: stats})."""
    from shapely.geometry import LineString, Point
    area = ctx["area"]
    s, pts, nrm, curv = _stations(line)
    R = float(cfg["reach_m"])
    offsets = np.arange(-int(R), int(R) + 1, dtype="float64")
    X = pts[:, 0:1] + nrm[:, 0:1] * offsets[None, :]
    Y = pts[:, 1:2] + nrm[:, 1:2] * offsets[None, :]
    img = ctx["ndvi"].sample(X, Y)
    cl, inside = _sample_cls(ctx["cls"], area, X, Y)
    grass = ((cl & _GRASS) > 0) & ((cl & (_WATER | _BUILT | _SEA)) == 0) & inside
    from scipy import ndimage as ndi
    near = ndi.maximum_filter(grass, size=(9, 9), mode="constant")
    ok = near & ((cl & (_ROAD | _WATER | _SEA)) == 0) & inside
    cfg = dict(cfg)
    cfg["_inner"] = half + float(cfg["edge_clear_m"])
    found = detect_lines(img, ok, offsets, cfg)
    band = (np.abs(offsets) >= cfg["_inner"]) & (np.abs(offsets) <= float(cfg["max_offset_m"]))
    fences, stats = [], {}
    for side, sign in (("left", 1.0), ("right", -1.0)):
        cols = band & (np.sign(offsets) == sign)
        gshare = grass[:, cols].mean(axis=1) if cols.any() else np.zeros(len(s))
        is_grass = gshare >= 0.5
        runs = _runs(is_grass, float(cfg["min_run_m"]), float(cfg["run_gap_m"]))
        off = found[side]
        conf = np.isfinite(off)
        st = {"grass_m": 0.0, "confirmed_m": 0.0, "fenced_runs_m": 0.0, "fenced_m": 0.0,
              "runs": len(runs), "runs_fenced": 0, "offsets": []}
        for a, b in runs:
            n = b - a
            c = conf[a:b]
            st["grass_m"] += n
            st["confirmed_m"] += float(c.sum())
            if c.sum() < float(cfg["min_confirmed_m"]) or c.mean() < float(cfg["min_share"]):
                continue
            st["runs_fenced"] += 1
            st["fenced_runs_m"] += n
            o = _smooth_offsets(off[a:b], c, float(cfg["smooth_m"]))
            o = np.maximum(o, cfg["_inner"])
            st["offsets"] += off[a:b][c].tolist()
            P = pts[a:b] + nrm[a:b] * (sign * o)[:, None]
            keep = _keep(P, pts[a:b], nrm[a:b], sign, o, curv[a:b], ctx, cfg)
            for i0, i1 in _runs(keep, float(cfg["min_piece_m"]), 0):
                q = P[i0:i1]
                if len(q) < 2:
                    continue
                g = LineString(q).simplify(0.2)
                if g.length >= float(cfg["min_piece_m"]) and g.is_valid:
                    fences.append((g, side, float(np.median(o[i0:i1]))))
                    st["fenced_m"] += g.length
        offs = np.asarray(st.pop("offsets"))
        st["offset_median_m"] = round(float(np.median(offs)), 1) if len(offs) else None
        st["offset_p10_m"] = round(float(np.percentile(offs, 10)), 1) if len(offs) else None
        st["offset_p90_m"] = round(float(np.percentile(offs, 90)), 1) if len(offs) else None
        for key in ("grass_m", "confirmed_m", "fenced_runs_m", "fenced_m"):
            st[key] = round(st[key], 1)
        stats[side] = st
    return fences, stats


def _keep(P, C, N, sign, o, curv, ctx, cfg):
    """Which fence points stand: not by a mapped fence along the road, off
    water, the shore and steep ground, not inside a curve too tight."""
    from shapely.geometry import Point
    area = ctx["area"]
    cl, inside = _sample_cls(ctx["cls"], area, P[:, 0], P[:, 1])
    keep = inside & ((cl & (_WATER | _SHORE | _SEA | _BUILT)) == 0)
    keep &= ~(sign * curv * o > 0.7)                     # inner side of a tight bend
    # steep ground: rise over run across 4 m, the steeper way
    dem = ctx.get("dem")
    if dem is not None:
        h = [_sample_dem(dem, area, P[:, 0] + dx, P[:, 1] + dy)
             for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2))]
        grade = np.maximum(np.abs(h[1] - h[0]), np.abs(h[3] - h[2])) / 4.0
        keep &= grade <= math.tan(math.radians(float(cfg["max_slope_deg"])))
    mp = ctx.get("mapped")
    if mp is not None:
        tree, segs, brg = mp
        reach = float(cfg["mapped_reach_m"])
        t = np.column_stack([N[:, 1], -N[:, 0]])          # road direction
        rb = np.degrees(np.arctan2(t[:, 1], t[:, 0])) % 180.0
        for i in range(len(P)):
            pt = Point(P[i])
            for j in tree.query(pt.buffer(reach)):
                if segs[j].distance(pt) <= reach:
                    d = abs(brg[j] - rb[i]) % 180.0
                    if min(d, 180.0 - d) <= 20.0:
                        keep[i] = False
                        break
    # a gap left by a cut is widened a little (no fence post on the bank)
    from scipy import ndimage as ndi
    return ~ndi.binary_dilation(~keep, iterations=2) if (~keep).any() else keep


def _mapped_index(fences):
    """(STRtree, segments, bearings 0-180) of mapped fence lines, or None."""
    from shapely import STRtree
    from shapely.geometry import LineString
    segs, brg = [], []
    for g in fences or []:
        if g is None or g.is_empty:
            continue
        parts = g.geoms if hasattr(g, "geoms") else [g]
        for p in parts:
            if p.geom_type == "Polygon":
                p = LineString(p.exterior.coords)
            if p.geom_type != "LineString":
                continue
            c = list(p.coords)
            for a, b in zip(c, c[1:]):
                if a != b:
                    segs.append(LineString([a, b]))
                    brg.append(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0)
    if not segs:
        return None
    return STRtree(segs), segs, np.asarray(brg)


def main_road_lines(roads, classes):
    """[(LineString, highway, half width)] of the main roads in `roads`
    ([(geometry, highway)]): the lines of one class joined end to end."""
    import shapely
    from .roadlayer import tag_for_highway
    by = {}
    for g, hw in roads or []:
        hw = (hw or "").strip()
        if hw in classes and g is not None and not g.is_empty:
            by.setdefault(hw, []).append(shapely.set_precision(g, 0.05))
    out = []
    for hw in sorted(by):
        merged = shapely.line_merge(shapely.unary_union(by[hw]))
        parts = merged.geoms if hasattr(merged, "geoms") else [merged]
        half = float(tag_for_highway(hw)["width"]) / 2.0
        for p in sorted(parts, key=lambda p: (-p.length, p.coords[0])):
            if p.geom_type == "LineString" and p.length >= 20.0:
                out.append((p, hw, half))
    return out


def roadside_fence_lines(roads, area, cfg, *, grass, ndvi, dem=None, mapped=None,
                         waters=None, buildings=None, ocean=None):
    """The road-side fence lines of a map.

    roads: [(geometry, highway)] (the bundle's final road lines); grass: bool
    array of grass biomes on the map grid; ndvi: an NdviTiles; mapped: the
    mapped fence geometries; waters: one geometry; buildings: footprints;
    ocean: bool array. Returns (GeoDataFrame-ready rows [(LineString, props)],
    report)."""
    from .roadlayer import tag_for_highway
    classes = set(cfg["roads"])
    main = main_road_lines(roads, classes)
    every = []
    main_idx = []
    for g, hw in roads or []:
        if g is None or g.is_empty:
            continue
        for p in (g.geoms if hasattr(g, "geoms") else [g]):
            if p.geom_type == "LineString" and p.length > 0:
                if (hw or "").strip() in classes:
                    main_idx.append(len(every))
                every.append((p, float(tag_for_highway(hw or "")["width"]) / 2.0))
    cls = class_raster(area, grass=grass, roads=every, main=main_idx, cfg=cfg, waters=waters,
                       buildings=buildings, ocean=ocean)
    ctx = {"area": area, "cls": cls, "ndvi": ndvi, "dem": dem, "mapped": _mapped_index(mapped)}
    rows, per_road = [], []
    for line, hw, half in main:
        fences, stats = analyse_line(line, half, ctx, cfg)
        for g, side, off in fences:
            rows.append((g, {"kind": KIND, "road": hw, "side": side,
                             "offset_m": round(off, 1)}))
        per_road.append({"road": hw, "length_m": round(line.length, 1), **{
            side: stats[side] for side in ("left", "right")}})
    rep = {"roads": len(main), "main_road_m": round(sum(l.length for l, _h, _w in main), 1),
           "lines": len(rows), "length_m": round(sum(g.length for g, _p in rows), 1),
           "per_road": per_road}
    for key in ("grass_m", "confirmed_m", "fenced_runs_m", "fenced_m"):
        rep[key] = round(sum(r[s][key] for r in per_road for s in ("left", "right")), 1)
    return rows, rep


# --------------------------------------------------------------------------- #
# the build step
# --------------------------------------------------------------------------- #
def write_lines(rows, area, out_dir):
    """objects/roadside_fences.geojson from roadside_fence_lines' rows (none:
    the file is removed)."""
    path = os.path.join(out_dir, FILE)
    if not rows:
        if os.path.exists(path):
            os.remove(path)
        return None
    import geopandas as gpd
    from .objects import _geojson_if_changed
    g = gpd.GeoDataFrame([p for _g, p in rows], geometry=[g for g, _p in rows], crs=area.crs)
    _geojson_if_changed(g.to_crs("EPSG:4326"), path)
    return path


def export_roadside_fences(bundle, area, profile, *, biome_id, dem=None, ocean=None,
                           reader=None, dem_path=None, debug=False) -> dict | None:
    """The build's road-side fence step: after the sources, features and road
    lines are written (objects/, roads.layer), before the models are picked.
    Writes objects/roadside_fences.geojson, or removes it when the profile
    has the option off, imagery is off or none could be read. Returns the
    report (None when the option is off).

    reader: reader(tile_area) -> NDVI array or None (tests); default the
    profile's NAIP (naip_reader)."""
    odir = os.path.join(bundle, "objects")
    cfg = settings(profile)
    if cfg is None:
        write_lines([], area, odir)
        return None
    if reader is None:
        reader = naip_reader(profile, dem_path)
    if reader is None:
        write_lines([], area, odir)
        print("  objects: road-side fences need sources.imagery.enabled; none placed")
        return {"lines": 0, "note": "imagery off"}
    from .objects import _waters, bundle_roads, read_sources
    roads = bundle_roads(bundle, area)
    codes = [b.code for b in profile.biomes if getattr(b, "kind", None) == "grass"]
    grass = np.isin(np.asarray(biome_id), codes) if codes else np.zeros(area.shape, bool)
    src = read_sources(odir, area)
    mapped = list(src["fence"].geometry) if src.get("fence") is not None else []
    blds = list(src["buildings"].geometry) if src.get("buildings") is not None else []
    tiles = NdviTiles(area, reader)
    rows, rep = roadside_fence_lines(roads, area, cfg, grass=grass, ndvi=tiles, dem=dem,
                                     mapped=mapped, waters=_waters(odir, area),
                                     buildings=blds, ocean=ocean)
    rep["ndvi_tiles"] = tiles.tiles_read
    if not tiles.read_any and rep["roads"]:
        rows = []
        rep["lines"], rep["length_m"] = 0, 0.0
        rep["note"] = "no imagery could be read"
        print("  objects: no NAIP imagery could be read along the main roads; "
              "no road-side fences placed")
    write_lines(rows, area, odir)
    if rows or debug:
        print(f"  objects: road-side fences: {rep['lines']} lines, {rep['length_m']:.0f} m "
              f"along {rep['fenced_runs_m']:.0f} m of confirmed grassland "
              f"({rep['grass_m']:.0f} m of grassland beside {rep['main_road_m']:.0f} m "
              f"of main road, both sides)")
    return rep
