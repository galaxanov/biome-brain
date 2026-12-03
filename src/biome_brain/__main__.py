"""Enable `python -m biome_brain ...` (used by the web GUI to spawn runs)."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
