"""Phase-1 pipeline: DEM + profile -> terrain rasters -> biome_id -> zone -> export.

A fixed sequence (not a lazy DAG) for the first milestone: fewer moving parts,
easier to reason about. Later phases can generalise this into a stage graph.
"""

from __future__ import annotations

import os
import time

from . import rio
from .export import export_phase1
from .landcover import build_biome_id, build_landcover, confusion_table
from .profile import Profile
from .terrain import TerrainParams, build_terrain
from .zones import build_zone


def _osm_cache_dir(profile: Profile, dem_path: str) -> str:
    """Where OSM GeoPackage caches live (reused across runs)."""
    configured = (profile.sources.get("osm", {}) or {}).get("cache_dir")
    if configured:
        return configured
    base = os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data"
    return os.path.join(base, "osm_cache")


def _load_landcover(reg, area, profile, cache_dir, ttl_days, debug):
    """Populate reg with CALVEG/OSM/exclude rasters. Returns True if any
    vegetation source (CALVEG or OSM) was loaded (-> Phase 2 arbitration)."""
    from . import calveg, exclude, osm
    srcs = profile.sources
    has_veg = False

    if "osm" in srcs:
        grid, gdf = osm.landcover_grid(area, cache_dir=cache_dir, ttl_days=ttl_days)
        reg["osm_code"] = grid
        has_veg = True
        if debug:
            print(f"    osm land-cover: {len(gdf)} polygons, {int((grid>0).sum())} cells")

    cal = srcs.get("calveg") or {}
    if cal.get("path"):
        tf = cal.get("type_field", calveg.DEFAULT_TYPE_FIELD)
        cf = cal.get("cover_field", calveg.DEFAULT_COVER_FIELD)
        gdf = calveg.read_calveg(area, cal["path"], layer=cal.get("layer"), type_field=tf)
        code_grid, codes, canopy, polyid = calveg.calveg_grid(
            area, gdf, type_field=tf, cover_field=cf)
        reg["calveg_code"] = code_grid
        reg["calveg_codes"] = codes
        reg["calveg_polyid"] = polyid
        if canopy is not None:
            reg["calveg_canopy"] = canopy
        has_veg = True
        if debug:
            print(f"    calveg: {len(gdf)} polygons, {len(codes)-1} codes, "
                  f"{int((code_grid>0).sum())} cells")

    exc = profile.raw.get("exclude")
    hard, under = exclude.build_exclude(area, exc, cache_dir=cache_dir,
                                        ttl_days=ttl_days, report=debug)
    reg["hard_clear"] = hard
    reg["understory_clear"] = under
    return has_veg


def run_pipeline(profile: Profile, dem_path: str | None = None,
                 window: tuple[float, float, float, float] | None = None,
                 out_root: str = "out", debug: bool = False) -> int:
    t = {}
    dem_path = dem_path or profile.dem_path
    if not dem_path:
        print("error: no DEM path (pass --dem or set sources.dem.path / area.window)")
        return 1

    t0 = time.time()
    area, dem_raw, nodata = rio.read_dem(dem_path, window)
    t["read"] = time.time() - t0
    print(f"  grid   : {area}")

    t0 = time.time()
    params = TerrainParams.from_profile(profile.raw)
    reg = build_terrain(area, dem_raw, nodata, params)
    t["terrain"] = time.time() - t0
    print(f"  terrain: {len(reg)} rasters  land {100*reg['land'].mean():.1f}%  "
          f"ocean {100*reg['ocean'].mean():.1f}%")

    # Phase 2: load land cover if the profile declares CALVEG/OSM sources.
    phase2 = bool(profile.sources.get("calveg") or profile.sources.get("osm")
                  or profile.raw.get("exclude"))
    if phase2:
        t0 = time.time()
        cache_dir = _osm_cache_dir(profile, dem_path)
        has_veg = _load_landcover(reg, area, profile, cache_dir,
                                  ttl_days=(profile.sources.get("osm", {}) or {}).get("cache_days", 30),
                                  debug=debug)
        t["landcover"] = time.time() - t0
    else:
        has_veg = False

    t0 = time.time()
    if has_veg:
        biome_id = build_landcover(reg, profile, area.cell_m)
    else:
        biome_id = build_biome_id(reg, profile, area.cell_m)
    t["biome_id"] = time.time() - t0

    t0 = time.time()
    zone = build_zone(biome_id, profile.biomes, reg["land"], reg.get("hard_clear"))
    t["zone"] = time.time() - t0

    t0 = time.time()
    report = export_phase1(reg, biome_id, zone, area, profile, out_root)
    if has_veg:
        report["confusion"] = confusion_table(reg, profile)
        import json
        with open(os.path.join(out_root, profile.name, "report.json"), "w") as f:
            json.dump(report, f, indent=2, default=str)
    t["export"] = time.time() - t0

    print("  biomes :")
    for key, b in report["biomes"].items():
        print(f"    {key:16} {b['area_pct_land']:5.1f}% land  {b['splines']:4d} splines")
    print(f"  timings: " + "  ".join(f"{k}={v:.1f}s" for k, v in t.items())
          + f"  TOTAL={sum(t.values()):.1f}s")
    print(f"  out    : {out_root}/{profile.name}/ "
          "(biome_id.tif, zone.tif, splines/biomes.geojson, preview.png, rasters/, report.json)")
    return 0
