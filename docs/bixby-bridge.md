# Bixby Creek Bridge model

Biome Brain's first model of its own. Built by script from the real bridge's
measures; no model file is kept in the repo.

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

## Workbench import, in order

Nothing below has been done yet.

1. Copy `enfusion/addon/*` into a test addon. Run the build with `--fbx` into
   that addon's `Assets/Structures/BiomeBrain/BixbyBridge_01`. Let the Resource
   Browser scan.
2. Open the six `.emat` files in `Data`. They are hand-written: check that each
   loads without an error in the log, and that its GUID is the one in its `.meta`
   (`B1B5B7A1C0DE0001` to `0006`).
3. Open the three `.et.meta` files' prefabs. The class name
   `EntityTemplateResourceClass` in the `.meta` is not proven. If Workbench
   rejects it, let it register the prefab again **and keep the GUIDs
   `B1B5B7A1C0DE0011` to `0013`**: `bridges.csv` names them.
4. Register and import the three FBX files as models. Workbench makes
   `BB_BixbyBridge_01_{South,Arch,North}.xob` and `.xob.meta`: these six files
   cannot be written by hand.
5. In each model check: four levels of detail; two colliders with the layer
   presets Building and FireView (set them in the import settings if they came in
   empty); concrete and asphalt game materials on the colliders; every slot on
   its `BB_Bixby_*` material.
6. Copy the six files back to
   `enfusion/addon/Assets/Structures/BiomeBrain/BixbyBridge_01` and run
   `python assets/bixby/write_resources.py`. It writes the models' GUIDs into the
   prefabs and must print `models in place: True`. That turns the model on.
7. Export a window with the bridge again. `objects/bridges.csv` must hold three
   `BB_BixbyBridge_01` rows and no pier for Bixby. Build it.
8. Look: the arch spans the creek and both ends curve toward the sea (if one
   bends inland the model is mirrored); no step where Highway 1 meets the deck;
   no tower or column foot in the air; no double road surface.
9. Try: drive across both ways, walk across and lean on the railing, shoot
   through a railing opening and at a rib, walk under the arch, send an AI
   vehicle across (the prefabs carry a `RoadNetworkBridgeComponent` whose points
   follow the deck).
10. Then tune by eye: concrete colour and streaks in `write_resources.py`, and
    the distances at which the levels change.

## Not modelled

The stone wall beside the south abutment, the retrofit's small parts, the
deck's tilt in the curves. The streaks on the concrete are generic.
