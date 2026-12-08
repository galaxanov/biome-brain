LOOK PLAN for the 20 km Point Sur map. Nothing here was run in Workbench; every visual claim comes from reading game files, the bundle, and the scouting sheets.

What I measured myself on the bundle (out/point-sur-20k), beyond the supplied research:
- **Rock paint is the largest single look defect.** 28 km2 (14% of land) is painted Rock_01 (grey granite, no satellite tint, no clutter, stone footsteps). 21 km2 of that lies under forest, including 10.2 km2 under redwood (35% of all redwood ground), and 6.2 km2 on grassland. Only 0.75 km2 is within 100 m of the sea. Cause: `build_surface_masks` in enfusion.py turns every non-scrub cell of 38 degrees or steeper into rock.
- **Ground shares of land:** forest_floor 26%, chaparral 18%, grass 17%, rock 14%, scrub 14%, pine_floor 10%.
- **The satellite map is a flat grey-olive.** Median sRGB is grass 138/136/106, scrub 125/135/101, chaparral 112/115/87, forest 101/106/83. Grass is khaki, not gold, and scrub is greener than grass. 59% of the deep ocean is pure black (no NAIP there).
- **Highway 1 dives into both bridge canyons.** At Bixby the spline falls to Y 43 m where the real deck is about 85 m (canyon floor about 0). At Rocky Creek it falls to 20 m against about 42 m (my Rocky Creek coordinates are approximate).
- **The seabed is real,** down to -458 m in heightmap.tif. The manifest's elevation block (seabed 0.53 to 1.0 m) is stale.
- **Paint blocks:** with today's 10 surfaces, about 4% of land blocks hold more than 5 surfaces, assuming 64 m blocks.
- **Material inheritance works as text** (`TerrainMaterial : "{GUID}parent.emat" { ... }`), and `sand.gamemat`, `grass_dry_tall.gamemat` and `Grass_01_aut_leaves.emat` exist in the game data.

The five highest value-for-effort steps are first: (1) stop painting rock under forest and grass, (2) a Big Sur ground material set as text files, with chaparral as ground clutter, (3) an art-directed satellite map, (4) the tree budget with density by distance and open oak woodland, (5) a Big Sur environment and first marine-layer weather. Steps 1 to 4 add nothing to the server; step 4 cuts it from about 2.9 million to about 1.1 million forest objects.

One gate applies to most steps: a single 1 to 2 km look-test tile in Workbench (step 6). It was not run because this task was read-only.

This extends ROADMAP P6 (items 2 and 3 become steps 2, 4 and 7) and P7 (its asset list is ordered by cheapest route in steps 10 to 15). Categories in the titles: (a) stock-asset configuration, (b) new Biome Brain materials, (c) new 3D assets, (d) entity budget.

Scratch scripts are in <scratch> (look_surfaces.py, look_sat.py, look_rock.py, look_bixby.py).

1. [small/high] 1. (a) Stop painting bare rock under forest and grass
   Measured on the bundle: 28 km2 of land is painted Rock_01. 10.2 km2 of it is under redwood (35% of all redwood ground), 6.1 km2 under oak woodland, 5.1 km2 under montane hardwood and mixed forest, and 6.2 km2 on grassland. Only 0.75 km2 is within 100 m of the sea. Rock_01 has SatMapBlend 0, no clutter and the stone footstep surface, so a third of the redwood canyons would be bare grey granite under the trees.

Fix: let forest and grass biomes keep their ground class up to the limit scrub already has (55 degrees, `scrub_rock_slope_deg`), or to 60. Keep the 38 degree limit only for land with no biome and for the coastal cliff band (for example within 150 m of the sea). Expect rock to fall from 14% of land to a few percent (not computed; the slope raster is not in the bundle).

Server cost: none.
Verify in Workbench: how ForestPine and grass textures stretch on 45 to 55 degree faces at 2 m cells, on one steep tile.
   WHERE: src/biome_brain/enfusion.py, build_surface_masks (lines 244-296; the limit is set at 272-275)
   UNVERIFIED: Texture stretching on very steep 2 m cells has not been seen in game. If it is ugly, a tinted scree material (step 2) on 45 degrees and steeper is the fallback.
