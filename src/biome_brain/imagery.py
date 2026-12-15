"""Phase 3b: NAIP imagery -> per-cell NDVI, to refine canopy and carve gaps.

The CALVEG canopy prior is coarse: one cover number per polygon. NAIP (4-band
R,G,B,NIR aerial, ~0.6 m) gives a per-cell greenness the polygon cannot. We read
NAIP as Cloud-Optimized GeoTIFFs **windowed** to the grid via GDAL `/vsicurl/`,
so only the map footprint is fetched (tens of MB), never the whole state. NDVI
then feeds two refinements:

  - refine_canopy: blend a per-cell NDVI greenness into the canopy factor, so a
    thinning or a dense pocket inside one CWHR polygon shows through.
  - carve_gaps: where NDVI is low inside a vegetated biome (a clearing, a rock
    outcrop, an unmapped building), drop the density so nothing plants there.

Source: Microsoft Planetary Computer STAC (collection 'naip'), SAS-signed; no API
key. Any fetch/sign failure is swallowed -> ndvi_grid returns None and the
pipeline runs on the CALVEG canopy alone. This stage is strictly optional.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import hashlib
import math
import json
import os
import urllib.parse
import urllib.request

from . import net

import numpy as np

from .area import TerrainArea

PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
PC_SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign?href="
# Generic client name only — never leak user/project identity to the service.
_UA = {"User-Agent": "biome-brain/0.1 (raster tool)"}

# NDVI scaling: bare/urban ~<=0.1, closed canopy ~>=0.6. Map that span to 0..1.
NDVI_BARE = 0.10
NDVI_FULL = 0.60


# --------------------------------------------------------------------------- #
# STAC search + SAS signing (network; all failures are soft)
# --------------------------------------------------------------------------- #
def _http_json(url: str, *, data: bytes | None = None, timeout: float = 45):
    req = urllib.request.Request(url, data=data, headers={**_UA,
                                 **({"Content-Type": "application/json"} if data else {})})
    with net.urlopen(req, timeout=timeout) as r:   # noqa: S310 (fixed hosts)
        return json.loads(r.read().decode())


def stac_search_naip(bbox_wgs84, *, limit: int = 32, year: int | None = None) -> list[str]:
    """Return NAIP image hrefs (unsigned) overlapping the WGS84 bbox, newest first.
    Empty list on any failure."""
    body = {"collections": ["naip"], "bbox": list(bbox_wgs84), "limit": limit}
    if year:
        body["datetime"] = f"{year}-01-01T00:00:00Z/{year}-12-31T23:59:59Z"
    try:
        doc = _http_json(PC_STAC, data=json.dumps(body).encode())
    except Exception:
        return []
    if not isinstance(doc, dict):      # a proxy/error page may return non-object JSON
        return []
    feats = doc.get("features", [])
    feats.sort(key=lambda f: f.get("properties", {}).get("datetime", ""), reverse=True)
    return [f["assets"]["image"]["href"] for f in feats
            if f.get("assets", {}).get("image", {}).get("href")]


def sign_href(href: str, *, cache_dir: str | None = None) -> str | None:
    """SAS-sign a Planetary Computer blob href. Caches the signed URL to disk
    (it carries an expiry, so cache is short-lived). None on failure."""
    import time
    key = hashlib.sha1(href.encode()).hexdigest()[:16]
    cache = os.path.join(cache_dir, f"sas_{key}.txt") if cache_dir else None
    # SAS tokens last ~1 h; reuse a cached signature only while it is < 40 min old.
    if cache and os.path.exists(cache) and (time.time() - os.path.getmtime(cache) < 40 * 60):
        try:
            return open(cache).read().strip() or None
        except Exception:
            pass
    try:
        doc = _http_json(PC_SIGN + urllib.parse.quote(href, safe=""))
        signed = doc.get("href")
    except Exception:
        return None
    if signed and cache:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            open(cache, "w").write(signed)
        except Exception:
            pass
    return signed


# --------------------------------------------------------------------------- #
# NDVI grid (windowed COG reads, mosaicked + resampled to the grid)
# --------------------------------------------------------------------------- #
def _grid_hash(area: TerrainArea) -> str:
    key = json.dumps({"bounds": [round(b, 1) for b in area.bounds],
                      "shape": area.shape, "cell": area.cell_m}, sort_keys=True)
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def _cache_year_ok(ds, year) -> bool:
    """A NAIP cache file is good for `year`: it was made for that year, or
    for no particular one, or before the year was recorded (older caches)."""
    made = ds.tags().get("naip_year")
    return made is None or made == "any" or year is None or made == str(year)


def _ndvi_cache_path(cache_dir: str, area: TerrainArea) -> str:
    return os.path.join(cache_dir, f"ndvi_{_grid_hash(area)}.tif")


NAIP_GSD_M = 0.6          # NAIP nominal ground sample distance (metres/pixel)
# The satellite map's pixel. Workbench stores the map per terrain tile
# (Write-SatelliteMap.ps1 takes its pixels per tile from the image size): at
# 1 m a 2 m-cell map holds 256 px per 256 m tile, twice as sharp as the
# editor's default 128 px. Finer costs 4x the disk and the addon download per
# halving. Set sources.imagery.satmap_m_per_px to change it.
SATMAP_M_PER_PX = 1.0
SATMAP_MAX_PX = 20480     # 20.48 km at 1 m; a bigger map gets coarser pixels


def satmap_grid(area: TerrainArea, *, gsd_m: float = NAIP_GSD_M,
                m_per_px: float = SATMAP_M_PER_PX,
                max_px: int = SATMAP_MAX_PX) -> TerrainArea:
    """A finer grid, same bounds and CRS as `area`, for rendering the satellite
    map instead of the coarse heightmap cell. Pixel size = the largest of
    m_per_px, gsd_m (no finer than the photo) and longest_side / max_px (bounds
    memory and file size)."""
    from rasterio.transform import from_origin
    left, bottom, right, top = area.bounds
    w_m, h_m = right - left, top - bottom
    cell = max(gsd_m, m_per_px, max(w_m, h_m) / float(max_px))
    cols = max(1, round(w_m / cell))
    rows = max(1, round(h_m / cell))
    return TerrainArea(crs=area.crs, transform=from_origin(left, top, cell, cell),
                       cell_m=cell, rows=rows, cols=cols, nodata=area.nodata)


def _cog_path(signed: str) -> str:
    """GDAL path for a signed NAIP href (a local file passes through, for tests)."""
    return signed if os.path.exists(signed) else "/vsicurl/" + signed


def _grid_window(area: TerrainArea, src):
    """((r0, r1), (c0, c1)): the part of `area`'s grid that raster `src`
    covers, or None when they do not overlap."""
    from rasterio.warp import transform_bounds
    l, b, r, t = transform_bounds(src.crs, area.crs, *src.bounds, densify_pts=21)
    inv = ~area.transform
    cs, rs = zip(*(inv * (x, y) for x, y in ((l, t), (r, b))))
    c0, c1 = max(0, int(math.floor(min(cs))) - 1), min(area.cols, int(math.ceil(max(cs))) + 1)
    r0, r1 = max(0, int(math.floor(min(rs))) - 1), min(area.rows, int(math.ceil(max(rs))) + 1)
    if c1 <= c0 or r1 <= r0:
        return None
    return (r0, r1), (c0, c1)


def satellite_rgb(area: TerrainArea, *, cache_dir: str | None = None,
                  year: int | None = None, max_tiles: int = 24):
    """True-colour NAIP mosaic (R,G,B) resampled to the grid as HxWx3 uint8, or
    None if no NAIP could be read. Same source and read path as ndvi_grid, but
    bands 1-3 instead of red+NIR. Written to satellite_map.png for Enfusion's
    'Import satellite map'. Cached as a 3-band GeoTIFF."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from . import rio as _rio  # noqa: F401

    if cache_dir:
        cpath = os.path.join(cache_dir, f"sat_{_grid_hash(area)}.tif")
        if os.path.exists(cpath):
            try:
                with rasterio.open(cpath) as ds:
                    if _cache_year_ok(ds, year):
                        return np.moveaxis(ds.read(), 0, -1).astype("uint8")
            except Exception:
                pass

    hrefs = stac_search_naip(area.wgs84_bbox(), limit=max_tiles, year=year)
    if not hrefs:
        return None
    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
               CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
               GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1")

    def read(href):
        """One NAIP tile on the part of the grid it covers: (rows, cols, HxWx3)."""
        signed = sign_href(href, cache_dir=cache_dir)
        if not signed:
            return None
        try:
            with rasterio.Env(**env), rasterio.open(_cog_path(signed)) as src:
                if src.count < 3:
                    return None
                win = _grid_window(area, src)
                if win is None:
                    return None
                (r0, r1), (c0, c1) = win
                tr = area.transform * area.transform.translation(c0, r0)
                tmp = np.zeros((3, r1 - r0, c1 - c0), "uint8")
                reproject(source=rasterio.band(src, [1, 2, 3]), destination=tmp,
                          src_transform=src.transform, src_crs=src.crs,
                          dst_transform=tr, dst_crs=area.crs,
                          resampling=Resampling.bilinear, src_nodata=0, dst_nodata=0)
                return (r0, r1), (c0, c1), tmp.transpose(1, 2, 0)
        except Exception:
            return None

    # each tile only onto the window it covers (a tile is a few % of a big
    # map), up to four read at once; mosaicked in search order (newest first)
    rgb = np.zeros((area.rows, area.cols, 3), "uint8")
    have = np.zeros(area.shape, bool)
    read_any = False
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        for got in pool.map(read, hrefs):
            if got is None:
                continue
            (r0, r1), (c0, c1), tile = got
            new = tile.any(-1) & ~have[r0:r1, c0:c1]
            rgb[r0:r1, c0:c1][new] = tile[new]
            have[r0:r1, c0:c1] |= new
            read_any = True
    if not read_any:
        return None
    if cache_dir:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            prof = _rio.base_profile(area, "uint8", nodata=None, count=3)
            with rasterio.open(os.path.join(cache_dir, f"sat_{_grid_hash(area)}.tif"),
                               "w", **prof) as ds:
                for bi in range(3):
                    ds.write(rgb[:, :, bi], bi + 1)
                ds.update_tags(naip_year=str(year or "any"))
        except Exception:
            pass
    return rgb


