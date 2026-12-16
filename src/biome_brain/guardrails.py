"""Guard rails along main roads where the ground drops away beside them.

OpenStreetMap rarely maps guard rails (Point Sur's 27 km of Highway 1 has
none), so they are worked out from the terrain: along every motorway, trunk,
primary and secondary road of roads.layer, each side is tested every 2 m, and
where the ground falls away from the paved edge and goes on falling, that side
gets a rail: over 2 m under the road within 6 m of the edge, over 7.5 m within
11 m and over 17 m within 26 m (DROP_M, FALL_M). A road bank that ends on a
terrace, a beach or a pasture, and a wide pullout with its own edge, get none.
The numbers were set on 25 places of Highway 1 looked at in Street View (five
with a barrier): 22 agree with the road; at two more the rail is there but
starts 18 and 29 m late, and one steep place has no rail in truth. Runs under 24 m are dropped, short gaps are
closed, and a rail stops where another road or track joins, on a bridge, and
where the road spline hangs in the air or is steeper than a real road (a
bridge nobody built). A mapped `barrier=guard_rail` is laid as mapped and
replaces the worked-out rail beside it.

A profile's `output.objects.guardrail_model: wood` takes our own rail on wooden
posts (woodrail.py): its front faces the road and its ends go into the ground.

The rails are stock crash barrier pieces laid end to end (objects.walk_pieces),
written to objects/guardrails.csv in the object CSV format. The mapping's
`guardrail` entry names the pieces, the drop (`drop_m`) and the most pieces
per map (`max`; 0 = no rails).
"""
from __future__ import annotations

import os
import re

import numpy as np

from .area import TerrainArea
from .roadlayer import tag_for_highway

RAIL_CLASSES = frozenset({"motorway", "motorway_link", "trunk", "trunk_link",
                          "primary", "primary_link", "secondary", "secondary_link"})
# Half the paved width of the road generator a road names, from the game's
# prefabs (RoadWidth), or half the RoadWidth its roads.layer line sets
# (`width:`): the rail stands RAIL_OFFSET_M past it. Others: half the class
# width of roadlayer.OSM_ROAD_TAGS. The drop is looked for past the class's
# own generator (tag_for_highway), not the drawn width: a road drawn wider
# (Highway 1, RoadWidth 10) keeps the rails it had.
PAVED_HALF_M = {"RG_Road_Asphalt_E_01": 6.0, "RG_Road_Asphalt_E_02": 4.0,
                "RG_Road_Asphalt_E_03": 4.0}
RAIL_OFFSET_M = 0.75          # the rail stands this far outside the paved edge
DROP_M = 2.0                  # the ground this far under the road ...
DROP_REACH_M = (2.0, 4.0, 6.0)   # ... this far past the paved edge
# ... and it has to go on falling: (within this far past the edge, this far
# under the road). A bank down to a terrace is no drop.
FALL_M = ((11.0, 7.5), (26.0, 17.0))
# A rail starts before the worst place and ends after it: from a stretch that
# passes all of that for CORE_M it runs on, RUN_ON_M at most each way, where
# the ground still falls RUN_ON_SHARE as far.
CORE_M = 6.0
RUN_ON_M = 20.0
RUN_ON_SHARE = 0.6
STEP_M = 2.0
JOIN_GAP_M = 12.0             # shorter gaps in a rail are closed
MIN_RUN_M = 24.0              # shorter rails are dropped
SIDE_ROAD_MARGIN_M = 1.5      # a joining road keeps its width plus this open
MAX_GRADE = 0.12              # a steeper "road" is a dip at a bridge nobody built
SPAN_M = 3.0                  # the road this far over the bare ground: a span
MAPPED_NEAR_M = 6.0           # a worked-out rail this close to a mapped one goes
RAIL_MAX = 3000
RAIL_SAG_M = 0.3              # a piece may cut this far across a bend
DROP_STEP_M = 0.5             # over RAIL_MAX: ask for a deeper drop, in these steps
DROP_LIMIT_M = 12.0
CSV_NAME = "guardrails.csv"


