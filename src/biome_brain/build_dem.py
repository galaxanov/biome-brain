"""Merge land lidar + bathymetry into one seamless topo-bathy DEM that imports
cleanly into Enfusion (via the tubalainen generator).

Land comes from the lidar (authoritative, 1 m). Ocean cells (lidar nodata) are
filled from bathymetry sources in priority order (best/finest first), each warped
onto the lidar grid. The result is fused, optionally blended across the shoreline
to kill the seam, depth-clamped so deep water does not waste vertical precision,
reprojected to the generator CRS, and written hole-free.

Generator / Enfusion contract (from the map project CLAUDE.md): single-band
Float32, EPSG:32610, metres, sea level 0 / sea floor negative, NO nodata,
extent = drawn area + margin. The local-dem branch keeps this sea floor.

This is the assembly half of the acquisition phase: `fetch` downloads the tiles,
`build-dem` fuses them.
"""

from __future__ import annotations

import os

import numpy as np

from . import downloads, rio
from .area import TerrainArea

# NOAA NCEI CUDEM 1/9 arc-second (~3.4 m) bathymetric-topographic mosaic for
# CONUS, a seamless land+seabed surface referenced to NAVD88 (EPSG:5498 =
# NAD83 + NAVD88 height), the same vertical datum as USGS 3DEP lidar. Read
# windowed over /vsicurl; the VRT points at per-tile COGs on S3, so GDAL fetches
# only the tiles overlapping the AOI. Coverage is survey-driven, so some remote
# coasts (e.g. Big Sur) have no tile here; callers fall back to GEBCO there.
CUDEM_NINTH_VRT = (
    "/vsicurl/https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/dem/"
    "NCEI_ninth_Topobathy_2014_8483/NCEI_ninth_Topobathy_2014_m8483_EPSG-4269.vrt"
)
_CUDEM_ENV = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                  CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.vrt",
                  GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1",
                  VSI_CACHE="TRUE")


def _grid_key(area: TerrainArea) -> str:
    import hashlib
    import json
    k = json.dumps({"b": [round(x, 1) for x in area.bounds],
                    "s": area.shape, "c": round(area.cell_m, 3)}, sort_keys=True)
    return hashlib.sha1(k.encode()).hexdigest()[:12]


CUDEM_BYTES_KM2 = 300_000       # what a window read moves: 3.4 m float cells, compressed


def _ask_cudem(area, src, vrt, cache_dir) -> None:
    """Consent for the part of the remote grid under the map (downloads.py)."""
    w, s, e, n = area.wgs84_bbox()
    b = src.bounds
    if not str(vrt).startswith("/vsicurl") or w > b[2] or e < b[0] or s > b[3] or n < b[1]:
        return
    km2 = area.rows * area.cols * area.cell_m ** 2 / 1e6
    downloads.ask("sea floor and shore heights (NOAA CUDEM)", vrt.replace("/vsicurl/", ""),
                  cache_dir, int(km2 * CUDEM_BYTES_KM2), window=True, about=True)


def fetch_cudem_grid(area: TerrainArea, *, cache_dir: str, vrt: str = CUDEM_NINTH_VRT,
                     log=print):
    """CUDEM 1/9 arc-sec topobathy (NAVD88 metres) warped to the area grid.

    Returns (values float32, valid mask), or (None, None) when CUDEM has no
    coverage over this AOI or the remote read fails — so a caller can fall back
    to GEBCO and an offline run degrades gracefully. Cached as cudem_<key>.tif.
    """
    import rasterio
    from rasterio.warp import Resampling, reproject

    cpath = os.path.join(cache_dir, f"cudem_{_grid_key(area)}.tif")
    if os.path.exists(cpath):
        with rasterio.open(cpath) as ds:
            a = ds.read(1).astype("float32")
            valid = np.isfinite(a) & (a != ds.nodata)
        return (a, valid) if valid.any() else (None, None)

    dst = np.full(area.shape, np.nan, dtype="float32")
    try:
        with rasterio.Env(**_CUDEM_ENV):
            with rasterio.open(vrt) as src:
                _ask_cudem(area, src, vrt, cache_dir)
                reproject(source=rasterio.band(src, 1), destination=dst,
                          src_transform=src.transform, src_crs=src.crs,
                          dst_transform=area.transform, dst_crs=area.crs,
                          src_nodata=src.nodata, dst_nodata=np.nan,
                          resampling=Resampling.bilinear)
    except Exception as e:                              # network / GDAL failure
        log(f"  cudem  : read failed ({type(e).__name__}); using GEBCO instead")
        return None, None
    valid = np.isfinite(dst)
    if not valid.any():
        return None, None                              # no CUDEM tile over AOI
    os.makedirs(cache_dir, exist_ok=True)
    out = np.where(valid, dst, -99999.0).astype("float32")
    rio.write_gtiff(cpath, out, area, nodata=-99999.0, dtype="float32")
    return dst.astype("float32"), valid