def satellite_rgb_from_file(area: TerrainArea, path: str):
    """True colour (HxWx3 uint8) from a local image, such as a QGIS export
    (`sources.imagery.satmap_file`), resampled onto `area`'s grid: any CRS,
    bands 1-3 as R, G, B. None when the file covers none of the grid.
    Black (0,0,0) where it has no data."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"satmap_file not found: {path}")
    out = np.zeros((3, area.rows, area.cols), "uint8")
    with rasterio.open(path) as src:
        if src.count < 3:
            raise ValueError(f"satmap_file needs 3 bands (R, G, B), {path} has {src.count}")
        finer = abs(src.res[0]) <= area.cell_m * 1.01      # shrinking: average the pixels
        reproject(source=rasterio.band(src, [1, 2, 3]), destination=out,
                  src_transform=src.transform, src_crs=src.crs,
                  dst_transform=area.transform, dst_crs=area.crs,
                  resampling=Resampling.average if finer else Resampling.bilinear,
                  dst_nodata=0, num_threads=4)
    if not out.any():
        return None
    return np.ascontiguousarray(out.transpose(1, 2, 0))


def write_satmap_file(path: str, sat_area: TerrainArea, png: str) -> dict | None:
    """Write `png` (a bundle's satellite_map.png) from a local image on the
    satellite map grid (satellite_rgb_from_file). The report entry, or None
    when the image covers none of the map."""
    from . import rio
    if not os.path.exists(os.path.expanduser(path)):
        print(f"  satmap : {path} not found; kept the NAIP satellite map")
        return None
    rgb = satellite_rgb_from_file(sat_area, path)
    if rgb is None:
        print(f"  satmap : {path} covers none of the map; kept the NAIP satellite map")
        return None
    rio.write_png(png, rgb)
    print(f"  satmap : {os.path.basename(path)} -> {sat_area.cols}x{sat_area.rows} px "
          f"@ {sat_area.cell_m:g} m")
    return {"file": os.path.basename(png), "px": [sat_area.cols, sat_area.rows],
            "cell_m": round(sat_area.cell_m, 3), "source": os.path.basename(path)}


def ndvi_grid(area: TerrainArea, *, cache_dir: str | None = None,
              year: int | None = None, max_tiles: int = 24, status: dict | None = None):
    """Per-cell NDVI (-1..1, NaN where no imagery) resampled to the grid, or None
    if no NAIP could be read. Mosaics overlapping tiles (newest wins). Cached,
    but only when every NAIP tile over the grid was read: a mosaic with a hole
    left by a failed read is returned and not cached, so a later build reads
    it again. status (a dict) gets `failed`: the NAIP tiles that could not be
    read (0 also for a cached grid)."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from . import rio as _rio  # local import keeps module import cheap

    if status is not None:
        status["failed"] = 0
    if cache_dir:
        cpath = _ndvi_cache_path(cache_dir, area)
        if os.path.exists(cpath):
            try:
                with rasterio.open(cpath) as ds:
                    ok = _cache_year_ok(ds, year)
                    arr = ds.read(1).astype("float32") if ok else None
                    nd = ds.nodata
                if arr is not None:
                    if nd is not None:
                        arr[arr == nd] = np.nan   # restore NaN from the -9.0 sentinel
                    return arr
            except Exception:
                pass   # corrupt/truncated cache: fall through and recompute

    hrefs = stac_search_naip(area.wgs84_bbox(), limit=max_tiles, year=year)
    if not hrefs:
        return None

    # Accumulate R and NIR mosaics on the grid; newest-first so first valid wins.
    red = np.full(area.shape, np.nan, "float32")
    nir = np.full(area.shape, np.nan, "float32")
    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
               CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
               GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1")
    def read(href):
        """Red and NIR of one NAIP tile on the part of the grid it covers;
        "none" when it covers none of it, None when it could not be read."""
        signed = sign_href(href, cache_dir=cache_dir)
        if not signed:
            return None
        try:
            with rasterio.Env(**env), rasterio.open(_cog_path(signed)) as src:
                if src.count < 4:
                    return "none"
                win = _grid_window(area, src)
                if win is None:
                    return "none"
                (r0, r1), (c0, c1) = win
                tr = area.transform * area.transform.translation(c0, r0)
                tmp = np.full((2, r1 - r0, c1 - c0), np.nan, "float32")
                reproject(source=rasterio.band(src, [1, 4]), destination=tmp,
                          src_transform=src.transform, src_crs=src.crs,
                          dst_transform=tr, dst_crs=area.crs,
                          resampling=Resampling.bilinear, src_nodata=0, dst_nodata=np.nan)
                return (r0, r1), (c0, c1), tmp
        except Exception:
            return None

    # as satellite_rgb: each tile onto its own window, four at once, newest first
    read_any = False
    failed = 0
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        for got in pool.map(read, hrefs):
            if got is None:
                failed += 1
                continue
            if isinstance(got, str):
                continue
            (r0, r1), (c0, c1), tmp = got
            for dst, src_band in ((red, tmp[0]), (nir, tmp[1])):
                sub = dst[r0:r1, c0:c1]
                fill = np.isnan(sub) & ~np.isnan(src_band)
                sub[fill] = src_band[fill]
            read_any = True

    if status is not None:
        status["failed"] = failed
    if not read_any:
        return None
    with np.errstate(invalid="ignore", divide="ignore"):
        ndvi = (nir - red) / (nir + red)
    ndvi = ndvi.astype("float32")

    if cache_dir and not failed:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            _rio.write_gtiff(_ndvi_cache_path(cache_dir, area),
                             np.nan_to_num(ndvi, nan=-9.0), area,
                             nodata=-9.0, dtype="float32")
            with rasterio.open(_ndvi_cache_path(cache_dir, area), "r+") as ds:
                ds.update_tags(naip_year=str(year or "any"))
        except Exception:
            pass
    return ndvi


# --------------------------------------------------------------------------- #
# Refinements (pure; unit-tested offline)
# --------------------------------------------------------------------------- #
def ndvi_to_cover(ndvi: np.ndarray) -> np.ndarray:
    """Map NDVI to a 0..1 greenness cover, linear between bare and full."""
    g = (ndvi - NDVI_BARE) / (NDVI_FULL - NDVI_BARE)
    return np.clip(g, 0.0, 1.0).astype("float32")


def refine_canopy(canopy: np.ndarray, ndvi: np.ndarray | None,
                  *, weight: float = 0.4) -> np.ndarray:
    """Blend NDVI greenness into the canopy factor. `weight` is the NDVI share
    (0 = ignore imagery, 1 = NDVI only). Cells with no NDVI keep `canopy`."""
    if ndvi is None:
        return canopy
    w = float(np.clip(weight, 0.0, 1.0))
    green = ndvi_to_cover(ndvi)
    valid = ~np.isnan(ndvi)
    out = canopy.astype("float32").copy()
    out[valid] = (1.0 - w) * canopy[valid] + w * green[valid]
    return np.clip(out, 0.0, 1.0).astype("float32")


def carve_gaps(density: np.ndarray, ndvi: np.ndarray | None, biome_id,
               *, veg_ndvi_min: float = 0.15, gap_factor: float = 0.0):
    """Reduce density where NDVI says bare inside a vegetated biome. Returns
    (density_out, gap_mask). A cell is a gap when it has a biome, NDVI is valid,
    and NDVI < veg_ndvi_min. `gap_factor` scales density there (0 = clear it)."""
    if ndvi is None:
        return density, np.zeros(density.shape, bool)
    valid = ~np.isnan(ndvi)
    gap = (biome_id > 0) & valid & (ndvi < veg_ndvi_min)
    out = density.astype("float32").copy()
    out[gap] = out[gap] * float(gap_factor)
    return out, gap


# Lidar gate on the scrub openings. Summer-dormant coastal sage (black sage,
# sagebrush, coyote brush) reads as low an NDVI as the dry grass between it, so
# NDVI alone opened real sage stands to grass. Where the lidar canopy raster
# (sources.canopy) covers a cell, it opens only when the lidar shows no shrubs
# there: over the same 5 m as the NDVI mean, the canopy is under OPEN_CHM_MAX_M
# on average and under OPEN_SHRUB_MAX of it stands SHRUB_MIN_M or taller.
# Cells the lidar did not survey keep the NDVI rule.
SHRUB_MIN_M = 0.5         # canopy this tall or taller counts as shrub
OPEN_CHM_MAX_M = 0.4      # 5 m mean canopy height under which a cell may open
OPEN_SHRUB_MAX = 0.2      # 5 m share of shrub canopy under which a cell may open


def lidar_shrub_grid(chm_path: str, area: TerrainArea, *,
                     shrub_min_m: float = SHRUB_MIN_M):
    """Mean canopy height (m) and shrub share (canopy of shrub_min_m or more)
    of a lidar canopy-height raster (lidar.canopy_height: uint8 half metres,
    255 = unsurveyed) on the grid of `area`, both cell averages of the source.
    Only the window around the grid is read (run-full calls it per tile).
    NaN where the lidar has no surveyed cell. Returns (height_m, shrub_share)."""
    import rasterio
    from rasterio.warp import Resampling, reproject, transform_bounds
    from rasterio.windows import Window, from_bounds
    from .lidar import CHM_NODATA, CHM_STEP_M
    height = np.full(area.shape, np.nan, "float32")
    shrub = np.full(area.shape, np.nan, "float32")
    with rasterio.open(chm_path) as src:
        b = area.bounds
        if src.crs and area.crs and src.crs != area.crs:
            b = transform_bounds(area.crs, src.crs, *b)
        pad = 2.0 * max(abs(src.transform.a), abs(src.transform.e), area.cell_m)
        win = from_bounds(b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad,
                          transform=src.transform)
        win = win.round_offsets().round_lengths()
        if not (win.col_off < src.width and win.row_off < src.height
                and win.col_off + win.width > 0 and win.row_off + win.height > 0):
            return height, shrub                   # the lidar misses the grid
        win = win.intersection(Window(0, 0, src.width, src.height))
        raw = src.read(1, window=win)
        tf = src.window_transform(win)
        nod = src.nodata if src.nodata is not None else CHM_NODATA
        surveyed = raw != nod
        h = np.where(surveyed, raw.astype("float32") * CHM_STEP_M, np.nan)
        s = np.where(surveyed, (h >= shrub_min_m).astype("float32"), np.nan)
        for arr, out in ((h, height), (s, shrub)):
            reproject(source=arr.astype("float32"), destination=out,
                      src_transform=tf, src_crs=src.crs,
                      dst_transform=area.transform, dst_crs=area.crs,
                      resampling=Resampling.average, src_nodata=np.nan,
                      dst_nodata=np.nan)
    return height, shrub


def open_scrub_lidar_kwargs(profile, area: TerrainArea) -> dict:
    """open_scrub_to_grass keyword arguments for the lidar gate: the profile's
    canopy raster (sources.canopy.path) on the grid of `area`, and the limits
    (sources.imagery.open_chm_max_m / open_shrub_max / open_shrub_min_m).
    Empty (the NDVI rule alone) without a canopy raster on disk or with
    open_lidar: false."""
    from .enfusion import canopy_path
    img = (getattr(profile, "sources", None) or {}).get("imagery") or {}
    path = canopy_path(profile)
    if not path or img.get("open_lidar", True) is False:
        return {}
    try:
        chm, shrub = lidar_shrub_grid(
            path, area, shrub_min_m=float(img.get("open_shrub_min_m", SHRUB_MIN_M)))
    except Exception as e:                       # a broken raster: NDVI rule alone
        print(f"  WARNING: lidar canopy unreadable for the scrub openings "
              f"({type(e).__name__}: {e}); NDVI alone decides.")
        return {}
    return {"chm": chm, "shrub": shrub,
            "chm_max_m": float(img.get("open_chm_max_m", OPEN_CHM_MAX_M)),
            "shrub_max": float(img.get("open_shrub_max", OPEN_SHRUB_MAX))}


def _nan_mean(a: np.ndarray, k: int) -> np.ndarray:
    """k-cell moving mean of the finite cells of `a` (NaN where none)."""
    from scipy import ndimage
    ok = np.isfinite(a)
    num = ndimage.uniform_filter(np.where(ok, a, 0.0).astype("float32"), size=k)
    den = ndimage.uniform_filter(ok.astype("float32"), size=k)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 1e-6, num / np.maximum(den, 1e-6), np.nan).astype("float32")


