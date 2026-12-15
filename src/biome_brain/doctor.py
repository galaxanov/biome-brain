"""Inventory / health check — what a profile has, what it needs, what to run next.

One function, `inventory(profile)`, returns a plain dict: the state of every
input (DEM, CALVEG, OSM, imagery, bathymetry) and output, each as a small record
with `ok`/`present` and a human `hint`. It is the shared brain for two front ends:

* ``biome-brain doctor <profile> [--json]`` — print it (JSON for agents).
* ``biome-brain wizard`` — ask the user about the gaps and run the next step.

No network by default; file-path and config checks only. The recommended
`next_command` lets an agent drive the tool without parsing prose.
"""

from __future__ import annotations

import glob
import os


def _exists(path: str | None) -> bool:
    return bool(path) and os.path.exists(os.path.expanduser(path))


def inventory(profile, out_root: str = "out") -> dict:
    """Return a structured report of inputs, outputs, and the next command."""
    srcs = profile.sources
    raw = profile.raw
    rep: dict = {"profile": profile.name, "checks": {}, "warnings": [], "next_command": None}
    C = rep["checks"]

    # --- DEM (window run) + lidar tiles (full run) -------------------------
    dem_path = (srcs.get("dem") or {}).get("path") or (profile.area or {}).get("window")
    C["dem_window"] = {
        "present": _exists(dem_path), "path": dem_path,
        "hint": "A single DEM GeoTIFF for a window run (`run`)." if dem_path else
                "No window DEM set (sources.dem.path / area.window).",
    }
    aoi = raw.get("aoi") or {}
    tiles_glob = aoi.get("dem_tiles")
    n_tiles = len(glob.glob(os.path.expanduser(tiles_glob))) if tiles_glob else 0
    C["dem_tiles"] = {
        "present": n_tiles > 0, "glob": tiles_glob, "count": n_tiles,
        "hint": f"{n_tiles} lidar tile(s) for the tiled full run (`run-full`)." if n_tiles
                else "No lidar tiles for the full run. Set aoi.dem_tiles or run `fetch`.",
    }

    # --- AOI geometry + Enfusion legality ----------------------------------
    legal = None
    bounds = aoi.get("bounds_utm")
    if bounds and len(bounds) == 4:
        w = abs(bounds[2] - bounds[0]); h = abs(bounds[3] - bounds[1])
        legal = (w % 256 == 0) and (h % 256 == 0)
        C["aoi"] = {
            "present": True, "bounds_utm": bounds, "size_m": [w, h],
            "faces": [int(w // 2), int(h // 2)], "enfusion_legal": legal,
            "hint": (f"{w/1000:.2f} x {h/1000:.2f} km"
                     + ("" if legal else "  -- NOT a multiple of 256 m; snap each side")),
        }
        if not legal:
            rep["warnings"].append("AOI side is not a multiple of 256 m (Enfusion 128-face rule).")
    else:
        C["aoi"] = {"present": False, "hint": "No aoi.bounds_utm for the full run."}

    # --- CALVEG (primary species source) -----------------------------------
    cal = (srcs.get("calveg") or {})
    C["calveg"] = {
        "present": _exists(cal.get("path")), "path": cal.get("path"),
        "type_field": cal.get("type_field", "CWHR_TYPE"),
        "hint": "CALVEG polygons found (primary species source)." if _exists(cal.get("path"))
                else "No CALVEG. The map will fall back to OSM + terrain rules only.",
    }
    if cal.get("path") and not _exists(cal.get("path")):
        rep["warnings"].append(f"CALVEG path set but missing: {cal.get('path')}")

    # --- OSM (secondary; network, cached) ----------------------------------
    osm_cfg = srcs.get("osm") or {}
    cache = osm_cfg.get("cache_dir")
    osm_src = osm_cfg.get("source") or ("file" if osm_cfg.get("file") else "overpass")
    C["osm"] = {
        "configured": "osm" in srcs, "source": osm_src if "osm" in srcs else None,
        "cache_dir": cache, "cache_present": _exists(cache),
        "hint": ({"geofabrik": "OSM from a Geofabrik extract (downloaded once, read offline; "
                               "--features too).",
                  "file": "OSM from a local file."}.get(
                     osm_src, "OSM from live Overpass (throttled; cached per window).")
                 if "osm" in srcs
                 else "OSM not configured (secondary land cover + exclusions off)."),
    }

    # --- imagery (NAIP tertiary; presence/density) -------------------------
    img = srcs.get("imagery") or {}
    from .imagery import SATMAP_M_PER_PX
    sfile = img.get("satmap_file")
    C["imagery"] = {
        "enabled": bool(img.get("enabled")), "year": img.get("year"),
        "satmap_m_per_px": float(img.get("satmap_m_per_px", SATMAP_M_PER_PX)),
        "satmap_file": sfile, "satmap_file_present": _exists(sfile) if sfile else None,
        "season": ((profile.output or {}).get("season") or "satellite"),
        "hint": ("NAIP NDVI on (presence + density refine); satellite map "
                 + (f"from {os.path.basename(sfile)}" if sfile else "from NAIP")
                 + (" (file MISSING: NAIP is used)" if sfile and not _exists(sfile) else "") + ".")
                if img.get("enabled")
                else "NAIP off. Density from CALVEG canopy only. Enable for the tertiary tier.",
    }

    # --- outputs -----------------------------------------------------------
    win_out = os.path.join(out_root, profile.name, "biome_id.tif")
    full_out = os.path.join(out_root, f"{profile.name}_full", "biome_id.tif")
    C["output_window"] = {"present": _exists(win_out), "path": win_out}
    C["output_full"] = {"present": _exists(full_out), "path": full_out}

    # --- recommend the next command ----------------------------------------
    prof_arg = f"profiles/{profile.name}.yaml"
    if not C["dem_window"]["present"] and not C["dem_tiles"]["present"]:
        rep["next_command"] = f"biome-brain fetch {prof_arg} --dest data/source"
        rep["next_reason"] = "No DEM or lidar tiles yet. Download source data first."
    elif C["dem_tiles"]["present"] and C["aoi"]["present"] and not C["output_full"]["present"]:
        rep["next_command"] = f"biome-brain run-full {prof_arg}"
        rep["next_reason"] = "Lidar + AOI ready; the full 1 m map has not been built."
    elif C["dem_window"]["present"] and not C["output_window"]["present"]:
        rep["next_command"] = f"biome-brain run {prof_arg}"
        rep["next_reason"] = "A window DEM is ready; run the window pipeline."
    else:
        rep["next_command"] = None
        rep["next_reason"] = "Outputs present. Edit the profile and re-run to iterate."
    return rep


def print_report(rep: dict) -> None:
    """Human-readable rendering of an inventory report."""
    tick = {True: "OK ", False: "-- "}
    print(f"biome-brain doctor: {rep['profile']}")
    order = [("dem_window", "DEM (window)"), ("dem_tiles", "Lidar tiles (full)"),
             ("aoi", "AOI"), ("calveg", "CALVEG (primary)"), ("osm", "OSM (secondary)"),
             ("imagery", "NAIP (tertiary)"), ("output_window", "Output: window"),
             ("output_full", "Output: full map")]
    for key, label in order:
        c = rep["checks"].get(key, {})
        ok = c.get("present", c.get("enabled", c.get("configured", False)))
        print(f"  [{tick[bool(ok)]}] {label:20} {c.get('hint', '')}")
    for w in rep["warnings"]:
        print(f"  !  {w}")
    if rep.get("next_command"):
        print(f"\n  next: {rep['next_command']}\n        ({rep['next_reason']})")
    else:
        print(f"\n  next: nothing required. {rep['next_reason']}")
