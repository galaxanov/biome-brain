"""Man-made object export: building footprints -> World Editor import CSV.

Biome Brain does not place buildings itself. It emits a CSV that the Arma
Reforger **Object Import Tool** (or the richer *Import Objects Extended*) reads
to drop one prefab per footprint in the World Editor, plus a GeoJSON of the same
footprints as durable data.

The novel part is the SOURCE. tubalainen already places buildings from bare OSM;
the gap is rural coverage, where OSM has few footprints. So this module can pull
**Overture Maps** buildings (OSM + Google + Microsoft + Esri, already merged and
de-duplicated) to fill that gap. Overture needs the optional `duckdb` package and
network access; if it is missing or fails, the loader falls back to live OSM so
the pipeline still works.

Coordinate handoff (read this before you import):
  * Object X/Z are Enfusion **world metres** from the map's south-west corner
    (``area.sw_origin``), with +X east and +Z north. Set your terrain origin to
    that same corner, or add the offset on import. The CSV carries no CRS, so
    this alignment is on you.
  * Y is sampled from the build DEM as a best effort. For an exact drop, use the
    import tool's **terrain snapping** (Import Objects Extended) instead.
  * Yaw is the bearing of the footprint's longest wall, in degrees clockwise from
    north (+Z). A given prefab may need a constant offset (its model's own
    forward axis); set ``yaw_offset`` per bucket in the mapping once you know it.

Nothing here writes Enfusion `.ent`/`.layer` text. It writes a CSV + GeoJSON for
a tool that already knows how to place objects.
"""
from __future__ import annotations

import json
import math
import os

# Footprint-area buckets (m^2) -> a prefab key. Edit the thresholds in a profile
# if your palette wants finer control. Order matters: first match wins.
SIZE_BUCKETS = [
    (80.0, "shed"),      # outbuilding / garage
    (300.0, "small"),    # house
    (1000.0, "medium"),  # large house / small commercial
    (float("inf"), "large"),  # warehouse / industrial
]

# Placeholder prefab paths. These are NOT real GUIDs -- replace each with a
# resource name from YOUR asset set (e.g. "{0123...}Prefabs/Structures/..et").
# The import will skip or error on a placeholder, by design, until you fill it.
DEFAULT_MAPPING = {
    "_note": ("Replace each PLACEHOLDER with a real prefab resource name "
              "('{GUID}Prefabs/.../Name.et') from your asset set. yaw_offset is "
              "added to the computed bearing, in degrees. spacing_m (linear "
              "classes only) is how far apart to stamp the segment/post prefab."),
    # Buildings: one prefab per footprint, keyed by footprint-area bucket.
    "shed": {"prefab": "PLACEHOLDER_SHED", "yaw_offset": 0.0, "scale": 1.0},
    "small": {"prefab": "PLACEHOLDER_SMALL", "yaw_offset": 0.0, "scale": 1.0},
    "medium": {"prefab": "PLACEHOLDER_MEDIUM", "yaw_offset": 0.0, "scale": 1.0},
    "large": {"prefab": "PLACEHOLDER_LARGE", "yaw_offset": 0.0, "scale": 1.0},
    # Linear classes: a segment/post prefab stamped every spacing_m along the
    # OSM line, yaw = the segment bearing. Set spacing_m to your prefab length.
    "fence": {"prefab": "PLACEHOLDER_FENCE", "spacing_m": 2.5,
              "yaw_offset": 0.0, "scale": 1.0},
    "wall": {"prefab": "PLACEHOLDER_WALL", "spacing_m": 2.5,
             "yaw_offset": 0.0, "scale": 1.0},
    "powerline": {"prefab": "PLACEHOLDER_POWER_POLE", "spacing_m": 60.0,
                  "yaw_offset": 0.0, "scale": 1.0},
    # Point class: one prefab per OSM power tower/pole node.
    "powertower": {"prefab": "PLACEHOLDER_POWER_TOWER",
                   "yaw_offset": 0.0, "scale": 1.0},
    # Scrub bushes (objects/scrub.csv): three looks, mixed by features.SCRUB_BUSHES.
    "bush_a": {"prefab": "PLACEHOLDER_BUSH_A", "yaw_offset": 0.0, "scale": 1.0},
    "bush_b": {"prefab": "PLACEHOLDER_BUSH_B", "yaw_offset": 0.0, "scale": 1.0},
    "bush_c": {"prefab": "PLACEHOLDER_BUSH_C", "yaw_offset": 0.0, "scale": 1.0},
    # Chaparral and coastal sage scrub (scrub.csv): big mounded bushes, mixed
    # by features.CHAPARRAL_BUSHES.
    "chaparral_a": {"prefab": "PLACEHOLDER_CHAPARRAL_A", "yaw_offset": 0.0, "scale": 1.0},
    "chaparral_b": {"prefab": "PLACEHOLDER_CHAPARRAL_B", "yaw_offset": 0.0, "scale": 1.0},
    "chaparral_c": {"prefab": "PLACEHOLDER_CHAPARRAL_C", "yaw_offset": 0.0, "scale": 1.0},
    # River boulders (objects/rocks.csv, --features): three looks, mixed by
    # roadlayer.RIVER_ROCKS; the CSV's scale column varies their size.
    "rock_a": {"prefab": "PLACEHOLDER_ROCK_A", "yaw_offset": 0.0, "scale": 1.0},
    "rock_b": {"prefab": "PLACEHOLDER_ROCK_B", "yaw_offset": 0.0, "scale": 1.0},
    "rock_c": {"prefab": "PLACEHOLDER_ROCK_C", "yaw_offset": 0.0, "scale": 1.0},
}

