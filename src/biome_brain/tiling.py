"""Tiled full-map run — the 32 km map at 1 m, in memory-bounded chunks.

The whole-grid pipeline holds ~20 full rasters at once; at 1 m over 32 km that is
60-100 GB. This module runs the SAME per-grid math on overlapping tiles so no
stage ever holds more than one tile, and injects the two globals that cannot be
made seam-exact with a finite margin (ocean mask + dist_coast). See docs/TILING.md
for the reach analysis and the correctness checklist.

Three passes:
  G) coarse scaffold  — ocean region + dist_coast over the whole map at `coarse_m`.
  T) tiled fine pass  — per tile (core + margin) at 1 m, cropped to the core.
  S) stitch           — BigTIFF windowed writes + a dissolved forest GeoJSON.
"""

from __future__ import annotations

import glob
import os
import time

import numpy as np

from . import downloads
from .area import TerrainArea
from .terrain import (TerrainParams, build_terrain, ocean_land_masks,
                      fill_nodata)
from .landcover import build_landcover, build_biome_id
from .zones import build_zone
from .density import build_density


# --------------------------------------------------------------------------- #
# AOI + tile geometry
# --------------------------------------------------------------------------- #
def full_area(profile) -> TerrainArea:
    """The full AOI grid (TerrainArea) from the profile `aoi` block."""
    import rasterio
    from rasterio.transform import from_origin
    a = (profile.raw.get("aoi") or {})
    if not a.get("bounds_utm"):
        raise ValueError("profile 'aoi' needs bounds_utm [E0,N0,E1,N1] for the full run")
    e0, n0, e1, n1 = (float(x) for x in a["bounds_utm"])
    cell = float(a.get("cell_m", 1.0))
    crs = rasterio.crs.CRS.from_string(a.get("crs", "EPSG:26910"))
    cols = int(round((e1 - e0) / cell))
    rows = int(round((n1 - n0) / cell))
    transform = from_origin(e0, n1, cell, cell)      # top-left = (west, north)
    return TerrainArea(crs=crs, transform=transform, cell_m=cell, rows=rows,
                       cols=cols, nodata=float((profile.sources.get("dem") or {})
                                               .get("nodata", -999999.0)))


class TileSpec:
    """One tile: its core window in the output grid, and the read window
    (core + margin) in grid coordinates."""
    __slots__ = ("r0", "c0", "r1", "c1", "rr0", "cc0", "rr1", "cc1")

    def __init__(self, r0, c0, r1, c1, rr0, cc0, rr1, cc1):
        self.r0, self.c0, self.r1, self.c1 = r0, c0, r1, c1          # core (output)
        self.rr0, self.cc0, self.rr1, self.cc1 = rr0, cc0, rr1, cc1  # read (core+margin)

    @property
    def core_slice(self):
        """Slice of the read array that is the core (margin removed)."""
        return (slice(self.r0 - self.rr0, self.r1 - self.rr0),
                slice(self.c0 - self.cc0, self.c1 - self.cc0))


def tile_specs(area: TerrainArea, core_px: int, margin_px: int):
    """Yield TileSpec covering the whole area in core blocks, each padded by
    margin_px (clamped to the grid edges)."""
    R, C = area.rows, area.cols
    for r0 in range(0, R, core_px):
        r1 = min(r0 + core_px, R)
        rr0, rr1 = max(0, r0 - margin_px), min(R, r1 + margin_px)
        for c0 in range(0, C, core_px):
            c1 = min(c0 + core_px, C)
            cc0, cc1 = max(0, c0 - margin_px), min(C, c1 + margin_px)
            yield TileSpec(r0, c0, r1, c1, rr0, cc0, rr1, cc1)


def _has_heights(dem, area) -> bool:
    """False for a piece with no height at all: open sea, nothing to build."""
    return bool(np.isfinite(dem).any() and not (dem == area.nodata).all())


def _sub_area(area: TerrainArea, rr0, cc0, rr1, cc1) -> TerrainArea:
    """TerrainArea for a row/col sub-window of `area` (same CRS/cell)."""
    from rasterio.windows import Window, transform as win_transform
    win = Window(cc0, rr0, cc1 - cc0, rr1 - rr0)
    tr = win_transform(win, area.transform)
    return TerrainArea(crs=area.crs, transform=tr, cell_m=area.cell_m,
                       rows=rr1 - rr0, cols=cc1 - cc0, nodata=area.nodata)