def open_scrub_to_grass(biome_id: np.ndarray, ndvi: np.ndarray | None, biomes,
                        grass_key: str, *, ndvi_max: float = 0.15,
                        min_m2: float = 200.0, cell_m: float = 1.0,
                        chm: np.ndarray | None = None,
                        shrub: np.ndarray | None = None,
                        chm_max_m: float = OPEN_CHM_MAX_M,
                        shrub_max: float = OPEN_SHRUB_MAX):
    """CALVEG maps scrub as whole hillside polygons, but on the Big Sur coast a
    good fifth of a mapped chaparral or coastal scrub slope is open dry grass
    (NAIP is flown in summer, when that grass is brown: NDVI under ~0.15, where
    evergreen shrub reads 0.3+). Those cells become the `grass_key` biome, in
    patches of min_m2 or more (smoothed, so single bare pixels between shrubs
    stay scrub). Forests are left alone: their openings are clearings already.
    With the lidar (`chm`, mean canopy height in m, and `shrub`, the share of
    canopy SHRUB_MIN_M or taller, as lidar_shrub_grid gives them) a cell opens
    only where its 5 m means are under chm_max_m and shrub_max: dormant sage
    is as brown as the grass, but the lidar sees it. Cells with no lidar keep
    the NDVI rule. Returns (biome_id, opened mask)."""
    from scipy import ndimage
    none = np.zeros(biome_id.shape, bool)
    if ndvi is None or not grass_key:
        return biome_id, none
    by_key = {b.key: b for b in biomes}
    grass = by_key.get(grass_key)
    if grass is None:
        return biome_id, none
    scrub = [b.code for b in biomes if getattr(b, "kind", None) == "scrub"]
    if not scrub:
        return biome_id, none
    in_scrub = np.isin(biome_id, scrub)
    valid = np.isfinite(ndvi)
    # a 5 m mean, so a gap between two bushes does not count as a meadow
    k = max(1, int(round(5.0 / cell_m)))
    smooth = ndimage.uniform_filter(np.where(valid, ndvi, 1.0).astype("float32"), size=k)
    open_ = in_scrub & valid & (smooth < ndvi_max)
    for arr, top in ((chm, chm_max_m), (shrub, shrub_max)):
        if arr is not None and top is not None:
            m = _nan_mean(arr, k)
            open_ &= ~(np.isfinite(m) & (m >= top))     # the lidar sees shrubs
    open_ = ndimage.binary_opening(open_, iterations=1)
    lab, n = ndimage.label(open_)
    if n:
        sizes = np.bincount(lab.ravel()) * cell_m * cell_m
        keep = sizes >= min_m2
        keep[0] = False
        open_ = keep[lab]
    out = biome_id.copy()
    out[open_] = grass.code
    return out, open_


