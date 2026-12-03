"""Phase-1 outputs: biome_id.tif (coloured), per-biome splines (GeoJSON), a
tinted-hillshade preview PNG, the derivative rasters, and report.json.

Spline CRS = the DEM CRS (EPSG:26910) so they overlay the DEM directly in QGIS.
The WGS84 handoff to the Reforger generator is a later phase.
"""

from __future__ import annotations

import json
import os

import numpy as np

from .area import TerrainArea
from .rio import write_gtiff, write_png, write_registry

# RGB per biome key; unknown keys fall back to grey.
BIOME_COLORS = {
    "redwood_canyon": (27, 94, 32),
    "cypress_bluff": (46, 139, 134),
    "chaparral": (201, 143, 74),
    "oak_woodland": (124, 152, 60),
    "coastal_scrub": (170, 162, 92),
    "grassland": (205, 203, 128),
}
OCEAN_RGB = (24, 52, 94)
_GREY = (150, 150, 150)


def build_colormap(biomes) -> dict:
    cmap = {0: (0, 0, 0, 0)}
    for spec in biomes:
        color = tuple(spec.color) if len(getattr(spec, "color", ()) or ()) == 3 \
            else BIOME_COLORS.get(spec.key, _GREY)
        r, g, b = color
        cmap[spec.code] = (int(r), int(g), int(b), 255)
    return cmap


def write_biome_id_tif(biome_id, area: TerrainArea, colormap, path) -> None:
    write_gtiff(path, biome_id.astype("uint8"), area, nodata=0, dtype="uint8",
                colormap=colormap)


def _polygon_parts(geom):
    from shapely.geometry import Polygon
    from shapely.geometry.base import BaseMultipartGeometry
    if geom.is_empty:
        return
    if isinstance(geom, Polygon):
        yield geom
    elif isinstance(geom, BaseMultipartGeometry):
        for g in geom.geoms:
            yield from _polygon_parts(g)


def _drop_small_holes(poly, min_hole_m2):
    from shapely.geometry import Polygon
    if not poly.interiors:
        return poly
    kept = [ring for ring in poly.interiors if Polygon(ring).area >= min_hole_m2]
    return Polygon(poly.exterior, kept)


def write_biome_splines(biome_id, area: TerrainArea, biomes, min_area_m2,
                        min_hole_m2, simplify_m, path) -> dict:
    import geopandas as gpd
    import rasterio.features
    import shapely
    from shapely.geometry import shape

    polys, props = [], []
    per_biome = {}
    for spec in biomes:
        code = spec.code
        mask = (biome_id == code)
        if not mask.any():
            per_biome[spec.key] = 0
            continue
        n = 0
        for geom, _ in rasterio.features.shapes(mask.astype("uint8"), mask=mask,
                                                transform=area.transform, connectivity=8):
            g = shapely.make_valid(shape(geom))
            for part in _polygon_parts(g):
                if part.area < min_area_m2:
                    continue
                part = _drop_small_holes(part, min_hole_m2)
                part = shapely.make_valid(part.simplify(simplify_m, preserve_topology=True))
                for p2 in _polygon_parts(part):
                    if p2.area < min_area_m2:
                        continue
                    polys.append(p2)
                    props.append({"id": len(polys) - 1, "name": spec.key,
                                  "biome_id": code, "kind": spec.kind,
                                  "area_m2": round(p2.area, 1)})
                    n += 1
        per_biome[spec.key] = n

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if polys:
        gdf = gpd.GeoDataFrame(props, geometry=polys, crs=area.crs)
    else:
        gdf = gpd.GeoDataFrame({"id": [], "name": [], "biome_id": [], "kind": [],
                                "area_m2": []}, geometry=[], crs=area.crs)
    gdf.to_file(path, driver="GeoJSON")
    return per_biome


def _hillshade(dem, land, cell_m, azimuth_deg=315.0, altitude_deg=45.0):
    f = np.where(land, dem, np.nan).astype("float32")
    med = np.nanmedian(f) if np.isfinite(f).any() else 0.0
    f = np.nan_to_num(f, nan=med)
    dz_drow, dz_dcol = np.gradient(f, cell_m)
    slope = np.arctan(np.hypot(dz_dcol, dz_drow))
    aspect = np.arctan2(-dz_dcol, dz_drow)
    alt, az = np.radians(altitude_deg), np.radians(azimuth_deg)
    hs = np.clip(np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect), 0, 1)
    return (hs * 255).astype("uint8")


def write_preview_png(dem, land, biome_id, colormap, cell_m, path, tint=0.5):
    gray = _hillshade(dem, land, cell_m)
    rgb = np.repeat(gray[..., None], 3, axis=2).astype("float32")
    for code, (r, g, b, _a) in colormap.items():
        if code == 0:
            continue
        m = (biome_id == code)
        rgb[m] = (1 - tint) * rgb[m] + tint * np.array([r, g, b], "float32")
    # biome 0: ocean/nodata is blue; excluded/non-biome LAND (urban, water,
    # barren CALVEG) stays hillshade grey, not sea.
    rgb[(biome_id == 0) & ~land] = np.array(OCEAN_RGB, "float32")
    write_png(path, rgb)


def export_phase1(reg, biome_id, zone, area: TerrainArea, profile, out_root) -> dict:
    out_dir = os.path.join(out_root, profile.name)
    os.makedirs(out_dir, exist_ok=True)
    colormap = build_colormap(profile.biomes)

    write_biome_id_tif(biome_id, area, colormap, os.path.join(out_dir, "biome_id.tif"))
    write_gtiff(os.path.join(out_dir, "zone.tif"), zone, area, nodata=0, dtype="uint8")

    geom = profile.geometry or {}
    out = (profile.output or {}).get("splines", {}) or {}
    per_biome = write_biome_splines(
        biome_id, area, profile.biomes,
        min_area_m2=out.get("min_area_m2", 200),
        min_hole_m2=geom.get("min_part_m2", 25),
        simplify_m=out.get("simplify_m", 1.5),
        path=os.path.join(out_dir, "splines", "biomes.geojson"))

    write_preview_png(reg["dem"], reg["land"], biome_id, colormap, area.cell_m,
                      os.path.join(out_dir, "preview.png"))

    write_registry(os.path.join(out_dir, "rasters"), reg, area)

    land = reg["land"]
    cell_a = area.cell_m ** 2
    biomes_rep = {}
    for spec in profile.biomes:
        cells = int((biome_id == spec.code).sum())
        biomes_rep[spec.key] = {"code": spec.code, "cells": cells,
                                "area_m2": round(cells * cell_a, 1),
                                "area_pct_land": round(100 * cells / max(1, land.sum()), 2),
                                "splines": per_biome.get(spec.key, 0)}
    report = {
        "profile": profile.name, "phase": 1, "crs": f"EPSG:{area.crs.to_epsg()}",
        "area": {"rows": area.rows, "cols": area.cols, "cell_m": area.cell_m,
                 "bounds": [round(b, 2) for b in area.bounds]},
        "land_cells": int(land.sum()), "ocean_cells": int(reg["ocean"].sum()),
        "biomes": biomes_rep,
    }
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(report, f, indent=2)
    return report
