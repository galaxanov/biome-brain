"""Water bodies, rivers, and named locations for a Reforger terrain.

Three more map inputs beyond vegetation and objects, all from OpenStreetMap,
all written in the same handoff folder as the object CSVs:

  * ``water.geojson``   — lake / reservoir / river-bank polygons (WGS84). Feed
    them to the map generator's water-surface step, or trace them in the World
    Editor. Each feature keeps ``name`` and ``kind``.
  * ``rivers.geojson``  — waterway centre-lines (river / stream / canal). Use
    them as river splines; ``kind`` tells the width class.
  * ``locations.geojson`` + ``locations.csv`` — named places and landmarks
    (town / hamlet / peak / bay / beach …) as points, with world X/Z/Y metres
    from the map's south-west corner, for map markers and location entities.

Biome Brain does not place water or markers itself — it feeds the tools that do.
World coordinates match objects.py: X=east, Z=north, origin at the SW corner,
Y a best-effort DEM sample.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import json
import math
import os

from . import osm
from .objects import _dem_height, \
    linear_instances, point_instances, write_object_csv

# Individual (non-forest) trees: a tree standing in a field, a row of trees.
TREE_POINT_TAGS = {"natural": "tree"}
TREE_ROW_TAGS = {"natural": "tree_row"}
DEFAULT_TREE_PREFAB = "PLACEHOLDER_TREE"
TREE_ROW_SPACING_M = 8.0

# Water-body polygons: lakes, reservoirs, river-banks.
WATER_POLY_TAGS = {"natural": "water", "water": True,
                   "landuse": ["reservoir", "basin"], "waterway": "riverbank"}
# Waterway centre-lines, finest-to-coarsest.
WATERWAY_TAGS = {"waterway": ["river", "stream", "canal", "ditch", "drain"]}
# Named places + natural landmarks worth a map marker.
PLACE_TAGS = {
    "place": ["city", "town", "village", "hamlet", "suburb", "locality",
              "isolated_dwelling", "neighbourhood"],
    "natural": ["peak", "bay", "cape", "beach", "spring", "hill", "ridge"],
}


# Geofabrik free-shapefile layers per OSM key, and the OSM key their `fclass`
# column stands for. Natural landmarks the extract has no class for (bay,
# cape, hill, ridge) and tree rows are simply absent from it.
_GF_LAYERS = {
    "waterway": [("gis_osm_waterways_*.shp", "waterway")],
    "place":    [("gis_osm_places_free_*.shp", "place"), ("gis_osm_places_a_*.shp", "place")],
    "natural":  [("gis_osm_natural_free_*.shp", "natural"), ("gis_osm_natural_a_*.shp", "natural")],
}
# water areas: fclass -> the OSM tags WATER_POLY_TAGS asks for
_GF_WATER = {"water": {"natural": "water"}, "reservoir": {"natural": "water", "landuse": "reservoir"},
             "river": {"natural": "water", "water": "river"}, "dock": {"natural": "water", "water": "dock"}}


def _geofabrik_features(area, tags: dict, shp_dir: str, keep_geom):
    """The OSM features for `tags` from a Geofabrik extract (the `gis_osm_*`
    shapefiles in shp_dir), with the OSM tag columns the Overpass reply has
    (`waterway`, `place`, `natural`, `water`, `landuse`). None when the extract
    cannot answer these tags."""
    import glob
    import geopandas as gpd
    import pandas as pd
    parts = []

    def read(pattern):
        hits = glob.glob(os.path.join(shp_dir, pattern))
        if not hits:
            return None
        g = osm.load_features_file(area, hits[0], keep_geom=None)
        if "fclass" not in g.columns:            # nothing in the window
            g = g.assign(fclass=pd.Series([], dtype=object))
        return g

    if tags == WATER_POLY_TAGS:
        g = read("gis_osm_water_a_*.shp")
        if g is None:
            return None
        g = g[g["fclass"].isin(list(_GF_WATER))].copy()
        for key in ("natural", "water", "landuse"):
            g[key] = [_GF_WATER[c].get(key) for c in g["fclass"]]
        parts.append(g)
    else:
        for key, want in tags.items():
            layers = _GF_LAYERS.get(key)
            if not layers:
                return None
            for pattern, col in layers:
                g = read(pattern)
                if g is None:
                    continue
                if want is not True:
                    g = g[g["fclass"].isin(want if isinstance(want, list) else [want])]
                g = g.copy()
                g[col] = g["fclass"]
                parts.append(g)
    if not parts:
        return None
    g = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)
    if keep_geom == "polygon":
        g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
    elif keep_geom == "line":
        g = g[g.geom_type.isin(["LineString", "MultiLineString"])]
    return g


def _fetch(area, tags, name, *, cache_dir=None, ttl_days=30.0, keep_geom=None, shp_dir=None):
    """OSM features for a tag filter: a fresh Overpass cache first (so a map
    built before keeps the same input), then the Geofabrik extract when the
    profile uses one (offline, no throttle), else live Overpass."""
    if shp_dir and not (cache_dir and osm._fresh(osm._cache_path(cache_dir, name, area, tags), ttl_days)):
        g = _geofabrik_features(area, tags, shp_dir, keep_geom)
        if g is not None:
            return g
    return osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                              ttl_days=ttl_days, keep_geom=keep_geom)


def _extract_dir(profile, area, cache_dir, debug=False):
    """The Geofabrik extract folder when sources.osm.source is geofabrik, else None."""
    src = ((getattr(profile, "sources", None) or {}).get("osm") or {}).get("source")
    if src != "geofabrik":
        return None
    try:
        from . import geofabrik
        return geofabrik.ensure_extract(area, cache_dir=cache_dir, debug=debug)
    except Exception as e:                     # no extract: Overpass as before
        print(f"  features: Geofabrik extract unavailable ({type(e).__name__}); using Overpass")
        return None


def _clean(v):
    """None for missing/NaN/blank; a trimmed string otherwise.

    geopandas fills absent OSM tags with float NaN, which is truthy — so every
    `if name` test must pass through here, or unnamed rows leak in as "nan"."""
    if v is None:
        return None
    try:
        import math
        if isinstance(v, float) and math.isnan(v):
            return None
    except Exception:
        pass
    s = str(v).strip()
    return s or None


def _col(gdf, col):
    """A column as a plain list (NaN/blank -> None), or Nones if it's absent."""
    if col in getattr(gdf, "columns", []):
        return [_clean(v) for v in gdf[col]]
    return [None] * len(gdf)