2. [medium/high] 2. (b) Big Sur ground material set, text files only, with chaparral as ground clutter
   Add inherited terrain materials beside BB_RedSoil_01. Inheritance syntax is verified in stock files. All reuse stock textures.

- **BB_GoldenGrass** (17% of land): parent MountainGrass_01_aut (procedural grass takes all its colour from the satellite map; dry thistle clutter), surface grass_dry_tall.
- **BB_OakFloor** (new surface for coastal_oak_woodland, about 15% of land): golden grass with leaf litter, parent Grass_01_aut_leaves or the golden grass with sparser blades. Today oak woodland gets ForestDeciduous_01_Base, a European leaf-litter floor. Keep that only for montane hardwood.
- **BB_RedwoodFloor:** parent ForestPine_01_Base, plus the stock fern collection (c_collection_fern_mixed) in a new clutter set.
- **BB_CoastalScrub:** replaces Heather_01 (heather and bilberry clutter; SatMapBlend 0.1, so it ignores the satellite map). Use dry-grass ground with a new clutter set of low stock shrubs (dwarf birch, coppice, bracken) and raise SatMapBlend to about 0.4.
- **BB_Chaparral clutter set** on BB_RedSoil_01. Today it carries forest-clearing clutter. This is ROADMAP P6 item 2.
- **BB_Sand:** SeaBed or Dirt textures, sand.gamemat, no seaweed clutter.
- Optional **BB_Scree:** Rock_01 parent, warm tan colour, for steep ground from step 1.

Wire them through the defaults table and a new `oak_floor` surface in SURFACE_BY_BIOME.

