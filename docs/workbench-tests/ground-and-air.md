# Workbench test sheet: ground and air

Nothing on this sheet has been seen in Workbench. The ground materials, the
ground cover, the weather files and the plugin's new lines were written from
the game's own files (text copied, a few lines changed) and checked offline:
every resource they name exists in the game with that GUID, the text has the
shape of the stock files, the tests pass. Whether they load, and how they
look, only Workbench can say. This sheet lists what to look at, what counts
as a pass, what a failure looks like, and what to try next.

Work top to bottom. Stop at the first failure in part 1 or 2: the rest
depends on them.

## 0. Build the test world

Use the Point Sur test window (5.12 km, 2 m cells). It holds every new
surface.

```powershell
# 1. the bundle, into a folder of its own (never --out out)
biome-brain run profiles/point-sur-20k.yaml --dem out/point-sur-20k_full/heightmap.tif --window 598224,4016688,603344,4021808 --objects --features --roads --out out/test-ground

# 2. a NEW addon and a NEW world
./enfusion/tools/Build-EnfusionMap.ps1 -Bundle out/test-ground/point-sur-20k -AddonDir "C:\Users\baile\BiomeBrain\addons\ground air test" -World groundairtest
```

Why a new bundle: a bundle made before this change has the old masks (one
`grass`, one `scrub`, one `forest_floor`). A build from it shows the new sand
and nothing else new.

Why a new world: the new air (fog colour, sky probe, exposure, sound) goes to
a world that has no light yet. An existing world keeps the air it has, also
with `-Update`. To give an existing world the new air: `./enfusion/tools/Invoke-Workbench.ps1 BB_ResetEnvironment`
with the world open, then import again.

The build's `surfaces:` line should read close to this (same window, worktree
code, 11 December):

```
surfaces: 400 tiles, 3850 blocks with blends (max 5 materials in a block); Grass_01 2.7%, BB_GoldenGrass_01 30.6%, BB_SageScrub_01 20.7%, BB_RedSoil_01 3.9%, ForestDeciduous_01_Base 2.8%, BB_OakFloor_01 5%, ForestPine_01_Base 0.9%, BB_RedwoodFloor_01 5.2%, BeachGrass_01 0.3%, BB_Sand_01 1%, BB_Rock_01 0.4%, BB_RiverBed_01 1%, BB_RedSoilBare_01 1.2%, SeaBed_01 24.3%; 187 of 6400 blocks had more than 5 materials (up to 9): 0.019% of the map went to a like material, 0.025% to its neighbours
```

Changing a value while testing: edit the file in the test addon
(`C:\Users\baile\BiomeBrain\addons\ground air test\Terrains\BiomeBrain\...` or
`...\Configs\Clutter\BiomeBrain\...`), save, reload the world. A value that
is accepted must then go into the repo file (`enfusion/addon/...`): every
build copies the repo's files over the addon's.

## 1. The scripts compile

The plugin has new lines in `BB_Features.c` (`ApplyEnvironment`,
`ManifestField`, `ApplyLocation`) and one in `BB_ImportBundlePlugin.c`.

- Pass: the build reaches its import steps, and the import's report has
  `environment: N item(s) added (..., sky probe)` and `location: sun and clock set to ...`.
  There is no `weather:` line (the profile leaves the weather set off).
- Fail: `Workbench is running but has no Biome Brain API`, or `BiomeBrain`
  errors in Workbench's `console.log`. Lines that have not been compiled:

| Line | Doubt |
|---|---|
| `void ApplyEnvironment(string environment = "")` | small: the plugin already has `string swapType = ""` parameters |
| `Vector(mid[0], Math.Max(GroundY(mid[0], mid[2]), 0.0) + 100, mid[2])` | small: the plugin already calls `Math.Min` with two floats |
| `string ManifestField(string bundleDir, string field)` | new method; copies the file reading of `ApplyLocation` |
| `SetAll(tw, {"WeatherStateMachine=" + machine})` | runs only when a profile sets `output.weather` |
| `PPChild(pp, layer, "HeightmapAO", ...)`, `PPChild(pp, layer, "PP_Noise", ...)` | no compile doubt (same call as the other children); what they do is E3 |

