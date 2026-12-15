"""Engine-side job runner for the web GUI.

The GUI server is stdlib-only, so it cannot touch rasterio/yaml. It spawns this
module under the project's own interpreter instead:

    python -m biome_brain.webgui.jobs info <profile.yaml>
    python -m biome_brain.webgui.jobs run  <job.json>
    python -m biome_brain.webgui.jobs sizes <job.json>

`info` prints the profile's current data-source defaults as JSON, to pre-fill
the form. `run` combines any dropped DEM/bathy tiles, applies the chosen source
overrides, and makes the map's bundle, streaming its log to stdout so the
server can relay it over SSE. With `auto_path` in the job (every build from the
"Build my map" button) it looks at the size of the terrain it ended up with:
up to choices.ONE_PIECE_MAX points a side it runs the pipeline in one go, over
that it goes piece by piece (run_full, then bundle_full, in this process).
"""

from __future__ import annotations

import json
import os
import sys


class JobError(Exception):
    """A problem with the job's input, reported as one plain line (no
    traceback) so the page can show it."""


# -------------------------------------------------------------------------
# info: surface the profile's data-source defaults for the UI form
# -------------------------------------------------------------------------
def cmd_info(profile_path: str) -> int:
    import yaml
    with open(profile_path) as f:
        d = yaml.safe_load(f) or {}
    s = d.get("sources", {}) or {}
    roads = s.get("roads") or {}
    tiger = roads.get("tiger") or {}
    osm = s.get("osm") or {}
    ofile = osm.get("file") or {}
    lc = s.get("landcover") or {}
    out = {
        "profile": d.get("profile") or os.path.basename(profile_path),
        "dem": (s.get("dem") or {}).get("path", "")
               or (d.get("area") or {}).get("window", ""),
        "calveg": (s.get("calveg") or {}).get("path", ""),
        "roads": {
            "source": roads.get("source", "tiger"),
            "tiger_year": tiger.get("year", 2024),
            "tiger_counties": ",".join(str(c) for c in (tiger.get("counties") or [])),
            "file_path": (roads.get("file") or {}).get("path", ""),
        },
        "osm": {
            "source": osm.get("source", "file"),
            "water_path": (ofile.get("water") or {}).get("path", ""),
            "building_path": (ofile.get("building") or {}).get("path", ""),
        },
        "landcover": {
            "source": lc.get("source", "none") or "none",
            "path": (lc.get("worldcover") or {}).get("path", "") or lc.get("path", ""),
        },
    }
    print(json.dumps(out))
    return 0


# -------------------------------------------------------------------------
# run: combine tiles, apply overrides, run the pipeline
# -------------------------------------------------------------------------
def _mosaic(tiles: list[str], dest: str) -> str:
    """Combine >1 DEM tiles into one GeoTIFF (rasterio.merge). One tile: as-is."""
    tiles = [os.path.expanduser(t) for t in tiles]
    if len(tiles) == 1:
        return tiles[0]
    import rasterio
    from rasterio.merge import merge as rio_merge
    print(f"  mosaic : combining {len(tiles)} DEM tiles", flush=True)
    srcs = []
    try:
        for t in tiles:
            try:
                srcs.append(rasterio.open(t))
            except Exception as e:
                raise JobError(f"cannot open terrain tile {os.path.basename(t)} "
                               f"({type(e).__name__}: {e})") from None
        _check_same_crs(srcs, tiles)
        arr, transform = rio_merge(srcs)
        meta = srcs[0].meta.copy()
        meta.update(height=arr.shape[1], width=arr.shape[2], transform=transform,
                    count=arr.shape[0])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with rasterio.open(dest, "w", **meta) as dst:
            dst.write(arr)
    finally:
        for s in srcs:
            s.close()
    print(f"  mosaic : -> {dest}  ({arr.shape[2]}x{arr.shape[1]})", flush=True)
    return dest


