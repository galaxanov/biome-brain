Design: one server-only script entity in the map's world (BB_WeatherDirectorEntity, shipped in the addon under Scripts/Game) reads a 12-month climate table, picks one pattern per in-game day, and drives the stock TimeAndWeatherManager through its authority-only setters. It adds one entity, no client code and no per-frame work. I recommend a world entity over a game-mode component so every scenario on the map gets the weather without its author adding anything; it uses the same CreateEntity + SetAll pattern BB_Features.c already uses for the fog entity.

**What I verified (read locally, nothing run in Workbench)**
- The API names in the engine and game script extracts: SetFogAmountOverride, SetFogHeightDensityOverride, SetRainIntensityOverride, SetWindSpeedOverride, SetWindDirectionOverride, SetCurrentWetness, SetDate, SetDayDuration, GetSunriseHour, GetSunsetHour, GetMonth, GetDayInYear, GetTimeOfTheDay, IsWeatherLooping, and the transition manager's CreateStateTransition / EnqueueStateTransition / RequestStateTransition.
- In the local API docs: RandomGenerator.SetSeed / RandFloat01, System.GetUnixTime / GetYearMonthDay, ScriptCallQueue.CallLater, ScrServerCommand, WorldEditorAPI.CreateComponent.
- ForceWeatherTo always switches instantly (its body calls RequestStateTransitionImmediately), so the director must not use it for smooth changes.
- Build-EnfusionMap.ps1 (lines 120-123) copies only Scripts/WorkbenchGame, so runtime scripts need a new copy line.
- BB_Features.c: the fog values are hard-coded at line 255, and ApplyLocation (340-379) sets only Latitude, Longitude and UTC TimeZone.

**The main limit**
Engine fog is map-wide and horizontally uniform, so the bank cannot retreat offshore; it can only thin and return on a daily rhythm. Whether the fog can have a top at 300-500 m with ridges in sun above it is not confirmed. Step 2 settles that before anything is built on it.

**Day patterns**
Five patterns: CLEAR, MARINE_BURNOFF, MARINE_ALLDAY, RAIN, STORM. The pick is a pure function of (seed, year, day of year), so nothing needs saving across restarts.

| Month | p_rain | p_storm | p_fog | all-day share of fog days | fog top (m) | wind (m/s) | wind from (deg) |
|---|---|---|---|---|---|---|---|
| Jan | .35 | .11 | .11 | .05 | 400 | 5.7 | 300 |
| Feb | .40 | .11 | .14 | .05 | 400 | 5.9 | 300 |
| Mar | .33 | .07 | .14 | .05 | 700 | 6.4 | 310 |
| Apr | .21 | .03 | .23 | .05 | 700 | 6.5 | 315 |
| May | .12 | .01 | .29 | .10 | 550 | 6.4 | 320 |
| Jun | .03 | 0 | .46 | .15 | 550 | 6.6 | 320 |
| Jul | .01 | 0 | .54 | .15 | 350 | 5.5 | 320 |
| Aug | .01 | 0 | .51 | .15 | 350 | 5.2 | 320 |
| Sep | .02 | 0 | .49 | .10 | 250 | 4.6 | 315 |
| Oct | .10 | .02 | .39 | .05 | 250 | 5.0 | 315 |
| Nov | .23 | .04 | .17 | .05 | 350 | 5.5 | 300 |
| Dec | .34 | .09 | .12 | .05 | 350 | 5.7 | 300 |

- **Confidence:** p_rain and p_storm come from the Big Sur Station 1991-2020 normals (high); wind speed is the offshore buoy mean (high, but land wind is lower). p_fog comes from an unofficial 2003 guide (low). All-day share, fog top and wind direction are estimates.
- **Rain blocks:** rain arrives as fronts of 1-3 days. A front start is drawn per day and a day is wet if a front started 0-2 days earlier and is still running; a wet day is a STORM with probability p_storm / p_rain. The day after a front is forced CLEAR with stronger NW wind.
- **Fog days:** dry days are fog days with probability p_fog / (1 - p_rain), split by the all-day share.

