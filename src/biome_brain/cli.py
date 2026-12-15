"""Biome Brain: GIS layers to Arma Reforger (Enfusion) maps.

Build: run (one window -> bundle), run-full (big map, tile by tile),
bundle-full (Enfusion bundle after run-full). Bundle tools: enfusion
(import sheet; --write rewrites the vegetation outlines), trees (re-place
satellite trees), objects (re-pick building, fence and pole models). Check:
profiles, doctor, status, placements (hand-placed object site files).
Workbench: import-fbx (models and animations). Data: inspect, fetch, build-dem, lidar-canopy.
Front ends: gui (web control panel), wizard (terminal).
Add --help to any command for its flags. README.md is for people,
AGENTS.md for scripts and agents.

One build at a time on a PC: while one runs, another command that writes
exits with code 75 and says what is running. `status` shows it; the GUI too.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from . import __version__


# season.NAMES, written out so that `--help` loads no numpy
SEASON_NAMES = ("satellite", "spring", "early-summer", "summer", "indian-summer")


def _scattered_arg(text: str) -> float:
    """--scattered N: the same check as the profile's output.scattered_trees;
    `none` takes a bundle's number away (infinity)."""
    from .profile import scattered_count
    if text.strip().lower() == "none":
        return float("inf")
    try:
        return scattered_count(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="biome-brain", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_inspect = sub.add_parser("inspect", help="Inspect a raster (DEM/NAIP) or vector (CALVEG) source")
    p_inspect.add_argument("path", help="path to a .tif / .gpkg / .shp / ... source file")
    p_inspect.add_argument("--max-size", type=int, default=1024,
                           help="downsample read to at most this many px per side (default 1024)")

    p_fetch = sub.add_parser("fetch", help="Download DEM/bathy tiles covering a profile's AOI")
    p_fetch.add_argument("profile", help="path to a profile YAML (with an aoi + dem/bathy block)")
    p_fetch.add_argument("--dest", required=True, help="destination root dir (tiles go in <dest>/usgs_1m, <dest>/bathy)")
    p_fetch.add_argument("--what", choices=["all", "dem", "bathy"], default="all")
    p_fetch.add_argument("--dry-run", action="store_true", help="list tiles + sizes, download nothing")

    p_dem = sub.add_parser("build-dem", help="Merge land lidar + bathymetry into one Enfusion-ready DEM")
    p_dem.add_argument("--land", required=True, help="land DEM (lidar GeoTIFF/VRT; ocean = nodata)")
    p_dem.add_argument("--bathy", action="append", default=[],
                       help="bathymetry source (repeatable, best/finest first)")
    p_dem.add_argument("--out", required=True, help="output merged DEM path")
    p_dem.add_argument("--export-crs", default="EPSG:32610", help="output CRS (default EPSG:32610 for the generator)")
    p_dem.add_argument("--min-depth", type=float, default=None, help="clamp sea floor to this depth, e.g. -500")
    p_dem.add_argument("--blend", type=float, default=0.0, help="shoreline blend width in metres (0 = off)")
    p_dem.add_argument("--smooth-below", type=float, default=None, metavar="DEPTH_M",
                       help="reduce seabed detail past this depth in metres (e.g. 100); "
                            "ramped, nearshore stays full detail")
    p_dem.add_argument("--smooth-ramp", type=float, default=None, metavar="M",
                       help="depth over which smoothing ramps in (default: = --smooth-below)")
    p_dem.add_argument("--smooth-sigma", type=float, default=None, metavar="M",
                       help="smoothing length scale in metres for the deep seabed (default auto)")

    p_run = sub.add_parser("run", help="Build one window into an Enfusion bundle")
    p_run.add_argument("profile", help="path to a profile YAML")
    p_run.add_argument("--dem", default=None,
                       help="DEM GeoTIFF (default: sources.dem.path / area.window in the profile)")
    p_run.add_argument("--window", default=None,
                       help="clip to 'e0,n0,e1,n1' in the DEM CRS (default: full DEM)")
    p_run.add_argument("--out", default="out", help="output root directory (default: out/)")
    p_run.add_argument("--no-osm", action="store_true",
                       help="skip all OSM fetches (CALVEG + terrain only; roads/water/"
                            "buildings will not carve)")
    p_run.add_argument("--objects", action="store_true",
                       help="also export buildings + fences/walls/power as World "
                            "Editor import CSVs (out/<profile>/objects/)")
    p_run.add_argument("--objects-source", choices=["auto", "overture", "osm"],
                       default="auto",
                       help="building source for --objects (auto=Overture if "
                            "available else OSM; default: auto). Fences, walls, "
                            "power and sites always come from OSM.")
    p_run.add_argument("--features", action="store_true",
                       help="also export water, rivers, named places, lone trees "
                            "bushes and river boulders (no count limit unless the "
                            "profile sets output.limits or output.scattered_trees) "
                            "under out/<profile>/objects/, plus rivers.layer; "
                            "carves the channels into heightmap.asc")
    p_run.add_argument("--roads", action="store_true",
                       help="also export roads + trails as an Enfusion World "
                            "Editor layer (roads.layer + roads_reference.csv); "
                            "uses sources.roads, so set it to geofabrik for "
                            "full OSM trail coverage")
    p_run.add_argument("--no-seabed", action="store_true",
                       help="skip the real sea floor on the exported heightmap "
                            "(ocean keeps the flat fill). The seabed step fetches "
                            "CUDEM/GEBCO and runs only when the map has ocean.")
    p_run.add_argument("--season", choices=SEASON_NAMES, default=None,
                       help="colour of the grass: satellite (as the photo shows it), "
                            "spring, early-summer, summer or indian-summer; also sets that "
                            "season's weather. Default: output.season of the profile")
    p_run.add_argument("--debug", action="store_true")

    p_full = sub.add_parser("run-full",
                            help="Tiled full-map run at 1 m over the profile AOI (memory-bounded)")
    p_full.add_argument("profile", help="path to a profile YAML (needs an aoi + tiling block)")
    p_full.add_argument("--out", default="out", help="output root directory (default: out/)")
    p_full.add_argument("--limit-tiles", type=int, default=None,
                        help="process only the first N tiles (smoke test)")
    p_full.add_argument("--no-osm", action="store_true",
                        help="skip all OSM fetches (CALVEG + terrain only; roads/buildings "
                             "will not carve). Add OSM later with a cached re-run.")
    p_full.add_argument("--osm-source", choices=["overpass", "file", "geofabrik"],
                        default=None,
                        help="override sources.osm.source (overpass=live/throttled, "
                             "file=local Geofabrik extract, geofabrik=auto-download "
                             "the region extract). Default: profile setting.")
    p_full.add_argument("--bundle", action="store_true",
                        help="then write the full Enfusion bundle (bundle-full with "
                             "objects, features and roads) into <out>/<profile>/")
    p_full.add_argument("--season", choices=SEASON_NAMES, default=None,
                        help="with --bundle: the season of the grass and the weather, as in run")
    p_full.add_argument("--debug", action="store_true")

    p_bf = sub.add_parser("bundle-full",
                          help="Enfusion bundle (ground paint, satellite, objects, rivers, "
                               "roads) for a big map from its run-full output")
    p_bf.add_argument("profile", help="the profile YAML run-full ran with")
    p_bf.add_argument("--out", default="out", help="output root directory (default: out/)")
    p_bf.add_argument("--no-objects", action="store_true", help="skip buildings, fences, power")
    p_bf.add_argument("--no-features", action="store_true",
                      help="skip water, rivers, places, trees, bushes and rocks")
    p_bf.add_argument("--no-roads", action="store_true", help="skip roads.layer")
    p_bf.add_argument("--objects-source", choices=["auto", "overture", "osm"], default="auto")
    p_bf.add_argument("--no-seabed", action="store_true")
    p_bf.add_argument("--no-osm", action="store_true")
    p_bf.add_argument("--osm-source", choices=["overpass", "file", "geofabrik"],
                      default=None,
                      help="override sources.osm.source, as in run-full "
                           "(default: profile setting)")
    p_bf.add_argument("--season", choices=SEASON_NAMES, default=None,
                      help="the season of the grass and the weather, as in run")
    p_bf.add_argument("--debug", action="store_true")

    p_doc = sub.add_parser("doctor",
                           help="Report what a profile has / needs / should run next")
    p_doc.add_argument("profile", help="path to a profile YAML")
    p_doc.add_argument("--out", default="out", help="output root to check (default: out/)")
    p_doc.add_argument("--json", action="store_true", help="emit the report as JSON (for agents)")

    p_wiz = sub.add_parser("wizard", help="Interactive setup wizard (humans; needs a terminal)")
    p_wiz.add_argument("profile", nargs="?", default="profiles/big-sur.yaml",
                       help="starting profile YAML (default: profiles/big-sur.yaml)")
    p_wiz.add_argument("--out", default="out", help="output root directory (default: out/)")

    p_prof = sub.add_parser("profiles",
                            help="List the bundled presets (name / mode / biomes)")
    p_prof.add_argument("--dir", default="profiles",
                        help="profiles directory (default: ./profiles)")
    p_prof.add_argument("--json", action="store_true",
                        help="emit the catalog as JSON (for agents)")

    p_enf = sub.add_parser("enfusion",
                           help="Print the Enfusion import sheet for a built bundle "
                                "(exact terrain grid size + import checklist)")
    p_enf.add_argument("bundle",
                       help="path to a built bundle dir (the one holding heightmap.asc)")
    p_enf.add_argument("--write", action="store_true",
                       help="also (re)write ENFUSION_IMPORT.md and handoff/vegetation_outlines.txt "
                            "into the bundle, and with a lidar canopy its lone trees "
                            "(objects/trees.csv), as the build did")
    p_enf.add_argument("--scattered", type=_scattered_arg, default=None, metavar="N",
                       help="with --write, for a bundle built with a lidar canopy: the most trees "
                            "outside the mapped forests (groves plus lone trees); 0 for no "
                            "such trees, none for no limit; default: what the bundle was "
                            "built with")

    p_trees = sub.add_parser("trees",
                             help="Re-place a built bundle's lone trees, no re-run needed: on "
                                  "lidar crowns when it was built with a lidar canopy, else "
                                  "from satellite imagery (NAIP NDVI + colour). Rewrites the "
                                  "forest outlines to match")
    p_trees.add_argument("bundle", help="path to a built bundle dir (the one holding heightmap.asc)")
    p_trees.add_argument("--ndvi", default=None,
                         help="NDVI GeoTIFF covering the bundle (e.g. a naip_cache/ndvi_*.tif); "
                              "default: fetch NAIP and cache it in <bundle>/.naip_cache")
    p_trees.add_argument("--year", type=int, default=None, help="NAIP year when fetching")
    p_trees.add_argument("--dark-max", type=float, default=None,
                         help="brightness (0-255) a crown must stay under; default: automatic")
    p_trees.add_argument("--scattered", type=_scattered_arg, default=None, metavar="N",
                         help="the most trees outside the mapped forests (groves plus lone "
                              "trees); 0 for no such trees (mapped ones stay), none for no limit; "
                              "default: what the bundle was built with")
    p_obj = sub.add_parser("objects",
                           help="Re-pick a built bundle's building, fence, wall, pole and "
                                "guard rail models after editing objects/prefab_mapping.json "
                                "(no download, no re-run)")
    p_obj.add_argument("bundle", help="path to a built bundle dir (the one holding heightmap.asc)")
    p_sea = sub.add_parser("season",
                           help="Give a built bundle another season: grass colour on the "
                                "satellite map, grass paint and weather, from the satellite "
                                "photo it was built with (no download, no re-run)")
    p_sea.add_argument("bundle", help="path to a built bundle dir (the one holding heightmap.asc)")
    p_sea.add_argument("season", choices=SEASON_NAMES,
                       help="satellite puts the photo's own colours back")
    p_sea.add_argument("--strength", type=float, default=1.0, metavar="0..1",
                       help="how far from the photo toward the season (default: 1)")
    p_sea.add_argument("--keep-weather", action="store_true",
                       help="leave the weather as the profile has it")
    p_plc = sub.add_parser("placements",
                           help="Check hand-placed object site files (placements/<profile>/"
                                "<site>.csv) and print their problems (read-only)")
    p_plc.add_argument("paths", nargs="+", help="site files or folders of them")
    p_plc.add_argument("--bundle", default=None,
                       help="a built bundle: also say which rows lie off its map square")
    p_plc.add_argument("--json", action="store_true", help="emit the result as JSON")
    p_lid = sub.add_parser("lidar-canopy",
                           help="Canopy height (1 m) from USGS 3DEP lidar point clouds "
                                "(EPT on AWS), for real tree density")
    p_lid.add_argument("out", help="output GeoTIFF (uint8 half metres, 255 = no land)")
    p_lid.add_argument("--bounds", required=True, help="e0,n0,e1,n1 in --crs metres")
    p_lid.add_argument("--dem", required=True, help="bare-earth DEM GeoTIFF(s), a glob")
    p_lid.add_argument("--crs", default="EPSG:26910", help="grid CRS (default: EPSG:26910)")
    p_lid.add_argument("--project", action="append", required=True,
                       help="EPT project name in usgs-lidar-public (repeat for several)")
    p_lid.add_argument("--depth", type=int, default=10,
                       help="octree depth to read (10 = about 1.4 m point spacing)")
    p_lid.add_argument("--workers", type=int, default=16)
    p_fbx = sub.add_parser("import-fbx",
                           help="Import .fbx files of an addon into the running Workbench, as a model "
                                "or an animation: the file itself says which, so Workbench does not ask")
    p_fbx.add_argument("files", nargs="+", help=".fbx files inside the addon Workbench has open")
    p_fbx.add_argument("--as", dest="kind", choices=("model", "animation"), default=None,
                       help="for a file that holds both (or whose content does not tell)")
    p_fbx.add_argument("--check", action="store_true",
                       help="only say what each file would be imported as (nothing is written)")
    p_gui = sub.add_parser("gui", help="Launch the local web GUI (control panel in your browser)")
    p_gui.add_argument("--out", default="out", help="output root directory (default: out/)")
    p_gui.add_argument("--profiles", default=None, help="profiles directory (default: ./profiles)")
    p_gui.add_argument("--port", type=int, default=8713, help="port (default: 8713)")
    p_gui.add_argument("--no-browser", action="store_true", help="do not open a browser")
    p_gui.add_argument("--addons-root", default=None, metavar="PATH",
                       help="folder holding the Workbench addons the GUI builds into "
                            "(default: ~/BiomeBrain/addons)")

    p_stat = sub.add_parser("status",
                            help="Say what is building on this PC right now (read-only)")
    p_stat.add_argument("--json", action="store_true",
                        help="emit the state as JSON (for agents)")

    # A download over 20 MB never starts by itself (downloads.py).
    for p in (p_fetch, p_run, p_full, p_bf, p_wiz, p_trees, p_lid):
        p.add_argument("--allow-downloads", action="store_true",
                       help="allow downloads of over 20 MB in all (map extracts, height, photo "
                            "and lidar data). Without it the command stops and says what it "
                            "needs, how big it is and where it goes. Data already on this PC "
                            "never needs it")

    args = parser.parse_args(argv)
    given = list(sys.argv[1:] if argv is None else argv)
    from . import downloads
    downloads.begin(getattr(args, "allow_downloads", False),
                    "To allow it, run the same command with --allow-downloads:\n  "
                    + subprocess.list2cmdline(["biome-brain", *(g for g in given if g != "--allow-downloads"),
                                             "--allow-downloads"]))

    # Checked before the build lock is taken: a typing mistake is not a build.
    if args.cmd == "build-dem" and not args.bathy:
        parser.error("build-dem needs at least one --bathy source")
    if args.cmd == "season" and not 0.0 <= args.strength <= 1.0:
        parser.error("--strength must be from 0 to 1")
    if args.cmd == "run" and args.window:
        try:
            parts = [float(x) for x in args.window.split(",")]
        except ValueError:
            parser.error("--window must be 'e0,n0,e1,n1' (four numbers)")
        if len(parts) != 4:
            parser.error("--window must be 'e0,n0,e1,n1' (four numbers)")
        args.window = tuple(parts)

    # One build at a time on this PC: the commands that write take the lock
    # here (not inside run_pipeline & co, so the Python API stays lock-free).
    plan = _lock_plan(args)
    if plan is None:
        return _dispatch(args, parser)
    from . import runlock
    kind, label, fields = plan
    return runlock.locked_run(kind, label, lambda: _dispatch(args, parser),
                              cmd=["biome-brain", *given],
                              **fields)


def _lock_plan(args) -> tuple[str, str, dict] | None:
    """(kind, label, record fields) for a command that writes, None for a
    read-only one. The label is what the GUI and `status` show."""
    c = args.cmd
    if c in ("run", "run-full", "bundle-full"):
        from .webgui.server import profile_name_of       # stdlib only, no YAML load
        name = profile_name_of(args.profile) if os.path.isfile(args.profile) \
            else os.path.splitext(os.path.basename(args.profile))[0]
        out = os.path.abspath(args.out)
        if c == "run":
            return "run", f"Small map: {name}", {"profile": name,
                                                 "out_dir": os.path.join(out, name)}
        if c == "bundle-full":
            return "bundle_full", f"Bundle: {name}", {"profile": name, "bundle": name,
                                                      "out_dir": os.path.join(out, name)}
        lim = f" (first {args.limit_tiles} tiles)" if args.limit_tiles else ""
        return "run_full", f"Big map: {name}{lim}", {
            "profile": name, "bundle": name if args.bundle else "",
            "out_dir": os.path.join(out, name if args.bundle else f"{name}_full")}
    if c in ("trees", "enfusion"):
        if c == "enfusion" and not args.write:
            return None
        b = os.path.abspath(args.bundle)
        what = "Satellite trees" if c == "trees" else "Forest outlines"
        return ("trees" if c == "trees" else "enfusion_write",
                f"{what}: {os.path.basename(b)}", {"out_dir": b, "bundle": os.path.basename(b)})
    if c == "objects":
        b = os.path.abspath(args.bundle)
        return "objects", f"Object models: {os.path.basename(b)}", {
            "out_dir": b, "bundle": os.path.basename(b)}
    if c == "season":
        b = os.path.abspath(args.bundle)
        return "season", f"Season {args.season}: {os.path.basename(b)}", {
            "out_dir": b, "bundle": os.path.basename(b)}
    if c == "fetch" and not args.dry_run:
        return "fetch", f"Fetch data: {args.dest}", {"out_dir": os.path.abspath(args.dest)}
    if c == "import-fbx" and not args.check:
        one = os.path.basename(args.files[0])
        more = f" and {len(args.files) - 1} more" if len(args.files) > 1 else ""
        return "import_fbx", f"Import models: {one}{more}", {
            "out_dir": os.path.dirname(os.path.abspath(args.files[0]))}
    if c in ("build-dem", "lidar-canopy"):
        o = os.path.abspath(args.out)
        what = "Build DEM" if c == "build-dem" else "Lidar canopy"
        return (c.replace("-", "_"), f"{what}: {os.path.basename(o)}",
                {"out_dir": os.path.dirname(o)})
    return None


def _note_profile(prof, out_root: str, sub: str = "") -> None:
    """Now that the profile is loaded, put its real name in the run's record."""
    from . import runlock
    runlock.note(profile=prof.name,
                 out_dir=os.path.join(os.path.abspath(out_root), prof.name + sub))


def _season(prof, args) -> None:
    """--season over the profile's output.season."""
    if args.season:
        prof.output["season"] = args.season
        print(f"  output.season overridden -> {args.season}")


def _dispatch(args, parser) -> int:
    if args.cmd == "inspect":
        from .inspect import inspect_path
        inspect_path(args.path, max_size=args.max_size)
        return 0

    if args.cmd == "enfusion":
        from .enfusion_import import build_sheet, write_sheet
        if not os.path.exists(os.path.join(args.bundle, "heightmap.asc")):
            print(f"error: no heightmap.asc in {args.bundle} "
                  "(point at a built bundle directory)")
            return 1
        from .enfusion import VEG_OUTLINES, _forest_inputs, write_bundle_vegetation_outlines
        if args.write and args.scattered is not None:
            canopy = _forest_inputs(os.path.join(args.bundle, "handoff"))[0]
            if not (canopy and os.path.exists(canopy)):
                # without lidar this command only counts the trees trees.csv
                # holds; it cannot find or thin them to a new number
                print("error: --scattered needs a bundle built with a lidar canopy. "
                      "For this one, `biome-brain trees <bundle> --scattered N` "
                      "finds the lone trees again under the new number.")
                return 1
        print(build_sheet(args.bundle))
        if args.write:
            out = write_sheet(args.bundle)
            print(f"\n(wrote {out})")
            areas = write_bundle_vegetation_outlines(args.bundle, scattered=args.scattered)
            from .counts import refresh_totals, summary_line
            totals = refresh_totals(args.bundle)
            if totals:
                print(summary_line(totals))
            if areas is not None:
                print(f"(wrote handoff/{VEG_OUTLINES}: {areas} vegetation areas for the "
                      "Workbench plugin)")
        return 0

    if args.cmd == "trees":
        from .bundle_trees import refresh_bundle_trees
        rep = refresh_bundle_trees(args.bundle, ndvi_path=args.ndvi, year=args.year,
                                   dark_max=args.dark_max, scattered=args.scattered)
        from .counts import refresh_totals, summary_line
        totals = refresh_totals(args.bundle)
        if totals:
            print(summary_line(totals))
        print(f"trees: {rep['osm']} from OpenStreetMap + {rep['found']} from "
              f"{'the lidar canopy' if rep['source'] == 'lidar' else 'imagery'} "
              f"= {rep['total']} -> {rep['trees_csv']}")
        if rep.get("note"):
            print(f"note: {rep['note']}")
        if rep.get("areas") is not None:
            print(f"forests: {rep['areas']} areas rewritten for {rep['forest_trees']:,} trees"
                  + (f" (map total {rep['map_total']:,})" if rep.get("map_total") else ""))
        return 0
    if args.cmd == "objects":
        from .objects import refresh_bundle_objects
        rep = refresh_bundle_objects(args.bundle)
        rails = (rep.get("guardrails") or {}).get("pieces", 0)
        print(f"objects: {sum(rep['counts'].values())} rows + {rails} guard rail pieces "
              f"-> {os.path.join(args.bundle, 'objects')}")
        if rep.get("totals"):
            from .counts import summary_line
            print(summary_line(rep["totals"]))
        return 0
    if args.cmd == "season":
        from .season import apply_season
        if not os.path.exists(os.path.join(args.bundle, "manifest.json")):
            print(f"error: no manifest.json in {args.bundle} (point at a built bundle directory)")
            return 1
        try:
            apply_season(args.bundle, {"name": args.season, "strength": args.strength,
                                       "weather": not args.keep_weather})
        except ValueError as e:
            print(f"error: {e}")
            return 1
        return 0
    if args.cmd == "placements":
        import json
        from .handplaced import check
        bounds = None
        if args.bundle:
            with open(os.path.join(args.bundle, "manifest.json"), encoding="utf-8") as f:
                bounds = json.load(f)["grid"]["bounds"]
        res = check(args.paths, bounds=bounds)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            for p in res["problems"]:
                where = f"{p['site']}:{p['line']}" if p["line"] else p["site"]
                print(f"{where}: {p['level']}: {p['msg']}")
            print(f"placements: {res['files']} files, {res['rows']} rows, "
                  f"{res['errors']} errors, {res['warnings']} warnings")
        return 1 if res["errors"] else 0
    if args.cmd == "import-fbx":
        from . import fbximport
        try:
            if args.check:
                for p in args.files:
                    n = os.path.basename(p)
                    print(f"{n}: {fbximport.choose(fbximport.read(p), args.kind, n)}")
            else:
                fbximport.import_files(args.files, args.kind)
        except (fbximport.FbxError, OSError) as e:
            print(f"import-fbx: {e}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "fetch":
        import yaml
        from .fetch import fetch
        with open(args.profile) as f:
            prof = yaml.safe_load(f)
        fetch(prof, args.dest, what=args.what, dry=args.dry_run)
        return 0

    if args.cmd == "build-dem":
        from .build_dem import merge_topobathy
        merge_topobathy(args.land, args.bathy, args.out, export_crs=args.export_crs,
                        min_depth_m=args.min_depth, blend_m=args.blend,
                        smooth_below_m=args.smooth_below, smooth_ramp_m=args.smooth_ramp,
                        smooth_sigma_m=args.smooth_sigma)
        return 0

    if args.cmd == "run":
        from .pipeline import run_pipeline
        from .profile import load_profile
        prof = load_profile(args.profile)
        _note_profile(prof, args.out)
        _season(prof, args)
        window = args.window or None       # parsed in main(), before the lock
        print(f"biome-brain run: {prof.name}")
        return run_pipeline(prof, dem_path=args.dem, window=window,
                            out_root=args.out, debug=args.debug,
                            use_osm=not args.no_osm,
                            run_objects=args.objects,
                            objects_source=args.objects_source,
                            run_features=args.features,
                            run_roads=args.roads,
                            seabed=not args.no_seabed)

    if args.cmd == "run-full":
        from .tiling import run_full
        from .profile import load_profile
        prof = load_profile(args.profile)
        _note_profile(prof, args.out, "" if args.bundle else "_full")
        _season(prof, args)
        if args.osm_source:
            prof.sources.setdefault("osm", {})["source"] = args.osm_source
            print(f"  osm.source overridden -> {args.osm_source}")
        print(f"biome-brain run-full: {prof.name}")
        rc = run_full(prof, out_root=args.out, debug=args.debug,
                      limit_tiles=args.limit_tiles, use_osm=not args.no_osm)
        if rc or not args.bundle:
            return rc
        from .bundle_full import bundle_full
        return bundle_full(prof, out_root=args.out, use_osm=not args.no_osm, debug=args.debug)

    if args.cmd == "bundle-full":
        from .bundle_full import bundle_full
        from .profile import load_profile
        prof = load_profile(args.profile)
        _note_profile(prof, args.out)
        _season(prof, args)
        if args.osm_source:
            prof.sources.setdefault("osm", {})["source"] = args.osm_source
            print(f"  osm.source overridden -> {args.osm_source}")
        print(f"biome-brain bundle-full: {prof.name}")
        return bundle_full(prof, out_root=args.out, run_objects=not args.no_objects,
                           run_features=not args.no_features, run_roads=not args.no_roads,
                           objects_source=args.objects_source, seabed=not args.no_seabed,
                           use_osm=not args.no_osm, debug=args.debug)

    if args.cmd == "doctor":
        from .doctor import inventory, print_report
        from .profile import load_profile
        rep = inventory(load_profile(args.profile), out_root=args.out)
        if args.json:
            import json
            print(json.dumps(rep, indent=2, default=str))
        else:
            print_report(rep)
        return 0

    if args.cmd == "profiles":
        from .catalog import list_profiles, print_catalog, catalog_json
        infos = list_profiles(args.dir)
        if args.json:
            print(catalog_json(infos))
        else:
            print_catalog(infos)
        return 0

    if args.cmd == "wizard":
        from . import runlock
        from .wizard import run_wizard
        return run_wizard(default_profile=args.profile, out_root=args.out,
                          locked=runlock.locked_run)

    if args.cmd == "status":
        import json
        from . import runlock
        st = runlock.status()
        if args.json:
            print(json.dumps(st, indent=2))
        else:
            runlock.emit(runlock.format_status(st))
        return 0

    if args.cmd == "lidar-canopy":
        return _lidar_canopy(args)
    if args.cmd == "gui":
        from .webgui import serve
        return serve(profiles_dir=args.profiles, out_root=args.out,
                     port=args.port, open_browser=not args.no_browser,
                     addons_root=args.addons_root)

    parser.print_help()
    return 0


def _lidar_canopy(args) -> int:
    import glob
    import json
    import rasterio
    from rasterio.crs import CRS
    from rasterio.merge import merge
    from rasterio.transform import from_origin
    from .area import TerrainArea
    from .lidar import CHM_NODATA, canopy_height
    e0, n0, e1, n1 = (float(v) for v in args.bounds.split(","))
    crs = CRS.from_user_input(args.crs)
    area = TerrainArea(crs=crs, transform=from_origin(e0, n1, 1.0, 1.0), cell_m=1.0,
                       rows=int(round(n1 - n0)), cols=int(round(e1 - e0)))
    paths = sorted(glob.glob(args.dem))
    if not paths:
        print(f"error: no DEM matches {args.dem}")
        return 1
    srcs = [rasterio.open(p) for p in paths]
    try:
        nod = srcs[0].nodata
        dem, _ = merge(srcs, bounds=(e0, n0, e1, n1), res=1.0, nodata=nod, dtype="float32")
    finally:
        for s in srcs:
            s.close()
    dem = dem[0][:area.rows, :area.cols]
    chm, report = canopy_height(dem, area, args.project, max_depth=args.depth,
                                workers=args.workers, dem_nodata=nod)
    del dem
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with rasterio.open(args.out, "w", driver="GTiff", width=area.cols, height=area.rows,
                       count=1, dtype="uint8", crs=crs, transform=area.transform,
                       nodata=CHM_NODATA, compress="deflate", tiled=True,
                       BIGTIFF="IF_SAFER") as dst:
        dst.write(chm, 1)
        dst.update_tags(units="half metres above ground", source=",".join(args.project))
    with open(os.path.splitext(args.out)[0] + ".json", "w") as f:
        json.dump(report, f, indent=1)
    print(f"  canopy : {report['canopy_2m_pct_of_land']}% of land over 2 m; "
          f"datum offset {report['datum_offset_m']} m -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