def _check_same_crs(srcs, tiles: list[str]) -> None:
    """Tiles can only be combined when they share one coordinate system;
    rasterio.merge would otherwise lay them out wrongly without a word."""
    named = [(os.path.basename(t), s.crs) for t, s in zip(tiles, srcs)]
    missing = [n for n, c in named if not c]
    if missing:
        raise JobError("terrain tile has no coordinate system: " + ", ".join(missing)
                       + ". Use GeoTIFFs with a CRS.")
    first_name, first = named[0]
    odd = [(n, c) for n, c in named[1:] if c != first]
    if odd:
        def label(c):
            epsg = c.to_epsg()
            return f"EPSG:{epsg}" if epsg else (c.to_string()[:60] or "unknown")
        shown = ", ".join(f"{n} ({label(c)})" for n, c in odd[:4])
        raise JobError(f"the dropped terrain tiles use different coordinate systems: "
                       f"{first_name} is {label(first)} but {shown}. Drop tiles from "
                       "one source, or reproject them to one system first.")


def _tiger_year(v) -> int:
    """TIGER year from the form; empty means 2024. Anything else is a plain error."""
    if v is None or str(v).strip() == "":
        return 2024
    try:
        y = int(str(v).strip())
    except ValueError:
        raise JobError(f"TIGER year must be a year like 2024, not \"{v}\"") from None
    if not 2000 <= y <= 2100:
        raise JobError(f"TIGER year must be a year like 2024, not {y}")
    return y


def cmd_preview(job_path: str) -> int:
    """Render a small hillshade of the (resolved) land DEM and print its world
    bounds + native cell size, so the UI can draw an area-select box on it."""
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from PIL import Image
    from ..profile import load_profile

    with open(job_path) as f:
        job = json.load(f)
    prof = load_profile(job["profile_path"])
    topo = [t for t in (job.get("topo") or []) if t]
    # The server gives each preview its own mosaic file, so a build started
    # meanwhile never shares <out>/_gui_merge/topo_mosaic.tif with it.
    mosaic = job.get("mosaic_path") or os.path.join(job["out_root"], "_gui_merge",
                                                    "topo_mosaic.tif")
    try:
        dem = _mosaic(topo, mosaic) if topo else prof.dem_path
    except JobError as e:
        print(json.dumps({"error": str(e)}))
        return 1
    if not dem or not os.path.exists(os.path.expanduser(dem)):
        print(json.dumps({"error": f"DEM not found: {dem}"}))
        return 1
    dem = os.path.expanduser(dem)

    with rasterio.open(dem) as src:
        res = abs(src.transform.a)
        sw, sh = src.width, src.height
        maxpx = 720
        scale = min(1.0, maxpx / max(sw, sh))
        w, h = max(1, round(sw * scale)), max(1, round(sh * scale))
        arr = src.read(1, out_shape=(h, w),
                       resampling=Resampling.bilinear).astype("float32")
        nod = src.nodata
        b = src.bounds
        crs = str(src.crs)

    mask = np.isfinite(arr)
    if nod is not None:
        mask &= arr != nod
    z = arr.copy()
    z[~mask] = float(np.nanmin(z[mask])) if mask.any() else 0.0
    gy, gx = np.gradient(z)
    slope = np.pi / 2 - np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = np.radians(315.0), np.radians(45.0)
    hs = np.clip(np.sin(alt) * np.sin(slope)
                 + np.cos(alt) * np.cos(slope) * np.cos(az - aspect), 0, 1)
    g = (hs * 255).astype("uint8")
    rgb = np.dstack([g, g, g])
    rgb[~mask] = (28, 52, 78)   # ocean / nodata

    out_png = job["out_png"]
    os.makedirs(os.path.dirname(out_png), exist_ok=True)
    Image.fromarray(rgb).save(out_png)

    # DEM centre in lat/lon, so the GUI can drop the hillshade onto the slippy
    # map at its real place on Earth (overlay bounds are derived client-side
    # from the metre spans, matching the Fetch map's metre->degree convention).
    center = None
    try:
        from pyproj import Transformer
        t = Transformer.from_crs(crs, 4326, always_xy=True)
        lon, lat = t.transform((b.left + b.right) / 2.0, (b.bottom + b.top) / 2.0)
        center = [lat, lon]
    except Exception:
        center = None

    print(json.dumps({
        "bounds": [b.left, b.bottom, b.right, b.top], "crs": crs,
        "cell_m": res, "png_w": w, "png_h": h, "center_lonlat": center,
    }))
    return 0