## 2. The materials load

- Pass: no pink, black or checker ground anywhere. In the Resource Browser,
  `Terrains/BiomeBrain` shows `BB_GoldenGrass_01`, `BB_cp_GoldenGrass_01`,
  `BB_OakFloor_01`, `BB_RedwoodFloor_01`, `BB_SageScrub_01`, `BB_Sand_01`,
  `BB_Rock_01`, `BB_RedSoilBare_01`; `Configs/Clutter/BiomeBrain` shows the
  `BB_c_*` files. Each opens without an error box.
- Fail: `console.log` lines with `BB_` and `not found`, `Can't`, `invalid`,
  `Wrong GUID` or `Unknown keyword`. Note the file and the line it names.
- Ground cover that never shows on one material while its ground texture is
  right: the material's `ClutterConfig` set or one file under it did not
  load. `BB_c_set_OakFloor_01` and `BB_c_set_SageScrub_01` have no
  `DistributionMap` line (19 of the game's 38 sets have none either).

## 3. The ground, material by material

Places are metres in the world, x east and z north from the south-west
corner (the camera: `./enfusion/tools/Invoke-Workbench.ps1 BB_Camera @{ X = ...; Y = ...; Z = ...; TX = ...; TY = ...; TZ = ... }`).
Look at each twice: standing on it, and from 300 to 500 m away at midday.

A doubt that covers every material: no stock terrain material has a `Color`
above 1, and several of these do (the textures are dark, the target is
pale). One measurement of `BB_RedSoil_01` in the editor (`Color 1.22 1.04 0.88`
gave a lit colour of about 143/107/75) says values above 1 are not cut off.
If they are, the pale materials come out darker than meant: see the second
tries.

### 3.1 Golden grass: `BB_GoldenGrass_01` (surface `dry_grass`)

Changed on 15 December 2026, not seen in the game yet: the grass materials
took the satellite photo's own colours (paler, less orange gold; a greyer
green), and the photo decides where each lies. New pass: no step in colour
between the grass at your feet and the same slope far off. If the green reads
as mint close by, lower the blue of `BB_cp_GreenGrass_01.emat` `Color`
(1.06 1.2 1.27) to about 1.0 first. The numbers in the table below are older.

Where: x 1287, z 2443 (232 m inside the biggest field), and any ranch slope.

- Near, pass: knee-high dry grass, straw to tan (about 175/150/115), with
  some taller dry thistle. It reads as a dry summer hillside, not a lawn and
  not a wheat field. Footsteps sound like dry grass.
- Far, pass: the slope keeps the same gold to the horizon. No line where the
  grass blades stop and the ground beyond turns green or dark.
- Fail signs: green blades (a lawn); blades near white or lemon yellow
  (colour too strong); a clear ring around the camera where the blades end
  and a different colour begins; grass standing in the road beds.

Second tries, one at a time:

| Seen | Change |
|---|---|
| blades too green, and the satellite map there is tan | `BB_cp_GoldenGrass_01.emat`: `Color 2.2 1.45 1.15` to `2.6 1.5 1.1` |
| blades too green, and the satellite map there is green | `BB_cp_GoldenGrass_01.emat`: `SatMapLerp 0.5` to `0.3` |
| blades too pale or yellow | `BB_cp_GoldenGrass_01.emat`: `Color` to `1.6 1.1 0.85` |
| colours above 1 are cut off (blades grey-green, no change when `Color` goes from 2.2 to 1.5) | blades `Color 1 0.66 0.52` and `SatMapLerp 0.7`; ground `Color 1 0.79 0.58`, `MiddleColor 1 0.8 0.6`, `SatMapBlend 0.6` |
| a ring where the blades end | ground `BB_GoldenGrass_01.emat`: move `Color` (near ground) and `MiddleColor` (far ground) toward the blade colour seen; then `SatMapBlend 0.35` to `0.5` |
| far slope darker than the near grass | `MiddleColor 2 1.6 1.2` to `2.6 2.1 1.6` |
| far slope patchy against the satellite colour | `SatMapBlend 0.35` to `0.6` |

