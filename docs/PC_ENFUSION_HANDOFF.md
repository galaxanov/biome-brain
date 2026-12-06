# PC handoff: the Enfusion / Workbench side

This brief is for a Claude running on the **Windows PC**, where Arma Reforger
Tools and the Enfusion World Editor are installed. The GIS **build** pipeline
stays on the Mac (GDAL/PROJ, lidar, CALVEG, bathymetry caches). This machine
owns everything **downstream of a built bundle**: importing it into the editor,
testing it, and automating that import.

## Split of work

- **Mac:** runs `biome-brain run` / `run-full`, produces the map bundle, pushes
  to GitHub and the NAS.
- **PC (you):** pulls the bundle, imports it into the World Editor, play-tests,
  and builds the import automation.
- **Handoff path:** Mac -> GitHub + NAS -> PC. No shared live state; the repo,
  the NAS, and these docs are the contract.

## Get set up

1. Clone the public repo: `git clone https://github.com/galaxanov/biome-brain`.
   You do **not** need the Python GIS stack here unless you want to rebuild a
   bundle; the Mac does that. You need the repo for the docs and the EnforceScript
   you will write.
2. Read, in order: `docs/ZERO_TO_MAP.md` (end to end), then
   `docs/WORLD_EDITOR_IMPORT.md` (step by step, wiki-grounded), then the
   `ENFUSION_IMPORT.md` inside whatever bundle you are importing (its exact grid
   numbers and product checklist, auto-generated from `heightmap.asc`).

## The current test bundle

`map-coastal-full` (Point Sur, Big Sur). Built 2026-12-06 with the real seabed.

- **On the NAS:** `Harrison/Claude Projects/arma-bigsur-map/biome-brain-test-maps/map-coastal-full/`
- **On this PC (as of handoff):** `C:/Users/baile/Downloads/map-coastal-full/`
- Contents: `heightmap.asc` (land + graded seabed), `satellite_map.png` (NAIP),
  `roads.layer` (27 splines), `objects/*.csv` (36 buildings, 1277 fences,
  162 trees), `handoff/` (3 biome surfaces + masks), `ENFUSION_IMPORT.md`.

**Grid facts for this bundle** (New Terrain dialog):

| Field | Value |
|---|---|
| Grid points | 2048 x 2048 |
| Grid cell size | 1 m |
| World size | 2048 x 2048 m (16 x 16 tiles of 128) |
| Blocks per tile | 4 |
| Height scale | 0.03125 (-> 2048 m vertical range) |
| Zero height to entity coord | ~10 % |

**Heightmap is verified correct:** seabed ramps smoothly from about -0.04 m at
the shore to -32.68 m, 74 % of the map is graded sea floor, no flat plateau.
Land tops out at +109 m. If the seabed imports flat, it is an import setting, not
the data.

## Gotchas learned on 2026-12-06 (bake these into any wizard/plugin)

- **Create the terrain first.** A placed `GenericTerrainEntity` is an empty
  holder. Right-click it -> **Create new terrain** -> set grid -> Create. Until
  then the Terrain Tool has nothing to edit and shows nothing. (Editor was
  version 1.9.0.42.)
- **Save the world before creating terrain** (`Ctrl+S`); terrain creation wants a
  saved world.
- **The Terrain Tool is a toolbar button**, the **mountains (two-peaks) icon**,
  not a Window-menu entry. After clicking it, select the Terrain Tool tab to get
  Manage / Sculpt / Paint / Info & Diags.
- **Resample heights: OFF** for `.asc`. The `.asc` is absolute metres; resampling
  overrides the range and can flatten the seabed. (Resample ON is only for
  relative PNG.)
- **Invert in Z** flips north-south only; it does nothing for flat seabed. Tick
  Invert X / Z only if the terrain imports mirrored.
- **The water surface is always flat** (ocean plane at y = 0). It hides the
  sloped sea floor beneath. To verify the seabed, hide the ocean or fly below the
  surface, then look at the ground.
- **Double-click in the Hierarchy frames the camera** on the entity. On a large
  flat terrain this snaps the camera edge-on or below the plane, so the terrain
  looks like it vanished. It is a camera move, not deletion.
- **Files must live inside the addon** for the Resource Browser to see them
  (satmap, surface masks, `roads.layer`, object CSVs). The height-map picker can
  read from anywhere, but the rest cannot. Copy the bundle into
  `<addon>/source/<map>/`.
- **Roads:** load `roads.layer`, then drag a `RoadGeneratorEntity` onto each
  spline as a **direct child**. Do **not** nest the generator in the `.layer`
  file; it hangs the editor at 4 % on world load. After roads edit terrain,
  `Manage -> Rebuild Height Map` (or Bake Selection).
- **Prefab/material paths in the bundle are placeholders.** Swap them for real
  resource paths from this Reforger install (`objects/prefab_mapping.json`,
  `handoff/surface_layers.json`).

## Open tasks

1. **Finish and verify the manual import** of `map-coastal-full`: confirm the
   seabed slopes under the water (hide the ocean), then surfaces, roads, objects.
   Report anything the Mac-side docs got wrong so we fix them.
