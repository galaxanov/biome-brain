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

Second tries: too dark or black: `MiddleColor 0.115 0.07 0.042` to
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

- Pass: pale warm sand (about 200/185/160 in sun), darker where wet near the
  water, nothing growing, sand footsteps. Same colour near and far.
- Fail signs: seaweed or grass on the beach (the old `SeaBed_01`); brown
  dirt colour; a white glare at noon; a visible repeat of the dirt texture's
  stones in rows.
- Also look at: flat bare ground behind the beach band and pond rims. The
  sand rule (no-biome land within 600 m of the sea, under 40 m, bare on the
  satellite) can paint bare rock shelves or a pond's rim as sand. Note any
  place where sand is plainly wrong.

Second tries: too dark or brown: `Color 2.3 2.2 2` to `2.8 2.6 2.3` and
`MiddleColor 0.59 0.51 0.4` to `0.75 0.66 0.52`. Glare: `Color 1.8 1.7 1.5`.
Stones in rows: `ScaleUV 8` to `5`.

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

### E5. The weather set loads (opt-in, off in every profile)

Turn it on for the test only: select `TimeAndWeatherManager` in the world,
set its weather state machine (property `WeatherStateMachine`) to
`Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Summer.conf`, save,
reload. (From a profile: `output.weather: ca-coast-summer`, export, build.)

- Pass: the world reloads with no error naming `WeatherStateMachine`,
  `BB_WeatherStates` or `MarineLayer`. In play mode the day opens overcast
  with fog. In Game Master the weather list shows Clear, Cloudy, Overcast,
  Rainy and a fifth, `Marine layer`, with the overcast icon; choosing each
  gives that weather.
- Fail: an error on load; the fifth state missing or without a name; Game
  Master choosing one state and getting another.
- Run it under a Conflict or Game Master game mode too, not only in the bare
  world. A game mode sets its own start hour (08:00 by default, or random)
  and can force a random start weather from the list, held for the whole
  game when weather changes are off: that can be Rainy in summer or the
  marine layer all day. Note what each setting does; a crash, or a state
  that never ends with weather changes on, is a fail.
- Then the same with `..._Shoulder.conf` and `..._Winter.conf` (load only).
- If it passes: uncomment `weather: ca-coast-summer` in `big-sur.yaml` and
  `point-sur-20k.yaml`.

### E6. How the marine layer looks

State `MarineLayer` is the stock overcast sky with `FogMinAmount 0.3`,
`FogMaxAmount 0.6`, `FogMinHeight 1`, `FogMaxHeight 1`, wind 1 to 4 m/s
(`BB_Variant_MarineLayer.conf`). The fog numbers are the stock Rainy
state's. This is the weakest part of the air: the real marine layer is a
fog bank below sunlit ridges, and nothing found in the files gives the fog a
top. The test of 8 December saw no effect from the height values, and the
stock cloud deck sits at 850 to 2200 m on a map that rises to 1,347 m. So
expect fog over the whole map with the ridges inside the cloud: rain weather
without the rain.

- Pass (what would let the weather set be switched on): at sea level you see
  200 to 500 m; the hills above about 300 m stand clear, in sun or under a
  flat grey deck; the sea is calm.
- Acceptable for a first version, the owner's call: even fog over the whole
  map on about a third of summer hours, mostly at night and in the morning.
- Fail: white-out to a few metres; no fog at all.
- Second tries: too thick: amounts `0.15` and `0.35`. Too thin: `0.5` and
  `0.8`. For a top to the fog: `FogMinHeight` and `FogMaxHeight` to `0.5`,
  then `0.1`, then `300`; note whether the number does anything and in what
  unit. If nothing gives the fog a top, the next thing to try is the fog
  entity's own `HeightDensity` and `HeightOffset` while the state is on.

### E7. A lower cloud deck

`BB_MarineLayer_items.conf` is the stock overcast items with one value
changed (item 44: 850 and 2200 to 500 and 800), on the guess that item 44 is
the cloud layer's height. Nothing points at it. To try: in
`BB_Variant_MarineLayer.conf` replace
`{8A724B9CBF5DCE1E}Terrains/Common/WeatherPresets/StateMachine/Items/Variant_Overcast_Stratus_items.conf`
with `{6B7E21C4D5A90312}Terrains/BiomeBrain/WeatherPresets/BB_MarineLayer_items.conf`.

- Pass: the grey deck sits lower, the ridge tops touch or break it.
- Fail or no change: put the stock line back; the file can be deleted.

### E8. A day of summer weather, and a player who joins late

With the summer set on, run two game days at a fast clock.

- Expected from the numbers (the set has no clock; one fog night and one
  clear afternoon add up to 24 h): fog at the 09:36 start, thinning from
  about 11:00, gone by about 13:00, clear to the evening, fog building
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
