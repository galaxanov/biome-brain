"""Enfusion World Editor import sheet for a built map bundle.

The terrain grid size a user must type into "Create new terrain" is fixed by the
exported `heightmap.asc` (its `ncols` / `cellsize` header). Rather than make them
read the header, this module reads it and writes a plain `ENFUSION_IMPORT.md`
into the bundle with the exact numbers, which products are present, and the
import order. Written at the end of every `run`, and printable for any existing
bundle with `biome-brain enfusion <bundle>`.

Numbers come from the file, so they always match it. Enfusion menu names shift
between Reforger versions; the sheet defers those to Bohemia's docs.
"""
from __future__ import annotations

import json
import os

# Enfusion terrain structure (Bohemia's sample/Everon settings): a block is
# 32 cells (33x33 vertices), a tile is 4 blocks = 128 cells (129x129 vertices).
# Heights are stored 16-bit, so height resolution = height range / 65536.
BLOCK_CELLS = 32
BLOCKS_PER_TILE = 4
TILE = BLOCK_CELLS * BLOCKS_PER_TILE   # 128 cells per tile
HEIGHT_BITS = 65536
# Safe default vertical setup: 0.03125 m resolution -> 2048 m range (same as
# Everon). At 10% zero-offset that is ~ -205 m to +1843 m, which contains any
# real-world land+seabed map with margin. Tighten the scale for more precision.
DEFAULT_HEIGHT_SCALE = 0.03125
DEFAULT_ZERO_PCT = 10


def read_asc_header(path: str):
    """Return (ncols, nrows, cellsize, xll, yll) from an Esri ASCII grid header."""
    hdr = {}
    with open(path) as f:
        for _ in range(6):
            parts = f.readline().split()
            if len(parts) == 2:
                hdr[parts[0].lower()] = parts[1]
    return (int(hdr["ncols"]), int(hdr["nrows"]), float(hdr["cellsize"]),
            float(hdr.get("xllcorner", 0.0)), float(hdr.get("yllcorner", 0.0)))


