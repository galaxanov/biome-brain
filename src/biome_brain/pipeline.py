"""Phase-1 pipeline: DEM + profile -> terrain rasters -> biome_id -> zone -> export.

A fixed sequence (not a lazy DAG) for the first milestone: fewer moving parts,
easier to reason about. Later phases can generalise this into a stage graph.
"""

from __future__ import annotations

import os
import time

import numpy as np

from . import rio
from .export import export_phase1
from .landcover import build_biome_id, build_landcover, confusion_table
from .profile import Profile
from .terrain import TerrainParams, build_terrain
from .zones import build_zone
from .density import build_density


def _osm_cache_dir(profile: Profile, dem_path: str) -> str:
    """Where OSM GeoPackage caches live (reused across runs)."""
    configured = (profile.sources.get("osm", {}) or {}).get("cache_dir")
    if configured:
        return configured
    base = os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data"
    return os.path.join(base, "osm_cache")


def _load_landcover(reg, area, profile, cache_dir, ttl_days, debug, use_osm=True, roads=True,
                    hold=None):
    """Populate reg with CALVEG/OSM/exclude rasters. Returns True if any
    vegetation source (CALVEG or OSM) was loaded (-> Phase 2 arbitration).

    use_osm=False skips every OSM network fetch: no OSM land-cover fill and no
    road/water/building carving. The map builds from CALVEG + terrain alone.
    hold["roads"]: the shaped roads (roadshape.Shaped) it carved with."""
    import geopandas as gpd
    from . import calveg, exclude, osm, roads as roads_mod
    srcs = profile.sources
    has_veg = False

    osm_cfg = srcs.get("osm") or {}
    layers = set(osm_cfg.get("layers", ["water", "building"])) if use_osm else set()

    # Global land-cover slot (fills osm_code): ESA WorldCover where configured,
    # else OSM landcover polygons. WorldCover is the no-CALVEG source for regions
    # outside California; it wins the slot when set.
    lc = srcs.get("landcover") or {}
    if lc.get("source") == "worldcover":
        from . import worldcover
        wc_path = (lc.get("worldcover") or {}).get("path") or lc.get("path")
        if wc_path:
            reg["osm_code"] = worldcover.worldcover_grid(area, wc_path)
            has_veg = True
            if debug:
                print(f"    worldcover: {int((reg['osm_code'] > 0).sum())} classified cells")
        else:
            print("  WARNING: sources.landcover.source=worldcover but no path; skipping.")
    elif use_osm and "osm" in srcs and "landcover" in layers:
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
    # Roads come from the pluggable source (tiger/file/overpass), not OSM. OSM
    # supplies only the layers in osm.layers (default water+building): those are
    # left absent so build_exclude fetches them; every other layer gets an empty
    # GeoDataFrame so build_exclude carves nothing from it (no network).
    empty = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=area.crs)
    feats = {}
    try:
        feats["highway"] = roads_mod.load_roads(profile, area, cache_dir=cache_dir,
                                                ttl_days=ttl_days, use_osm=use_osm,
                                                debug=debug)
        if debug:
            print(f"    roads: {len(feats['highway'])} lines "
                  f"(source={(srcs.get('roads') or {}).get('source', 'none')})")
    except Exception as e:
        print(f"  WARNING: roads load FAILED ({type(e).__name__}: {e}); no road carve.")
        feats["highway"] = empty
    osm_src = osm_cfg.get("source", "overpass")

    # Overpass auto-fallback. Live OSM (overpass) throttles and can return
    # nothing. If the overpass roads query came back empty, treat Overpass as
    # unavailable for this run and switch roads + the water/building carve to
    # Geofabrik (reliable; downloads the region extract once, then reads offline).
    if (use_osm and (srcs.get("roads") or {}).get("source") == "overpass"
            and len(feats["highway"]) == 0):
        print("  fallback: Overpass returned no roads; switching to Geofabrik",
              flush=True)
        srcs.setdefault("roads", {})["source"] = "geofabrik"
        try:
            feats["highway"] = roads_mod.load_roads(profile, area, cache_dir=cache_dir,
                                                    ttl_days=ttl_days, use_osm=use_osm,
                                                    debug=debug)
            if debug:
                print(f"    roads: {len(feats['highway'])} lines (source=geofabrik)")
        except Exception as e:
            print(f"  WARNING: Geofabrik roads FAILED ({type(e).__name__}: {e}).")
        if osm_src == "overpass":
            osm_src = "geofabrik"            # carve water/buildings from Geofabrik too
    if len(feats["highway"]) and "dem" in reg:
        # on their bench, in smooth curves: every mask below follows these lines
        from . import roadshape
        shaped = roadshape.for_map(profile, feats["highway"], area, reg["dem"])
        if shaped is not None:
            feats["highway"] = shaped.roads
            if hold is not None:
                hold["roads"] = shaped
    fcfg = osm_cfg.get("file") or {}
    gf_dir = None                                     # resolved Geofabrik extract
    if osm_src == "geofabrik":
        from . import geofabrik
        try:
            gf_dir = geofabrik.ensure_extract(area, cache_dir=cache_dir,
                                              ttl_days=ttl_days, debug=debug)
        except Exception as e:
            print(f"  WARNING: Geofabrik extract FAILED ({type(e).__name__}: {e}); "
                  "no OSM carve.")
    _GF_KEEP = {"water": "polygon", "building": "polygon", "railway": "line"}
    for name in ("railway", "cutline", "water", "building"):
        if name not in layers:
            feats[name] = empty                       # not wanted -> carve nothing
        elif osm_src == "file":
            spec = fcfg.get(name)
            if not spec:
                print(f"  WARNING: osm.source=file but osm.file.{name} missing; skipping.")
                feats[name] = empty
                continue
            try:
                feats[name] = osm.load_features_file(area, spec["path"],
                                                     layer=spec.get("layer"),
                                                     keep_geom=spec.get("keep"))
                if debug:
                    print(f"    {name}: {len(feats[name])} features (file)")
            except Exception as e:
                print(f"  WARNING: osm.file '{name}' load FAILED ({type(e).__name__}: {e}).")
                feats[name] = empty
        elif osm_src == "geofabrik":
            from . import geofabrik
            shp = geofabrik.layer_path(gf_dir, name) if gf_dir else None
            if not shp:
                feats[name] = empty                   # layer absent in this region
                continue
            try:
                feats[name] = osm.load_features_file(area, shp,
                                                     keep_geom=_GF_KEEP.get(name))
                if debug:
                    print(f"    {name}: {len(feats[name])} features (geofabrik)")
            except Exception as e:
                print(f"  WARNING: geofabrik '{name}' load FAILED ({type(e).__name__}: {e}).")
                feats[name] = empty
        # else overpass: leave absent so build_exclude fetches it live
    carve = {}
    hard, under = exclude.build_exclude(area, exc, cache_dir=cache_dir,
                                        ttl_days=ttl_days, report=debug, features=feats,
                                        collect=carve)
    reg["hard_clear"] = hard
    reg["understory_clear"] = under
    if "building" in carve:
        reg["buildings"] = carve["building"]      # footprint mask, for the preview
    if "road_bed" in carve:
        reg["road_bed"] = carve["road_bed"]       # road surfaces, painted bare ground
        if roads:                                 # no roads exported: no decks either
            from . import bridges
            bridges.clear_beds(reg["road_bed"], feats.get("highway"), reg["dem"], area,
                               bridges.settings(getattr(profile, "output", None)))
    from .townstreets import street_ground
    street_ground(reg, feats.get("highway"), getattr(profile, "output", None), area)   # towns only
    return has_veg


