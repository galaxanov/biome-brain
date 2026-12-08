COMPLETENESS CRITIC (checked by me: repo greps, the plugin's import order, NOTICE, scratch ws.txt; everything else is reasoning over the supplied material)

CLAIMS NOTHING CONFIRMS
1. Fog with a top (ridges in sun). Both weather designs and look steps 5 and 9 depend on it. Fog is map-wide, 61% of land is above 300 m, and the satellite study gives the land under 3 h/day of low cloud. Confirm with the one-hour spike on the small pointsur world; until then cap MarineLayer low.
2. Clutter as chaparral. Shrub-height clutter, its cost at 150 m and the entity/clutter seam are untested. Confirm with one BB material using a stock coppice collection on the village tile.
3. Five materials per block at "64 m". The block size is a guess. Read it from the Write-SurfaceLayers.ps1 header (LRS2/TMAT notes) and count dropped materials on the existing masks before adding oak_floor or scree.
4. A 2 m terrain and a non-default zero offset loading. Diff a 256-cell editor-made 2 m terrain against the factory output.
5. Fog and rain override replication and late join. Needs a local dedicated server plus one late client.
6. A generated .conf loading, and BB_RegisterResource working on a .conf.
7. The server holding every tree, and the published world format. Nobody has packed this addon or loaded it on a server.
8. Console eligibility. Script-first adds Scripts/Game; from memory, PlayStation cannot use mods with scripts. Confirm on Bohemia's console mod notes; it favours config-first.

CONTRADICTIONS
- The first weather research calls WeatherStates.conf compressed and unread; the second and config-first quote it. <scratch>/ws.txt exists as plain text with UiLocalizedName and UiIcon, so "no month or hour input" stands.
- Summer MarineLayer share: look plan 50%, config-first 29-34%, script-first 46-54% of days, satellite about 12% on land.
- Tree ceiling: review says first build at 2,500/km2; look plan and budget research say 6,000.
- The weather designs disagree on DST (baked -7 vs Enable DST), default month (September vs July), host (game-mode component vs world entity), data file (manifest block vs climate.json) and rain (state-machine probabilities vs director-only). Pick one: config-first states, with the script reduced to an optional burn-off ramp.
- Rock: review wants NDVI evidence plus red soil at 38-50 degrees; look plan just raises the limit to 55.
- The art-directed satellite map must not feed crown detection or NDVI; keep raw NAIP for analysis.
- Golden ground is baked in, so winter storms and a "real calendar" mode contradict the paint.

NOT COVERED
- Trees in the road. enfusion.py does not cut outlines at roads. The plugin imports roads before vegetation only within a tile, generators go to the tile of their first point, and 49% of trees sit in areas spanning tiles. Check: count Tree rows within 4 m of road splines in the village default.layer.
- Navmesh: no mention anywhere in the repo. Without it there is no AI.
- No scenario: enfusion/addon holds only Terrains/. No game mode, spawns or mission header, so a server cannot host the map.
- Packaging: 4.8 GB of uncompressed .Data, Workshop limits and join time are untested.
- Licences: NOTICE lists OSM (ODbL), NAIP, 3DEP and CALVEG; a grep finds no WorldCover, SRTM, Overture, Geofabrik or Bohemia entry, and no attribution ships inside the addon.
- Enforce runtime cost is zero today (WorkbenchGame only); script-first changes that.
- 18 modified or untracked paths, days of work, uncommitted in a OneDrive folder.

UNDERESTIMATED EFFORT
- Look step 2 is rated medium, but every material and clutter set needs a .meta GUID and a look-test.
- Bridges need spline splitting, generator behaviour at abutments and a prefab.
- Weather item curves are hand work.
- bundle --resume is large.

RECOMMENDED ORDER
1. Commit the work, then fix the build blockers together: cell size in New-BiomeBrainAddon, seabed range and SelfCheck clamp, the PIL pixel limit, heights_check.txt and byte-array surface layers.
2. Build one dense 2 km tile of the 20k bundle at 2 m in Workbench, recording memory, save time, planted count and trees on roads, then pack it and load it on a local dedicated server.
3. Run the one-hour weather spike on the small world: fog top, 500-750 m cloud deck, low video settings, and override replication with a late joiner.
4. Move the forest merge to the raster, split geometry from density, cut outlines at a 1,024 m grid and at road buffers, and set the ceiling from step 2 (start at 2,500-6,000/km2).
5. Fix the Python-only look errors: rock rule, redwood refine gate, water only on real rivers, and bush budget per km2.
6. Add Highway 1 bridge handling (OSM bridge tag, straight deck, no terrain shaping) with a stock stand-in.
7. Ship the ground material set with chaparral clutter, checked on the step 2 tile.
8. Ship calendar, fog entity values and the map's own state machine with MarineLayer and Drizzle, adding the burn-off ramp only if step 3 allows.
9. Rebuild the satellite map from a palette at 10,240 px with the exposure and sea fill fixed.
10. Add a scenario world, a navmesh trial on the tile, an attribution file in the addon and a publishing dry run before any full 20 km build.