Server cost: none; clutter is drawn on the client only.
Verify in Workbench: each .emat and .conf registers (it needs a .meta with a GUID, as BB_RedSoil has), clutter height and density at 100 to 150 m grass distance, colour against the satellite map, and the dropped-material count from Write-SurfaceLayers.
   WHERE: enfusion/addon/Terrains/BiomeBrain/ (new .emat), new enfusion/addon/Configs/Clutter/Sets/*.conf, enfusion/tools/Write-SurfaceLayers.ps1 ($defaults, line 54), src/biome_brain/enfusion.py SURFACE_BY_BIOME (line 71)
   UNVERIFIED: Whether shrub-sized clutter (1 to 1.5 m) draws acceptably and cheaply at grass distance, and whether clutter hides players from AI. The block limit: about 4% of land blocks already exceed 5 surfaces at an assumed 64 m block, and one more surface raises that.
3. [small/high] 3. (a) Art-directed satellite map, Python only
   The bundle's satellite_map.png is raw NAIP. Measured medians: grass 138/136/106, scrub 125/135/101, chaparral 112/115/87, forest 101/106/83 (sRGB). Everything is one grey-olive, and 59% of the deep ocean is black.

Rebuild it from the biome grid: one palette colour per surface, sampled from the scouting sheets and darkened to Arland's exposure (the existing writer already targets median sRGB 72). Suggested first values to tune: gold grass about 110/90/50, sage scrub 80/85/65, chaparral 60/65/45, redwood 35/45/35, oak 50/55/35, red soil 110/65/45, sand 150/135/105. Keep only the low-contrast NAIP luminance as detail (10 to 20%), which also removes baked tree shadows. Paint the seabed pale sand to about 10 m depth and dark blue-green below, in place of surf-white and black.

This is the main colour control: the procedural grass takes its colour from it, and so does far terrain (my understanding of the far view, not confirmed).

Server cost: none.
Verify in Workbench: grass colour at noon, and the far view from a ridge, on the test tile.
   WHERE: src/biome_brain/imagery.py (satellite_rgb, line 131), src/biome_brain/bundle_full.py (lines 122-137), enfusion/tools/Write-SatelliteMap.ps1 (exposure)
   UNVERIFIED: Palette values are my reading of contact sheets, not measured in game. Whether the seabed material's SatMapBlend of 0.5 is enough to make coves read turquoise through the water.
4. [medium/high] 4. (d) Tree budget: 6,000 objects per km2 of land, density by distance, open oak woodland
   Replace the placeholder FOREST_TREES_PER_KM2_MAX = 15,000 with about 6,000. That gives about 1.13 million generator objects, inside the 1.1 to 1.4 million static instances Bohemia has shipped (research measurement of Everon and Kolguyev). Today's bundle plans 2.86 million at about 325 per hectare everywhere.

Spend it by type and by distance to roads, trails, buildings and rivers. Near is within 100 m; mid is out to 300 m, or within 100 m of a river; far is the rest. Objects per hectare, my proposal:

| Type | Near | Mid | Far | Total |
|---|---|---|---|---|
| Redwood (30.8 km2) | 350 | 200 | 90 | about 620,000 |
| Oak and montane hardwood (47.8 km2) | 110 | 70 | 35 | about 330,000 |
| Mixed (7.4 km2) | 250 | 130 | 60 | about 100,000 |
| Riparian (1.6 km2) | 300 | 300 | 300 | about 48,000 |

That sums to about 1.1 million, assuming each type has the map-wide zone shares (26% near, 40% mid, 34% far); compute the real shares per type.

The oak figure is the look change. Real coast live oak woodland is wide crowns over golden grass, well under 100 trees per hectare, and the scouting photos show dark oak clumps on gold. The hook exists: CANOPY_SCALE_PER_COVER is an empty dict; set deciduous to about 0.3.

Also: cut outlines at zone edges so one generator has one density; in the far zone zero the bottom levels and clusters (ScaleForestDensity multiplies everything by one factor today); cap ordinary forest at 260 per hectare and redwood floors and riparian at 400.

Server cost: this is the server saving, about 0.7 to 0.9 GB of tree memory in place of 1.8 to 2.3 GB (estimate from Bohemia's 646 to 805 bytes per tree).
Verify in Workbench: planted count against expected on one forested tile, peak memory, layer size, and whether 35 to 110 per hectare of hornbeam reads as oak woodland or as a thin European wood.
   WHERE: src/biome_brain/enfusion.py (FOREST_TREES_PER_KM2_MAX line 407, CANOPY_SCALE_PER_COVER line 406, forest_density_scale line 426), enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (ScaleForestDensity line 1240, DefaultForestPrefab line 819)
   UNVERIFIED: Whether a dedicated server holds every tree in memory, and what a client and a console can load; no measurement exists. The 500 objects per hectare at scale 1 comes from the 2 km village only. Zone shares per forest type are assumed, not computed.
5. [medium/high] 5. (a) Big Sur environment preset and first marine-layer weather (config and text)
   ApplyEnvironment copies Arland: grey fog 0.5, stock ocean with oceanSimIsland, and the vanilla weather machine, which has no fog outside rain.

Change, all as addon text files plus property values:
- **Fog entity:** cool blue-white colour in place of grey, and Kolguyev's haze values as a start (HeightDensity 0.221, DistanceDensity 0.632, HazeDensity 0.658).
- **Ocean:** a BB_Ocean material inheriting ocean.emat with deeper blue scatter, turquoise CoastColor, more foam and larger shore waves, and a windier simulation preset for open Pacific swell.
- **Weather:** the map's own copy of WeatherStates.conf, the variants and WeatherParameters.conf, with a MarineLayer state whose FogPattern has non-zero amount and height density. Point the manager's WeatherStateMachine and WeatherParameters properties at them.
- **Climate weighting:** the scratch climate table (climates.com, Big Sur coast) gives dry days of 93 to 95% in June to August and about 69% in December to February, with fog arriving late afternoon and clearing late morning. First guess for a summer machine: MarineLayer about 50%, Clear 40%, Overcast 8%, Rain 2%. Winter: Clear 50%, Cloudy 20%, Overcast 12%, Rain 18%. Latitude, longitude and UTC offset are already set from the manifest, so the sun path is already true to the coordinates.

Expose the values under the profile's `output` so they are not hard-coded.

Server cost: negligible; weather state is already replicated.
Verify in Workbench: fog top against ridges (40% of land is above 500 m), ocean and surf at coves and cliffs, and that the custom state machine loads.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (ApplyEnvironment lines 206-266; fog line 255; ocean lines 221-222; weather manager line 261), new files under enfusion/addon (weather .conf, ocean .emat)
   UNVERIFIED: Units of the fog height fields and whether height fog gives a visible fog top or only gradual thinning. Shore-wave quality on rock. Servers running weather or colour mods will override this. The state weights are guesses from one climate table.
6. [medium/high] 6. Gate: one 1 to 2 km look-test tile in Workbench before tuning anything
   Build one tile that has redwood canyon, oak slope, chaparral, coast and a road (the Big Sur village tile already exists as an addon). Use it for every check named in the other steps: the new materials and clutter, satellite palette, forest density and planted counts, fog and ocean values, and the cloud-deck spike (step 8).

Record Workbench peak memory, layer size, save time, and client and dedicated-server memory with and without forest. That closes ROADMAP P6 item 3 with a measurement in place of the per-tree estimate.

Not done in this task because it was read-only and Workbench was off limits.

Server cost: none; it is the measurement that sets the budget.
   WHERE: enfusion/tools/Build-EnfusionMap.ps1 (-TileSize, -Resume); existing addon 'big sur village' under Documents/My Games/ArmaReforgerWorkbench/addons
   UNVERIFIED: 
7. [medium/high] 7. (a, then c) Highway 1 bridges at Bixby and Rocky Creek
   Measured in roads.layer: at Bixby (local X 8985, Z 16183) the Highway 1 spline Road_201 falls to Y 43 m where the real deck is about 85 m (canyon floor about 0). At Rocky Creek, Road_204 falls to 20 m against about 42 m (coordinates approximate). The road generator will cut or fill the canyon at the map's best-known spot. roadlayer.py has no bridge handling.

Pipeline: read OSM `bridge=yes` on the road source, hold the deck height straight between abutments, split the spline there so the terrain-shaping road generator does not run on the span, and keep the river carve below it.

Model, cheapest credible route: first a stand-in from stock ConcreteBridge_01 deck parts with pillars; then one custom open-spandrel arch (218 m long, 110 m main span) built in Blender as a single static entity with simple collision and 3 LODs. It is hard-surface work with repeating parts, so it is the easiest of the custom assets. Add a double yellow centre line on Highway 1 only, with the stock yellow line generator.

Server cost: a handful of entities.
Verify in Workbench: that a road generator can end and restart cleanly at the abutments, and that vehicles cross the deck collision.
   WHERE: src/biome_brain/roadlayer.py (height sampling near lines 229-237), road sources in the pipeline; out/point-sur-20k/roads.layer (Road_201, Road_204)
   UNVERIFIED: Whether the Geofabrik extract carries the bridge tag through the current road reader, and whether stock bridge parts reach a 79 m canyon without looking wrong. If not, the stand-in is just a deck until the arch exists.
8. [medium/medium] 8. (d) Bushes: real spacing along roads and trails, clutter everywhere else
   Today 39,821 scrub bushes cover 51 km2, about one every 36 m, plus 43,501 on grassland; neither reads as scrub. Once step 2's clutter carries the cover, move the entity bushes to where players are: a band along roads and trails at real spacing (about 5.5 m in chaparral, 4.6 m in coastal sage), plus skylines and forest edges.

With 357 km of roads and trails and scrub at 27% of land, a band 20 to 25 m each side comes to about 150,000 bushes (my arithmetic, assuming scrub along roads matches the map share). Band width is the knob; cap the total at 150,000 (Everon ships 266,000).

Drop the uniform grassland scatter to a few thousand coyote-brush clumps. Stop writing the 3,036 scrub AREA blocks into vegetation_outlines.txt; the plugin skips them.

Overall static vegetation then lands near 1.3 million: 1.13 million forest objects, 150,000 bushes, about 5,000 lone trees, about 4,000 river rocks.

Server cost: about 65,000 more entities than today, but well under the total cut in step 4.
Verify in Workbench: the seam where entity bushes stop and clutter starts, seen from a road.
   WHERE: src/biome_brain/features.py (SCRUB_MAX_BUSHES line 408, SCRUB_STYLES, GRASSLAND_BUSHES), src/biome_brain/enfusion.py (outline writer)
   UNVERIFIED: Depends on step 2's clutter looking like scrub. Clutter ends at the grass distance (reported cap 150 m), so far chaparral is only ground colour; recommend servers set serverMinGrassDistance to 100-150 so every player sees the same cover.
9. [medium/high] 9. (a) Cloud-deck marine layer with daily burn-off
   The fuller version of step 5's fog. Put the single volumetric cloud band at about 500 to 750 m with high coverage in the MarineLayer variant, so ridges stand above a lit deck (16% of land is above 800 m, 5% above 1,000 m). Use height fog below the deck. Key coverage and density over the day in the variant's curves.

Add a small server-only game-mode component that ramps SetFogAmountOverride and SetFogHeightDensityOverride by time of day (dense at dawn, near zero by early afternoon, back by evening) and raises SetCurrentWetness in dense fog for fog drip.

The result is map-wide and horizontally uniform. A bank that retreats offshore is not possible with what the engine offers; no local fog volume was found.

Server cost: negligible; one component, values broadcast by the engine.
Verify in Workbench first, as a one-hour spike: whether a cloud base under 500 m is clamped, what the camera sees inside the deck, the line where the deck meets a hillside, frame cost, and whether low video settings remove clouds.
   WHERE: New weather variant and items .conf in enfusion/addon; new game script (not a Workbench plugin script) for the server component; BB_Features.c ApplyEnvironment for CloudsPreset
   UNVERIFIED: All five spike questions. If low settings remove clouds, the deck is a fairness problem and the fog entity must carry the concealment. Whether AI sees through fog is unknown.
10. [small/medium] 10. (a) Better stock stand-ins by habitat, no new files
   Species choice in the plugin, using prefabs that already ship (seen in the game's prefab index):
- **Coastal headlands and closed-cone pine/cypress:** the weathered and wind-shaped Scots pine (t_pinus_sylvestris_3w, 3x, and the PineWeathered generators) for Monterey pine and cypress silhouettes.
- **Oak woodland:** widest-crown solitary shapes only (hornbeam 3s and 3d, lime t_tilia_cordata_3s, apple 2s for small oaks) and no forest-form (f) trees, to go with step 4's low density.
- **Redwood:** only the tall spruce forms (3d_high, 3f_high) near canyon floors, plus fallen and mossy spruce logs and stumps as clusters.
- **Burn scars:** dead weathered spruce as snags, if a fire perimeter layer is added.
- **Lone trees:** trees.csv defaults to Scots pine 3s; make it a wide hornbeam on grass and oak biomes.

Server cost: none; one-for-one swaps.
Verify in Workbench: silhouettes on the test tile, and that the swap keeps planted counts.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (DefaultForestPrefab line 819, SwapForType line 867, DefaultObjectPrefab 'tree' line 784)
   UNVERIFIED: I have not seen these models, only their names; 'w' and 'x' as weathered forms is read from file names. The Soberanes burn footprint inside this square was not checked.
11. [medium/high] 11. (a) Californian light and colour grade
   Hard warm sun, deep blue sky and golden evening live in the weather item curve tables (SunLightingParams and others). They are long numeric tables, so author them once in Workbench's weather editor on the map's own variants (from step 5) and ship the files.

Add a map HDR material (contrast, slight warm saturation, optionally a 3D colour table; the stock HDR.emat sets none) and reference it by Material on the HDR effect, the way the RainEffect child already does. Try the atmosphere's CameraVolume haze and stronger aerial perspective for coastal depth.

Server cost: none.
Verify in Workbench: that a world's HDR effect accepts its own material (the plugin sets only Profile=2 today), and the look at noon, golden hour and under the deck.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (post-process stack lines 237-249, light lines 228-233); new files in enfusion/addon
   UNVERIFIED: Whether the HDR effect can take a per-world material. This is hand work that cannot be scripted, and popular server-side colour and weather mods will replace it.
12. [medium/medium] 12. (b) Re-tinted stand-in trees and bushes
   Stock autumn variants are prefab inheritance plus material reassignment, so Biome Brain can ship tinted stand-ins with no new meshes: darker blue-green spruce with red-brown bark for redwood, dusty dark olive hornbeam for live oak, grey-green bushes for sage, olive-brown for chamise. Each species needs a bark, a foliage and a far-billboard material. Map them through prefab_mapping.json and the generator tree lists.

It narrows the gap in colour, which matters most in the far view; silhouettes stay European.

Server cost: none; one-for-one swaps.
Verify in Workbench: one test prefab first, to see whether a colour multiplier on a green foliage texture shifts hue enough or only darkens.
   WHERE: New prefabs and materials under enfusion/addon; out/<profile>/objects/prefab_mapping.json keys; BB_Features.c SwapForType
   UNVERIFIED: The hue-shift test. Far billboards must match the satellite palette from step 3 or forests will change colour at the LOD switch.
13. [medium/medium] 13. (a, then c) Coast rock, sea stacks and Point Sur lightstation
   2 m cells cannot make vertical faces, and after step 1 the coast band is where rock paint stays. Place stock GraniteCliff prefabs (seaweed variants at the tide line) on the steepest coastal cells with a hard cap, mark sea stacks from DEM islets, and add FG_BeachStone generators on coves.

Point Sur: put a stock lighthouse (Lighthouse_01_small or Lighthouse_02_medium) and a few stock houses on the rock as a stand-in. The real 1889 lightstation is a short tower on a stone building; a custom model is a low-priority Blender job.

Server cost: moderate; large static meshes. Cap at about 2,000 to 3,000 and report the count.
Verify in Workbench: scale and colour of granite cliffs against Big Sur's darker, browner rock (a tinted material variant may be needed), and the frame cost of a cliff run.
   WHERE: New placement in src/biome_brain/features.py (alongside rocks.csv); DefaultObjectPrefab in BB_Features.c; out/point-sur-20k/objects/locations.csv for Point Sur
   UNVERIFIED: No measurement of how many cliff entities a server and client carry beside 1.3 million vegetation instances.
14. [medium/high] 14. (c) First real models: a chaparral shrub and small signature plants, used as clutter
   The cheapest new 3D assets with the widest reach. One or two mounded evergreen shrubs (manzanita or chamise form, 1.5 to 2 m, a dome of leaf cards on a few stems) cover 51 km2 of scrub when used in step 2's clutter sets and step 8's road band. Then card plants: pampas grass for road cuts, yucca stalks, ice plant and bush lupine for bluffs, sword fern and sorrel for redwood floors.

Route: Blender from scratch, leaf textures from the owner's own scouting photos or CC0 sources, 2 to 3 LODs, no collision for clutter. This is also the right first run of the FBX to XOB to prefab path that ROADMAP P7 wanted to prove with a redwood.

Server cost: none as clutter; the road-band bushes are already counted in step 8.
Verify in Workbench: the import path, the clutter config for a custom model, and draw cost.
   WHERE: New models under enfusion/addon; clutter .conf files from step 2; scouting photos in scouting
   UNVERIFIED: Blender is not yet installed (per ROADMAP P7) and no custom model has gone through the import path. Whether clutter accepts models this tall is untested.
15. [large/high] 15. (c) Real trees: redwood first, then coast live oak, then madrone
   The largest step toward 'not Europe', and the most work. Order by cost against area:

- **Coast redwood** (30.8 km2): the cheapest real tree, because the look is the trunk. A tall straight column with fibrous red bark, branches only in the top third. Three sizes (about 25, 50 and 70 m), plus a stump and fallen log. Route: Blender, with the bundled Sapling Tree Gen add-on for the branch structure, and bark from own photos or CC0. A shortcut worth one test: own trunk and card geometry that points at the stock spruce foliage material, so only bark is new art.
- **Coast live oak** (about 29 km2 of oak woodland): the hard silhouette (wide, twisting, dark). Blender Sapling plus leaf cards, or one month of SpeedTree Indie (19 dollars) if its licence allows Workshop redistribution; check that first.
- **Madrone, tanoak, bay, Monterey cypress:** later; tinted stand-ins (step 12) hold until then.

Each tree needs 3 to 4 LODs, a far billboard, wind setup, trunk collision and destruction pieces; expect days to weeks per species.

Server cost: none if swapped one for one.
Verify in Workbench: one test redwood through the full path into the redwood generator before committing to the set.
   WHERE: ROADMAP P7 in docs/ROADMAP.md; BB_Features.c generator tree lists
   UNVERIFIED: SpeedTree licence terms for Workshop mods. Whether a custom mesh can reference stock foliage materials cleanly (UV layout must match the stock atlas). Tree destruction setup for custom trees.
16. [small/low] 16. (a, then c) Sound
   Stock ambience already has an ocean bed loop, a sea-coast loop and gulls. Make a map ambient-sound prefab with its own terrain definition so grass, scrub and forest beds follow the biome grid in place of Arland's. Later add sea lions, a foghorn tied to the marine-layer state, and Californian birds, from recordings with a checked licence.

Server cost: none.
Verify in Workbench: that the terrain-definition config maps to the new surface materials from step 2.
   WHERE: enfusion/scripts/WorkbenchGame/BiomeBrain/BB_Features.c (AmbientSounds prefab, line 262); new prefab and config under enfusion/addon
   UNVERIFIED: How ambient sound keys off terrain materials was read from config names only.

RISKS
- Nothing in this plan has been seen in game. Every look judgement comes from game config files, the bundle and four scouting contact sheets; the step 6 test tile is the first real evidence.
- Server and client cost of about 1.1 to 1.3 million static vegetation instances on a 20 km map is an estimate anchored on Everon and Kolguyev counts. Whether a dedicated server keeps every tree in memory, console limits, join time and navmesh size (rough estimate 2 GB for soldiers) are all unmeasured.
- The Workbench build of the 20 km map has not been attempted. Tile-by-tile import is proven only at 2 km and about 41,000 generator objects; look work on the full map is wasted if the import cannot hold a million trees.
- Chaparral as clutter stops at the grass distance (reported cap 150 m) and may not hide players from AI. Far scrub is ground colour only, so the satellite palette has to carry it, and servers need a minimum grass distance for fairness.
- The marine layer can only be map-wide and uniform. A cloud base under 500 m may be clamped, low video settings may remove clouds, and AI may see through fog. Servers running popular weather or colour mods will override the map's weather and grade.
- Adding surfaces (oak floor, scree) raises the number of terrain blocks with more than 5 materials. About 4% of land blocks exceed 5 today at an assumed 64 m block; the writer silently keeps the five strongest, so small features such as riverbed or road bed can vanish in busy blocks.
- The Rocky Creek Bridge coordinates I used are from memory; the Bixby figures use the published coordinates. Whether the road source carries OSM bridge tags was not checked.
- Density numbers per forest type and the 20 to 25 m bush band are my proposals. They assume each forest type has the map-wide near/mid/far shares and that 500 objects per hectare at scale 1 (measured on the 2 km village) holds on this map.
- The satellite palette values are first guesses from contact sheets. Far tree billboards and any tinted stand-ins must match that palette or forests will shift colour at distance.
- The manifest's elevation block is stale (it reports a flat seabed of 0.53 to 1.0 m; heightmap.tif goes to -458 m). Anything that reads seabed depth from the manifest would be wrong.
- Licences: Atmospheric Weather Mod is no-derivatives, so its fog states can be studied but not copied; SpeedTree terms for Workshop mods are unchecked; any wildlife audio needs a licence check.