def _shelf_from_shore(out, ocean, treat, cell_m, *, slope=None, log=print):
    """Rebuild a coarse/flat seabed as a shelf that gets smoothly deeper from the
    beach, so there is no flat plateau and no sudden step.

    `ocean` is the full ocean mask (drives the distance-from-shore field and the
    deep-floor scale); `treat` is the subset of cells to rewrite (the coarse,
    non-CUDEM ocean). Depth at a cell = deep * (1 - exp(-distance / L)): 0 m at
    the beach, steepest there, easing toward the real deepest value offshore,
    then lightly smoothed inside the ocean. `slope` is the gradient at the beach
    (m per m); by default L = farthest-offshore distance / 4, so the shelf
    reaches ~98% of the deepest value at the far edge. (A straight ramp spread
    over the whole offshore distance left a near-flat shelf at the foot of
    coastal cliffs: ~1.6 m per 100 m at Point Sur.)"""
    from scipy.ndimage import distance_transform_edt, gaussian_filter
    dist = distance_transform_edt(ocean) * float(cell_m)      # metres from shore
    od = out[ocean]
    deep = float(np.percentile(od, 1)) if od.size else -20.0
    deep = min(deep, -1.0)                                     # at least 1 m deep
    max_dist = float(dist[ocean].max()) if ocean.any() else 0.0
    if slope is None:
        slope = (4.0 * abs(deep) / max_dist) if max_dist > 0 else 0.03
    slope = float(np.clip(slope, 0.005, 0.25))
    length = abs(deep) / slope                                 # e-folding distance
    ramp = (deep * -np.expm1(-dist / length)).astype("float32")
    res = out.copy()
    res[treat] = ramp[treat]
    # Light masked smoothing (ocean only) rounds the clip knee and the facets of
    # the distance transform, without bleeding land values into the seabed.
    sigma = max(1.0, 8.0 / float(cell_m))
    oc = ocean.astype("float32")
    num = gaussian_filter(np.where(ocean, res, 0.0).astype("float32"), sigma, mode="nearest")
    den = gaussian_filter(oc, sigma, mode="nearest")
    sm = np.where(den > 1e-6, num / np.clip(den, 1e-6, None), res).astype("float32")
    res[treat] = np.minimum(sm[treat], 0.0).astype("float32")
    log(f"  seafloor: smoothed {int(treat.sum())} coarse ocean cells into a "
        f"shelf deepening from the beach (slope {slope:.3f} at shore, "
        f"easing to {deep:.1f} m)")
    return res


