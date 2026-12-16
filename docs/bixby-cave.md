# Sea cave, beach rocks, wreck, cabin and footbridge at Bixby Creek

Placed by `placements/point-sur-20k/bixby-beach.csv` (the footbridge by
`bixby-footbridge.csv`, the houses up the canyon by `bixby-canyon-cabins.csv`). The cave, the rocks and the
footbridge are Biome Brain's own models, built by script; everything else in the
file is a stock prefab.

| File | What it is |
|---|---|
| `src/biome_brain/notches.py` | cuts the ground a placed model needs out of the terrain |
| `enfusion/notches/BB_SeaCave_01.json` | the cave's cut, in the model's own metres |
| `assets/bixby/cave_fit.py`, `cave_site.json` | the cliff the cave is shaped to, read off the heightmap |
| `assets/bixby/build_cave.py`, `rockform.py` | the cave and the three beach rocks |
| `assets/bixby/timber.py`, `build_footbridge.py` | the plank footbridge and the plank step of the cabin: the shapes, and Blender's part |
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
| `BB_Footbridge_01` | 10.2 m of planks, 1.3 m walked width, no rails; seven steps with two handrails up the east bank | 1,080 / 900 / 350 / 200 | 212 / 420 |
| `BB_DoorStep_01` | 1.8 x 0.4 m, 0.43 m deep (0.2 m over the ground) | 48 / 40 | 12 / 48 |

Stock granite and wood textures only. One entity each, static, not replicated.

## Cliff pieces (not placed yet)

Eleven pieces of sea cliff that the terrain's 2 m cells cannot show: four feet that stand
in the sand, five faces, two ribs. `Assets/Rocks/BiomeBrain/BixbyCliff_01`, prefabs in
`Prefabs/Rocks/BiomeBrain/BixbyCliff_01`. All are cut by the same crack planes as the cave:
beds that slant down to the right, joints across them; some blocks stand out, some are gone.

| Model | Size | Triangles, LOD 0 / 1 / 2 / 3 | Colliders: people / bullets |
|---|---|---|---|
| `BB_CliffFoot_01_A` | 9.8 x 4.7 x 5.5 m | 5,000 / 1,799 / 600 / 120 | 498 / 2,199 |
| `BB_CliffFoot_01_B` | 10.1 x 4.8 x 4.7 m | 4,999 / 1,800 / 600 / 151 | 500 / 2,199 |
| `BB_CliffFoot_01_C` | 6.2 x 5.9 x 5.9 m | 5,000 / 1,800 / 600 / 120 | 500 / 2,200 |
| `BB_CliffFoot_01_D` | 11.7 x 7.0 x 3.4 m | 4,499 / 1,600 / 549 / 120 | 499 / 2,200 |
| `BB_CliffFace_01_A` | 16.5 x 10.1 x 14.7 m | 7,998 / 2,799 / 898 / 533 | 499 / 2,200 |
| `BB_CliffFace_01_B` | 17.2 x 9.7 x 13.7 m | 7,999 / 2,799 / 898 / 410 | 499 / 2,199 |
| `BB_CliffFace_01_C` | 9.4 x 7.0 x 9.5 m | 4,999 / 1,800 / 599 / 125 | 500 / 2,199 |
| `BB_CliffFace_01_D` | 10.0 x 7.0 x 9.4 m | 4,999 / 1,799 / 600 / 135 | 500 / 2,200 |
| `BB_CliffFace_01_E` | 10.2 x 7.5 x 10.5 m | 4,999 / 1,800 / 599 / 154 | 499 / 2,199 |
| `BB_CliffFace_01_F` | 6.9 x 10.9 x 15.8 m | 6,999 / 2,499 / 799 / 313 | 500 / 2,200 |
| `BB_CliffFace_01_G` | 6.8 x 11.9 x 16.9 m | 6,999 / 2,499 / 800 / 118 | 500 / 2,199 |

- **Origin**: on the ground line at the front of the piece, +Z out to sea. It goes 1.2 to 1.5 m
  under the ground and is open to the hill behind: 64-degree ground for a face (a rib 68,
  a foot about 72, the washed rib `Foot_01_D` 60).
- **Placing**: neighbours overlap by 15 to 25 %, turned at most 20 degrees from the cave's
  yaw (312) so that the beds run on, scale 0.85 to 1.25, never mirrored.