**Hour curves**
Curves are keyed to game time and anchored to GetSunriseHour / GetSunsetHour, so they hold at any time acceleration and under DST. The evening uses tomorrow's pattern, so tonight's fog is tomorrow morning's fog.
- MARINE_BURNOFF: fog at peak P from about 03:00 to sunrise + 2 h, a smooth fall to about 0.05 at burn-off hour B (drawn 10-13 per day), near zero until return hour R (17-20), then a rise to P by 03:00 if tomorrow is a fog day. Sky is grey until B, then Clear. Wind is 1-3 m/s in fog and NW at the monthly mean, about 1.3x, in the afternoon.
- MARINE_ALLDAY: the same, but with a dip to 0.6 P from 12:00 to 16:00 and no clearing.
- RAIN: Rainy state, wind from 160-200 degrees at 7-10 m/s, fog 0.2-0.35.
- STORM: Rainy state, rain override in bursts of 0.8-1.0, wind from 160-190 degrees at 12-17 m/s.
- CLEAR: no fog, NW wind.

Every output passes a slew limiter (a maximum change per game-minute), so restarts, day rollovers and admin releases never pop.

**Replication**
The director exists only on the authority and clients run nothing.
- Time, date and wind setters are documented as broadcast (high).
- Weather-state changes are sent by the engine plus a reliable script RPC (high).
- Fog overrides are medium: the Workbench exe has RPC_SetFogAmountOverrideBC / RPC_SetFogHeightDensityOverrideBC, the persistence serializer saves them, and Bohemia's own SCR_TimeAndWeatherHandlerComponent sets them server-side only.
- Rain override is unconfirmed, so plain rain comes from the Rainy state and only storm bursts use the override.

**Admin overrides**
- The director stands down and releases its overrides while IsWeatherLooping() is true (a Game Master lock, or a scenario with random weather changes off).
- It also stands down per channel when it finds a value it did not write, such as a scenario fog override or another weather mod.
- It has an m_bEnabled attribute and a #bbweather chat/RCON command.

**Existing 20 km bundle**
The table is written as a separate climate.json, so a `biome-brain climate` command adds it to out/point-sur-20k in seconds without re-running the multi-hour bundle.

1. [small/high] 1. Burn-off prototype on a small world (the visible win)
   Write a minimal BB_WeatherDirectorEntity (a GenericEntity subclass with EntityEditorProps, about 80 lines). In EOnInit it returns unless Replication.IsServer() and the game is in play mode, then starts GetGame().GetCallqueue().CallLater(Tick, 10000, true). Tick gets the manager with ChimeraWorld.GetTimeAndWeatherManager(), reads GetTimeOfTheDay and GetSunriseHour, and writes SetFogAmountOverride(true, f) and SetFogHeightDensityOverride(true, h) from one hard-coded July MARINE_BURNOFF curve (peak until sunrise + 2 h, gone by 11:30, back from 18:00). A debug attribute m_fDebugDaySeconds calls SetDayDuration(600) so a whole day plays in 10 real minutes. Copy the file by hand into the existing small pointsur addon's Scripts/Game/BiomeBrain, place the entity in World Editor and press play. Result: fog that sits on the coast at dawn and burns off, on a map that today has no fog outside rain. Log each write with Print so the amount-to-visibility relation can be noted.
   WHERE: New: enfusion/scripts/Game/BiomeBrain/BB_WeatherDirectorEntity.c. Test world: the existing small pointsur addon under Documents/My Games/ArmaReforgerWorkbench/addons/biome brain auto 2.
   UNVERIFIED: That a script entity class in Scripts/Game can be placed in a terrain world and ticks in Workbench play mode (standard practice, not tested here). What fog amount 0..1 looks like on this map: the only reference values are stock Rainy's 0.3-0.6 and Congos' 'thick fog about 300 m sight'.
2. [small/high] 2. Fog-top and cloud-deck spike (decides how the marine layer is drawn)
   On the same small world, while standing on a ridge and on the shore:
- Sweep SetFogHeightDensityOverride from 0 to 1 at fixed fog amount, and record at which altitude the fog visibly ends.
- Sweep the static fog entity's HeightDensity, HeightOffset and FogHeightStart, and record the same.
- Set the clouds material band to 500-750 m with high coverage. Check the view from above, from inside and from the coast, and whether a text-edited base below 500 m is clamped.
- Check on low video settings whether clouds or fog disappear.