def seabed_from_dem(area: TerrainArea, arr, nodata, *, ocean, cache_dir: str,
                    sea_level_m: float = 0.0, log=print,
                    gebco_fallback: bool = True, naturalize: bool = True,
                    shelf_slope: float | None = None):
    """Array-level sea floor: fill `ocean` cells of `arr` with a real seabed.

    This is the shared core of the file-based ``autofill_ocean_gebco`` and the
    ``run`` pipeline's heightmap export. ``ocean`` is the ocean mask to fill
    (the caller's authoritative mask: nodata-derived for the fetch path, the
    pipeline's land/ocean split for ``run``). CUDEM first (real survey where it
    exists), GEBCO for the rest, then a procedural shelf over the coarse cells.
    Returns ``(out float32, filled bool mask)``; caller writes/consumes `out`.
    No network when `ocean` is empty."""
    from rasterio.warp import transform as warp_transform
    from . import fetch_world as fw

    out = np.asarray(arr, dtype="float32").copy()
    filled = np.zeros(area.shape, dtype=bool)
    cudem_covered = np.zeros(area.shape, dtype=bool)
    ocean = np.asarray(ocean, dtype=bool).copy()
    if not ocean.any():
        return out, filled
    os.makedirs(cache_dir, exist_ok=True)
    nodata_mask = ~np.isfinite(arr) | (arr == nodata)

    # 1) CUDEM where surveyed. Re-derive the shoreline from CUDEM so the coast
    #    is crisp, not the coarse land/ocean mask's rounded edge.
    cv, cvalid = fetch_cudem_grid(area, cache_dir=cache_dir, log=log)
    if cv is not None:
        ocean = np.where(cvalid, cv < sea_level_m, ocean)
        use = ocean & cvalid
        out[use] = np.minimum(cv[use], 0.0).astype("float32")
        filled |= use
        cudem_covered = use
        # Fill any coastal nodata that CUDEM calls land with CUDEM's land value,
        # so re-drawing the shoreline leaves no hole where the land DEM was void.
        land_hole = nodata_mask & ~ocean & cvalid
        out[land_hole] = cv[land_hole].astype("float32")
        filled |= land_hole
        log(f"  seafloor: CUDEM filled {int(use.sum())} ocean cells (~3 m)")

    # 2) GEBCO for any ocean cell CUDEM did not cover.
    remaining = ocean & ~filled
    if gebco_fallback and remaining.any():
        left, bottom, right, top = area.bounds
        cx, cy = (left + right) / 2.0, (bottom + top) / 2.0
        lons, lats = warp_transform(area.crs, "EPSG:4326", [cx], [cy])
        size_m = max(right - left, top - bottom) * 1.1
        gebco_tif = os.path.join(cache_dir, "gebco_autofill.tif")
        log(f"  seafloor: GEBCO filling {int(remaining.sum())} remaining ocean "
            f"cells (coarse)")
        fw.fetch_dem(lats[0], lons[0], size_m, max(area.cell_m, 30.0), gebco_tif,
                     cache_dir=cache_dir, log=log)
        gv, gvalid = warp_to_grid(gebco_tif, area, resampling="bilinear")
        gfill = remaining & gvalid
        out[gfill] = np.minimum(gv[gfill], 0.0).astype("float32")
        filled |= gfill

    # 3) Naturalize the coarse (non-CUDEM) seabed into a gradual shelf, so the
    #    flat GEBCO/SRTM plateau and its sudden dropoff become a believable slope
    #    from the shore. CUDEM-covered cells already have a real shelf; skip them.
    treat = ocean & ~cudem_covered
    if naturalize and treat.any():
        out = _shelf_from_shore(out, ocean, treat, area.cell_m,
                                slope=shelf_slope, log=log)
        filled |= treat
    return out, filled


def autofill_ocean_gebco(dem_path: str, out_path: str, *, sea_level_m: float = 0.0,
                         cache_dir: str, log=print,
                         gebco_fallback: bool = True,
                         naturalize: bool = True,
                         shelf_slope: float | None = None) -> str:
    """Drop a real sea floor under a coastal land DEM that has no bathy tile.

    CUDEM first: NOAA 1/9 arc-sec topobathy (~3.4 m, NAVD88) where it is
    surveyed. It gives an accurate shoreline and a graded nearshore seabed, so
    where CUDEM is valid the ocean mask is re-derived from CUDEM (cell is ocean
    if CUDEM depth < sea level), sharpening the coarse coastline. GEBCO (~450 m,
    via terrain-tiles) fills any ocean cell CUDEM does not cover, so every ocean
    cell still gets a depth. All ocean cells are clamped to <= 0. Land untouched.

    Set gebco_fallback=False to overlay CUDEM only (for a DEM that already
    carries bathymetry, e.g. the fetch path's SRTM/GEBCO merge).

    No-op (returns dem_path, no network) when the DEM has no edge-connected
    ocean, so a fully inland map stays offline."""
    import rasterio                                    # noqa: F401 (GDAL)
    from .terrain import ocean_land_masks

    area, arr, nodata = rio.read_dem(dem_path)
    ocean, _land, _nd = ocean_land_masks(arr, nodata, area.cell_m,
                                         sea_level_m=sea_level_m)
    if not ocean.any():
        return dem_path                                # inland: nothing to fill

    out, filled = seabed_from_dem(area, arr, nodata, ocean=ocean,
                                  cache_dir=cache_dir, sea_level_m=sea_level_m,
                                  log=log, gebco_fallback=gebco_fallback,
                                  naturalize=naturalize, shelf_slope=shelf_slope)
    if not filled.any():
        return dem_path                                # nothing fillable found
    rio.write_gtiff(out_path, out, area, nodata=nodata, dtype="float32")
    return out_path


