"""Raster IO helpers — read a DEM (optionally windowed) into a `TerrainArea`,
and write GeoTIFFs / PNGs on that grid. Heavy libs are imported lazily.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import numpy as np

from .area import TerrainArea

Registry = dict  # dict[str, np.ndarray]


def read_dem(path: str, window_bounds: tuple[float, float, float, float] | None = None,
             cell_m: float | None = None) -> tuple[TerrainArea, np.ndarray, float]:
    """Open a DEM, optionally clip to window_bounds (left,bottom,right,top in the
    DEM CRS), and return (area, dem_raw float32 with nodata preserved, nodata)."""
    import rasterio
    from rasterio.windows import from_bounds

    with rasterio.open(path) as ds:
        nodata = ds.nodata if ds.nodata is not None else -999999.0
        res = abs(ds.transform.a)
        if window_bounds is not None:
            win = from_bounds(*window_bounds, ds.transform).round_offsets().round_lengths()
            arr = ds.read(1, window=win, boundless=True, fill_value=nodata).astype("float32")
            transform = ds.window_transform(win)
        else:
            arr = ds.read(1).astype("float32")
            transform = ds.transform
        area = TerrainArea(crs=ds.crs, transform=transform, cell_m=cell_m or res,
                           rows=arr.shape[0], cols=arr.shape[1], nodata=float(nodata))
    return area, arr, float(nodata)


def base_profile(area: TerrainArea, dtype: str, nodata, count: int = 1,
                 compress: str = "deflate") -> dict:
    import rasterio  # noqa: F401  (ensures GDAL loaded)
    prof = dict(driver="GTiff", height=area.rows, width=area.cols, count=count,
                dtype=dtype, crs=area.crs, transform=area.transform,
                compress=compress, tiled=True, blockxsize=256, blockysize=256,
                BIGTIFF="IF_SAFER",
                # compress blocks on every core: same file, ~4x faster to write
                num_threads="ALL_CPUS")
    if nodata is not None:
        prof["nodata"] = nodata
    prof["predictor"] = 2 if dtype.startswith(("int", "uint")) else 3
    return prof


def write_gtiff(path: str, array: np.ndarray, area: TerrainArea, nodata=None,
                dtype: str | None = None, colormap: dict | None = None,
                compress: str = "deflate") -> None:
    import rasterio
    dtype = dtype or array.dtype.name
    prof = base_profile(area, dtype=dtype, nodata=nodata, compress=compress)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with rasterio.open(path, "w", **prof) as ds:
        ds.write(array.astype(dtype), 1)
        if colormap:
            ds.write_colormap(1, colormap)


@contextmanager
def open_png(path: str):
    """PIL.Image.open for a PNG this tool wrote. A big map's mask has more
    pixels than Pillow's decompression-bomb guard allows (it raises past
    179 million: 13,378 cells a side), which is meant for untrusted files."""
    from PIL import Image
    limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(path) as im:
            yield im
    finally:
        Image.MAX_IMAGE_PIXELS = limit


def write_png(path: str, rgb: np.ndarray) -> None:
    from PIL import Image
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"), "RGB").save(path)


def write_heightmap(dem: np.ndarray, area: TerrainArea, asc_path: str, *,
                    tif_path: str | None = None, nodata: float = -9999.0,
                    fmt: str = "%.2f") -> None:
    """Write the terrain DEM as an Esri ASCII grid (.asc) for Enfusion World
    Editor import, and optionally a GeoTIFF copy for GIS.

    The .asc is a uniform grid: one `cellsize`, a lower-left corner, and rows
    north-first (row 0 of the array is the top/north row, which Esri ASCII
    expects). Non-finite cells and the DEM's own nodata are written as `nodata`
    (default -9999, the value World Editor treats as empty)."""
    a = np.asarray(dem, dtype="float64").copy()
    bad = ~np.isfinite(a) | (a == area.nodata)
    a[bad] = nodata
    left, bottom, _right, _top = area.bounds
    nd = int(nodata) if float(nodata).is_integer() else nodata
    header = (f"ncols        {area.cols}\n"
              f"nrows        {area.rows}\n"
              f"xllcorner    {left:.4f}\n"
              f"yllcorner    {bottom:.4f}\n"
              f"cellsize     {area.cell_m:.6f}\n"
              f"NODATA_value {nd}\n")
    os.makedirs(os.path.dirname(os.path.abspath(asc_path)), exist_ok=True)
    with open(asc_path, "w") as f:
        f.write(header)
        np.savetxt(f, a, fmt=fmt)
    if tif_path is not None:
        write_gtiff(tif_path, np.asarray(dem, "float32"), area,
                    nodata=area.nodata, dtype="float32")


def write_asc_from_tif(tif_path: str, asc_path: str, *, nodata: float = -9999.0,
                       fmt: str = "%.2f", block_rows: int = 256) -> None:
    """Stream a heightmap GeoTIFF to an Esri ASCII grid, a strip of rows at a
    time, so a large run-full DEM converts without loading the whole array.
    The tif's own nodata and any NaN are written as `nodata`."""
    import rasterio
    from rasterio.windows import Window

    with rasterio.open(tif_path) as ds:
        src_nd = ds.nodata
        cell = abs(ds.transform.a)
        nd = int(nodata) if float(nodata).is_integer() else nodata
        header = (f"ncols        {ds.width}\n"
                  f"nrows        {ds.height}\n"
                  f"xllcorner    {ds.bounds.left:.4f}\n"
                  f"yllcorner    {ds.bounds.bottom:.4f}\n"
                  f"cellsize     {cell:.6f}\n"
                  f"NODATA_value {nd}\n")
        os.makedirs(os.path.dirname(os.path.abspath(asc_path)), exist_ok=True)
        with open(asc_path, "w") as f:
            f.write(header)
            for r0 in range(0, ds.height, block_rows):
                h = min(block_rows, ds.height - r0)
                block = ds.read(1, window=Window(0, r0, ds.width, h)).astype("float64")
                bad = ~np.isfinite(block)
                if src_nd is not None:
                    bad |= (block == src_nd)
                block[bad] = nodata
                np.savetxt(f, block, fmt=fmt)


