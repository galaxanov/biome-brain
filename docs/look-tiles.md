# Look tiles: one 1 km square instead of the whole test map

A look round today rebuilds the 5 km Point Sur test bundle (about 3 min), its
Workbench world (25 tiles of 1,024 m, about 25 min) and the shots. Most changes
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

See the measurements in the report of the fastloop TILES builder (numbers are
filled in below once measured).