### 3.2 Oak woodland floor: `BB_OakFloor_01` (surface `oak_floor`)

Where: x 2983, z 3075 (hill at 327 m), under the open oaks.

It is the golden grass with a different ground cover: fallen leaves, twigs,
small branches, a little dry thistle, and the same grass blades.

- Near, pass: dry grass with brown leaf litter between the tufts. Footsteps
  sound like fallen leaves.
- Far, pass: from across the valley the oak patches cannot be told from the
  grass around them by the ground (only by the trees). This was the
  objection to the first design (a brown forest floor painted in polygons on
  the gold).
- Fail signs: brown or grey shapes with sharp edges on the golden slope;
  no leaves at all; leaves so dense the grass is hidden.

Second tries: shapes visible from afar: `Color 1.6 1.2 0.85` to the golden
grass's `1.9 1.5 1.1`. Too few leaves: in
`BB_c_collection_oak_floor_01.conf` raise `Occurrence` of
`c_fallen_leaves_02` from 40 to 80. Too many: halve both leaf lines.

### 3.3 Redwood floor: `BB_RedwoodFloor_01` (surface `redwood_floor`)

Where: x 4773, z 4251 (the Little Sur canyon), under the redwoods.

- Near, pass: dark red-brown duff with needles, cones, twigs, ferns and some
  moss. Darker and redder than the pine floor beside it. No grass.
- Far, pass: where the canopy opens, the floor is a dark warm brown, not
  black and not green.
- Fail signs: black ground; grey ground (the stock conifer floor); ferns in a
  carpet with no duff showing; a green tint (the satellite colour: it must
  not blend in here, `SatMapBlend 0`).

Far colour now `MiddleColor 0.055 0.058 0.03` (15 December 2026: the red-brown one
read as bare soil between thin conifers). Second tries: too dark or black: to
`0.16 0.10 0.06` and `Color 0.8 0.66 0.55` to `1 0.8 0.65`. Too many ferns:
in `BB_c_set_RedwoodFloor_01.conf` remove one or two of the four
`c_collection_fern_mixed` lines.

### 3.4 Coastal sage scrub: `BB_SageScrub_01` (surface `sage_scrub`)

Where: x 3135, z 4125 (241 m inside the biggest patch), and the bluffs.

- Near, pass: dry pale ground with low grey-green shrubs (mugwort models,
  ankle to knee high), some yarrow and dry grass between. Open enough to see
  the soil. Footsteps: dry grass.
- Far, pass: a soft grey-green to olive slope, lighter than chaparral and
  duller than the golden grass.
- Fail signs: purple or pink (the heather texture showing its bloom); a lush
  green meadow; shrubs so dense the placed bushes of `scrub.csv` vanish in
  them; shrubs popping in a few metres ahead of the camera.

Second tries: too purple or too dark: `Color 1.1 1.02 0.86` to
`1.3 1.2 0.95`, then `SatMapBlend 0.5` to `0.7`. Too dense: in
`BB_c_sage_shrub_01.conf`, `_02`, `_03` halve `Density` (`_01` is 2). Shrubs
too small to read: `MaxScale 1.7` to `2.2`.

### 3.5 Sand: `BB_Sand_01` (surface `sand`)

Where: x 1163, z 4955 (the beach north of the river mouth), and the strand
below Point Sur.

- Pass: pale grey-buff sand (about 204/192/167 in sun; it was 217/195/154,
  too yellow), a darker band at the water (`BB_WetSand_01`, about 163/151/127,
  up to about 0.8 m over the sea, its upper edge uneven) that goes on under
  the shallows, nothing growing, sand footsteps. Same colour near and far.
- Fail signs: seaweed or grass on the beach (the old `SeaBed_01`); brown
  dirt colour; a white glare at noon; a visible repeat of the dirt texture's
  stones in rows.
- Also look at: flat bare ground behind the beach band and pond rims. The
  sand rule (no-biome land within 600 m of the sea, under 40 m, bare on the
  satellite) can paint bare rock shelves or a pond's rim as sand. Note any
  place where sand is plainly wrong.

