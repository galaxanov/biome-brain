# Sea cave, beach rocks, wreck, cabin and footbridge at Bixby Creek

Placed by `placements/point-sur-20k/bixby-beach.csv`. The cave, the rocks and the
footbridge are Biome Brain's own models, built by script; everything else in the
file is a stock prefab.

| File | What it is |
|---|---|
| `src/biome_brain/notches.py` | cuts the ground a placed model needs out of the terrain |
| `enfusion/notches/BB_SeaCave_01.json` | the cave's cut, in the model's own metres |
| `assets/bixby/cave_fit.py`, `cave_site.json` | the cliff the cave is shaped to, read off the heightmap |
| `assets/bixby/build_cave.py`, `rockform.py` | the cave and the three beach rocks |
| `assets/bixby/build_footbridge.py` | the plank footbridge |
| `assets/bixby/write_cave.py` | their materials, prefabs and `.meta` in `enfusion/addon` |

## How a cave fits a height field

The terrain has one height per point, so the cliff over a cave would fill it.
Workbench has a hole tool, but no shipped map uses it, its file format is not
known here and scripts cannot reach it. So it is not used. Instead:

1. The ground under the cave's floor is cut down to the sand's height (67
   vertices on 2 m cells, up to 27 m down).
2. The model is the roof, the walls, and the piece of cliff the cut took away. Its
   outer rock is shaped to the uncut cliff and runs on into it all
   round. Its foot goes under the sand.

A notch file named after a prefab (`enfusion/notches/<name>.json`) turns this on for any model.
`notches.py` has the format and limits (400 m2, 40 m deep). The rules:

- The ground is only ever lowered, at the vertices of the cells the polygon
  touches. The floor starts from the ground at the `sill`, so it follows a beach
  whose height changes.
- It is the last step on the heights, after the sea floor and the shore step, and
  is held again after the bridge banks and the river channels are cut. A window and the full map get the same cut.
- No `.xob` in `enfusion/addon`, no row for that prefab, objects off, or cells
  over 2 m: no cut and no model.
- `objects/notches.json` in the bundle holds what was cut. `biome-brain objects`
  leaves the model out when its row was moved since, and says to export again.

## The beach it was fitted to

The heights are those of the shoreline step (the branch `shoreline`: sea at 0 m,
the sand at 2-3 m lowered by 0.6-0.8 m), exported with its 2 m window around
Bixby. **Build the cave on a map with that step.** The sand runs into the cave
without a step: about 1:8 on the beach, then from 2.7 m at the mouth to 3.1 m at
the back wall. The open-sea swell is 0.42 m standard deviation
(`docs/workbench-tests/waves.md`), so even a wave four times that stays 1 m under
the floor. How far the game's breakers wash up the sand was not measured: look.

All rows stand on the ground (`ground`, or `ground` with an offset), and the
floor starts from the sand at the mouth, so they follow a later change of the
beach. After a change of more than about 0.3 m at the cave, run `cave_fit.py` and
`build_cave.py` again: the cliff's shape is in the model.

## Where the cave is

Pivot 598425.5, 4025495.5 (EPSG:26910), the mouth facing 312 degrees. Read from
the owner's photo (the far headland's skyline and the waterline fit to a few
pixels), the owner's words ("at the end of where the sand is") and the lidar,
which shows an overhang there. Good to about 8 m. That it goes into the foot of
the cliff, and not through a free-standing rock, is a reading of the photo.

To move it: edit its row, then

```
python assets/bixby/cave_fit.py <heightmap.tif of a build without the cave, with the shoreline step>
blender -b --python assets/bixby/build_cave.py -- --fbx <folder> --check
```

and import the FBX again. `--check` shoots rays from the beach, from inside, from
above and from the bridge and prints the share that slips through a gap. A test
fails when the row and `cave_site.json` disagree.

## The models

