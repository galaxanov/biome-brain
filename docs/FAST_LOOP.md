# The fast look loop

A look round is: change something (a ground rule, a material, a colour, an
object rule), build it, look at it in the game, compare with before. On the
5 km Point Sur test map that takes about 45 minutes. This page is the short way.

    ./enfusion/tools/Look.ps1 -Tile terrace -Label greener-swales

One command: the tile's bundle, a preview with checks, the cheapest safe change
of the tile's world, pictures in the game, one before/after sheet
(`<scratch>/look/<time>_<label>/sheet.jpg`) and `result.json` with the seconds
of each step.

Four things make it short:

1. **Look tiles** ([look-tiles.md](look-tiles.md)): five named 1,024 m squares
   of the test map with their own small bundle and world, instead of 5 km.
2. **The preview**: the ground as the game will paint it, in seconds, without
   Workbench or the game. Most bad ideas stop here.
3. **Updates instead of builds**: a ground-paint change is written into the
   finished world as files (about 4 s); nothing else is rebuilt.
4. **Look shots**: pictures without the frame-rate measurement.

What is measured and what is not: see the timing table at the end.

## What a change costs

| you changed | Look.ps1 does | needs |
|---|---|---|
| a material, ground cover, `Write-SurfaceLayers.ps1` | repaint | game for the pictures |
| a ground rule, the satellite colour (Python, profile) | bundle, repaint | game |
| a hand-placed site, the bundle's `prefab_mapping.json` | object re-pick (no full bundle), fresh tile world (`-FastObjects`: object update) | Workbench, game |
| an object rule (Python, profile) | bundle, then as above | Workbench, game |
| heights, roads, road lines, rivers, forests, sky, weather, the import plugin, a build script, a new material file | bundle if needed, fresh tile world | Workbench, game |

`-NoGame` stops after the preview and needs neither. `-Tile all` does all five
tiles; their bundles are built side by side.

An accepted change still has to be built into the 5 km map, and then the 20 km
map: a tile shows one place. Frame rate is judged on those maps only, with
`Measure-World.ps1` in full mode.

## Look.ps1

Steps:

1. **Bundle.** `python -m biome_brain.looktiles ensure` builds a tile's bundle
   only when something it is made from changed: the Python code, the profile,
   the tile settings, the DEM, the files the profile names, the map bundle. It
   does not see a download cache that changed: `-FreshBundle` builds anyway. No
   Workbench, no build lock (each job has its own state folder).
2. **Preview** against the bundle the world was built from. A check that passed
   then and fails now, or got worse by half, stops the round (exit 3) with the
   pictures to look at; `-Force` goes on. Old flags do not stop it. New green
   patches in the golden grass always count as new, so a change that wants
   them needs `-Force`.
3. **World.** The new bundle, the materials, the writers, the build scripts and
   the plugin are compared with what the world was made of (next section) and
   the cheapest valid way is taken. Then it compares again: a world that still
   differs fails the round instead of showing old ground as new.