Far colour (over 150 m): the game multiplies `Color` with `MiddleColor`. On
15 December 2026 a new texture took `Color` from 1.1 to 0.25 and left
`MiddleColor 0.3 0.272 0.19`: pale sand underfoot, dark brown beach from the
bridge. `MiddleColor 1.15 1.1 0.72` was bright but yellow; now `1.2 1.25 1.28`.
When `Color` changes, look at the beach from the air too.

### 3.6 Rock: `BB_Rock_01` (surface `rock`; set by `big-sur` and `point-sur-20k`)

Where: x 563, z 1479 (sea cliff), and the Point Sur rock.

- Pass: buff to tan rock faces (Santa Lucia sandstone and granite weather
  warm, not grey), with loose stones and scree bits on them.
- Fail signs: orange or yellow rock; grey as before (the tint did nothing);
  stones standing out from vertical faces like pegs, or floating. The stock
  `Rock_01` has no ground cover: the debris set is the new part. If it looks
  wrong on cliffs, remove the `ClutterConfig` line from `BB_Rock_01.emat`.

Second tries: too orange: `Color 1.7 1.45 1.1` to `1.5 1.38 1.15`. No
change from grey: the colour is cut off at 1; use `1 0.85 0.65`.

### 3.7 Road and trail beds: `BB_RedSoilBare_01` (surface `road_bed`)

Where: x 2505, z 1267, and any trail through chaparral.

- Pass: the red soil of the chaparral with no shrubs or grass on it, under
  and beside every road and trail.
- Fail: shrubs or grass through a road; a road bed missing for a stretch
  where five other materials meet (see part 4).

### 3.8 Unchanged, for comparison

Green `grass` (pasture; x 3295, z 223), `chaparral` (x 4091, z 2879),
deciduous `forest_floor` (x 5051, z 3355), `pine_floor` (x 2437, z 533),
`dune` (x 1195, z 4743), `riverbed` (x 1283, z 4831). They should look as in
the last accepted world. The green pasture beside golden grass is meant
(`pasture` is the one grass biome left green); say if it looks wrong in a
summer scene.

## 4. Where more than five materials meet

A terrain block (64 m here) holds five materials. In this window 187 of 6400
blocks want more (up to 9). The writer keeps the road and river beds and the
strongest others; a dropped material's ground goes to a like one in the
block (an oak floor to another grass or forest floor), else to whatever is
there.

- Pass: no square-edged patch 64 m wide where a material stops dead; road
  and river beds unbroken.
- Fail: a straight edge on a 64 m grid. Note the place; it tells which
  materials to merge.

## 5. Air: experiments

The profile sets `environment: ca-coast`. Each experiment is one thing that
could not be confirmed from files.

### Seen in the game, 14 December 2026

A 3 km Point Sur world (`point-sur-20k` window 598224,4017200,601296,4020272,
2 m cells; addon `atmo test`, world `atmotest`), date 24 July, 1280 x 720, a
bench mod forcing each state and hour (`ForceWeatherTo`, transition 0) and
shooting from the beach, Highway 1 (toward the rock and toward the hills), the
pasture terrace, the 370 m hilltop and the rock out to sea. Weather and ocean
files changed by `Update-Atmosphere.ps1` only, no rebuild.

- **E5 loads**: yes. All five states force; no line in the game's console or
  error log names a weather, ocean or `BB_` file, and no "not child of master
  cycle". `Update-Atmosphere.ps1` took the world from the old air and waves
  (`-Weather stock -NoOcean` plus the road-fixes ocean files) to the new and
  back many times; each relaunch showed the change.
- **The clock keeps summer time**: at 18:30 on 24 July the sun stood about 21
  degrees up (standard time would give 8.5). Dawn about 06:10, golden hour
  19:30-20:15, sunset about 20:20.
- **Clear**: the first files made all clear land a washed-out cyan at every
  hour. Bisected in one launch by putting candidate skies into three states:
  the cause was the `SunLightingParams` list (`WARM_EVENING_LIGHT`, now off);
  the sea haze (`COAST_HAZE`) was turned off before that and not shot again
  alone, so it is not shown to be a cause. The sky was still milky (top of the
  frame 185, 212, 233 against the stock 102, 163, 213): fixed on 15 December,
  see below. Then: 17:00 warm; 19:45 gold
  on the hilltop and the terrace, the sun on the sea from the beach; 20:18 a
  pink glow over the sea; 20:30 blue dusk.
