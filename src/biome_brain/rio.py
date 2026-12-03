"""Raster IO helpers — read a DEM (optionally windowed) into a `TerrainArea`,
and write GeoTIFFs / PNGs on that grid. Heavy libs are imported lazily.
"""

from __future__ import annotations

import os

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
                BIGTIFF="IF_SAFER")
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


def write_png(path: str, rgb: np.ndarray) -> None:
    from PIL import Image
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"), "RGB").save(path)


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