| Model | Size | Triangles, LOD 0 / 1 / 2 / 3 | Colliders: people / bullets |
|---|---|---|---|
| `BB_SeaCave_01` | mouth about 6 m wide, 3.6 m high; 9.9 m deep; up to 4.2 m high inside, 1.75 m at the back | 20,000 / 7,000 / 2,400 / 900 | 3,000 / 6,000 |
| `BB_BeachRock_01_A`, `_B`, `_C` | 1.9 to 2.5 m high with the foot | 1,900-2,600 / 660-910 / 230-310 / 80-120 | 285-390 / 570-780 |
| `BB_Footbridge_01` | 10.8 m span, 1.1 m wide, no rails; seven steps with one handrail on the south bank | 420 / 420 / 312 / 168 | under 400 |

Stock granite and wood textures only. One entity each, static, not replicated.

## Workbench, in order

Not done yet.

1. Copy `enfusion/addon/*` into the test addon. Copy the FBX files:
   `BB_SeaCave_01` and `BB_BeachRock_01_*` to
   `Assets/Rocks/BiomeBrain/BixbyCave_01`, `BB_Footbridge_01` to
   `Assets/Structures/BiomeBrain/Footbridge_01`.
2. Open the addon (`Start-Workbench.ps1 -Gproj <addon>/addon.gproj -Module
   ResourceManager -Wait`), then
   `biome-brain import-fbx <addon>/Assets/Rocks/BiomeBrain/BixbyCave_01/*.fbx
   <addon>/Assets/Structures/BiomeBrain/Footbridge_01/*.fbx`.
3. Copy each new `.xob` and `.xob.meta` back to the same folder in this
   checkout's `enfusion/addon` and run `python assets/bixby/write_cave.py`. It
   puts the models' GUIDs into the prefabs and must print `True` for all five.
   That turns the models and the notch on.
4. Export the map **again** (`run ... --features --objects`, or `bundle-full`): the notch is
   cut into the heights, so a re-pick is not enough. The log must say
   `notch  : 67 terrain points cut for BB_SeaCave_01`.
5. `Build-EnfusionMap.ps1 ... -Update` on that bundle.

Then look at:

- **Material.** The foot of the cliff should be dark and the top light. The other
  way round: set `FLIP = True` in `write_cave.py` and run it again.
- **Light inside.** Two materials take less ambient light (`DiffuseIBL`,
  `SpecularIBL`). Whether that is dark enough, or too dark, shows only in the game.
- **Seams** from the beach, from above and at the sides of the mouth; the ground
  cover at the back of the cave (the floor is painted sand).
- **Walking** in to the back wall and shooting at the walls and the roof.
- **The cabin's door** open and walked through, and the wreck's depth in the sand.

## The other things

The wreck, the cabin and the footbridge are symbols for Jack Kerouac's "Big Sur",
not places that exist.

- **Wreck**: the stock static S105 wreck, 0.45 m into the dry sand at the foot of
  the slope, ground 4.0 m. A plain model: no vehicle, no fire, no replication.
- **Cabin**: `Shed_02_square` (4.4 x 3.7 m, one room, wooden) with a table,
  firewood and a chopping block, on the flat north of the creek 170 m up from the
  bridge, 1.5 m above the water. The nearest mapped building is over 250 m away. No
  trail is mapped to it, so none is drawn. Its one door is in the wall with the
  window (read from the model: socket and wall hole at x 0.69, +Z side; 1.0 x 2.1 m,
  a closed door to open), so yaw 192 turns it to the footbridge; the doorway's
  middle is at E 598670.5, N 4025773.1. The 3 x 3 m before it stay free of plants and stones
  (`prefab_sizes.DOORS`, `handplaced.door_spaces`).
- **Boulders of the turnout** (`bixby-bridge-viewpoint.csv`): the stock granite
  beach stones in pale tan (`BB_TanBoulder_01` to `_03`, `assets/bixby/
  write_boulders.py`) in place of the mossy forest stones. The tint is worked out
  from the textures, not yet seen in the game.
- **Footbridge**: 24 m south of the cabin, over the creek.