- **MarineLayer**: the first deck (500-800 m, coverage following the sun) came
  out inverted: blue sky with wisps at 07:00 and 19:30, a white sheet at noon.
  Now a closed deck (500-1400 m, coverage 2 as stock overcast): a flat grey
  ceiling at 06:15, 09:00, 10:00 and noon, the grass muted gold. At
  06:45-07:30 the game draws it a dull blue-grey with thin streaks; stock
  `Overcast` shot at the same views and hours looks the same, so that is the
  engine's low sun, not this deck. From the
  hilltop the deck is above you (over-exposed at noon, ground mean 175 against
  124 for stock overcast: see 15 December): the real look, a white sea of cloud below,
  is not possible (500 m is the lowest base).
- **Fog (E7)**: `GetFogAmount` and `GetFogHeightDensity` read 0 in every
  forced state, stock `Rainy` included. Forced amounts of 0.3, 0.6 and 0.9 at
  height densities 0.02-0.5 changed only the far headland's haze from the
  hilltop. No setting gives a fog bank.
- **Cloudy, Overcast, Rainy**: the stock skies with our winds; cumulus on blue,
  a grey ceiling, driven rain with a wet road and bent trees. The beach goes
  pale grey-white in the rain.
- **Wind**: see "Wind" under E6; fixed in the config and read back in the
  game: 138.7 in `Clear`, 136.2 in `MarineLayer`, 357.1 in `Rainy`.
- **Wetness carries over**: a view forced to Overcast or MarineLayer right
  after Rainy still shows a wet road.
- **E8, one fast game day** (240 s a day, from the world's 09:36 start, state
  every half hour): `MarineLayer` 09:36-12:30, `Clear` 13:00 to the end at
  09:50 the next morning. Clear lasts 6-7 h and then blends 13-15 h toward
  the marine layer; the state name stays `Clear` until the blend ends, so the
  return of the fog was not seen. Two days or more are still to run.
- **Cost** (fps, Highway 1 toward the rock, noon, one launch): Clear 228.0,
  MarineLayer 180.1 (-21%), Cloudy 169.3 (-26%), Overcast 181.1 (-21%), Rainy
  155.5 (-32%). The clouds cost the most, as expected.
- Not done: E1-E4, E9, E10, a dedicated server with a late joiner, the 20 km
  map's ridges against the deck.

### Seen in the game, 15 December 2026

Four launches of the same world (bench runs `k1` to `k4`), several
candidate skies put into unused states so one launch compared them.

- **Clear** without a fog pattern of its own: top of the frame 102, 163, 213 at
  noon, equal to stock. The milky sky came from the fog amount of 0.03-0.08.
- **Marine layer at 07:00**: blue because the shaded side of the stock cloud is
  blue (item 56). Near-neutral grey there makes a grey lid at every hour.
- **Mie haze** (`MieScale` 0.25 and 0.7): hardly fades anything, not used.
- **Mist**: the fog entity's `DistanceDensity` (item 64) does work when the list
  is not 0 at fog amount 0. 0.25 and 0.4: nothing to see. 0.6: rock at 1.3 km a
  ghost. 0.6 rising to 1 with the amount: the rock gone. 2 with no height
  pattern: a white-out on the beach, the rock standing out of a low bank.
- **Exposure**: a grey noon needs the exposure held down, or a shaft of sun
  through the deck burns the ground out (ground mean 191-208). A higher
  `TargetEVLimitBright` (-4.25 at 80 degrees) and `TargetEV` -0.5 do that:
  88-95 on the road and the pasture at 12:00 and 14:00, stock overcast 136-138,
  no burnt pixel. Wrong ways: a weaker sun (223) and `TargetBrightness` -0.5
  (236), both open the exposure more.
- **20 km world** (`point sur 20k c`, after `Update-Atmosphere.ps1 -ShoreMap`,
  73 s in all, Workbench peak 6.0 GB): swell to 133.5 degrees, forward share
  1.00; breakers run onto both Point Sur beaches, foam lines parallel to the
  sand. At 07:30 the 970 m ridge stands inside the cloud, not above it.