def _splines(layer_path: str):
    """(header line, [[x, y, z], ...] in local metres) of each spline of a
    roads.layer; nothing when the file is missing."""
    if not os.path.exists(layer_path):
        return
    with open(layer_path) as f:
        text = f.read()
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text):
        o = re.search(r"coords ([-\d. ]+)", block)
        if not o:
            continue
        ox, oy, oz = (float(v) for v in o.group(1).split())
        pts = [(ox + float(a), oy + float(b), oz + float(c)) for a, b, c in
               (ln.split()[1:4] for ln in block.splitlines() if ln.strip().startswith("Position "))]
        if len(pts) >= 2:
            yield block.split("\n", 1)[0], np.asarray(pts, float)


def _bridge_roads(objects_dir: str) -> set[int]:
    """The road numbers roads_reference.csv marks as bridges."""
    out = set()
    try:
        with open(os.path.join(objects_dir, "roads_reference.csv")) as f:
            head = f.readline().strip().split(",")
            if "bridge" not in head:
                return out
            col = head.index("bridge")
            for line in f:
                v = line.strip().split(",")
                if len(v) > col and v[col] == "1":
                    out.add(int(v[0]))
    except (OSError, ValueError):
        pass
    return out


def _ground(dem: np.ndarray, area: TerrainArea, x, z):
    """DEM height at local metres (arrays); NaN off the grid."""
    left, bottom, _r, _t = area.bounds
    t = area.transform
    col = np.floor((np.asarray(x) + left - t.c) / t.a).astype(int)
    row = np.floor((np.asarray(z) + bottom - t.f) / t.e).astype(int)
    ok = (row >= 0) & (row < dem.shape[0]) & (col >= 0) & (col < dem.shape[1])
    out = np.full(col.shape, np.nan)
    out[ok] = dem[row[ok], col[ok]]
    return out


def _close_gaps(need: np.ndarray) -> np.ndarray:
    """`need` with gaps shorter than JOIN_GAP_M filled."""
    need = need.copy()
    idx = np.flatnonzero(need)
    for a, b in zip(idx, idx[1:]):
        if 1 < b - a and (b - a) * STEP_M < JOIN_GAP_M:
            need[a:b] = True
    return need


def _run_on(core: np.ndarray, easy: np.ndarray) -> np.ndarray:
    """The stations of `core` in stretches of CORE_M or more, each grown up to
    RUN_ON_M both ways through stations that are `easy`."""
    out = np.zeros(len(core), bool)
    idx = np.flatnonzero(core)
    if len(idx) == 0:
        return out
    for g in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
        if (len(g) - 1) * STEP_M < CORE_M:
            continue
        a, b = g[0], g[-1]
        for _ in range(int(RUN_ON_M / STEP_M)):
            if a > 0 and easy[a - 1]:
                a -= 1
            if b < len(core) - 1 and easy[b + 1]:
                b += 1
        out[a:b + 1] = True
    return out


