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
     every 1 m across it, so a fence at a constant distance from a curving
     road is one straight column of the image. NDVI is read at 1 m only in
     tiles along the main roads (TILE_M), through the same NAIP path and
     cache as the satellite refine.
  2. A matched filter along that image: a Gaussian derivative across the
     line (sigma `sigma_m`), its mean over `along_m` along it. A step needs
     `step_min` NDVI per metre, a thin line (second derivative) `line_k` x
     that. Crests that hold for `min_line_m` (counting the filter's own
     length) at a near-constant offset are candidate lines. Only offsets from
     `edge_clear_m` past the road's half width out to `max_offset_m` (for an
     8 m road; scaled with the road's width) count: the pavement and shoulder
     edge is not a fence, and a line far out is a field edge or a track.
  3. Runs of grassland beside the road (grass biomes; a run ends at forest,
     scrub, water, the sea, buildings, the map edge, and where no imagery
     could be read). Per run one line is chosen: the distance from the
     centreline that most of the run's candidate length agrees on (within
     `offset_tol_m`); candidates further from it do not count. A run is
     fenced when that line was found on `min_share` of it and on
     `min_confirmed_m` at least (`edge_min_confirmed_m` for a run the map
     edge cuts). The whole run then gets the fence at that line's measured
     distance, held across the gaps (never more than `offset_tol_m` from the
     chosen distance) and smoothed: the fence follows the road.
  4. Left out: stretches where a mapped fence runs along within
     `mapped_reach_m`, water and stream crossings, the shore, buildings,
     ground steeper than `max_slope_deg`, points under
     lidar canopy over `canopy_max_m` (sources.canopy.path), points nearer
     to any part of the road than the fence's own distance (the inside of a
     tight bend or a sharp corner). Where a main road ends on another, its
     fences stop `junction_gap_m` short of the other road's fence line. A
     fence line shorter than `min_piece_m` is left out. Driveways and other
     road crossings are opened by the fence placement itself
     (objects._Roads.crossings), like any mapped fence.

The lines are computed once per build, when the object sources are gathered,
and written to objects/roadside_fences.geojson; the fence placement
(objects.place_objects) lays their pieces into objects/roadside_fences.csv,
a class of its own (model and cap: `roadside_fence` in prefab_mapping.json),
whatever happened to the mapped fences' source, so a build and
`biome-brain objects <bundle>` give the same rows.

