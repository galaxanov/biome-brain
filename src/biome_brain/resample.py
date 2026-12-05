"""Feature-preserving DEM downsample.

Plain bilinear averaging rounds off the terrain features that matter for play:
cliffs, ridges, river channels and road cuts. On a uniform grid you cannot keep
1 m on the cliffs and 2 m on the flats (one terrain = one cell size), but you
can choose each coarse cell so the sharp breaks survive.

A cliff/ridge/channel/cut is a sharp break in the elevation itself, so this is
driven by the DEM alone, with no vector layers: where a coarse cell spans a big
local height range, keep the extreme that carries the break; where it is flat,
use the plain average (identical to normal downsampling). The two are blended by
local relief, so flat ground is untouched and only the breaks stay crisp.

Result: a uniform 2 m heightmap (a quarter of 1 m data, lighter for a
multiplayer server's collision + pathfinding) that still holds near-1 m cliffs.
"""

from __future__ import annotations

import os


def feature_preserving_downsample(src_path: str, bounds, cell_m: float,
                                  out_path: str, *, lo_m: float = 1.0,
                                  hi_m: float = 6.0, log=print) -> str:
    """Crop `src_path` to `bounds` (its own CRS) and downsample to `cell_m`,
    preserving sharp terrain breaks. `lo_m`/`hi_m` are the local-relief band (in
    metres) over which a cell ramps from plain average (<= lo_m) to full
    break-preservation (>= hi_m). Returns out_path."""
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import Affine
    from rasterio.warp import reproject

    e0, n0, e1, n1 = (float(x) for x in bounds)
    w = max(1, round((e1 - e0) / cell_m))
    h = max(1, round((n1 - n0) / cell_m))

    with rasterio.open(src_path) as src:
        crs = src.crs
        src_res = min(abs(src.transform.a), abs(src.transform.e))
        nod = src.nodata if src.nodata is not None else -999999.0
        dst_tf = Affine.translation(e0, n1) * Affine.scale(cell_m, -cell_m)

        def _warp(resampling):
            out = np.full((h, w), nod, dtype="float32")
            reproject(source=rasterio.band(src, 1), destination=out,
                      src_transform=src.transform, src_crs=crs,
                      dst_transform=dst_tf, dst_crs=crs,
                      src_nodata=src.nodata, dst_nodata=nod,
                      resampling=resampling)
            return out

        mean = _warp(Resampling.average)
        # Not a real downsample (cell <= source): nothing to preserve, average is
        # already the right answer. Keep behaviour identical to a plain resample.
        if cell_m <= src_res * 1.25:
            dst = mean
        else:
            mn = _warp(Resampling.min)
            mx = _warp(Resampling.max)
            valid = (mean != nod) & (mn != nod) & (mx != nod)
            relief = np.where(valid, mx - mn, 0.0).astype("float32")
            # Keep whichever extreme sits further from the local mean: a cliff lip
            # stays a lip, a channel/cut floor stays a floor.
            up = (mx - mean) >= (mean - mn)
            edge = np.where(up, mx, mn).astype("float32")
            # Ramp average -> edge over the relief band, smoothed (smoothstep).
            denom = max(hi_m - lo_m, 1e-6)
            tt = np.clip((relief - lo_m) / denom, 0.0, 1.0).astype("float32")
            wt = (tt * tt * (3.0 - 2.0 * tt)).astype("float32")
            dst = np.where(valid, mean * (1.0 - wt) + edge * wt, mean).astype("float32")

        meta = dict(driver="GTiff", height=h, width=w, count=1, dtype="float32",
                    crs=crs, transform=dst_tf, nodata=nod, compress="deflate",
                    tiled=True)

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with rasterio.open(out_path, "w", **meta) as d:
        d.write(dst, 1)
    log(f"  resample: feature-preserving -> {w}x{h} @ {cell_m:g} m "
        f"(relief band {lo_m:g}..{hi_m:g} m)")
    return out_path