def warp_to_grid(src_path: str, area: TerrainArea, resampling: str = "bilinear"):
    """Reproject/resample a raster onto the target grid. Returns (values f32, valid mask)."""
    import rasterio
    from rasterio.warp import Resampling, reproject
    rs = getattr(Resampling, resampling)
    dst = np.full(area.shape, np.nan, dtype="float32")
    with rasterio.open(src_path) as src:
        reproject(
            source=rasterio.band(src, 1), destination=dst,
            src_transform=src.transform, src_crs=src.crs,
            dst_transform=area.transform, dst_crs=area.crs,
            src_nodata=src.nodata, dst_nodata=np.nan, resampling=rs,
        )
    # Guard against a source whose nodata tag was dropped (void fill leaks as depth):
    # no real elevation/depth is beyond +/-100 km. Does not catch a 0-fill (declare
    # nodata on the source for that); it catches float-max / large-sentinel fills.
    valid = np.isfinite(dst) & (np.abs(dst) < 1e5)
    return dst, valid


def _reproject_dem(array, area: TerrainArea, dst_crs: str):
    """Warp a filled DEM to dst_crs at the same resolution. Returns (new_area, new_array)."""
    import rasterio
    from rasterio.warp import Resampling, calculate_default_transform, reproject
    left, bottom, right, top = area.bounds
    transform, w, h = calculate_default_transform(
        area.crs, dst_crs, area.cols, area.rows, left, bottom, right, top,
        resolution=area.cell_m)
    dst = np.full((h, w), np.nan, dtype="float32")
    reproject(source=array, destination=dst,
              src_transform=area.transform, src_crs=area.crs,
              dst_transform=transform, dst_crs=dst_crs,
              src_nodata=None, dst_nodata=np.nan, resampling=Resampling.bilinear)
    new_area = TerrainArea(crs=rasterio.crs.CRS.from_string(dst_crs), transform=transform,
                           cell_m=area.cell_m, rows=h, cols=w, nodata=area.nodata)
    # fill any warp-edge NaN by nearest so the export is hole-free
    if not np.isfinite(dst).all():
        from scipy.ndimage import distance_transform_edt
        miss = ~np.isfinite(dst)
        ind = distance_transform_edt(miss, return_distances=False, return_indices=True)
        dst = dst[tuple(ind)]
    return new_area, dst.astype("float32")


def _blend_shoreline(out, land, cell_m, blend_m):
    """Feather the land/ocean transition so the coast descends smoothly (no wall).

    Replaces values within `blend_m` of the shoreline (either side) with a
    Gaussian-smoothed version, so lidar coast and coarse bathy meet continuously.
    """
    if not blend_m:
        return out
    from scipy.ndimage import binary_dilation, gaussian_filter
    sigma = max(1.0, blend_m / cell_m / 2.0)
    smooth = gaussian_filter(out, sigma=sigma, mode="nearest")
    # shoreline band = cells within blend_m of the land/ocean boundary
    r = int(round(blend_m / cell_m))
    struct = np.ones((3, 3), bool)
    grow_land = land.copy()
    grow_ocean = (~land).copy()
    for _ in range(r):
        grow_land = binary_dilation(grow_land, struct)
        grow_ocean = binary_dilation(grow_ocean, struct)
    # Only smooth the OCEAN side of the seam: this lifts the near-shore seabed
    # toward the coast (killing the cliff) without lowering land below sea level.
    band = grow_land & grow_ocean & (~land)
    res = out.copy()
    res[band] = smooth[band]
    return res


def _smooth_deep(out, land, cell_m, deep_m=100.0, ramp_m=None, sigma_m=None):
    """Reduce seabed detail below `deep_m` depth, ramped so there is no step at
    the contour. Full detail shallower than deep_m; blends to a Gaussian-smoothed
    seabed as it deepens (full smoothing by deep_m + ramp_m). Land is never
    touched (weight 0 on land and above sea level).

    Rationale: nearshore (dive depth) keeps 1 m detail; the deep abyss, where the
    source bathy is coarse anyway and players do not go, is simplified — smaller,
    smoother heightmap without losing the shallows."""
    from scipy.ndimage import gaussian_filter
    ramp_m = deep_m if ramp_m is None else ramp_m
    sigma_px = max(1.0, (sigma_m if sigma_m else max(4.0 * cell_m, 30.0)) / cell_m)
    depth = -out                                   # positive in the ocean
    ocean = (~land) & (out < 0.0)
    # Normalized (masked) smoothing over OCEAN cells only, so land and the sea
    # surface never bleed their values into the deep seabed (which would bias the
    # depth, not just the detail). den = fraction of the kernel that is ocean.
    oc = ocean.astype("float32")
    num = gaussian_filter(np.where(ocean, out, 0.0).astype("float32"), sigma_px, mode="nearest")
    den = gaussian_filter(oc, sigma_px, mode="nearest")
    smooth = np.where(den > 1e-6, num / np.clip(den, 1e-6, None), out).astype("float32")
    w = np.clip((depth - deep_m) / max(ramp_m, 1e-6), 0.0, 1.0).astype("float32")
    w[~ocean] = 0.0                                # never smooth land or the shallows/surface
    return (out * (1.0 - w) + smooth * w).astype("float32")