Switch: profile `output.objects.roadside_fences` (off by default). It needs
`sources.imagery.enabled`; without imagery no road-side fence is placed. It
needs the waterways and water areas too (from the features export of the
same build, or loaded for this step alone); without them none is placed.
"""
from __future__ import annotations

import math
import os
from collections import OrderedDict

import numpy as np

FILE = "roadside_fences.geojson"     # objects/: the road-side fence lines
CSV = "roadside_fences.csv"          # objects/: their pieces (objects.place_objects)
KIND = "roadside_fence"
TILE_M = 512                         # NDVI is read at 1 m in tiles this big
TILE_CACHE = 64                      # tiles kept in memory at once
ROAD_WIDTH_REF = 8.0                 # max_offset_m is for a road this wide

DEFAULTS = {
    "roads": ["motorway", "trunk", "primary", "secondary", "tertiary"],
    "reach_m": 45.0,          # the corridor reaches this far each side (at least)
    "edge_clear_m": 7.0,      # a line counts from half width + this out
    "max_offset_m": 20.0,     # ... to this far from the centreline of an 8 m road
                              # (scaled with the road's width: 35 m for a 14 m one)
    "offset_tol_m": 3.0,      # a run's line: confirmations this close to its distance
    "shoulder_m": 5.0,        # the main road's surface is half width + this
    "sigma_m": 1.2,           # the filter's Gaussian across the line
    "along_m": 50.0,          # ... and its mean along it
    "step_min": 0.02,         # NDVI per metre for a step
    "line_k": 0.45,           # a thin line needs this x step_min (2nd derivative)
    "min_line_m": 100.0,      # a candidate line is at least this long
    "max_wander_m": 2.5,      # ... and its offset varies no more than this (RMS)
    "min_run_m": 50.0,        # shorter grassland runs are left alone
    "run_gap_m": 10.0,        # a gap this short in the grassland does not end a run
    "min_share": 0.30,        # share of a run the imagery must confirm
    "min_confirmed_m": 100.0, # ... and at least this much of it
    "strong_share": 0.40,     # a run confirmed on this share of it ...
    "strong_min_confirmed_m": 70.0,  # ... needs only this much
    "edge_min_confirmed_m": 50.0,  # ... and a run the map edge cuts this much
    "smooth_m": 60.0,         # the fence's distance is smoothed over this
    "mapped_reach_m": 12.0,   # a mapped fence this close and parallel: none here
    "built_m": 20.0,          # this close to a building is built-up, not pasture
    "water_m": 8.0,           # the fence stops this far from a waterway
    "shore_m": 10.0,          # ... and from the sea
    "max_slope_deg": 35.0,    # steeper ground gets no fence
    "canopy_max_m": 5.0,      # lidar canopy taller than this: no fence point
    "junction_gap_m": 2.0,    # a side road's fence stops this short of the other's
    "min_piece_m": 60.0,      # shorter fence lines are left out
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


def max_offset(cfg, half) -> float:
    """The farthest a fence line may stand from the centreline of a road of
    half width `half`: max_offset_m for an 8 m road, scaled with the width."""
    return float(cfg["max_offset_m"]) * (2.0 * half) / ROAD_WIDTH_REF


# --------------------------------------------------------------------------- #
# NDVI at 1 m, in tiles along the roads
# --------------------------------------------------------------------------- #
class NdviTiles:
    """NDVI at 1 m from `reader(tile_area)` (imagery.ndvi_grid with the
    profile's year and cache), read in TILE_M tiles aligned on the map's
    north-west corner, only where asked. NaN where nothing was read.

    The reader returns an array, None (the tile could not be read), or
    (array, failed): `failed` NAIP images of the tile could not be read, so
    it has holes (NaN) where they were. A tile that failed is tried once per
    build: it is remembered as failed for this object, never as empty, and
    nothing of it is written to any cache. tiles_read counts tiles with
    imagery, tiles_failed tiles with none, tiles_partial tiles with holes."""

    def __init__(self, area, reader, tile_m=TILE_M):
        self.area, self.reader, self.tile = area, reader, int(tile_m)
        left, bottom, right, top = area.bounds
        self.left, self.top, self.right, self.bottom = left, top, right, bottom
        self.cache = OrderedDict()
        self.failed = set()
        self.read_any = False
        self.tiles_read = 0
        self.tiles_failed = 0
        self.tiles_partial = 0

    def _tile(self, i, j):
        key = (i, j)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        if key in self.failed:
            return None
        from rasterio.transform import from_origin
        from .area import TerrainArea
        x0, y0 = self.left + i * self.tile, self.top - j * self.tile
        cols = int(min(self.tile, math.ceil(self.right - x0)))
        rows = int(min(self.tile, math.ceil(y0 - self.bottom)))
        if cols <= 0 or rows <= 0:
            return None
        ta = TerrainArea(crs=self.area.crs, transform=from_origin(x0, y0, 1.0, 1.0),
                         cell_m=1.0, rows=rows, cols=cols, nodata=self.area.nodata)
        got = self.reader(ta)
        holes = 0
        if isinstance(got, tuple):
            got, holes = got
        arr = None
        if got is not None:
            arr = np.asarray(got, "float32")
            if arr.shape != (rows, cols) or not np.isfinite(arr).any():
                arr = None
        if arr is None:
            self.failed.add(key)
            self.tiles_failed += 1
            return None
        self.tiles_read += 1
        self.tiles_partial += bool(holes)
        self.read_any = True
        self.cache[key] = arr
        while len(self.cache) > TILE_CACHE:
            self.cache.popitem(last=False)
        return arr

    def sample(self, x, y):
        """NDVI at the points (x, y) (arrays, map CRS), bilinear. NaN where
        no imagery was read (and next to such a hole)."""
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
            # NaN stays NaN: bilinear over a hole gives NaN (map_coordinates
            # spreads it to the neighbours it touches)
            out[sel] = ndi.map_coordinates(arr, [rr, cc], order=1, mode="nearest")
        return out


def naip_reader(profile, dem_path=None):
    """reader(tile_area) for NdviTiles from the profile's imagery settings,
    or None when imagery is off. Returns (NDVI, NAIP images that failed)."""
    img = (getattr(profile, "sources", None) or {}).get("imagery") or {}
    if not img.get("enabled"):
        return None
    from .imagery import ndvi_grid
    cache = img.get("cache_dir") or os.path.join(
        os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data", "naip_cache")
    year = img.get("year")

    def read(ta):
        status = {}
        arr = ndvi_grid(ta, cache_dir=cache, year=year, max_tiles=8, status=status)
        return arr, int(status.get("failed", 0) or 0)
    return read


# --------------------------------------------------------------------------- #
# lidar canopy
# --------------------------------------------------------------------------- #
class Canopy:
    """Canopy height (m) from a lidar canopy raster (sources.canopy.path),
    read in windows around the points asked for."""

    def __init__(self, path, crs):
        import rasterio
        self.ds = rasterio.open(path)
        self.crs = crs
        self.same = self.ds.crs is not None and self.ds.crs == crs
        self.tr = None
        if not self.same and self.ds.crs is not None:
            from pyproj import Transformer
            self.tr = Transformer.from_crs(crs, self.ds.crs, always_xy=True)

    def height(self, x, y):
        """The tallest canopy within about 1 m of each point (0 where none)."""
        from rasterio.windows import Window
        from scipy import ndimage as ndi
        x = np.asarray(x, "float64")
        y = np.asarray(y, "float64")
        out = np.zeros(x.shape, "float32")
        if not len(x):
            return out
        if self.tr is not None:
            x, y = self.tr.transform(x, y)
        inv = ~self.ds.transform
        c, r = inv * (x, y)
        c0, r0 = int(math.floor(np.min(c))) - 3, int(math.floor(np.min(r))) - 3
        c1, r1 = int(math.ceil(np.max(c))) + 3, int(math.ceil(np.max(r))) + 3
        try:
            arr = self.ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0), boundless=True,
                               fill_value=0, masked=True)
        except Exception:
            return out
        arr = np.where(np.ma.getmaskarray(arr), 0, np.ma.getdata(arr)).astype("float32")
        arr = np.nan_to_num(arr, nan=0.0)
        px = abs(self.ds.transform.a) or 1.0
        k = max(int(round(1.0 / px)), 1)
        arr = ndi.maximum_filter(arr, size=2 * k + 1, mode="nearest")
        ci = np.clip(np.floor(c).astype(np.int64) - c0, 0, arr.shape[1] - 1)
        ri = np.clip(np.floor(r).astype(np.int64) - r0, 0, arr.shape[0] - 1)
        out[:] = arr[ri, ci]
        return out

    def close(self):
        self.ds.close()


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
    """Candidate lines parallel to the road in a straightened corridor image.

    img: NDVI [station, offset] (1 m both ways), ok: where it may be used,
    offsets: the offset of each column (m, + left); cfg `_inner` and `_outer`:
    the band of distances from the centreline that count. Returns, per side
    ("left", "right"), a list of lines, each (stations, distances): the
    stations it was found at and its distance from the centreline there (m,
    positive)."""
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
        hit[:, k > float(cfg["_outer"])] = False
        lines = []
        if hit.any():
            lab, _n = ndi.label(ndi.binary_dilation(hit, structure=np.ones((3, 3), bool)),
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
                have = np.flatnonzero(den > 0)
                lines.append((have, num[have] / den[have]))
        out[side] = lines
    return out


def pick_line(lines, a, b, tol, lo, hi):
    """One line for the stations a..b (exclusive) out of the candidate lines
    (detect_lines): the distance most of the stretch's candidate length
    agrees on within `tol`, between lo and hi (the nearest to the road on a
    tie). Returns (distance or None, the accepted distance at each station
    of the stretch: the candidate nearest that distance and within `tol`,
    NaN where none)."""
    n = b - a
    acc = np.full(n, np.nan)
    st, off = [], []
    for idx, o in lines:
        m = (idx >= a) & (idx < b)
        if m.any():
            st.append(idx[m] - a)
            off.append(o[m])
    if not st:
        return None, acc
    st, off = np.concatenate(st), np.concatenate(off)
    grid = np.arange(lo, hi + 1e-9, 0.25)
    counts = np.array([len(np.unique(st[np.abs(off - d) <= tol])) for d in grid])
    best = int(counts.max()) if len(counts) else 0
    if best == 0:
        return None, acc
    i0 = int(np.argmax(counts))
    i1 = i0
    while i1 + 1 < len(counts) and counts[i1 + 1] == best:
        i1 += 1
    d0 = 0.5 * (grid[i0] + grid[i1])
    near = np.abs(off - d0) <= tol
    d = float(np.median(off[near]))
    # each station: the candidate nearest d, if within tol
    gap = np.abs(off - d)
    ok = gap <= tol
    order = np.lexsort((gap[ok], st[ok]))
    s_ok, o_ok = st[ok][order], off[ok][order]
    first = np.ones(len(s_ok), bool)
    first[1:] = s_ok[1:] != s_ok[:-1]
    acc[s_ok[first]] = o_ok[first]
    return d, acc


def _smooth_offsets(off, conf, smooth_m, d=None, tol=None):
    """The fence's distance along a run: the accepted distances (median over
    25 m), held across the gaps (interpolated between the two sides of a gap
    of the same line; the end value past the ends), smoothed over smooth_m
    and, with d and tol, kept within tol of the run's distance d."""
    from scipy import ndimage as ndi
    n = len(off)
    idx = np.flatnonzero(conf)
    vals = off[idx]
    med = np.array([np.median(vals[(idx >= i - 12) & (idx <= i + 12)]) for i in idx])
    full = np.interp(np.arange(n), idx, med)
    w = max(int(round(smooth_m)), 1)
    full = ndi.uniform_filter1d(full, w, mode="nearest")
    if d is not None and tol is not None:
        full = np.clip(full, d - tol, d + tol)
    return full


