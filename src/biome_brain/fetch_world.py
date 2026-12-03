"""Fetch mode — build a map for any place on Earth, GRM-style.

GameRealisticMap / ArmaRealMap build terrain from **NASA SRTM** elevation refined
with **OpenStreetMap** vectors (and Sentinel-2 for imagery). We mirror that here:

- Elevation: SRTM-derived global DEM, pulled **keyless** from the AWS "terrain
  tiles" open dataset (the same SRTM data NASA ships, mirrored without an
  Earthdata login). Mosaiced and reprojected to a local UTM grid.
- Vectors (roads / water / buildings): OpenStreetMap via Overpass — handled by
  the existing engine sources (set source=overpass), not here.
- Land cover ("what grows here"): ESA WorldCover (10 m, global, keyless), fetched
  here and fed to the existing WorldCover slot.

This is coarser than supplying your own lidar DEM and species data — SRTM is
~30 m and WorldCover is biome-level, not species. The GUI warns about that.

Downloads use a generic "biome-brain" User-Agent (no personal data) and land in
a cache dir; rasters are only read with rasterio, never executed.
"""

from __future__ import annotations

import math
import os
import shutil
import urllib.request

UA = "biome-brain"
TERRAIN_TILES = "https://s3.amazonaws.com/elevation-tiles-prod/geotiff/{z}/{x}/{y}.tif"
WORLDCOVER = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/"
              "v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif")
NODATA = -999999.0