# --------------------------------------------------------------------------- #
# Satellite map clean-up: sea floor and shore
# --------------------------------------------------------------------------- #
# NAIP over the sea is a patchwork of passes: sun glint (near white), deep
# blue, and black where no pass covers it. Enfusion's ocean shows the terrain's
# satellite colour through the water, so that patchwork showed as pale patches.
# Sea cells get a sea-floor colour by depth instead (sand in the shallows,
# darkening offshore), and land cells next to the sea that show water or surf
# (the photo's coastline is not the lidar's) take the nearest real land colour,
# so cliffs no longer carry white surf and blue water up their faces.
SEAFLOOR_STOPS_M = (0.0, 2.0, 8.0, 30.0, 120.0)
SEAFLOOR_RGB = ((170, 160, 128), (120, 118, 96), (62, 78, 82), (34, 50, 64), (20, 32, 46))
SHORE_FIX_M = 40.0          # land this close to the sea is checked for water and surf
CLEAN_STRIP_PX = 64 * 1024 * 1024   # bigger images are cleaned in strips of about this many pixels


SHORE_BLUR_M = 3.0          # with output.beach: fills take the mean colour over this


def _blurred(rgb, ok, sigma_px: float):
    """rgb's colours of the `ok` pixels, averaged over a Gaussian of
    sigma_px (only `ok` pixels counted), as uint8: a fill taken from it has
    no streaks of single odd pixels."""
    import numpy as np
    from scipy import ndimage
    w = ok.astype("float32")
    den = ndimage.gaussian_filter(w, sigma_px)
    out = np.empty(rgb.shape, "uint8")
    for k in range(3):
        num = ndimage.gaussian_filter(rgb[..., k].astype("float32") * w, sigma_px)
        out[..., k] = np.clip(np.rint(num / np.maximum(den, 1e-6)), 0, 255)
    return out


