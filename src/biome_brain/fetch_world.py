"""Fetch mode — build a map for any place on Earth, GRM-style.

GameRealisticMap / ArmaRealMap build terrain from **NASA SRTM** elevation refined
with **OpenStreetMap** vectors (and Sentinel-2 for imagery). We mirror that here:

- Elevation, US: USGS 3DEP lidar (1 m or 1/3 arc-second ~10 m), pulled keyless
  from The National Map and read window-by-window over HTTP. This matches the
  flagship lidar maps, with no manual download. See fetch_dem_3dep.
- Elevation, global fallback: SRTM-derived DEM, pulled keyless from the AWS
  "terrain tiles" open dataset (the same SRTM data NASA ships, mirrored without
  an Earthdata login). Mosaiced and reprojected to a local UTM grid. See
  fetch_dem. fetch_dem_auto picks 3DEP first (US), then SRTM.
- Vectors (roads / water / buildings): OpenStreetMap via Overpass — handled by
  the existing engine sources (set source=overpass), not here.
- Land cover ("what grows here"): ESA WorldCover (10 m, global, keyless), fetched
  here and fed to the existing WorldCover slot.

Land cover is still biome-level, not species: supply CALVEG for species detail.
Outside the US, elevation falls back to SRTM (~30 m). The GUI notes this.

Downloads use a generic "biome-brain" User-Agent (no personal data) and land in
a cache dir; rasters are only read with rasterio, never executed.
"""

from __future__ import annotations

import math
import os
import shutil
import urllib.request

from . import downloads, net

UA = "biome-brain"
TERRAIN_TILES = "https://s3.amazonaws.com/elevation-tiles-prod/geotiff/{z}/{x}/{y}.tif"
WORLDCOVER = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/"
              "v200/2021/map/ESA_WorldCover_10m_2021_v200_{tile}_Map.tif")
# USGS 3DEP lidar via The National Map Access API (keyless). Maps a source
# resolution in metres to its TNM dataset name.
TNM_API = "https://tnmaccess.nationalmap.gov/api/v1/products"
TNM_DATASETS = {
    1: "Digital Elevation Model (DEM) 1 meter",
    10: "National Elevation Dataset (NED) 1/3 arc-second",
}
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
    with net.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def _have(path: str) -> bool:
    return os.path.exists(path) and os.path.getsize(path) > 0


TERRAIN_TILE_BYTES = 500_000                    # one at z13, about
DEM_BYTES_KM2 = {1: 3_500_000, 10: 40_000}      # 3DEP, what a window read moves, about


def dem_bytes(urls, utm_bounds, res: int) -> int:
    """About how much reading `utm_bounds` from these 3DEP tiles moves. A 1 m
    tile is named after its 10 km square; surveys overlap."""
    import re
    e0, n0, e1, n1 = utm_bounds
    km2 = 0.0
    for u in urls:
        m = re.search(r"_x(\d+)y(\d+)_", u) if res == 1 else None
        if m:
            x, y = int(m[1]) * 1e4, int(m[2]) * 1e4          # its west and north edge
            km2 += max(0.0, min(e1, x + 1e4) - max(e0, x)) \
                * max(0.0, min(n1, y) - max(n0, y - 1e4)) / 1e6
        else:
            km2 += (e1 - e0) * (n1 - n0) / 1e6
    return int(km2 * DEM_BYTES_KM2.get(res, 0))


def terrain_tiles(geo):
    """(zoom, [(zoom, x, y), ...]) of the terrain tiles over a lon/lat box: the
    finest zoom whose tile count stays within budget (SRTM detail caps out
    ~z13 anyway)."""
    w, s, e, n = geo
    z, x0, y0, x1, y1 = 13, 0, 0, 0, 0
    for zz in range(13, 7, -1):
        x0, y0 = _deg2tile(w, n, zz)        # top-left (NW)
        x1, y1 = _deg2tile(e, s, zz)        # bottom-right (SE)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= 36:
            z = zz
            break
    return z, [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def terrain_name(z: int, x: int, y: int) -> str:
    return f"terr_{z}_{x}_{y}.tif"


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

    os.makedirs(cache_dir, exist_ok=True)
    z, tiles = terrain_tiles((w, s, e, n))
    log(f"  fetch  : SRTM elevation, {len(tiles)} tiles @ z{z} "
        f"(UTM {epsg}, {int(size_m)} m @ {cell_m:g} m)")

    paths = []
    need = sum(not _have(os.path.join(cache_dir, f"terr_{z}_{x}_{y}.tif")) for z, x, y in tiles)
    if need:
        downloads.ask(f"{need} terrain tiles (30 m heights)", TERRAIN_TILES.split("/{z}")[0],
                      cache_dir, need * TERRAIN_TILE_BYTES, about=True)
    for (_z, x, y) in tiles:
        dest = os.path.join(cache_dir, terrain_name(z, x, y))
        if not _have(dest):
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
            "width": width, "height": height, "source": "srtm-30m"}


