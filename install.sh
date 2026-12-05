#!/usr/bin/env bash
# Biome Brain installer. One command to a working `biome-brain gui`.
#
#   ./install.sh                 # core install
#   ./install.sh --objects       # also install the Overture building export (duckdb)
#   ./install.sh --shortcut      # also add a desktop shortcut, no prompt
#   ./install.sh --no-shortcut   # never add a desktop shortcut, no prompt
#
# With neither shortcut flag, it asks (when run in a terminal) whether to add a
# desktop shortcut that launches the GUI. Safe to re-run. It never installs
# system packages for you — if GDAL is missing it tells you the one brew
# command to run, then stops.
set -euo pipefail

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\033[1;31mxx\033[0m  %s\n' "$*" >&2; exit 1; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
VENV="$HERE/.venv"
WITH_OBJECTS=0
SHORTCUT=ask                     # ask | yes | no
for arg in "$@"; do
  case "$arg" in
    --objects)     WITH_OBJECTS=1 ;;
    --shortcut)    SHORTCUT=yes ;;
    --no-shortcut) SHORTCUT=no ;;
    *) die "Unknown option: $arg (use --objects, --shortcut, --no-shortcut)" ;;
  esac
done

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

# 6) Optional desktop shortcut that launches the GUI.
make_shortcut() {
  local desktop=""
  command -v xdg-user-dir >/dev/null 2>&1 && desktop="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
  [ -n "$desktop" ] && [ -d "$desktop" ] || desktop="$HOME/Desktop"
  if [ ! -d "$desktop" ]; then
    warn "No Desktop folder found ($desktop); skipping the shortcut."
    return 0
  fi
  local icon_src="$HERE/brand/terrain-builder-icon.png"
  if [[ "$(uname)" == "Darwin" ]]; then
    # A .app bundle (not a .command) so Finder shows the vintage icon.
    rm -f "$desktop/Biome Brain.command"       # tidy up the old-style shortcut
    local app="$desktop/Biome Brain.app"
    rm -rf "$app"
    mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
    # The app opens a Terminal window running the GUI, then exits. This keeps a
    # visible, stoppable window (Ctrl-C to quit) and avoids the "app is not open"
    # error you get when a .app's own process just blocks on a server.
    cat > "$app/Contents/MacOS/biome-brain" <<'SH'
#!/bin/bash
D="$(cd "$(dirname "$0")" && pwd)"
exec open -a Terminal "$D/../Resources/launch-gui.command"
SH
    chmod +x "$app/Contents/MacOS/biome-brain"
    # The GUI opens the browser itself, so do NOT open it here (that made two
    # tabs). Just start the server in this Terminal window.
    cat > "$app/Contents/Resources/launch-gui.command" <<SH
#!/bin/bash
cd "$HERE" || exit 1
source .venv/bin/activate
exec biome-brain gui
SH
    chmod +x "$app/Contents/Resources/launch-gui.command"
    cat > "$app/Contents/Info.plist" <<SH
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Biome Brain</string>
  <key>CFBundleDisplayName</key><string>Biome Brain</string>
  <key>CFBundleIdentifier</key><string>com.galaxanov.biomebrain</string>
  <key>CFBundleExecutable</key><string>biome-brain</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>10.13</string>
</dict>
</plist>
SH
    local made_icon=0
    if [ -f "$icon_src" ] && command -v sips >/dev/null 2>&1 \
       && command -v iconutil >/dev/null 2>&1; then
      local tmp iset ok=1
      tmp="$(mktemp -d)"; iset="$tmp/AppIcon.iconset"; mkdir -p "$iset"
      for s in 16 32 128 256 512; do
        sips -z "$s" "$s" "$icon_src" --out "$iset/icon_${s}x${s}.png" >/dev/null 2>&1 || ok=0
        sips -z "$((s*2))" "$((s*2))" "$icon_src" --out "$iset/icon_${s}x${s}@2x.png" >/dev/null 2>&1 || ok=0
      done
      if [ "$ok" = 1 ] && iconutil -c icns "$iset" -o "$app/Contents/Resources/AppIcon.icns" >/dev/null 2>&1; then
        made_icon=1
      fi
      rm -rf "$tmp"
    fi
    touch "$app"                               # nudge Finder to pick up the icon
    if [ "$made_icon" = 1 ]; then
      say "Desktop shortcut added (vintage icon): $app"
    else
      warn "Desktop shortcut added, but the icon could not be built: $app"
    fi
  else
    local f="$desktop/biome-brain.desktop"
    local icon_line=""
    [ -f "$icon_src" ] && icon_line="Icon=$icon_src"
    cat > "$f" <<SH
[Desktop Entry]
Type=Application
Name=Biome Brain
Comment=Build Arma Reforger vegetation terrain
Exec=sh -c 'cd "$HERE"; (sleep 2; xdg-open http://localhost:8713) >/dev/null 2>&1 & exec "$VENV/bin/biome-brain" gui'
Path=$HERE
Terminal=true
$icon_line
Categories=Graphics;Science;
SH
    chmod +x "$f"
    say "Desktop shortcut added: $f"
  fi
}

case "$SHORTCUT" in
  yes) make_shortcut ;;
  no)  : ;;
  ask)
    if [ -t 0 ]; then
      printf '\033[1;36m==>\033[0m Add a desktop shortcut to launch the GUI? [Y/n] '
      read -r reply || reply=""
      case "$reply" in [Nn]*) : ;; *) make_shortcut ;; esac
    fi
    ;;
esac

cat <<EOF

  Done. Start the control panel with:

      source .venv/bin/activate
      biome-brain gui

  Then open http://localhost:8713 in your browser.
EOF