# --------------------------------------------------------------------------- #
# DEM sourcing — mosaic the lidar tiles per window (no 4 GB merge)
# --------------------------------------------------------------------------- #
def open_sources(pattern: str):
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise FileNotFoundError(f"no DEM tiles match {pattern!r}")
    import rasterio
    return [rasterio.open(p) for p in paths]


def read_window(sources, sub: TerrainArea, nodata: float) -> np.ndarray:
    """Mosaic the sources over the sub-area bounds at its resolution. Cells with
    no source become `nodata` (ocean / off-lidar)."""
    from rasterio.merge import merge
    left, bottom, right, top = sub.bounds
    arr, _ = merge(sources, bounds=(left, bottom, right, top), res=sub.cell_m,
                   nodata=nodata, dtype="float32")
    a = arr[0].astype("float32")
    # merge rounds to res; force exactly the sub grid shape.
    if a.shape != sub.shape:
        out = np.full(sub.shape, nodata, "float32")
        h = min(a.shape[0], sub.rows); w = min(a.shape[1], sub.cols)
        out[:h, :w] = a[:h, :w]
        a = out
    return a


# --------------------------------------------------------------------------- #
# Pass G — coarse global scaffold
# --------------------------------------------------------------------------- #
def coarse_scaffold(sources, area: TerrainArea, coarse_m: float, p: TerrainParams):
    """Ocean mask + dist_coast over the whole map at `coarse_m`. Returns
    (ocean_coarse bool, dist_coast_coarse float32, coarse_area)."""
    from scipy.ndimage import distance_transform_edt
    from rasterio.transform import from_origin
    e0, n0, e1, n1 = area.bounds[0], area.bounds[1], area.bounds[2], area.bounds[3]
    cols = int(round((e1 - e0) / coarse_m)); rows = int(round((n1 - n0) / coarse_m))
    ca = TerrainArea(crs=area.crs, transform=from_origin(e0, n1, coarse_m, coarse_m),
                     cell_m=coarse_m, rows=rows, cols=cols, nodata=area.nodata)
    dem = read_window(sources, ca, area.nodata)
    ocean, _land, _nod = ocean_land_masks(dem, area.nodata, coarse_m,
                                          p.min_ocean_area_m2, p.sea_level_m,
                                          p.flat_water_max_m)
    if ocean.any():
        dist = (distance_transform_edt(~ocean) * coarse_m).astype("float32")
    else:
        dist = np.full(ca.shape, p.fog_reach_m, "float32")
    return ocean, dist, ca


def _resample_to(arr, src_area: TerrainArea, dst: TerrainArea, resampling):
    """Resample a coarse array onto the tile grid (same CRS)."""
    from rasterio.warp import reproject
    out = np.zeros(dst.shape, arr.dtype)     # zero-init: unfilled cells stay 0, not garbage
    reproject(source=arr, destination=out,
              src_transform=src_area.transform, src_crs=src_area.crs,
              dst_transform=dst.transform, dst_crs=dst.crs, resampling=resampling)
    return out


# --------------------------------------------------------------------------- #
# Vector pre-fetch (once at the AOI) — CALVEG + OSM layers
# --------------------------------------------------------------------------- #
def _area_from_bounds(crs, e0, n0, e1, n1, cell) -> TerrainArea:
    from rasterio.transform import from_origin
    cols = max(1, int(round((e1 - e0) / cell)))
    rows = max(1, int(round((n1 - n0) / cell)))
    return TerrainArea(crs=crs, transform=from_origin(e0, n1, cell, cell),
                       cell_m=cell, rows=rows, cols=cols)


