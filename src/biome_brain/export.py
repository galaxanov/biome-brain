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
from .rio import write_gtiff, write_heightmap, write_png, write_registry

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
                        min_hole_m2, simplify_m, path, class_grid=None) -> dict:
    """Per-biome vegetation polygons (GeoJSON). When `class_grid` is given each
    biome is cut per density class (1 sparse, 2 medium, 3 dense) and every
    polygon carries `density_class`; otherwise one set per biome (class 0)."""
    import geopandas as gpd
    import rasterio.features
    import shapely
    from shapely.geometry import shape

    polys, props = [], []
    per_biome = {}
    for spec in biomes:
        code = spec.code
        base = (biome_id == code)
        if not base.any():
            per_biome[spec.key] = 0
            continue
        # one pass per density class, or a single pass (class 0) with no split
        classes = [1, 2, 3] if class_grid is not None else [0]
        n = 0
        for cls in classes:
            mask = base & (class_grid == cls) if class_grid is not None else base
            if not mask.any():
                continue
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
                                      "density_class": int(cls),
                                      "area_m2": round(p2.area, 1)})
                        n += 1
        per_biome[spec.key] = n

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if polys:
        gdf = gpd.GeoDataFrame(props, geometry=polys, crs=area.crs)
    else:
        gdf = gpd.GeoDataFrame({"id": [], "name": [], "biome_id": [], "kind": [],
                                "density_class": [], "area_m2": []},
                               geometry=[], crs=area.crs)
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


BUILDING_RGB = (214, 0, 255)   # vivid purple: building footprints, never a natural tone


def write_preview_png(dem, land, biome_id, colormap, cell_m, path, tint=0.5,
                      buildings=None):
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
    # building footprints last, as a solid overlay so they read on any biome.
    if buildings is not None and getattr(buildings, "any", lambda: False)():
        rgb[buildings] = np.array(BUILDING_RGB, "float32")
    write_png(path, rgb)


def export_phase1(reg, biome_id, zone, area: TerrainArea, profile, out_root,
                  density=None, density_class=None, heightmap_dem=None) -> dict:
    """Write the Phase-1 bundle. `heightmap_dem`, when given, is written as the
    Enfusion heightmap instead of ``reg["dem"]`` — the `run` pipeline passes the
    seabed-filled DEM here so the exported heightmap has a real sea floor, while
    the in-memory ``reg["dem"]`` keeps its flat ocean fill for the biome logic."""
    out_dir = os.path.join(out_root, profile.name)
    os.makedirs(out_dir, exist_ok=True)
    colormap = build_colormap(profile.biomes)

    write_biome_id_tif(biome_id, area, colormap, os.path.join(out_dir, "biome_id.tif"))
    write_gtiff(os.path.join(out_dir, "zone.tif"), zone, area, nodata=0, dtype="uint8")
    if density is not None:
        # Honor the declared nodata: off-biome / ocean cells (density_class 0, or
        # density 0 with no class grid) are written as -1.0, so a consumer can
        # tell "no biome" from a planted-but-zero cell instead of reading 0.0.
        dens_out = density.astype("float32").copy()
        nomask = (density_class == 0) if density_class is not None else (density <= 0)
        dens_out[nomask] = -1.0
        write_gtiff(os.path.join(out_dir, "density.tif"), dens_out,
                    area, nodata=-1.0, dtype="float32")
    if density_class is not None:
        write_gtiff(os.path.join(out_dir, "density_class.tif"),
                    density_class.astype("uint8"), area, nodata=0, dtype="uint8")

    geom = profile.geometry or {}
    out = (profile.output or {}).get("splines", {}) or {}
    per_biome = write_biome_splines(
        biome_id, area, profile.biomes,
        min_area_m2=out.get("min_area_m2", 200),
        min_hole_m2=geom.get("min_part_m2", 25),
        simplify_m=out.get("simplify_m", 1.5),
        path=os.path.join(out_dir, "splines", "biomes.geojson"),
        class_grid=density_class)

    write_preview_png(reg["dem"], reg["land"], biome_id, colormap, area.cell_m,
                      os.path.join(out_dir, "preview.png"),
                      buildings=reg.get("buildings"))

    # Enfusion heightmap: the terrain DEM as an Esri ASCII grid (World Editor
    # import), plus a GeoTIFF copy for GIS. One uniform grid, north-first rows.
    # Prefer the seabed-filled DEM (real sea floor) when the pipeline supplies it.
    hm_dem = reg["dem"] if heightmap_dem is None else heightmap_dem
    write_heightmap(hm_dem, area, os.path.join(out_dir, "heightmap.asc"),
                    tif_path=os.path.join(out_dir, "heightmap.tif"))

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
    if density_class is not None:
        planted = int((density_class > 0).sum())
        report["density"] = {
            "planted_cells": planted,
            "class_cells": {str(c): int((density_class == c).sum()) for c in (1, 2, 3)},
            "mean_factor": round(float(density[density_class > 0].mean()), 4) if planted else 0.0,
        }
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(report, f, indent=2)
    return report
