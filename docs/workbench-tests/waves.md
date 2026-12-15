# Test sheet: waves

Tested in the game on 14 December 2026 (Arma Reforger, play mode) on a
3 km Point Sur window built with this code: addon `atmo test`, world
`atmotest`, bundle `point-sur-20k` window 598224,4017200,601296,4020272 at 2 m.
The owner saw waves "breaking the wrong direction" at Point Sur, a coast with
the sea to the west.

The game has two wave systems:

- **Shore breakers** run toward the land by the distance to the shore. They
  need `ShoreSimulation` on the world and a shore map built in Workbench. All
  three stock islands have both. Biome Brain's worlds had neither, so there
  were no breakers at all. The build now sets one and makes the other.
- **Open-sea swell** runs where `OceanWindAngle` points, the same everywhere.

## How it was measured

A bench mod in the game read `BaseWorld.GetOceanHeight` on a grid of open sea
(512 m square, 16 m apart, 60 frames over 15 s) and on two lines across the
surf, then fitted the direction the height pattern moves (space-time least
squares, `ocean.measure_direction`). Frames shot straight down from a fixed
camera checked it by eye. The north beach faces west-north-west (line at
z = 2000, from 270 m out to the sand); the south beach of the tombolo faces
south (line at x = 1300).

## Results

| Sea | Swell runs to | From | Forward share | Height std | North beach | South beach |
|---|---|---|---|---|---|---|
| Before (angle 90, `PerpWaves 0.661`, no shore sim) | 359 (north) | 179 | 0.93 | 1.82 m | swell along the beach, no breakers | no breakers |
| Angle 0 | 90 (east) | 270 | 1.00 | 1.91 m | | |
| Angle 90 | 359 (north) | 179 | 1.00 | 1.76 m | | |
| Angle 315, shore sim, wind influence 1 | 133.5 (south-east) | 313.5 | 1.00 | 1.87 m | swell onto the sand (0.99 toward land), **no breakers** | breakers onto the sand |
| Shipped: 315, `OceanAmplitude 0.4`, `ShoreWaveWindInfluence 0` | 133.5 | 313.5 | 1.00 | 0.42 m | swell and breakers onto the sand (0.99) | breakers onto the sand |

- **The cause.** The old angle 90 ran the swell north, along the Point Sur
  beach (left to right seen from the sand looking out to sea), and there were
  no breakers to run onto it. `OceanPerpWaves 0.661` was not the cause: 93%
  of the swell still ran forward, not the 60% guessed.
- **The angle** counts from east toward north, where the swell goes
  (`math_to`): 0 ran east, 90 north, 315 south-east. For a north-west swell
  that is the same number as a compass bearing, so 315 was right; any other
  coast was not. `ocean.ANGLE_CONVENTION` and `OceanAngle.ps1` now say
  `math_to`.
- **Breakers and wind.** With the swell nearly off, the breakers alone ran
  toward the land on the south beach (0.95 of the motion, 5 cm std on the
  line) and were absent on the north beach (1 cm, the noise floor). With
  `ShoreEnabled 0` the south beach went flat too (0.9 cm). With
  `ShoreWaveWindInfluence 0` both beaches had breakers running onto the sand
  (north 0.98, 3.5 cm; south 0.96, 6.9 cm). The engine scales breakers by the
  weather wind: with the first weather files (clear wind 4-6 m/s,
  `GetWindDirection` 309-322) the south beach had breakers and the north beach
  none; with the wind turned round (`GetWindDirection` 140) the north beach had
  them (0.98, 3.1 cm) and the south none. So that reading is the heading the
  wind blows toward, and the first files had the north-wester backwards (fixed
  in `make_weather.py`, see the weather sheet). Pacific swell breaks without
  local wind: shipped 0, the same on every shore whatever the weather.
- Shipped files read back in the game (wind fixed, 138.7): north beach line
  0.42 m std, 0.99 toward land; south beach swell 0.12 toward land (lee).
- **Height.** At `OceanWindSpeed 13` the swell had 1.8-1.9 m height std (about
  7 m significant height): a storm sea, white-green, waves standing over the
  beach at eye level. `OceanAmplitude 0.4` gives 0.42 m (about 1.7 m
  significant height, a Big Sur summer swell) with the same wavelength and
  direction, a dark blue sea and clear white breaker lines.
- The south beach lies in the lee: the swell runs away from it (0.04 toward
  land) while its breakers run in. That is right for a north-west swell.
- Image strips (phase correlation of the straight-down frames) agreed with the
  probe at angles 0 and 90 (moves to 90 and 0) but gave 189.5 at 315; the
  probe numbers are the measure.
- fps (1280 x 720, same view, same launch): 409.6 over deep water at
  amplitude 1, 414.6 at 0.4; surf views 170-190 either way.

## For a new coast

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
   `travels_to_deg` near 315: the convention is wrong: measure angles 0 and 90 and change
   `ANGLE_CONVENTION` (0 must run east, 90 north). `"frozen": true`: the sea stands still in edit mode;
   measure in play mode or judge by eye from 60 m over the beach. A low `fit`:
   do not trust the direction.
3. **In the game.** The same numbers come from the bench mod in play mode
   (`bench/atmosphere/game` on the test PC: `BBBench` probe views and
   `analyze.py probe`); a Workbench edit-mode sea may stand still.

In the game, stand on the beach and look west: crests come toward you and a
little from the right. Then change the wind direction in Game Master. The swell
should not turn (its angle is in a file, not in the weather); if it does, say so.

## Known

- The sea floor is not the cause. In the Point Sur window it falls steadily
  from the shore (7% at first, 31 m deep 800 m out), with no bar and no shelf.
- The waterline was a step of 2.0-2.6 m over one cell in bundles made before
  `output.shoreline`. Maps built since run through 0 m at about 1:10 to 1:20,
  and the sea floor is 1-3 m shallower in the first 80 m. The shore map must be
  built again after the new terrain is in (`Build-EnfusionMap.ps1` does it
  last; `Update-Atmosphere.ps1 -ShoreMap` alone keeps the old terrain). To
  look at: breakers still form off both Point Sur beaches and at Bixby, the
  wash runs up the sand and back, and no strip of sea bed shows black in a
  wave's trough. Not seen in the game yet.
- `DeepMapCoord 0 0 4096 4096` places a `DeepMap` picture. Neither the stock
  ocean nor ours has one, so it does nothing.