- **Textures**: two texture sets. The first carries tiling stock rock, the second the piece's
  own baked maps (normal and occlusion 1024, masks and large colour 512): red mask red-brown
  earth, green the wet dark foot, blue algae. Colours aimed at (linear albedo): dry rock
  0.097 0.091 0.089 (looks as bright as the rock ground), earth 0.080 0.057 0.043, wet 0.025 0.024 0.023.
- **Rock texture**: `BB_GreyRock_01`, the grey rock the ground has. Without its `.edds` in
  `enfusion/addon` the stock Granite_04 and 05. Another one: its maps and mean colour into
  `TEX` of `assets/bixby/write_cliffs.py`, its name into `ROCK` and `WET`, run the script.
- **Proposed places**: `assets/bixby/proposed-bixby-cliffs.csv`, 13 rows round the cave's
  headland, read off the heightmap by script. No build reads that folder.

After a change: `blender -b --python assets/bixby/build_cliffs.py -- --out DIR --fbx DIR` (about
a minute a piece), the `.fbx` into `enfusion/models/Assets/Rocks/BiomeBrain/BixbyCliff_01`,
`python assets/bixby/write_cliffs.py --from DIR --tif DIR`, and the `.tif` through Workbench
(`BB_RegisterResource`, `BB_ImportSource`); git takes the `.edds`.

## The timber models: no hand work

`BB_Footbridge_01` and `BB_DoorStep_01` ship as `.fbx` in `enfusion/models` (the
folders they have in the addon), their `.xob.meta` in `enfusion/addon`.
`Build-EnfusionMap.ps1` has Workbench make both `.xob` in every build, before the world
opens (`OwnModels.ps1`: "making Biome Brain's own models"; a `WARNING:` line when one
fails, the model already in the addon then stays). The rows count as ready without the
`.xob` (`notches.ready`). The `BB_Footbridge_01.xob` in this checkout is the first,
plainer bridge: the build overwrites the addon's copy of it. Not yet run in Workbench.
Start that first build with Workbench closed, so it reads the new `.meta` (two materials).

After a change to `timber.py`: `blender -b --python assets/bixby/build_footbridge.py --
--fbx enfusion/models/Assets/Structures/BiomeBrain/Footbridge_01`, then
`python assets/bixby/write_cave.py`, and the sizes it prints into `prefab_sizes.MEASURED`.

The cave's `.fbx` ships the same way since 16 December 2026 (`BB_SeaCave_01`, without
the thin blade that stood on the right foot of its cliff): after a change to
`build_cave.py` copy the new one to `enfusion/models/Assets/Rocks/BiomeBrain/BixbyCave_01`.

## Workbench, in order (the cave and the rocks)

Not done yet.

1. Copy `enfusion/addon/*` into the test addon. Copy the FBX files:
   `BB_SeaCave_01` and `BB_BeachRock_01_*` to
   `Assets/Rocks/BiomeBrain/BixbyCave_01`.
2. Open the addon (`Start-Workbench.ps1 -Gproj <addon>/addon.gproj -Module
   ResourceManager -Wait`), then
   `biome-brain import-fbx <addon>/Assets/Rocks/BiomeBrain/BixbyCave_01/*.fbx`.
3. Copy each new `.xob` and `.xob.meta` back to the same folder in this
   checkout's `enfusion/addon` and run `python assets/bixby/write_cave.py`. It
   puts the models' GUIDs into the prefabs and must print `True` for all.
   That turns the models and the notch on.
4. Export the map **again** (`run ... --features --objects`, or `bundle-full`): the notch is
   cut into the heights, so a re-pick is not enough. The log must say
   `notch  : 67 terrain points cut for BB_SeaCave_01`.
5. `Build-EnfusionMap.ps1 ... -Update` on that bundle.

Then look at:

- **Material.** The foot of the cliff should be dark and the top light. The other
  way round: set `FLIP = True` in `write_cave.py` and run it again.
- **Outside stone.** The cave's dry stone is `BB_SeaCave_Cliff_01` (with the stain
  `BB_SeaCave_Ochre_01`), lighter and cooler than the beach rocks' `BB_SeaCave_Rock_01`:
  its upright face gets less sky light than the cliff paint beside it (`CLIFF` in
  `write_cave.py`).
- **Light inside.** Two materials take less ambient light (`DiffuseIBL`,
  `SpecularIBL`). Whether that is dark enough, or too dark, shows only in the game.
- **Seams** from the beach, from above and at the sides of the mouth; the ground
  cover at the back of the cave (the floor is painted sand).
- **Walking** in to the back wall and shooting at the walls and the roof.
- **The cabin's door** open and walked through, and the wreck's depth in the sand.

## The other things