def derive_runs(layer_path: str, dem: np.ndarray, area: TerrainArea, *,
                drop_m: float = DROP_M, bridges=(), mapped=None,
                fall=FALL_M, facing: bool = False) -> list:
    """The rails the terrain asks for: a list of runs, each an array of
    [x, z, road height] in local metres, STEP_M apart (see the module text).

    fall: what must lie beyond the first drop, (distance past the paved edge,
    metres under the road) pairs; () asks for the first drop only. bridges:
    road numbers (the N of `Road_N`) to leave bare. mapped: a geometry
    in local metres; no run is made within MAPPED_NEAR_M of it. facing: every
    run goes with the road on its left (a rail with a front, woodrail.py)."""
    import shapely
    from shapely.geometry import LineString

    splines = list(_splines(layer_path))
    heads, lines = [], []
    for head, p in splines:
        m = re.search(r"// (\S+) \| prefab", head)
        hw = m.group(1) if m else ""
        n = re.match(r"SplineShapeEntity Road_(\d+)", head)
        heads.append((hw, tag_for_highway(hw), int(n.group(1)) if n else -1))
        lines.append(LineString(p[:, [0, 2]]))
    tree = shapely.STRtree(lines) if lines else None
    runs = []
    for i, (head, p) in enumerate(splines):
        hw, tag, number = heads[i]
        if hw not in RAIL_CLASSES or number in bridges:
            continue
        # The drop is looked for past the class's own stock generator (the
        # decision does not change with how wide the asphalt is drawn); the
        # rail stands just off the asphalt the line draws: the generator it
        # names (a striped road may take another one, roadlayer.ROAD_STRIPES)
        # at its RoadWidth when the line gives one.
        pm = re.search(r"\| prefab: (\S+)", head)
        wm = re.search(r"\| width: ([\d.]+)", head)
        look = PAVED_HALF_M.get(tag["prefab"], float(tag["width"]) / 2)
        half = (float(wm.group(1)) / 2 if wm else
                PAVED_HALF_M.get(pm.group(1) if pm else tag["prefab"], float(tag["width"]) / 2))
        s = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(p[:, 0]), np.diff(p[:, 2])))])
        if s[-1] < MIN_RUN_M:
            continue
        st = np.arange(0.0, s[-1] + 1e-6, STEP_M)
        x, yc, z = (np.interp(st, s, p[:, k]) for k in range(3))
        tx, tz = np.gradient(x, st), np.gradient(z, st)
        norm = np.maximum(np.hypot(tx, tz), 1e-9)
        tx, tz = tx / norm, tz / norm
        # not where the spline is no road on the ground
        blocked = (np.abs(np.gradient(yc, st)) > MAX_GRADE) | (yc - _ground(dem, area, x, z) > SPAN_M)
        # the roads and tracks that join this one stay open (the next piece of
        # the same road, end to end, is not a junction)
        ends = (p[0, [0, 2]], p[-1, [0, 2]])
        cutters = []
        for j in tree.query(lines[i].buffer(half + 12.0)):
            if j == i:
                continue
            q = splines[j][1]
            if heads[j][0] == hw and any(np.hypot(*(a - b)) < 1.5 for a in ends
                                         for b in (q[0, [0, 2]], q[-1, [0, 2]])):
                continue
            cutters.append(lines[j].buffer(float(heads[j][1]["width"]) / 2 + SIDE_ROAD_MARGIN_M))
        cut = shapely.unary_union(cutters) if cutters else None
        for side in (1.0, -1.0):
            nx, nz = side * tz, -side * tx
            def low(reach):
                return np.fmin.reduce([_ground(dem, area, x + nx * (look + r), z + nz * (look + r))
                                       for r in reach])
            need = (yc - low(DROP_REACH_M)) > drop_m
            if fall:
                deep = [(yc - low(np.arange(DROP_REACH_M[0], far + 1e-6, 2.0)), under)
                        for far, under in fall]
                easy = (yc - low(DROP_REACH_M)) > drop_m * RUN_ON_SHARE
                for under_road, under in deep:
                    need &= under_road > under
                    easy &= under_road > under * RUN_ON_SHARE
                need = _run_on(_close_gaps(need), easy)
            need = _close_gaps(need)
            rx, rz = x + nx * (half + RAIL_OFFSET_M), z + nz * (half + RAIL_OFFSET_M)
            need &= ~blocked
            if cut is not None:
                need &= ~shapely.contains_xy(cut, rx, rz)
            if mapped is not None and not mapped.is_empty:
                need &= shapely.distance(mapped, shapely.points(rx, rz)) > MAPPED_NEAR_M
            idx = np.flatnonzero(need)
            if len(idx) == 0:
                continue
            for g in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
                if st[g[-1]] - st[g[0]] >= MIN_RUN_M:
                    g = g[::-1] if facing and side < 0 else g
                    runs.append(np.column_stack([rx[g], rz[g], yc[g]]))
    return runs


