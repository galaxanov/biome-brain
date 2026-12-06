# PC handoff: the Enfusion / Workbench side

This brief is for a Claude running on the **Windows PC**, where Arma Reforger
Tools and the Enfusion World Editor are installed. This machine owns everything
**downstream of a built bundle**: importing it into the editor, testing it, and
automating that import.

Note: Biome Brain is a cross-platform Python + GDAL CLI and **can run on
Windows**. The GIS build pipeline stays on the Mac only because that is where
GDAL and the input data (lidar, CALVEG, bathymetry caches) are already set up,
not because Windows cannot build. Running the full stack on the PC is viable if
we later choose to; the cost is a Windows GDAL install and moving the data.

## Split of work

- **Mac:** runs `biome-brain run` / `run-full`, produces the map bundle, pushes
  to GitHub and the NAS.
- **PC (you):** pulls the bundle, imports it into the World Editor, play-tests,
  and builds the import automation.
- **Handoff path:** Mac -> GitHub + NAS -> PC. No shared live state; the repo,
  the NAS, and these docs are the contract.

## Syncing between Mac and PC (the shared NAS remote)

Both machines keep their **own local clone** and sync through the **NAS git
remote**. Do NOT edit the NAS working folder directly from two machines; git over
a network share with two writers corrupts the tree. Work locally, push/pull.

- The NAS repo (`<NAS>/Claude Projects/biome-brain`) has
  `receive.denyCurrentBranch=updateInstead`, so a push updates its working tree
  automatically, as long as that tree is clean.
- **Mac** pushes with `git push nas master`.
- **PC:** point your `nas` remote at the Windows mount path, not the Mac path.
  After cloning/copying, run e.g.
  `git remote set-url nas "Z:/Claude Projects/biome-brain"` (or
  `//NAS/Harrison/Claude Projects/biome-brain`). Then `git pull nas master` to
  get Mac changes, `git push nas master` to send yours.
- GitHub is intentionally not in the loop yet (Harrison: no PC Enfusion stuff on
  GitHub). The NAS is the sync point for now.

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

## The north star: a one-click import plugin

The chosen direction (Harrison, 2026-12-06) is a **WorkbenchPlugin that ships
with Biome Brain**, so any user installs it once and gets an **"Import Biome
Brain bundle"** action inside the Workbench. No Claude, no API budget, no MCP
setup for the end user. That is what "easy for users" means.

Claude's role here is to **build and test that plugin** against a live
Workbench on this PC. Claude-controlling-the-editor (the NET-API / MCP route) is
a developer and power-user path, not the thing shipped to users.

### Open task 1 (gating): is terrain import scriptable?

Everything depends on one answer: **does the Enfusion `WorkbenchPlugin` /
EnforceScript API expose the terrain editor operations** (create terrain, import
height map, import satellite map, import a surface mask)? Confirm this against
Bohemia's official docs and the live editor **before** promising a one-click
plugin.

- Check the `WorkbenchPlugin` class and the World Editor / Terrain Tool module
  API on the Bohemia Community Wiki (community.bistudio.com; Cloudflare-blocked,
  use the Wayback Machine as the Mac side did).
- Prior art, third-party, NOT a spec: community "enfusion-workbench-mcp"
  projects install EnforceScript handlers under
  `Scripts/WorkbenchGame/EnfusionMCP/` and drive Workbench over a local NET API
  (default `127.0.0.1:5775`). Read them for the mechanism; trust the official
  docs for the API surface.
- Note the other, unrelated headless mode: `ArmaReforgerWorkbench*.exe` runs
  headless for **compile / pack / build-data** only, not editor import.

### Open task 2: build the plugin (or the fallback)

- If terrain import **is** scriptable: build the EnforceScript WorkbenchPlugin.
  Intended shape below.
- If it is **not**: build a hybrid. The plugin does what it can (satmap,
  surfaces, objects via the Object Import Tool); the height map stays a short
  manual step backed by a tight, bundle-aware terminal wizard. Still far easier
  than today.

### Plugin design sketch (target to build toward)

- **Install:** ships in the repo; the user drops it in their addon's
  `Scripts/WorkbenchGame/` (or installs via a small README step). Appears as a
  Workbench menu / toolbar action.
- **Input:** point it at a bundle folder. It reads `ENFUSION_IMPORT.md` (or a
  small machine-readable `manifest.json` the Mac side can add if the `.md` is
  awkward to parse in EnforceScript) for the grid numbers and product list.