def analyse_line(line, half, ctx, cfg):
    """The road-side fences of one road line, both sides.

    ctx: dict with `area`, `cls` (class_raster), `ndvi` (NdviTiles), `dem`,
    `mapped` (STRtree, segments, bearings of the mapped fences or None),
    `canopy` (a Canopy or None) and optionally `runs` (a list that gets one
    dict per grassland run, for checks).
    Returns ([(LineString, side, offset_m)], {side: stats})."""
    from shapely.geometry import LineString
    from scipy import ndimage as ndi
    area = ctx["area"]
    cfg = dict(cfg)
    cfg["_inner"] = half + float(cfg["edge_clear_m"])
    cfg["_outer"] = max(max_offset(cfg, half), cfg["_inner"] + 1.0)
    tol = float(cfg["offset_tol_m"])
    s, pts, nrm, curv = _stations(line)
    R = int(math.ceil(max(float(cfg["reach_m"]), cfg["_outer"] + 8.0)))
    offsets = np.arange(-R, R + 1, dtype="float64")
    X = pts[:, 0:1] + nrm[:, 0:1] * offsets[None, :]
    Y = pts[:, 1:2] + nrm[:, 1:2] * offsets[None, :]
    img = ctx["ndvi"].sample(X, Y)
    cl, inside = _sample_cls(ctx["cls"], area, X, Y)
    grass = ((cl & _GRASS) > 0) & ((cl & (_WATER | _BUILT | _SEA)) == 0) & inside
    near = ndi.maximum_filter(grass, size=(9, 9), mode="constant")
    ok = near & ((cl & (_ROAD | _WATER | _SEA)) == 0) & inside
    found = detect_lines(img, ok, offsets, cfg)
    band = (np.abs(offsets) >= cfg["_inner"]) & (np.abs(offsets) <= cfg["_outer"])
    left, bottom, right, top = area.bounds
    edge_d = np.minimum.reduce([pts[:, 0] - left, right - pts[:, 0],
                                pts[:, 1] - bottom, top - pts[:, 1]])
    fences, stats = [], {}
    for side, sign in (("left", 1.0), ("right", -1.0)):
        cols = band & (np.sign(offsets) == sign)
        if cols.any():
            gshare = grass[:, cols].mean(axis=1)
            seen = np.isfinite(img[:, cols]).mean(axis=1) >= 0.9
        else:
            gshare = np.zeros(len(s))
            seen = np.zeros(len(s), bool)
        is_grass = gshare >= 0.5
        runs = _runs(is_grass & seen, float(cfg["min_run_m"]), float(cfg["run_gap_m"]))
        lines = found[side]
        anyc = np.zeros(len(s), bool)
        for idx, _o in lines:
            anyc[idx] = True
        st = {"grass_m": 0.0, "candidate_m": 0.0, "confirmed_m": 0.0, "fenced_runs_m": 0.0,
              "fenced_m": 0.0, "no_imagery_m": float((is_grass & ~seen).sum()),
              "runs": len(runs), "runs_fenced": 0, "offsets": []}
        for a, b in runs:
            n = b - a
            d, acc = pick_line(lines, a, b, tol, cfg["_inner"], cfg["_outer"])
            c = np.isfinite(acc)
            st["grass_m"] += n
            st["candidate_m"] += float(anyc[a:b].sum())
            st["confirmed_m"] += float(c.sum())
            at_edge = min(edge_d[a], edge_d[b - 1]) < R
            need = float(cfg["min_confirmed_m"])
            if cfg.get("strong_share") is not None and c.mean() >= float(cfg["strong_share"]):
                need = min(need, float(cfg["strong_min_confirmed_m"]))
            if at_edge and cfg.get("edge_min_confirmed_m") is not None:
                need = min(need, float(cfg["edge_min_confirmed_m"]))
            fenced = bool(d is not None and c.sum() >= need
                          and c.mean() >= float(cfg["min_share"]))
            run = {"side": side, "a": int(a), "b": int(b), "len": int(n),
                   "candidate_m": float(anyc[a:b].sum()), "confirmed_m": float(c.sum()),
                   "share": float(c.mean()), "distance_m": d, "edge": bool(at_edge),
                   "fenced": fenced, "fence_m": 0.0}
            if fenced:
                st["runs_fenced"] += 1
                st["fenced_runs_m"] += n
                o = _smooth_offsets(acc, c, float(cfg["smooth_m"]), d, tol)
                o = np.maximum(o, cfg["_inner"])
                st["offsets"] += acc[c].tolist()
                P = pts[a:b] + nrm[a:b] * (sign * o)[:, None]
                keep = _keep(P, pts[a:b], nrm[a:b], sign, o, curv[a:b], ctx, cfg, line)
                for i0, i1 in _runs(keep, 2, 0):
                    g = LineString(P[i0:i1]).simplify(0.2)
                    if g.is_valid and g.length > 0:
                        fences.append((g, side, float(np.median(o[i0:i1]))))
                        run["fence_m"] += g.length
            if ctx.get("runs") is not None:
                run.update(road_len=round(line.length, 1), pts=pts[a:b], nrm=nrm[a:b], acc=acc,
                           lines=[(idx[(idx >= a) & (idx < b)] - a, o2[(idx >= a) & (idx < b)])
                                  for idx, o2 in lines])
                ctx["runs"].append(run)
        offs = np.asarray(st.pop("offsets"))
        st["offset_min_m"] = round(float(np.min(offs)), 1) if len(offs) else None
        st["offset_median_m"] = round(float(np.median(offs)), 1) if len(offs) else None
        st["offset_max_m"] = round(float(np.max(offs)), 1) if len(offs) else None
        stats[side] = st
    return fences, stats


