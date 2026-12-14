# Workbench test sheet: waves

Nothing on this sheet has been seen in Workbench yet. The owner saw waves
"breaking the wrong direction" at Point Sur, a coast with the sea to the west.

The game has two wave systems:

- **Shore breakers** run toward the land by the distance to the shore. They
  need `ShoreSimulation` on the world and a shore map built in Workbench. All
  three stock islands have both. Biome Brain's worlds had neither, so there
  were no breakers at all and the `ShoreWave*` values of `BB_Ocean_01` did
  nothing. The build now sets one and makes the other.
- **Open-sea swell** runs where `OceanWindAngle` points, the same everywhere.
  This is most likely what the owner saw. The old file had angle 90 (never checked) and
  `OceanPerpWaves 0.661`: waves against the wind kept 66% of their strength,
  so about 40% of the swell ran the other way whatever the angle. Now 0.05.

What is open: what the angle means. For a swell from compass bearing B:

| Name in `ocean.py` | Meaning | Angle for B = 315 |
|---|---|---|
| `compass_from` (assumed) | clockwise from north, where it comes from | 315 |
| `math_to` | from east toward north, where it goes | 315 |
| `compass_to` | clockwise from north, where it goes | 135 |
| `math_from` | from east toward north, where it comes from | 135 |

So at Point Sur only the sign can be wrong: 315 or 135.

## Files to swap

Copy a variant over the file of the same name in
`<addon>/Terrains/BiomeBrain/` with the world closed (`BB_OpenWorld` on the
empty test world first), then open the world again. A variant is
`BB_OceanSimSwell_01.emat` or `BB_Ocean_01.emat` with the lines named here
changed. Put the shipped file back at the end.

## Order

1. **The shore map.** Build the world. Pass: the log says
   `shore map: <World>.smd written`, and `<World>.smd`, `<World>_SMD.conf` and
   `.Shore/` lie beside the `.ent`. Fail, a warning: run "Build shore map" in
   the World Editor by hand and read its message in the console. If the build
   hangs at this step, a box is open: use `-NoShoreMap` and say which box.
2. **Which way the swell runs, in numbers.** No eyes needed:
   ```powershell
   ./enfusion/tools/Measure-OceanDirection.ps1 -X0 0 -Z0 0 -Angle 315 -Out <scratch>/a315.json -Python <venv python>
   ```
   (0, 0 is open sea 31 to 34 m deep in the Point Sur window.) Pass:
   `travels_to_deg` near 135, `forward_share` over 0.85, `fit` over 0.8.
   `travels_to_deg` near 315: the sign is wrong, go to step 3 and change
   `ANGLE_CONVENTION`. `"frozen": true`: the sea stands still in edit mode;
   measure in play mode or judge by eye from 60 m over the beach. A low `fit`:
   do not trust the direction.
3. **What the angle means.** Measure with `OceanWindAngle 0`, then 90:

   | Comes from at 0 | Comes from at 90 | Convention |
   |---|---|---|
   | north (0) | east (90) | `compass_from` |
   | south (180) | west (270) | `compass_to` |
   | west (270) | south (180) | `math_to` |
   | east (90) | north (0) | `math_from` |

   The script prints `conventions` for each; the one in both lists is right.
   Set it in `src/biome_brain/ocean.py` (`ANGLE_CONVENTION`), put
   `wind_angle(315)` into `BB_OceanSimSwell_01.emat`, run `tests/test_ocean.py`.
   None fits both: the axis is mirrored; send the four numbers back.
4. **The old sea.** Angle 90 with `OceanPerpWaves 0.661`. It should measure a
   `forward_share` near 0.6 and look like what the owner saw. That proves the
   cause.
5. **The breakers alone.** `OceanWindSpeed 3`, `OceanAmplitude 0.1`: the swell
   is nearly gone and what is left at the beach is the shore system. Pass: white
   lines come in and run up the sand. Then `ShoreEnabled 0` in `BB_Ocean_01`:
   they vanish. The Diag menu's "Shore > Debug visualize" shows the distance and
   direction the engine uses.
6. **Wind.** `ShoreWaveWindInfluence 0`. If the breakers are much larger than
   with 1 in calm weather, ship 0: Pacific swell breaks without local wind, and
   the marine layer has only 1 to 4 m/s.
7. **Look.** `ShoreWaveLength 45` with `ShoreWaveDampeningDistanceCoef 2`:
   longer, wider spaced breakers. Keep it if it looks more like the real beach.
8. **Crests.** `OceanChoppyParam 0.017`, then `-0.05`. The engine's own text:
   negative is sharper, positive smoother. Expect a change of shape, none of
   direction.

In the game, stand on the beach and look west: crests come toward you and a
little from the right. Then change the wind direction in Game Master. The swell
should not turn (its angle is in a file, not in the weather); if it does, say so.

## Known

- The sea floor is not the cause. In the Point Sur window it falls steadily
  from the shore (7% at first, 31 m deep 800 m out), with no bar and no shelf.
- The waterline is a step: the land ends 1 m or more above the sea (the
  profile's `sea_level_m: 1.0`) and the sea floor starts 0.65 m under it, 1.8 m
  within one cell. Breakers may look cut off at the sand.
- `DeepMapCoord 0 0 4096 4096` places a `DeepMap` picture. Neither the stock
  ocean nor ours has one, so it does nothing.