def clean_satellite(rgb, heights, sea_level_m: float, px_m: float, beach: dict | None = None):
    """rgb (HxWx3 uint8) with sea and shore fixed; `heights` (HxW, metres) are
    the terrain heights on the same grid, NaN where unknown (treated as sea).
    `beach` (profile output.beach, beach.beach_settings): white sand is not
    foam (a bright pixel is foam only when B - R >= foam_blue_min), turquoise
    swash is water (B >= G - wet_green_tol), and the sea floor next to a
    bright shore starts at the shore's colour, reaching the depth colour at
    shallow_blend_m."""
    import numpy as np
    from scipy import ndimage
    sea = ~(heights >= sea_level_m)                     # NaN -> sea
    out = rgb.copy()
    depth = np.clip(sea_level_m - np.nan_to_num(heights, nan=sea_level_m - 200.0), 0, None)
    for k in range(3):
        col = np.interp(depth[sea], SEAFLOOR_STOPS_M, [c[k] for c in SEAFLOOR_RGB])
        out[..., k][sea] = col.astype("uint8")
    v = rgb.astype("int16")
    r, g, b = v[..., 0], v[..., 1], v[..., 2]
    mx, mn = v.max(-1), v.min(-1)
    looks_wet = (b > r + 18) & (b >= g)                 # open water
    surf = (mn >= 185) & (mx - mn <= 35)                # white foam
    if beach:
        # sand is warm or grey (B - R under 2 at Carmel), the water and its
        # foam and swash bluish: every bluish pixel by the sea is water
        looks_wet = ((b > r + 18) & (b >= g - beach["wet_green_tol"])) \
            | ((b - r) >= beach["foam_blue_min"])
        surf &= (b - r) >= beach["foam_blue_min"]
    nodata = mx < 12                                    # no photo here
    near = ndimage.distance_transform_edt(~sea) * px_m <= SHORE_FIX_M
    bad = ~sea & ((near & (looks_wet | surf)) | nodata)
    if bad.any():
        good = ~sea & ~bad
        if good.any():
            src = _blurred(rgb, good, SHORE_BLUR_M / px_m) if beach else rgb
            idx = ndimage.distance_transform_edt(~good, return_distances=False,
                                                 return_indices=True)
            out[bad] = src[idx[0][bad], idx[1][bad]]
    blended = 0
    if beach and beach.get("shallow_blend_m", 0) > 0 and sea.any() and (~sea).any():
        t = np.clip(depth / beach["shallow_blend_m"], 0.0, 1.0)
        shallow = sea & (t < 1.0)
        if shallow.any():
            landcol = _blurred(out, ~sea, SHORE_BLUR_M / px_m)
            idx = ndimage.distance_transform_edt(sea, return_distances=False,
                                                 return_indices=True)
            shore = landcol[idx[0][shallow], idx[1][shallow]].astype("float32")
            bright = shore.mean(-1) >= beach["sand_bright_min"]
            tt = t[shallow][:, None]
            mix = shore * (1 - tt) + out[shallow].astype("float32") * tt
            cur = out[shallow]
            cur[bright] = np.clip(np.rint(mix[bright]), 0, 255).astype("uint8")
            out[shallow] = cur
            blended = int(bright.sum())
    rep = {"sea_px": int(sea.sum()), "shore_fixed_px": int(bad.sum())}
    if beach:
        rep["shallows_blended_px"] = blended
    return out, rep