# Default Overture release. Update when a newer release ships; the loader prints
# a clear error (and falls back to OSM) if the path is gone.
OVERTURE_RELEASE = "2026-11-18.0"


def _bucket_for(area_m2: float) -> str:
    for threshold, key in SIZE_BUCKETS:
        if area_m2 <= threshold:
            return key
    return SIZE_BUCKETS[-1][1]


def _longest_wall_yaw(poly) -> float:
    """Bearing (deg, clockwise from north/+Z) of the footprint's longest edge.

    Uses the minimum rotated rectangle so the result is stable for L-shapes and
    noisy footprints -- it tracks the dominant axis, matching the convention
    tubalainen uses ('rotation aligned to the longest wall')."""
    try:
        mrr = poly.minimum_rotated_rectangle
        xs, ys = mrr.exterior.coords.xy
    except Exception:
        return 0.0
    best_len = -1.0
    best_ang = 0.0
    # the rectangle has 5 coords (closed ring); walk its 4 edges
    for i in range(len(xs) - 1):
        dx = xs[i + 1] - xs[i]   # easting delta
        dy = ys[i + 1] - ys[i]   # northing delta
        length = math.hypot(dx, dy)
        if length > best_len:
            best_len = length
            # bearing clockwise from north (+Z=north, +X=east)
            best_ang = math.degrees(math.atan2(dx, dy))
    return best_ang % 360.0


def _dem_height(reg, area, easting: float, northing: float) -> float:
    """Best-effort DEM elevation at a projected point. 0.0 if out of range."""
    dem = reg.get("dem")
    if dem is None:
        return 0.0
    try:
        inv = ~area.transform
        col, row = inv * (easting, northing)
        r, c = int(row), int(col)
        if 0 <= r < dem.shape[0] and 0 <= c < dem.shape[1]:
            v = float(dem[r, c])
            if math.isfinite(v):
                return v
    except Exception:
        pass
    return 0.0


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
def _on_map(area, easting: float, northing: float) -> bool:
    """True if a point lies on the map. OSM features are fetched by a lat/lon
    box that is larger than the UTM map square, and an object past the edge has
    no terrain under it: Workbench drops it to a bogus height."""
    left, bottom, right, top = area.bounds
    return left <= easting <= right and bottom <= northing <= top


def _load_osm_buildings(area, *, cache_dir=None, ttl_days=30.0):
    """OSM building polygons in the grid CRS (may be empty)."""
    from . import osm
    return osm.fetch_features(area, {"building": True}, name="buildings",
                              cache_dir=cache_dir, ttl_days=ttl_days,
                              keep_geom="polygon")


def _load_osm_lines(area, tags, name, *, cache_dir=None, ttl_days=30.0):
    """OSM line features (grid CRS) for a tag filter; may be empty."""
    from . import osm
    return osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                              ttl_days=ttl_days, keep_geom="line")


def _load_osm_points(area, tags, name, *, cache_dir=None, ttl_days=30.0):
    """OSM features for a tag filter, kept to Points only (grid CRS)."""
    from . import osm
    g = osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                           ttl_days=ttl_days, keep_geom=None)
    if g is None or len(g) == 0:
        return g
    return g[g.geom_type == "Point"]