def _write_geojson(gdf, cols, path):
    """Write selected attribute columns + geometry as WGS84 GeoJSON."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import geopandas as gpd  # noqa: F401
    if gdf is None or len(gdf) == 0:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    g = gdf.to_crs("EPSG:4326").copy()
    keep = ["geometry"] + [c for c in cols if c in g.columns]
    g[keep].to_file(path, driver="GeoJSON")
    return path


def export_water(area, out_dir, *, cache_dir=None, ttl_days=30.0, debug=False,
                 dem=None, shp_dir=None, roads_layer=None):
    """Write water.geojson (polygons) + rivers.geojson (lines). Report dict.
    With `dem`, also rivers.layer (river splines) in the bundle folder above out_dir,
    passing under the roads of `roads_layer` (this build's roads.layer) through
    culverts."""
    rep = {"counts": {}, "files": {}}

    polys = _fetch(area, WATER_POLY_TAGS, "water_poly", cache_dir=cache_dir,
                   ttl_days=ttl_days, keep_geom="polygon", shp_dir=shp_dir)
    if polys is not None and len(polys):
        # a single 'kind' column from whichever water tag is set
        nat, wat, lu = _col(polys, "natural"), _col(polys, "water"), _col(polys, "landuse")
        polys = polys.copy()
        polys["kind"] = [
            ("reservoir" if (lu[i] in ("reservoir", "basin")) else
             (wat[i] if isinstance(wat[i], str) and wat[i] not in ("yes", "True") else
              (nat[i] if nat[i] else "water")))
            for i in range(len(polys))
        ]
    rep["counts"]["water_polygons"] = 0 if polys is None else len(polys)
    rep["files"]["water_geojson"] = _write_geojson(
        polys, ["name", "kind"], os.path.join(out_dir, "water.geojson"))

    lines = _fetch(area, WATERWAY_TAGS, "waterways", cache_dir=cache_dir,
                   ttl_days=ttl_days, keep_geom="line", shp_dir=shp_dir)
    if lines is not None and len(lines):
        lines = lines.copy()
        lines["kind"] = _col(lines, "waterway")
        from .shoreline import lines_to_sea
        lines = lines_to_sea(lines, area, dem)
    rep["counts"]["waterways"] = 0 if lines is None else len(lines)
    rep["files"]["rivers_geojson"] = _write_geojson(
        lines, ["name", "kind"], os.path.join(out_dir, "rivers.geojson"))
    if dem is not None:
        from .roadlayer import write_rivers_layer
        bundle = os.path.dirname(os.path.abspath(out_dir))
        rrep = write_rivers_layer(lines, area, dem, os.path.join(bundle, "rivers.layer"),
                                  debug=debug, carve_asc=os.path.join(bundle, "heightmap.asc"),
                                  rocks_csv=os.path.join(out_dir, "rocks.csv"),
                                  handoff=os.path.join(bundle, "handoff"),
                                  roads_layer=roads_layer)
        rep["counts"]["river_splines"] = rrep["counts"]["splines"]
        if "carve" in rrep:
            rep["counts"]["river_carved_cells"] = rrep["carve"]["cells"]
        for k in ("rocks", "riverbed_cells", "wet_stream_m"):
            if k in rrep["counts"]:
                rep["counts"][f"river_{k}"] = rrep["counts"][k]
        if "culverts" in rrep:
            rep["culverts"] = rrep["culverts"]
        if "rocks.csv" in rrep["files"]:
            rep["files"]["rocks_csv"] = rrep["files"]["rocks.csv"]
        rep["files"]["rivers_layer"] = rrep["files"]["rivers.layer"]
    return rep


def load_waters(area, profile, *, cache_dir=None, ttl_days=30.0, use_osm=True, debug=False):
    """The waterway lines and water areas of the map as one geometry in the
    grid CRS (empty when there are none), from the same sources as
    export_water (a fresh Overpass cache, the Geofabrik extract, live
    Overpass), without writing any file: for a build without the features
    export that still needs them (road-side fences). use_osm False: from a
    fresh cache only. False when they could not be loaded."""
    import shapely
    geoms = []
    for tags, name, keep in ((WATER_POLY_TAGS, "water_poly", "polygon"),
                             (WATERWAY_TAGS, "waterways", "line")):
        try:
            if use_osm:
                shp_dir = _extract_dir(profile, area, cache_dir, debug=debug)
                g = _fetch(area, tags, name, cache_dir=cache_dir, ttl_days=ttl_days,
                           keep_geom=keep, shp_dir=shp_dir)
            else:
                if not cache_dir:
                    return False
                path = osm._cache_path(cache_dir, name, area, tags)
                if osm._fresh(path, ttl_days):
                    import geopandas as gpd
                    g = osm._postprocess(gpd.read_file(path), area, keep)
                elif osm._fresh(path + ".none", ttl_days):
                    g = None
                else:
                    return False
        except Exception as e:
            if debug:
                print(f"  waters: {name} could not be loaded ({type(e).__name__}: {e})")
            return False
        if g is not None and len(g):
            geoms += [x for x in g.to_crs(area.crs).geometry if x is not None and not x.is_empty]
    return shapely.unary_union(geoms) if geoms else shapely.GeometryCollection()


def export_locations(reg, area, out_dir, *, cache_dir=None, ttl_days=30.0,
                     debug=False, shp_dir=None):
    """Write locations.geojson + locations.csv (named places / landmarks)."""
    rep = {"counts": {}, "files": {}}
    gdf = _fetch(area, PLACE_TAGS, "places", cache_dir=cache_dir,
                 ttl_days=ttl_days, keep_geom=None, shp_dir=shp_dir)

    rows = []            # (name, kind, world_x, world_z, world_y, point_wgs)
    if gdf is not None and len(gdf):
        names = _col(gdf, "name")
        place, nat = _col(gdf, "place"), _col(gdf, "natural")
        left, bottom, _r, _t = area.bounds
        geoms = list(gdf.geometry)
        for i, geom in enumerate(geoms):
            nm = names[i]
            if not nm or geom is None or geom.is_empty:
                continue            # a marker with no name is not useful
            kind = place[i] or nat[i] or "place"
            pt = geom if geom.geom_type == "Point" else geom.centroid
            x, z = pt.x - left, pt.y - bottom
            y = _dem_height(reg, area, pt.x, pt.y)
            rows.append((str(nm), str(kind), x, z, y, pt))

    rep["counts"]["locations"] = len(rows)

    # CSV: name,type,world_x,world_z,world_y
    csv_path = os.path.join(out_dir, "locations.csv")
    os.makedirs(out_dir, exist_ok=True)
    with open(csv_path, "w") as f:
        f.write("name,type,world_x,world_z,world_y\n")
        for nm, kind, x, z, y, _pt in rows:
            safe = nm.replace('"', "'")
            f.write(f'"{safe}",{kind},{x:.2f},{z:.2f},{y:.2f}\n')
    rep["files"]["locations_csv"] = csv_path

    # GeoJSON points in WGS84
    gj_path = os.path.join(out_dir, "locations.geojson")
    if rows:
        import geopandas as gpd
        pts = gpd.GeoDataFrame(
            {"name": [r[0] for r in rows], "kind": [r[1] for r in rows],
             "world_x": [round(r[2], 2) for r in rows],
             "world_z": [round(r[3], 2) for r in rows]},
            geometry=[r[5] for r in rows], crs=area.crs).to_crs("EPSG:4326")
        pts.to_file(gj_path, driver="GeoJSON")
    else:
        with open(gj_path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
    rep["files"]["locations_geojson"] = gj_path
    return rep


# --------------------------------------------------------------------------- #
# Lone trees — a tree standing in a field, not part of a forest polygon.
# --------------------------------------------------------------------------- #
def _woody_codes(biomes) -> set:
    """Biome codes that are forest/scrub (already covered by the density mask)."""
    from .enfusion import forest_type_for
    return {b.code for b in biomes if forest_type_for(b) is not None}


def _tree_type_codes(biomes) -> set:
    """Biome codes the forest generator fills with TREES (not scrub). Satellite
    crowns inside these are left to the generator so trees are not doubled."""
    from .enfusion import TREE_FOREST_TYPES, forest_type_for
    return {b.code for b in biomes if forest_type_for(b) in TREE_FOREST_TYPES}


def find_tree_crowns(ndvi, rgb, land, cell_m, *, exclude=None, ndvi_min=0.2,
                     dark_max=None, min_crown_m2=6.0, spacing_m=6.0,
                     contrast=10.0, context_m=12.0, core_margin=12.0):
    """Tree crowns seen from above: green (NDVI) AND dark (a crown and its shadow
    are darker than grass, scrub or pasture) AND darker than their own
    surroundings by `contrast` (a crown stands out; a uniformly dark marsh or
    wet hollow does not) AND on land (kills kelp and wet sand). NDVI alone
    cannot tell a cypress from a green meadow; brightness can.

    ndvi, land, exclude: HxW on one grid; rgb: HxWx3 uint8 on the same grid.
    dark_max: brightness (0-255 mean of R,G,B) a crown must stay under; None =
    the 10th percentile of vegetated land, clamped to 60..120 (Point Sur: 101).
    Big patches get one crown per `spacing_m`, centred where the canopy is
    deepest. Returns (rows, cols, radius_m) arrays."""
    import numpy as np
    from scipy import ndimage

    lum = rgb[..., :3].astype("float32").mean(-1)
    green = land & np.isfinite(ndvi) & (ndvi >= ndvi_min)
    if not green.any():
        return np.array([], int), np.array([], int), np.array([], "float32")
    if dark_max is None:
        dark_max = float(np.clip(np.percentile(lum[green], 10), 60.0, 120.0))
    crown = green & (lum < dark_max)
    if contrast > 0:
        around = ndimage.gaussian_filter(lum, context_m / cell_m)
        crown &= lum < around - contrast
    if exclude is not None:
        crown &= ~exclude
    # drop single-pixel speckle; on 2 m cells a 2x2 opening would take out every
    # crown under about 8 m, so there the min_crown_m2 test below does it
    if cell_m <= 1.0:
        crown = ndimage.binary_opening(crown, np.ones((2, 2), bool))
    lab, n = ndimage.label(crown, np.ones((3, 3), bool))
    if n == 0:
        return np.array([], int), np.array([], int), np.array([], "float32")
    sizes = np.bincount(lab.ravel()) * cell_m * cell_m
    keep = sizes >= min_crown_m2
    # a crown has a deep core (dense foliage + its own shadow); a marsh or a wet
    # hollow is evenly dark and never gets that dark (Point Sur: trees reach
    # 78-86, marsh bottoms out at 90 with dark_max 101)
    core = np.asarray(ndimage.minimum(lum, lab, np.arange(n + 1)))
    keep &= core < dark_max - core_margin
    keep[0] = False
    crown = keep[lab]
    depth = ndimage.gaussian_filter(ndimage.distance_transform_edt(crown), 1.0 / cell_m)
    win = max(3, int(round(spacing_m / cell_m)) | 1)
    peaks = (crown & (depth == ndimage.maximum_filter(depth, size=win))
             & (depth * cell_m >= 0.8))     # 0.8 m inside the crown
    # flat-topped maxima give a cluster of equal pixels: keep one per cluster
    plab, pn = ndimage.label(peaks, np.ones((3, 3), bool))
    if pn == 0:
        return np.array([], int), np.array([], int), np.array([], "float32")
    cent = ndimage.center_of_mass(peaks, plab, range(1, pn + 1))
    rows = np.array([int(round(r)) for r, _ in cent])
    cols = np.array([int(round(c)) for _, c in cent])
    radius = (depth[rows, cols] * cell_m).astype("float32")
    return rows, cols, radius


def crown_instances(rows, cols, radius, area, ground, *, prefab=DEFAULT_TREE_PREFAB,
                    seed=0):
    """Tree instances (World Editor CSV rows) from crown pixels: random yaw,
    scale from crown radius (a 3 m radius = 1.0)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    left, bottom, _r, _t = area.bounds
    out = []
    for r, c, rad in zip(rows, cols, radius):
        x, y = area.transform * (c + 0.5, r + 0.5)
        out.append({
            "prefab": prefab, "kind": "tree",
            "x": x - left, "z": y - bottom, "y": float(ground[r, c]),
            "yaw": float(rng.uniform(0, 360)),
            "scale": float(np.clip(rad / 3.0, 0.7, 1.4)),
        })
    return out


def detect_canopy_trees(ndvi, biome_id, area, reg, woody_codes, *,
                        prefab=DEFAULT_TREE_PREFAB, ndvi_min=0.45,
                        max_blob_m2=600.0, rgb=None, tree_codes=None):
    """Find trees in the satellite imagery and drop one tree per crown.

    With true colour (`rgb`, HxWx3 on the area grid) it finds crowns everywhere
    on land outside the biomes the forest generator fills with trees
    (`tree_codes`), see find_tree_crowns. Without colour it falls back to small
    high-NDVI blobs OUTSIDE mapped woodland (`woody_codes`), one tree each; big
    blobs are real forest -> skip.

    Needs an NDVI grid (satellite). Returns a list of placeable instances."""
    import numpy as np
    import rasterio.features
    import shapely
    from shapely.geometry import shape

    land = reg.get("land")
    if ndvi is None or biome_id is None:
        return []
    # no tree on a road: crowns overhanging one are real, their trunks are not
    bed = reg.get("road_bed")
    if bed is not None and bed.shape == ndvi.shape:
        from scipy import ndimage
        bed = ndimage.binary_dilation(np.asarray(bed, bool))
    else:
        bed = None
    if rgb is not None:
        lm = land if land is not None else np.ones(ndvi.shape, bool)
        excl = np.isin(biome_id, list(tree_codes)) if tree_codes else None
        if bed is not None:
            excl = bed if excl is None else excl | bed
        r, c, rad = find_tree_crowns(ndvi, rgb, lm, area.cell_m, exclude=excl)
        ground = reg.get("dem")
        if ground is None:
            ground = np.zeros(ndvi.shape, "float32")
        return crown_instances(r, c, rad, area, ground, prefab=prefab)
    hot = np.isfinite(ndvi) & (ndvi >= ndvi_min)
    if land is not None:
        hot &= land
    woody = np.isin(biome_id, list(woody_codes)) if woody_codes else np.zeros_like(hot)
    open_hot = hot & ~woody
    if bed is not None:
        open_hot &= ~bed
    if not open_hot.any():
        return []

    left, bottom, _r, _t = area.bounds
    out = []
    for geom, _ in rasterio.features.shapes(open_hot.astype("uint8"), mask=open_hot,
                                            transform=area.transform, connectivity=8):
        g = shapely.make_valid(shape(geom))
        if g.area > max_blob_m2:
            continue                       # a real stand of trees, not a lone one
        c = g.centroid
        out.append({
            "prefab": prefab, "kind": "tree",
            "x": c.x - left, "z": c.y - bottom,
            "y": _dem_height(reg, area, c.x, c.y),
            "yaw": 0.0, "scale": 1.0,
        })
    return out


TREE_MIN_GAP_M = 3.0      # a crown this close to a mapped tree is that tree
# Every lone tree is its own World Editor entity that every client loads on
# join. Crown detection on 2 m cells finds ~16,000 on the 20 km map; this caps
# the trees found for trees.csv (the mapped OSM trees all stay and count
# first, satellite crowns are thinned evenly to the room left). It is the
# default: a build passes its own cap, the scattered trees of the map's tree
# total (enfusion.lone_tree_cap: a tenth of the total, which is this number on
# a map without lidar, or the profile's output.scattered_trees).
LONE_TREE_MAX = 6_000


def cap_lone_trees(mapped: list, found: list, max_count: int = LONE_TREE_MAX):
    """(mapped, found) with `found` thinned so together they hold at most
    max_count trees. The mapped (OSM) trees always stay, also when they alone
    pass max_count (they count as lone trees and come out of the forests'
    share); the satellite crowns in `found` are thinned evenly (_thin) to the
    room left, none when there is no room."""
    return mapped, _thin(found, max(0, max_count - len(mapped)))


def drop_near(found, keep, min_gap_m=TREE_MIN_GAP_M):
    """`found` instances that are at least `min_gap_m` from every one in `keep`
    (x/z in the same local metres). Stops an imagery crown doubling a tree that
    is already mapped."""
    import numpy as np
    if not found or not keep:
        return list(found)
    pts = np.array([[t["x"], t["z"]] for t in keep], "float64")
    out = []
    for t in found:
        d2 = ((pts[:, 0] - t["x"]) ** 2 + (pts[:, 1] - t["z"]) ** 2).min()
        if d2 >= min_gap_m * min_gap_m:
            out.append(t)
    return out


def export_trees(reg, area, out_dir, *, profile=None, cache_dir=None, ttl_days=30.0,
                 ndvi=None, biome_id=None, prefab=DEFAULT_TREE_PREFAB, debug=False,
                 rgb=None, shp_dir=None, lidar=False, max_count=LONE_TREE_MAX):
    """Write trees.csv: individual trees from OSM, plus satellite-found lone trees.

    OSM `natural=tree` points and `natural=tree_row` lines are always used. When
    an NDVI grid is supplied, isolated canopy blobs in open ground are added too
    (a tree in the middle of a field that nobody mapped), as many as max_count
    leaves room for beside the mapped ones (which all stay). With `lidar` (the map has a lidar canopy) only the mapped
    trees are written here: the lone trees come from the lidar once the forest
    areas are known (bundle_trees.place_lidar_trees), outside them."""
    rep = {"counts": {}, "files": {}, "sources": {}}
    inst = []

    pts = _fetch(area, TREE_POINT_TAGS, "trees", cache_dir=cache_dir,
                 ttl_days=ttl_days, shp_dir=shp_dir)
    if pts is not None and len(pts):
        pts = pts[pts.geom_type == "Point"]
    osm_pt = point_instances(pts, area, reg, kind="tree", prefab=prefab)
    inst += osm_pt
    rep["sources"]["osm_points"] = len(osm_pt)

    rows = _fetch(area, TREE_ROW_TAGS, "tree_rows", cache_dir=cache_dir,
                  ttl_days=ttl_days, keep_geom="line", shp_dir=shp_dir)
    osm_row = linear_instances(rows, area, reg, kind="tree", prefab=prefab,
                               spacing=TREE_ROW_SPACING_M)
    inst += osm_row
    rep["sources"]["osm_rows"] = len(osm_row)

    canopy = []
    if ndvi is not None and biome_id is not None and not lidar:
        woody = _woody_codes(profile.biomes) if profile is not None else set()
        trees_only = _tree_type_codes(profile.biomes) if profile is not None else set()
        canopy = detect_canopy_trees(ndvi, biome_id, area, reg, woody, prefab=prefab,
                                     rgb=rgb, tree_codes=trees_only)
        canopy = drop_near(canopy, inst)
    n_found = len(canopy)
    inst, canopy = cap_lone_trees(inst, canopy, max_count)
    rep["sources"]["satellite_canopy"] = len(canopy)
    if len(canopy) < n_found:
        rep["sources"]["satellite_canopy_found"] = n_found

    # The mapped trees alone, so `biome-brain trees` can redo the imagery part
    # later without mistaking these crowns for mapped trees.
    rep["files"]["trees_osm_csv"] = write_object_csv(
        inst, os.path.join(out_dir, "trees_osm.csv"))
    inst = inst + canopy
    rep["counts"]["trees"] = len(inst)
    rep["files"]["trees_csv"] = write_object_csv(
        inst, os.path.join(out_dir, "trees.csv"))
    return rep


# Scrub bushes: Reforger's brushland generators scatter a few clumps per
# hectare, with pine and birch among them, so coastal scrub came out as bare
# ground under young trees. These are placed one by one instead.
# Spacing (metres between bushes) by density class 0..3.
SCRUB_SPACING_M = {0: 2.2, 1: 2.8, 2: 2.2, 3: 1.8}
SCRUB_MAX_SLOPE_DEG = 65.0       # steeper is bare cliff
# Every bush is its own World Editor entity. Big Sur village (a quarter of it
# chaparral) asked for 374,000 and Workbench ran out of memory past 125,000
# (27 GB). It caps every bush on a map (multiplayer servers hold each one):
# dunes and grassland get at most OPEN_GROUND_MAX_SHARE of it
# (OPEN_GROUND_STAND_SHARE with a lidar canopy, below), and the scrub fill
# takes the rest, widening its spacing evenly when it asks for more.
SCRUB_MAX_BUSHES = 40_000
OPEN_GROUND_MAX_SHARE = 0.10
# With a lidar canopy the open-ground bushes stand on the real shrub stands
# (stands.py), not on an even grid, and take this bigger share; the map's
# total stays SCRUB_MAX_BUSHES, so the scrub fill widens a little.
OPEN_GROUND_STAND_SHARE = 0.25
# Three bush looks, by share. Placeholders the Workbench plugin maps to Reforger
# shrubs (small grey willow, dog rose, raspberry) unless prefab_mapping.json says otherwise.
SCRUB_BUSHES = (("PLACEHOLDER_BUSH_A", 0.50), ("PLACEHOLDER_BUSH_B", 0.30),
                ("PLACEHOLDER_BUSH_C", 0.20))
# Chaparral is a closed thicket of head-high evergreen shrubs, so those biomes
# take Reforger's big mounded bushes (placeholders the plugin maps to wide grey
# willow, spreading juniper and hazel) rather than the small ones: at the same
# bush count a wide bush covers several times the ground. Coastal sage scrub is
# the same mounds at half size, but patchy, with dry grass between (scouting
# photos of the Big Sur coast), so it is spaced wider and leaves more of the
# bush budget to the chaparral. Style per biome key -> (looks, spacing by
# density class, size range); a map's mix of styles thins by one factor under
# SCRUB_MAX_BUSHES. Big Sur village: chaparral about 75% covered, coastal sage
# about a third.
CHAPARRAL_BUSHES = (("PLACEHOLDER_CHAPARRAL_A", 0.45), ("PLACEHOLDER_CHAPARRAL_B", 0.35),
                    ("PLACEHOLDER_CHAPARRAL_C", 0.20))
SCRUB_STYLES = {
    "chaparral": (CHAPARRAL_BUSHES, {0: 6.0, 1: 7.0, 2: 5.5, 3: 4.5}, (0.85, 1.25)),
    "coastal": (CHAPARRAL_BUSHES, {0: 5.0, 1: 5.8, 2: 4.6, 3: 4.0}, (0.5, 0.7)),
    "scrub": (SCRUB_BUSHES, SCRUB_SPACING_M, (0.8, 1.3)),
}


def scrub_style(key: str) -> str:
    """'chaparral', 'coastal' (coastal and north-coastal sage scrub) or 'scrub'
    (everything else: desert, sagebrush, krummholz keep the small bushes)."""
    k = (key or "").lower()
    if "chaparral" in k:
        return "chaparral"
    if "coastal" in k and "scrub" in k:
        return "coastal"
    return "scrub"


# Open ground is not bare either: low shrubs dot the vegetated dunes, and the odd
# coyote brush stands in coastal grassland. (spacing m, share of grid spots
# kept, size range)
DUNE_BUSHES = (7.0, 0.45, (0.5, 0.9))
GRASSLAND_BUSHES = (16.0, 0.35, (0.7, 1.1))


def _scrub_codes(biomes) -> dict:
    """{biome code: scrub style} for the scrub biomes."""
    from .enfusion import forest_type_for
    return {b.code: scrub_style(b.key) for b in biomes if forest_type_for(b) == "scrub"}


def _bush_ground(reg, mask):
    """mask limited to land, off cliffs (SCRUB_MAX_SLOPE_DEG) and off everything
    the understory is cleared from: roads, trails, building setbacks and water
    (understory_clear holds hard_clear plus the trails, which hard_clear lacks)."""
    import numpy as np
    land = reg.get("land")
    if land is not None:
        mask = mask & land
    slope = reg.get("slope_deg")
    if slope is not None:
        mask = mask & (np.nan_to_num(slope, nan=90.0) < SCRUB_MAX_SLOPE_DEG)
    for key in ("understory_clear", "hard_clear", "road_bed"):
        clear = reg.get(key)
        if clear is not None and clear.shape == mask.shape:
            mask = mask & ~clear.astype(bool)
    return mask


def _scatter(mask, spacing, area, reg, rng, *, keep=1.0, size=(0.8, 1.3), looks=SCRUB_BUSHES):
    """Bushes on a jittered grid `spacing` m apart over the True cells of `mask`,
    keeping that share of the grid spots. Random look (by `looks` share), yaw
    and size. World Editor CSV rows, in local metres (SW corner = 0,0)."""
    import numpy as np
    if not mask.any():
        return []
    cell = float(area.cell_m)
    h_m, w_m = area.rows * cell, area.cols * cell
    rr, cc = np.nonzero(mask)
    # local metres: x east from the west edge, z north from the south edge
    x0, x1 = cc.min() * cell, (cc.max() + 1) * cell
    z0, z1 = h_m - (rr.max() + 1) * cell, h_m - rr.min() * cell
    gx, gz = np.meshgrid(np.arange(x0 + spacing / 2, x1, spacing),
                         np.arange(z0 + spacing / 2, z1, spacing))
    px = gx.ravel() + rng.uniform(-0.4, 0.4, gx.size) * spacing
    pz = gz.ravel() + rng.uniform(-0.4, 0.4, gz.size) * spacing
    ok = (px >= 0) & (px < w_m) & (pz >= 0) & (pz < h_m) & (rng.random(gx.size) < keep)
    px, pz = px[ok], pz[ok]
    col = (px / cell).astype(int).clip(0, area.cols - 1)
    row = ((h_m - pz) / cell).astype(int).clip(0, area.rows - 1)
    on = mask[row, col]
    px, pz, row, col = px[on], pz[on], row[on], col[on]
    keys = [k for k, _ in looks]
    share = np.array([w for _, w in looks], "float64")
    look = rng.choice(len(keys), size=px.size, p=share / share.sum())
    yaw = rng.uniform(0, 360, px.size)
    scale = rng.uniform(size[0], size[1], px.size)
    ground = reg.get("dem")
    y = ground[row, col] if ground is not None else np.zeros(px.size)
    return [{"prefab": keys[look[i]], "kind": "scrub", "x": float(px[i]),
             "z": float(pz[i]), "y": float(y[i]), "yaw": float(yaw[i]),
             "scale": round(float(scale[i]), 2)} for i in range(px.size)]


# On a big map the bush budget spread evenly is no scrub at all: 30,000 on the 60
# km2 of scrub of the 20 km Point Sur map is one bush per 2,000 m2. Past this
# widening of the spacing the fill keeps it there and covers the scrub nearest
# the roads, trails and buildings instead, as far out as the budget reaches,
# with a ragged far edge. (The 5 km test window widens about 3.5 times.)
SCRUB_WIDEN_MAX = 4.0
SCRUB_EDGE_M = 60.0


def _distance_to_ways(reg, area, step_m=8.0):
    """(metres to the nearest road, trail or building on a grid of about
    `step_m`, cells of the map per cell of it), or None where nothing is mapped."""
    import numpy as np
    from scipy.ndimage import distance_transform_edt
    cell = float(area.cell_m)
    k = max(1, int(round(step_m / cell)))
    near = None
    for name in ("road_bed", "buildings"):
        m = reg.get(name)
        if m is None or not m.any():
            continue
        rows, cols = m.shape
        pad = np.zeros((-(-rows // k) * k, -(-cols // k) * k), bool)
        pad[:rows, :cols] = m
        small = pad.reshape(pad.shape[0] // k, k, pad.shape[1] // k, k).any((1, 3))
        near = small if near is None else near | small
    if near is None:
        return None
    return distance_transform_edt(~near, sampling=k * cell).astype("float32"), k


def scrub_instances(biome_id, density_class, area, reg, scrub_codes, *, seed=0,
                    max_count=SCRUB_MAX_BUSHES):
    """Bushes filling the scrub-biome cells in each biome's style (SCRUB_STYLES:
    looks, spacing by density class, size). `scrub_codes` maps biome code ->
    style (a plain set of codes means 'scrub'). Above max_count bushes every
    spacing grows by the same factor, so the fill thins evenly and density
    classes and styles keep their contrast; past SCRUB_WIDEN_MAX times it stops
    growing and the scrub nearest the roads, trails and buildings is filled
    (`reg` road_bed, buildings). Returns World Editor CSV rows."""
    import numpy as np
    if biome_id is None or not scrub_codes:
        return []
    if not isinstance(scrub_codes, dict):
        scrub_codes = {c: "scrub" for c in scrub_codes}
    parts = []                         # (mask, spacing, size, looks)
    for style in sorted(set(scrub_codes.values())):
        looks, spacing, size = SCRUB_STYLES[style]
        codes = [c for c, s in scrub_codes.items() if s == style]
        mask = _bush_ground(reg, np.isin(biome_id, codes))
        if not mask.any():
            continue
        if density_class is None:
            parts.append((mask, spacing[2], size, looks))
        else:
            parts += [(mask & (density_class == cls), sp, size, looks)
                      for cls, sp in spacing.items()]
    if not parts:
        return []
    cell2 = float(area.cell_m) ** 2
    # expected count: covered area / spacing^2 per part
    expect = sum(float(m.sum()) * cell2 / (sp * sp) for m, sp, _, _ in parts)
    grow = 1.0
    if max_count and expect > max_count:
        grow = math.sqrt(expect / max_count)
    ways = _distance_to_ways(reg, area) if grow > SCRUB_WIDEN_MAX else None
    if ways is not None:
        grow = SCRUB_WIDEN_MAX
    rng = np.random.default_rng(seed)
    out = []
    for m, sp, size, looks in parts:
        out += _scatter(m, sp * grow, area, reg, rng, size=size, looks=looks)
    if ways is not None and len(out) > max_count:
        dist, k = ways
        cell = float(area.cell_m) * k
        x, z = (np.array([r[a] for r in out]) for a in ("x", "z"))
        row = ((area.rows * float(area.cell_m) - z) / cell).astype(int).clip(0, dist.shape[0] - 1)
        col = (x / cell).astype(int).clip(0, dist.shape[1] - 1)
        far = dist[row, col] + rng.uniform(0, SCRUB_EDGE_M, len(out))
        out = [out[i] for i in np.sort(np.argsort(far, kind="stable")[:max_count])]
    if max_count and len(out) > max_count:   # jitter/edges can overshoot a little
        keep = np.sort(rng.choice(len(out), max_count, replace=False))
        out = [out[i] for i in keep]
    return out


def open_ground_instances(biome_id, area, reg, biomes, *, ndvi=None, seed=1,
                          dune_fields=None, canopy=None, max_count=0, stats=None,
                          sand=None):
    """Low bushes on vegetated dunes (enfusion.dune_mask) and single bushes
    across grass-kind biomes. Returns (dune rows, grass rows).

    With `canopy` (a lidar canopy-height raster, enfusion.canopy_path) they go
    on the shrub stands it shows (stands.shrub_stand_spots: a bush at each
    stand's top, more at a big stand's maxima, size and model by the canopy
    height); ground the raster does not survey keeps the even grid
    (DUNE_BUSHES, GRASSLAND_BUSHES), as does all of it without a raster. Past
    `max_count` (0: no limit) the stand bushes thin by stands.stand_priority:
    the tops of the dune stands, then of every stand of STAND_KEEP_M2 or more,
    then the other tops, then the other spots. `stats` (a dict) gets the counts.

    The grass of the profile's dune fields (enfusion.dune_field_masks) takes
    the dune scatter on its dune grass and no grass bushes at all, and the
    dune bushes inside a field are thinned so the two together are no more
    than the map had without the fields: the bushes move, none are added.
    `sand` (beach.sand_mask, profile output.beach) is open beach: no dune
    bushes on it."""
    from .enfusion import dune_field_masks
    if biome_id is None:
        return [], []
    field = dune_field_masks(biome_id, reg, area, biomes, dune_fields,
                             ndvi if ndvi is not None and ndvi.shape == biome_id.shape else None)
    dunes, grass = _open_ground_rows(biome_id, area, reg, biomes, ndvi, seed, field,
                                     canopy, max_count, stats, sand=sand)
    if not field:
        return dunes, grass
    d0, g0 = _open_ground_rows(biome_id, area, reg, biomes, ndvi, seed, {},
                               canopy, max_count, None, sand=sand)
    cell = float(area.cell_m)
    h_m = area.rows * cell

    def in_field(r):
        row = min(max(int((h_m - r["z"]) / cell), 0), area.rows - 1)
        col = min(max(int(r["x"] / cell), 0), area.cols - 1)
        return bool(field["field"][row, col])
    inside = [r for r in dunes if in_field(r)]
    outside = [r for r in dunes if not in_field(r)]
    room = len(d0) + len(g0) - len(outside) - len(grass)
    if room < 0:                       # the grid's jitter: never more than before
        grass, room = _thin(grass, len(grass) + room, seed=seed + 4), 0
    inside = _thin(inside, room, seed=seed + 3)
    if stats is not None:
        stats.update(field_bushes=len(inside))
    return outside + inside, grass


def _open_ground_rows(biome_id, area, reg, biomes, ndvi, seed, field,
                      canopy=None, max_count=0, stats=None, sand=None):
    """open_ground_instances' two scatters, with the dune-field masks `field`
    ({} for none): on the lidar shrub stands with `canopy`, else the grid."""
    import numpy as np
    from .enfusion import dune_mask
    rng = np.random.default_rng(seed)
    dune_ground = _bush_ground(reg, dune_mask(biome_id, reg, ndvi, field, sand=sand))
    grass_codes = [b.code for b in biomes if getattr(b, "kind", None) == "grass"]
    grassland = np.isin(biome_id, grass_codes)
    if field:
        grassland &= ~field["field"]
    grass_ground = _bush_ground(reg, grassland) & ~dune_ground
    if canopy is None or not hasattr(area, "transform"):
        sp, keep, size = DUNE_BUSHES
        dunes = _scatter(dune_ground, sp, area, reg, rng, keep=keep, size=size)
        sp, keep, size = GRASSLAND_BUSHES
        grass = _scatter(grass_ground, sp, area, reg, rng, keep=keep, size=size)
        if stats is not None:
            stats.update(grid_bushes=len(dunes) + len(grass))
        return dunes, grass
    from .stands import shrub_stand_spots, stand_look, stand_priority
    spots, seen = shrub_stand_spots(canopy, area, dune_ground | grass_ground)
    # ground without lidar: the grid, as before
    sp, keep, size = DUNE_BUSHES
    g_dunes = _scatter(dune_ground & ~seen, sp, area, reg, rng, keep=keep, size=size)
    sp, keep, size = GRASSLAND_BUSHES
    g_grass = _scatter(grass_ground & ~seen, sp, area, reg, rng, keep=keep, size=size)
    n_stands = len(np.unique(spots["stand"]))
    cell = float(area.cell_m)
    col = (spots["x"] / cell).astype(int).clip(0, area.cols - 1)
    row = ((area.rows * cell - spots["z"]) / cell).astype(int).clip(0, area.rows - 1)
    on_dune = dune_ground[row, col]
    # the few dune stands all keep their top (the dunes are what reads empty)
    prio = stand_priority(spots["rank"], spots["stand_m2"], rng,
                          first=on_dune & (spots["rank"] == 0))
    order = np.argsort(-prio, kind="stable")
    if max_count:
        order = order[:max(0, max_count - len(g_dunes) - len(g_grass))]
    order = np.sort(order)
    x, z, h = spots["x"][order], spots["z"][order], spots["height"][order]
    row, col, on_dune = row[order], col[order], on_dune[order]
    keys, scale = stand_look(h, rng)
    yaw = rng.uniform(0, 360, len(x))
    ground = reg.get("dem")
    y = ground[row, col] if ground is not None else np.zeros(len(x))
    dunes, grass = list(g_dunes), list(g_grass)
    for i in range(len(x)):
        (dunes if on_dune[i] else grass).append(
            {"prefab": keys[i], "kind": "scrub", "x": float(x[i]), "z": float(z[i]),
             "y": float(y[i]), "yaw": float(yaw[i]), "scale": float(scale[i])})
    if stats is not None:
        stats.update(lidar_stands=n_stands, stand_spots=int(len(spots["x"])),
                     stands_with_bush=int(len(np.unique(spots["stand"][order]))),
                     stand_bushes=int(len(x)), grid_bushes=len(g_dunes) + len(g_grass))
    return dunes, grass


def _thin(rows: list, count: int, seed: int = 2) -> list:
    """`count` of `rows`, picked evenly at random (all of them when fewer)."""
    import numpy as np
    if len(rows) <= count:
        return rows
    keep = np.sort(np.random.default_rng(seed).choice(len(rows), count, replace=False))
    return [rows[i] for i in keep]


def _gate_free_biome_id(profile, biome_id, ndvi, area):
    """biome_id as the NDVI rule alone would have opened the scrub (no lidar
    gate: imagery.open_scrub_to_grass on the gated grid opens what the gate
    kept), or None when no lidar gate applies to this profile."""
    from .enfusion import canopy_path
    img = (getattr(profile, "sources", None) or {}).get("imagery") or {}
    if (ndvi is None or getattr(ndvi, "shape", None) != getattr(biome_id, "shape", ())
            or not img.get("enabled")
            or not img.get("open_scrub_to") or img.get("open_lidar", True) is False
            or canopy_path(profile) is None):
        return None
    from .imagery import open_scrub_to_grass
    base, opened = open_scrub_to_grass(biome_id, ndvi, profile.biomes, img["open_scrub_to"],
                                       ndvi_max=img.get("open_ndvi_max", 0.15), cell_m=area.cell_m)
    return base if opened.any() else None


def _open_ground_capped(biome_id, area, reg, profile, ndvi, max_count, canopy=None,
                        stats=None, sand=None):
    """(dune rows, grass rows) of open_ground_instances, thinned to the open
    ground's share of max_count: OPEN_GROUND_STAND_SHARE with a lidar canopy
    (the bushes on the shrub stands), else OPEN_GROUND_MAX_SHARE. The dune
    fields' bushes and the stand bushes share it."""
    from .profile import dune_fields
    open_max = int(max_count * (OPEN_GROUND_STAND_SHARE if canopy else OPEN_GROUND_MAX_SHARE))
    dunes, grass = open_ground_instances(biome_id, area, reg, profile.biomes, ndvi=ndvi,
                                         dune_fields=dune_fields(getattr(profile, "output", None)),
                                         canopy=canopy, max_count=open_max, stats=stats,
                                         sand=sand)
    if len(dunes) + len(grass) > open_max:
        n_dunes = round(open_max * len(dunes) / (len(dunes) + len(grass)))
        dunes, grass = _thin(dunes, n_dunes), _thin(grass, open_max - n_dunes)
    return dunes, grass


def export_scrub(reg, area, out_dir, *, profile, biome_id, density_class=None,
                 avoid=None, ndvi=None, max_count=SCRUB_MAX_BUSHES, rgb=None) -> dict:
    """objects/scrub.csv: bushes filling the scrub biomes (scrub_instances), plus
    the dune and grassland scatter (open_ground_instances), kept clear of the
    trees in `avoid`. At most max_count bushes in all, the scrub fill first.
    The scrub the lidar gate kept (imagery.open_scrub_to_grass) adds no bush:
    the total stays at what the NDVI rule alone would have given. With the
    profile's output.beach, the bright beach sand gets no dune bushes
    (beach.sand_mask; `rgb`, the satellite colours on the grid).
    With a lidar canopy (and output.brush not off) the scrub's bushes stand on
    the shrub it shows instead, without a cap (brush.place)."""
    import numpy as np
    scrub, dunes, grass = [], [], []
    stats = {}
    sand = None
    if profile is not None and biome_id is not None:
        from .beach import beach_settings, sand_mask
        from .enfusion import canopy_path
        cfg = beach_settings(getattr(profile, "output", None))
        if cfg and ndvi is not None:
            sand = sand_mask(biome_id, reg, ndvi, cfg, rgb)
        canopy = canopy_path(profile)
        # the shrub the lidar shows on the scrub: crowns over it (brush.py), as
        # many as cover it, outside the bush cap; the rules below then fill only
        # the scrub no lidar surveyed
        brush, unseen = _brush_bushes(biome_id, area, reg, profile, out_dir, stats)
        dunes, grass = _open_ground_capped(biome_id, area, reg, profile, ndvi, max_count,
                                           canopy, stats, sand=sand)
        room = max_count - len(dunes) - len(grass)
        base = _gate_free_biome_id(profile, biome_id, ndvi, area) if unseen is None else None
        if base is not None:
            d0, g0 = _open_ground_capped(base, area, reg, profile, ndvi, max_count, canopy,
                                         sand=sand)
            s0 = scrub_instances(base, density_class, area, reg, _scrub_codes(profile.biomes),
                                 max_count=max_count - len(d0) - len(g0))
            room = min(room, len(s0) + len(d0) + len(g0) - len(dunes) - len(grass))
            del base, d0, g0, s0
        scrub = brush + scrub_instances(
            biome_id if unseen is None else np.where(unseen, biome_id, 0), density_class,
            area, reg, _scrub_codes(profile.biomes), max_count=max(room, 0))
        # every bush, before the trees clear their spots: the lidar tree step
        # (bundle_trees.place_lidar_trees) filters scrub.csv again from this
        write_object_csv(scrub + dunes + grass, os.path.join(out_dir, "scrub_all.csv"))
        scrub, dunes, grass = (drop_near(x, avoid or [], 2.5) for x in (scrub, dunes, grass))
    path = write_object_csv(scrub + dunes + grass, os.path.join(out_dir, "scrub.csv"))
    return {"counts": {"scrub_bushes": len(scrub), "dune_bushes": len(dunes),
                       "grassland_bushes": len(grass)},
            "files": {"scrub_csv": path}, "brush": stats.pop("brush", None), "open_ground": stats}


def _brush_bushes(biome_id, area, reg, profile, out_dir, stats):
    """(bush rows on the scrub's lidar shrub, scrub cells the lidar did not
    survey), or ([], None) without a lidar canopy or with output.brush off.
    The bundle's satellite map (out_dir's parent) chooses among the models."""
    import numpy as np
    from . import brush
    from .enfusion import canopy_path
    from .grasscolor import photo_grid
    cfg = brush.settings_for(profile)
    if cfg is None or not hasattr(area, "transform"):
        return [], None
    codes = list(_scrub_codes(profile.biomes))
    on_scrub = np.isin(biome_id, codes)
    everywhere = np.ones(biome_id.shape, bool)
    free = _bush_ground(reg, everywhere)
    for d in reg.get("notches") or ():         # the mouth and floor of a sea cave
        r0, r1, c0, c1 = d["window"]
        free[r0:r1, c0:c1] &= np.array([[v is None for v in q] for q in d["floor"]], bool)
    # wide crowns keep their edge off what the bushes' middles keep off
    blocked = ~_bush_ground({k: v for k, v in reg.items() if k != "slope_deg"}, free | on_scrub)
    rows, seen, rep = brush.place(canopy_path(profile), area, on_scrub & free, reg,
                                  photo=photo_grid(os.path.dirname(os.path.abspath(out_dir)), area),
                                  min_height_m=cfg["min_height_m"], blocked=blocked,
                                  passes=brush.PASSES[:cfg["passes"]])
    stats["brush"] = rep
    return rows, on_scrub & ~seen


def export_features(reg, area, profile, out_dir, *, cache_dir=None, debug=False,
                    ndvi=None, biome_id=None, rgb=None, density_class=None,
                    roads_layer=None):
    """Water + rivers + named locations + lone trees + scrub bushes into out_dir.

    Returns a combined report. `ndvi`/`biome_id` (optional) turn on the
    satellite tree detector on top of OSM trees; `rgb` (true colour on the
    same grid) lets it find every crown, not just small isolated blobs. A
    profile with a lidar canopy (sources.canopy) gets its lone trees from that
    instead, later, in enfusion.write_bundle_vegetation_outlines. With
    `roads_layer` (this build's roads.layer, written first) the rivers pass
    under its roads through culverts (roadlayer.CULVERT_MARGIN_M)."""
    from .enfusion import canopy_path, lone_tree_cap
    lidar = canopy_path(profile) is not None
    land = reg.get("land")
    max_trees = lone_tree_cap(profile, None if land is None else
                              float(land.sum()) * area.cell_m ** 2 / 1e6, list(area.bounds))
    os.makedirs(out_dir, exist_ok=True)
    shp_dir = _extract_dir(profile, area, cache_dir, debug=debug)
    water = export_water(area, out_dir, cache_dir=cache_dir, debug=debug,
                         dem=reg.get("dem"), shp_dir=shp_dir, roads_layer=roads_layer)
    locs = export_locations(reg, area, out_dir, cache_dir=cache_dir, debug=debug,
                            shp_dir=shp_dir)
    trees = export_trees(reg, area, out_dir, profile=profile, cache_dir=cache_dir,
                         shp_dir=shp_dir, lidar=lidar, max_count=max_trees,
                         ndvi=ndvi, biome_id=biome_id, debug=debug, rgb=rgb)
    from .bundle_trees import _read_rows
    scrub = export_scrub(reg, area, out_dir, profile=profile, biome_id=biome_id,
                         density_class=density_class, ndvi=ndvi, rgb=rgb,
                         avoid=_read_rows(trees["files"]["trees_csv"]))
    report = {"counts": {**water["counts"], **locs["counts"], **trees["counts"],
                         **scrub["counts"]},
              "files": {**water["files"], **locs["files"], **trees["files"],
                        **scrub["files"]},
              "tree_sources": trees["sources"], "open_ground": scrub.get("open_ground") or {}}
    if scrub.get("brush"):
        report["brush"] = scrub["brush"]
    if "culverts" in water:
        report["culverts"] = water["culverts"]
    c = report["counts"]
    ts = trees["sources"]
    print(f"  features: {c['water_polygons']} water + {c['waterways']} waterway "
          f"+ {c['locations']} named locations + {c['trees']} lone trees "
          f"(osm {ts['osm_points'] + ts['osm_rows']}, "
          + ("lidar crowns follow with the forests) " if lidar
             else f"sat {ts['satellite_canopy']}) ") +
          f"+ {c['scrub_bushes']} scrub / {c['dune_bushes']} dune / "
          f"{c['grassland_bushes']} grassland bushes -> {out_dir}")
    b = scrub.get("brush")
    if b:
        print(f"  brush: {b['bushes']:,} bushes over {b['shrub_ha']:g} ha of lidar shrub "
              f"({b['shrub_covered']:.0%} of it under a crown); the lower shrub is ground cover")
    og = scrub.get("open_ground") or {}
    if "lidar_stands" in og:
        print(f"  open-ground bushes on lidar shrub stands: {og['stand_bushes']} on "
              f"{og['stands_with_bush']} of {og['lidar_stands']} stands "
              f"({og['stand_spots']} spots), {og['grid_bushes']} on the grid where no lidar flew")
    return report