def _resample_window(dem: str, bounds, cell_m: float, out_path: str,
                     method: str = "bilinear"):
    """Crop `dem` to `bounds` (its own CRS) and resample to `cell_m`, so the
    output grid is the chosen Enfusion faces × cell size. `method="feature"`
    preserves cliffs/ridges/channels on the coarser grid (see resample.py);
    anything else uses plain bilinear. Returns out_path."""
    if method == "feature":
        from ..resample import feature_preserving_downsample
        return feature_preserving_downsample(dem, bounds, cell_m, out_path)
    import numpy as np
    import rasterio
    from rasterio.transform import Affine
    from rasterio.warp import Resampling, reproject
    e0, n0, e1, n1 = (float(x) for x in bounds)
    w = max(1, round((e1 - e0) / cell_m))
    h = max(1, round((n1 - n0) / cell_m))
    with rasterio.open(dem) as src:
        crs = src.crs
        nod = src.nodata if src.nodata is not None else -999999.0
        dst_tf = Affine.translation(e0, n1) * Affine.scale(cell_m, -cell_m)
        dst = np.full((h, w), nod, dtype="float32")
        reproject(source=rasterio.band(src, 1), destination=dst,
                  src_transform=src.transform, src_crs=crs,
                  dst_transform=dst_tf, dst_crs=crs,
                  src_nodata=src.nodata, dst_nodata=nod,
                  resampling=Resampling.bilinear)
        meta = dict(driver="GTiff", height=h, width=w, count=1, dtype="float32",
                    crs=crs, transform=dst_tf, nodata=nod, compress="deflate",
                    tiled=True)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with rasterio.open(out_path, "w", **meta) as d:
        d.write(dst, 1)
    return out_path


def _apply_overrides(prof, src: dict) -> None:
    """Mutate prof.sources in place from the UI's source selections. Only
    non-empty fields override; empty strings keep the profile default."""
    srcs = prof.sources

    cal = (src.get("calveg_path") or "").strip()
    if cal:
        srcs.setdefault("calveg", {})["path"] = cal

    r = src.get("roads") or {}
    if r.get("source"):
        rd = {"source": r["source"]}
        if r["source"] == "tiger":
            counties = [c.strip() for c in str(r.get("tiger_counties", "")).split(",")
                        if c.strip()]
            rd["tiger"] = {"year": _tiger_year(r.get("tiger_year")),
                           "counties": counties}
        elif r["source"] == "file" and (r.get("file_path") or "").strip():
            rd["file"] = {"path": r["file_path"].strip()}
        srcs["roads"] = rd

    o = src.get("osm") or {}
    if o.get("source"):
        osm = srcs.setdefault("osm", {})
        osm["source"] = o["source"]
        osm.setdefault("layers", ["water", "building"])
        if o["source"] == "file":
            f = osm.setdefault("file", {})
            if (o.get("water_path") or "").strip():
                f.setdefault("water", {}).update(
                    path=o["water_path"].strip(),
                    layer=(f.get("water") or {}).get("layer", "gis_osm_water_a_free"),
                    keep="polygon")
            if (o.get("building_path") or "").strip():
                f.setdefault("building", {}).update(
                    path=o["building_path"].strip(),
                    layer=(f.get("building") or {}).get("layer", "gis_osm_buildings_a_free"),
                    keep="polygon")

    lc = src.get("landcover") or {}
    if lc.get("source") == "worldcover" and (lc.get("path") or "").strip():
        srcs["landcover"] = {"source": "worldcover",
                             "worldcover": {"path": lc["path"].strip()}}
    elif lc.get("source") == "none":
        srcs.pop("landcover", None)


