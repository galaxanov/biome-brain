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
            pts = _simplify(pts)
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
