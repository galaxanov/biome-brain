#!/usr/bin/env bash
# Biome Brain installer. One command to a working `biome-brain gui`.
#
#   ./install.sh            # core install
#   ./install.sh --objects  # also install the Overture building export (duckdb)
#
# Safe to re-run. It never installs system packages for you — if GDAL is
# missing it tells you the one brew command to run, then stops.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
VENV="$HERE/.venv"
WITH_OBJECTS=0
[ "${1:-}" = "--objects" ] && WITH_OBJECTS=1

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\033[1;31mxx\033[0m  %s\n' "$*" >&2; exit 1; }

# 1) Python 3.11+ — search common names, pick the first that qualifies.
PYBIN=""
for cand in python3.13 python3.12 python3.11 python3 python; do
  command -v "$cand" >/dev/null 2>&1 || continue
  if "$cand" -c 'import sys;raise SystemExit(0 if sys.version_info[:2]>=(3,11) else 1)' 2>/dev/null; then
    PYBIN="$cand"; break
  fi
done
[ -n "$PYBIN" ] || die "No Python 3.11+ found. Install it (macOS: brew install python@3.12), then re-run."
PYV=$("$PYBIN" -c 'import sys;print("%d.%d"%sys.version_info[:2])')
say "Python $PYV OK ($PYBIN)"

# 2) Virtual environment + install. Prefer uv when present (fast); else fall
#    back to the standard venv + pip.
TARGET="."; LABEL="Biome Brain"
if [ "$WITH_OBJECTS" = 1 ]; then TARGET='.[objects]'; LABEL="Biome Brain + object export (duckdb)"; fi

if command -v uv >/dev/null 2>&1; then
  say "Using uv ($(uv --version | awk '{print $2}'))"
  [ -d "$VENV" ] || uv venv --python "$PYBIN" "$VENV"
  say "Installing $LABEL"
  VIRTUAL_ENV="$VENV" uv pip install --quiet -e "$TARGET"
else
  if [ ! -d "$VENV" ]; then
    say "Creating virtual environment (.venv)"
    "$PYBIN" -m venv "$VENV"
  else
    say "Reusing existing .venv"
  fi
  # A reused venv may lack pip (e.g. made by uv). Bootstrap it.
  "$VENV/bin/python" -m pip --version >/dev/null 2>&1 \
    || "$VENV/bin/python" -m ensurepip --upgrade >/dev/null 2>&1 \
    || die "This .venv has no pip and ensurepip failed. Delete .venv and re-run, or install uv."
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  say "Installing $LABEL"
  "$VENV/bin/python" -m pip install --quiet -e "$TARGET"
fi

# 5) Smoke test — rasterio + geopandas carry their own GDAL in the wheels, so a
# system GDAL is usually not needed. If the import fails, that is when to get it.
if ! "$VENV/bin/python" -c 'import rasterio, geopandas' 2>/dev/null; then
  warn "rasterio/geopandas failed to import — the native GDAL/PROJ libraries are missing."
  if [[ "$(uname)" == "Darwin" ]]; then
    die "Run:  brew install gdal   then re-run ./install.sh"
  else
    die "Install GDAL (e.g. 'sudo apt-get install gdal-bin libgdal-dev'), then re-run ./install.sh"
  fi
fi
if "$VENV/bin/biome-brain" profiles >/dev/null 2>&1; then
  say "Install OK."
else
  warn "Installed, but 'biome-brain profiles' did not run cleanly. Check the output above."
fi

cat <<EOF

  Done. Start the control panel with:

      source .venv/bin/activate
      biome-brain gui

  Then open http://localhost:8713 in your browser.
EOF
