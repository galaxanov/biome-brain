"""Engine-side job runner for the web GUI.

The GUI server is stdlib-only, so it cannot touch rasterio/yaml. It spawns this
module under the project's own interpreter instead:

    python -m biome_brain.webgui.jobs info <profile.yaml>
    python -m biome_brain.webgui.jobs run  <job.json>

`info` prints the profile's current data-source defaults as JSON, to pre-fill
the form. `run` combines any dropped DEM/bathy tiles, applies the chosen source
overrides, and runs the Phase-1 pipeline — streaming its log to stdout so the
server can relay it over SSE.
"""

from __future__ import annotations

import json
import os
import sys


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
    srcs = [rasterio.open(t) for t in tiles]
    try:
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
    tmp = os.path.join(job["out_root"], "_gui_merge")
    dem = _mosaic(topo, os.path.join(tmp, "topo_mosaic.tif")) if topo else prof.dem_path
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
    print(json.dumps({
        "bounds": [b.left, b.bottom, b.right, b.top], "crs": crs,
        "cell_m": res, "png_w": w, "png_h": h,
    }))
    return 0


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
            rd["tiger"] = {"year": int(r.get("tiger_year") or 2024),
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


def cmd_run(job_path: str) -> int:
    from ..pipeline import run_pipeline
    from ..profile import load_profile

    with open(job_path) as f:
        job = json.load(f)

    out_root = job["out_root"]
    prof = load_profile(job["profile_path"])
    _apply_overrides(prof, job.get("sources") or {})

    tmp = os.path.join(out_root, "_gui_merge")
    # 1) Resolve the land/topo DEM: dropped tiles (mosaiced) or the profile default.
    topo = [t for t in (job.get("topo") or []) if t]
    if topo:
        dem = _mosaic(topo, os.path.join(tmp, "topo_mosaic.tif"))
    else:
        dem = prof.dem_path
        if not dem:
            print("error: no DEM — drop a topo tile or set the profile DEM path")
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

    # 3) Optional AOI window (square, Enfusion-sized), in the DEM CRS.
    window = job.get("window")
    if window and len(window) == 4:
        window = tuple(float(x) for x in window)
        print(f"  area   : window e0,n0,e1,n1 = "
              f"{window[0]:.0f},{window[1]:.0f},{window[2]:.0f},{window[3]:.0f}",
              flush=True)
    else:
        window = None

    print(f"biome-brain run: {prof.name}  (dem={dem})", flush=True)
    return run_pipeline(prof, dem_path=dem, window=window, out_root=out_root,
                        debug=True, use_osm=bool(job.get("use_osm", True)))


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
    if cmd == "run":
        return cmd_run(arg)
    print(f"unknown job command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