def _apply_imagery(prof, job: dict) -> None:
    """Turn on the optional NAIP/NDVI satellite refine if the job asked for it
    (`imagery_off`: turn it off even where the profile has it on)."""
    if job.get("imagery_off"):
        if prof.sources.get("imagery"):
            prof.sources["imagery"] = {**prof.sources["imagery"], "enabled": False}
        return
    if not job.get("imagery"):
        return
    img = dict(prof.sources.get("imagery") or {})
    img["enabled"] = True
    yr = job.get("imagery_year")
    if yr:
        try:
            img["year"] = int(yr)
        except (TypeError, ValueError):
            pass
    sm = job.get("imagery_satmap")
    if sm:
        img["satmap_file"] = str(sm).strip().strip('"')     # a pasted Windows path keeps its quotes
        print(f"  imagery: satellite map from {os.path.basename(img['satmap_file'])}", flush=True)
    prof.sources["imagery"] = img
    if job.get("season"):
        prof.output = {**(prof.output or {}), "season": job["season"]}
    print("  imagery: NAIP NDVI refine on (density + lone-tree detection)", flush=True)


def _use_name(prof, job: dict) -> None:
    """Build under the map's own name: the engine names the output folder after
    the profile."""
    name = job.get("map_name")
    if name:
        prof.name = prof.raw["profile"] = str(name)


def _grid_of(dem: str, window=None):
    """(cols, rows, cell_m, bounds, crs) of the terrain as it will be built, or
    None when it is not on a square grid in metres (only the one-piece path
    reads such a file)."""
    import rasterio
    with rasterio.open(dem) as s:
        cell, cell_y = abs(s.transform.a), abs(s.transform.e)
        if not s.crs or not s.crs.is_projected or abs(cell - cell_y) > 1e-6 * cell:
            return None
        b = tuple(window) if window else tuple(s.bounds)
        return (round((b[2] - b[0]) / cell), round((b[3] - b[1]) / cell), cell, b, s.crs)


def _build(prof, job: dict, out_root: str, *, dem: str, dem_source: str, window=None) -> int:
    """Make the bundle from a ready terrain file: in one piece, or piece by
    piece when the job leaves that to us and the map is big."""
    from ..pipeline import run_pipeline
    if job.get("auto_path"):
        from .choices import ONE_PIECE_MAX, in_pieces
        g = _grid_of(dem, window)
        if g and in_pieces(g[0], g[1]):
            print(f"  split  : {g[0]} x {g[1]} points is over {ONE_PIECE_MAX} a side: "
                  "made piece by piece", flush=True)
            _aoi_from_grid(prof, dem, g, out_root)
            return _run_in_pieces(prof, job, out_root)
        if g:
            print(f"  split  : {g[0]} x {g[1]} points: made in one piece", flush=True)
    return run_pipeline(prof, dem_path=dem, window=window, out_root=out_root,
                        debug=bool(job.get("debug", True)),
                        seabed=bool(job.get("seabed", True)),
                        use_osm=bool(job.get("use_osm", True)),
                        run_objects=bool(job.get("objects")),
                        objects_source=job.get("objects_source", "auto"),
                        run_features=bool(job.get("features")),
                        run_roads=bool(job.get("roads")),
                        dem_source=dem_source)


def _keep(path: str, out_root: str, full_dir: str, name: str) -> str:
    """A file the next build would overwrite (it lies in _fetch or _gui_merge)
    moves into this map's own folder: the bundle step reads it too, and may be
    run again later. Any other file stays where it is."""
    import shutil
    path = os.path.abspath(os.path.expanduser(path))
    for sub in ("_fetch", "_gui_merge"):
        root = os.path.normcase(os.path.abspath(os.path.join(out_root, sub)) + os.sep)
        if os.path.normcase(path).startswith(root):
            dest = os.path.join(os.path.abspath(full_dir), name)
            if os.path.exists(dest):
                os.remove(dest)
            shutil.move(path, dest)
            return dest
    return path


