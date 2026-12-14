# From zero to an Arma Reforger map

End-to-end: install Biome Brain, turn GIS data into a map bundle, and import that
bundle into the Enfusion World Editor. Start from nothing.

This is the human walk-through. For the scriptable, no-prompt command surface see
[AGENTS.md](../AGENTS.md); for the Enfusion handoff internals see
[HANDOFF.md](HANDOFF.md); for the tiled full-map build see [TILING.md](TILING.md).

The Enfusion menu names shift between Reforger versions. For the version-specific
clicks, use Bohemia's official docs under
<https://community.bistudio.com/wiki/Arma_Reforger:Modding>. Everything in Biome
Brain (commands, file layout, the coordinate convention) is stable.

---

## 1. Install Biome Brain

Needs Python 3.11+ and GDAL/PROJ.

```bash
brew install gdal                         # GDAL/PROJ (macOS)
python -m venv .venv
.venv/bin/pip install -e .                # Biome Brain + deps
.venv/bin/pip install -e '.[objects]'     # optional: Overture building export (duckdb)
```

All commands below are `biome-brain <cmd>`; add `--help` to any subcommand.

---

## 2. Choose your data path

Biome Brain runs two ways. Pick one.

### Path A - Fetch (no local data, lower fidelity)

A **fetch-ready** profile needs no GIS files. It pulls everything for its area:
SRTM elevation (~30 m), ESA WorldCover land cover (10 m), and live OSM. Good for
a quick map anywhere, or a first run.

```bash
biome-brain profiles --json              # list presets; fetch_ready: true = no data needed
```

Twelve California ecoregion presets are fetch-ready (for example
`ca-central-coast`, `ca-sierra-mixed-conifer`). See the California presets list
in [AGENTS.md](../AGENTS.md).

### Path B - My data (local GIS, high fidelity)

The flagship `big-sur` profile (`fetch_ready: false`, `needs_calveg: true`) uses:

- **USGS 1 m lidar** for sharp terrain (instead of 30 m SRTM).
- **CALVEG / EVeg** vegetation polygons for species-level biomes (instead of ESA
  WorldCover classes).
- **OSM** (live Overpass, or a cached Geofabrik extract) for roads, water,
  buildings.

You supply the lidar and CALVEG; set their paths in the profile's `sources`
block. OSM can auto-download (`sources.roads.source: geofabrik`). See the profile
schema in [AGENTS.md](../AGENTS.md).

---

## 3. Pick the area

Each profile carries its own area/AOI. To build a smaller window than the full
AOI, clip with `--window e0,n0,e1,n1` in the DEM's CRS.

Size the window to Enfusion's terrain rule: the grid should be a multiple of 128
faces. A 2048 m square at 1 m cell = 2048 faces (16 x 128), engine-legal. A
2048 m square at 2 m cell = 1024 faces, also legal. Bohemia recommends 2 m cell;
1 m gives more detail at the cost of size.

Coastal windows get a real sea floor automatically (step 4).

---

## 4. Build the map bundle

One command produces the whole bundle. Turn on every export for a complete map:

```bash
biome-brain run profiles/big-sur.yaml \
  --window 598000,4017000,600048,4019048 \
  --out out/mymap \
  --roads --objects --features
```

Flags:

- `--roads` - placed road + trail splines (`roads.layer`). Uses `sources.roads`;
  set it to `geofabrik` for full OSM trail coverage (TIGER has almost no trails).
