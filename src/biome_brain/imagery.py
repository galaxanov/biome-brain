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


def _ndvi_cache_path(cache_dir: str, area: TerrainArea) -> str:
    return os.path.join(cache_dir, f"ndvi_{_grid_hash(area)}.tif")


NAIP_GSD_M = 0.6          # NAIP nominal ground sample distance (metres/pixel)


def satmap_grid(area: TerrainArea, *, gsd_m: float = NAIP_GSD_M,
                max_px: int = 8192) -> TerrainArea:
    """A finer grid, same bounds and CRS as `area`, for rendering the satellite
    map at (close to) NAIP native resolution instead of the coarse heightmap
    cell. Pixel size = max(gsd_m, longest_side / max_px), so detail is kept while
    the longest side never exceeds max_px (bounds memory and file size)."""
    from rasterio.transform import from_origin
    left, bottom, right, top = area.bounds
    w_m, h_m = right - left, top - bottom
    cell = max(gsd_m, max(w_m, h_m) / float(max_px))
    cols = max(1, round(w_m / cell))
    rows = max(1, round(h_m / cell))
    return TerrainArea(crs=area.crs, transform=from_origin(left, top, cell, cell),
                       cell_m=cell, rows=rows, cols=cols, nodata=area.nodata)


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
                    return np.moveaxis(ds.read(), 0, -1).astype("uint8")
            except Exception:
                pass

    hrefs = stac_search_naip(area.wgs84_bbox(), limit=max_tiles, year=year)
    if not hrefs:
        return None
    bands = [np.full(area.shape, np.nan, "float32") for _ in range(3)]
    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
               CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
               GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1")
    read_any = False
    with rasterio.Env(**env):
        for href in hrefs:
            if not any(np.isnan(b).any() for b in bands):      # all three covered
                break
            signed = sign_href(href, cache_dir=cache_dir)
            if not signed:
                continue
            try:
                with rasterio.open("/vsicurl/" + signed) as src:
                    if src.count < 3:
                        continue
                    for bi, dst in enumerate(bands, start=1):
                        tmp = np.full(area.shape, np.nan, "float32")
                        reproject(source=rasterio.band(src, bi), destination=tmp,
                                  src_transform=src.transform, src_crs=src.crs,
                                  dst_transform=area.transform, dst_crs=area.crs,
                                  resampling=Resampling.bilinear,
                                  src_nodata=0, dst_nodata=np.nan)
                        fill = np.isnan(dst) & ~np.isnan(tmp)
                        dst[fill] = tmp[fill]
                    read_any = True
            except Exception:
                continue
    if not read_any:
        return None
    rgb = np.dstack([np.nan_to_num(b, nan=0.0) for b in bands])
    rgb = np.clip(rgb, 0, 255).astype("uint8")
    if cache_dir:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            prof = _rio.base_profile(area, "uint8", nodata=None, count=3)
            with rasterio.open(os.path.join(cache_dir, f"sat_{_grid_hash(area)}.tif"),
                               "w", **prof) as ds:
                for bi in range(3):
                    ds.write(rgb[:, :, bi], bi + 1)
        except Exception:
            pass
    return rgb