- **One game day** (240 s, a shot every half hour): cloud 09:36-13:30, thinning,
  clear 15:00, sun glow 17:30, high cloud and gold 19:00-20:00, pink 20:30,
  marine layer 02:00, mist thinning 07:30, cloud 08:30. No bad blend.

### E1. Fog colour

`Fog_Haze` should show `Color 0.47 0.50 0.55` and `ColorBack 0.29 0.42 0.54`
(stock: 0.5 grey and 0.4 grey). Densities are the stock ones.

- Pass: at midday, far ridges fade to a pale blue-white; looking away from
  the sun the far haze is a clear soft blue, toward the sun brighter and
  whiter. Up close nothing is tinted.
- Fail: no difference from the grey of the old test world (the weather
  drives the fog colour and the entity's own is ignored: then this preset
  does nothing and should be dropped); a blue cast on ground 200 m away; a
  haze that glows blue at dusk or at night.
- Second try: halfway to grey, `Color 0.48 0.50 0.53`, `ColorBack 0.35 0.41 0.47`.

### E2. Sky probe

Entity `EnvProbe` (prefab `EnvProbe_Eden.et`) should stand 100 m over the map
centre (x 2560, z 2560).

- Pass: shade under trees and on north slopes is lit by the sky (blue-grey,
  not black); water and wet rock reflect the sky. The same everywhere on the
  map.
- Fail: lighting changes at about 250 m from the map centre (the prefab's
  far plane is 250: the probe may be local, not world-wide); a bright or
  dark dome at the centre. Then delete the entity and say so: the line
  `AddPrefabOnce("EnvironmentProbe", ...)` goes.
- Also try its height. It is put 100 m over the ground at the centre. On the
  20 km map that is only about 2 m over the highest ground within 250 m (the
  centre is on a steep slope), and Everon's own probe sits at 22 m. If hills
  show in reflections on flat water, raise it; if nothing changes with
  height, leave it.

### E3. New post-process children: `HeightmapAO`, `PP_Noise`

- Pass: valleys and canyon floors a little darker than before, no pattern;
  a fine grain at night only.
- Fail: dark bands, squares or stripes on the terrain; grain by day; an error
  about a missing heightmap texture. Delete the child named in the failure
  under `PP_SSR`.

### E4. Exposure

Light now has Everon's values (`TargetEV 1.75`, limits `0.5` and `-0.5`,
`SunAngularSize 0.5`); before: `1.7`, `1`, `0`.

- Pass: stepping from redwood shade to the open slope, the picture adapts
  without going white; the beach at noon is bright but holds detail.
- Fail: sand or golden grass burned to white at noon (then first lower the
  materials' `Color`, part 3); brightness pumping while turning the camera.

### E5. The weather set loads

**How to put it on a built world.** With Workbench and the game closed:

```powershell
enfusion/tools/Update-Atmosphere.ps1 -AddonDir <addon> -World <world> -Weather ca-coast-summer
```

It copies the weather and ocean files, sets `WeatherStateMachine` on the
world's time-and-weather manager and backs up what it replaces (seconds, no
rebuild). `-WhatIf` shows what it would do, `-Weather ca-coast-winter` swaps
the season, `-Weather stock` goes back to the game's weather, `-NoOcean`
leaves the sea alone. If it warns that the resource database does not know
the files (an addon older than 13 December 2026), do what it prints once.

**How to change a number.** Edit "The numbers to tune" in
`enfusion/tools/make_weather.py`, run it, run `Update-Atmosphere.ps1` again,
start the game again. The configs are written from that file: an edit in the
configs themselves is lost (and a test fails).

- Pass: the world loads with no error naming `WeatherStateMachine`,
  `BB_WeatherStates`, `MarineLayer` or `Weather cycle is not child of master
  cycle`. The day opens grey with fog. In Game Master the weather list shows
  Clear, Cloudy, Overcast, Rainy and a fifth, `Marine layer`, with the overcast
  icon; choosing each gives that weather.
- Fail: an error on load; the fifth state missing or without a name; Game
  Master choosing one state and getting another.