def _aoi_from_grid(prof, dem: str, grid, out_root: str) -> None:
    """Give the profile the `aoi` and `tiling` blocks run_full reads, for a
    terrain file that is already cut to the map and at its cell size."""
    import glob
    import math
    _cols, _rows, cell, b, crs = grid
    full_dir = os.path.join(out_root, f"{prof.name}_full")
    os.makedirs(full_dir, exist_ok=True)
    dem = _keep(dem, out_root, full_dir, "source_dem.tif")
    lc = prof.sources.get("landcover") or {}
    wc = (lc.get("worldcover") or {}).get("path")
    if wc:
        prof.sources["landcover"] = {**lc, "worldcover": {
            **lc["worldcover"], "path": _keep(wc, out_root, full_dir, "worldcover.tif")}}
    epsg = crs.to_epsg()
    prof.raw["aoi"] = {"crs": f"EPSG:{epsg}" if epsg else crs.to_wkt(),
                       "bounds_utm": [float(x) for x in b], "cell_m": float(cell),
                       "dem_tiles": glob.escape(dem)}
    # Each piece is padded so the widest terrain measure sees past its edge.
    reach = float(((prof.terrain or {}).get("tpi_radii_m") or {}).get("tpi_canyon", 300))
    tiling = dict(prof.raw.get("tiling") or {})
    tiling["margin_px"] = max(int(tiling.get("margin_px", 384)),
                              math.ceil(1.25 * reach / cell))
    prof.raw["tiling"] = tiling


def _run_in_pieces(prof, job: dict, out_root: str) -> int:
    """The tiled path: run_full, then bundle_full with the same choices. The
    profile as built is kept beside the pieces (<map>_full/profile.yaml), so
    the bundle can be made again without them being redone."""
    import yaml
    from ..bundle_full import bundle_full
    from ..tiling import run_full
    prof.raw["sources"] = prof.sources
    full_dir = os.path.join(out_root, f"{prof.name}_full")
    os.makedirs(full_dir, exist_ok=True)
    with open(os.path.join(full_dir, "profile.yaml"), "w", encoding="utf-8") as f:
        f.write(f"# {prof.name}: the profile this map was built with (written by the web GUI)\n")
        yaml.safe_dump(prof.raw, f, sort_keys=False)      # biome order is their priority
    debug, use_osm = bool(job.get("debug", True)), bool(job.get("use_osm", True))
    rc = run_full(prof, out_root=out_root, debug=debug,
                  limit_tiles=job.get("limit_tiles") or None, use_osm=use_osm)
    if rc:
        return rc
    return bundle_full(prof, out_root=out_root, run_objects=bool(job.get("objects")),
                       run_features=bool(job.get("features")), run_roads=bool(job.get("roads")),
                       objects_source=job.get("objects_source", "auto"),
                       seabed=bool(job.get("seabed", True)), use_osm=use_osm, debug=debug)


def _run_area(job: dict, out_root: str) -> int:
    """The profile's own area (its `aoi`), from its own terrain tiles. Those
    are a set of files, so this always goes piece by piece."""
    from ..profile import load_profile
    prof = load_profile(job["profile_path"])
    if not (prof.raw.get("aoi") or {}).get("bounds_utm"):
        raise JobError("this look has no area of its own. Pick a place on the map instead.")
    _use_name(prof, job)
    _note_run(prof, out_root)
    if job.get("osm_source"):
        prof.sources.setdefault("osm", {})["source"] = job["osm_source"]
    _apply_imagery(prof, job)
    print("  split  : the ready-made area is made piece by piece", flush=True)
    return _run_in_pieces(prof, job, out_root)