def _fetch_chunked(area: TerrainArea, tags: dict, name: str, keep: str,
                   cache_dir: str, ttl_days: float, chunk_m: float = 10000.0,
                   debug: bool = False):
    """Fetch an OSM layer over the AOI in ~chunk_m blocks and concatenate.

    One Overpass query over a 40 km AOI stalls or times out; small blocks answer
    fast, cache per-bbox (so a re-run resumes), and duplicate geometries along a
    block seam are harmless — every consumer rasterizes, which is idempotent."""
    import math
    import geopandas as gpd
    import pandas as pd
    from . import osm
    e0, n0, e1, n1 = area.bounds
    nx = max(1, math.ceil((e1 - e0) / chunk_m))
    ny = max(1, math.ceil((n1 - n0) / chunk_m))
    parts = []
    for iy in range(ny):
        for ix in range(nx):
            ce0, cn0 = e0 + ix * chunk_m, n0 + iy * chunk_m
            ce1, cn1 = min(e1, ce0 + chunk_m), min(n1, cn0 + chunk_m)
            ca = _area_from_bounds(area.crs, ce0, cn0, ce1, cn1, area.cell_m)
            g = osm.fetch_features(ca, tags, name=name, cache_dir=cache_dir,
                                   ttl_days=ttl_days, keep_geom=keep)
            if len(g):
                parts.append(g)
        if debug:
            print(f"      {name}: row {iy+1}/{ny} ({sum(len(p) for p in parts)} features)")
    if not parts:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=area.crs)
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)


def prefetch_vectors(profile, area: TerrainArea, cache_dir: str, ttl_days: float,
                     debug: bool = False, use_osm: bool = True, *, ground=None,
                     hold: dict | None = None) -> dict:
    """Fetch CALVEG + all OSM layers ONCE for the whole AOI. Returns a dict of
    GeoDataFrames (grid CRS) that each tile clips + rasterizes locally.

    use_osm=False skips every network fetch and supplies empty OSM layers, so the
    map builds from CALVEG + terrain alone (roads/buildings do not carve). Useful
    when Overpass is slow/unreachable; add OSM later with a cached re-run.

    ground (the map's heights, or a roadshape.Ground): the roads are shaped on it
    (roadshape.py) before anything is carved from them; hold["roads"] then has
    the roadshape.Shaped."""
    import geopandas as gpd
    from . import calveg, osm
    out = {}
    srcs = profile.sources
    _empty = lambda: gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=area.crs)

    cal = srcs.get("calveg") or {}
    if cal.get("path"):
        tf = cal.get("type_field", calveg.DEFAULT_TYPE_FIELD)
        out["calveg"] = calveg.read_calveg(area, cal["path"], layer=cal.get("layer"),
                                            type_field=tf)
        if debug:
            print(f"    prefetch calveg: {len(out['calveg'])} polys")

    # Roads: a pluggable, map-agnostic source (tiger/file/overpass), NOT tied to
    # OSM/Overpass. Normalised to an OSM-style `highway` column so the carve logic
    # is unchanged. Loaded even when use_osm=False (tiger/file are local/bulk;
    # load_roads gates only the overpass backend on use_osm).
    from . import roads as roads_mod
    try:
        out["highway"] = roads_mod.load_roads(profile, area, cache_dir=cache_dir,
                                              ttl_days=ttl_days, use_osm=use_osm,
                                              debug=debug)
        rsrc = (srcs.get("roads") or {}).get("source", "none")
        if debug or len(out["highway"]):
            print(f"    roads: {len(out['highway'])} lines (source={rsrc})")
    except Exception as e:
        print(f"  WARNING: roads load FAILED ({type(e).__name__}: {e}); "
              f"continuing WITHOUT roads (they will not carve vegetation).")
        out["highway"] = _empty()
    if ground is not None and len(out["highway"]):
        from . import roadshape
        shaped = roadshape.for_map(profile, out["highway"], area, ground)
        if shaped is not None:
            out["highway"] = shaped.roads
            if hold is not None:
                hold["roads"] = shaped

    # OSM infrastructure to carve, chosen by osm.layers (default: water+building).
    # Roads come from the roads source above; landcover/railway/cutline are opt-in.
    osm_cfg = srcs.get("osm") or {}
    layers = set(osm_cfg.get("layers", ["water", "building"])) if use_osm else set()
    if not use_osm:
        print("    OSM: DISABLED (CALVEG + terrain + roads only; no water/buildings)")
    elif layers:
        print(f"    OSM layers: {sorted(layers)}")

    chunk_m = float((profile.raw.get("tiling") or {}).get("osm_chunk_m", 10000.0))
    # osm.source: 'overpass' (live, throttled) or 'file' (a local Geofabrik extract
    # — fast, no throttle, works for any region). osm.file maps each layer to
    # {path, layer, keep}. File source covers geometry layers (water/building/
    # railway/cutline), NOT tag-classified landcover.
    osm_src = osm_cfg.get("source", "overpass")
    fcfg = osm_cfg.get("file") or {}

    def _try(name, tags, keep):
        """Fetch one OSM layer in chunks; on failure log loudly and continue with
        empty so a flaky Overpass call never kills a multi-hour run (the map still
        builds from CALVEG + terrain; that layer's contribution is simply absent)."""
        try:
            return _fetch_chunked(area, tags, name, keep, cache_dir, ttl_days,
                                  chunk_m=chunk_m, debug=debug)
        except Exception as e:
            print(f"  WARNING: OSM '{name}' fetch FAILED ({type(e).__name__}: {e}); "
                  f"continuing WITHOUT it (features of this layer will not carve "
                  f"vegetation). Re-run to pick it up once Overpass is reachable.")
            return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=area.crs)

    def _layer(name, tags, keep):
        """Dispatch one layer to the file source or Overpass. Empty if not wanted."""
        if name not in layers:
            return _empty()
        if osm_src == "file":
            spec = fcfg.get(name)
            if not spec:
                print(f"  WARNING: osm.source=file but osm.file.{name} is missing; "
                      f"skipping {name} (it will not carve).")
                return _empty()
            try:
                g = osm.load_features_file(area, spec["path"], layer=spec.get("layer"),
                                           keep_geom=spec.get("keep", keep))
                print(f"    {name}: {len(g)} features (file)")
                return g
            except Exception as e:
                print(f"  WARNING: osm.file '{name}' load FAILED ({type(e).__name__}: "
                      f"{e}); continuing WITHOUT it.")
                return _empty()
        if osm_src == "geofabrik":
            from . import geofabrik
            try:
                shp_dir = geofabrik.ensure_extract(area, cache_dir=cache_dir,
                                                   ttl_days=ttl_days, debug=debug)
                shp = geofabrik.layer_path(shp_dir, name)
            except Exception as e:
                print(f"  WARNING: geofabrik '{name}' FAILED ({type(e).__name__}: {e}); "
                      f"continuing WITHOUT it.")
                return _empty()
            if not shp:
                return _empty()                       # layer absent in this region
            g = osm.load_features_file(area, shp, keep_geom=keep)
            print(f"    {name}: {len(g)} features (geofabrik)")
            return g
        return _try(name, tags, keep)

    if "landcover" in layers and "osm" in srcs:
        out["landcover"] = _try("landcover", osm.LANDCOVER_TAGS, "polygon")
    out["railway"] = _layer("railway", {"railway": ["rail", "light_rail", "tram", "narrow_gauge"]}, "line")
    out["cutline"] = _layer("cutline", {"man_made": ["cutline"], "power": ["line"], "piste:type": True}, "line")
    out["water"] = _layer("water", {"natural": ["water"], "landuse": ["reservoir", "basin"]}, "polygon")
    out["building"] = _layer("building", {"building": True}, "polygon")
    if debug:
        print("    prefetch vectors:", {k: len(v) for k, v in out.items() if k != "calveg"})
    return out


