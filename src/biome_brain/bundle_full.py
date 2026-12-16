"""The Enfusion bundle for a map too big for one-window `run`.

`run-full` works tile by tile and writes the masks (biome_id, density_class,
zone), the stitched forest polygons and the DEM. A 16 km map is 268 million
cells: the terrain derivatives `run` holds for the whole window (about 15
float rasters) would need some 25 GB. The exports that make the rest of the
bundle (ground paint, satellite map, objects, bushes, rivers, roads) need far
less: the DEM, its slope and distance to the coast, the land-cover rasters
and the masks. `bundle_full` loads just those for the whole map and calls the
same exports `run` does, so a big map's bundle matches a small one's. With the
masks in uint8 and the DEM in float32 it peaks near 15 GB at 16 km.
"""

from __future__ import annotations

import json
import os
import time

import numpy as np

from . import rio
from .area import TerrainArea


def _read(path: str, dtype=None):
    import rasterio
    with rasterio.open(path) as ds:
        a = ds.read(1)
        nd = ds.nodata
    return (a.astype(dtype) if dtype else a), nd


def slope_in_strips(dem: np.ndarray, cell_m: float, rows: int = 2048, *,
                    smooth_m: float = 0.0, land: np.ndarray | None = None) -> np.ndarray:
    """Slope in degrees (float32) as terrain.build_terrain computes it (DEM
    smoothed by `smooth_m`, flat off `land`), a strip of rows at a time so the
    temporaries stay small."""
    from scipy.ndimage import gaussian_filter
    out = np.empty(dem.shape, "float32")
    n = dem.shape[0]
    sigma = smooth_m / cell_m
    halo = int(np.ceil(4 * sigma)) + 1          # the filter's reach plus the gradient's
    for r0 in range(0, n, rows):
        a, b = max(0, r0 - halo), min(n, r0 + rows + halo)
        strip = dem[a:b].astype("float32")
        if sigma > 0:
            strip = gaussian_filter(strip, sigma=sigma, mode="nearest")
        dz_r, dz_c = np.gradient(strip, cell_m)
        s = np.degrees(np.arctan(np.hypot(dz_c, dz_r))).astype("float32")
        out[r0:min(n, r0 + rows)] = s[r0 - a:r0 - a + min(rows, n - r0)]
    if land is not None:
        out[~land] = 0.0
    return out


def dist_coast(sources, area: TerrainArea, params, coarse_m: float = 2.0) -> np.ndarray:
    """Distance to the sea (m) on the full grid, from a `coarse_m` ocean mask
    (the dune and sand bands need metres, not the 8 m run-full scaffold)."""
    from .tiling import coarse_scaffold
    _ocean, dist, ca = coarse_scaffold(sources, area, coarse_m, params)
    k = coarse_m / area.cell_m
    if k >= 1 and abs(k - round(k)) < 1e-9 and dist.shape[0] * round(k) >= area.rows             and dist.shape[1] * round(k) >= area.cols:
        k = int(round(k))                     # whole cells: repeat them (exact, fast)
        full = np.repeat(np.repeat(dist, k, axis=0), k, axis=1)[:area.rows, :area.cols]
    else:                                     # a 3 m, 4 m or odd-sized grid: resample
        from rasterio.enums import Resampling
        from .tiling import _resample_to
        full = _resample_to(dist.astype("float32"), ca, area, Resampling.bilinear)
    return np.ascontiguousarray(full, dtype="float32")