Outputs: a calibration table (fog_top_m to heightDensity value, fog amount to visibility in metres) stored in climate.py, and a decision between (A) height fog alone gives a usable top, (B) height fog below plus a cloud deck at 500-750 m, or (C) neither.

Fallback for C: the marine layer is plain uniform fog whose amount follows the day curve, with a Cloudy/Overcast sky until burn-off. It is still a burn-off cycle but without the sea-of-fog view.
   WHERE: Workbench only (Weather Editor, fog entity, Clouds_Volumetric.emat copy). Record results in docs/PC_ENFUSION_HANDOFF.md.
   UNVERIFIED: The units and formula of the fog height density scalar and of HeightOffset / FogHeightStart. Whether the renderer clamps a cloud base under 500 m (that is the editor's lower limit). What the camera sees inside the cloud layer. Whether low graphics settings remove clouds. None of these could be confirmed from files.
3. [small/high] 3. Replication, late-join and restart test with the prototype
   Before building the full model, run the step 1 world with one extra client and check:
- a connected client sees the same fog amount as the host through the ramp;
- a client joining mid-morning gets the current fog, not zero;
- wind and rain overrides arrive;
- the ramp looks smooth at a 10 s tick, or stepped (a mod page claims the engine clamps each weather step to 20 game-minutes).

Use Workbench's peer tool or a local ArmaReforgerServer with the test addon; no full server or 20 km map is needed.

Fallback if fog overrides do not reach clients or late joiners: move fog out of overrides and into weather states. The custom state machine from step 8 carries the fog in a MarineLayer state's FogPattern, and the director only queues states (MarineLayer to Clear with a 1.5-2 h transition for the burn-off).
   WHERE: No repo change. Note the outcome in docs/PC_ENFUSION_HANDOFF.md.
   UNVERIFIED: Fog override broadcast is inferred from RPC names in the Workbench exe, the persistence serializer and Bohemia's server-only handler, not from a doc line. Rain override replication is undocumented. The peer tool is from my memory of Workbench, not checked in this session.
4. [medium/high] 4. Climate table, generator and simulator in Python
   Add climate.py:
- a preset 'big-sur-coast' holding the monthly rows from the summary, each field with source and confidence;
- build_climate(profile, location), which merges profile overrides and solves the per-day front-start probability numerically so the simulated wet-day share matches p_rain despite overlapping fronts;
- a pure-Python port of the day-pattern pick and the hour curves.

Write climate.json into the bundle as flat keys whose values are strings of 12 space-separated numbers (p_rain, p_storm, p_fog, allday_share, fog_top_m, wind_ms, wind_dir), plus scalars (seed, calendar mode, burn-off and return hour ranges, storm wind, the fog-entity values and the step 2 calibration pairs). The flat shape matters because BB_Features.c parses JSON with simple IndexOf helpers (NumberField at line 1405) and cannot read nested arrays.

Profile block: `climate: {preset: big-sur-coast, calendar: world|real|fixed, month: 7, seed: 1989}` plus optional per-field overrides. A profile without a climate block writes no file and the map keeps stock weather.

CLI:
- `biome-brain climate <profile> --out out` writes only climate.json (seconds, so the existing out/point-sur-20k bundle gets it without a re-run);
- `biome-brain weather-sim <profile> --month 7 --days 1000` prints pattern shares and an hour-by-hour strip for one day.

Tests: simulated shares match the table within tolerance for every month; no rain pattern in Jun-Sep beyond the table; fog curves are continuous across midnight; the JSON stays flat.
   WHERE: New: src/biome_brain/climate.py and tests/test_climate.py. Change: src/biome_brain/cli.py (two subcommands), src/biome_brain/pipeline.py near line 394 and src/biome_brain/bundle_full.py near line 231 (write climate.json beside manifest.json), src/biome_brain/manifest.py (list climate.json as a layer row), profiles/big-sur.yaml (climate block), and the profile loader if it rejects unknown keys (not checked).
   UNVERIFIED: p_fog comes from a low-confidence 2003 guide; fog top, all-day share, burn-off hours and monthly wind direction are estimates. Hourly Monterey airport ceilings would firm them up but need a download the user has not approved.
5. [medium/high] 5. Full day-pattern model in the director
   Split the script in two.

BB_WeatherModel.c has pure functions with no engine calls:
- PickPattern(table, seed, year, dayOfYear): RandomGenerator.SetSeed on a mix of seed and day index, a 3-day look-back for front blocks, and the forced clear day after a front.
- DayParams: peak P, burn-off hour B, return hour R.
- FogAt, RainAt, WindAt and SkyStateAt for (pattern today, pattern tomorrow, hour, sunrise, sunset).

BB_WeatherDirectorEntity.c holds the table as string attributes (m_sPRain and so on, 12 numbers each), parsed once at init. Each tick (10 s real time) it computes targets, slew-limits them per elapsed game-minute, and calls a setter only when the value moved more than 0.005.

Sky uses the transition queue, not ForceWeatherTo: when the wanted state name differs from GetCurrentState and GetNextState, call CreateStateTransition(name, 1.5-2 h, long duration), EnqueueStateTransition(node, false) and RequestStateTransition().

First version maps patterns to stock state names: CLEAR to Clear, marine fog hours to Overcast, RAIN and STORM to Rainy. If GetWeatherStatesList contains MarineLayer (step 8), use it.

Calendar modes:
- world: leave the date alone;
- real: SetDate from System.GetYearMonthDay at start, so a December server is stormy;
- fixed: a set month.

Seed option: mix in the real-world day number (System.GetUnixTime / 86400), so a server without persistence does not replay the same day after every restart.

Nothing is stored: after a restart the first tick recomputes the same pattern from the date and slews to it. With engine persistence on, the saved date and fog overrides simply agree with it.
   WHERE: New: enfusion/scripts/Game/BiomeBrain/BB_WeatherModel.c. Change: enfusion/scripts/Game/BiomeBrain/BB_WeatherDirectorEntity.c (from step 1).
   UNVERIFIED: Whether a queued node with a long state duration stops the stock state machine from picking its own next state (it otherwise walks Clear, Cloudy, Overcast, Rainy every 6-10 game hours, which would rain in July). Fallback: re-assert the wanted state each tick, or RequestStateTransitionImmediately with an instant change. Do not use the looping flag for this, because looping is the director's stand-down signal. Feedback report T191708 about transition durations could not be read.
6. [medium/high] 6. Wire it into the Workbench import and the build
   BB_Features.c:
- Add ApplyClimate(bundleDir). It reads climate.json; if absent it notes that and leaves stock weather. Otherwise it creates one BB_WeatherDirectorEntity if none exists and sets its attributes with SetAll, the same pattern as the fog entity.
- Replace the hard-coded fog values at line 255 with the values from climate.json (keep the current ones as the default), and update an existing fog entity only when the file names values.
- Extend ApplyLocation (lines 340-379) to also set Year, 'Month of the Year', 'Day of the Month', 'Initial Day Time' and 'Enable DST' from a start block. Those property names are confirmed in stock worlds. Today the map runs at 24 July 1989, 9.6 h, UTC-8 with no DST.

Call ApplyClimate after ApplyLocation in BB_ImportBundlePlugin.c (line 167) and in the NET API import handler.

Build-EnfusionMap.ps1 lines 120-125: also copy enfusion/scripts/Game/BiomeBrain/*.c to <AddonDir>/Scripts/Game/BiomeBrain, and include those files in the $scriptsChanged hash so Workbench reloads scripts.

manifest.py location_block: add dst (true for US profiles) and the start date and hour. Extend tests/test_manifest_location.py.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (lines 251-262, 340-379), BB_ImportBundlePlugin.c (166-167), BB_NetApi.c, enfusion/tools/Build-EnfusionMap.ps1 (120-125), src/biome_brain/manifest.py (106-122), tests/test_manifest_location.py, tests/test_enfusion_import.py.
   UNVERIFIED: That CreateEntity with a script class name from the Game module works from the Workbench plugin as it does for engine classes. The name of the DST offset property (only 'Enable DST' was seen) and whether the engine applies DST dates itself or a fixed offset. Fallback if the entity route fails: WorldEditorAPI.CreateComponent (exists in the local docs, unused in this repo) to add the same logic as a component on the TimeAndWeatherManager instance.
7. [small/medium] 7. Admin overrides and standing down
   Rules in the director:
- Looping: while IsWeatherLooping() is true (a Game Master weather lock, or a scenario whose SCR_TimeAndWeatherHandlerComponent has random weather changes off), release every override once (SetFogAmountOverride(false) and the others) and idle. Resume with a slew when looping ends.
- Foreign writes: the director remembers the last value it wrote per channel (fog, fog height, rain, wind). If the engine reports a different overridden value, something else wrote it (a scenario fog override, Game Master wind, another weather mod), and that channel pauses until the override is released. If a fog override is already on at the first tick, treat fog as scenario-owned.
- Attributes: m_bEnabled, calendar mode, seed, and a forced pattern for testing.
- Command: a ScrServerCommand '#bbweather status|auto|off|clear|marine|allday|rain|storm' for admins and RCON. It forces today's pattern or returns to the table, and status prints the date, pattern, B, R and current targets.

Document for server owners: the scenario must have random weather changes on for the climate to run, and the missionHeader time and weather fields still apply.
   WHERE: enfusion/scripts/Game/BiomeBrain/BB_WeatherDirectorEntity.c; new enfusion/scripts/Game/BiomeBrain/BB_WeatherCommand.c; docs/PC_ENFUSION_HANDOFF.md.
   UNVERIFIED: ScrServerCommand exists in the local docs (GetKeyword, IsServerSide, OnChatServerExecution, OnRCONExecution, RequiredChatPermission, RequiredRCONPermission) but I have not written one against this game version. Whether a scenario's handler component forces looping on common game modes: research found one stock game-mode prefab with random weather on.
8. [large/high] 8. Big Sur weather state machine with a MarineLayer state
   In Workbench, duplicate (do not override) WeatherStates.conf, the four Variant_*.conf, their *_items.conf and WeatherParameters.conf into the addon. Set the world manager's WeatherStateMachine and WeatherParameters properties to the copies from ApplyClimate, using the same SetVariableValue call used for Latitude. A duplicate leaves other maps and weather mods untouched.

Add states using the confirmed variant fields:
- MarineLayer: stratus look, cloud band and coverage per the step 2 result, FogPattern as calibrated, wind 1-4 m/s, no rain.
- Drizzle: RainIntensity 0.05-0.2 with fog.

Keep Clear, Cloudy, Overcast and Rainy, and remove automatic transitions into Rainy so only the director starts rain. Give the new states a UiLocalizedName and UiIcon; stock states carry both.

The director already prefers MarineLayer when the state list has it. With this in place the fog top and deck come from the state, and the director's overrides only shape the daily ramp.
   WHERE: New (authored in Workbench, checked in with .meta so GUIDs hold): enfusion/addon/Terrains/BiomeBrain/Weather/. Change: BB_Features.c ApplyClimate; climate.json gains the state-machine resource names.
   UNVERIFIED: Depends on step 2 (deck height, clamping, look from inside). Whether new state names need more work for the Game Master weather tab and forecast UI, and whether stock script assumes the four SCR_EWeatherStates names. The weather-item ids for cloud height (id 44 = CloudHeightRange) were inferred from order, not read from a table. Fallback: keep stock states and the override-driven fog from step 5.
9. [small/medium] 9. Cheap extras once the core works
   - Fog drip: raise SetCurrentWetness toward about 0.4 while fog is dense (03:00-09:00) so roads and rock look damp, and let it fall after burn-off.
- Autumn offshore days: add a p_offshore row for Sep-Nov (CLEAR with wind from about 45 degrees, no fog).
- Spring afternoons: stronger NW wind, Apr-Jun at 1.5x the mean.
- Fog-entity colour: a cool grey-white from climate.json in place of the EmptyArland grey.
- Ocean: swap oceanSimIsland for a simulation suited to open Pacific swell; it is a static world material.

Each is a table field or one setter call and adds no entities.
   WHERE: src/biome_brain/climate.py, enfusion/scripts/Game/BiomeBrain/BB_WeatherModel.c, enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (lines 221-222, 255).
   UNVERIFIED: Whether wetness and puddles are live in the current game version (the API doc calls them WIP) and whether SetCurrentWetness replicates. Offshore-day frequency is my estimate; no source gave one. Sea state probably does not follow weather wind (inferred from absence in the item list).
10. [small/medium] 10. Tests without a server, and documentation
   Three test levels:
- Python: tests/test_climate.py and `biome-brain weather-sim` cover the table and the model.
- Parity: a NET API handler BB_WeatherSelfTest in BB_NetApi.c calls the pure functions in BB_WeatherModel.c for a list of (pattern, P, B, R, hour, sunrise, sunset) cases and returns the numbers. A pytest compares them with the Python port, skipped when Workbench is not running, like the existing import tests. Only the curves are compared; the random draw uses the engine's RandomGenerator and is checked statistically in Python.
- Play mode: the forced-pattern and 10-minute-day attributes let one person watch all five patterns in under an hour on the small world.

Update AGENTS.md (climate block, the climate and weather-sim commands, climate.json), docs/PC_ENFUSION_HANDOFF.md (calibration results, server-owner notes, the #bbweather command) and docs/ROADMAP.md.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_NetApi.c, tests/test_climate.py, AGENTS.md, docs/PC_ENFUSION_HANDOFF.md, docs/ROADMAP.md.
   UNVERIFIED: That WorkbenchGame scripts can call classes from the Game module (normal module layering, not tested here).

RISKS
- The signature view (coast fogged in, ridges in sun above a sea of fog) is not confirmed possible. Weather drives only two fog scalars, the fog entity is static with no script API, and the editor's cloud base floor is 500 m. If step 2 fails, the map still gets a timed burn-off cycle, but as uniform fog.
- Fog cannot retreat offshore or hug only the shoreline: it is horizontally uniform across the 20 km map. Satellite data say Big Sur's slopes above 400-600 m are rarely fogged, so the fog top must stay low or inland valleys will be fogged unrealistically. 61% of this map's land is above 300 m and 40% above 500 m, which helps.
- Fog and rain override replication to clients and late joiners is inferred, not documented. If it fails, fog has to come from weather states (step 8), which makes the large step mandatory rather than optional.
- The stock state machine keeps choosing its own next state every 6-10 game hours. If queued nodes do not pre-empt it, the director must re-assert states, which may show as visible pops or as rain in summer between ticks.
- Fairness and gameplay: players on low video settings may see through clouds or fog, and AI perception may ignore fog, so AI could see players who cannot see them. Neither was checked. Concealment that matters should come from the height fog rather than the cloud deck, and both need a test.
- Performance: a dense near-camera cloud deck plus heavy height fog on a map with about 2.9 million trees is unmeasured. One weather mod lowers Environment Quality while its weather is active, which suggests the cost is real.
- Time acceleration: Conflict runs about 4x by day and 12x by night, so the thickest fog hours (03:00-09:00) pass in well under an hour of real time and a month passes in a few real days. With the 'world' calendar and no persistence, every restart starts on the same date; the real-day seed option or the 'real' calendar is needed to avoid repeating one day.
- Other weather mods (Dynamic Weather Mod, Congos, AWM) write the same overrides or replace the stock weather files. The director's foreign-write detection makes it stand down, so on such servers the Big Sur climate silently does not run; this needs saying in the docs.
- Climate numbers are uneven. Rain and wind speed are solid normals. The monthly fog share is from one unofficial guide, and fog top, all-day share, burn-off hours and wind direction are estimates. The table is data with a confidence tag per field so it can be replaced without code changes.
- The 'real' calendar mode makes a winter server rainy and grey for weeks, which may not be the look the user wants to show off. It is a design choice left open; 'world' (July by the prefab default) is the safe default.
- Nothing in this plan was run in Workbench or on a server; the hard rules for this task forbade it. Every engine behaviour beyond API signatures and file contents is unverified until steps 1-3.