def _tile_landcover(reg, tile_area: TerrainArea, profile, vectors: dict) -> bool:
    """Populate reg with CALVEG/OSM/exclude rasters for one tile, from the
    pre-fetched AOI vectors. Returns True if any vegetation source was loaded."""
    from . import calveg, exclude, osm
    srcs = profile.sources
    has_veg = False
    left, bottom, right, top = tile_area.bounds

    # Global land-cover slot (osm_code): ESA WorldCover (raster, warped per tile)
    # where configured, else the pre-fetched OSM landcover polygons.
    lc = srcs.get("landcover") or {}
    if lc.get("source") == "worldcover":
        from . import worldcover
        wc_path = (lc.get("worldcover") or {}).get("path") or lc.get("path")
        if wc_path:
            reg["osm_code"] = worldcover.worldcover_grid(tile_area, wc_path)
            has_veg = True
    elif "landcover" in vectors:
        grid, _gdf = osm.landcover_grid(tile_area, gdf=vectors["landcover"])
        reg["osm_code"] = grid
        has_veg = True

    cal = srcs.get("calveg") or {}
    if "calveg" in vectors and cal.get("path"):
        tf = cal.get("type_field", calveg.DEFAULT_TYPE_FIELD)
        cf = cal.get("cover_field", calveg.DEFAULT_COVER_FIELD)
        gdf = vectors["calveg"]
        gdf = gdf.cx[left:right, bottom:top] if len(gdf) else gdf
        code_grid, codes, canopy, polyid = calveg.calveg_grid(tile_area, gdf,
                                                              type_field=tf, cover_field=cf)
        reg["calveg_code"] = code_grid
        reg["calveg_codes"] = codes
        reg["calveg_polyid"] = polyid
        if canopy is not None:
            reg["calveg_canopy"] = canopy
        has_veg = True

    exc = profile.raw.get("exclude")
    carve = {}
    hard, under = exclude.build_exclude(tile_area, exc, features=vectors, collect=carve)
    reg["hard_clear"] = hard
    reg["understory_clear"] = under
    if "road_bed" in carve:
        reg["road_bed"] = carve["road_bed"]
        from . import bridges
        bridges.clear_beds(reg["road_bed"], vectors.get("highway"), reg["dem"], tile_area,
                           bridges.settings(getattr(profile, "output", None)))
    if "building" in carve:
        reg["buildings"] = carve["building"]      # footprint mask, for the preview
    from .townstreets import street_ground
    street_ground(reg, vectors.get("highway"), getattr(profile, "output", None), tile_area)   # towns only
    return has_veg


