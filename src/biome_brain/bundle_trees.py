"""Re-place a built bundle's trees from satellite imagery, without re-running the
pipeline (no CALVEG or DEM sources needed).

Reads the bundle's own manifest.json (grid), heightmap.asc (ground and sea),
satellite_map.png (true colour) and handoff/biome_forests.geojson (forest
outlines), plus a NAIP NDVI grid: a GeoTIFF you pass, or fetched (and cached)
from Planetary Computer. Crowns come from features.find_tree_crowns.

objects/trees.csv becomes the OpenStreetMap trees (kept once in
objects/trees_osm.csv, so re-running never stacks satellite trees) plus one tree
per crown outside the outlines the forest generator fills with trees.
"""

from __future__ import annotations

import json
import os
import shutil

import numpy as np

from .area import TerrainArea
from .features import (DEFAULT_TREE_PREFAB, TREE_MIN_GAP_M, cap_lone_trees,
                       crown_instances, drop_near, find_tree_crowns)
from .objects import write_object_csv

from .enfusion import TREE_FOREST_TYPES


def bundle_area(manifest: dict) -> TerrainArea:
    import rasterio.crs
    from rasterio.transform import from_origin
    g = manifest["grid"]
    left, bottom, right, top = g["bounds"]
    cell = float(g["cell_m"])
    return TerrainArea(crs=rasterio.crs.CRS.from_user_input(manifest["crs"]),
                       transform=from_origin(left, top, cell, cell),
                       cell_m=cell, rows=int(g["rows"]), cols=int(g["cols"]))


def read_asc(path: str) -> np.ndarray:
    """Esri ASCII grid -> float32 array, north row first, NODATA -> NaN."""
    head = {}
    with open(path) as f:
        for _ in range(6):
            k, v = f.readline().split()
            head[k.lower()] = float(v)
        a = np.loadtxt(f, dtype="float32")
    nd = head.get("nodata_value")
    if nd is not None:
        a[a == nd] = np.nan
    return a


def _ndvi_from_file(path: str, area: TerrainArea) -> np.ndarray:
    import rasterio
    from rasterio.warp import Resampling, reproject
    out = np.full(area.shape, np.nan, "float32")
    with rasterio.open(path) as src:
        reproject(source=rasterio.band(src, 1), destination=out,
                  src_transform=src.transform, src_crs=src.crs,
                  dst_transform=area.transform, dst_crs=area.crs,
                  resampling=Resampling.bilinear, src_nodata=src.nodata,
                  dst_nodata=np.nan)
    out[out <= -1.5] = np.nan              # -9 sentinel of the NDVI cache
    return out


def _tree_outlines(bundle: str, area: TerrainArea) -> np.ndarray | None:
    """Raster of the outlines the forest generator fills with trees."""
    path = os.path.join(bundle, "handoff", "biome_forests.geojson")
    if not os.path.exists(path):
        return None
    import geopandas as gpd
    import rasterio.features
    gdf = gpd.read_file(path)
    if gdf.empty or "forest_type" not in gdf:
        return None
    gdf = gdf[gdf["forest_type"].isin(TREE_FOREST_TYPES)]
    if gdf.empty:
        return None
    if gdf.crs is None:
        gdf = gdf.set_crs(4326)
    gdf = gdf.to_crs(area.crs)
    return rasterio.features.rasterize(((g, 1) for g in gdf.geometry if g is not None),
                                       out_shape=area.shape, transform=area.transform,
                                       dtype="uint8").astype(bool)