- **Does, in order:** create terrain (grid 2048, cell 1 m, 4 blocks/tile,
  height scale 0.03125, zero height ~10 %) -> import `heightmap.asc` with
  **Resample OFF** -> import `satellite_map.png` -> import each
  `handoff/surface_*.png` as a priority mask -> load `roads.layer`. Objects stay
  on the Object Import Tool unless that is scriptable too.
- **Must bake in the 2026-12-06 gotchas** above (create terrain first, resample
  off, invert only if mirrored, files inside the addon).
- **Report:** log each step and what it imported, so a failed step is obvious.
- **If the Mac side should emit a machine-readable manifest** for the plugin to
  read, say so; that change is cheap to make on the Mac.

### Open task 3: verify the current manual import

In parallel, finish and verify the manual import of `map-coastal-full`: confirm
the seabed slopes under the water (hide the ocean), then surfaces, roads,
objects. Report anything the Mac-side docs got wrong so we fix them. This also
validates the exact click-path the plugin must reproduce.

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
   map, and the exporter now clips roads, fences, buildings and trees too.
3. The `prefab_mapping.json` placeholders need real defaults. These worked:
   shed `Shed_01`, small `House_Wooden_E_1I01`, medium `FarmHouse_E_1L01`,
   large `Barn_E_01`, fence `PoleFence_01_3m`, tree `t_pinus_sylvestris_3s`,
   bushes (scrub.csv) `b_salix_cinerea_0`, `b_rosa_canina_0s`,
   `b_rubus_idaeus_0s`: the small, low variants, since coastal scrub is knee to
   waist high. Scrub areas get no brushland generator when scrub.csv is there
   (those generators mix in pine and birch; real coastal scrub has no trees).
   Ground: scrub `Heather_01`, vegetated dunes `BeachGrass_01`.

**Creating addon, world and terrain without the editor** (tested on
`biome brain auto 1`, which loaded, imported and saved cleanly):

```powershell
./New-BiomeBrainAddon.ps1 -AddonDir ".../addons/point sur" -Title "point sur" -World pointsur
./Write-TerrainHeights.ps1 -Asc .../heightmap.asc -TerrainDir ".../addons/point sur/Terrain"
# copy enfusion/scripts into the addon's Scripts/, then:
./Start-Workbench.ps1 -Gproj ".../addons/point sur/addon.gproj" -Wait
./Invoke-Workbench.ps1 BB_OpenWorld @{ WorldPath = 'pointsur.ent' }
./Invoke-Workbench.ps1 BB_Import @{ BundleDir = '.../map-coastal-full' }
./Invoke-Workbench.ps1 BB_Save
```

- An addon is just `addon.gproj`. A world is an empty `.ent`, its `.meta`
  (GUID), and `<world>_Layers/default.layer` holding `GenericWorldEntity` and
  `GenericTerrainEntity Terrain`. The generated terrain matches one Workbench
  created itself, byte for byte (apart from heights).
- Start Workbench with `Start-Workbench.ps1`. A bare `-gproj` launch leaves the
  game's addons folder off the search path, and you get "Missing Addon".
- Only one Workbench at a time: the first instance keeps the NET API port.
- The built-in `OpenResource` does not load a world. Use `BB_OpenWorld`.
- Tile `BERR` = 9 floats per block: min and max height (quantized), 4 LOD
  error terms (fresh terrains store "not computed" values, 0 0 1e6 x4), and
  the centre vertex height. `Write-TerrainHeights.ps1` updates min, max and
  centre, which culling needs. Before this fix it left them flat at 0 m (test 5
  has that stale data).
- Road generators flatten the ground under roads. On save, Workbench rewrites
  those tiles (33 here) with real LOD errors and normal maps.