# --------------------------------------------------------------------------- #
# Orchestrator
# --------------------------------------------------------------------------- #
def run_full(profile, out_root: str = "out", debug: bool = False,
             limit_tiles: int | None = None, use_osm: bool = True) -> int:
    """Run the full-map 1 m pipeline in tiles. Writes BigTIFF rasters +
    biome_forests.geojson + preview into <out_root>/<profile>_full/."""
    import rasterio
    from rasterio.windows import Window
    from rasterio.enums import Resampling
    from . import rio

    t_all = time.time()
    area = full_area(profile)
    tcfg = profile.raw.get("tiling") or {}
    core_px = int(tcfg.get("core_px", 4096))
    margin_px = int(tcfg.get("margin_px", 384))
    coarse_m = float(tcfg.get("coarse_m", 8.0))
    params = TerrainParams.from_profile(profile.raw)
    cell = area.cell_m

    aoi = profile.raw.get("aoi") or {}
    pattern = aoi.get("dem_tiles")
    if not pattern:
        print("error: profile aoi.dem_tiles glob is required for the full run")
        return 1
    sources = open_sources(pattern)
    print(f"  AOI    : {area}  ({len(sources)} DEM tiles)")

    # --- Pass G: coarse scaffold -------------------------------------------
    t0 = time.time()
    ocean_c, distc_c, carea = coarse_scaffold(sources, area, coarse_m, params)
    print(f"  scaffold: coarse {carea.cols}x{carea.rows}@{coarse_m}m  "
          f"ocean {100*ocean_c.mean():.1f}%  ({time.time()-t0:.1f}s)")

    # --- vectors: fetch once ------------------------------------------------
    t0 = time.time()
    cache_dir = (profile.sources.get("osm", {}) or {}).get("cache_dir") or os.path.join("data", "osm_cache")
    ttl = (profile.sources.get("osm", {}) or {}).get("cache_days", 30)
    from .roadshape import TiledGround

    def heights(r0, c0, r1, c1):
        h = read_window(sources, _sub_area(area, r0, c0, r1, c1), area.nodata)
        h[h == area.nodata] = max(0.0, params.sea_level_m)      # the sea, as in bundle-full
        return h

    vectors = prefetch_vectors(profile, area, cache_dir, ttl, debug=debug, use_osm=use_osm,
                               ground=TiledGround(area, heights))
    print(f"  vectors : fetched AOI layers ({time.time()-t0:.1f}s)")

    # --- output BigTIFF writers --------------------------------------------
    specs = list(tile_specs(area, core_px, margin_px))
    n_all = len(specs)
    if limit_tiles:
        specs = specs[:limit_tiles]
    img = profile.sources.get("imagery") or {}
    imagery_on = bool(img.get("enabled"))
    icache = img.get("cache_dir") or os.path.join("data", "naip_cache")
    if imagery_on and not downloads.allowed():
        # all pieces at once, before the last map's files are written over
        from .imagery import ask_naip_pieces
        ask_naip_pieces([_sub_area(area, sp.rr0, sp.cc0, sp.rr1, sp.cc1) for sp in specs],
                        icache, year=img.get("year"),
                        wanted=lambda a: _has_heights(read_window(sources, a, area.nodata), area))

    out_dir = os.path.join(out_root, f"{profile.name}_full")
    os.makedirs(out_dir, exist_ok=True)
    writers = {
        "biome_id": rasterio.open(os.path.join(out_dir, "biome_id.tif"), "w",
                                  **rio.base_profile(area, "uint8", nodata=0)),
        "density_class": rasterio.open(os.path.join(out_dir, "density_class.tif"), "w",
                                       **rio.base_profile(area, "uint8", nodata=0)),
        "zone": rasterio.open(os.path.join(out_dir, "zone.tif"), "w",
                              **rio.base_profile(area, "uint8", nodata=0)),
        "density": rasterio.open(os.path.join(out_dir, "density.tif"), "w",
                                 **rio.base_profile(area, "float32", nodata=-1.0)),
        # The terrain DEM at output resolution, streamed per tile. Converted to
        # heightmap.asc (Enfusion import) in Pass S, after all cores are written.
        "heightmap": rasterio.open(os.path.join(out_dir, "heightmap.tif"), "w",
                                   **rio.base_profile(area, "float32", nodata=area.nodata)),
    }

    from . import fullrecord           # what the masks are made from, for bundle-full
    fullrecord.write(out_dir, profile, tiles=len(specs), of=n_all, finished=False)
    forest_parts = []
    halo_m = ((profile.geometry or {}).get("zone", {}) or {}).get("halo_m", 0.0)
    min_area_m2 = ((profile.output or {}).get("splines", {}) or {}).get("min_area_m2", 200)
    simplify_m = ((profile.output or {}).get("splines", {}) or {}).get("simplify_m", 1.5)

    print(f"  tiles  : {len(specs)} ({core_px}px core + {margin_px}px margin)"
          f"{'  +NDVI' if imagery_on else ''}")
    t_tiles = time.time()
    try:
        for i, sp in enumerate(specs):
            ta = _sub_area(area, sp.rr0, sp.cc0, sp.rr1, sp.cc1)
            dem_raw = read_window(sources, ta, area.nodata)
            if not _has_heights(dem_raw, area):
                # all-ocean tile: write zeros for the core, skip the heavy work.
                _write_cores(writers, sp, None, None, None, None, cell, dem=dem_raw)
                if debug:
                    print(f"    tile {i+1}/{len(specs)}: all ocean, skipped")
                continue

            ocean_t = _resample_to(ocean_c.astype("uint8"), carea, ta, Resampling.nearest).astype(bool)
            distc_t = _resample_to(distc_c, carea, ta, Resampling.bilinear).astype("float32")
            # phase=1 matches the monolith run_pipeline (the proven reference).
            reg = build_terrain(ta, dem_raw, area.nodata, params, phase=1,
                                ocean_override=ocean_t, dist_coast_override=distc_t)
            has_veg = _tile_landcover(reg, ta, profile, vectors)
            biome_id = (build_landcover(reg, profile, cell) if has_veg
                        else build_biome_id(reg, profile, cell))
            if profile.refine:
                from .refine import apply_refine
                biome_id, _ = apply_refine(biome_id, reg, profile.biomes,
                                           profile.refine, cell_m=cell)
            # NDVI per tile (windowed COG read) so the tiled run matches the
            # monolith when imagery is enabled; None -> canopy-only, as before.
            ndvi = None
            if imagery_on:
                from .imagery import ndvi_grid, open_scrub_lidar_kwargs, open_scrub_to_grass
                ndvi = ndvi_grid(ta, cache_dir=icache, year=img.get("year"))
                if img.get("open_scrub_to"):
                    # lidar gate, read per tile (a window of the canopy raster)
                    gate = open_scrub_lidar_kwargs(profile, ta) if ndvi is not None else {}
                    biome_id, _ = open_scrub_to_grass(
                        biome_id, ndvi, profile.biomes, img["open_scrub_to"],
                        ndvi_max=img.get("open_ndvi_max", 0.15), cell_m=cell, **gate)
            from .brush import regrid_biomes        # gaps and brush, by the lidar
            biome_id, _ = regrid_biomes(biome_id, ta, profile)
            zone = build_zone(biome_id, profile.biomes, reg["land"], reg.get("hard_clear"),
                              halo_m=halo_m, cell_m=cell)
            density, dclass = build_density(
                reg, profile, biome_id, zone, cell, ndvi=ndvi,
                ndvi_weight=img.get("weight", 0.4),
                veg_ndvi_min=img.get("veg_ndvi_min", 0.15),
                gap_factor=img.get("gap_factor", 0.0))

            _write_cores(writers, sp, biome_id, dclass, zone, density, cell, dem=dem_raw)
            # Vectorize this core RAW (no min-area / no simplify) so a forest that
            # crosses a seam is not dropped as two sub-threshold slivers before
            # the dissolve can weld it. min_area + simplify are applied ONCE in
            # _stitch_forests, after the weld, matching the monolith.
            cslice = sp.core_slice
            core_area = _sub_area(area, sp.r0, sp.c0, sp.r1, sp.c1)
            from .enfusion import build_vegetation_features
            veg = build_vegetation_features(biome_id[cslice], core_area, profile.biomes,
                                            dclass[cslice], min_area_m2=1.0, simplify_m=0.0)
            if len(veg):
                forest_parts.append(veg)
            if debug or (i % 8 == 0):
                print(f"    tile {i+1}/{len(specs)} done  ({time.time()-t_tiles:.0f}s elapsed)")
    finally:
        for w in writers.values():
            w.close()
        for s in sources:
            s.close()

    # --- Pass S: stitch forests + preview ----------------------------------
    t0 = time.time()
    forest_path = os.path.join(out_dir, "biome_forests.geojson")
    _stitch_forests(forest_parts, forest_path, profile, min_area_m2, simplify_m)
    _write_preview(os.path.join(out_dir, "biome_id.tif"),
                   os.path.join(out_dir, "preview.png"), profile)
    # Enfusion heightmap: stream the stitched DEM GeoTIFF to an Esri ASCII grid.
    rio.write_asc_from_tif(os.path.join(out_dir, "heightmap.tif"),
                           os.path.join(out_dir, "heightmap.asc"))
    fullrecord.write(out_dir, profile, tiles=len(specs), of=n_all, finished=True)
    print(f"  stitch  : forests + preview + heightmap.asc ({time.time()-t0:.1f}s)")
    print(f"  TOTAL   : {time.time()-t_all:.0f}s -> {out_dir}/")
    return 0