def _col_eq(gdf, col, value):
    """Rows where an OSM column equals a value (robust to a missing column)."""
    if col in getattr(gdf, "columns", []):
        return gdf[gdf[col] == value]
    return gdf.iloc[0:0]


def _load_overture_buildings(area, *, release=OVERTURE_RELEASE, debug=False):
    """Overture building polygons in the grid CRS, or None if unavailable.

    Needs the optional `duckdb` package and network access. Returns None on any
    failure so the caller can fall back to OSM."""
    try:
        import duckdb  # noqa: F401
    except Exception:
        if debug:
            print("    overture: duckdb not installed -> falling back to OSM")
        return None
    try:
        import geopandas as gpd
        from shapely import wkb

        w, s, e, n = area.wgs84_bbox()
        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
        con.execute("SET s3_region='us-west-2';")
        path = (f"s3://overturemaps-us-west-2/release/{release}/"
                "theme=buildings/type=building/*")
        # Overture buildings carry a bbox struct for cheap spatial pruning.
        rows = con.execute(
            "SELECT ST_AsWKB(geometry) AS g FROM read_parquet(?, hive_partitioning=1) "
            "WHERE bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?",
            [path, e, w, n, s],
        ).fetchall()
        if not rows:
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326").to_crs(area.crs)
        geoms = [wkb.loads(bytes(r[0])) for r in rows]
        gdf = gpd.GeoDataFrame(geometry=geoms, crs="EPSG:4326").to_crs(area.crs)
        # clip to the grid bounds
        left, bottom, right, top = area.bounds
        return gdf.cx[left:right, bottom:top]
    except Exception as exc:
        if debug:
            print(f"    overture: query failed ({exc}) -> falling back to OSM")
        return None


def load_building_footprints(area, *, source="auto", cache_dir=None,
                             ttl_days=30.0, debug=False):
    """Return building footprint polygons (grid CRS) from the chosen source.

    source: 'osm' (live OSM), 'overture' (Overture only, may be empty/None),
    or 'auto' (Overture if it works, else OSM). Always returns a GeoDataFrame."""
    if source == "osm":
        return _load_osm_buildings(area, cache_dir=cache_dir, ttl_days=ttl_days)
    ov = _load_overture_buildings(area, debug=debug)
    if source == "overture":
        if ov is None:
            import geopandas as gpd
            return gpd.GeoDataFrame(geometry=[], crs=area.crs)
        return ov
    # auto
    if ov is not None and len(ov):
        return ov
    return _load_osm_buildings(area, cache_dir=cache_dir, ttl_days=ttl_days)


# ---------------------------------------------------------------------------
# Instances + output
# ---------------------------------------------------------------------------
def building_instances(gdf, area, reg, mapping=None):
    """Turn footprint polygons into placeable instances.

    Returns a list of dicts: prefab, x, y, z (Enfusion world metres), yaw (deg),
    scale, area_m2, bucket. Footprints with no area are skipped."""
    mapping = mapping or DEFAULT_MAPPING
    left, bottom, _right, _top = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        # a MultiPolygon footprint -> use each part
        parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in parts:
            if poly.area <= 0:
                continue
            c = poly.centroid
            easting, northing = c.x, c.y
            if not _on_map(area, easting, northing):
                continue
            area_m2 = float(poly.area)   # grid CRS is metric
            bucket = _bucket_for(area_m2)
            m = mapping.get(bucket, {})
            yaw = (_longest_wall_yaw(poly) + float(m.get("yaw_offset", 0.0))) % 360.0
            out.append({
                "prefab": m.get("prefab", f"PLACEHOLDER_{bucket.upper()}"),
                "x": easting - left,              # +X east from SW corner
                "z": northing - bottom,           # +Z north from SW corner
                "y": _dem_height(reg, area, easting, northing),
                "yaw": yaw,
                "scale": float(m.get("scale", 1.0)),
                "area_m2": area_m2,
                "bucket": bucket,
            })
    return out