def read_vector(src, area: TerrainArea, layer: str | None = None,
                bbox_pad_m: float = 0.0):
    """Read a vector source, clip to the grid bbox, reproject to the grid CRS,
    and repair geometries. `src` is a path or an existing GeoDataFrame.

    Clipping happens in the source CRS (cheap bbox filter via pyogrio) before the
    reprojection, so we never load the whole state. Returns a GeoDataFrame in
    `area.crs`; empty (not an error) if nothing falls in the window.
    """
    import geopandas as gpd
    from shapely import make_valid

    left, bottom, right, top = area.bounds
    if isinstance(src, gpd.GeoDataFrame):
        gdf = src.to_crs(area.crs)
        gdf = gdf.cx[left - bbox_pad_m:right + bbox_pad_m, bottom - bbox_pad_m:top + bbox_pad_m]
    else:
        # Transform the grid bbox into the source CRS to push the filter into the read.
        import rasterio
        src_crs = None
        try:
            import pyogrio
            info = pyogrio.read_info(src, layer=layer)
            src_crs = info.get("crs")
        except Exception:
            pass
        read_bbox = None
        if src_crs:
            from pyproj import Transformer
            t = Transformer.from_crs(area.crs, src_crs, always_xy=True)
            xs, ys = zip(*(t.transform(x, y) for x, y in
                          [(left, bottom), (right, bottom), (left, top), (right, top)]))
            pad = bbox_pad_m
            read_bbox = (min(xs), min(ys), max(xs), max(ys))
            # pad in source units is approximate; pad after reprojection instead
        gdf = gpd.read_file(src, layer=layer, bbox=read_bbox)
        if len(gdf):
            gdf = gdf.to_crs(area.crs)
            if bbox_pad_m:
                gdf = gdf.cx[left - bbox_pad_m:right + bbox_pad_m, bottom - bbox_pad_m:top + bbox_pad_m]
    if len(gdf):
        gdf = gdf.copy()
        gdf["geometry"] = gdf.geometry.apply(lambda g: make_valid(g) if g is not None and not g.is_valid else g)
        gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()]
    return gdf


def rasterize_field(gdf, area: TerrainArea, value_field: str, *, fill: int = 0,
                    dtype: str = "uint16", all_touched: bool = False) -> np.ndarray:
    """Burn an integer-coded field of a GeoDataFrame onto the grid.

    `value_field` must already hold small positive ints (0 = nothing). Later
    polygons in `gdf` order win on overlap (rasterio burns in sequence).
    """
    import rasterio.features as rf
    if gdf is None or len(gdf) == 0:
        return np.full(area.shape, fill, dtype=dtype)
    shapes = ((geom, int(val)) for geom, val in zip(gdf.geometry, gdf[value_field])
              if geom is not None and not geom.is_empty and int(val) != fill)
    out = rf.rasterize(shapes, out_shape=area.shape, transform=area.transform,
                       fill=fill, all_touched=all_touched, dtype=dtype)
    return out


def rasterize_mask(geoms, area: TerrainArea, *, buffer_m: float = 0.0,
                   all_touched: bool = True) -> np.ndarray:
    """Rasterize geometries (optionally buffered) to a boolean grid mask."""
    import rasterio.features as rf
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if buffer_m:
        geoms = [g.buffer(buffer_m) for g in geoms]
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return np.zeros(area.shape, dtype=bool)
    out = rf.rasterize(((g, 1) for g in geoms), out_shape=area.shape,
                       transform=area.transform, fill=0, all_touched=all_touched,
                       dtype="uint8")
    return out.astype(bool)


def write_registry(out_dir: str, reg: Registry, area: TerrainArea,
                   float_nodata: float = -999999.0) -> None:
    """Write every raster in the registry to <out_dir>/<key>.tif. Bool -> uint8
    (nodata 255); float -> float32 with ~land set to float_nodata."""
    os.makedirs(out_dir, exist_ok=True)
    land = reg.get("land")
    for key, arr in reg.items():
        if arr is None or not hasattr(arr, "dtype"):
            continue
        path = os.path.join(out_dir, f"{key}.tif")
        if arr.dtype == bool:
            write_gtiff(path, arr.astype("uint8"), area, nodata=255, dtype="uint8")
        elif np.issubdtype(arr.dtype, np.integer):
            write_gtiff(path, arr, area, nodata=0, dtype=arr.dtype.name)
        else:
            out = arr.astype("float32").copy()
            if land is not None:
                out[~land] = float_nodata
            write_gtiff(path, out, area, nodata=float_nodata, dtype="float32")