def _keep(P, C, N, sign, o, curv, ctx, cfg, line=None):
    """Which fence points stand: not by a mapped fence along the road, off
    water, the shore, buildings, steep ground and tall canopy, and no nearer
    to any part of the road than its own distance (the inside of a tight
    bend or a sharp corner). Roads that cross the fence are opened by the
    placement (objects._Roads.crossings); a main road that ends on another
    is cut back by _junction_zones."""
    import shapely
    from shapely.geometry import Point
    area = ctx["area"]
    cl, inside = _sample_cls(ctx["cls"], area, P[:, 0], P[:, 1])
    keep = inside & ((cl & (_WATER | _SHORE | _SEA | _BUILT)) == 0)
    keep &= ~(sign * curv * o > 0.7)                     # inner side of a tight bend
    if line is not None and len(P):
        d = shapely.distance(line, shapely.points(P))
        keep &= d >= o - 1.5                             # comes onto another leg
    # steep ground: the slope over 4 m (gradient magnitude)
    dem = ctx.get("dem")
    if dem is not None:
        h = [_sample_dem(dem, area, P[:, 0] + dx, P[:, 1] + dy)
             for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2))]
        grade = np.hypot(h[1] - h[0], h[3] - h[2]) / 4.0
        keep &= grade <= math.tan(math.radians(float(cfg["max_slope_deg"])))
    can = ctx.get("canopy")
    if can is not None and len(P):
        keep &= can.height(P[:, 0], P[:, 1]) <= float(cfg["canopy_max_m"])
    mp = ctx.get("mapped")
    if mp is not None:
        tree, segs, brg = mp
        reach = float(cfg["mapped_reach_m"])
        t = np.column_stack([N[:, 1], -N[:, 0]])          # road direction
        rb = np.degrees(np.arctan2(t[:, 1], t[:, 0])) % 180.0
        for i in range(len(P)):
            if not keep[i]:
                continue
            pt = Point(P[i])
            for j in tree.query(pt.buffer(reach)):
                if segs[j].distance(pt) <= reach:
                    dd = abs(brg[j] - rb[i]) % 180.0
                    if min(dd, 180.0 - dd) <= 20.0:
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
    from .roadlayer import base_class, tag_for_highway
    by = {}
    for g, hw in roads or []:
        hw = (hw or "").strip()
        if base_class(hw) in classes and g is not None and not g.is_empty:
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