def _write_cores(writers, sp, biome_id, dclass, zone, density, cell, dem=None):
    from rasterio.windows import Window
    win = Window(sp.c0, sp.r0, sp.c1 - sp.c0, sp.r1 - sp.r0)
    h, w = sp.r1 - sp.r0, sp.c1 - sp.c0
    cs = sp.core_slice
    if dem is not None and "heightmap" in writers:
        writers["heightmap"].write(dem[cs].astype("float32"), 1, window=win)
    if biome_id is None:                     # all-ocean core -> zeros / nodata
        writers["biome_id"].write(np.zeros((h, w), "uint8"), 1, window=win)
        writers["density_class"].write(np.zeros((h, w), "uint8"), 1, window=win)
        writers["zone"].write(np.zeros((h, w), "uint8"), 1, window=win)
        writers["density"].write(np.full((h, w), -1.0, "float32"), 1, window=win)
        return
    bid = biome_id[cs]
    dc = dclass[cs]
    dens = density[cs].astype("float32").copy()
    dens[bid == 0] = -1.0                     # off-biome -> nodata (matches export.py)
    writers["biome_id"].write(bid.astype("uint8"), 1, window=win)
    writers["density_class"].write(dc.astype("uint8"), 1, window=win)
    writers["zone"].write(zone[cs].astype("uint8"), 1, window=win)
    writers["density"].write(dens, 1, window=win)