4. **Pictures**: the tile's viewpoints, before and after. Before pictures are
   the last round's when the world, the views and the shot settings are the
   same (a hash over the world's files); else they are taken first. If the
   after pictures fail, the before ones are kept for the next run.
5. **Sheet**: before, after and their difference x4 per view, with the mean
   difference. Two launches of the same ground differ by about 0.65 of 255, so
   a view under 1.0 is called unchanged.

Options: `-Tile a,b|all`, `-Label`, `-Bundle <folder>` (use a bundle you have),
`-FreshBundle`, `-Rebuild` (build the world whatever changed), `-FastObjects`,
`-Force`, `-NoGame`, `-NoShots`, `-DryRun`, `-WaitFree [-PollMinutes 1]
[-MaxWaitHours 8]`, `-SettleSeconds 3`.

Exit codes: 0 done, 1 a step failed (its log is named), 3 the preview found
something new, 75 the PC is busy.

**A busy PC.** Steps 1 and 2 run whatever else goes on. Steps 3 and 4 need no
Biome Brain build and no `ArmaReforger*` process, whoever started it. Look.ps1
never closes one it did not start: it says what runs and ends with 75, or waits
with `-WaitFree`. Run the same command again later; finished work is not
repeated.

Paths come from `enfusion/tools/look_tiles.json` (`build.*`, `shots.*`).
`Measure-World.ps1` and its BBBench addon are outside the repository.

## The preview

    biome-brain preview <bundle> [--against <bundle>] [--zone terrace] [--out <folder>]

Paints the surfaces as `Write-SurfaceLayers.ps1` does (order, blur, at most 5
materials in a 64 m block, the families, what is kept and dropped first, all
read from the script itself) in the materials' far colours, with roads, water
and objects drawn on top. On the 5 km map its counts equal the real writer's in
every number (4,136 blocks with blends, 439 over five, 0.202% of the paint
moved). It is a picture from above: it does not show grass blades, light or
distance.

Checks, each with the worst places: blocks over five materials, straight and
stair-stepped borders, small patches, discs and rectangles, hard edges, pale
spots, green patches in golden grass, surfaces on the road bed, sand out of
place, rock, cut bank and stony grass on flat ground, verge away from a road,
creek fringe away from a creek, land paint under water, objects over their caps,
objects on roads or in water.

## How a world knows what it is made of

- `<addon>/source/<bundle>`: the copy of the bundle it was built from.
- `<addon>/<World>.tools.json`: hashes of the paint writer, the satellite
  writer, the build scripts and the import plugin. `Build-EnfusionMap.ps1`
  writes it at the end; a world without it (older, or finished with `-Resume`)
  is built again once.
- `<addon>/<World>.build_progress.json`: a build that did not finish is refused
  (its `source/` copy is already the new bundle).
- `<addon>/<World>.update_in_progress.json`: exists only while an update writes.
  It names the backup. Found at the start of the next update, the old files go
  back first; `Build-EnfusionMap.ps1` drops it, as it replaces the world.

In doubt the answer is "build", never "nothing changed".

## Update-GroundPaint.ps1

    ./enfusion/tools/Update-GroundPaint.ps1 -Bundle <new bundle> -AddonDir <addon> -World <world> [-NormalMaps] [-Force] [-SatelliteUncompressed] [-KeepBackup]

The satellite map, the ground paint and the materials it names are files. This
runs the build's own writers for them on a finished world: no Workbench.

- Takes the build lock (busy: exit 75). Refuses a world Biome Brain did not
  build or did not finish, other heights, another grid, a game that has the
  addon loaded, and a Workbench whose project cannot be told (it might hold
  this world and save the old ground back). A Workbench open on this addon is
  parked on an empty world meanwhile and the world opened again.
- Writes only what changed; warns when the bundle also changes roads, objects
  or forests, which a repaint leaves as they are.
- Backs up first (`%LOCALAPPDATA%\BiomeBrain\paint_backup`). A failure or
  Ctrl+C puts everything back.
- `tests/test_fast_loop.py` checks that the repainted files are byte for byte
  those of a fresh terrain; in the game a repainted and a freshly built terrace
  differed by 0.65 of 255, the noise of two launches.

It works on any world of Biome Brain with the new bundle's heights, the 5 and
20 km maps too.

## Update-Objects.ps1 (not yet run in Workbench)

    ./enfusion/tools/Update-Objects.ps1 -Bundle <new bundle> -AddonDir <addon> -World <world> [-Force] [-KeepWorkbench]

Objects are entities in the world's layer files, so this needs Workbench: it
opens the world, `BB_ImportObjects` (`BB_FastLoop.c`) deletes every `BB_Obj_`
entity and places the CSVs again, settles and saves. Roads, rivers, forests
and your own entities are counted before and after. A failure ends the
Workbench it started and puts the layers, terrain and objects back.

Its plugin calls have not been compiled or run yet. Until
`GAME_TODO.ps1` has passed, Look.ps1 builds the tile's world fresh for an
objects change (about 85 s); `-FastObjects` uses the update.

Why not `Build-EnfusionMap.ps1 -Update`: it rewrites the heights and makes the
road generators anew, and on the built 5 km world it crashed Workbench at the
first save, 4 of 4. The object update touches neither.

## Which build steps need Workbench

| step of Build-EnfusionMap.ps1 | Workbench |
|---|---|
| addon, world, empty terrain, copies of bundle, plugin, resources | no |
| heights (`Write-TerrainHeights.ps1`) | no (world closed) |
| roads, road lines, rivers, forest areas, objects, environment (`BB_Import`) | **yes** |
| settle, save (the save also writes the ground the roads reshaped) | **yes** |
| satellite map, normal maps, ground paint | no (world closed) |
| reopen, settle, save | **yes** |

## Timing

See the table in the result note of the test run
(`bench/fastloop/RESULT.md` beside the tiles; not in the repository). In short,
on the test PC, one tile:

| step | old, 5 km | one look tile |
|---|---|---|
| bundle | 206-240 s | 65-105 s (object re-pick: see the note) |
| preview | none | 6-8 s |
| world, paint change | 596-610 s | about 4 s |
| world, other change | 596-610 s | about 85 s (44 s build, 41 s Workbench closing) |
| pictures, 5 views | 160 s in full mode | look mode not measured yet |

`bench/fastloop/GAME_TODO.ps1` runs the checks that are still open.
