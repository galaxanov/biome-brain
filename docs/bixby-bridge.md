# Bixby Creek Bridge model

Biome Brain's first model of its own. Built by script from the real bridge's
measures. The imported models (`.xob`) are kept in `enfusion/addon`, the FBX
files are not.

| File | What it is |
|---|---|
| `src/biome_brain/bridge_models.py` | where the deck runs, its height, the three sections, when the model is used |
| `assets/bixby/site_fit.py`, `site.json` | ground under every column and tower, from the 1 m lidar |
| `assets/bixby/build_bixby.py` | the model, its levels of detail and colliders, FBX export |
| `assets/bixby/write_resources.py` | materials, prefabs and their `.meta` in `enfusion/addon` |

## Measures

| Part | Value | From |
|---|---|---|
| Length | 217.6 m (713.9 ft) | bridge inventory (NBI 44 0019); where it lies from the lidar |
| Arch span, rise | 97.9 m, 36.6 m (321, 120 ft) | LLNL report (320 ft), towers checked on the lidar |
| Rib | 1.37 m wide, 1.52 m deep at the crown, 2.74 m at the springing | Wikipedia; the width and the taper agree with the LLNL report |
| Roadway, over all | 7.32 m, 8.4 m (24, 27.6 ft) | Wikipedia; bridge inventory |
| Columns on the arch | every 9.14 m (30 ft) | LLNL report |
| Line | straight over the arch, bearing 339.4; an arc toward the sea at each end, R 88 m south, R 146 m north | 2018 lidar |
| Grade | 1.95 % up going north; road 80.8 m to 85.0 m | 2018 lidar |
| Railing, cornice, girder, haunches, tower setbacks, arch curve between crown and springing | see the constants | estimated from photos |

LLNL report: UCRL-ID-134419 (seismic study of the bridge).

## Why three sections

The bridge is 218 m long. Cut at the towers' inner faces, each section has its
own bounds, level of detail and pivot near its own geometry, the cuts are hidden
by the towers, and the plugin places them like stock deck pieces with no new
code. The grade is in the model: yaw only, roll 0.

## Build

```
blender -b --python assets/bixby/build_bixby.py -- --fbx <folder> [--blend <file>]
```

Triangles, LOD 0 / 1 / 2 / 3: South 7,252 / 2,364 / 612 / 208; Arch 19,032 /
5,808 / 1,452 / 492; North 13,722 / 4,330 / 890 / 284. Colliders: `UTM_<name>`
(preset Building; 500 / 1,276 / 730) and `UTM_<name>_FireGeo` (FireView;
2,236 / 5,632 / 4,106).

## Workbench import, as it was done

Done on 14 and 15 December 2026 in the addon `bixby test`. The same steps serve
any later model.

1. Put the `.fbx` into the addon, under the `Assets/...` folder where the model
   is to live, beside its materials (`.emat`) and prefabs with their `.meta`
   files (here: copy `enfusion/addon/*`, then export with `--fbx` into
   `Assets/Structures/BiomeBrain/BixbyBridge_01`).
2. Open the addon in Workbench (`enfusion/tools/Start-Workbench.ps1 -Gproj ...
   -Wait`), then run `biome-brain import-fbx <addon>/Assets/.../*.fbx`. It
   reads each file, decides model or animation, writes the import settings
   (`.xob.meta`: colliders, levels, material slots) first and then asks
   Workbench to import. Workbench shows no question. `--check` only says what
   it would do.
3. Check each model: levels of detail, collider presets (Building and
   FireView), game materials, and every slot on its own material.
4. Copy the `.xob` and `.xob.meta` files back to the same folder under
   `enfusion/addon` and run `python assets/bixby/write_resources.py`. It writes
   the models' GUIDs into the prefabs and must print `models in place: True`.
   Keep the GUIDs: the prefabs and `bridges.csv` name them.
5. Export the window again (`objects/bridges.csv`: three `BB_BixbyBridge_01`
   rows, no pier for Bixby) and build it with `Build-EnfusionMap.ps1`, which
   copies the files into the map's addon.

Sizes: South 0.48 MB, Arch 1.07 MB, North 0.88 MB.

A colour change needs no import: edit `write_resources.py`, run it and copy the
`Data` folder into the addon.

How bright: a tint (`Color`) multiplies the texture's own colour in linear light.
Keep the product near the game's own materials: concrete 0.05 to 0.13 (its bridge
0.06, its walls 0.09 to 0.12; ours about 0.10), weathered wood 0.08 to 0.15. A tint
over 1 is nearly always wrong. The deck has the tint, roughness and reflectance of the
stock road, its lines those of the stock painted lines. `tests/test_own_colours.py`
holds these limits.

Measured in the game on 15 December 2026 beside stock pieces in the same light (noon,
18:30, marine layer; brightness in the picture, ours over stock), before and after:
arch over the stock bridge's edge 1.5 to 1.6, now 1.0 to 1.2; deck from below 1.8, now
1.2; deck over road 1.4, now 1.1; footbridge planks over the stock duckboard 1.9 to 3.5,
now 1.1 to 1.5. The excess was the same in sun and shade, so it was the colour. The
models still have no occlusion map of their own (second UV set and a new import).

## Seen in the game

2.5 km window, 2 m cells, 15 December 2026.

- Rays down on the deck: 1,085 for each of three collision kinds. All hit the
  bridge, at most 5 mm off the planned height. The road meets the deck within
  4 cm.
- A UAZ driven by script under its own engine at about 30 km/h crossed both
  ways, upright, its wheels on the bridge. A soldier walked 73 m on the deck,
  and the railing held him.
- Projectile rays pass the railing's openings; rays for vehicles and people
  do not.
- The arch, towers and columns stand at every distance tried from 100 to
  2,000 m (still pictures: a jump while moving would not show).
- Columns and towers reach at least 1.1 m into the ground.

Not tried: an AI vehicle crossing, a multiplayer server, live weapon fire.

## Not modelled

The stone wall beside the south abutment, the retrofit's small parts, the
deck's tilt in the curves. The streaks on the concrete are generic.