def bundle_full(profile, out_root: str = "out", *, run_objects: bool = True,
                run_features: bool = True, run_roads: bool = True,
                objects_source: str = "auto", seabed: bool = True,
                use_osm: bool = True, debug: bool = False) -> int:
    from .terrain import TerrainParams, ocean_land_masks
    from .tiling import full_area, open_sources, prefetch_vectors, _tile_landcover

    t_all = time.time()
    t = {}
    area = full_area(profile)
    full_dir = os.path.join(out_root, f"{profile.name}_full")
    out_dir = os.path.join(out_root, profile.name)
    os.makedirs(out_dir, exist_ok=True)
    for f in ("biome_id.tif", "density_class.tif", "zone.tif", "heightmap.tif",
              "biome_forests.geojson"):
        if not os.path.exists(os.path.join(full_dir, f)):
            print(f"error: {full_dir}/{f} missing: run `biome-brain run-full` first")
            return 1
    from . import fullrecord
    unusable, doubts = fullrecord.check(full_dir, profile)
    if unusable:
        print(f"error: the masks in {full_dir} cannot be used: {unusable}. "
              "Run `biome-brain run-full` again first")
        return 1
    for d in doubts:
        print(f"  WARNING: the masks in {full_dir} may be old: {d}. "
              "Run `biome-brain run-full` first to make them again")
    from .enfusion import remove_old_layers
    remove_old_layers(out_dir)
    print(f"  bundle : {area.cols}x{area.rows} m from {full_dir}")

    # --- masks and terrain ---------------------------------------------------
    t0 = time.time()
    biome_id, _ = _read(os.path.join(full_dir, "biome_id.tif"))
    density_class, _ = _read(os.path.join(full_dir, "density_class.tif"))
    zone, _ = _read(os.path.join(full_dir, "zone.tif"))
    dem_raw, dem_nd = _read(os.path.join(full_dir, "heightmap.tif"), "float32")
    if dem_nd is not None and dem_nd != area.nodata:
        dem_raw[dem_raw == dem_nd] = area.nodata
    params = TerrainParams.from_profile(profile.raw)
    ocean, land, nod = ocean_land_masks(dem_raw, area.nodata, area.cell_m,
                                        params.min_ocean_area_m2, params.sea_level_m,
                                        params.flat_water_max_m)
    # no-data cells sit at sea level (the sea, a few lidar holes): the exports
    # only read heights on land, and the heightmap takes the seabed below
    dem = dem_raw
    dem[nod & ocean] = max(0.0, params.sea_level_m)
    inland = nod & ~ocean
    if inland.any():
        # an inland gap (a no-data lake, a lidar hole) takes the nearest
        # ground, as in `run`: at sea level it would be a pit in heightmap.asc
        from .terrain import fill_nodata
        dem = fill_nodata(dem, inland)
    del dem_raw
    sources = open_sources((profile.raw.get("aoi") or {}).get("dem_tiles"))
    try:
        reg = {"dem": dem, "elev": dem, "land": land, "ocean": ocean,
               "slope_deg": slope_in_strips(dem, area.cell_m, smooth_m=params.smooth_m,
                                            land=land),
               "dist_coast_m": dist_coast(sources, area, params)}
    finally:
        for s in sources:
            s.close()
    t["terrain"] = time.time() - t0
    print(f"  terrain: land {100 * land.mean():.1f}%  ocean {100 * ocean.mean():.1f}%  "
          f"({t['terrain']:.0f}s)")

    # --- land cover (CALVEG, OSM, carve masks) -------------------------------
    t0 = time.time()
    osm_cfg = profile.sources.get("osm", {}) or {}
    cache_dir = osm_cfg.get("cache_dir") or os.path.join("data", "osm_cache")
    vectors = prefetch_vectors(profile, area, cache_dir, osm_cfg.get("cache_days", 30),
                               debug=debug, use_osm=use_osm, ground=dem, hold=(hold := {}))
    _tile_landcover(reg, area, profile, vectors)
    for k in ("calveg_polyid", "calveg_canopy"):
        reg.pop(k, None)                                  # not read by the exports
    t["landcover"] = time.time() - t0

    # --- imagery --------------------------------------------------------------
    img = profile.sources.get("imagery") or {}
    ndvi = rgb_grid = None
    report = {}
    if img.get("enabled"):
        t0 = time.time()
        from .imagery import ndvi_grid, satellite_rgb, satmap_grid, SATMAP_M_PER_PX, SATMAP_MAX_PX
        icache = img.get("cache_dir") or os.path.join("data", "naip_cache")
        ndvi = ndvi_grid(area, cache_dir=icache, year=img.get("year"), max_tiles=64)
        sat_area = satmap_grid(area, m_per_px=float(img.get("satmap_m_per_px", SATMAP_M_PER_PX)),
                               max_px=int(img.get("satmap_max_px", SATMAP_MAX_PX)))
        sm = None
        if img.get("satmap_file"):
            # a satellite map from elsewhere (a QGIS export) for the terrain;
            # NAIP still feeds the NDVI refine and the tree finder, read
            # straight onto the terrain grid (no full-resolution NAIP needed)
            from .imagery import write_satmap_file
            sm = write_satmap_file(img["satmap_file"], sat_area,
                                   os.path.join(out_dir, "satellite_map.png"))
        if sm:
            report["satellite_map"] = sm
            rgb_grid = satellite_rgb(area, cache_dir=icache, year=img.get("year"), max_tiles=64)
        else:
            rgb = satellite_rgb(sat_area, cache_dir=icache, year=img.get("year"), max_tiles=64)
            if rgb is not None:
                rio.write_png(os.path.join(out_dir, "satellite_map.png"), rgb)
                from PIL import Image
                rgb_grid = np.asarray(Image.fromarray(rgb, "RGB").resize(
                    (area.cols, area.rows), Image.NEAREST))
                report["satellite_map"] = {"file": "satellite_map.png",
                                           "px": [sat_area.cols, sat_area.rows],
                                           "cell_m": round(sat_area.cell_m, 3)}
                del rgb
        t["imagery"] = time.time() - t0
        print(f"  imagery: NDVI {'ok' if ndvi is not None else 'none'}, satellite "
              f"{'ok' if rgb_grid is not None else 'none'} ({t['imagery']:.0f}s)")

    # --- road beds: from here on the heights have the roads in them; `elev` and
    # the slopes stay the bare ground the biomes were made on (roadshape.py)
    shaped = hold.get("roads")
    if run_roads:
        from .roadshape import lay
        dem = reg["dem"] = lay(shaped, dem, profile, ocean=ocean, buildings=reg.get("buildings"),
                               sea_level_m=params.sea_level_m)

    # --- heightmap (with a real sea floor) and the phase-1 rasters -----------
    t0 = time.time()
    # the waterline ramp on sand shores and the game's sea level at 0 m
    # (output.beach, terrain.ocean.sea_to_zero_m): in place, so the roads,
    # rivers and objects stand on the heights the heightmap ships
    from .beach import beach_settings, bundle_sea_level, shore_heights
    beach_cfg = beach_settings(profile.output)
    # only with output.shoreline: false (else shoreline.apply_shore, below)
    from .shoreline import apply_shore, shoreline_settings
    if shoreline_settings(profile.output) is None:
        zs, beach_rep = shore_heights(dem, land, ocean, area.cell_m, profile, biome_id=biome_id,
                                      reg=reg, ndvi=ndvi, rgb=rgb_grid)
        if beach_rep:
            dem[...] = zs
            report["beach"] = beach_rep
        del zs
    hm = dem
    if seabed and (profile.output or {}).get("seabed", True) and ocean.any():
        try:
            from .build_dem import seabed_from_dem
            from .terrain import fill_nodata
            sb, filled = seabed_from_dem(area, dem, area.nodata, ocean=ocean,
                                         cache_dir=os.path.join("data", "seabed_cache"),
                                         log=(print if debug else (lambda *a: None)))
            if filled.any():
                hole = ~np.isfinite(sb) | (sb == area.nodata)
                if hole.any():
                    sb = fill_nodata(sb, hole)
                hm = sb
                print(f"  seabed : real sea floor on {int(filled.sum())} ocean cells")
        except Exception as e:                         # network/data failure: flat sea
            print(f"  seabed : skipped ({type(e).__name__}: {e}); flat ocean kept")
    # the land runs into the sea at the game's 0 m without a step, in `dem`
    # too, so the roads, rivers and objects stand on the heights shipped
    hm, shore_rep = apply_shore(reg, area, profile, void=nod, sea_level_m=params.sea_level_m,
                                heightmap=None if hm is dem else hm)
    if hm is None:
        hm = dem
    if shore_rep:
        report["shoreline"] = shore_rep
    # the notch of a hand-placed model (a sea cave), as `run` cuts it
    from . import notches
    if hm is dem and run_objects and notches.placed(profile):
        hm = np.array(dem)
    reg["notches"] = notches.step(profile, area, out_dir, [hm], objects=run_objects)
    tif = os.path.join(out_dir, "heightmap.tif")
    rio.write_gtiff(tif, np.asarray(hm, "float32"), area, nodata=area.nodata, dtype="float32")
    if hm is not dem:
        del hm
    rio.write_asc_from_tif(tif, os.path.join(out_dir, "heightmap.asc"))
    if report.get("satellite_map"):
        # the satellite map was written before the sea floor existed: give the
        # sea a sea-floor colour and take surf and water off the cliffs now
        from .imagery import clean_satellite_png
        sc = clean_satellite_png(out_dir, sea_level_m=bundle_sea_level(profile.raw),
                                 beach=beach_cfg)
        if sc:
            report["satellite_map"].update(sc)
            print(f"  satmap : sea floor coloured on {sc['sea_px']} px, "
                  f"{sc['shore_fixed_px']} shore px cleaned")
    import shutil
    for f in ("biome_id.tif", "density_class.tif", "zone.tif", "preview.png"):
        src = os.path.join(full_dir, f)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(out_dir, f))
    cell_a = area.cell_m ** 2
    counts = np.bincount(biome_id.reshape(-1), minlength=256)
    nland = max(1, int(land.sum()))
    report.update({
        "profile": profile.name, "phase": 1, "crs": f"EPSG:{area.crs.to_epsg()}",
        "area": {"rows": area.rows, "cols": area.cols, "cell_m": area.cell_m,
                 "bounds": [round(b, 2) for b in area.bounds]},
        "land_cells": int(land.sum()), "ocean_cells": int(ocean.sum()),
        "biomes": {s.key: {"code": s.code, "cells": int(counts[s.code]),
                           "area_m2": round(int(counts[s.code]) * cell_a, 1),
                           "area_pct_land": round(100 * int(counts[s.code]) / nland, 2),
                           "splines": 0} for s in profile.biomes},
    })
    t["heightmap"] = time.time() - t0

    # --- Enfusion handoff: ground paint, vegetation outlines, mapping --------
    t0 = time.time()
    import geopandas as gpd
    from .enfusion import export_enfusion
    veg = gpd.read_file(os.path.join(full_dir, "biome_forests.geojson")).to_crs(area.crs)
    # the forest outlines are written once, last: river water, bank trees and
    # roads are cut in, and the lone trees share their tree total
    from . import season
    from .grasscolor import photo_grid
    season.forget(out_dir)
    photo = photo_grid(out_dir, area) if report.get("satellite_map") else None
    report["handoff"] = export_enfusion(reg, biome_id, density_class, area, profile,
                                        os.path.join(out_dir, "handoff"), ndvi=ndvi, veg=veg,
                                        outlines=False, rgb=rgb_grid, photo=photo)
    del veg, photo
    t["handoff"] = time.time() - t0
    print(f"  handoff: {len(report['handoff']['surface_masks'])} ground masks ({t['handoff']:.0f}s)")

    odir = os.path.join(out_dir, "objects")
    rgdf = None
    obj_meta = obj_mapping = None
    obj_unknown = set()
    if run_objects:
        # the sources here; the models are chosen last, on the final heights
        # and roads (place_bundle_objects, as in `run` and `objects`)
        t0 = time.time()
        from .objects import gather_objects, write_object_sources
        src, obj_mapping, obj_meta = gather_objects(area, profile, odir, source=objects_source,
                                                    cache_dir=cache_dir, debug=debug,
                                                    use_osm=use_osm)
        obj_unknown = write_object_sources(src, area, odir)
        del src
        t["objects"] = time.time() - t0
    if not run_roads:
        from .bridges import clear_csv
        clear_csv(odir)
    if run_roads or run_objects:
        # the object export needs the road lines too, roads exported or not:
        # it keeps fences, poles and houses off them
        t0 = time.time()
        from .roads import load_roads
        try:
            if shaped is not None:              # the lines the masks were carved with
                rgdf = shaped.roads
            else:
                rgdf = load_roads(profile, area, cache_dir=cache_dir, use_osm=use_osm, debug=debug)
        except Exception as e:
            if run_roads:
                raise
            print(f"  objects: WARNING: roads load FAILED ({type(e).__name__}: {e}); "
                  "fences, poles and houses are not kept off roads")
        if run_roads:
            from .bridges import settings as bridges_settings
            from .roadlayer import write_roads_layer
            report["roads"] = write_roads_layer(rgdf, area, dem, os.path.join(out_dir, "roads.layer"),
                                                ref_csv_path=os.path.join(odir, "roads_reference.csv"),
                                                debug=debug, guardrails=False,
                                                stripes=(profile.output or {}).get("road_stripes"),
                                                bridges=bridges_settings(profile.output),
                                                shape=shaped.cfg if shaped is not None else None)
            if shaped is not None:
                report["roads"]["shape"] = shaped.report
        from .objects import write_road_lines
        write_road_lines(None if run_roads else rgdf, area, odir)
        t["roads"] = time.time() - t0
    if run_features:
        # after the roads: the rivers pass under them through culverts
        t0 = time.time()
        from .features import export_features
        frep = export_features(reg, area, profile, odir, cache_dir=cache_dir, debug=debug,
                               ndvi=ndvi, biome_id=biome_id, rgb=rgb_grid,
                               density_class=density_class,
                               roads_layer=os.path.join(out_dir, "roads.layer") if run_roads else None)
        report["features"] = frep
        t["features"] = time.time() - t0

    # the bridge banks and the river channels moved heights since: a notch keeps its floor
    notches.hold(out_dir, reg["notches"])
    if beach_cfg:
        # stairs, driftwood and granite stones (output.beach.props) into
        # rocks.csv, and the river boulders off the open sand (after the
        # features export, which writes rocks.csv)
        from .beach import write_beach_props
        brep = write_beach_props(out_dir, area, profile, biome_id=biome_id, reg=reg,
                                 ndvi=ndvi, rgb=rgb_grid, roads=rgdf)
        if brep:
            report["beach"] = {**report.get("beach", {}), "props": brep}
    if "features" in report:
        from .seating import seat_rocks             # no boulder hangs off a slope
        report["features"]["rock_seating"] = seat_rocks(out_dir, area)
    roadside = streets = None
    if run_objects:
        # the fences the imagery shows beside main roads (output.objects.roadside_fences)
        # (they stop at every stream: without the features export the
        # waterways are loaded for this step alone)
        from .roadfence import export_roadside_fences
        waters = None
        if not run_features:
            from .features import load_waters

            def waters():
                return load_waters(area, profile, cache_dir=cache_dir, use_osm=use_osm,
                                   debug=debug)
        roadside = export_roadside_fences(out_dir, area, profile, biome_id=biome_id, dem=dem,
                                          ocean=ocean, waters=waters, debug=debug)
        # garden walls, fences, hedges and street furniture (output.objects.streetscape)
        from .streetscape import export_streetscape
        streets = export_streetscape(out_dir, area, profile, roads=rgdf, ocean=ocean,
                                     use_osm=use_osm, debug=debug)
    if run_roads or run_objects:
        # object models and guard rails on the shipped heights (river channels
        # cut) and the final road lines: the same step as `biome-brain objects`
        t0 = time.time()
        from .objects import place_bundle_objects
        if run_objects:
            from .outcrops import write_outcrop_settings
            write_outcrop_settings(odir, profile)       # output.objects.outcrops
        orep = place_bundle_objects(out_dir, area, objects=run_objects, mapping=obj_mapping,
                                    unknown=obj_unknown, debug=debug)
        rails = orep.pop("guardrails", None)
        if run_objects:
            report["objects"] = {**orep, **obj_meta}
            if roadside is not None:
                report["objects"]["roadside_detection"] = roadside
            if streets is not None:
                report["objects"]["streetscape_sources"] = streets
        if rails is not None and isinstance(report.get("roads"), dict):
            report["roads"]["guardrails"] = rails
        t["objects"] = t.get("objects", 0.0) + time.time() - t0
    # the late ground paint along the edges of the open land (verge, cut
    # banks, creek fringe: output.verge / cut_bank / creek_fringe), on the
    # final roads, fences and river channels; an earlier build's is taken out
    # when the profile turns them off
    if (profile.output or {}).get("enfusion", True):
        from .groundedges import write_ground_edges
        write_ground_edges(out_dir, area, profile.output, debug=debug,
                           handoff=report.get("handoff"))
    # the forest outlines and, with a lidar canopy, the lone trees, once the
    # river water, bank trees and roads are known
    t0 = time.time()
    from .enfusion import (canopy_path, remove_old_trees, scattered_setting,
                           tree_budget_report, write_bundle_vegetation_outlines)
    if "features" not in report:
        # no feature export, no lone trees: not an earlier build's either
        gone = remove_old_trees(out_dir)
        if gone:
            print(f"  trees  : removed an earlier build's {', '.join(gone)} "
                  "(this build has no feature export)")
    notes: list = []
    scattered = scattered_setting(profile, list(area.bounds), notes)
    for note in notes:
        print(f"  trees  : note: {note}")
    report["handoff"]["vegetation_outlines"] = write_bundle_vegetation_outlines(
        out_dir, crs=f"EPSG:{area.crs.to_epsg()}", bounds=list(area.bounds),
        canopy=canopy_path(profile), land_km2=float(land.sum()) * area.cell_m ** 2 / 1e6,
        scattered=scattered)
    tree_budget_report(out_dir, report)
    t["forests"] = time.time() - t0
    print(f"  forests: {report['handoff']['vegetation_outlines']} forest areas")
    # the floating check: every object seated on the final heights as the plugin does
    from .grounding import check_bundle, clear_buildings
    cleared = clear_buildings(out_dir)
    report["grounding"] = {**check_bundle(out_dir, area), "out_of_houses": cleared}

    # how much the map asks Workbench to place (counts.py), per km2 and at most
    from .counts import report_totals
    report_totals(out_dir, area, profile, report, float(land.sum()) * area.cell_m ** 2 / 1e6)

    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    from .manifest import write_manifest
    write_manifest(out_dir, report, profile, area, reg, dem_source="run-full")
    season.finish_build(out_dir, profile)                 # output.season
    from .enfusion_import import write_sheet
    write_sheet(out_dir)
    print("  timings: " + "  ".join(f"{k}={v:.0f}s" for k, v in t.items())
          + f"  TOTAL={time.time() - t_all:.0f}s")
    print(f"  out    : {os.path.abspath(out_dir)}")
    return 0