def utm_epsg(lon: float, lat: float) -> int:
    """EPSG code of the UTM zone containing (lon, lat)."""
    zone = int((lon + 180.0) // 6) + 1
    return (32600 if lat >= 0 else 32700) + zone


def _deg2tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(max(-85.05, min(85.05, lat)))
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def _download(url: str, dest: str, timeout: int = 90) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def _geographic_bbox(lon: float, lat: float, size_m: float, epsg: int):
    """Return (utm_bounds, geo_bbox): the projected AOI square and the lon/lat
    envelope that covers it (with a small margin)."""
    from pyproj import Transformer
    fwd = Transformer.from_crs(4326, epsg, always_xy=True)
    inv = Transformer.from_crs(epsg, 4326, always_xy=True)
    cx, cy = fwd.transform(lon, lat)
    h = size_m / 2.0
    ub = (cx - h, cy - h, cx + h, cy + h)
    lons, lats = [], []
    for X, Y in ((ub[0], ub[1]), (ub[2], ub[1]), (ub[2], ub[3]), (ub[0], ub[3])):
        lo, la = inv.transform(X, Y)
        lons.append(lo); lats.append(la)
    mlon = (max(lons) - min(lons)) * 0.06 + 0.01
    mlat = (max(lats) - min(lats)) * 0.06 + 0.01
    geo = (min(lons) - mlon, min(lats) - mlat, max(lons) + mlon, max(lats) + mlat)
    return ub, geo


def _mosaic_tiles(paths: list[str]):
    import rasterio
    from rasterio.merge import merge as rio_merge
    srcs = [rasterio.open(p) for p in paths]
    try:
        arr, transform = rio_merge(srcs)
        crs = srcs[0].crs
        nod = srcs[0].nodata
    finally:
        for s in srcs:
            s.close()
    return arr, transform, crs, nod


def fetch_dem(lat: float, lon: float, size_m: float, cell_m: float,
              out_path: str, *, cache_dir: str, log=print) -> dict:
    """Fetch an SRTM-derived DEM for a `size_m` square centred on (lat, lon),
    reprojected to the local UTM grid at `cell_m`. Returns dict with path,
    bounds [e0,n0,e1,n1] (UTM), crs, width, height."""
    import numpy as np
    import rasterio
    from rasterio.transform import Affine
    from rasterio.warp import Resampling, reproject

    epsg = utm_epsg(lon, lat)
    ub, (w, s, e, n) = _geographic_bbox(lon, lat, size_m, epsg)

    # Pick the finest zoom whose tile count stays within budget (SRTM detail
    # caps out ~z13 anyway).
    os.makedirs(cache_dir, exist_ok=True)
    z, x0, y0, x1, y1 = 13, 0, 0, 0, 0
    for zz in range(13, 7, -1):
        x0, y0 = _deg2tile(w, n, zz)        # top-left (NW)
        x1, y1 = _deg2tile(e, s, zz)        # bottom-right (SE)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= 36:
            z = zz
            break
    tiles = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    log(f"  fetch  : SRTM elevation — {len(tiles)} tiles @ z{z} "
        f"(UTM {epsg}, {int(size_m)} m @ {cell_m:g} m)")

    paths = []
    for (x, y) in tiles:
        dest = os.path.join(cache_dir, f"terr_{z}_{x}_{y}.tif")
        if not os.path.exists(dest) or os.path.getsize(dest) == 0:
            _download(TERRAIN_TILES.format(z=z, x=x, y=y), dest)
        paths.append(dest)

    width = max(1, round(size_m / cell_m))
    height = width
    dst_tf = Affine.translation(ub[0], ub[3]) * Affine.scale(cell_m, -cell_m)
    dst = np.full((height, width), NODATA, dtype="float32")
    # Reproject each tile onto the UTM grid and fill in its valid pixels. Done
    # per tile (not via rio.merge, which mishandles the tiles' FLT_MIN nodata).
    for p in paths:
        with rasterio.open(p) as src:
            tmp = np.full((height, width), NODATA, dtype="float32")
            reproject(
                source=rasterio.band(src, 1), destination=tmp,
                src_transform=src.transform, src_crs=src.crs,
                dst_transform=dst_tf, dst_crs=f"EPSG:{epsg}",
                src_nodata=src.nodata, dst_nodata=NODATA,
                resampling=Resampling.bilinear)
        valid = tmp != NODATA
        dst[valid] = tmp[valid]

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    meta = dict(driver="GTiff", height=height, width=width, count=1, dtype="float32",
                crs=f"EPSG:{epsg}", transform=dst_tf, nodata=NODATA,
                compress="deflate", tiled=True)
    with rasterio.open(out_path, "w", **meta) as d:
        d.write(dst, 1)
    log(f"  fetch  : DEM -> {width}x{height} @ {cell_m:g} m")
    return {"path": out_path, "bounds": list(ub), "crs": f"EPSG:{epsg}",
            "width": width, "height": height}


def _wc_tile_name(lat_sw: int, lon_sw: int) -> str:
    ns = f"N{lat_sw:02d}" if lat_sw >= 0 else f"S{abs(lat_sw):02d}"
    ew = f"E{lon_sw:03d}" if lon_sw >= 0 else f"W{abs(lon_sw):03d}"
    return ns + ew


def fetch_worldcover(lat: float, lon: float, size_m: float, out_path: str, *,
                     cache_dir: str, log=print) -> str | None:
    """Fetch ESA WorldCover 10 m tiles (3°x3°) covering the AOI and mosaic them.
    Returns the mosaic path (native EPSG:4326), or None on failure. The existing
    WorldCover slot warps/remaps it onto the build grid."""
    try:
        epsg = utm_epsg(lon, lat)
        _, (w, s, e, n) = _geographic_bbox(lon, lat, size_m, epsg)
        os.makedirs(cache_dir, exist_ok=True)
        lat0 = int(math.floor(s / 3.0) * 3)
        lat1 = int(math.floor(n / 3.0) * 3)
        lon0 = int(math.floor(w / 3.0) * 3)
        lon1 = int(math.floor(e / 3.0) * 3)
        paths = []
        for la in range(lat0, lat1 + 1, 3):
            for lo in range(lon0, lon1 + 1, 3):
                name = _wc_tile_name(la, lo)
                dest = os.path.join(cache_dir, f"wc_{name}.tif")
                if not os.path.exists(dest) or os.path.getsize(dest) == 0:
                    try:
                        _download(WORLDCOVER.format(tile=name), dest)
                    except Exception:
                        # ocean-only tiles are absent; skip them
                        if os.path.exists(dest):
                            os.remove(dest)
                        continue
                paths.append(dest)
        if not paths:
            log("  fetch  : WorldCover — no land tiles for this area")
            return None
        import rasterio
        arr, tf, crs, nod = _mosaic_tiles(paths)
        meta = dict(driver="GTiff", height=arr.shape[1], width=arr.shape[2], count=1,
                    dtype="uint8", crs=crs, transform=tf, nodata=nod if nod is not None else 0,
                    compress="deflate", tiled=True)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with rasterio.open(out_path, "w", **meta) as d:
            d.write(arr[0], 1)
        log(f"  fetch  : WorldCover -> {len(paths)} tile(s)")
        return out_path
    except Exception as ex:
        log(f"  fetch  : WorldCover failed ({type(ex).__name__}: {ex})")
        return None
