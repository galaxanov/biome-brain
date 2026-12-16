"""Overhead power lines OpenStreetMap does not map, found in the lidar canopy.

The canopy raster (sources.canopy.path) holds every wire the laser hit: a
string of single cells 7-25 m above the ground with open ground on both sides,
a few metres apart and nearly straight for hundreds of metres. Trees and posts
do not line up like that: with the cells of the two Big Sur coast rasters moved
about at random (25 m), no string passes the limits below.

A string of at least MIN_LEN_M is a power line (kind `lidar_line` of the
`powerline` source); its poles are laid like those of a mapped line
(objects.power_instances). Two strings that point at each other across a gap
(the wires run through trees) are one line. Where the wires lie underground,
hang among trees or were not hit, nothing is found and nothing is placed.

Switch: profile `output.objects.lidar_power_lines: false`. Reads no network.
"""
from __future__ import annotations

import math

import numpy as np

KIND = "lidar_line"
SETTING = "lidar_power_lines"
MIN_H_M, MAX_H_M = 7.0, 25.0     # a wire's height above the ground
TALL_M = 3.0                     # what counts as standing beside it
BOX = 9                          # cells (of about 1 m) looked at around a wire cell
MAX_TALL = 14                    # ... of which at most this many are tall
THIN_M = 8.0                     # one point per this much of a wire
REACH_M = 50.0                   # the next point of a string lies within this
TURN_DEG = 15.0                  # ... and about this close to straight ahead
MEAN_GAP_M = 26.0                # points of a string lie at most this far apart (mean)
MIN_LEN_M = 150.0
WEAK_LEN_M = 80.0                # a shorter, thinner string counts only as the
WEAK_GAP_M = 35.0                # ... continuation of a sure one
JOIN_GAP_M = 160.0               # strings this far apart that point at each other
JOIN_TURN_DEG = 20.0
CORNER_GAP_M = 70.0              # ... or this far, with a corner between them
CORNER_TURN_DEG = 45.0
MARGIN_M = 400.0                 # read around the map, so a window finds what the map finds
MAPPED_M = 20.0                  # a mapped line this near is the same line
POLE_SNAP_M = 8.0                # a mapped pole this near stands on the line
POLE_PAST_M = 30.0               # ... or up to this far past its end
ROWS = 2048                      # raster rows read at a time


def enabled(profile) -> bool:
    """False when the profile switches the rule off. ValueError for a value
    that is not true or false."""
    out = (getattr(profile, "output", None) or {}).get("objects")
    v = out.get(SETTING, True) if isinstance(out, dict) else True
    if not isinstance(v, bool):
        raise ValueError(f"output.objects.{SETTING} must be true or false, not {v!r}")
    return v


def wire_cells(chm_path: str, bounds):
    """[[easting, northing, height m], ...] of the cells in `bounds` that look
    like a wire: as tall as one, the tallest around, nearly alone."""
    import rasterio
    from rasterio.windows import Window, from_bounds
    from scipy import ndimage
    found = []
    with rasterio.open(chm_path) as ds:
        w = from_bounds(*bounds, transform=ds.transform)
        r0, r1 = max(0, math.floor(w.row_off)), min(ds.height, math.ceil(w.row_off + w.height))
        c0, c1 = max(0, math.floor(w.col_off)), min(ds.width, math.ceil(w.col_off + w.width))
        if r1 <= r0 or c1 <= c0:
            return np.zeros((0, 3))
        for top in range(r0, r1, ROWS):
            a0, a1 = max(r0, top - BOX), min(r1, top + ROWS + BOX)
            a = ds.read(1, window=Window(c0, a0, c1 - c0, a1 - a0))
            if ds.nodata is not None:
                a[a == ds.nodata] = 0
            n = np.rint(ndimage.uniform_filter((a >= 2 * TALL_M).astype("float32"), BOX)
                        * BOX * BOX)
            r, c = np.nonzero((a >= 2 * MIN_H_M) & (a <= 2 * MAX_H_M) & (n <= MAX_TALL)
                              & (a == ndimage.maximum_filter(a, 5)))
            own = (r + a0 >= top) & (r + a0 < top + ROWS)
            r, c = r[own], c[own]
            x, y = ds.transform * (c + c0 + 0.5, r + a0 + 0.5)
            found.append(np.c_[x, y, a[r, c] / 2.0])
    return np.concatenate(found) if found else np.zeros((0, 3))