def clean_satellite_png(bundle_dir: str, sea_level_m: float = 0.0,
                        beach: dict | None = None) -> dict | None:
    """Rewrite <bundle>/satellite_map.png with clean_satellite, using the
    bundle's heightmap.tif (with its sea floor) resampled to the image. None
    when the bundle has no satellite map or heightmap."""
    import numpy as np
    import rasterio
    import rasterio.windows
    from rasterio.enums import Resampling
    from PIL import Image
    png = os.path.join(bundle_dir, "satellite_map.png")
    tif = os.path.join(bundle_dir, "heightmap.tif")
    if not (os.path.exists(png) and os.path.exists(tif)):
        return None
    from . import rio
    with rio.open_png(png) as im:
        rgb = np.asarray(im.convert("RGB"))
    rows, cols = rgb.shape[:2]
    rep = {"sea_px": 0, "shore_fixed_px": 0}
    with rasterio.open(tif) as src:
        px_m = src.res[0] * src.width / cols
        # in strips with an overlap, so a 20480 px map needs a few GB, not 15:
        # the overlap covers the shore band and the nearest-good-colour search
        pad = int(math.ceil(max(SHORE_FIX_M * 4, 200.0) / px_m))
        step = rows if rows * cols <= CLEAN_STRIP_PX else max(pad, CLEAN_STRIP_PX // cols)
        for r0 in range(0, rows, step):
            r1 = min(rows, r0 + step)
            a0, a1 = max(0, r0 - pad), min(rows, r1 + pad)
            # the matching heightmap rows, read straight onto the strip's pixels
            win = rasterio.windows.Window(0, a0 * src.height / rows, src.width,
                                          (a1 - a0) * src.height / rows)
            h = src.read(1, window=win, out_shape=(a1 - a0, cols),
                         resampling=Resampling.bilinear).astype("float32")
            if src.nodata is not None:
                h[h <= src.nodata + 1] = np.nan
            out, r = clean_satellite(rgb[a0:a1], h, sea_level_m, px_m, beach)
            keep = slice(r0 - a0, r1 - a0)
            if step == rows:
                rep = r
            else:
                sea = ~(h[keep] >= sea_level_m)
                rep["sea_px"] += int(sea.sum())
                rep["shore_fixed_px"] += int((out[keep] != rgb[r0:r1]).any(-1)[~sea].sum())
            if rgb.flags.writeable:
                rgb[r0:r1] = out[keep]
            else:
                rgb = rgb.copy()
                rgb[r0:r1] = out[keep]
            del h, out
    Image.fromarray(rgb, "RGB").save(png)
    return rep


# --------------------------------------------------------------------------- #
# Satellite map season grade: dry-season colour on the grass
# --------------------------------------------------------------------------- #
# The satellite map is a spring or early-summer photo (ESRI, NAIP), so the far
# pasture reads olive green (Point Sur: median 131,132,105 on dry grass, G > R
# on half of it) next to the golden grass clutter close by, and the grass
# blades take its colour too (SatMapLerp). sources.imagery.satmap_grade moves
# the hue and chroma of grass-kind cells toward a season's grass colour and
# keeps each pixel's brightness (the mean of R, G and B: the 10-40 m light and
# dark mottling stays, and so does the tree finder's brightness). The grade is
# a colour ratio, not an absolute colour: Write-SatelliteMap scales the whole
# image's exposure. Its strength falls with NDVI: green swales, irrigated
# fields and tree crowns keep their colour. Below NDVI 0 it falls too: dune
# sand, wet dark swales and bare ground are not grass (Point Sur: pale dune
# sand 163,155,135 at NDVI -0.06; dry grass from 0.0 up, median 0.10), and
# very bright pixels (sand, rock, roofs) taper off. Scrub, forest,
# water-edge, built land and the sea are never touched, nor are the profile's
# dune fields (output.dune_fields): their grass is painted beach grass, sand
# and coastal swale, not golden grass, and keeps the photo's colour.
SATGRADE_SEASONS = {"summer": (1.0, 0.84, 0.55)}   # R:G:B of dry golden grass
SATGRADE_STRENGTH = 0.7
SATGRADE_NDVI = (0.10, 0.30)    # full grade under the first, none over the second
SATGRADE_BARE_NDVI = (0.0, -0.06)  # full grade over the first, none under the second
SATGRADE_NDVI_SMOOTH_M = 6.0    # NDVI mean over this: a lone crown does not punch a hole
SATGRADE_BRIGHT = (175.0, 215.0)   # mean RGB: the grade fades out between these
GRADE_STRIP_PX = 16 * 1024 * 1024  # the image is graded in strips of about this many pixels
# Headlands (output.headlands, headland.py): far off the terrain shows the
# satellite map, and Point Sur's spring photo is a bright green dome although
# its ribs and sea face are painted rock. With the grade on, a headland's rock
# cells move toward the rock's grey-buff (HEADLAND_ROCK_RATIO, at
# HEADLAND_ROCK_STRENGTH) and its other land toward the season's grass colour
# (at HEADLAND_LAND_STRENGTH, whatever the NDVI: the scrub mat is summer
# brown), both fading with the zone's own strength to none at its edge.
HEADLAND_ROCK_RATIO = (1.0, 0.92, 0.80)
HEADLAND_ROCK_STRENGTH = 0.85
HEADLAND_LAND_STRENGTH = 0.6


def satmap_grade_settings(img: dict | None) -> dict | None:
    """sources.imagery.satmap_grade as settings, or None when it is off.
    `true` or a dict (`season`, `strength`, optional `ratio` [r, g, b],
    `ndvi` [full, none] (green side), `bare_ndvi` [full, none] (sand side),
    `biomes` [keys]; `enabled: false` turns it off).
    Raises ValueError for an unknown season or a strength outside 0..1."""
    raw = (img or {}).get("satmap_grade")
    if not raw:
        return None
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"sources.imagery.satmap_grade: true or a dict, not {raw!r}")
    if raw.get("enabled", True) is False:
        return None
    season = str(raw.get("season", "summer"))
    if "ratio" in raw:
        try:
            ratio = tuple(float(v) for v in raw["ratio"])
        except TypeError:
            ratio = ()
        if len(ratio) != 3 or min(ratio) <= 0:
            raise ValueError("sources.imagery.satmap_grade.ratio: three numbers over 0 (R, G, B)")
    elif season in SATGRADE_SEASONS:
        ratio = SATGRADE_SEASONS[season]
    else:
        raise ValueError(f"sources.imagery.satmap_grade.season: {season!r} is not one of "
                         f"{', '.join(SATGRADE_SEASONS)} (or give a ratio)")
    try:
        return _satmap_grade_values(raw, season, ratio)
    except TypeError as e:          # a null or a list where a number goes
        raise ValueError(f"sources.imagery.satmap_grade: a value of the wrong type ({e})") from None