def _direction(line, pt):
    """Unit direction of `line` at its point nearest `pt`."""
    d = line.project(pt)
    a = line.interpolate(max(d - 5.0, 0.0))
    b = line.interpolate(min(d + 5.0, line.length))
    v = np.array([b.x - a.x, b.y - a.y])
    n = float(np.hypot(*v))
    return v / n if n else v


def _junction_zones(main, fences_by, cfg):
    """{line index: [zone polygons]}: where a main road ends on (or crosses)
    another, the band around the other road out to its fence line (its
    road-side fence lines near the junction, else the nearest a fence may
    stand) plus junction_gap_m. The through road of a T keeps its fences
    (the placement opens them where the side road crosses); a road that
    carries on from another in its own direction is not a junction."""
    from shapely.geometry import Point
    from shapely.ops import nearest_points
    zones = {}
    gap = float(cfg["junction_gap_m"])
    for ia, (A, _ha, half_a) in enumerate(main):
        for ib, (B, _hb, half_b) in enumerate(main):
            if ia == ib:
                continue
            meet = half_b + float(cfg["shoulder_m"]) + 3.0
            if A.distance(B) > meet:
                continue
            _pa, pb = nearest_points(A, B)
            ends_a = [Point(A.coords[0]), Point(A.coords[-1])]
            ends_b = [Point(B.coords[0]), Point(B.coords[-1])]
            a_ends_on_b = any(B.distance(e) <= meet for e in ends_a)
            b_ends_on_a = any(A.distance(e) <= half_a + float(cfg["shoulder_m"]) + 3.0
                              for e in ends_b)
            cosang = abs(float(np.dot(_direction(A, pb), _direction(B, pb))))
            if cosang > math.cos(math.radians(30.0)):
                continue                       # one road carrying on from the other
            if b_ends_on_a and not a_ends_on_b:
                continue                       # A is the through road
            clear = half_b + float(cfg["edge_clear_m"])
            for g, _side, off in fences_by.get(ib, []):
                if g.distance(pb) <= 60.0:
                    clear = max(clear, off)
            zones.setdefault(ia, []).append(B.buffer(clear + gap))
    return zones