def _stitch_forests(parts, path, profile, min_area_m2=200, simplify_m=1.5):
    """Weld per-tile woody polygons across seams, then apply min_area + simplify
    ONCE on the welded result (the per-tile vectorize was raw). A forest split
    across a seam is dissolved whole, then measured against min_area_m2 — so a
    seam-straddling patch is no longer dropped as two sub-threshold slivers."""
    import geopandas as gpd
    import pandas as pd
    cols = ["biome", "cwhr", "forest_type", "leaf_type", "type", "density_class", "area_m2"]

    def _empty():
        gpd.GeoDataFrame({c: [] for c in cols}, geometry=[], crs="EPSG:4326").to_file(path, driver="GeoJSON")

    if not parts:
        _empty()
        return
    gdf = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)
    try:
        dis = gdf.dissolve(by=["biome", "density_class"], as_index=False, aggfunc="first")
        dis = dis.explode(index_parts=False).reset_index(drop=True)
        mcrs = profile_crs(profile)
        dis_m = dis.to_crs(mcrs)
        if simplify_m:
            dis_m["geometry"] = dis_m.geometry.simplify(simplify_m, preserve_topology=True)
        area = dis_m.geometry.area
        keep = dis_m[area >= min_area_m2].copy()           # threshold the WELDED polygons
        keep["area_m2"] = area[area >= min_area_m2].round(1).values
        out = keep.to_crs(4326)
        if len(out):
            out.to_file(path, driver="GeoJSON")
        else:
            _empty()
    except Exception as e:
        # Do NOT silently emit seam-split polygons — that defeats the whole
        # three-pass design. Surface it loudly; write the unwelded set so the
        # run is not lost, but make clear the weld failed.
        print(f"  WARNING: forest dissolve FAILED ({type(e).__name__}: {e}); "
              f"writing UNWELDED per-tile polygons (seams NOT merged). Re-run or "
              f"reduce core_px if this was an out-of-memory error.")
        gdf.to_file(path, driver="GeoJSON")