def _run_fetch(job: dict, out_root: str) -> int:
    """Fetch an SRTM DEM + WorldCover for the AOI, then run the chosen profile
    (the worldwide one by default) with OSM vectors."""
    from ..profile import load_profile
    from .. import fetch_world as fw
    from . import choices

    f = job.get("fetch") or {}
    try:
        lat, lon = float(f["lat"]), float(f["lon"])
        size_m, cell_m = float(f["size_m"]), float(f["cell_m"])
    except (KeyError, TypeError, ValueError):
        print("error: fetch mode needs lat, lon, size_m, cell_m")
        return 1

    # Live Overpass throttles; bound each query tightly so a slow mirror can't
    # stall the build. Fetch runs 3 queries (roads, water, buildings); with a
    # 45 s timeout and 2 attempts that is ~4 min worst case (seconds when
    # Overpass is healthy) instead of ~14 min. On timeout the engine carves no
    # vectors and continues — terrain + land cover still build.
    os.environ.setdefault("BIOME_OSM_TIMEOUT", "45")
    os.environ.setdefault("BIOME_OSM_RETRIES", "2")

    pdir = job.get("profiles_dir") or os.path.join(
        job.get("project_root") or os.getcwd(), "profiles")
    wp = os.path.join(pdir, "worldwide.yaml")
    if job.get("auto_path") and job.get("profile_path"):
        wp = job["profile_path"]
    if not os.path.exists(wp):
        print(f"error: worldwide profile not found: {wp}")
        return 1
    prof = load_profile(wp)
    _use_name(prof, job)
    _note_run(prof, out_root)
    cal = (prof.sources.get("calveg") or {}).get("path")
    if cal and not os.path.exists(os.path.expanduser(cal)):
        print("  NOTE   : this look's own vegetation map is not on this PC; "
              "land cover and terrain decide instead")
        prof.sources.pop("calveg")
    # Vector sources (roads, water, buildings). Default is live Overpass, but the
    # Fetch panel can pick Geofabrik (download the region extract, then offline)
    # or TIGER roads (US, per county). The engine is source-agnostic, so this is
    # the same override the My-data path uses.
    # "auto" takes the source that suits the map's size.
    roads, osm = dict(f.get("roads") or {}), dict(f.get("osm") or {})
    best = choices.osm_source(choices.in_pieces(round(size_m / cell_m)))
    for src in (roads, osm):
        if src.get("source") == "auto":
            src["source"] = best
    _apply_overrides(prof, {"roads": roads, "osm": osm})

    tmp = os.path.join(out_root, "_fetch")
    cache = os.path.join(tmp, "cache")
    print(f"biome-brain fetch: lat {lat:.5f}, lon {lon:.5f}  "
          f"{int(size_m)} m @ {cell_m:g} m", flush=True)
    dem_res = f.get("dem_res", "auto")
    preserve = bool(f.get("preserve_features", True))
    dem_out = os.path.join(tmp, "dem.tif")
    dem_info = None
    # Feature-preserving fetch: when 1 m lidar is available and we build a
    # coarser cell (e.g. 2 m), fetch at 1 m then downsample keeping cliffs,
    # ridges, channels and cuts sharp. Only the 1 m source is finer than a 2 m
    # cell; SRTM (~30 m) and 3DEP 10 m are not, so skip the fine path for those.
    if preserve and str(dem_res) in ("1", "auto") and cell_m > 1.25 \
            and size_m <= choices.FINE_FETCH_MAX:
        fine = fw.fetch_dem_3dep(lat, lon, size_m, 1.0,
                                 os.path.join(tmp, "dem_1m.tif"), cache_dir=cache, res=1)
        if fine:
            from ..resample import feature_preserving_downsample
            feature_preserving_downsample(fine["path"], fine["bounds"], cell_m, dem_out)
            dem_info = {"path": dem_out, "source": "3dep-1m+feature"}
            print(f"  grid   : 3DEP 1 m -> {cell_m:g} m, cliffs and ridges preserved",
                  flush=True)
    if dem_info is None:
        dem_info = fw.fetch_dem_auto(lat, lon, size_m, cell_m, dem_out,
                                     cache_dir=cache, res=dem_res)
    # 3DEP is land only (ocean = nodata). For a coastal map, fill the ocean
    # (and any land gaps) from the SRTM/terrain-tiles DEM, which carries GEBCO
    # bathymetry. fetch_dem builds the identical grid, so the two align. Result:
    # 1 m land cliffs plus a coarse but real sea floor, in one DEM. SRTM already
    # has bathy, so skip when the DEM did not come from 3DEP.
    if str(dem_info.get("source", "")).startswith("3dep"):
        srtm = fw.fetch_dem(lat, lon, size_m, cell_m,
                            os.path.join(tmp, "srtm.tif"), cache_dir=cache)
        merged = fw.fill_ocean_from(dem_info["path"], srtm["path"],
                                    os.path.join(tmp, "dem_topobathy.tif"))
        dem_info = {"path": merged, "source": dem_info["source"] + "+srtm-bathy"}
    # Sharpen the coast with NOAA CUDEM where it is surveyed (US): an accurate
    # ~3 m shoreline and nearshore seabed. The DEM already carries a coarse
    # seabed (SRTM/GEBCO), so overlay CUDEM only (no GEBCO re-fetch). No-op and
    # offline-safe where CUDEM has no coverage or the DEM is inland.
    if job.get("cudem", True):
        from ..build_dem import autofill_ocean_gebco
        sea = float((prof.raw.get("terrain", {}) or {}).get("ocean", {})
                    .get("sea_level_m", 0.0))
        try:
            cud = autofill_ocean_gebco(dem_info["path"],
                                       os.path.join(tmp, "dem_cudem.tif"),
                                       sea_level_m=sea, cache_dir=cache,
                                       gebco_fallback=False)
            if cud != dem_info["path"]:
                dem_info = {"path": cud, "source": dem_info["source"] + "+cudem"}
        except Exception as e:
            print(f"  WARNING: CUDEM overlay failed ({type(e).__name__}: {e})")
    wc = fw.fetch_worldcover(lat, lon, size_m, os.path.join(tmp, "worldcover.tif"),
                             cache_dir=cache)
    if wc:
        prof.sources["landcover"] = {"source": "worldcover",
                                     "worldcover": {"path": wc}}
    else:
        prof.sources.pop("landcover", None)
    rsrc = (prof.sources.get("roads") or {}).get("source", "overpass")
    osrc = (prof.sources.get("osm") or {}).get("source", "overpass")
    print(f"  vectors: roads via {rsrc}, water + buildings via {osrc}", flush=True)
    _apply_imagery(prof, job)
    return _build(prof, job, out_root, dem=dem_info["path"],
                  dem_source=dem_info.get("source", "fetch"))