- "Not child of master cycle" names the sky written inside the machine's Clear
  and Rainy states. The marine layer's own file is built as the stock ones are.
  Second try: in `clear_body` and `rainy_body` pass an empty list of lists to
  `sky_lines` (wind, rain and fog stay, the stock sky comes back).
- Under a Conflict or Game Master game mode too: a game mode sets its own start
  hour (08:00 by default, or random) and can force a start weather from the
  list, held for the whole game when weather changes are off. Note what each
  setting does; a crash, or a state that never ends with weather changes on, is
  a fail.
- Then `ca-coast-shoulder` and `ca-coast-winter` (load only).
- If it fails for good: drop the commit that sets `weather: ca-coast-summer` in
  `point-sur-20k.yaml` and `big-sur.yaml`, and run `-Weather stock` on the
  world.

### E6. How each state looks

Force a state and an hour from a script on the server or in single player:

```c
TimeAndWeatherManagerEntity tw = ChimeraWorld.CastFrom(world).GetTimeAndWeatherManager();
tw.SetDate(2025, 7, 24, true);              // the sun of the season
tw.SetIsDayAutoAdvanced(false);
tw.SetTimeOfTheDay(7.0, true);              // the clock keeps summer time: July sunset about 20:20
tw.ForceWeatherTo(true, "MarineLayer");     // true: held until the next call
```

States: `Clear`, `Cloudy`, `Overcast`, `Rainy`, `MarineLayer`. On trial:
`SetFogAmountOverride(true, 0.35)`, `SetFogHeightDensityOverride(true, 0.5)`;
read back with `GetFogAmount()`, `GetWindSpeed()`, `GetWindDirection()`. Set the
camera's far plane and the view distance to 5,000 m or more, or the haze and
the hills are cut off.

Views: Highway 1 at Point Sur toward the rock and the horizon (5 km window:
x 1850, z 2099, yaw 250; 20 km map: x 10554, z 9267), the same place toward the
hills (yaw 70), the 330 m ridge behind it (x 2846, z 2574, yaw 255), and on the
20 km map a 970 m summit toward the sea (x 16816, z 10382, yaw 265). **The 5 km
window ends at 382 m: the cloud deck never touches its land. Judge the deck
against the ridges on the 20 km map only.**

| state, hour | pass | fail | second try (`make_weather.py`) |
|---|---|---|---|
| MarineLayer 07:00, road | a flat grey ceiling, no sun disc, the rock soft, the horizon gone; 500 m to 2 km of sight | white-out under 200 m; a blue sky | `MARINE_MIST` 0.5 or 0.7; a blue sky: item 56 nearer grey |
| MarineLayer 07:00, hills from the road | the hill tops fade into the grey | cloud pieces standing in the valley; a hard flat cut | base 600 |
| MarineLayer 07:00, 970 m summit | grey cloud round the ridge, the near trees clear (seen 15 December; a white floor below is not possible, the deck reaches 1400 m) | white-out at arm's length | `MARINE_DECK` top |
| MarineLayer 12:00 (forced: the summer machine never has it at noon) | a grey ceiling, the ground no brighter than in full sun | blue sky; pale burnt-out grass | `MARINE_CAMERA`: `TargetEVLimitBright` higher |
| Clear 12:00, road | deep blue sky as stock, near ridges sharp, far ones blue-white one behind the other | milky sky everywhere; grey hills 1 km away | `haze` None, `COAST_HAZE` False |
| Clear 18:15 | gold on the west slopes, a warm low sky to the west, thin streaks of high cloud | orange everything; a painted ring or seam in the sky; no streaks | `CLEAR_LIGHT_COAST` nearer 1; `cirrus` opacity 0 |
| Overcast 12:00 (winter) | a high grey sky, wind from the south, clear sight to the far hills | the same picture as the marine layer | |
| Rainy 12:00 (winter) | heavy rain driven from the left when you look west (from the south), trees and grass worked hard, cloud on the hills | drizzle; no wind | wind (12, 18) |
| Clear 15:45 (winter, 20 December) | hard clear air, long shadows, no haze | the summer haze | |