def _mapped_rails(objects_dir: str, area: TerrainArea):
    """The mapped guard rails the object export left in vectors.geojson, as one
    geometry in local metres clipped to the map, or None."""
    path = os.path.join(objects_dir, "vectors.geojson")
    if not os.path.exists(path):
        return None
    try:
        import geopandas as gpd
        import shapely
        import shapely.affinity
        from shapely.geometry import box
        g = gpd.read_file(path)
        if not len(g) or "obj_class" not in g.columns:
            return None
        g = g[g["obj_class"] == "guard_rail"]
        if not len(g):
            return None
        left, bottom, right, top = area.bounds
        geom = shapely.unary_union(list(g.to_crs(area.crs).geometry)).intersection(
            box(left, bottom, right, top))
        return shapely.affinity.translate(geom, -left, -bottom) if not geom.is_empty else None
    except Exception:
        return None


def _road_on_left(lines: list, layer_path: str) -> list:
    """Mapped rails ([(x, z), ...] each), turned so the nearest road is on the left."""
    import shapely
    from shapely.geometry import LineString
    roads = [LineString(p[:, [0, 2]]) for _h, p in _splines(layer_path)]
    if not roads:
        return lines
    tree, out = shapely.STRtree(roads), []
    for pts in lines:
        ln = LineString(pts)
        a, mid, b = (ln.interpolate(q, normalized=True) for q in (0.45, 0.5, 0.55))
        road = roads[tree.nearest(mid)]
        to = road.interpolate(road.project(mid))
        left = (b.x - a.x) * (to.y - mid.y) - (b.y - a.y) * (to.x - mid.x) > 0
        out.append(list(pts) if left else list(pts)[::-1])
    return out


def _lay(line, entry, lengths, reg, area, **kw):
    """(pieces, ends) of one rail. An entry with "start" and "end" has models for
    the rail's two ends, each end_m long, laid inside the line: [(easting,
    northing, bearing, model)]. A rail too short for them has none."""
    from shapely.geometry import LineString
    from shapely.ops import substring

    from .objects import _rise_ahead, walk_pieces
    models, end_m = (entry.get("start"), entry.get("end")), float(entry.get("end_m") or 0.0)
    whole = LineString(line)
    if not all(models) or end_m <= 0 or whole.length < 2 * (end_m + min(lengths)):
        return walk_pieces(line, lengths, **kw), []
    pieces = walk_pieces(list(substring(whole, end_m, whole.length - end_m).coords), lengths,
                         close_ends=False, **kw)
    if not pieces:
        return walk_pieces(line, lengths, **kw), []

    def ahead(e, n, brg, ln):
        flat, b = ln / np.hypot(1.0, _rise_ahead(reg, area, e, n, brg, ln)), np.radians(brg)
        return float(e + flat * np.sin(b)), float(n + flat * np.cos(b))

    def bearing(a, b):
        return float(np.degrees(np.arctan2(b[0] - a[0], b[1] - a[1])) % 360.0)
    first, last = pieces[0][:2], ahead(*pieces[-1])
    back, on = bearing(first, line[0]), bearing(last, line[-1])
    return pieces, [(*ahead(*first, back, end_m), (back + 180.0) % 360.0, models[0]),
                    (*last, on, models[1])]