def profile_crs(profile):
    a = profile.raw.get("aoi") or {}
    return a.get("crs", "EPSG:26910")


def _write_preview(bigtiff, png, profile, max_px=4000):
    """Render a decimated colour preview from the biome_id BigTIFF, with a biome
    colour key down the right edge (only biomes actually present, by coverage)."""
    import rasterio
    from .export import build_colormap
    with rasterio.open(bigtiff) as ds:
        scale = max(1, int(max(ds.width, ds.height) / max_px))
        out_h, out_w = ds.height // scale, ds.width // scale
        bid = ds.read(1, out_shape=(out_h, out_w),
                      resampling=rasterio.enums.Resampling.nearest)
    cmap = build_colormap(profile.biomes)
    rgb = np.zeros((bid.shape[0], bid.shape[1], 3), "uint8")
    for code, (r, g, b, _a) in cmap.items():
        rgb[bid == code] = (r, g, b)
    rgb = _add_legend(rgb, bid, profile, cmap)
    from . import rio
    rio.write_png(png, rgb)


def _pretty(key: str) -> str:
    return key.replace("_", " ").title()


def _add_legend(rgb, bid, profile, cmap):
    """Composite a colour key onto the right edge. Returns a new RGB array."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return rgb   # PIL missing -> ship the map without a key rather than fail
    names = {b.code: _pretty(b.key) for b in profile.biomes}
    names[0] = "Ocean / none"
    # biomes present, most-covered first
    codes, counts = np.unique(bid, return_counts=True)
    order = sorted(zip(codes.tolist(), counts.tolist()), key=lambda x: -x[1])
    total = float(bid.size)
    entries = [(c, n) for c, n in order if c in names]

    H = rgb.shape[0]
    pad, sw, row = 20, 26, max(26, (H - 60) // max(len(entries), 1))
    row = min(row, 40)
    panel_w = 460
    def _font(sz):
        for name in ("Helvetica.ttc", "Arial.ttf", "DejaVuSans.ttf",
                     "/System/Library/Fonts/Helvetica.ttc"):
            try:
                return ImageFont.truetype(name, sz)
            except Exception:
                continue
        return ImageFont.load_default()
    f_title, f_item = _font(26), _font(20)

    panel = Image.new("RGB", (panel_w, H), (24, 24, 24))
    d = ImageDraw.Draw(panel)
    d.text((pad, pad), f"{profile.name}  biomes", fill=(235, 235, 235), font=f_title)
    y = pad + 44
    for code, n in entries:
        r, g, b, _a = cmap.get(code, (90, 90, 90, 255))
        if code == 0:
            r, g, b = 0, 0, 0
        d.rectangle([pad, y, pad + sw, y + sw], fill=(r, g, b),
                    outline=(80, 80, 80))
        pct = 100.0 * n / total
        d.text((pad + sw + 12, y + 3), f"{names[code]}  ({pct:.1f}%)",
               fill=(225, 225, 225), font=f_item)
        y += row
        if y > H - row:
            break
    out = Image.new("RGB", (rgb.shape[1] + panel_w, H), (24, 24, 24))
    out.paste(Image.fromarray(rgb, "RGB"), (0, 0))
    out.paste(panel, (rgb.shape[1], 0))
    return np.asarray(out)