def _road_mask(bundle: str, area: TerrainArea) -> np.ndarray | None:
    """Cells no tree may stand on: the painted road bed
    (handoff/surface_road_bed.png) grown by one cell, as features.py's
    detect_canopy_trees does, plus every road and trail of roads.layer at its
    highway width (roadlayer.road_corridors), in case the paint is missing."""
    from scipy import ndimage
    mask = None
    bed_png = os.path.join(bundle, "handoff", "surface_road_bed.png")
    if os.path.exists(bed_png):
        from PIL import Image
        bed = np.asarray(Image.open(bed_png).convert("L")) > 0
        if bed.shape == area.shape and bed.any():
            mask = ndimage.binary_dilation(bed)
    layer = os.path.join(bundle, "roads.layer")
    if os.path.exists(layer):
        import rasterio.features
        from rasterio.transform import from_origin
        from .roadlayer import road_corridors
        roads = road_corridors(layer, margin_m=0.0)
        if roads is not None and not roads.is_empty:
            # roads.layer is in local metres: SW corner = 0,0, Z north
            local = from_origin(0.0, area.rows * area.cell_m, area.cell_m, area.cell_m)
            r = rasterio.features.rasterize([(roads, 1)], out_shape=area.shape,
                                            transform=local, dtype="uint8",
                                            all_touched=True).astype(bool)
            mask = r if mask is None else mask | r
    return mask


def _read_rows(path: str) -> list[dict]:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line.startswith('"'):
                continue
            q = line.index('"', 1)
            v = line[q + 1:].split()
            rows.append({"prefab": line[1:q], "x": float(v[0]), "y": float(v[1]),
                         "z": float(v[2]), "yaw": float(v[3]),
                         "scale": float(v[6]) if len(v) > 6 else 1.0})
    return rows


def refresh_bundle_trees(bundle: str, *, ndvi_path: str | None = None,
                         cache_dir: str | None = None, year: int | None = None,
                         dark_max: float | None = None,
                         min_gap_m: float = TREE_MIN_GAP_M) -> dict:
    with open(os.path.join(bundle, "manifest.json")) as f:
        manifest = json.load(f)
    area = bundle_area(manifest)

    ground = read_asc(os.path.join(bundle, "heightmap.asc"))
    if ground.shape != area.shape:
        raise ValueError(f"heightmap.asc is {ground.shape}, manifest grid {area.shape}")
    sea = float(manifest.get("sea_level_m", 0.0))
    land = np.isfinite(ground) & (ground > sea + 0.5)

    from PIL import Image
    sat_path = os.path.join(bundle, "satellite_map.png")
    if not os.path.exists(sat_path):
        raise FileNotFoundError("no satellite_map.png in the bundle (needs imagery)")
    rgb = np.asarray(Image.open(sat_path).convert("RGB").resize(
        (area.cols, area.rows), Image.BOX))

    if ndvi_path:
        ndvi = _ndvi_from_file(ndvi_path, area)
    else:
        from .imagery import ndvi_grid
        ndvi = ndvi_grid(area, cache_dir=cache_dir or os.path.join(bundle, ".naip_cache"),
                         year=year)
        if ndvi is None:
            raise RuntimeError("could not read NAIP NDVI for this area (network?)")

    exclude = _tree_outlines(bundle, area)
    roads = _road_mask(bundle, area)
    if roads is not None:
        exclude = roads if exclude is None else exclude | roads
    rows, cols, radius = find_tree_crowns(ndvi, rgb, land, area.cell_m,
                                          exclude=exclude, dark_max=dark_max)

    obj = os.path.join(bundle, "objects")
    os.makedirs(obj, exist_ok=True)
    trees_csv = os.path.join(obj, "trees.csv")
    osm_csv = os.path.join(obj, "trees_osm.csv")
    if not os.path.exists(osm_csv):
        # Exports since this file was added always write it. An older bundle has
        # no trees_osm.csv; its trees.csv stands in for the mapped trees, once.
        if os.path.exists(trees_csv):
            shutil.copyfile(trees_csv, osm_csv)
        else:
            open(osm_csv, "w").close()
    osm = _read_rows(osm_csv)
    prefab = osm[0]["prefab"] if osm else DEFAULT_TREE_PREFAB

    found = crown_instances(rows, cols, radius, area, np.nan_to_num(ground), prefab=prefab)
    found = drop_near(found, osm, min_gap_m)
    osm, found = cap_lone_trees(osm, found)
    for t in osm:
        t.setdefault("kind", "tree")
    write_object_csv(osm + found, trees_csv)
    return {"osm": len(osm), "satellite": len(found), "total": len(osm) + len(found),
            "trees_csv": trees_csv}