2. **Investigate headless / scripted import.** Two kinds of headless exist:
   - Official CLI headless (`ArmaReforgerWorkbench*.exe`) for **compile / pack /
     build-data** only. Not editor import.
   - **WorkbenchPlugin (EnforceScript)** running inside Workbench, driven over a
     local NET API (default `127.0.0.1:5775`). This is the path for automating
     terrain/satmap/surface import. **First confirm the terrain editor ops are
     exposed to the WorkbenchPlugin API** against Bohemia's official docs before
     promising an auto-importer.
   - Prior art (third-party, not official): community "enfusion-workbench-mcp"
     projects install EnforceScript handlers under
     `Scripts/WorkbenchGame/EnfusionMCP/` and control Workbench over that NET API.
     Read them for the mechanism, do not trust them as a spec.
3. **Build the import automation.** If terrain import is scriptable: generate an
   EnforceScript WorkbenchPlugin that imports a bundle (height map -> satmap ->
   surfaces -> roads) using the numbers from `ENFUSION_IMPORT.md`. If it is not:
   build the interactive terminal walkthrough instead (bundle-aware, one step at
   a time, branches into the gotchas above). The Mac side was mid-decision on
   wizard-vs-plugin; this machine can actually test the plugin, so prefer it if
   feasible.

## Findings from the PC (2026-12-06, Workbench 1.9.0.42)

Tested on addon `big sur test 5` with `map-coastal-full`. Result: heights, all
27 roads (with their `RG_*` generators), 36 buildings, 1,277 fence pieces and
162 trees imported by script and saved.

**What we built** (in `enfusion/`, install `scripts/` into the addon's
`Scripts/WorkbenchGame/BiomeBrain/`):

- `BB_ImportBundlePlugin.c`: World Editor plugin, menu *Plugins > Biome Brain >
  Import bundle*. It creates or re-centres the `GenericTerrainEntity` at 0,0,0,
  checks the terrain heights against `heightmap.asc` (corners and centre within
  0.5 m), then imports roads and objects. Re-runs are safe: it deletes its own
  `BB_Road_*` / `BB_Obj_*` entities first.
- `BB_Features.c`: roads from `roads.layer` (one spline + a child generator
  prefab per road, points snapped to the terrain, clipped to the map) and
  objects from the CSVs via `prefab_mapping.json` (`PLACEHOLDER_<KEY>` ->
  mapping key, plus `yaw_offset`).
- `BB_NetApi.c`: NET API commands `BB_Status`, `BB_Import`, `BB_Save`,
  `BB_FindResources` (search prefab names across all game data).
- `tools/Invoke-Workbench.ps1`: NET API client (`127.0.0.1:5775`; enable NET API
  in Workbench Options). Built-ins that work: `ValidateScripts`, `ReloadScripts`,
  `OpenResource`. `EvaluateScript` does not exist in this build. Replies over
  about 1 MB come back as `{}`, so page big results.
- `tools/Write-TerrainHeights.ps1`: writes `heightmap.asc` straight into the
  terrain's tile files (world closed). Output is byte-identical to the editor's
  own .asc import.

**Limits of the script API.** No calls exist to create a terrain, import a
satellite map, import surface masks or generate the normal map. And
`SetTerrainSurfaceTile` returns false from a plugin, even with the Terrain Tool
active. So heights go through the offline file writer, and these stay manual:
*Create new terrain* (once per world), satellite map, surface masks, *Generate
Normal Map*.

**Terrain file formats** (FORM sizes big-endian, payloads little-endian):
`Terrain.terr` HEAD at byte 32 = int32 vertsX, vertsZ, blockVerts (33),
blocksPerTile (4), float cell, heightScale (0.03125), zeroOffset.
`.EditorData/Terrain_N.bterr` DATA = float32[129*129] metres.
`.Data/Terrain_N.ttile` HGHT = uint16[129*129] = round((h - zero) / scale).
Tile N = tz*16 + tx, tz = 0 at the south edge; tiles share edge vertices.

**Bugs for the Mac side:**

1. `heightmap.asc` has 2048 x 2048 samples, but a 2048 m terrain has 2049 x 2049
   vertices. The import still works because the last row and column get
   repeated, but the exporter should write N+1 samples.
2. `roads.layer` is not clipped to the AOI. `Road_17` (primary, 136 points)
   runs from X 1243 to 10997 and Z -4555 to 4353, mostly off the 2048 m map.
   `Road_4` also ends past the east edge. The plugin now clips roads to the
   map, but the exporter should clip too.
3. The `prefab_mapping.json` placeholders need real defaults. These worked:
   shed `Shed_01`, small `House_Wooden_E_1I01`, medium `FarmHouse_E_1L01`,
   large `Barn_E_01`, fence `PoleFence_01_3m`, tree `t_pinus_sylvestris_3s`.

**Gotcha:** this is a Diag build. `ReloadScripts` with a world open raises a
"Resources are leaking!" assertion. It is harmless: click Ignore. For compile
checks, use `ValidateScripts`.

**Still to verify by eye:** building and fence yaw (adjust `yaw_offset`), and
that the world reloads cleanly with the generators nested under the splines.

## Coordinate convention (shared by every bundle)

SW corner = `(0, 0)`, +X east, +Z north, Y up, heights in metres. That is why the
object CSVs and `roads.layer` line up on the imported terrain with no offset.
