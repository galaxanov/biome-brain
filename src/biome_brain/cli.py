"""Command-line entry point.

    biome-brain inspect <path>     # Phase 0: report CRS/res/bounds/bands/histogram
    biome-brain fetch <profile>    # resolve + download DEM/bathy tiles for the AOI
    biome-brain run <profile>      # (Phase 1+) run the pipeline — not implemented yet
    biome-brain diff <a> <b>       # (Phase 4+) compare two runs — not implemented yet

See docs/PYTHON_PLAN.md for the full command surface and build order.
"""

from __future__ import annotations

import argparse

from . import __version__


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

    p_run = sub.add_parser("run", help="Run the Phase 1 pipeline (DEM -> biome banding)")
    p_run.add_argument("profile", help="path to a profile YAML")
    p_run.add_argument("--dem", default=None,
                       help="DEM GeoTIFF (default: sources.dem.path / area.window in the profile)")
    p_run.add_argument("--window", default=None,
                       help="clip to 'e0,n0,e1,n1' in the DEM CRS (default: full DEM)")
    p_run.add_argument("--out", default="out", help="output root directory (default: out/)")
    p_run.add_argument("--debug", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        from .inspect import inspect_path
        inspect_path(args.path, max_size=args.max_size)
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
        if not args.bathy:
            parser.error("build-dem needs at least one --bathy source")
        merge_topobathy(args.land, args.bathy, args.out, export_crs=args.export_crs,
                        min_depth_m=args.min_depth, blend_m=args.blend)
        return 0

    if args.cmd == "run":
        from .pipeline import run_pipeline
        from .profile import load_profile
        prof = load_profile(args.profile)
        window = None
        if args.window:
            try:
                parts = [float(x) for x in args.window.split(",")]
            except ValueError:
                parser.error("--window must be 'e0,n0,e1,n1' (four numbers)")
            if len(parts) != 4:
                parser.error("--window must be 'e0,n0,e1,n1' (four numbers)")
            window = tuple(parts)
        print(f"biome-brain run: {prof.name}")
        return run_pipeline(prof, dem_path=args.dem, window=window,
                            out_root=args.out, debug=args.debug)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