- `--objects` - buildings + fences/walls/power as World Editor import CSVs.
- `--features` - water bodies, rivers, named places, lone trees (at most a
  tenth of the map's tree total, 6,000 without lidar, unless the profile sets
  `output.scattered_trees`; they come out of the forests' tree budget), scrub bushes (at most 40,000), river boulders, and `rivers.layer`
  water splines. Every river, stream and canal gets water, steep creeks
  included; the channels are cut into `heightmap.asc` and painted as pebbles.
- `--no-seabed` - skip the sea floor (ocean keeps a flat fill). Omit it to get
  the real seabed.

### The satellite map

The NAIP colour satmap (and the NDVI vegetation refine) are a **profile source**,
not a CLI flag. Enable them in the profile before the run:

```yaml
sources:
  imagery:
    enabled: true       # pulls NAIP via Microsoft Planetary Computer, cached
    year: 2024
```

Then `run` writes `satellite_map.png` at NAIP native resolution (~0.6 m).

### The sea floor (automatic)

When the window has ocean, `run` builds a real sea floor for the exported
heightmap: NOAA CUDEM where it is surveyed (accurate ~3 m, mainly Carmel to San
Francisco), GEBCO (~450 m) plus a procedural shelf elsewhere. The shelf ramps
from the shore to the deep instead of a flat plateau. Areas with no survey (for
example Point Sur) get a plausible procedural shelf, not measured depth.

### Full-map builds

For a large map at 1 m, use the tiled, memory-bounded run:

```bash
biome-brain run-full profiles/big-sur.yaml --out out/mymap     # out/mymap/big-sur_full
biome-brain bundle-full profiles/big-sur.yaml --out out/mymap  # the Enfusion bundle
```

`bundle-full` writes the same bundle `run` does (ground paint, satellite map,
objects, features, roads) for the whole map; `run-full --bundle` does both in
one go. See [TILING.md](TILING.md).

### Check the result

```bash
biome-brain doctor profiles/big-sur.yaml --out out/mymap --json
```

---

## 5. What the bundle contains

Under `out/mymap/<profile>/`:

| File | What it is | Enfusion use |
|---|---|---|
| `heightmap.asc` | terrain grid, land + seabed, Esri ASCII | **import this** as the height map |
| `heightmap.tif` | same grid as GeoTIFF | GIS only (Enfusion cannot read `.tif`) |
| `satellite_map.png` | NAIP colour (imagery on) | import as the satellite map |
| `handoff/surface_*.png` | one mask per surface (grass, rock, ...) | where each surface paints (white = here) |
| `handoff/surface_layers.json` | ordered material stack, base first | fill `material_prefab` with your own paths |
| `roads.layer` | placed road + trail splines | load as a World Editor layer |
| `rivers.layer` | river, stream and canal splines (`--features`) | water generators |
| `handoff/vegetation_outlines.txt` | merged forest areas + density scale | forest generators |
| `objects/buildings.csv`, `fences.csv`, `trees.csv`, `scrub.csv`, `rocks.csv`, ... | object placements | placed by the build script (needs `objects/prefab_mapping.json`, which only the objects export writes), or the Object Import Tool |
| `objects/prefab_mapping.json` | the game models per class | edit, then `biome-brain objects <bundle>` |
| `splines/biomes.geojson` | one spline set per biome | Forest Generator input |
| `ENFUSION_IMPORT.md` | the exact terrain grid size + import checklist for this bundle | read this first |
| `biome_id.tif`, `report.json`, `manifest.json` | biome index + run report + counts | reference |

`ENFUSION_IMPORT.md` is auto-written at the end of every run. It reads
`heightmap.asc` and states the exact numbers to type into "Create new terrain"
(grid points, cell size, world size, tile count), so you never have to guess the
grid size. Print it for any existing bundle with:

```bash
biome-brain enfusion out/mymap/<profile>        # add --write to (re)write the file
```

Object models are the game's own (buildings, fences, walls, poles, sites,
guard rails; written into the CSVs, so after editing `prefab_mapping.json` run
`biome-brain objects <bundle>`). Bushes, rocks and trees are placeholders the
build script maps at import.

---

## 6. Import into the Enfusion World Editor

**The quick way (Windows).** One command builds the whole world: addon, world,
terrain, satellite map, ground paint, roads, rivers, forests and objects.

```powershell
./enfusion/tools/Build-EnfusionMap.ps1 -Bundle out/mymap/<profile> `
    -AddonDir "$env:USERPROFILE/BiomeBrain/addons/mymap" -World mymap