**Wind.** Measured 14 December 2026: `GetWindDirection()` is the config value
x 360, and the shore breakers (which grow with an onshore wind) came up on the
west-facing beach at 140 and on the south-facing one at 315, so it is the
compass heading blown toward. The first files counted east 0, north 0.25 and
gave 309-322 in `Clear` (wind from the south-east). Now the config counts
north 0, east 0.25: in `Clear` `GetWindDirection()` must give 126 to 144, in
`Rainy` 340 to 359.

**Cost.** Compare frame times of one view in `Clear`, `MarineLayer` and
`Rainy`. The volumetric clouds should cost most (`Clear` has none to draw), then rain. Haze, light colour and fog
should cost nothing you can measure. A deck that costs over 15% of the frame: `MARINE_DECK`
(500, 700). On the low video setting the clouds may be missing: then the marine
layer is fog under a blue sky; note what it looks like.

### E7. Does the fog get a top?

The real layer is 250 to 450 m deep with the ridges in the sun. The fog here is
one value for the whole map; it can only thin out with height. The weather's
"fog height" is a **height density** from 0 to 1, not metres (Workbench's own
label), and the test of 8 December saw no change from it. The fog entity also
has `HeightDensity`, `HeightOffset` and `FogHeightStart` ("zero level of
fog").

In state `MarineLayer` at 09:00, road (toward the hills) and ridge, one change
at a time:

1. amount 0.15, 0.35, 0.6 at height density 1: how far you see;
2. height density 1, 0.5, 0.1, 0 at amount 0.35: does the ridge view clear
   while the road stays grey?
3. the entity, world closed: `Update-Atmosphere.ps1 ... -Fog
   "HeightDensity=0.3"`, then `3`; then `"FogHeightStart=100"` and `-100`; then
   `"HeightOffset=100"` and `-100`. Put back with
   `-Fog "HeightDensity=0.94,FogHeightStart=,HeightOffset=0"`.

- Pass: some setting leaves 1 km of sight or less on the road and a clear view
  from 330 m. Write the numbers down; they go into `ApplyEnvironment`
  (`BB_Features.c`) for new worlds.
- No setting does: the deck of E6 carries the look alone. Set `MARINE_FOG`
  to (0.15, 0.3) so the ridges are not in fog.

Not possible with the game's weather, do not look for it: a fog bank that lies
offshore while the land is clear (no fog that differs from place to place), and
a cloud base under 500 m (the editor takes none; what the game does with one
is not known).

### E8. A day of summer weather, and a player who joins late

With the summer set on, run two game days at a fast clock
(`SetDayDuration(240)`: four minutes a day) and write down state, hour and fog
every half hour.

- Expected from the numbers (the set has no clock; one fog night and one
  clear afternoon add up to 24 h): marine layer at the 09:36 start, opening
  from about 11:00, gone by about 13:00, clear to the evening, thickening
  through the night to its thickest near dawn. About one day in eight is
  cloudy with no fog. No rain.
- Fail: the weather never changes; the 13 to 15 hour build-up is cut short
  or jumps; fog by day and clear by night after a few days (the rhythm
  slipped). A scenario that starts at another hour starts in fog all the
  same and clears about three hours later.
- On a server with two clients, one joining an hour in: both should see the
  same weather. If not, say so; nothing in these files can fix that.

### E9. Sound

Ambient sound is now Everon's set (before: Arland's, which is the same
without the distant sounds and the crop-field bed).

- Pass: birds and wind inland, insects in grass, the forest bed under trees.
- Note: whether surf is heard on the beach (the game has no coast set), and
  anything out of place (farm sounds, church bells) on the open slopes.

### E10. Wet shore and lens flares

World settings now have the stock shore wetness (`0.5 / 3 / 0.25 / 5 / 8`)
and `LensFlares.conf`.

- Pass: a darker wet band on sand and rock just above the water line; a
  flare when looking near the sun.
- Fail: the whole beach dark and wet; a wet line far up the cliffs.

## 6. What to send back

For each numbered item: pass or fail, the value that was accepted if it was
changed, and a screenshot for 3.1 (near and far), 3.2 (far), 3.4, 3.5, E1 and
E6. Delete the test addon when done.