def _satmap_grade_values(raw: dict, season: str, ratio) -> dict | None:
    """The numbers of satmap_grade_settings (TypeError for a wrong type)."""
    strength = float(raw.get("strength", SATGRADE_STRENGTH))
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"sources.imagery.satmap_grade.strength: 0..1, not {strength}")
    if strength == 0.0:
        return None
    lo, hi = (float(v) for v in raw.get("ndvi", SATGRADE_NDVI))
    if not hi > lo:
        raise ValueError("sources.imagery.satmap_grade.ndvi: [full, none] with none over full")
    bfull, bnone = (float(v) for v in raw.get("bare_ndvi", SATGRADE_BARE_NDVI))
    if not (bnone < bfull <= lo):
        raise ValueError("sources.imagery.satmap_grade.bare_ndvi: [full, none] with none "
                         "under full, full at most ndvi's full")
    biomes = raw.get("biomes")
    return {"season": season, "ratio": ratio, "strength": strength, "ndvi": (lo, hi),
            "bare_ndvi": (bfull, bnone), "biomes": list(biomes) if biomes else None}


def satmap_grade_weight(biome_id, ndvi, biomes, cfg: dict, cell_m: float,
                        exclude=None):
    """Grade strength per terrain cell (float32, 0..strength): grass-kind
    biomes (or cfg['biomes']), full between cfg['bare_ndvi'][0] and
    cfg['ndvi'][0], fading to none at cfg['ndvi'][1] (green) and at
    cfg['bare_ndvi'][1] (sand, wet swales; NDVI averaged over
    SATGRADE_NDVI_SMOOTH_M). Cells without NDVI, and cells of `exclude`
    (bool, the dune fields), are not graded. None when no biome qualifies or
    there is no NDVI."""
    from scipy import ndimage
    if ndvi is None:
        return None
    if cfg.get("biomes"):
        want = set(cfg["biomes"])
        codes = [b.code for b in biomes if b.key in want]
    else:
        codes = [b.code for b in biomes if getattr(b, "kind", None) == "grass"]
    if not codes:
        return None
    grass = np.isin(biome_id, codes)
    if exclude is not None and exclude.shape == grass.shape:
        grass &= ~exclude
    valid = np.isfinite(ndvi)
    k = max(1, int(round(SATGRADE_NDVI_SMOOTH_M / cell_m)))
    num = ndimage.uniform_filter(np.where(valid, ndvi, 0.0).astype("float32"), size=k)
    den = ndimage.uniform_filter(valid.astype("float32"), size=k)
    with np.errstate(invalid="ignore", divide="ignore"):
        n = num / den
    lo, hi = cfg["ndvi"]
    n = np.nan_to_num(n, nan=hi)
    f = np.clip((hi - n) / (hi - lo), 0.0, 1.0)
    bfull, bnone = cfg.get("bare_ndvi", SATGRADE_BARE_NDVI)
    f = np.minimum(f, np.clip((n - bnone) / (bfull - bnone), 0.0, 1.0))
    w = np.where(grass & valid, f * float(cfg["strength"]), 0.0).astype("float32")
    return w


def grade_satellite(rgb, weight, ratio, bright=SATGRADE_BRIGHT):
    """rgb (HxWx3 uint8) moved toward the colour ratio by `weight` (HxW,
    0..1) at the same mean of R, G and B; bright pixels fade out over
    `bright`. Returns (rgb, pixels changed)."""
    v = rgb.astype("float32")
    m = v.mean(-1)
    w = weight * np.clip((bright[1] - m) / (bright[1] - bright[0]), 0.0, 1.0)
    r = np.asarray(ratio, "float32")
    r = r * (3.0 / r.sum())
    target = m[..., None] * r
    out = np.clip(np.rint(v + w[..., None] * (target - v)), 0, 255).astype("uint8")
    return out, int((out != rgb).any(-1).sum())