```

The web GUI's **Build my map** button does this too, by itself. By hand, add
`-TileSize 1024` for a big map, `-Update` to rebuild a world that already
holds an import (your own entities stay), `-Resume` to finish a build that
stopped. Details: [PC_ENFUSION_HANDOFF.md](PC_ENFUSION_HANDOFF.md#one-command-bundle-to-finished-world).
Steps A-E below are the manual path.

Assumes the Arma Reforger Tools are installed and Workbench is open. The summary
below gets you from an empty world to a loaded map; for the detailed,
wiki-grounded walk-through of every tool (New Terrain fields, height-map import
options, surface mask import, roads, diagnostics, troubleshooting) see
[WORLD_EDITOR_IMPORT.md](WORLD_EDITOR_IMPORT.md).

### A. Create the addon (project) to hold the map

1. In Workbench, open the **Addon / Project manager** and **create a new addon**
   (for example `BigSurPointSur`). This is the container every file lives in.
2. Note the addon's directory on disk. Everything you import must live **inside**
   this directory or the Resource Browser will not see it. On first use, Enfusion
   writes a `.meta` sidecar (a GUID) next to each registered file; do not move
   files out of the addon afterward or the GUIDs break.

### B. Put the bundle inside the addon

3. Copy the whole `out/mymap/<profile>/` folder into a source subfolder of the
   addon, for example `<addon>/source/mymap/`. The Resource Browser then lists
   `heightmap.asc`, `satellite_map.png`, the `surface_*.png` masks, and the
   CSV/`.layer` files.

### C. Create the World

4. Create a **new empty World**, save it into the addon (for example
   `<addon>/worlds/MyMap.et`), and open it in the **World Editor**.

### D. Import, in this order

5. **Terrain + heightmap.** Create tab: drag a `GenericTerrainEntity`, position
   `[0, 0, 0]`. Right-click it, **Create new terrain**, and set the grid to match
   your file exactly (points = grid size, cell = your cell size; e.g. 2048 points
   at 1 m). Manage tab, **Import height map**, pick `heightmap.asc`. Accept the
   normal-map defaults. The water plane sits at y = 0, so the negative seabed
   reads as underwater.
6. **Satellite map.** Terrain Tool, Manage, **Import satellite map**,
   `satellite_map.png`.
7. **Surfaces / vegetation.** `handoff/surface_layers.json` is the ordered
   material stack (base first). Fill each empty `material_prefab` with a
   terrain-material path from your Reforger install. The `surface_*.png` masks say
   where each surface paints.
8. **Roads + trails.** Load `roads.layer`: spline-only entities in local metres,
   terrain-following, each naming its road prefab with a paste-ready
   `{GUID}path.et` in a `//` comment. In Workbench, drag a `RoadGeneratorEntity`
   onto each spline as a **direct child**, once per surface group. Do **not** nest
   a generator in the file: it hangs the editor at 4% on world load.
   `objects/roads_reference.csv` lists every road and its prefab.
9. **Objects (buildings, fences, trees).** CSV rows are
   `"prefab" PosX PosY PosZ Yaw 0 0 Scale` in world metres from the SW corner.
   The CSVs name game models already (to change them, edit
   `objects/prefab_mapping.json` and run `biome-brain objects <bundle>`); feed
   them to the **Object Import Tool**.

### E. Finish and test

10. Assign a real terrain material to each surface layer so the ground renders,
    not magenta.
11. **Save** the world, then let Workbench **build/process** the addon.
12. Play-test from the World Editor to confirm the terrain, roads, and objects
    load and are walkable.

---

## Coordinate convention

Every coordinate in a bundle shares one origin: the map's **SW corner is
`(0, 0)`**, +X is east, +Z (world Z) is north, Y is up. Heights are metres. That
is why the object CSVs and `roads.layer` line up on the imported terrain with no
extra offset.