def _sample_line_points(line, spacing):
    """Walk a LineString, yielding (easting, northing, yaw_deg) every `spacing`
    metres. Yaw is the local segment bearing (clockwise from north)."""
    out = []
    length = line.length
    if length <= 0 or spacing <= 0:
        return out
    step = min(spacing, max(0.5, length))
    d = 0.0
    while d <= length + 1e-6:
        p = line.interpolate(d)
        ahead = line.interpolate(min(d + min(step, 1.0), length))
        dx, dy = ahead.x - p.x, ahead.y - p.y
        if dx == 0 and dy == 0:   # at the end: look backward instead
            back = line.interpolate(max(d - 1.0, 0.0))
            dx, dy = p.x - back.x, p.y - back.y
        yaw = math.degrees(math.atan2(dx, dy)) % 360.0
        out.append((p.x, p.y, yaw))
        d += spacing
    return out


def linear_instances(gdf, area, reg, *, kind, prefab, spacing,
                     yaw_offset=0.0, scale=1.0):
    """Stamp a prefab every `spacing` m along each line feature."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
        for ln in parts:
            for ex, ny, yaw in _sample_line_points(ln, spacing):
                if not _on_map(area, ex, ny):
                    continue
                out.append({
                    "prefab": prefab, "kind": kind,
                    "x": ex - left, "z": ny - bottom,
                    "y": _dem_height(reg, area, ex, ny),
                    "yaw": (yaw + yaw_offset) % 360.0, "scale": scale,
                })
    return out


def point_instances(gdf, area, reg, *, kind, prefab, yaw_offset=0.0, scale=1.0):
    """One prefab per point feature (power towers/poles). Yaw = yaw_offset."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty or geom.geom_type != "Point":
            continue
        if not _on_map(area, geom.x, geom.y):
            continue
        out.append({
            "prefab": prefab, "kind": kind,
            "x": geom.x - left, "z": geom.y - bottom,
            "y": _dem_height(reg, area, geom.x, geom.y),
            "yaw": yaw_offset % 360.0, "scale": scale,
        })
    return out


def write_object_csv(instances, path):
    """Write the Object Import Tool CSV (Euler layout, space-separated).

    Row: "prefab" PosX PosY PosZ Yaw Pitch Roll Scale  (Pitch=Roll=0)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        for it in instances:
            f.write(
                f'"{it["prefab"]}" '
                f'{it["x"]:.3f} {it["y"]:.3f} {it["z"]:.3f} '
                f'{it["yaw"]:.3f} 0 0 {it["scale"]:g}\n'
            )
    return path


def write_objects_geojson(gdf, instances, path):
    """Write the footprints as WGS84 GeoJSON with per-feature placement props."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import geopandas as gpd

    if gdf is None or len(gdf) == 0:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    g = gdf.to_crs("EPSG:4326").reset_index(drop=True)
    n = min(len(g), len(instances))
    g = g.iloc[:n].copy()
    g["obj_class"] = "building"
    g["bucket"] = [instances[i]["bucket"] for i in range(n)]
    g["area_m2"] = [round(instances[i]["area_m2"], 1) for i in range(n)]
    g["yaw"] = [round(instances[i]["yaw"], 2) for i in range(n)]
    g["world_x"] = [round(instances[i]["x"], 2) for i in range(n)]
    g["world_z"] = [round(instances[i]["z"], 2) for i in range(n)]
    g[["geometry", "obj_class", "bucket", "area_m2", "yaw",
       "world_x", "world_z"]].to_file(path, driver="GeoJSON")
    return path


def write_mapping(mapping, path):
    """Write the editable prefab mapping so the user can drop in real GUIDs."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(mapping, f, indent=2)
    return path


def write_vectors_geojson(layers, path):
    """Write the source lines/points as one WGS84 GeoJSON, class-tagged.

    `layers` is a list of (obj_class, gdf). Empty or None gdfs are skipped."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import geopandas as gpd
    import pandas as pd

    frames = []
    for obj_class, g in layers:
        if g is None or len(g) == 0:
            continue
        gg = g.to_crs("EPSG:4326")[["geometry"]].copy()
        gg["obj_class"] = obj_class
        frames.append(gg)
    if not frames:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    out = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
    out.to_file(path, driver="GeoJSON")
    return path