def guardrail_rows(layer_path: str, dem: np.ndarray, area: TerrainArea, entry: dict, *,
                   bridges=(), mapped=None) -> tuple[list, dict]:
    """(CSV rows, report) for the rails of a roads.layer with the mapping's
    `guardrail` entry. Over the entry's `max` pieces the drop asked for is
    raised DROP_STEP_M at a time until they fit."""
    from .objects import _dem_height, _entry_pieces, _lines_of, _on_map, piece_rows
    left, bottom, _r, _t = area.bounds
    reg = {"dem": dem}
    lengths = [ln for _p, ln in _entry_pieces(entry, 3.0)]
    cap = entry.get("max", RAIL_MAX)
    cap = RAIL_MAX if cap is None else int(cap)
    rep = {"pieces": 0, "runs": 0, "length_m": 0.0, "mapped_m": 0.0,
           "drop_m": float(entry.get("drop_m", DROP_M) or DROP_M)}
    if not lengths or cap <= 0:
        return [], rep
    tol = entry.get("slope_tol_m")

    faces = bool(entry.get("faces_road"))
    fixed, fixed_ends = [], []    # mapped rails, laid as mapped
    if mapped is not None and not mapped.is_empty:
        lines = [list(ln.coords) for ln in _lines_of(mapped)]
        for pts in _road_on_left(lines, layer_path) if faces else lines:
            got, ends = _lay([(x + left, z + bottom) for x, z in pts], entry, lengths, reg, area,
                             tol=tol, height_at=lambda e, n: _dem_height(reg, area, e, n))
            fixed += got
            fixed_ends += ends
        rep["mapped_m"] += float(sum(ln.length for ln in _lines_of(mapped)))

    while True:
        runs = derive_runs(layer_path, dem, area, drop_m=rep["drop_m"], bridges=bridges,
                           mapped=mapped, facing=faces)
        pieces, all_ends = list(fixed), list(fixed_ends)
        for run in runs:
            got, ends = _lay([(x + left, z + bottom, y) for x, z, y in run], entry, lengths, reg, area,
                             tol=tol, max_sag=RAIL_SAG_M)
            pieces += got
            all_ends += ends
        if len(pieces) + len(all_ends) <= cap or rep["drop_m"] >= DROP_LIMIT_M:
            break
        rep["drop_m"] += DROP_STEP_M
    rows = piece_rows(pieces[:cap], entry, "guardrail", area, reg)
    yaw_off, scale = float(entry.get("yaw_offset", 0.0)), float(entry.get("scale", 1.0))
    rows += [{"prefab": model, "kind": "guardrail", "x": e - left, "z": n - bottom,
              "y": _dem_height(reg, area, e, n), "yaw": (brg + yaw_off) % 360.0, "scale": scale,
              "length_m": float(entry.get("end_m") or 0.0)}
             for e, n, brg, model in all_ends[:max(cap - len(rows), 0)] if _on_map(area, e, n)]
    rep.update(pieces=len(rows), runs=len(runs),
               length_m=round(float(sum((len(r) - 1) * STEP_M for r in runs)), 1))
    return rows, rep


def write_guardrails(layer_path: str, dem: np.ndarray, area: TerrainArea,
                     objects_dir: str, *, mapping: dict | None = None) -> dict:
    """Write objects/guardrails.csv for a roads.layer (see the module text) and
    return its report. A CSV from before is emptied when no rail is made. The
    mapping is objects_dir's prefab_mapping.json unless given; when rails are
    written and that file is missing it is written too, because the Workbench
    plugin imports no CSV without it."""
    from . import objects
    if mapping is None:
        mapping = objects.resolve_mapping(objects_dir)
    rows, rep = guardrail_rows(layer_path, dem, area, mapping.get("guardrail") or {},
                               bridges=_bridge_roads(objects_dir),
                               mapped=_mapped_rails(objects_dir, area))
    path = os.path.join(objects_dir, CSV_NAME)
    if not rows:
        # an empty file, not none: the build script copies the bundle over
        # the addon's copy without deleting, so a removed CSV would leave the
        # last build's rails to be placed again
        objects.write_object_csv([], path)
        return rep
    objects.write_object_csv(rows, path)
    if not os.path.exists(os.path.join(objects_dir, objects.MAPPING_FILE)):
        objects.write_mapping(mapping, os.path.join(objects_dir, objects.MAPPING_FILE))
    rep["file"] = CSV_NAME
    return rep
