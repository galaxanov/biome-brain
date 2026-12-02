"""`biome-brain inspect <path>` — report what a source file actually contains.

Phase 0 tool. Reads a raster (DEM / NAIP) or a vector (CALVEG) and prints the
facts the profile depends on: CRS, resolution, bounds, bands, no-data, and — for
a single-band DEM — an elevation + low-elevation histogram so the ocean
threshold is set from data, not a guess.
"""

from __future__ import annotations

import os

import numpy as np


RASTER_EXTS = {".tif", ".tiff", ".vrt", ".img", ".jp2", ".jp2"}
VECTOR_EXTS = {".gpkg", ".shp", ".geojson", ".json", ".gml", ".fgb"}


def inspect_path(path: str, max_size: int = 1024) -> None:
    ext = os.path.splitext(path)[1].lower()
    if ext in RASTER_EXTS:
        inspect_raster(path, max_size)
    elif ext in VECTOR_EXTS:
        inspect_vector(path)
    else:
        # Unknown extension: try raster, then vector.
        try:
            inspect_raster(path, max_size)
        except Exception:
            inspect_vector(path)


def _epsg(crs) -> str:
    if crs is None:
        return "None"
    code = crs.to_epsg()
    return f"EPSG:{code}" if code else crs.to_wkt()[:60] + "..."


def inspect_raster(path: str, max_size: int = 1024) -> None:
    import rasterio

    print(f"\n=== RASTER: {path} ===")
    with rasterio.open(path) as ds:
        res_x = abs(ds.transform.a)
        res_y = abs(ds.transform.e)
        b = ds.bounds
        print(f"  driver     : {ds.driver}")
        print(f"  crs        : {_epsg(ds.crs)}")
        print(f"  size       : {ds.width} x {ds.height} px")
        print(f"  resolution : {res_x:g} x {res_y:g} (map units/px)")
        print(f"  bounds     : [{b.left:.2f}, {b.bottom:.2f}, {b.right:.2f}, {b.top:.2f}]")
        print(f"  extent     : {(b.right - b.left) / 1000:.2f} x {(b.top - b.bottom) / 1000:.2f} km")
        print(f"  bands      : {ds.count}  dtype={ds.dtypes[0]}  nodata={ds.nodatavals[0]}")

        # Downsample-read band 1 for stats (decimated read is cheap even on 400 MB).
        scale = max(1, int(max(ds.width, ds.height) / max_size))
        out_h = max(1, ds.height // scale)
        out_w = max(1, ds.width // scale)
        arr = ds.read(1, out_shape=(out_h, out_w)).astype("float64")
        nodata = ds.nodatavals[0]

        valid = np.isfinite(arr)
        if nodata is not None:
            valid &= arr != nodata
        # FEMA lidar uses a large sentinel; drop absurd values defensively.
        valid &= np.abs(arr) < 1e6
        n_valid = int(valid.sum())
        n_total = arr.size
        print(f"  sampled    : {out_w} x {out_h} px (1/{scale}); valid={n_valid}/{n_total} "
              f"({100 * n_valid / n_total:.1f}%), nodata={100 * (1 - n_valid / n_total):.1f}%")

        if ds.count >= 4 and ds.dtypes[0] in ("uint8", "uint16"):
            print("  note       : 4+ band 8/16-bit -> looks like NAIP imagery "
                  "(red=band 1, nir=band 4 typical). Check the flight date in the filename/metadata.")

        if n_valid == 0:
            print("  !! no valid pixels sampled")
            return

        v = arr[valid]
        pcts = np.percentile(v, [2, 25, 50, 75, 98])
        print(f"  value stats: min={v.min():.2f} max={v.max():.2f} mean={v.mean():.2f}")
        print(f"  percentiles: p2={pcts[0]:.2f} p25={pcts[1]:.2f} p50={pcts[2]:.2f} "
              f"p75={pcts[3]:.2f} p98={pcts[4]:.2f}")

        # Only meaningful for an elevation band (single-band float DEM).
        if ds.count == 1 and "float" in ds.dtypes[0]:
            _coast_histogram(v)


def _coast_histogram(v: np.ndarray) -> None:
    """Low-elevation breakdown to set `terrain.ocean.max_elev_m` from data."""
    print("  --- low-elevation histogram (for the ocean threshold) ---")
    edges = [-1e9, -3, -1, 0, 0.5, 0.9, 1.5, 2.5, 5, 10, 1e9]
    labels = ["< -3", "-3..-1", "-1..0", "0..0.5", "0.5..0.9", "0.9..1.5",
              "1.5..2.5", "2.5..5", "5..10", "> 10"]
    counts, _ = np.histogram(v, bins=edges)
    total = counts.sum()
    for lab, c in zip(labels, counts):
        bar = "#" * int(40 * c / total) if total else ""
        print(f"    {lab:>9} m : {100 * c / total:5.1f}%  {bar}")
    near = int((v <= 2.5).sum())
    print(f"  near sea level (<= 2.5 m): {100 * near / v.size:.1f}% of valid pixels")
    print("  -> if a clear mass sits below ~1 m this tile reaches the shore; set "
          "ocean.max_elev_m at the gap. A land-only lidar tile shows few pixels < 0.")


def inspect_vector(path: str) -> None:
    import geopandas as gpd

    print(f"\n=== VECTOR: {path} ===")
    # Read a small sample first for speed; pyogrio supports max_features.
    try:
        gdf = gpd.read_file(path, max_features=5000, engine="pyogrio")
    except TypeError:
        gdf = gpd.read_file(path, rows=5000)

    print(f"  crs        : {_epsg(gdf.crs)}")
    print(f"  features   : {len(gdf)} (sampled; may be capped at 5000)")
    geom_types = gdf.geom_type.value_counts().to_dict()
    print(f"  geometry   : {geom_types}")
    b = gdf.total_bounds
    print(f"  bounds     : [{b[0]:.4f}, {b[1]:.4f}, {b[2]:.4f}, {b[3]:.4f}]")
    print(f"  columns    : {len(gdf.columns) - 1} attribute fields")
    for col in gdf.columns:
        if col == gdf.geometry.name:
            continue
        s = gdf[col]
        nun = s.nunique(dropna=True)
        samples = [str(x) for x in s.dropna().unique()[:6]]
        print(f"    - {col:<28} ({s.dtype}, {nun} distinct) e.g. {', '.join(samples)}")
    print("  -> set the CALVEG type/detail/cover field names in the profile from "
          "the columns above, and confirm the species codes.")