def export_objects(reg, area, profile, out_dir, *, source="auto",
                   cache_dir=None, debug=False):
    """Export building + fence/wall/power objects for a World Editor import.

    Writes per-class CSVs (Object Import Tool format), buildings.geojson,
    vectors.geojson (the linear/point sources), and an editable
    prefab_mapping.json. Returns a report dict. Safe on an empty area."""
    os.makedirs(out_dir, exist_ok=True)
    # let a profile override the prefab mapping / source
    out_cfg = (profile.output or {}).get("objects", {}) if profile else {}
    if isinstance(out_cfg, dict):
        mapping = out_cfg.get("mapping") or DEFAULT_MAPPING
        source = out_cfg.get("source", source)
    else:
        mapping = DEFAULT_MAPPING

    def _mp(key, field, default):
        return (mapping.get(key) or {}).get(field, default)

    report = {"source": source, "files": {}, "counts": {}}

    # --- buildings (Overture/OSM) ---
    bgdf = load_building_footprints(area, source=source, cache_dir=cache_dir,
                                    debug=debug)
    binst = building_instances(bgdf, area, reg, mapping)
    report["counts"]["buildings"] = len(binst)
    report["files"]["buildings_csv"] = write_object_csv(
        binst, os.path.join(out_dir, "buildings.csv"))
    report["files"]["buildings_geojson"] = write_objects_geojson(
        bgdf, binst, os.path.join(out_dir, "buildings.geojson"))

    # --- fences + walls (OSM barriers; Overture has none) ---
    barriers = _load_osm_lines(area, {"barrier": ["fence", "wall"]},
                               "barriers", cache_dir=cache_dir)
    all_inst = list(binst)
    vlayers = []
    for cls, csv_name in (("fence", "fences.csv"), ("wall", "walls.csv")):
        sub = _col_eq(barriers, "barrier", cls)
        inst = linear_instances(sub, area, reg, kind=cls,
                                prefab=_mp(cls, "prefab", f"PLACEHOLDER_{cls.upper()}"),
                                spacing=float(_mp(cls, "spacing_m", 2.5)),
                                yaw_offset=float(_mp(cls, "yaw_offset", 0.0)),
                                scale=float(_mp(cls, "scale", 1.0)))
        report["counts"][cls] = len(inst)
        report["files"][csv_name] = write_object_csv(
            inst, os.path.join(out_dir, csv_name))
        all_inst += inst
        vlayers.append((cls, sub))

    # --- power lines (poles along the line) + towers/poles (points) ---
    plines = _load_osm_lines(area, {"power": ["line", "minor_line"]},
                             "powerlines", cache_dir=cache_dir)
    pl_inst = linear_instances(plines, area, reg, kind="powerline",
                               prefab=_mp("powerline", "prefab", "PLACEHOLDER_POWER_POLE"),
                               spacing=float(_mp("powerline", "spacing_m", 60.0)),
                               yaw_offset=float(_mp("powerline", "yaw_offset", 0.0)),
                               scale=float(_mp("powerline", "scale", 1.0)))
    report["counts"]["powerline"] = len(pl_inst)
    report["files"]["powerlines_csv"] = write_object_csv(
        pl_inst, os.path.join(out_dir, "powerlines.csv"))
    all_inst += pl_inst
    vlayers.append(("powerline", plines))

    ptowers = _load_osm_points(area, {"power": ["tower", "pole"]},
                               "powertowers", cache_dir=cache_dir)
    pt_inst = point_instances(ptowers, area, reg, kind="powertower",
                              prefab=_mp("powertower", "prefab", "PLACEHOLDER_POWER_TOWER"),
                              yaw_offset=float(_mp("powertower", "yaw_offset", 0.0)),
                              scale=float(_mp("powertower", "scale", 1.0)))
    report["counts"]["powertower"] = len(pt_inst)
    report["files"]["powertowers_csv"] = write_object_csv(
        pt_inst, os.path.join(out_dir, "powertowers.csv"))
    all_inst += pt_inst
    vlayers.append(("powertower", ptowers))

    report["files"]["vectors_geojson"] = write_vectors_geojson(
        vlayers, os.path.join(out_dir, "vectors.geojson"))
    report["files"]["mapping"] = write_mapping(
        mapping, os.path.join(out_dir, "prefab_mapping.json"))
    report["placeholders"] = sum(
        1 for it in all_inst if str(it["prefab"]).startswith("PLACEHOLDER"))

    c = report["counts"]
    print(f"  objects: {c['buildings']} buildings ({source}), "
          f"{c['fence']} fence + {c['wall']} wall + "
          f"{c['powerline']} power-line + {c['powertower']} tower stamps "
          f"-> {out_dir}")
    if report["placeholders"]:
        print(f"           edit {report['files']['mapping']} with real prefab GUIDs")
    return report