def roadside_fence_lines(roads, area, cfg, *, grass, ndvi, dem=None, mapped=None,
                         waters=None, buildings=None, ocean=None, canopy=None, runs=None):
    """The road-side fence lines of a map.

    roads: [(geometry, highway)] (the bundle's final road lines); grass: bool
    array of grass biomes on the map grid; ndvi: an NdviTiles; mapped: the
    mapped fence geometries; waters: one geometry; buildings: footprints;
    ocean: bool array; canopy: a Canopy or None; runs: a list that gets one
    dict per grassland run (checks). Returns (GeoDataFrame-ready rows
    [(LineString, props)], report)."""
    import shapely
    from .roadlayer import base_class, tag_for_highway
    classes = set(cfg["roads"])
    main = main_road_lines(roads, classes)
    every = []
    main_idx = []
    for g, hw in roads or []:
        if g is None or g.is_empty:
            continue
        for p in (g.geoms if hasattr(g, "geoms") else [g]):
            if p.geom_type == "LineString" and p.length > 0:
                if base_class(hw) in classes:
                    main_idx.append(len(every))
                every.append((p, float(tag_for_highway(hw or "")["width"]) / 2.0))
    cls = class_raster(area, grass=grass, roads=every, main=main_idx, cfg=cfg, waters=waters,
                       buildings=buildings, ocean=ocean)
    ctx = {"area": area, "cls": cls, "ndvi": ndvi, "dem": dem, "mapped": _mapped_index(mapped),
           "canopy": canopy, "runs": runs}
    per_road, fences_by = [], {}
    for li, (line, hw, half) in enumerate(main):
        n0 = len(runs) if runs is not None else 0
        fences, stats = analyse_line(line, half, ctx, cfg)
        if runs is not None:
            for r in runs[n0:]:
                r["line"], r["road"] = li, hw
        fences_by[li] = fences
        per_road.append({"road": hw, "length_m": round(line.length, 1), **{
            side: stats[side] for side in ("left", "right")}})
    zones = _junction_zones(main, fences_by, cfg)
    rows = []
    short = 0
    min_len = float(cfg["min_piece_m"])
    for li, fences in fences_by.items():
        z = shapely.unary_union(zones[li]) if zones.get(li) else None
        st = per_road[li]
        for side in ("left", "right"):
            st[side]["fenced_m"] = 0.0
        for g, side, off in fences:
            parts = [g]
            if z is not None and g.intersects(z):
                cut = g.difference(z)
                parts = [p for p in (cut.geoms if hasattr(cut, "geoms") else [cut])
                         if p.geom_type == "LineString" and not p.is_empty]
            for p in parts:
                if p.length < min_len:
                    short += 1
                    continue
                rows.append((p, {"kind": KIND, "road": main[li][1], "side": side,
                                 "offset_m": round(off, 1)}))
                st[side]["fenced_m"] += p.length
    for r in per_road:
        for side in ("left", "right"):
            for key in ("grass_m", "candidate_m", "confirmed_m", "fenced_runs_m", "fenced_m",
                        "no_imagery_m"):
                r[side][key] = round(r[side][key], 1)
    rep = {"roads": len(main), "main_road_m": round(sum(l.length for l, _h, _w in main), 1),
           "lines": len(rows), "length_m": round(sum(g.length for g, _p in rows), 1),
           "short_left_out": short, "per_road": per_road}
    for key in ("grass_m", "confirmed_m", "fenced_runs_m", "fenced_m", "no_imagery_m"):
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
                           reader=None, dem_path=None, waters=None, debug=False) -> dict | None:
    """The build's road-side fence step: after the sources, features and road
    lines are written (objects/, roads.layer), before the models are picked.
    Writes objects/roadside_fences.geojson, or removes it when the profile
    has the option off, imagery is off, none could be read or the waters
    could not be loaded. Returns the report (None when the option is off).

    reader: reader(tile_area) -> NDVI array or None (tests); default the
    profile's NAIP (naip_reader). waters: the waterways and water areas
    (one geometry; empty when there are none), False when they could not be
    loaded, a function giving one of those (called only when the step runs:
    features.load_waters for a build without the features export), or None
    to read the features export this build wrote into objects/
    (rivers.geojson, water.geojson)."""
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
    if callable(waters):
        waters = waters()
    if waters is None:
        waters = _waters(odir, area)
        if waters is None:
            import shapely
            waters = shapely.GeometryCollection()
    if waters is False:
        write_lines([], area, odir)
        print("  objects: the waterways could not be loaded (OSM); no road-side fences "
              "placed (they must stop at every stream)")
        return {"lines": 0, "note": "no waterways"}
    roads = bundle_roads(bundle, area)
    codes = [b.code for b in profile.biomes if getattr(b, "kind", None) == "grass"]
    grass = np.isin(np.asarray(biome_id), codes) if codes else np.zeros(area.shape, bool)
    src = read_sources(odir, area)
    mapped = list(src["fence"].geometry) if src.get("fence") is not None else []
    blds = list(src["buildings"].geometry) if src.get("buildings") is not None else []
    from .enfusion import canopy_path
    cpath = canopy_path(profile)
    canopy = None
    if cpath:
        try:
            canopy = Canopy(cpath, area.crs)
        except Exception as e:
            print(f"  objects: lidar canopy {cpath} could not be read ({type(e).__name__}); "
                  "road-side fences are not kept out from under trees")
    tiles = NdviTiles(area, reader)
    try:
        rows, rep = roadside_fence_lines(roads, area, cfg, grass=grass, ndvi=tiles, dem=dem,
                                         mapped=mapped, waters=waters, buildings=blds,
                                         ocean=ocean, canopy=canopy)
    finally:
        if canopy is not None:
            canopy.close()
    rep["ndvi_tiles"] = tiles.tiles_read
    rep["ndvi_tiles_failed"] = tiles.tiles_failed
    rep["ndvi_tiles_partial"] = tiles.tiles_partial
    rep["canopy"] = bool(canopy is not None)
    if not tiles.read_any and rep["roads"]:
        rows = []
        rep["lines"], rep["length_m"] = 0, 0.0
        rep["note"] = "no imagery could be read"
        print("  objects: no NAIP imagery could be read along the main roads; "
              "no road-side fences placed")
    elif tiles.tiles_failed or tiles.tiles_partial:
        rep["note"] = "some imagery could not be read"
        print(f"  objects: road-side fences: NAIP read on {tiles.tiles_read} tiles "
              f"({tiles.tiles_partial} with holes), failed on {tiles.tiles_failed}: no fence "
              "where there is no imagery; build again to fill them in")
    write_lines(rows, area, odir)
    if rows or debug:
        print(f"  objects: road-side fences: {rep['lines']} lines, {rep['length_m']:.0f} m "
              f"along {rep['fenced_runs_m']:.0f} m of confirmed grassland "
              f"({rep['grass_m']:.0f} m of grassland beside {rep['main_road_m']:.0f} m "
              f"of main road, both sides)")
    return rep
