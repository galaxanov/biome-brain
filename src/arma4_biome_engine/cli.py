"""Command-line entry point (stub).

Planned usage:
    biome-engine run --profile profiles/big-sur.yaml --dem DEM.tif --out outputs/

For now this only prints the version and the resolved profile path so the
package and entry point are wired up before the real pipeline lands.
"""

from __future__ import annotations

import argparse

from . import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="biome-engine", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--profile", help="path to a map profile YAML")
    args = parser.parse_args(argv)

    print(f"arma4-biome-engine {__version__}")
    if args.profile:
        print(f"profile: {args.profile}")
    print("pipeline not implemented yet — see docs/ARCHITECTURE.md and the roadmap.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