def _tnm_dem_urls(geo_bbox, res: int, *, log=print, timeout: int = 30) -> list[str]:
    """Query The National Map for 3DEP GeoTIFF tiles covering `geo_bbox`
    (w, s, e, n in lon/lat) at the given source resolution. Returns a list of
    `.tif` download URLs (empty outside US coverage or on any error)."""
    import json as _json
    from urllib.parse import urlencode
    ds = TNM_DATASETS.get(res)
    if not ds:
        return []
    w, s, e, n = geo_bbox
    q = urlencode({"datasets": ds,
                   "bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}",
                   "prodFormats": "GeoTIFF", "outputFormat": "JSON", "max": 50})
    try:
        req = urllib.request.Request(f"{TNM_API}?{q}", headers={"User-Agent": UA})
        with net.urlopen(req, timeout=timeout) as r:
            data = _json.loads(r.read().decode("utf-8", "replace"))
    except Exception as ex:
        log(f"  fetch  : TNM query failed ({type(ex).__name__}: {ex})")
        return []
    urls = []
    for it in (data.get("items") or []):
        u = (it.get("downloadURL") or "").strip()
        if u.lower().endswith(".tif"):
            urls.append(u)
    return urls


def fetch_dem_3dep(lat: float, lon: float, size_m: float, cell_m: float,
                   out_path: str, *, cache_dir: str, res: int = 1,
                   log=print) -> dict | None:
    """Fetch a USGS 3DEP lidar DEM (res = 1 or 10 m) for a `size_m` square
    centred on (lat, lon), reprojected to the local UTM grid at `cell_m`. US
    coverage only. Reads each source tile window-by-window over HTTP (COG), so
    no whole-tile download. Returns the same dict as fetch_dem, or None when
    3DEP has no usable tiles for the area (caller falls back to SRTM)."""
    import numpy as np
    import rasterio
    from rasterio.transform import Affine
    from rasterio.warp import Resampling, reproject, transform_bounds
    from rasterio.windows import from_bounds as win_from_bounds

    epsg = utm_epsg(lon, lat)
    ub, geo = _geographic_bbox(lon, lat, size_m, epsg)
    urls = _tnm_dem_urls(geo, res, log=log)
    if not urls:
        return None
    MAXT = 24
    if len(urls) > MAXT:
        log(f"  fetch  : 3DEP {res} m: {len(urls)} tiles cover the AOI; using first {MAXT}")
        urls = urls[:MAXT]
    log(f"  fetch  : USGS 3DEP {res} m lidar, {len(urls)} tile(s) "
        f"(UTM {epsg}, {int(size_m)} m @ {cell_m:g} m)")

    downloads.ask(f"ground heights (USGS lidar, {res} m)", urls[0].rsplit("/", 1)[0],
                  os.path.dirname(out_path), dem_bytes(urls, ub, res), window=True, about=True)

    width = height = max(1, round(size_m / cell_m))
    dst_tf = Affine.translation(ub[0], ub[3]) * Affine.scale(cell_m, -cell_m)
    dst = np.full((height, width), NODATA, dtype="float32")
    os.makedirs(cache_dir, exist_ok=True)

    env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                       CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif", VSI_CACHE="TRUE")
    used = 0
    with env:
        for u in urls:
            try:
                with rasterio.open("/vsicurl/" + u) as src:
                    src_nd = src.nodata if src.nodata is not None else NODATA
                    sb = transform_bounds(f"EPSG:{epsg}", src.crs, *ub, densify_pts=21)
                    win = win_from_bounds(sb[0], sb[1], sb[2], sb[3], src.transform)
                    win = win.round_offsets().round_lengths()
                    if win.width <= 0 or win.height <= 0:
                        continue
                    arr = src.read(1, window=win, boundless=True,
                                   fill_value=src_nd).astype("float32")
                    tmp = np.full((height, width), NODATA, dtype="float32")
                    reproject(source=arr, destination=tmp,
                              src_transform=src.window_transform(win), src_crs=src.crs,
                              dst_transform=dst_tf, dst_crs=f"EPSG:{epsg}",
                              src_nodata=src_nd, dst_nodata=NODATA,
                              resampling=Resampling.bilinear)
            except Exception as ex:
                log(f"  fetch  : 3DEP tile skipped ({type(ex).__name__})")
                continue
            valid = tmp != NODATA
            dst[valid] = tmp[valid]
            used += 1
    if used == 0 or not bool(np.any(dst != NODATA)):
        log("  fetch  : 3DEP returned no usable pixels; falling back")
        return None

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    meta = dict(driver="GTiff", height=height, width=width, count=1, dtype="float32",
                crs=f"EPSG:{epsg}", transform=dst_tf, nodata=NODATA,
                compress="deflate", tiled=True)
    with rasterio.open(out_path, "w", **meta) as d:
        d.write(dst, 1)
    log(f"  fetch  : DEM (3DEP {res} m) -> {width}x{height} @ {cell_m:g} m")
    return {"path": out_path, "bounds": list(ub), "crs": f"EPSG:{epsg}",
            "width": width, "height": height, "source": f"3dep-{res}m"}


