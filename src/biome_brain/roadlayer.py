"""Roads + trails as an Enfusion World Editor layer (`roads.layer`).

Writes one spline-only ``SplineShapeEntity`` per road/trail, placed in local
metres (SW corner = local 0,0, +X east, +Z north — the same frame the object
CSVs use) and following the terrain: each vertex carries a Y sampled from the
DEM. The chosen Arma Reforger road prefab, and its fully-qualified
``{GUID}path.et`` form, are named in every entity's trailing ``//`` comment, so
in Workbench you attach a ``RoadGeneratorEntity`` per surface group (a few
clicks) rather than placing each road by hand. ``roads_reference.csv`` carries
the same per-road data.

Why spline-only, not auto-placed:
  Nesting a ``RoadGeneratorEntity`` child inside the spline in a ``.layer``
  file hangs the World Editor at 4% on world load. The current best public
  generator (tubalainen/arma_reforger_base_map_generator_ng, validated against
  Arma Reforger 1.9) is still spline-only for exactly this reason. Point
  prefabs (buildings) can auto-place via ``<Class> : "{GUID}path.et" {coords}``;
  the spline -> generator -> road hierarchy that roads require cannot.

Prefab names/GUIDs and the simplify/chunk logic are adapted from
tubalainen/arma_reforger_base_map_generator_ng (MIT) and GameRealisticMap
(Julien Etelain, MIT); see NOTICE.
"""

from __future__ import annotations

import math
import os

import numpy as np

from .area import TerrainArea

# Workbench chokes on very long splines, so cap vertices and chunk the rest.
MAX_SPLINE_POINTS = 200
# A vertex survives simplification if it moves the line > this far horizontally
# OR lifts/drops it > this far off the chord (so hilltops are not flattened).
H_TOL_M = 2.0
V_TOL_M = 1.0
# OSM draws a straight road with only its two end nodes, sometimes hundreds of
# metres apart. Heights are read every DENSIFY_M along the line before the
# simplification above, so a long straight road follows the dips between its
# nodes instead of bridging them (Workbench's road generator then builds the
# ground up to meet the spline: a raised bank over the road).
DENSIFY_M = 5.0
# OSM lines sit a few metres off the real road, so on a side-hill the 1 m DEM
# under them reads the slope above or below it: Point Sur's light-station road
# came out as a 4-6 m sawtooth (74% "grades"), which the road generator marks as
# invalid segments (red triangles) and cuts into the ground as humps. The height
# profile is de-spiked (running median), smoothed (running mean) and capped at a
# grade a road of its kind can hold before the spline is simplified.
PROFILE_MEDIAN_M = 10.0
PROFILE_MEAN_M = 20.0
MAX_GRADE_ROAD = 0.25
MAX_GRADE_TRAIL = 0.50          # paths, footways and steps (RG_Trail*)
# The editor fits a smooth curve through the spline points, so a short segment
# beside a long one (simplification keeps only the corners: 3 m next to 290 m)
# overshoots into a loop at the corner and the road mesh folds (invalid
# segments). Points from the dense line are put back so no segment is longer.
SPLINE_SEG_MAX_M = 12.0
# ... and none shorter: at Point Sur every road with a spline segment under 4 m
# had invalid segments, and every road without one had none.
SPLINE_SEG_MIN_M = 4.0
# OSM ways turn on a single node (a 90 degree hook at a junction); a road mesh
# a few metres wide cannot, its inner edge folds. Corners sharper than
# CORNER_MIN_DEG are rounded to an arc of CORNER_RADIUS_WIDTHS road widths
# (never under CORNER_RADIUS_MIN_M).
CORNER_MIN_DEG = 30.0
CORNER_RADIUS_WIDTHS = 2.5
CORNER_RADIUS_MIN_M = 6.0
CORNER_ARC_STEP_M = 4.5
# A foot trail shorter than this is a doorstep connector (Point Sur's light station:
# a 9 m footway hooking 135 degrees); its mesh cannot bend that tight and adds
# nothing to walk on, so it is left out.
MIN_TRAIL_M = 20.0
FOOT_TRAILS = {"footway", "path", "steps", "pedestrian", "bridleway"}

ROAD_PREFAB_BASE = "PrefabLibrary/DefaultLibrary/Generators/Roads"

# RG_* road/trail prefab -> its own .et resource GUID, from a stock Reforger
# 1.9 install (tubalainen, validated against the shipped prefabs). Only used to
# build the paste-ready `fq:` comment; a drifted GUID is visible, never silent.
PREFAB_GUIDS = {
    "RG_Road_Asphalt_E_01":            "02AF8C5A31EC3A53",
    "RG_Road_Asphalt_E_01_DashedLine": "5E336AEB0923963F",
    "RG_Road_Asphalt_E_01_Narrow":     "31086BE1AF790FC5",
    "RG_Road_Asphalt_E_02":            "6EFBB8BA8D28B57D",
    "RG_Road_Asphalt_E_03":            "8B67F44381CD2216",
    "RG_Road_Cobblestone_01":          "ABC15429070F8391",
    "RG_Road_Dirt_01":                 "2D9AEF10F5FEA98B",
    "RG_Road_Dirt_02":                 "41CEDBF0493A26A5",
    "RG_Road_Forest_01":               "6C770E9E60A49C05",
    "RG_TrailDirt_01":                 "47E7068FE332800D",
    "RG_TrailGravel_01":               "98DF2267CDD17758",
}
KNOWN_ROAD_PREFABS = frozenset(PREFAB_GUIDS)