def _thinned(pts, radius):
    from scipy.spatial import cKDTree
    if not len(pts):
        return pts
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0], -pts[:, 2]))]
    tree = cKDTree(pts[:, :2])
    gone, keep = np.zeros(len(pts), bool), []
    for i in range(len(pts)):
        if not gone[i]:
            keep.append(i)
            gone[tree.query_ball_point(pts[i, :2], radius)] = True
    return pts[keep]


def strings(pts, min_len=MIN_LEN_M, mean_gap=MEAN_GAP_M, taken=()) -> list:
    """The strings of wire points in `pts` (wire_cells): index lists. `taken`:
    strings found before, whose points are not used again."""
    from scipy.spatial import cKDTree
    if len(pts) < 2:
        return []
    xy = pts[:, :2]
    near = cKDTree(xy).query_ball_point(xy, REACH_M)
    tan = math.tan(math.radians(TURN_DEG)) * 0.6

    def grow(path):
        while True:
            e, k = xy[path[-1]], len(path) - 1
            while k > 0 and math.dist(e, xy[path[k]]) < 35.0:
                k -= 1                           # the heading of the last 35 m
            h = e - xy[path[k]]
            h = h / math.hypot(*h)
            best = None
            for j in near[path[-1]]:
                v = xy[j] - e
                ahead = float(v @ h)
                if ahead < 3.0:
                    continue
                aside = abs(float(v[0] * h[1] - v[1] * h[0]))
                if aside <= 1.0 + ahead * tan and (best is None or ahead + 4 * aside < best[0]):
                    best = (ahead + 4 * aside, j)
            if best is None or best[1] in path:
                return path
            path.append(best[1])

    cands = []
    for i in range(len(xy)):
        for j in near[i]:
            if xy[j, 0] > xy[i, 0] and math.dist(xy[i], xy[j]) >= 12.0:
                q = grow(grow([i, j])[::-1])
                s = float(np.hypot(*np.diff(xy[q], axis=0).T).sum())
                if s >= min_len and s / (len(q) - 1) <= mean_gap:
                    cands.append((s, q))
    cands.sort(key=lambda c: -c[0])
    used, out = np.zeros(len(xy), bool), []
    for q in taken:
        used[q] = True
    for _s, q in cands:
        if used[q].mean() < 0.3:
            used[q] = True
            out.append(q)
    return out


def _heading(line, end):
    """Unit vector out of the line at its start (end 0) or its end (end 1)."""
    p = line.interpolate(0.0 if end == 0 else line.length)
    q = line.interpolate(min(60.0, line.length) if end == 0 else max(0.0, line.length - 60.0))
    d = np.array([p.x - q.x, p.y - q.y])
    return np.array([p.x, p.y]), d / math.hypot(*d)


def joined(lines, weak=()) -> list:
    """`lines` with those that point at each other across a gap made one, and
    with those of `weak` that continue one of them."""
    from shapely.geometry import LineString
    lines, sure = list(lines) + list(weak), [True] * len(lines) + [False] * len(weak)
    while True:
        best = None
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                if not (sure[i] or sure[j]):
                    continue
                for a in (0, 1):
                    for b in (0, 1):
                        p, u = _heading(lines[i], a)
                        q, v = _heading(lines[j], b)
                        gap = math.dist(p, q)
                        if gap > JOIN_GAP_M:
                            continue
                        # a short gap may hold a corner, at a pole
                        cos = math.cos(math.radians(CORNER_TURN_DEG if gap <= CORNER_GAP_M
                                                    else JOIN_TURN_DEG))
                        g = (q - p) / gap if gap > 0 else u
                        if float(u @ -v) >= cos and (gap <= THIN_M + 2.0 or (
                                float(g @ u) >= cos and float(g @ -v) >= cos)) \
                                and (best is None or gap < best[0]):
                            best = (gap, i, j, a, b)
        if best is None:
            return [ln for ln, ok in zip(lines, sure) if ok]
        _g, i, j, a, b = best
        first = list(lines[i].coords)[::1 if a == 1 else -1]
        then = list(lines[j].coords)[::1 if b == 0 else -1]
        p, u = _heading(lines[i], a)
        if float((np.array(then[0]) - p) @ u) <= 0 and len(then) > 1:
            then = then[1:]                      # the strings overlap: no step back
        rest = [k for k in range(len(lines)) if k not in (i, j)]
        lines = [lines[k] for k in rest] + [LineString(first + then)]
        sure = [sure[k] for k in rest] + [True]