def merge_topobathy(land_path, bathy_paths, out_path, *, export_crs="EPSG:32610",
                    min_depth_m=None, blend_m=0.0, smooth_below_m=None,
                    smooth_ramp_m=None, smooth_sigma_m=None, report=True) -> dict:
    """Fuse a land DEM with bathymetry (priority order) into an Enfusion-ready DEM."""
    area, dem_raw, nodata = rio.read_dem(land_path)
    land = (dem_raw != nodata) & np.isfinite(dem_raw) & (np.abs(dem_raw) < 1e6)
    out = np.where(land, dem_raw, np.nan).astype("float32")
    ocean = ~land

    remaining = ocean.copy()
    sources_used = {}
    for bp in bathy_paths:
        if not remaining.any():
            break
        vals, valid = warp_to_grid(bp, area)
        fill = remaining & valid
        out[fill] = vals[fill]
        sources_used[os.path.basename(bp)] = int(fill.sum())
        remaining &= ~fill

    # Fill any ocean cell with no bathy coverage from the nearest WET (bathy-filled)
    # cell only — never from land, which would stamp a positive elevation into the
    # sea (a positive "sea floor" + a shoreline wall). Guaranteed <= 0.
    holes = int(remaining.sum())
    miss = ~np.isfinite(out)
    if miss.any():
        from scipy.ndimage import distance_transform_edt
        wet = np.isfinite(out) & ocean
        if wet.any():
            ind = distance_transform_edt(~wet, return_distances=False, return_indices=True)
            nearest = out[tuple(ind)]
            out[miss] = np.minimum(nearest[miss], 0.0)
        else:
            out[miss] = 0.0   # degenerate: no bathy covered any ocean -> flat sea surface

    # Clamp abyssal depth so deep water does not eat vertical precision near 0.
    if min_depth_m is not None:
        out = np.maximum(out, float(min_depth_m))

    # Reduce detail on the deep seabed (past `smooth_below_m` depth), ramped.
    if smooth_below_m is not None:
        out = _smooth_deep(out, land, area.cell_m, deep_m=float(smooth_below_m),
                           ramp_m=smooth_ramp_m, sigma_m=smooth_sigma_m)

    # Seam diagnostic BEFORE blend (first wet ring depth should be near 0).
    seam_before = _ring_depth(out, land)

    if blend_m:
        out = _blend_shoreline(out, land, area.cell_m, blend_m)
    seam_after = _ring_depth(out, land)

    # Reproject to the generator/Enfusion CRS.
    if export_crs and (area.crs.to_string() != export_crs and
                       f"EPSG:{area.crs.to_epsg()}" != export_crs):
        area, out = _reproject_dem(out, area, export_crs)

    rio.write_gtiff(out_path, out.astype("float32"), area, nodata=None, dtype="float32")

    rep = {"out": out_path, "export_crs": export_crs, "grid": repr(area),
           "land_cells": int(land.sum()), "ocean_cells": int(ocean.sum()),
           "holes_nearest_filled": holes, "sources_used": sources_used,
           "shoreline_ring_m": seam_after, "shoreline_ring_m_preblend": seam_before,
           "elev_min_m": round(float(out.min()), 1), "elev_max_m": round(float(out.max()), 1),
           "min_depth_clamp_m": min_depth_m, "blend_m": blend_m,
           "smooth_below_m": smooth_below_m}
    if report:
        print(f"  merged -> {out_path}  [{export_crs}, Float32, no nodata]")
        print(f"  land {rep['land_cells']} / ocean {rep['ocean_cells']} cells; "
              f"sources: {sources_used}; holes filled: {holes}")
        if seam_after:
            print(f"  shoreline ring depth: median {seam_after['median']} m, "
                  f"min {seam_after['min']} m (near 0 = clean seam; blend_m={blend_m})")
        print(f"  range {rep['elev_min_m']} .. {rep['elev_max_m']} m "
              "(sea level 0, floor negative)")
    return rep


def _ring_depth(out, land):
    from scipy.ndimage import binary_dilation
    ocean = ~land
    if not (ocean.any() and land.any()):
        return None
    ring = binary_dilation(land) & ocean
    if not ring.any():
        return None
    rv = out[ring]
    return {"cells": int(ring.sum()), "median": round(float(np.median(rv)), 2),
            "mean": round(float(rv.mean()), 2), "min": round(float(rv.min()), 2)}