PREFAB_SURFACE = {
    "RG_Road_Asphalt_E_01": "asphalt", "RG_Road_Asphalt_E_01_DashedLine": "asphalt",
    "RG_Road_Asphalt_E_01_Narrow": "asphalt", "RG_Road_Asphalt_E_02": "asphalt",
    "RG_Road_Asphalt_E_03": "asphalt", "RG_Road_Cobblestone_01": "cobblestone",
    "RG_Road_Dirt_01": "dirt", "RG_Road_Dirt_02": "dirt",
    "RG_Road_Forest_01": "gravel", "RG_TrailDirt_01": "dirt",
    "RG_TrailGravel_01": "gravel",
}

# OSM highway -> typical width (m), surface, and the closest Atlas 2 prefab.
OSM_ROAD_TAGS = {
    "motorway":       {"width": 14,  "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_03"},
    "motorway_link":  {"width": 8,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "trunk":          {"width": 10,  "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "trunk_link":     {"width": 7,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "primary":        {"width": 8,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_02"},
    "primary_link":   {"width": 6,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "secondary":      {"width": 7,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "secondary_link": {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "tertiary":       {"width": 6,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01"},
    "tertiary_link":  {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "residential":    {"width": 5,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_DashedLine"},
    "unclassified":   {"width": 4,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_DashedLine"},
    "living_street":  {"width": 4,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "service":        {"width": 3.5, "surface": "gravel",      "prefab": "RG_Road_Forest_01"},
    "cycleway":       {"width": 2,   "surface": "asphalt",     "prefab": "RG_Road_Asphalt_E_01_Narrow"},
    "track":          {"width": 3,   "surface": "gravel",      "prefab": "RG_TrailGravel_01"},
    "path":           {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "footway":        {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "pedestrian":     {"width": 2,   "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "bridleway":      {"width": 2,   "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
    "steps":          {"width": 1.5, "surface": "dirt",        "prefab": "RG_TrailDirt_01"},
}
# Default for an OSM-style highway value not in the table above.
_DEFAULT_TAG = {"width": 4, "surface": "asphalt", "prefab": "RG_Road_Asphalt_E_01_Narrow"}


def tag_for_highway(highway: str) -> dict:
    """Width, surface, and validated prefab for an OSM highway value. Geofabrik
    emits track_grade1..5 for unpaved tracks; fold them onto `track`."""
    key = (highway or "").strip()
    if key.startswith("track_grade") or key.startswith("track_"):
        key = "track"
    t = dict(OSM_ROAD_TAGS.get(key, _DEFAULT_TAG))
    t["prefab"] = validate_road_prefab(t["prefab"])
    return t


def validate_road_prefab(name: str) -> str:
    """Return `name` if it is a stock Atlas 2 road prefab, else a safe fallback.
    Prevents emitting a name that does not exist in a stock Reforger install (the
    road generator would silently drop at world load)."""
    if name in KNOWN_ROAD_PREFABS:
        return name
    return "RG_Road_Asphalt_E_01_Narrow"


def fully_qualified_road_prefab(prefab_name: str) -> str | None:
    """`{GUID}PrefabLibrary/.../<subdir>/<prefab>.et`, or None if uncatalogued.
    Asphalt -> Asphalt/, cobblestone -> Cobblestone/, everything else -> Dirt/."""
    guid = PREFAB_GUIDS.get(prefab_name)
    if guid is None:
        return None
    surface = PREFAB_SURFACE.get(prefab_name, "asphalt")
    subdir = {"asphalt": "Asphalt", "cobblestone": "Cobblestone"}.get(surface, "Dirt")
    return f"{{{guid}}}{ROAD_PREFAB_BASE}/{subdir}/{prefab_name}.et"


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #
def _sample_dem(dem: np.ndarray, area: TerrainArea, east: float, north: float) -> float:
    """Elevation at a CRS point via the area transform; 0.0 off-grid / nodata."""
    inv = ~area.transform
    col, row = inv * (east, north)
    eps = 1e-6                                # a point on the map edge (clipped roads end there)
    if -eps <= row <= area.rows + eps and -eps <= col <= area.cols + eps:
        r = min(max(int(row), 0), area.rows - 1)
        c = min(max(int(col), 0), area.cols - 1)
        v = float(dem[r, c])
        if math.isfinite(v) and v != area.nodata:
            return v
    return 0.0


def _smooth_profile(pts: list[dict], max_grade: float,
                    median_m: float = PROFILE_MEDIAN_M,
                    mean_m: float = PROFILE_MEAN_M) -> list[dict]:
    """Heights along a densified line, de-spiked, smoothed and grade-capped.
    Windows are measured along the line, so uneven vertex spacing is fine."""
    n = len(pts)
    if n < 3:
        return pts
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    y = np.array([p["y"] for p in pts], float)

    def window(i, half, at_least=1):
        lo = int(np.searchsorted(s, s[i] - half, "left"))
        hi = int(np.searchsorted(s, s[i] + half, "right"))
        while hi - lo < min(at_least, n):           # the line's ends: reach inward
            if lo > 0 and (hi >= n or i - lo <= hi - 1 - i):
                lo -= 1
            else:
                hi += 1
        return lo, hi

    med = np.empty(n)
    for i in range(n):
        lo, hi = window(i, median_m / 2, at_least=5)
        med[i] = np.median(y[lo:hi])
    mean = np.empty(n)
    for i in range(n):
        lo, hi = window(i, mean_m / 2)
        w = 1.0 - np.abs(s[lo:hi] - s[i]) / (mean_m / 2 + 1e-9)   # triangular
        mean[i] = float(np.sum(w * med[lo:hi]) / np.sum(w))
    # cap the grade: alternate forward and backward passes until both hold
    y = mean
    for _ in range(50):
        before = y.copy()
        for i in range(1, n):
            d = (s[i] - s[i - 1]) * max_grade
            y[i] = min(max(y[i], y[i - 1] - d), y[i - 1] + d)
        for i in range(n - 2, -1, -1):
            d = (s[i + 1] - s[i]) * max_grade
            y[i] = min(max(y[i], y[i + 1] - d), y[i + 1] + d)
        if np.allclose(before, y, atol=1e-3):
            break
    return [{**p, "y": float(v)} for p, v in zip(pts, y)]


def _simplify(pts: list[dict], max_pts: int = MAX_SPLINE_POINTS,
              h_tol: float = H_TOL_M, v_tol: float = V_TOL_M) -> list[dict]:
    """Ramer-Douglas-Peucker on horizontal AND vertical error, so a vertex that
    holds the road on a rise is kept even when the plan view barely moves.

    The tolerances are never loosened to fit `max_pts`: a long road keeps every
    vertex it needs and `_chunk` splits it into several splines. (Loosening the
    vertical tolerance let long roads bridge dips, and Workbench's road
    generator then raised the ground to meet them.)"""
    if len(pts) < 3:
        return pts

    def rdp(points, ht, vt):
        if len(points) <= 2:
            return list(points)
        for i in range(1, len(points) - 1):         # a rounded corner's arc stays whole
            if points[i].get("keep"):
                return rdp(points[:i + 1], ht, vt)[:-1] + rdp(points[i:], ht, vt)
        ax, ay, az = points[0]["x"], points[0]["y"], points[0]["z"]
        bx, by, bz = points[-1]["x"], points[-1]["y"], points[-1]["z"]
        dx, dz = bx - ax, bz - az
        seg = dx * dx + dz * dz
        worst, idx = 0.0, 0
        for i in range(1, len(points) - 1):
            p = points[i]
            if seg == 0:
                t = 0.0
                h = math.hypot(p["x"] - ax, p["z"] - az)
            else:
                t = max(0.0, min(1.0, ((p["x"] - ax) * dx + (p["z"] - az) * dz) / seg))
                h = math.hypot(p["x"] - (ax + t * dx), p["z"] - (az + t * dz))
            v = abs(p["y"] - (ay + t * (by - ay)))
            ratio = max(h / ht if ht > 0 else 0.0, v / vt if vt > 0 else 0.0)
            if ratio > worst:
                worst, idx = ratio, i
        if worst > 1.0:
            return rdp(points[:idx + 1], ht, vt)[:-1] + rdp(points[idx:], ht, vt)
        return [points[0], points[-1]]

    return rdp(pts, h_tol, v_tol)


def _round_corners(dense: list[dict], kept: list[dict], radius: float) -> list[dict]:
    """Replace each sharp corner of the simplified line (`kept`, dicts of `dense`)
    with an arc of `radius` through the dense line, heights read off the dense
    profile by distance along the line. Returns a new dense list."""
    pos = {id(p): i for i, p in enumerate(dense)}
    try:
        idx = [pos[id(p)] for p in kept]
    except KeyError:
        return dense
    if len(idx) < 3:
        return dense
    s = np.concatenate([[0.0], np.cumsum([math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                                          for p, q in zip(dense, dense[1:])])])
    ys = np.array([p["y"] for p in dense])
    cuts = []                                    # (s_from, s_to, arc points)
    for j in range(1, len(idx) - 1):
        a, c, b = (dense[idx[j - 1]], dense[idx[j]], dense[idx[j + 1]])
        u = np.array([c["x"] - a["x"], c["z"] - a["z"]]); lu = np.hypot(*u)
        v = np.array([b["x"] - c["x"], b["z"] - c["z"]]); lv = np.hypot(*v)
        if lu < 1e-6 or lv < 1e-6:
            continue
        u, v = u / lu, v / lv
        turn = math.acos(max(-1.0, min(1.0, float(u @ v))))
        if math.degrees(turn) < CORNER_MIN_DEG or turn > math.radians(170):
            continue
        # cut back along both legs, never past half a leg or the last cut
        d = min(radius * math.tan(turn / 2), 0.5 * lu, 0.5 * lv)
        sc = s[idx[j]]
        if cuts and sc - d < cuts[-1][1]:
            continue
        r = d / math.tan(turn / 2)
        cx, cz = c["x"], c["z"]
        p0 = np.array([cx, cz]) - u * d
        normal = np.array([-u[1], u[0]]) * (1 if (u[0] * v[1] - u[1] * v[0]) > 0 else -1)
        centre = p0 + normal * r
        a0 = math.atan2(*(p0 - centre)[::-1])
        sweep = turn * (1 if (u[0] * v[1] - u[1] * v[0]) > 0 else -1)
        n = max(2, math.floor(r * turn / CORNER_ARC_STEP_M))
        arc = []
        for k in range(n + 1):
            t = a0 + sweep * k / n
            px, pz = centre[0] + r * math.cos(t), centre[1] + r * math.sin(t)
            arc.append({**c, "x": float(px), "z": float(pz), "keep": True,
                        "y": float(np.interp(sc - d + 2 * d * k / n, s, ys))})
        cuts.append((sc - d, sc + d, arc))
    if not cuts:
        return dense
    out, k, done = [], 0, set()
    for i, p in enumerate(dense):
        while k < len(cuts) and s[i] > cuts[k][1]:
            k += 1
        if k < len(cuts) and s[i] >= cuts[k][0]:      # inside a cut: the arc instead
            if k not in done:
                out.extend(cuts[k][2])
                done.add(k)
            continue
        out.append(p)
    # two corners cut back to the same leg midpoint: one point there, not two
    return [p for i, p in enumerate(out)
            if i == 0 or math.hypot(p["x"] - out[i - 1]["x"], p["z"] - out[i - 1]["z"]) > 1e-3]


def _even_out(dense: list[dict], kept: list[dict], max_seg: float = SPLINE_SEG_MAX_M) -> list[dict]:
    """Put back dense points between simplified vertices so no spline segment is
    longer than `max_seg` (spread evenly along each stretch). `kept` must be
    the very dicts of `dense` that `_simplify` kept."""
    pos = {id(p): i for i, p in enumerate(dense)}
    try:
        idx = [pos[id(p)] for p in kept]
    except KeyError:
        return kept
    s = [0.0]
    for p, q in zip(dense, dense[1:]):
        s.append(s[-1] + math.hypot(q["x"] - p["x"], q["z"] - p["z"]))
    chosen = [idx[0]]
    for a, b in zip(idx, idx[1:]):
        cur = a
        while s[b] - s[cur] > max_seg + 1e-9:
            left = s[b] - s[cur]
            target = s[cur] + left / math.ceil(left / max_seg - 1e-9)
            reach = [m for m in range(cur + 1, b) if s[m] - s[cur] <= max_seg + 1e-9]
            if not reach:                       # a dense gap longer than max_seg
                break
            cur = min(reach, key=lambda m: abs(s[m] - target))
            chosen.append(cur)
        chosen.append(b)
    # no segment under SPLINE_SEG_MIN_M: drop the later point (the line's last
    # point stays; the one before it goes instead)
    keep = [chosen[0]]
    for i in chosen[1:]:
        if s[i] - s[keep[-1]] >= SPLINE_SEG_MIN_M:
            keep.append(i)
    if keep[-1] != chosen[-1]:
        if len(keep) > 1 and s[chosen[-1]] - s[keep[-1]] < SPLINE_SEG_MIN_M:
            keep.pop()
        keep.append(chosen[-1])
    return [dense[i] for i in keep]


def _chunk(pts: list[dict], max_pts: int = MAX_SPLINE_POINTS) -> list[list[dict]]:
    """Split an over-long line into splines that share their boundary vertex, so
    the parts meet exactly with no seam to clean up."""
    if len(pts) <= max_pts:
        return [pts]
    chunks, start = [], 0
    while start < len(pts) - 1:
        end = min(start + max_pts, len(pts))
        chunks.append(pts[start:end])
        if end >= len(pts):
            break
        start = end - 1          # shared vertex
    return chunks


def _iter_lines(geom):
    """Yield each LineString coordinate list from a (Multi)LineString, or the
    lines of a GeometryCollection (what clipping a road can leave)."""
    gt = getattr(geom, "geom_type", None)
    if gt == "LineString":
        yield list(geom.coords)
    elif gt in ("MultiLineString", "GeometryCollection"):
        for part in geom.geoms:
            yield from _iter_lines(part)


# --------------------------------------------------------------------------- #
# Writer
# --------------------------------------------------------------------------- #
_HEADER = (
    "// Roads + trails layer for the Arma Reforger World Editor.\n"
    "// One spline-only SplineShapeEntity per road/trail, in local metres from\n"
    "// the map SW corner (+X east, +Z north), Y sampled from the heightmap.\n"
    "//\n"
    "// To place the roads: in Workbench search the Resource Browser for the\n"
    "// `fq:` prefab named on each entity (or just `RG_`), and drag a\n"
    "// RoadGeneratorEntity onto the SplineShapeEntity (it must be a direct\n"
    "// child). Do it once per surface group. A nested generator cannot be\n"
    "// written into this file: it hangs the editor at 4% on world load.\n"
    "// Per-road detail is in Reference/roads_reference.csv.\n"
)


def write_roads_layer(roads_gdf, area: TerrainArea, dem: np.ndarray, out_path: str,
                      *, ref_csv_path: str | None = None, debug: bool = False) -> dict:
    """Write `roads.layer` (and an optional reference CSV) from road LINES in the
    grid CRS (as `roads.load_roads` returns). Returns a report dict with counts,
    the output files, and how many splines were skipped or chunked."""
    report = {"counts": {"roads": 0, "trails": 0, "splines": 0},
              "files": {}, "skipped": 0, "chunked": 0}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    if roads_gdf is None or len(roads_gdf) == 0:
        with open(out_path, "w") as f:
            f.write(_HEADER + "// No roads or trails found in this area.\n")
        report["files"]["roads.layer"] = os.path.basename(out_path)
        return report

    import shapely
    from shapely.geometry import box

    left, bottom, right, top = area.bounds
    # clip to the map: a vertex past the edge has no ground under it (height 0)
    inside = box(left, bottom, right, top)
    entities: list[str] = []
    csv_rows = ["road_index,highway,surface,width_m,prefab,fq,point_count"]
    idx = 0
    trail_surfaces = {"dirt"}

    for _, row in roads_gdf.iterrows():
        hw = str(row.get("highway", "") or "")
        tag = tag_for_highway(hw)
        prefab = tag["prefab"]
        fq = fully_qualified_road_prefab(prefab) or ""
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        geom = shapely.segmentize(geom.intersection(inside), DENSIFY_M)
        for coords in _iter_lines(geom):
            if len(coords) < 2:
                continue
            pts = [{"x": e - left, "y": _sample_dem(dem, area, e, n), "z": n - bottom}
                   for e, n in ((float(c[0]), float(c[1])) for c in coords)]
            pts = _smooth_profile(pts, MAX_GRADE_TRAIL if prefab.startswith("RG_Trail")
                                  else MAX_GRADE_ROAD)
            if hw in FOOT_TRAILS and sum(
                    math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                    for p, q in zip(pts, pts[1:])) < MIN_TRAIL_M:
                report["skipped"] += 1
                continue
            radius = max(CORNER_RADIUS_MIN_M, CORNER_RADIUS_WIDTHS * float(tag["width"]))
            pts = _round_corners(pts, _simplify(pts), radius)
            pts = _even_out(pts, _simplify(pts))
            if len(pts) < 2:
                report["skipped"] += 1
                continue
            chunks = _chunk(pts)
            if len(chunks) > 1:
                report["chunked"] += 1
            for part, chunk in enumerate(chunks):
                idx += 1
                origin = chunk[0]
                name = f"Road_{idx}" + (f"_part{part + 1}" if len(chunks) > 1 else "")
                body = [f'SplineShapeEntity {name} {{ // {hw or "road"} | prefab: {prefab}'
                        + (f" | fq: {fq}" if fq else ""),
                        f' coords {origin["x"]:.3f} {origin["y"]:.3f} {origin["z"]:.3f}',
                        ' Points {']
                for j, p in enumerate(chunk):
                    body.append(
                        f'  ShapePoint sp_{j} {{\n'
                        f'   Position {p["x"] - origin["x"]:.3f} '
                        f'{p["y"] - origin["y"]:.3f} {p["z"] - origin["z"]:.3f}\n'
                        f'  }}')
                body.append(' }')
                body.append('}')
                entities.append("\n".join(body))
                report["counts"]["splines"] += 1
                csv_rows.append(f'{idx},{hw},{tag["surface"]},{tag["width"]},'
                                f'{prefab},{fq},{len(chunk)}')
            if tag["surface"] in trail_surfaces:
                report["counts"]["trails"] += 1
            else:
                report["counts"]["roads"] += 1

    with open(out_path, "w") as f:
        f.write(_HEADER + "\n" + "\n".join(entities) + "\n")
    report["files"]["roads.layer"] = os.path.basename(out_path)

    if ref_csv_path:
        os.makedirs(os.path.dirname(os.path.abspath(ref_csv_path)), exist_ok=True)
        with open(ref_csv_path, "w") as f:
            f.write("\n".join(csv_rows) + "\n")
        report["files"]["roads_reference.csv"] = os.path.basename(ref_csv_path)

    if debug:
        c = report["counts"]
        print(f"    roads.layer: {c['splines']} splines "
              f"({c['roads']} roads, {c['trails']} trails), "
              f"{report['chunked']} chunked, {report['skipped']} skipped")
    return report


# --------------------------------------------------------------------------- #
# Rivers
# --------------------------------------------------------------------------- #
# OSM waterway kind -> water width (m). Ditches and drains are too small to
# carry a water surface and are left out.
RIVER_WIDTH_M = {"river": 8.0, "canal": 6.0, "stream": 3.0}
# Spline Y is the channel bed: the lowest ground within this many metres of the
# OSM line (mapped centre-lines wander a few metres off the real channel).
RIVER_BED_SEARCH_M = 4.0
RIVER_MIN_M = 30.0            # shorter pieces (a clipped corner) are left out
RIVER_PREFAB = ""             # "" = the plugin default, R_RiverMedium_01 (BB_Features.c)

# Channel carving. The water ribbon sits RIVER_LEVEL_UP above the spline (the
# generator's SplineOffsetUp), and a lidar bed is not flat: on Big Sur village
# half the 8 m ribbon was under the banks and the river showed as a thin
# strip. So the channel is cut into heightmap.asc: across a width measured from
# the DEM (the span within RIVER_SPAN_UP_M of the water), clamped per kind,
# smoothed along the river, RIVER_DEPTH_M deep in the middle and just under the
# water at the edges, with banks blending back to the ground over RIVER_BANK_M.
# The ribbon is made wider than the widest cut, so the banks trim it and the
# water's width follows the real channel. Only lowering: a re-run gives the
# same ground.
RIVER_LEVEL_UP = 0.139                                    # R_RiverMedium_01 SplineOffsetUp
RIVER_CHANNEL_M = {"river": (6.0, 16.0), "canal": (4.0, 8.0), "stream": (2.0, 5.0)}
RIVER_DEPTH_M = {"river": 1.0, "canal": 0.8, "stream": 0.4}
RIVER_SPAN_UP_M = 0.3          # Big Sur River: 7-19 m (median 16); at 0.6 m the gravel bars count too
RIVER_EDGE_M = 0.1            # the cut's edge sits this far under the water
RIVER_BANK_M = 3.0
RIVER_RIBBON_MARGIN_M = 2.0
RIVER_WIDTH_SMOOTH = 7        # points in the running median along the river

_RIVER_HEADER = (
    "// Rivers layer for the Arma Reforger World Editor.\n"
    "// One SplineShapeEntity per waterway, in local metres from the map SW\n"
    "// corner (+X east, +Z north), points in flow direction. Y is the channel\n"
    "// bed and never rises downstream. The Biome Brain Workbench plugin adds a\n"
    "// river generator under each spline; `width:` is the water width in metres.\n"
)


def _bed_profile(pts: list[dict], area: TerrainArea, dem: np.ndarray) -> list[dict]:
    """Y = the lowest ground near each point, then made to never rise
    downstream (water cannot run uphill; a bridge deck or a culvert fill in the
    DEM would otherwise dam the river)."""
    inv = ~area.transform
    rad = max(1, int(round(RIVER_BED_SEARCH_M / float(area.cell_m))))
    left, bottom = area.bounds[0], area.bounds[1]
    out = []
    for p in pts:
        col, row = inv * (p["x"] + left, p["z"] + bottom)
        r, c = int(row), int(col)
        r0, r1 = max(r - rad, 0), min(r + rad + 1, area.rows)
        c0, c1 = max(c - rad, 0), min(c + rad + 1, area.cols)
        win = dem[r0:r1, c0:c1] if r1 > r0 and c1 > c0 else np.empty(0)
        ok = win[np.isfinite(win) & (win != area.nodata)] if win.size else win
        out.append({**p, "y": float(ok.min()) if ok.size else p["y"]})
    y = np.array([p["y"] for p in out], float)
    # OSM draws waterways downstream, but not every mapper does: a line that
    # climbs from its first tenth to its last runs backwards, and holding it
    # downhill-only from the low end would sink the whole river underground
    k = max(1, len(y) // 10)
    if np.median(y[-k:]) > np.median(y[:k]):
        out, y = out[::-1], y[::-1]
    y = np.minimum.accumulate(y)
    return [{**p, "y": float(v)} for p, v in zip(out, y)]


def _sample(dem: np.ndarray, area: TerrainArea, x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """DEM height at local x, z (metres from the SW corner), nearest cell;
    NaN off the grid or on nodata."""
    cell = float(area.cell_m)
    c = np.floor(np.asarray(x) / cell).astype(int)
    r = area.rows - 1 - np.floor(np.asarray(z) / cell).astype(int)
    ok = (c >= 0) & (c < area.cols) & (r >= 0) & (r < area.rows)
    out = np.full(np.shape(c), np.nan)
    v = dem[r[ok], c[ok]].astype(float)
    v[~np.isfinite(v) | (v == area.nodata)] = np.nan
    out[ok] = v
    return out


def _channel_widths(pts: list[dict], area: TerrainArea, dem: np.ndarray, kind: str) -> np.ndarray:
    """Channel width at each point: the unbroken span across the river where
    the ground is within RIVER_SPAN_UP_M of the water, clamped to the kind's
    range and smoothed along the river."""
    lo, hi = RIVER_CHANNEL_M[kind]
    xy = np.array([[p["x"], p["z"]] for p in pts], float)
    d = np.gradient(xy, axis=0) if len(xy) > 1 else np.array([[1.0, 0.0]])
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    nrm = np.stack([-d[:, 1], d[:, 0]], 1)
    step = max(0.5, float(area.cell_m))
    offs = np.arange(-hi, hi + step / 2, step)
    mid = len(offs) // 2
    widths = np.empty(len(pts))
    for i, p in enumerate(pts):
        g = _sample(dem, area, p["x"] + nrm[i, 0] * offs, p["z"] + nrm[i, 1] * offs)
        low = np.nan_to_num(g - (p["y"] + RIVER_LEVEL_UP), nan=1e9) < RIVER_SPAN_UP_M
        a = b = mid
        while a > 0 and low[a - 1]:
            a -= 1
        while b < len(offs) - 1 and low[b + 1]:
            b += 1
        widths[i] = (b - a + 1) * step
    k = RIVER_WIDTH_SMOOTH // 2
    smooth = np.array([np.median(widths[max(0, i - k): i + k + 1]) for i in range(len(widths))])
    return np.clip(smooth, lo, hi)


def carve_channels(channels: list, area: TerrainArea, dem: np.ndarray,
                   ground: np.ndarray) -> np.ndarray:
    """`ground` with every channel cut into it (see RIVER_CHANNEL_M). Each
    channel is (pts with x, y, z in local metres, widths, depth); `dem` is the
    uncarved ground the banks blend back to. Only lowers cells."""
    cell = float(area.cell_m)
    target = np.full(ground.shape, np.inf)
    for pts, widths, depth in channels:
        P = np.array([[p["x"], p["z"], p["y"] + RIVER_LEVEL_UP] for p in pts], float)
        half = np.asarray(widths, float) / 2
        for j in range(len(P) - 1):
            (x0, z0, w0), (x1, z1, w1) = P[j], P[j + 1]
            h0, h1 = half[j], half[j + 1]
            reach = max(h0, h1) + RIVER_BANK_M
            c0 = max(0, int((min(x0, x1) - reach) / cell)); c1 = min(area.cols, int((max(x0, x1) + reach) / cell) + 1)
            zr0, zr1 = min(z0, z1) - reach, max(z0, z1) + reach
            r0 = max(0, area.rows - 1 - int(zr1 / cell)); r1 = min(area.rows, area.rows - int(zr0 / cell))
            if c1 <= c0 or r1 <= r0:
                continue
            cc, rr = np.meshgrid(np.arange(c0, c1), np.arange(r0, r1))
            cx = (cc + 0.5) * cell
            cz = (area.rows - rr - 0.5) * cell
            sx, sz = x1 - x0, z1 - z0
            L2 = sx * sx + sz * sz
            t = np.clip(((cx - x0) * sx + (cz - z0) * sz) / L2, 0, 1) if L2 > 0 else np.zeros_like(cx)
            dist = np.hypot(cx - (x0 + t * sx), cz - (z0 + t * sz))
            h = h0 + t * (h1 - h0)
            w = w0 + t * (w1 - w0)
            edge = w - RIVER_EDGE_M
            bed = edge - (depth - RIVER_EDGE_M) * (1 - np.clip(dist / np.maximum(h, 1e-6), 0, 1) ** 2)
            s = np.clip((dist - h) / RIVER_BANK_M, 0, 1)
            orig = dem[r0:r1, c0:c1].astype(float)
            bank = np.where(np.isfinite(orig), edge * (1 - s) + orig * s, np.inf)
            tgt = np.where(dist <= h, bed, np.where(dist < h + RIVER_BANK_M, bank, np.inf))
            target[r0:r1, c0:c1] = np.minimum(target[r0:r1, c0:c1], tgt)
    out = ground.astype(float).copy()
    ok = np.isfinite(out) & (out != area.nodata)
    out[ok] = np.minimum(out[ok], target[ok])
    return out


def river_channels(layer_path: str, *, margin_m: float = 1.0, kinds=("// river", "// canal")):
    """The water of a rivers.layer as one polygon in local metres (SW corner =
    0,0): each river and canal spline (not streams: a creek runs under the
    canopy) buffered by half its `width:` plus margin_m. None if the
    file is missing or has no rivers. Forest outlines are cut by it, so no
    tree stands in the water."""
    import re
    import shapely
    from shapely.geometry import LineString
    if not os.path.exists(layer_path):
        return None
    with open(layer_path) as f:
        text = f.read()
    parts = []
    for block in re.split(r"(?m)^(?=SplineShapeEntity )", text):
        head = block.split("\n", 1)[0]
        m = re.search(r"width: ([\d.]+)", head)
        o = re.search(r"coords ([-\d. ]+)", block)
        if not (m and o) or not any(k in head for k in kinds):
            continue
        ox, _oy, oz = (float(v) for v in o.group(1).split())
        pts = [(ox + float(a), oz + float(c)) for a, _b, c in
               (ln.split()[1:4] for ln in block.splitlines() if ln.strip().startswith("Position "))]
        if len(pts) >= 2:
            parts.append(LineString(pts).buffer(float(m.group(1)) / 2 + margin_m))
    return shapely.unary_union(parts) if parts else None


def write_rivers_layer(lines_gdf, area: TerrainArea, dem: np.ndarray, out_path: str,
                       *, debug: bool = False, carve_asc: str | None = None) -> dict:
    """Write `rivers.layer` from waterway LINES in the grid CRS (a `kind` column
    holds the OSM waterway value). With `carve_asc` (the bundle's
    heightmap.asc), the channels are also cut into it (carve_channels) and its
    heightmap.tif twin rewritten. Returns a report dict."""
    report = {"counts": {"rivers": 0, "splines": 0}, "files": {}, "skipped": 0}
    channels = []
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    entities: list[str] = []
    if lines_gdf is not None and len(lines_gdf):
        import shapely
        from shapely.geometry import box
        left, bottom, right, top = area.bounds
        inside = box(left, bottom, right, top)
        idx = 0
        for _, row in lines_gdf.iterrows():
            kind = str(row.get("kind", "") or "")
            width = RIVER_WIDTH_M.get(kind)
            geom = row.geometry
            if width is None or geom is None or geom.is_empty:
                report["skipped"] += 1
                continue
            name = row.get("name")
            name = name if isinstance(name, str) and name.strip() else ""
            geom = shapely.segmentize(geom.intersection(inside), DENSIFY_M)
            for coords in _iter_lines(geom):
                pts = [{"x": float(c[0]) - left, "y": 0.0, "z": float(c[1]) - bottom}
                       for c in coords]
                if len(pts) < 2 or sum(math.hypot(q["x"] - p["x"], q["z"] - p["z"])
                                       for p, q in zip(pts, pts[1:])) < RIVER_MIN_M:
                    report["skipped"] += 1
                    continue
                pts = _bed_profile(pts, area, dem)
                radius = max(CORNER_RADIUS_MIN_M, CORNER_RADIUS_WIDTHS * width)
                pts = _round_corners(pts, _simplify(pts), radius)
                pts = _even_out(pts, _simplify(pts))
                if len(pts) < 2:
                    report["skipped"] += 1
                    continue
                widths = _channel_widths(pts, area, dem, kind)
                channels.append((pts, widths, RIVER_DEPTH_M[kind]))
                start = 0
                for chunk in _chunk(pts):
                    idx += 1
                    o = chunk[0]
                    # the ribbon covers the widest cut in this piece; banks trim it
                    cw = widths[start:start + len(chunk)]
                    start += len(chunk) - 1           # chunks share their end point
                    ribbon = math.ceil(float(cw.max()) + RIVER_RIBBON_MARGIN_M)
                    body = [f"SplineShapeEntity River_{idx} {{ // {kind}"
                            + (f" | {name}" if name else "")
                            + f" | width: {ribbon:g}"
                            + (f" | fq: {RIVER_PREFAB}" if RIVER_PREFAB else ""),
                            f' coords {o["x"]:.3f} {o["y"]:.3f} {o["z"]:.3f}',
                            " Points {"]
                    for j, p in enumerate(chunk):
                        body.append(f"  ShapePoint sp_{j} {{\n"
                                    f'   Position {p["x"] - o["x"]:.3f} '
                                    f'{p["y"] - o["y"]:.3f} {p["z"] - o["z"]:.3f}\n'
                                    f"  }}")
                    body += [" }", "}"]
                    entities.append("\n".join(body))
                    report["counts"]["splines"] += 1
                report["counts"]["rivers"] += 1
    with open(out_path, "w") as f:
        f.write(_RIVER_HEADER + ("\n" + "\n".join(entities) + "\n" if entities
                                 else "// No rivers or streams in this area.\n"))
    report["files"]["rivers.layer"] = os.path.basename(out_path)
    if carve_asc and channels and os.path.exists(carve_asc):
        from .bundle_trees import read_asc
        from .rio import write_heightmap
        ground = read_asc(carve_asc).astype(float)
        ground[~np.isfinite(ground)] = area.nodata
        if ground.shape == dem.shape:
            carved = carve_channels(channels, area, dem, ground)
            cut = ground - carved
            report["carve"] = {"cells": int((cut > 0.005).sum()),
                               "deepest_m": round(float(cut.max()), 2)}
            tif = os.path.splitext(carve_asc)[0] + ".tif"
            write_heightmap(carved, area, carve_asc,
                            tif_path=tif if os.path.exists(tif) else None)
    if debug:
        c = report["counts"]
        print(f"    rivers.layer: {c['splines']} splines ({c['rivers']} waterways), "
              f"{report['skipped']} skipped"
              + (f"; carved {report['carve']['cells']} cells, deepest "
                 f"{report['carve']['deepest_m']} m" if "carve" in report else ""))
    return report