def ndvi_grid(area: TerrainArea, *, cache_dir: str | None = None,
              year: int | None = None, max_tiles: int = 24):
    """Per-cell NDVI (-1..1, NaN where no imagery) resampled to the grid, or None
    if no NAIP could be read. Mosaics overlapping tiles (newest wins). Cached."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from . import rio as _rio  # local import keeps module import cheap

    if cache_dir:
        cpath = _ndvi_cache_path(cache_dir, area)
        if os.path.exists(cpath):
            try:
                with rasterio.open(cpath) as ds:
                    arr = ds.read(1).astype("float32")
                    nd = ds.nodata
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
    read_any = False
    with rasterio.Env(**env):
        for href in hrefs:
            if not (np.isnan(red).any() or np.isnan(nir).any()):   # both bands covered
                break
            signed = sign_href(href, cache_dir=cache_dir)
            if not signed:
                continue
            try:
                with rasterio.open("/vsicurl/" + signed) as src:
                    if src.count < 4:
                        continue
                    for band, dst in ((1, red), (4, nir)):
                        tmp = np.full(area.shape, np.nan, "float32")
                        reproject(
                            source=rasterio.band(src, band),
                            destination=tmp,
                            src_transform=src.transform, src_crs=src.crs,
                            dst_transform=area.transform, dst_crs=area.crs,
                            resampling=Resampling.bilinear,
                            src_nodata=0, dst_nodata=np.nan)
                        fill = np.isnan(dst) & ~np.isnan(tmp)
                        dst[fill] = tmp[fill]
                    read_any = True
            except Exception:
                continue

    if not read_any:
        return None
    with np.errstate(invalid="ignore", divide="ignore"):
        ndvi = (nir - red) / (nir + red)
    ndvi = ndvi.astype("float32")

    if cache_dir:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            _rio.write_gtiff(_ndvi_cache_path(cache_dir, area),
                             np.nan_to_num(ndvi, nan=-9.0), area,
                             nodata=-9.0, dtype="float32")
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


def open_scrub_to_grass(biome_id: np.ndarray, ndvi: np.ndarray | None, biomes,
                        grass_key: str, *, ndvi_max: float = 0.15,
                        min_m2: float = 200.0, cell_m: float = 1.0):
    """CALVEG maps scrub as whole hillside polygons, but on the Big Sur coast a
    good fifth of a mapped chaparral or coastal scrub slope is open dry grass
    (NAIP is flown in summer, when that grass is brown: NDVI under ~0.15, where
    evergreen shrub reads 0.3+). Those cells become the `grass_key` biome, in
    patches of min_m2 or more (smoothed, so single bare pixels between shrubs
    stay scrub). Forests are left alone: their openings are clearings already.
    Returns (biome_id, opened mask)."""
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


def clean_satellite(rgb, heights, sea_level_m: float, px_m: float):
    """rgb (HxWx3 uint8) with sea and shore fixed; `heights` (HxW, metres) are
    the terrain heights on the same grid, NaN where unknown (treated as sea)."""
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
    nodata = mx < 12                                    # no photo here
    near = ndimage.distance_transform_edt(~sea) * px_m <= SHORE_FIX_M
    bad = ~sea & ((near & (looks_wet | surf)) | nodata)
    if bad.any():
        good = ~sea & ~bad
        if good.any():
            idx = ndimage.distance_transform_edt(~good, return_distances=False,
                                                 return_indices=True)
            out[bad] = rgb[idx[0][bad], idx[1][bad]]
    return out, {"sea_px": int(sea.sum()), "shore_fixed_px": int(bad.sum())}


def clean_satellite_png(bundle_dir: str, sea_level_m: float = 0.0) -> dict | None:
    """Rewrite <bundle>/satellite_map.png with clean_satellite, using the
    bundle's heightmap.tif (with its sea floor) resampled to the image. None
    when the bundle has no satellite map or heightmap."""
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from PIL import Image
    png = os.path.join(bundle_dir, "satellite_map.png")
    tif = os.path.join(bundle_dir, "heightmap.tif")
    if not (os.path.exists(png) and os.path.exists(tif)):
        return None
    from . import rio
    with rio.open_png(png) as im:
        rgb = np.asarray(im.convert("RGB"))
    with rasterio.open(tif) as src:
        h = src.read(1, out_shape=rgb.shape[:2], resampling=Resampling.bilinear).astype("float32")
        if src.nodata is not None:
            h[h <= src.nodata + 1] = np.nan
        px_m = src.res[0] * src.width / rgb.shape[1]
    out, rep = clean_satellite(rgb, h, sea_level_m, px_m)
    del rgb, h
    Image.fromarray(out, "RGB").save(png)
    return rep
