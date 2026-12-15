# Look tiles: one 1 km square instead of the whole test map

A look round today rebuilds the 5 km Point Sur test bundle (206 s measured), its
Workbench world (25 tiles of 1,024 m, 596-610 s in four builds) and the shots. Most changes
are seen in one place. A **look tile** is a named 1,024 m square of the test map
with its own small bundle and its own small Workbench world (one Workbench
tile), built from the same code and data and cut so that it matches the same
square of the 5 km build.

## The tiles

`enfusion/tools/look_tiles.json` (read by `src/biome_brain/looktiles.py` and
`enfusion/tools/Build-LookTile.ps1`; a JSON file beside the tools rather than a
profile key, because the tiles belong to the test harness and its viewpoints,
not to the map, and the PowerShell scripts read JSON without a YAML parser).

| tile | SW corner in the test map (local m) | UTM window (EPSG:26910) | what is in it |
|---|---|---|---|
| terrace | 1024, 1600 | 599248,4018288 - 600272,4019312 | west marine terrace: dry pasture, farm buildings, fences, road-side fences, 1 km of Highway 1; judges' views f01, f02, f15 |
| dunes | 448, 1664 | 598672,4018352 - 599696,4019376 | El Sur dune field, tombolo sand flat, beach, swales; judges' views f05, f16, f06, f07 |
| rock | 0, 1152 | 598224,4017840 - 599248,4018864 | Point Sur rock, lighthouse, sea cliffs, 69% sea |
| highway | 1664, 1152 | 599888,4017840 - 600912,4018864 | Highway 1 with the Point Sur road junction, road-side fences, guard rails, the Street View point |
| gully | 2944, 3136 | 601168,4019824 - 602192,4020848 | a creek falling 190 m through a steep coastal sage gully |

Each tile has 5-6 viewpoints (eye height 1.7 m or 2.5 m, and one from 25 m), in
the tile world's metres; `python -m biome_brain.looktiles viewpoints <tile>
--frame map` gives the same views in the 5 km world (x + SW corner x, z + SW
corner z), so a view can be shot in both worlds.

## Commands

Normally one command does it all: `Look.ps1` ([FAST_LOOP.md](FAST_LOOP.md)). By hand:

    # build the bundles whose inputs changed, side by side (--plan: only say which)
    python -m biome_brain.looktiles ensure
    # the reference map bundle the tiles take their density from (build.map_bundle)
    python -m biome_brain.looktiles map
    # bundle of one tile (the pipeline on the tile's window, see "Fidelity")
    python -m biome_brain.looktiles bundle terrace
    # all five, side by side under the memory guard
    python -m biome_brain.looktiles batch --jobs 3
    # the tile's world: addon "look terrace", world lookterrace
    ./enfusion/tools/Build-LookTile.ps1 -Tile terrace -Fresh -WaitFree
    # compare a tile bundle with the same square of a 5 km bundle
    python -m biome_brain.looktiles fidelity <tile bundle> <5 km bundle> --tile terrace

Run from the main checkout (it holds `data/` and `out/point-sur-20k_full`) with
`PYTHONPATH=<worktree>/src`. Tile bundles go to
`C:/Users/baile/BiomeBrain/bench/fastloop/tiles/<tile>/`.

## Fidelity

`build.margin_m` is **256**: the pipeline runs on the tile plus 256 m on each
side (clamped to the map), then the result is cut back to the tile. Two more
things come from the 5 km map, or a tile does not match it:

- `run --context <map window>`: the map's sea, distance to the coast, sea floor
  and cached OSM downloads. Without it a new window also asks Overpass live: one
  terrace build took 1,425 s that way.
- `run --budget-from <map bundle>`: the factors the map thinned its bushes,
  boulders and forests by (`report.json` `budget`, written by every `run`). A
  bundle built before this has none; the build then prints `NONE RECORDED` and
  the tile comes out denser (terrace: 2,733 bushes instead of 611).
  `build.map_bundle` names the bundle. After a change to the bush, boulder or
  forest density build it again (`looktiles map`, about 4 min), or the tile
  replays old factors; `ensure` prints a NOTE when it is from other code.

Measured against the same squares of a 5 km bundle from the same code
(2026-12-14, margin 256):

| | terrace | dunes | rock | highway | gully |
|---|---|---|---|---|---|
| heights, identical cells % | 100 | 99.954 | 100 | 100 | 99.799 |
| ground masks, lowest % | 100 | 99.997 | 100 | 100 | 99.932 |
| satellite % | 99.99 | 100 | 100 | 99.986 | 99.998 |
| buildings, sites, walls | same | same | same | same | none |
| fences, same place | 400/400 | 129/135 | 139/139 | 525/525 | none |
| trees, same place | 34/34 | 4/4 | 2/2 | 47/47 (+1) | 250/252 |
| road-side fences, tile/map | 311/315 | 29/30 | none | 300/300 | none |
| bushes, tile/map | 598/611 | 664/657 | 529/498 | 720/699 | 2806/2766 |
| boulders, tile/map | 8/10 | 53/62 | none | 219/236 | 131/153 |

Again on 2026-12-15 with the verge, cut bank, creek fringe, stony grass,
painted road lines and hand-placed objects: terrace masks 99.998% or more, its
fences 400/400, hand-placed objects 76/76 and road lines the map's; bushes
622/619 (terrace) and 2583/2600 (gully).

**Judge on a tile**: ground paint, colours, heights, houses, fences, roads, lone
trees, and the density of bushes and forests. **Do not judge on a tile** where
exactly a bush, a boulder, a guard rail or a road-side fence piece stands: their
counts are close, their places are not the map's. Bushes and boulders are drawn
from one random sequence per build, and pieces along a line start where the line
enters the window. The gully's creek bed differs by up to 2.64 m in 0.2% of the
cells: the channel is cut along the whole creek, which is longer than the margin.

For a tile that is exactly the map, cut it out of a built 5 km bundle (about 2 s):
`python -m biome_brain.looktiles crop-all <5 km bundle>`.

Every `batch`/`bundle` job has its own state folder and its own copy of the sea
floor cache (`BIOME_BRAIN_SEABED_CACHE`): a build rewrites `gebco_autofill.tif`
in that cache, so builds side by side must not share it.