def run_pipeline(profile: Profile, dem_path: str | None = None,
                 window: tuple[float, float, float, float] | None = None,
                 out_root: str = "out", debug: bool = False,
                 use_osm: bool = True, run_objects: bool = False,
                 objects_source: str = "auto", run_features: bool = False,
                 run_roads: bool = False,
                 dem_source: str | None = None,
                 seabed: bool = True) -> int:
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
                  or profile.sources.get("landcover") or profile.raw.get("exclude"))
    want_roads = bool(run_roads or (profile.output or {}).get("roads"))
    hold = {}                        # the shaped roads, once they are loaded
    if phase2:
        t0 = time.time()
        cache_dir = _osm_cache_dir(profile, dem_path)
        has_veg = _load_landcover(reg, area, profile, cache_dir,
                                  ttl_days=(profile.sources.get("osm", {}) or {}).get("cache_days", 30),
                                  debug=debug, use_osm=use_osm,
                                  roads=want_roads, hold=hold)
        t["landcover"] = time.time() - t0
    else:
        has_veg = False

    t0 = time.time()
    if has_veg:
        biome_id = build_landcover(reg, profile, area.cell_m)
    else:
        biome_id = build_biome_id(reg, profile, area.cell_m)
    if profile.refine:
        # terrain re-classing inside mapped polygons (e.g. redwood canyons)
        from .refine import apply_refine
        biome_id, moved = apply_refine(biome_id, reg, profile.biomes, profile.refine,
                                       cell_m=area.cell_m)
        if debug:
            for k, n in moved.items():
                print(f"    refine: {n * area.cell_m ** 2 / 1e4:.1f} ha to {k}")
    t["biome_id"] = time.time() - t0

    # Phase 3b: optional NAIP imagery (NDVI refine + gap carve). Soft — skipped
    # if disabled or unreachable; density then runs on the CALVEG canopy alone.
    ndvi = None
    img = profile.sources.get("imagery") or {}
    if img.get("enabled"):
        t0 = time.time()
        from .imagery import ndvi_grid, open_scrub_lidar_kwargs, open_scrub_to_grass
        icache = img.get("cache_dir") or os.path.join(
            os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data", "naip_cache")
        ndvi = ndvi_grid(area, cache_dir=icache, year=img.get("year"))
        if img.get("open_scrub_to"):
            # dry-grass openings inside mapped scrub become grassland
            # where the lidar canopy covers it, only scrub it shows as shrubless
            gate = open_scrub_lidar_kwargs(profile, area) if ndvi is not None else {}
            biome_id, opened = open_scrub_to_grass(
                biome_id, ndvi, profile.biomes, img["open_scrub_to"],
                ndvi_max=img.get("open_ndvi_max", 0.15), cell_m=area.cell_m, **gate)
            if debug and ndvi is not None:
                print(f"    naip: {opened.mean() * 100:.1f}% of the map opened from scrub "
                      f"to {img['open_scrub_to']}"
                      f"{' (lidar gate)' if gate else ''}")
        t["imagery"] = time.time() - t0
        if debug:
            print(f"    naip ndvi: {'none' if ndvi is None else 'ok'}")
    # the lidar's say on the ground: gaps in the mapped scrub, brush in the grass
    from .brush import regrid_biomes
    biome_id, brush_rep = regrid_biomes(biome_id, area, profile)
    if debug and brush_rep:
        print(f"    brush: {brush_rep['gap_ha']} ha of scrub without shrub to grass, "
              f"{brush_rep['brush_ha']} ha of shrub in the grass to scrub (lidar)")

    t0 = time.time()
    halo_m = ((profile.geometry or {}).get("zone", {}) or {}).get("halo_m", 0.0)
    zone = build_zone(biome_id, profile.biomes, reg["land"], reg.get("hard_clear"),
                      halo_m=halo_m, cell_m=area.cell_m)
    t["zone"] = time.time() - t0

    t0 = time.time()
    density, density_class = build_density(
        reg, profile, biome_id, zone, area.cell_m, ndvi=ndvi,
        ndvi_weight=img.get("weight", 0.4),
        veg_ndvi_min=img.get("veg_ndvi_min", 0.15),
        gap_factor=img.get("gap_factor", 0.0))
    t["density"] = time.time() - t0

    # The road lines, for roads.layer and for the objects kept off them: the
    # shaped ones the masks were carved with. The roads lie in the ground from
    # here on (roadshape.lay): the heightmap, the rivers and the bridges read
    # reg["dem"] with the beds; biomes and slopes came from the bare ground.
    from .roadfence import objects_on
    want_objects = bool(run_objects or objects_on(profile))
    rgdf, shaped = None, hold.get("roads")
    if shaped is not None:
        rgdf = shaped.roads
    elif want_roads or want_objects:
        from .roads import load_roads
        try:
            rgdf = load_roads(profile, area, cache_dir=_osm_cache_dir(profile, dem_path),
                              use_osm=use_osm, debug=debug)
        except Exception as e:
            if want_roads:
                raise
            print(f"  objects: WARNING: roads load FAILED ({type(e).__name__}: {e}); "
                  "fences, poles and houses are not kept off roads")
        from . import roadshape
        shaped = roadshape.for_map(profile, rgdf, area, reg["dem"])
        if shaped is not None:
            rgdf = shaped.roads
    if want_roads:
        t0 = time.time()
        from .roadshape import lay
        reg["dem"] = lay(shaped, reg["dem"], profile, ocean=reg["ocean"],
                         buildings=reg.get("buildings"), sea_level_m=params.sea_level_m)
        t["road_beds"] = time.time() - t0

    # Seabed for the exported heightmap. The terrain build fills ocean with a
    # flat nearest-land smear (fine for the biome logic, which masks ocean out),
    # but the Enfusion heightmap needs a real sea floor. Build one from the
    # pipeline's own ocean mask: CUDEM where surveyed, GEBCO + a procedural shelf
    # elsewhere. Default on; set output.seabed: false (or seabed=False) to skip.
    # Only runs when the map has ocean, so inland maps stay offline.
    heightmap_dem = None
    want_seabed = seabed and (profile.output or {}).get("seabed", True)
    if want_seabed and reg["ocean"].any():
        t0 = time.time()
        try:
            from .build_dem import seabed_from_dem
            from .terrain import fill_nodata
            sb_cache = os.path.join(
                os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data",
                "seabed_cache")
            sb, filled = seabed_from_dem(
                area, reg["dem"], area.nodata, ocean=reg["ocean"],
                cache_dir=sb_cache, log=(print if debug else (lambda *a: None)))
            if filled.any():
                hole = ~np.isfinite(sb) | (sb == area.nodata)
                if hole.any():
                    sb = fill_nodata(sb, hole)
                heightmap_dem = sb
                print(f"  seabed : real sea floor on {int(filled.sum())} "
                      f"ocean cells (deepest {float(np.nanmin(sb)):.0f} m)")
        except Exception as e:                         # network/data failure: fall back
            print(f"  seabed : skipped ({type(e).__name__}: {e}); flat ocean kept")
        t["seabed"] = time.time() - t0

    # the land runs into the sea at the game's 0 m without a step
    # (shoreline.py, output.shoreline), as bundle-full does; without it, the
    # older waterline ramp of output.beach and terrain.ocean.sea_to_zero_m
    # (the sand here is told by the NDVI alone: the colours come later)
    from .beach import shore_heights
    from .shoreline import apply_shore
    heightmap_dem, shore_rep = apply_shore(
        reg, area, profile, void=~np.isfinite(dem_raw) | (dem_raw == nodata),
        heightmap=heightmap_dem, sea_level_m=params.sea_level_m)
    beach_rep = {}
    for key in ("dem", "heightmap") if shore_rep is None else ():
        arr = reg["dem"] if key == "dem" else heightmap_dem
        if arr is None:
            continue
        zs, rep = shore_heights(arr, reg["land"], reg["ocean"], area.cell_m, profile,
                                biome_id=biome_id, reg=reg, ndvi=ndvi,
                                log=print if key == "dem" else (lambda *a: None))
        if rep:
            arr[...] = zs
            beach_rep = beach_rep or rep
    # the notch of a hand-placed model (a sea cave), after the shore (and held
    # below, after the bridge banks and the river channels)
    from . import notches
    reg["notches"] = notches.step(
        profile, area, os.path.join(out_root, profile.name),
        [g for g in (heightmap_dem, reg["dem"]) if g is not None], objects=want_objects)

    t0 = time.time()
    report = export_phase1(reg, biome_id, zone, area, profile, out_root,
                           density=density, density_class=density_class,
                           heightmap_dem=heightmap_dem)
    if has_veg:
        report["confusion"] = confusion_table(reg, profile)
    if beach_rep:
        report["beach"] = beach_rep
    if shore_rep:
        report["shoreline"] = shore_rep
    if brush_rep:
        report["brush"] = brush_rep
    # Color satellite basemap (NAIP true colour) for Enfusion's Import satellite
    # map, when imagery is on. Separate from the NDVI refine, which is grayscale.
    photo = None             # the satellite map on the terrain grid: the grass follows it
    rgb_grid = None          # the same colours on the terrain grid (tree finder)
    if img.get("enabled"):
        from .imagery import satellite_rgb, satmap_grid, SATMAP_M_PER_PX, SATMAP_MAX_PX
        icache = img.get("cache_dir") or os.path.join(
            os.path.dirname(os.path.abspath(dem_path)) if dem_path else "data", "naip_cache")
        # Render at NAIP native resolution, not the coarse heightmap cell, so the
        # satmap keeps its detail (the terrain grid can be 2 m; NAIP is ~0.6 m).
        sat_area = satmap_grid(area, m_per_px=float(img.get("satmap_m_per_px", SATMAP_M_PER_PX)),
                               max_px=int(img.get("satmap_max_px", SATMAP_MAX_PX)))
        png = os.path.join(out_root, profile.name, "satellite_map.png")
        sm = None
        if img.get("satmap_file"):
            # a satellite map from elsewhere (a QGIS export) for the terrain;
            # NAIP still feeds the NDVI refine and the tree finder, read
            # straight onto the terrain grid (no full-resolution NAIP needed)
            from .imagery import write_satmap_file
            sm = write_satmap_file(img["satmap_file"], sat_area, png)
            if sm:
                rgb_grid = satellite_rgb(area, cache_dir=icache, year=img.get("year"))
        if not sm:
            rgb = satellite_rgb(sat_area, cache_dir=icache, year=img.get("year"))
            if rgb is not None:
                rio.write_png(png, rgb)
                from PIL import Image
                rgb_grid = np.asarray(Image.fromarray(rgb, "RGB").resize(
                    (area.cols, area.rows), Image.BOX))
                sm = {"file": "satellite_map.png", "px": [sat_area.cols, sat_area.rows],
                      "cell_m": round(sat_area.cell_m, 3)}
        if sm:
            from .imagery import clean_satellite_png
            from .beach import beach_settings, bundle_sea_level
            _sc = clean_satellite_png(os.path.join(out_root, profile.name),
                                      sea_level_m=bundle_sea_level(profile.raw),
                                      beach=beach_settings(profile.output))
            report["satellite_map"] = {**sm, **(_sc or {})}
            from .grasscolor import photo_grid
            photo = photo_grid(os.path.join(out_root, profile.name), area)
            if debug:
                print(f"    satellite_map: NAIP true colour "
                      f"{sat_area.cols}x{sat_area.rows} @ {sat_area.cell_m:.2f} m")
    # Phase 5: Enfusion / Reforger handoff (forests GeoJSON + surface masks +
    # prefab mapping). On by default; set output.enfusion: false to skip.
    from .enfusion import remove_old_layers
    from . import season
    remove_old_layers(os.path.join(out_root, profile.name))
    season.forget(os.path.join(out_root, profile.name))
    if (profile.output or {}).get("enfusion", True):
        from .enfusion import export_enfusion
        # the forest outlines are written once, last: river water, bank trees
        # and roads are cut in, and the lone trees share their tree total
        hoff = export_enfusion(reg, biome_id, density_class, area, profile,
                               os.path.join(out_root, profile.name, "handoff"),
                               ndvi=ndvi, outlines=False, rgb=rgb_grid, photo=photo)
        report["handoff"] = hoff
    # Optional: man-made object export (building footprints -> World Editor CSV).
    # Off by default; enable with output.objects (true, or a settings dict
    # without `enabled: false`: roadfence.objects_on) or the run_objects
    # argument (the GUI toggle). The sources are gathered here; the models are
    # chosen last (below), on the bundle's final heights and roads.
    bundle = os.path.join(out_root, profile.name)
    odir = os.path.join(bundle, "objects")
    obj_meta = obj_mapping = None
    obj_unknown = set()
    if want_objects:
        from .objects import gather_objects, write_object_sources
        cache_dir = _osm_cache_dir(profile, dem_path)
        src, obj_mapping, obj_meta = gather_objects(
            area, profile, odir, source=objects_source, cache_dir=cache_dir,
            debug=debug, use_osm=use_osm)
        obj_unknown = write_object_sources(src, area, odir)
        del src

    # Optional: roads + trails as an Enfusion World Editor layer (roads.layer).
    # Off by default; enable with output.roads or run_roads. Uses the same
    # roads source as the vegetation carve (sources.roads), so trails come
    # through when that source is Geofabrik/OSM. Written before the features:
    # the rivers pass under its roads (roadlayer.CULVERT_MARGIN_M). The object export takes the
    # road lines (loaded above) too when no roads are exported: it keeps things off them.
    if want_roads:
        from .bridges import settings as _bridge_settings
        from .roadlayer import write_roads_layer
        rrep = write_roads_layer(
            rgdf, area, reg["dem"], os.path.join(bundle, "roads.layer"),
            ref_csv_path=os.path.join(odir, "roads_reference.csv"), debug=debug,
            guardrails=False, stripes=(profile.output or {}).get("road_stripes"),
            bridges=_bridge_settings(profile.output),
            shape=shaped.cfg if shaped is not None else None)
        report["roads"] = rrep
        if shaped is not None:
            rrep["shape"] = shaped.report
    else:
        from .bridges import clear_csv
        clear_csv(odir)
    if want_roads or want_objects:
        from .objects import write_road_lines
        write_road_lines(None if want_roads else rgdf, area, odir)

    # Optional: water bodies, rivers, and named locations (OSM) into the same
    # handoff folder. Off by default; enable with output.features or run_features.
    # After the roads: the rivers pass under them through culverts.
    want_features = bool(run_features or (profile.output or {}).get("features"))
    if want_features:
        from .features import export_features
        cache_dir = _osm_cache_dir(profile, dem_path)
        frep = export_features(reg, area, profile, odir,
                               cache_dir=cache_dir, debug=debug,
                               ndvi=ndvi, biome_id=biome_id, rgb=rgb_grid,
                               density_class=density_class,
                               roads_layer=os.path.join(bundle, "roads.layer") if want_roads else None)
        report["features"] = frep

    # the bridge banks and the river channels moved heights since: a notch keeps its floor
    notches.hold(bundle, reg["notches"])
    from .beach import beach_settings, write_beach_props
    if beach_settings(profile.output):
        # stairs, driftwood and granite stones (output.beach.props) into
        # rocks.csv, and the river boulders off the open sand (after the
        # features export, which writes rocks.csv)
        brep = write_beach_props(bundle, area, profile, biome_id=biome_id, reg=reg,
                                 ndvi=ndvi, rgb=rgb_grid, roads=rgdf)
        if brep:
            report["beach"] = {**report.get("beach", {}), "props": brep}
    if "features" in report:
        from .seating import seat_rocks             # no boulder hangs off a slope
        report["features"]["rock_seating"] = seat_rocks(bundle, area)
    roadside = streets = None
    if want_objects:
        # the fences the imagery shows beside main roads, as lines beside
        # the other object sources (output.objects.roadside_fences)
        # (they stop at every stream: without the features export the
        # waterways are loaded for this step alone, as the road lines are)
        from .roadfence import export_roadside_fences
        waters = None
        if not want_features:
            from .features import load_waters
            wcache = _osm_cache_dir(profile, dem_path)

            def waters():
                return load_waters(area, profile, cache_dir=wcache, use_osm=use_osm,
                                   debug=debug)
        roadside = export_roadside_fences(bundle, area, profile, biome_id=biome_id,
                                          dem=reg["dem"], ocean=reg.get("ocean"),
                                          dem_path=dem_path, waters=waters, debug=debug)
        # garden walls, fences, hedges and street furniture (output.objects.streetscape)
        from .streetscape import export_streetscape
        streets = export_streetscape(bundle, area, profile, roads=rgdf, ocean=reg.get("ocean"),
                                     use_osm=use_osm, debug=debug)

    # the object models and the guard rails, once the river channels are cut
    # into heightmap.asc and the road lines are final: the same step as
    # `biome-brain objects <bundle>`, so a re-pick with no edit changes nothing
    if want_objects or want_roads:
        from .objects import place_bundle_objects
        if want_objects:
            from .outcrops import write_outcrop_settings
            write_outcrop_settings(odir, profile)       # output.objects.outcrops
        orep = place_bundle_objects(bundle, area, objects=want_objects, mapping=obj_mapping,
                                    unknown=obj_unknown, debug=debug)
        rails = orep.pop("guardrails", None)
        if want_objects:
            report["objects"] = {**orep, **obj_meta}
            if roadside is not None:
                report["objects"]["roadside_detection"] = roadside
            if streets is not None:
                report["objects"]["streetscape_sources"] = streets
        if rails is not None and isinstance(report.get("roads"), dict):
            report["roads"]["guardrails"] = rails

    # the late ground paint along the edges of the open land (verge, cut
    # banks, creek fringe: output.verge / cut_bank / creek_fringe), on the
    # final roads, fences and river channels; an earlier build's is taken out
    # when the profile turns them off
    if (profile.output or {}).get("enfusion", True):
        from .groundedges import write_ground_edges
        write_ground_edges(bundle, area, profile.output, debug=debug,
                           handoff=report.get("handoff"))
    # the forest outlines and, with a lidar canopy, the lone trees, once the
    # river water, bank trees and roads are known
    if (profile.output or {}).get("enfusion", True):
        from .enfusion import (canopy_path, remove_old_trees, scattered_setting,
                               tree_budget_report, write_bundle_vegetation_outlines)
        if "features" not in report:
            # no feature export, no lone trees: not an earlier build's either
            gone = remove_old_trees(os.path.join(out_root, profile.name))
            if gone:
                print(f"  trees  : removed an earlier build's {', '.join(gone)} "
                      "(this build has no feature export)")
        notes: list = []
        scattered = scattered_setting(profile, list(area.bounds), notes)
        for note in notes:
            print(f"  trees  : note: {note}")
        n = write_bundle_vegetation_outlines(os.path.join(out_root, profile.name),
                                             crs=f"EPSG:{area.crs.to_epsg()}", bounds=list(area.bounds),
                                             canopy=canopy_path(profile),
                                             land_km2=float(reg["land"].sum()) * area.cell_m ** 2 / 1e6,
                                             scattered=scattered)
        if isinstance(report.get("handoff"), dict):
            report["handoff"]["vegetation_outlines"] = n
        tree_budget_report(os.path.join(out_root, profile.name), report)

    # the floating check: every object seated on the final heights as the plugin does
    from .grounding import check_bundle, clear_buildings
    cleared = clear_buildings(bundle)
    report["grounding"] = {**check_bundle(bundle, area), "out_of_houses": cleared}
    # how much the map asks Workbench to place (counts.py), per km2 and at most
    from .counts import report_totals
    report_totals(bundle, area, profile, report, float(reg["land"].sum()) * area.cell_m ** 2 / 1e6)

    import json
    with open(os.path.join(out_root, profile.name, "report.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    # Build manifest: version, grid, Enfusion local origin + offset, sea level,
    # elevation/seabed stats, and per-layer counts with reasons for empties.
    from .manifest import write_manifest
    write_manifest(os.path.join(out_root, profile.name), report, profile, area, reg,
                   dem_source=dem_source)
    season.finish_build(os.path.join(out_root, profile.name), profile)      # output.season
    t["export"] = time.time() - t0

    print("  biomes :")
    for key, b in report["biomes"].items():
        print(f"    {key:16} {b['area_pct_land']:5.1f}% land  {b['splines']:4d} splines")
    print(f"  timings: " + "  ".join(f"{k}={v:.1f}s" for k, v in t.items())
          + f"  TOTAL={sum(t.values()):.1f}s")
    # Enfusion import sheet: the exact terrain-creation numbers + a checklist of
    # the products this bundle holds, read from heightmap.asc (always correct).
    from .enfusion_import import write_sheet
    write_sheet(os.path.join(out_root, profile.name))

    out_abs = os.path.abspath(os.path.join(out_root, profile.name))
    print(f"  out    : {out_abs}/ "
          "(heightmap.asc, ENFUSION_IMPORT.md, manifest.json, biome_id.tif, "
          "zone.tif, splines/biomes.geojson, preview.png, rasters/, report.json)")
    return 0
