# Importing a Biome Brain bundle into the Enfusion World Editor

A step-by-step integration guide for Arma Reforger. It maps each file in a Biome
Brain bundle to the exact World Editor action that consumes it.

Grounded in Bohemia's official docs:
[World Editor: Terrain Creation Tool](https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Creation_Tool),
[Terrain Preparation Tutorial](https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Preparation_Tutorial),
and the [Terrain Tutorial](https://reforger.armaplatform.com/news/terrain-tutorial).
Menu labels shift between Reforger versions; check those pages if a label here
does not match your build. The Biome Brain numbers and file roles are stable.

> **Save frequently.** After a height-map import, the normal map, terrain
> texture, and layer maps are **not written to file until you save the world**.
> Save after each major step. (BI wiki, Terrain Creation Tool.)

For the exact grid numbers of a specific bundle, read the `ENFUSION_IMPORT.md`
inside it, or run `biome-brain enfusion <bundle>`.

> **On Windows, one command does all of this.**
> `enfusion/tools/Build-EnfusionMap.ps1 -Bundle <bundle> -AddonDir <addon> -World <world>`
> (or **Build in Workbench** in `biome-brain gui`) creates the addon, world and
> terrain and imports heights, satellite map, ground paint, roads, rivers,
> forests and objects, with no generator dragging and no Object Import Tool.
> Add `-Update` to rebuild a world that already holds an import, `-Resume` to
> finish a stopped build. See
> [PC_ENFUSION_HANDOFF.md](PC_ENFUSION_HANDOFF.md#one-command-bundle-to-finished-world).
> This guide is the manual path.

---

## Before you start

You need the Arma Reforger Tools installed and an **addon** (project) to hold the
map, with the bundle files copied **inside** the addon directory, and an empty
**World** to import into. See the "Using the Enfusion World Editor" section of
[ZERO_TO_MAP.md](ZERO_TO_MAP.md) for addon creation and file placement. This guide
picks up at the terrain itself.

---

## Step 1 - Create the terrain (New Terrain dialog)

1. In the **Create** tab, search `terrain`, drag a `GenericTerrainEntity` into
   the world, and set its position to **`[0, 0, 0]`**. (Terrain collision and the
   Terrain Tools misbehave otherwise.)
2. **Save the world** (`Ctrl+S`).
3. Right-click the entity -> **Create new terrain**. Set:

   | Field | Value | Why |
   |---|---|---|
   | **Blocks per tile** | **4** | Bohemia standard: a block is 32 cells (33x33 vertices), a tile is 4 blocks = 128 cells (129x129 vertices). |
   | **Grid cell size** | your cell, e.g. **1 m** | Must match `heightmap.asc` (`cellsize`). Sets the horizontal spacing. |
   | **Height scale** | **0.03125** | Heights are stored 16-bit, so vertical range = scale x 65536. 0.03125 -> 2048 m range (same as Everon). The range must span your elevation; this covers any land+seabed with margin. Lower the scale for finer vertical precision (smaller range). |
   | **Zero height to entity coord** | **~10 %** | Where real height 0 (sea level) sits in the range. 10 % of a 2048 m range puts ~205 m below 0 (plenty for a seabed) and ~1843 m above (plenty for land). |

4. Click **Create**. The grid points and world size follow from cell size x grid
   (e.g. 2048 cells at 1 m = 2048 m, 16x16 tiles of 128).

> **Vertex-count caveat.** Bohemia's examples use **2^n + 1** vertices (129 per
> tile, 8193 total). Biome Brain emits a clean power of two (e.g. 2048). If the
> dialog's resulting vertex count or the height-map import looks off by one cell
> at an edge, that is this mismatch - re-window the build to a size that tiles
> cleanly, or raise it in a Biome Brain issue.

---

## Where the Terrain Tool tabs are

Steps 2 to 4 use tabs called **Manage**, **Paint**, etc. These are **not** the
World Editor's main tabs - they live inside the **Terrain Tool** panel, which only
appears while you are editing the terrain:

1. Select your `GenericTerrainEntity` (the one you created the terrain on).
2. Switch to the **Terrain Tool / terrain editing mode**. Depending on your
   Reforger version this is a button in the top toolbar, an entry in the
   Tools/Window menu, or a left-side mode toggle. A **Terrain Tools panel** then
   docks open.
3. That panel has the tabs **Manage | Sculpt | Paint | Holes | Info & Diags**.
   **Manage** holds Height Map, Satellite Map, Surface Map, Options, and Tile Map;
   **Paint** holds the surface layers. The exact way to open the Terrain Tool is
   version-specific; see the BI wiki Terrain Creation Tool page.

## Step 2 - Import the height map

In the **Terrain Tool** panel, **Manage** tab -> **Height Map** -> **Import height
map** -> pick `heightmap.asc`.

- **Resampling heights: leave OFF.** That option overrides the altitude range by
  linear interpolation and is only needed for **PNG** (PNG stores *relative*
  heights). The `.asc` holds **absolute metres**, so with resampling off the land
  (0 to ~109 m) and seabed (negative) come in at their true elevations. (Enfusion
  reads both `.asc` and 16-bit `.png`; it cannot read GeoTIFF - the bundle's
  `heightmap.tif` is for GIS only.)
- **Invert X / Invert Z:** tick only if the terrain imports **mirrored** (west
  hill appears east, or south appears north). Both ticked = a 180 deg rotation.
- On first edit, the **Generate Normal Map** dialog appears - click **OK** on the
  defaults.
- **Save and reload the world** after importing the height field.

The water plane sits at y = 0, so the negative seabed reads as underwater.

If the height map later desyncs from edits (road or building placement),
**Manage -> Rebuild Height Map** resynchronises it.

---

## Step 3 - Import the satellite map

**Manage** -> **Satellite Map** -> **Import satellite map** ->
`satellite_map.png`. This is the long-distance terrain texture (NAIP true colour,
~0.6 m).

---

## Step 4 - Surfaces (the vegetation ground materials)

The bundle ships one grayscale mask per surface in `handoff/` plus an ordered
stack in `handoff/surface_layers.json` (base first). Surface painting lives in the
**Paint** tab.

1. **Surface Layer List:** drag a terrain material onto the list for each surface,
   from the Resource Browser (Workbench or World Editor). The **first layer is the
   default base** - it cannot be removed or mask-imported; set it to your base
   material (Biome Brain's base layer, e.g. grass).
2. For each remaining surface, select its layer and use **Priority surface mask
   import...** to import the matching `handoff/surface_<name>.png`. (White in the
   mask = paint this surface here.) A batch import for all masks at once is also
   available.
3. **Limit: 5 surfaces per block.** Keep the layer count at or under 5 per block;
   a typical Biome Brain coastal map uses ~4 (grass, rock, pine floor, sand).
4. Surface masks have their **own resolution**, different from the height map and
   satellite map. Follow the predetermined size shown in the **Info & Diags** tab;
   if your mask size differs, re-export at that size.
5. The `material_prefab` fields in `surface_layers.json` are **placeholders** -
   fill each with a real terrain-material path from your Reforger install.

Troubleshooting (Surface Map section of the wiki): hard edges between neighbouring
blocks -> **Fix block border**; wrong or missing clutter / bad material tracing ->
**Rebuild terrain materials**.

---

## Step 5 - Roads and trails

1. Load `roads.layer`. It holds one spline-only `SplineShapeEntity` per road and
   trail, in local metres (SW corner = 0,0, +X east, +Z north), terrain-following.
   Each names its Arma Reforger road prefab (`RG_Road_*` / `RG_Trail*`) with a
   paste-ready `{GUID}path.et` in a `//` comment; `objects/roads_reference.csv`
   repeats it per road.
2. In Workbench, drag a **`RoadGeneratorEntity`** onto each spline as a **direct
   child**, once per surface group. (`Build-EnfusionMap.ps1` adds them for you.)
   **Do not nest a generator inside the `.layer` file** - it hangs the editor at
   4 % on world load. That is why Biome Brain places splines only.
3. Road generators flatten/edit the terrain under the road. To persist that into
   the height map, use **Manage -> Rebuild Height Map**, or **Bake Selection** on
   the affected entities.

---

## Step 6 - Objects (buildings, fences, trees)

The bundle writes placement CSVs in `objects/`. Each row is
`"prefab" PosX PosY PosZ Yaw 0 0 Scale`, in world metres from the map's SW corner
(the same origin as the terrain, so no offset is needed).

1. Buildings, fences, walls, power poles, sites and guard rails already name
   models that ship with the game in their CSVs. To use others, edit
   `objects/prefab_mapping.json` and run `biome-brain objects <bundle>`: the
   models are written into the CSVs, so an edit alone changes nothing at
   import. Bushes, rocks and trees stay `PLACEHOLDER_*` rows that the plugin
   maps at import (`bush_a`, `rock_a`, `tree`, ... take one name each).
2. Feed `objects/buildings.csv`, `fences.csv`, `roadside_fences.csv`, `walls.csv`, `powerlines.csv`,
   `powertowers.csv`, `sites.csv`, `guardrails.csv`, `trees.csv`, `scrub.csv`
   and `rocks.csv` to the **Object Import Tool**. (`Build-EnfusionMap.ps1`
   places them for you, falling back to tested Reforger prefabs for bush,
   rock and tree entries left as placeholders.)

---

## Step 7 - Verify and test

- **Info & Diags** tab: shows the block and pixel under the cursor, with separate
  coordinates for the height map, satellite texture, and surface mask (each a
  different size), plus per-block surface coverage %. Press **`Ctrl+X`** in the
  viewport to visualise painted surfaces.
- **Tile Map** tab: an overhead map of the tiles. **Claim / Release Tiles** lock
  tiles for multi-user editing.
- **Save the world**, let Workbench build/process the addon, then **play-test**
  from the editor to confirm the terrain, roads, and objects load and are
  walkable.

---

## Quick troubleshooting (from the wiki)

| Symptom | Fix |
|---|---|
| Terrain imports mirrored | Re-import height map with **Invert X / Z**. |
| Height map out of sync after roads/buildings | **Manage -> Rebuild Height Map**, or **Bake Selection**. |
| Hard seams between surface textures | Paint/Surface Map -> **Fix block border**. |
| Missing/wrong clutter, bad tracing | **Rebuild terrain materials**. |
| Normal/texture/layer maps lost | They are not saved to file until you **save the world** - save. |
| Seabed looks like a flat plateau | Old bundle built before the pipeline seabed fix; rebuild (see [cudem note] in the data docs) or `biome-brain run` again. |

---

## File-to-action summary

| File | World Editor action |
|---|---|
| `heightmap.asc` | Manage -> Height Map -> Import height map (resampling OFF) |
| `satellite_map.png` | Manage -> Satellite Map -> Import satellite map |
| `handoff/surface_*.png` + `surface_layers.json` | Paint -> Surface Layer List + Priority surface mask import |
| `roads.layer` (+ `roads_reference.csv`) | Load layer; attach `RoadGeneratorEntity` per spline (automatic with `Build-EnfusionMap.ps1`) |
| `objects/*.csv` (+ `prefab_mapping.json`) | Object Import Tool (automatic with `Build-EnfusionMap.ps1`) |
| `ENFUSION_IMPORT.md` | This bundle's exact numbers + checklist (auto-generated) |
| `heightmap.tif`, `biome_id.tif`, `report.json`, `manifest.json` | GIS / reference only |
