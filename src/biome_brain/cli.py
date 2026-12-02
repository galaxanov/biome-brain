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

    p_run = sub.add_parser("run", help="Run the pipeline (Phase 1+, not implemented yet)")
    p_run.add_argument("profile", help="path to a profile YAML")
    p_run.add_argument("--out", help="output directory")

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

    if args.cmd == "run":
        print("`run` is not implemented yet — Phase 1. See docs/PYTHON_PLAN.md.")
        return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