def _lin_index(n_out: int, n_in: int):
    """Pixel centres of an n_out axis on an n_in grid: (i0, i1, frac)."""
    x = (np.arange(n_out, dtype="float64") + 0.5) * n_in / n_out - 0.5
    x = np.clip(x, 0, n_in - 1)
    i0 = np.floor(x).astype(np.int64)
    i1 = np.minimum(i0 + 1, n_in - 1)
    return i0, i1, (x - i0).astype("float32")


def grade_satellite_png(bundle_dir: str, weight, ratio) -> dict | None:
    """Rewrite <bundle>/satellite_map.png with grade_satellite. `weight` is on
    the terrain grid; it is read bilinearly onto the image's pixels (soft
    inside the graded biomes) and cut to the cells it covers (a pixel of a
    scrub or forest cell is never changed). In strips, for big maps."""
    from PIL import Image
    from . import rio
    png = os.path.join(bundle_dir, "satellite_map.png")
    if weight is None or not os.path.exists(png):
        return None
    with rio.open_png(png) as im:
        rgb = np.asarray(im.convert("RGB"))
    if not rgb.flags.writeable:
        rgb = rgb.copy()
    rows, cols = rgb.shape[:2]
    gh, gw = weight.shape
    y0, y1, fy = _lin_index(rows, gh)
    x0, x1, fx = _lin_index(cols, gw)
    yn = np.minimum((np.arange(rows) + 0.5) * gh / rows, gh - 1).astype(np.int64)
    xn = np.minimum((np.arange(cols) + 0.5) * gw / cols, gw - 1).astype(np.int64)
    step = max(1, GRADE_STRIP_PX // cols)
    changed = full = 0
    wfull = 0.9 * float(weight.max())
    for r0 in range(0, rows, step):
        r1 = min(rows, r0 + step)
        s = slice(r0, r1)
        a = weight[y0[s]] * (1 - fy[s, None]) + weight[y1[s]] * fy[s, None]
        w = a[:, x0] * (1 - fx) + a[:, x1] * fx
        w *= weight[yn[s]][:, xn] > 0                 # never past the graded cells
        out, n = grade_satellite(rgb[s], w, ratio)
        rgb[s] = out
        changed += n
        full += int((w >= wfull).sum()) if wfull > 0 else 0
        del a, w, out
    Image.fromarray(rgb, "RGB").save(png)
    return {"graded_px": changed, "full_px": full, "px": rows * cols}


def headland_grade_weights(area: TerrainArea, output, reg) -> tuple | None:
    """(rock weight, land weight) on the terrain grid for the headlands of a
    profile's `output` (see HEADLAND_ROCK_RATIO), or None without any
    headland on the map. The rock is headland.headland_rock's."""
    from . import headland as hl
    zones = hl.headland_zones(output if isinstance(output, dict) else None)
    if not zones or hl.zone_window(area, zones) is None:
        return None
    land = np.asarray(reg["land"], bool)
    rock = hl.headland_rock(area, zones, reg.get("slope_deg"),
                            reg.get("elev", reg.get("dem")), land)
    win = hl.zone_window(area, zones)
    r0, r1, c0, c1 = win
    strength = np.zeros(area.shape, "float32")
    strength[r0:r1, c0:c1] = hl.headland_strength(area, zones, win)[0]
    on = land & (strength > 0)
    if not on.any():
        return None
    w_rock = np.where(on & rock, strength * HEADLAND_ROCK_STRENGTH, 0.0).astype("float32")
    w_land = np.where(on & ~rock, strength * HEADLAND_LAND_STRENGTH, 0.0).astype("float32")
    return w_rock, w_land


def grade_bundle_satmap(bundle_dir: str, img: dict | None, biome_id, ndvi, biomes,
                        cell_m: float, log=print, exclude=None, headland=None) -> dict | None:
    """The season grade of a bundle's satellite map when the profile asks for
    it (satmap_grade_settings), after clean_satellite_png; `exclude` (bool
    grid, dune_field_cells) is left as photographed. `headland`
    (headland_grade_weights) adds the headlands' rock and land. Returns the
    report entry, or None (off, no NDVI, no grass biome)."""
    cfg = satmap_grade_settings(img)
    if cfg is None:
        return None
    w = satmap_grade_weight(biome_id, ndvi, biomes, cfg, cell_m, exclude=exclude)
    hrep = None
    if headland is not None:
        w_rock, w_land = headland
        if w_rock.any():
            hrep = grade_satellite_png(bundle_dir, w_rock, HEADLAND_ROCK_RATIO)
        w = w_land if w is None else np.maximum(w, w_land)
        if hrep is not None:
            hrep = {"rock_px": hrep["graded_px"],
                    "land_cells": int((w_land > 0).sum())}
    if w is None or not w.any():
        log("  satmap : season grade skipped ("
            + ("no NDVI" if ndvi is None else "no grass cell to grade") + ")")
        return None
    rep = grade_satellite_png(bundle_dir, w, cfg["ratio"])
    if rep is None:
        return None
    if hrep is not None:
        rep["headland"] = hrep
    rep = {"season": cfg["season"], "ratio": list(cfg["ratio"]),
           "strength": cfg["strength"], "ndvi": list(cfg["ndvi"]),
           "bare_ndvi": list(cfg["bare_ndvi"]), **rep}
    log(f"  satmap : {cfg['season']} grade on grass, {rep['graded_px']} px changed "
        f"({100.0 * rep['graded_px'] / max(1, rep['px']):.1f}%), strength {cfg['strength']}")
    return rep


def dune_field_cells(biome_id, reg, area: TerrainArea, profile, ndvi=None):
    """The cells of the profile's dune fields (enfusion.dune_field_masks
    'field'), or None without any: the satellite grade leaves them alone."""
    from .enfusion import dune_field_masks
    from .profile import dune_fields
    fields = dune_fields(profile.output)
    if not fields:
        return None
    return dune_field_masks(biome_id, reg, area, profile.biomes, fields, ndvi).get("field")