def cmd_sizes(job_path: str) -> int:
    """What this job would download that is not on this PC (sizes.py), as JSON."""
    import contextlib
    from .sizes import needs
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    with contextlib.redirect_stdout(sys.stderr):
        got = needs(job)
    print(json.dumps(got))
    return 0


def _note_run(prof, out_root: str) -> None:
    """Put the profile and output folder in this run's record (runlock), for
    `biome-brain status` and for a GUI that finds the run later."""
    from .. import runlock
    runlock.note(profile=prof.name,
                 out_dir=os.path.join(os.path.abspath(out_root), prof.name))


def cmd_run(job_path: str) -> int:
    from ..profile import load_profile

    with open(job_path) as f:
        job = json.load(f)
    out_root = job["out_root"]
    from .. import downloads
    downloads.begin(bool(job.get("allow_downloads")), downloads.IN_THE_PAGE)

    # Fetch mode: build anywhere from SRTM elevation + ESA WorldCover + OSM,
    # GRM-style. Overrides the supplied-data path entirely.
    if job.get("origin") == "fetch":
        return _run_fetch(job, out_root)
    if job.get("origin") == "area":
        return _run_area(job, out_root)

    prof = load_profile(job["profile_path"])
    _use_name(prof, job)
    _note_run(prof, out_root)
    _apply_overrides(prof, job.get("sources") or {})

    tmp = os.path.join(out_root, "_gui_merge")
    # 1) Resolve the land/topo DEM: dropped tiles (mosaiced) or the profile default.
    topo = [t for t in (job.get("topo") or []) if t]
    if topo:
        dem = _mosaic(topo, os.path.join(tmp, "topo_mosaic.tif"))
    else:
        dem = prof.dem_path
        if not dem:
            print("error: no DEM. Drop a topo tile or set the profile DEM path")
            return 1

    # 2) Merge bathymetry tiles under the land DEM if any were dropped.
    bathy = [b for b in (job.get("bathy") or []) if b]
    if bathy:
        from ..build_dem import merge_topobathy
        m = job.get("merge") or {}
        merged = os.path.join(tmp, "topobathy.tif")
        print(f"  merge  : land + {len(bathy)} bathy tile(s) -> one DEM", flush=True)
        merge_topobathy(dem, [os.path.expanduser(b) for b in bathy], merged,
                        min_depth_m=m.get("min_depth"),
                        blend_m=m.get("blend", 0.0) or 0.0,
                        smooth_below_m=m.get("smooth_below"))
        dem = merged
    elif job.get("auto_bathy", True):
        # No bathy tile dropped. If the land DEM has coast, drop a coarse GEBCO
        # sea floor under the waterline so the shore has a real seabed. No-op and
        # fully offline when the DEM is inland (no edge-connected ocean).
        from ..build_dem import autofill_ocean_gebco
        ocean_cfg = (prof.raw.get("terrain", {}) or {}).get("ocean", {}) or {}
        try:
            dem = autofill_ocean_gebco(dem, os.path.join(tmp, "topobathy_auto.tif"),
                                       sea_level_m=float(ocean_cfg.get("sea_level_m", 0.0)),
                                       cache_dir=os.path.join(tmp, "cache"))
        except Exception as e:
            print(f"  WARNING: auto sea-floor fill FAILED ({type(e).__name__}: {e}); "
                  "using the land DEM as-is.")

    # 3) Optional AOI window (square, Enfusion-sized), in the DEM CRS.
    window = job.get("window")
    if window and len(window) == 4:
        window = tuple(float(x) for x in window)
        print(f"  area   : window e0,n0,e1,n1 = "
              f"{window[0]:.0f},{window[1]:.0f},{window[2]:.0f},{window[3]:.0f}",
              flush=True)
    else:
        window = None

    # 4) Resample to the chosen Enfusion cell size (faces x cell = world size).
    #    Crop to the AOI window and resample in one step, so the output grid is
    #    exactly the terrain the user picked. Without a cell_m we build at the
    #    DEM's native resolution (old behaviour).
    cell_m = job.get("cell_m")
    if cell_m:
        import rasterio
        if window is None:
            with rasterio.open(dem) as s:
                b = s.bounds
                bounds = (b.left, b.bottom, b.right, b.top)
        else:
            bounds = window
        resampled = os.path.join(tmp, "resampled.tif")
        method = "feature" if job.get("preserve_features") else "bilinear"
        dem = _resample_window(dem, bounds, float(cell_m), resampled, method=method)
        window = None  # already cropped
        tag = " (feature-preserving)" if method == "feature" else ""
        print(f"  grid   : resampled to {cell_m:g} m cell{tag}", flush=True)

    _apply_imagery(prof, job)
    print(f"biome-brain run: {prof.name}  (dem={dem})", flush=True)
    return _build(prof, job, out_root, dem=dem, window=window,
                  dem_source=f"supplied:{os.path.basename(dem)}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 2:
        print("usage: jobs.py {info <profile> | run <job.json>}", file=sys.stderr)
        return 2
    cmd, arg = argv[0], argv[1]
    if cmd == "info":
        return cmd_info(arg)
    if cmd == "preview":
        return cmd_preview(arg)
    if cmd == "sizes":
        return cmd_sizes(arg)
    if cmd == "run":
        def build() -> int:
            try:
                rc = cmd_run(arg)
                with open(arg, encoding="utf-8") as f:
                    job = json.load(f)
                if rc == 0 and job.get("auto_path") and job.get("map_name"):
                    # Written here, not only by the server: the GUI may have been
                    # closed meanwhile, and "Build my map" then goes on from
                    # these files instead of making them again.
                    from .buildplan import write_stamp
                    write_stamp(os.path.join(job["out_root"], job["map_name"]), job, True)
                return rc
            except JobError as e:
                print(f"error: {e}", flush=True)
                return 1
        # Making the map files is a build like any other: one at a time on
        # this PC. The GUI passes the run id and label in the environment.
        from .. import runlock
        return runlock.locked_run("run", "Map files", build,
                                  cmd=["biome-brain-gui", "run", arg])
    print(f"unknown job command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