def terrain_params(ncols: int, nrows: int, cellsize: float) -> dict:
    """Enfusion terrain-creation numbers derived from the heightmap grid."""
    square = ncols == nrows
    legal = (ncols % TILE == 0) and (nrows % TILE == 0)
    p = {
        "grid_points": [ncols, nrows],
        "cell_m": cellsize,
        "world_m": [round(ncols * cellsize, 3), round(nrows * cellsize, 3)],
        "tile_resolution": TILE,
        "blocks_per_tile": BLOCKS_PER_TILE,
        "tiles": [ncols // TILE, nrows // TILE] if legal else None,
        "height_scale": DEFAULT_HEIGHT_SCALE,
        "height_range_m": round(DEFAULT_HEIGHT_SCALE * HEIGHT_BITS, 1),
        "zero_height_pct": DEFAULT_ZERO_PCT,
        "square": square,
        "tile_legal": legal,
    }
    if not legal:
        # nearest legal grid sizes, so the user can re-window to a clean build
        p["nearest_legal"] = [
            [(ncols // TILE) * TILE, (ncols // TILE + 1) * TILE],
            [(nrows // TILE) * TILE, (nrows // TILE + 1) * TILE],
        ]
    return p


def _present(bundle_dir: str):
    """Which products the bundle actually holds, with counts where cheap to read."""
    j = {}
    rep = os.path.join(bundle_dir, "report.json")
    if os.path.exists(rep):
        try:
            with open(rep) as f:
                j = json.load(f)
        except Exception:
            j = {}

    def has(rel):
        return os.path.exists(os.path.join(bundle_dir, rel))

    roads = (j.get("roads") or {}).get("counts") or {}
    objs = (j.get("objects") or {}).get("counts") or {}
    items = []
    items.append(("Heightmap (land + seabed)", has("heightmap.asc"), "heightmap.asc"))
    items.append(("Satellite map", has("satellite_map.png"), "satellite_map.png"))
    items.append(("Roads + trails", has("roads.layer"),
                  f"roads.layer ({roads.get('splines', '?')} splines)"
                  if has("roads.layer") else "roads.layer (run with --roads)"))
    marks = (j.get("roads") or {}).get("markings") or {}
    if has("road_markings.layer") and marks.get("lines"):
        items.append(("Painted road lines", True,
                      f"road_markings.layer ({marks['lines']} lines)"))
    items.append(("Buildings", has("objects/buildings.csv"),
                  f"objects/buildings.csv ({objs.get('buildings', '?')})"
                  if has("objects/buildings.csv") else "objects/buildings.csv (--objects)"))
    items.append(("Fences", has("objects/fences.csv"),
                  f"objects/fences.csv ({objs.get('fence', '?')})"
                  if has("objects/fences.csv") else "objects/fences.csv (--objects)"))
    if has("objects/roadside_fences.csv"):
        items.append(("Road-side fences", True, "objects/roadside_fences.csv "
                      f"({objs.get('roadside_fence', '?')})"))
    if objs.get("handplaced"):
        items.append(("Placed by hand", True, "objects/handplaced.csv "
                      f"({objs['handplaced']}, from placements/<profile>/*.csv)"))
    items.append(("Power poles", has("objects/powerlines.csv"),
                  f"objects/powerlines.csv ({objs.get('powerline', '?')})"
                  if has("objects/powerlines.csv") else "objects/powerlines.csv (--objects)"))
    rails = ((j.get("roads") or {}).get("guardrails") or {}).get("pieces", "?")
    items.append(("Guard rails", has("objects/guardrails.csv"),
                  f"objects/guardrails.csv ({rails})" if has("objects/guardrails.csv")
                  else "objects/guardrails.csv (--roads; main roads with a drop beside them)"))
    if has("objects/outcrops.csv"):
        oc = (j.get("objects") or {}).get("outcrops") or {}
        items.append(("Granite outcrops", True,
                      f"objects/outcrops.csv ({oc.get('pieces', '?')} static rocks)"))
    if has("objects/canyon.csv"):
        n = ((j.get("tree_budget") or {}).get("canyons") or {}).get("pieces", "?")
        items.append(("Lush canyon floors", True,
                      f"objects/canyon.csv ({n} trees, bushes, logs and stones)"))
    items.append(("Lone trees", has("objects/trees.csv"),
                  "objects/trees.csv" if has("objects/trees.csv")
                  else "objects/trees.csv (--features)"))
    items.append(("Surfaces / vegetation", has("handoff/surface_layers.json"),
                  "handoff/surface_layers.json + surface_*.png"))
    return items


def build_sheet(bundle_dir: str) -> str:
    """Build the Markdown import sheet for a bundle. Needs heightmap.asc."""
    asc = os.path.join(bundle_dir, "heightmap.asc")
    if not os.path.exists(asc):
        raise FileNotFoundError(f"no heightmap.asc in {bundle_dir}")
    ncols, nrows, cell, _xll, _yll = read_asc_header(asc)
    p = terrain_params(ncols, nrows, cell)
    name = os.path.basename(os.path.abspath(bundle_dir))

    L = []
    L.append(f"# Enfusion import sheet: {name}")
    L.append("")
    L.append("Auto-generated from `heightmap.asc`. The numbers are read from the "
             "file, so they match it exactly.")
    L.append("")
    L.append("## Create new terrain (the New Terrain dialog)")
    L.append("")
    L.append("Place a `GenericTerrainEntity` at `[0, 0, 0]`, right-click it ->"
             " **Create new terrain**, and set:")
    L.append("")
    L.append(f"- **Blocks per tile:** {BLOCKS_PER_TILE}  (Bohemia standard: block "
             f"= {BLOCK_CELLS} cells, tile = {TILE} cells)")
    L.append(f"- **Grid cell size:** {cell:g} m  (must match the heightmap)")
    L.append(f"- **Height scale:** {DEFAULT_HEIGHT_SCALE}  (-> {p['height_range_m']:g} m "
             f"vertical range = {DEFAULT_HEIGHT_SCALE} x {HEIGHT_BITS}; covers any "
             f"real land+seabed with margin)")
    L.append(f"- **Zero height to entity coord:** {DEFAULT_ZERO_PCT}%  (sea level "
             f"sits {DEFAULT_ZERO_PCT}% up the range: ~ -"
             f"{int(p['height_range_m']*DEFAULT_ZERO_PCT/100)} m below, ~ "
             f"{int(p['height_range_m']*(100-DEFAULT_ZERO_PCT)/100)} m above)")
    L.append("")
    L.append(f"This yields **{ncols}" + ("" if p["square"] else f" x {nrows}") +
             f"** grid points, cell {cell:g} m, world "
             f"**{p['world_m'][0]:g} x {p['world_m'][1]:g} m**" +
             ("" if p["square"] else "  (NOT square)") + ".")
    if p["tile_legal"]:
        L.append(f"Tiling: **{p['tiles'][0]} x {p['tiles'][1]}** tiles of {TILE} "
                 f"({TILE} x {p['tiles'][0]} = {ncols}).")
    else:
        nl = p["nearest_legal"]
        L.append(f"**WARNING: grid is not a multiple of {TILE}.** Enfusion wants "
                 f"terrain in {TILE}-cell tiles. Nearest legal widths: {nl[0][0]} "
                 f"or {nl[0][1]}. Re-window the build to a clean size.")
    L.append("")
    L.append("Field labels shift between Reforger versions; see the BI wiki "
             "**World Editor: Terrain Creation Tool** and **Terrain Preparation "
             "Tutorial**. The grid size and cell size are fixed by `heightmap.asc`;"
             " height scale and zero% only need to span the elevation range.")
    L.append("")
    L.append("## Products in this bundle")
    L.append("")
    for label, present, detail in _present(bundle_dir):
        L.append(f"- [{'x' if present else ' '}] {label}: `{detail}`")
    L.append("")
    L.append("## One command (Windows)")
    L.append("")
    L.append("`enfusion/tools/Build-EnfusionMap.ps1 -Bundle <this folder> -AddonDir <new addon folder> "
             "-World <name>` (add `-TileSize 1024` for maps over 4 km), or **Build in Workbench** in "
             "`biome-brain gui`, does every step below: addon, terrain, heights, satellite, ground "
             "materials, roads, rivers, forests and objects. To rebuild a world after changing the "
             "map, run it again with `-Update` (your own entities stay).")
    L.append("")
    L.append("## Import order (by hand)")
    L.append("")
    L.append("1. Create the terrain with the values above (save the world first).")
    L.append("2. In the **Terrain Tool** panel (select the terrain, enter terrain "
             "editing mode), **Manage -> Height Map -> Import height map** -> "
             "`heightmap.asc`. "
             "Leave **Resampling heights OFF** (that is only for relative PNG; the "
             "`.asc` is absolute metres). Tick **Invert X / Z** only if the terrain "
             "comes in mirrored. Then **Generate Normal Map** (OK on defaults). "
             "**Save and reload the world.**")
    L.append("3. **Manage -> Satellite Map -> Import satellite map** -> "
             "`satellite_map.png`.")
    L.append("4. **Paint tab:** add each terrain material to the Surface Layer List "
             "(drag from the Resource Browser); the first layer is the default base. "
             "Then per layer, **Priority surface mask import...** the matching "
             "`handoff/surface_*.png`. Max 5 surfaces per block. Order per "
             "`handoff/surface_layers.json` (base first).")
    L.append("5. Load `roads.layer`; drag a `RoadGeneratorEntity` onto each spline "
             "as a direct child (never nest it in the file - it hangs the editor at "
             "4%). A line that gives `width:` needs that RoadWidth on its "
             "generator. `road_markings.layer` holds the painted lines the same "
             "way (one runway line generator per spline). After the roads edit "
             "terrain, **Manage -> Rebuild Height Map** (or Bake Selection).")
    L.append("6. Feed the `objects/*.csv` to the Object Import Tool: buildings, fences, "
             "walls, power poles, guard rails and sites already name models that "
             "ship with the game. To use other models, edit "
             "`objects/prefab_mapping.json`, run `biome-brain objects <bundle>` to "
             "re-pick, then import.")
    L.append("")
    L.append("Save frequently: normal/texture/layer maps are not written to file "
             "until you save the world. Full step-by-step: `docs/WORLD_EDITOR_IMPORT.md`. "
             "All coordinates share one origin: SW corner `(0, 0)`, +X east, +Z "
             "north, Y up.")
    L.append("")
    return "\n".join(L)


def write_sheet(bundle_dir: str) -> str | None:
    """Write ENFUSION_IMPORT.md into the bundle. Returns the path, or None if
    there is no heightmap to describe."""
    try:
        txt = build_sheet(bundle_dir)
    except FileNotFoundError:
        return None
    out = os.path.join(bundle_dir, "ENFUSION_IMPORT.md")
    with open(out, "w") as f:
        f.write(txt)
    return out
