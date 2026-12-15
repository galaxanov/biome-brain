# Workbench and game test: objects on the ground

What the tests in the repo cannot show: that Workbench compiles `BB_Seat.c`
and `BB_ModelFeet.c`, that the engine turns the angles the way the rule means
them, that the ground is at rest when the last settle runs, and how it looks.

## 1. The steep test set (about 5 minutes)

```powershell
$py = 'C:\Users\baile\BiomeBrain\venv\Scripts\python.exe'
& $py scripts\make_seat_test.py C:\Users\baile\BiomeBrain\bench\grounding\out
enfusion\tools\Build-EnfusionMap.ps1 -Bundle C:\Users\baile\BiomeBrain\bench\grounding\out\seat-test -AddonDir C:\Users\baile\BiomeBrain\addons\seat-test -World seattest
```

The hill rises to the north in bands: z 0-90 flat, 90-180 10 degrees, 180-270
20, 270-360 30, 360-430 40. On each band: 12 models per row from x = 20, 20 m
apart, rows at 16 and 46 m into the band; at x 270-290 (66 m in) three
outcrops; from x = 300 a fence, from 365 a wall, from 430 a guard rail, each
up the slope, across it and at 45 degrees.

Read in the output:

| line | must be |
|---|---|
| console.log | no script error naming a `BB_` file |
| `objects: settled ...` rounds | the last two move 0 |
| `ground check` lines | the counts of `report.json` `grounding` per file; gaps within 3 cm of it |
| `seattest.floating.txt` | only the house on 40 degrees (40, 376), the truck (240, 406), the table (180, 376) and the log (40, 406), as offline |
| `outcrops` line | worst gap under 0.1 m |
| `objects: ... would not stay` | must not be there. On 15 December 2026 fences, walls and rails swung by up to 7.8 m in every round: their prefabs carry `placement slopelandcontact`, the editor's own slope alignment, which overwrites height and lean. The plugin sets it to `none` (`FreePlacement`) |

A leaned object that shows a gap here and none offline means the angles turn
the other way: compare one entity's axes (`BB_Probe`) with `Seat.up`.

Pictures (`BB_Camera`, 3 m over the ground, looking west along the band and
north up it), each at 20 and 30 degrees: the houses' low side (the foundation
is a wall with a texture, no open underside), a door one can walk into, the
fence, wall and rail joints up the slope (no steps, no gaps), logs, table and
bushes lying on the slope, boulder undersides.

## 2. In the game

Play the same world: the gaps must look the same as in the editor (the game
builds the roads' ground by itself). Walk into one house per band; walk along
the wall at 30 degrees.

## 3. A real map

The Bixby window (`--window 597200,4024460,599700,4026960`): the ground check
of the build against `report.json` `grounding`, the number of settle rounds and
their seconds, and the 10 worst places of `<World>.floating.txt` by camera.