The wreck and the cabin are symbols for Jack Kerouac's "Big Sur", not places that
exist. The footbridge and the houses up the canyon are.

- **Wreck**: the stock static S105 wreck, 0.45 m into the dry sand at the foot of
  the slope, ground 4.0 m. A plain model: no vehicle, no fire, no replication.
- **Cabin**: `House_Wooden_E_1I02` (14.8 x 13.1 m with its two lean-to porches,
  7.4 m high: dark weathered boards, shake roof, two chimneys, a hall and four
  rooms with furniture) on the flat north of the creek, middle about E 598667,
  N 4025774, ground 8.5 to 9.2 m, 1.6 m above the creek bed. The hall door looks
  to the trail and the creek (110 degrees); the ground before it stays free
  (`prefab_sizes.DOORS`, `handplaced.door_spaces`). The foundation reaches 4.6 m
  under the floor, so no side is open. A plank step (`BB_DoorStep_01`) lies before the
  hall door's landing, which was 0.4 m up: now two steps of 0.19 m. The porch and the
  landing's ends have the house's own stairs. Table, firewood and chopping block are
  beside the door.
- **Boulders of the turnout** (`bixby-bridge-viewpoint.csv`): the stock granite
  beach stones in pale tan (`BB_TanBoulder_01` to `_03`, `assets/bixby/
  write_boulders.py`) in place of the mossy forest stones. The tint is worked out
  from the textures: 0.14 0.11 0.075 linear, 1.1 to 1.6 times the game's granite in the
  same light (seen on 15 December 2026; before, 0.22 0.17 0.11, 1.5 to 2.1 times).
- **Footbridge**: `BB_Footbridge_01`, middle at E 598695.5, N 4025879.5, 8 m from
  the place the owner named (its gate posts are 6 m from it): the spot and the
  turn (275 degrees) were fitted to the shipped ground, so that the west end is
  level with the bank and 0.6 m is free between the stringers and the creek bed. It is
  made after the owner's photo: weathered grey-brown planks laid crosswise, none alike in width
  or length, broad boards at the entrance, two square dark posts (the right one chest
  high). The stair here goes
  straight up the bank. In the photo it runs along the rock wall, across the bridge's end: from
  below on the left, past the landing, up to the right, on two stringers with one handrail. That
  does not fit the shipped ground (2 m cells, 16 December 2026): on the left of the landing
  the bank lies level with the planks (-0.3 to +0.3 m over 9 m), so there is nothing to go down to
  and a stair going up would end 0.9 m in the air; on the right it rises 0.8 m in 6 m, so a stair
  as steep as the one in the photo would hang over it, and the trail is on the other side. A
  stair slanted up to the left would have the bank about 0.4 m higher at one end of
  each tread than at the other. It would need a wall and a gully cut into the terrain. The length and each step are fitted to the
  ground at this row (`timber.GROUND`): no step over 0.19 m, the last tread 0.01 to
  0.11 m over the bank. People walk on one unbroken body that runs into the ground at
  both ends, at most 23 degrees steep, within 0.12 m of the wood. Across it the bank rises
  at 40 degrees; two game granite rocks are sunk in it as the steep face of the
  owner's photo, with ferns on both sides, more on the left.
- **Creek trail**: OSM has none. `sources.roads.drawn` in `point-sur-20k.yaml` has
  two foot trails, routed over the lidar ground without wading: from the canyon
  lane down the south bank to the steps (269 m), and from the west end past the
  cabin to the beach (431 m). The steepest part of the first is a side slope of
  30 to 40 degrees for 12 m, 30 m north of the bridge.
- **Houses up the canyon**: 26 wooden models on the outlines of the map and on three
  roofs the map lacks (a wing at E 598954, N 4025833, seen in NAIP; a wing at
  E 599146, N 4025575, seen in NAIP and lidar; a low roof at E 599184, N 4025594,
  seen in lidar). Concrete and plaster houses stood on four of them, stone barns on
  three. Two cabins in a line stand for a long roof. Not placed, because neither
  NAIP nor lidar shows a roof: E 598917 N 4025845, E 598953 N 4025794, E 599019
  N 4025712 (bare ground), E 598988 N 4025701 (a tree by its lidar shape),
  E 599107 N 4025688; and two red-brown patches NAIP shows at E 598926 N 4025889,
  where the older lidar has open ground. The white trailers or cars are left out. Three bare drives
  beside the lane are drawn as dirt, as NAIP shows them. The garden drive
  (E 599058, N 4025719) ends at the creek; how it joins the lane is hidden by trees.