**Gotcha:** this is a Diag build. `ReloadScripts` with a world open raises a
"Resources are leaking!" assertion. It is harmless, and Build-EnfusionMap.ps1
answers Ignore itself: `enfusion/tools/Close-LeakAssert.ps1` runs during the
reload and presses Ignore on that box only (matched by its "Resources are
leaking" text). Run it by hand if a manual reload is stuck on the box. The
"Script Authorization Required" box after a Workbench restart is a security
prompt and is left for you to answer. For compile checks, use
`ValidateScripts`; a script error shows as "Can't compile WorkbenchGame" in
the log, and BB_* calls then answer "Undefined API func".

**Prefabs:** a `prefab_mapping.json` entry left as `PLACEHOLDER_*` falls back to
a tested Reforger prefab in the plugin (`DefaultObjectPrefab` in BB_Features.c:
shed, three house sizes, pole fence with yaw_offset 270, Scots pine). Walls
and power lines have no tested default yet and stay skipped. Forest areas
fall back the same way (`DefaultForestPrefab`).

**Still to verify by eye:** building and fence yaw (adjust `yaw_offset`), and
that the world reloads cleanly with the generators nested under the splines.

## Coordinate convention (shared by every bundle)

SW corner = `(0, 0)`, +X east, +Z north, Y up, heights in metres. That is why the
object CSVs and `roads.layer` line up on the imported terrain with no offset.

## One command: bundle to finished world

```powershell
./enfusion/tools/Build-EnfusionMap.ps1 -Bundle <bundle dir> -AddonDir "<Workbench addons>/<name>" -World <world>
```

Creates the addon, world and terrain if needed, starts Workbench, then over the
NET API imports heights, roads, objects, the environment and the location, re-seats
objects after the road generators flatten the ground, saves, writes the satellite
map, normal maps and ground materials with the world closed, and reopens the world framed on the map.
Re-running is safe. The plugin's **Import bundle** does the same steps that need
the editor (everything except the satellite map, normal maps and ground materials).

What the import adds that a new world lacks (values copied from Bohemia's
EmptyArland): sky, stars/sun/moon, clouds, ocean (world settings); lighting,
post-process stack, fog, camera manager, time-and-weather, ambient sounds,
forest sync (entities). The time-and-weather manager's Latitude, Longitude and
UTC TimeZone come from `manifest.json` â†’ `location` (new in the export); the
UTC offset is the standard-time estimate from longitude, no DST.

Formats worked out on the PC:
- Satellite runtime `.edds`: DDS + DX10 header, `ENF1` at byte 36, one
  `COPY`+size entry per mip (smallest first), then the mips. Uncompressed BGRA8
  (DXGI 91) loads fine; the editor writes BC7. Don't sRGB-encode the PNG again
  (Workbench's own import does, which washes the map out).
- Normal maps: legacy DDS 256Ã—256 BGRA; A = 127.5+127.5Â·nx, G = 127.5+127.5Â·nz,
  R = B = 0, rows south to north; runtime `.edds` as above with DXGI 87. Matches
  the editor's Generate Normal Map to 0.6/255 on average.
- Road generators flatten the ground a frame or more after they are created, so
  objects are settled again after the import (`BB_Settle`, or after the plugin's
  closing dialog in the GUI).
- `ValidateScripts` only checks the Game module. A WorkbenchGame compile error
  (e.g. a variable named `set`) removes every `BB_*` call; read `script.log`.
- NET API floats: send `1500.01`, not `1500`; whole numbers bind as 0.
- Satellite exposure: Bohemia surface materials blend the satellite map in
  (`SatMapBlend 0.7`) and brighten it (`SatMapBrightness 0.5` = ×2), so they
  expect a dark map: Arland's land sits at sRGB 60-80. A raw aerial photo (land
  ~170) renders the ground near-white up close. `Write-SatelliteMap.ps1` now
  scales in linear light so the median land pixel lands at sRGB 72 (`-Exposure 1`
  keeps the photo).
- Ground materials (`Write-SurfaceLayers.ps1`, read from Arland's painted tiles):
  - `.terr` MATS = uint16 8, then per material int32 length (with NUL) + the
    `{GUID}path.emat` string. TEXS bytes 4-5 = layer pixels per tile (256).
  - `.ttile` LRS2 = per block int32 global block index (bz·blocksX + bx), uint16
    count, uint16 material indices (ascending). TMAT = one `BMAT` chunk per block:
    uint16 bx, bz, count, indices; if count > 1, a 10-byte header
    `00 00 00 40 01 00 00 10 00 00` and each of the block's 64×64 pixels' dominant
    material, packed LSB first (1 bit for 2 materials, 2 for 3-4, 3 for 5).
  - `_layer.edds`: legacy DDS 256×256 32-bit with `ENF1`, one mip; the editor
    LZ4-packs it, a single `COPY` chunk loads too. Bytes 0-3 of a pixel weight the
    block's 2nd..5th materials; the 1st takes 255 - sum. Max 5 per block.
  - FORM chunks are not padded to even sizes (Arland has odd ones back to back).
  - Defaults: grass ? Grass_01, pine_floor ? ForestPine_01_Base, forest_floor ?
    ForestDeciduous_01_Base, sand and below sea level ? SeaBed_01, rock ?
    Rock_01. A layer's `material_prefab` in `surface_layers.json` overrides it.
    Grass_01 also brings its clutter (small plants) with it.
- Saving: `WorldEditor.Save()` writes the world only. Terrain the road generators
  reshaped stays unsaved, and switching worlds then stops on a modal "save changes?
  Terrain files" box that blocks the NET API. `BB_Save` runs
  `ExecuteAction({"File", "Force Save All"})`, which writes both.
