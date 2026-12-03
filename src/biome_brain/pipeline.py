"""Phase-1 pipeline: DEM + profile -> terrain rasters -> biome_id -> zone -> export.

A fixed sequence (not a lazy DAG) for the first milestone: fewer moving parts,
easier to reason about. Later phases can generalise this into a stage graph.
"""

from __future__ import annotations

import time

from . import rio
from .export import export_phase1
from .landcover import build_biome_id
from .profile import Profile
from .terrain import TerrainParams, build_terrain
from .zones import build_zone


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

    t0 = time.time()
    biome_id = build_biome_id(reg, profile, area.cell_m)
    t["biome_id"] = time.time() - t0

    t0 = time.time()
    zone = build_zone(biome_id, profile.biomes, reg["land"])
    t["zone"] = time.time() - t0

    t0 = time.time()
    report = export_phase1(reg, biome_id, zone, area, profile, out_root)
    t["export"] = time.time() - t0

    print("  biomes :")
    for key, b in report["biomes"].items():
        print(f"    {key:16} {b['area_pct_land']:5.1f}% land  {b['splines']:4d} splines")
    print(f"  timings: " + "  ".join(f"{k}={v:.1f}s" for k, v in t.items())
          + f"  TOTAL={sum(t.values()):.1f}s")
    print(f"  out    : {out_root}/{profile.name}/ "
          "(biome_id.tif, zone.tif, splines/biomes.geojson, preview.png, rasters/, report.json)")
    return 0