def lidar_power_lines(chm_path: str, area) -> list:
    """The overhead lines the lidar shows in and around the map, as
    LineStrings in the CRS of the area. None in a raster of another CRS or
    of cells that are not about 1 m."""
    import rasterio
    with rasterio.open(chm_path) as ds:
        if ds.crs is None or ds.crs != rasterio.crs.CRS.from_user_input(area.crs):
            print("  power lines: the lidar canopy is in another CRS; none looked for in it")
            return []
        if not 0.8 <= abs(ds.transform.a) <= 1.25:
            return []
    x0, y0, x1, y1 = area.bounds
    pts = _thinned(wire_cells(chm_path, (x0 - MARGIN_M, y0 - MARGIN_M,
                                         x1 + MARGIN_M, y1 + MARGIN_M)), THIN_M)
    return _lines_in(pts)


def _lines_in(pts) -> list:
    from shapely.geometry import LineString
    sure = strings(pts)
    if not sure:
        return []
    weak = strings(pts, WEAK_LEN_M, WEAK_GAP_M, taken=sure)
    sure, weak = ([LineString(pts[q, :2]).simplify(4.0) for q in qs] for qs in (sure, weak))
    return joined(sure, weak)


def add_lidar_lines(src: dict, area, profile) -> int:
    """Add the lines the lidar shows to src["powerline"] (gather_objects),
    less what is mapped already; a mapped pole beside one becomes a point of
    it. Lines of an earlier export in src are found anew. Returns how many
    metres were added inside the map. Sources no one answered (None) stay."""
    import geopandas as gpd
    from shapely import STRtree
    from shapely.geometry import box
    from shapely.ops import unary_union
    from .enfusion import canopy_path
    mapped = src.get("powerline")
    if mapped is None:
        return 0
    if "kind" in mapped.columns and len(mapped):
        mapped = mapped[mapped["kind"] != KIND]
        src["powerline"] = mapped
    path = canopy_path(profile) if profile is not None and enabled(profile) else None
    if path is None:
        return 0
    inside = box(*area.bounds)
    lines = [ln for ln in lidar_power_lines(path, area) if ln.intersects(inside)]
    known = [g for g in mapped.geometry if g is not None and not g.is_empty]
    if known:
        near = unary_union(known).buffer(MAPPED_M)
        cut = []
        for ln in lines:
            rest = ln.difference(near)
            cut += [g for g in getattr(rest, "geoms", [rest])
                    if not g.is_empty and (g.length >= MIN_LEN_M or g.length == ln.length)]
        lines = cut
    poles = src.get("powertower")
    nodes = [] if poles is None else [g for g in poles.geometry
                                      if g is not None and g.geom_type == "Point"]
    if nodes and lines:
        tree = STRtree(nodes)
        lines = [_through(ln, [(nodes[i].x, nodes[i].y) for i in
                               tree.query(ln, predicate="dwithin", distance=POLE_PAST_M)])
                 for ln in lines]
    if not lines:
        return 0
    both = list(mapped.geometry) + lines
    kinds = (list(mapped["kind"]) if "kind" in mapped.columns else ["line"] * len(mapped))
    src["powerline"] = gpd.GeoDataFrame({"kind": kinds + [KIND] * len(lines)},
                                        geometry=both, crs=mapped.crs or area.crs)
    metres = round(sum(ln.intersection(inside).length for ln in lines))
    print(f"  power lines: {len(lines)} not mapped, found in the lidar ({metres} m)")
    return metres


def _through(line, poles):
    """`line` through the mapped `poles` that stand on it or just past its ends."""
    from shapely.geometry import LineString, Point
    at = []
    for xy in poles:
        d = line.project(Point(xy))
        off = math.dist(xy, line.interpolate(d).coords[0])
        if off <= POLE_SNAP_M:
            at.append((d, xy))
            continue
        for end, d0 in ((0, 0.0), (1, line.length)):
            p, u = _heading(line, end)
            v = np.array(xy) - p
            if float(v @ u) > 0 and abs(float(v[0] * u[1] - v[1] * u[0])) <= POLE_SNAP_M:
                at.append((d0 + (float(v @ u) if end else -float(v @ u)), xy))
    if not at:
        return line
    own = [(d, xy[:2]) for d, xy in zip(_along(line), line.coords)
           if all(abs(d - a[0]) > POLE_SNAP_M for a in at)]
    pts = [xy for _d, xy in sorted(own + at)]
    return LineString(pts) if len(pts) > 1 else line


def _along(line):
    """Distances along `line` of its own points."""
    d, out, pts = 0.0, [0.0], list(line.coords)
    for a, b in zip(pts, pts[1:]):
        d += math.dist(a[:2], b[:2])
        out.append(d)
    return out