def fetch_dem_auto(lat: float, lon: float, size_m: float, cell_m: float,
                   out_path: str, *, cache_dir: str, res="auto", log=print) -> dict:
    """Pick the best elevation source and return a DEM dict (always succeeds via
    the SRTM fallback). `res`: 1 or 10 forces USGS 3DEP lidar (US); 30 forces
    SRTM; "auto" (default) tries 1 m, then 10 m, then SRTM."""
    try:
        r = int(res)
    except (TypeError, ValueError):
        r = None                     # "auto" or anything unrecognised
    order = {1: [1], 10: [10], 30: []}.get(r, [1, 10])
    for rr in order:
        try:
            info = fetch_dem_3dep(lat, lon, size_m, cell_m, out_path,
                                  cache_dir=cache_dir, res=rr, log=log)
        except Exception as ex:
            log(f"  fetch  : 3DEP {rr} m failed ({type(ex).__name__}: {ex})")
            info = None
        if info:
            return info
    return fetch_dem(lat, lon, size_m, cell_m, out_path, cache_dir=cache_dir, log=log)


def fill_ocean_from(topo_path: str, fill_path: str, out_path: str, *,
                    log=print) -> str:
    """Fill the nodata cells of `topo_path` (3DEP: land only, ocean = nodata)
    with `fill_path` (SRTM/terrain-tiles: carries GEBCO bathymetry). Both must
    be on the same grid; fetch_dem and fetch_dem_3dep build the identical UTM
    grid for the same (lat, lon, size_m, cell_m), so they align. Returns the
    merged path, or `topo_path` unchanged if the grids do not match."""
    import numpy as np
    import rasterio
    with rasterio.open(topo_path) as t:
        topo = t.read(1).astype("float32")
        meta = t.meta.copy()
        tnod = t.nodata if t.nodata is not None else NODATA
    with rasterio.open(fill_path) as f:
        base = f.read(1).astype("float32")
        fnod = f.nodata if f.nodata is not None else NODATA
    if topo.shape != base.shape:
        log("  fetch  : ocean fill skipped (grid mismatch)")
        return topo_path
    gap = (topo == tnod) | ~np.isfinite(topo)
    base_ok = (base != fnod) & np.isfinite(base)
    fillable = gap & base_ok
    out = topo.copy()
    out[fillable] = base[fillable]
    meta.update(driver="GTiff", dtype="float32", nodata=tnod,
                compress="deflate", tiled=True)
    import os as _os
    _os.makedirs(_os.path.dirname(out_path) or ".", exist_ok=True)
    with rasterio.open(out_path, "w", **meta) as d:
        d.write(out, 1)
    log(f"  fetch  : ocean/gap fill from SRTM+GEBCO -> {int(fillable.sum())} cells")
    return out_path


def _wc_tile_name(lat_sw: int, lon_sw: int) -> str:
    ns = f"N{lat_sw:02d}" if lat_sw >= 0 else f"S{abs(lat_sw):02d}"
    ew = f"E{lon_sw:03d}" if lon_sw >= 0 else f"W{abs(lon_sw):03d}"
    return ns + ew


def worldcover_tiles(lat: float, lon: float, size_m: float) -> list[str]:
    """Names of the 3 x 3 degree WorldCover tiles a map lies on."""
    _, (w, s, e, n) = _geographic_bbox(lon, lat, size_m, utm_epsg(lon, lat))

    def steps(a, b):
        return range(int(math.floor(a / 3.0) * 3), int(math.floor(b / 3.0) * 3) + 1, 3)
    return [_wc_tile_name(la, lo) for la in steps(s, n) for lo in steps(w, e)]


def fetch_worldcover(lat: float, lon: float, size_m: float, out_path: str, *,
                     cache_dir: str, log=print) -> str | None:
    """Fetch ESA WorldCover 10 m tiles (3°x3°) covering the AOI and mosaic them.
    Returns the mosaic path (native EPSG:4326), or None on failure. The existing
    WorldCover slot warps/remaps it onto the build grid."""
    try:
        os.makedirs(cache_dir, exist_ok=True)
        paths = []
        for name in worldcover_tiles(lat, lon, size_m):
            dest = os.path.join(cache_dir, f"wc_{name}.tif")
            if not _have(dest):
                try:
                    downloads.ask_file(f"land cover tile {name} (ESA WorldCover)",
                                       WORLDCOVER.format(tile=name), cache_dir)
                    _download(WORLDCOVER.format(tile=name), dest)
                except Exception:
                    # ocean-only tiles are absent; skip them
                    if os.path.exists(dest):
                        os.remove(dest)
                    continue
            paths.append(dest)
        if not paths:
            log("  fetch  : WorldCover: no land tiles for this area")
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
