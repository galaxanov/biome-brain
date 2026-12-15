# Driving Biome Brain from an agent (token-light)

Biome Brain is a plain CLI. Running it costs **no LLM tokens**. It is numpy /
rasterio / scipy compute. An agent's only job is to pick the command and read a
small JSON result. This page is the contract for that. It shows how to avoid
spending tokens or hitting an interactive prompt.

## Golden rules for agents

1. **Never call `wizard`.** It is interactive and will block. It also refuses to
   start without a TTY. Use `doctor` + explicit commands instead.
2. **Start with `doctor --json`.** It reports what the profile has, what it
   needs, and the exact `next_command` to run. Drive the tool off that field.
3. **Everything is non-interactive.** No command prompts for input. Exit code 0
   = success, non-zero = failure.
4. **Re-runs are cheap and resumable.** OSM fetches cache per block. A re-run
   skips what is already downloaded.

## The one call that tells you what to do

```
biome-brain doctor profiles/<map>.yaml --json
```

Returns (abridged):

```json
{
  "profile": "big-sur",
  "checks": {
    "dem_tiles":  {"present": true, "count": 20},
    "aoi":        {"present": true, "size_m": [39936, 39936],
                   "faces": [19968, 19968], "enfusion_legal": true},
    "calveg":     {"present": true},
    "osm":        {"configured": true},
    "imagery":    {"enabled": false},
    "output_full":{"present": false}
  },
  "warnings": [],
  "next_command": "biome-brain run-full profiles/big-sur.yaml",
  "next_reason": "Lidar + AOI ready; the full 1 m map has not been built."
}
```

An agent loop is just: run `doctor --json` → run `next_command` → repeat until
`next_command` is `null`.

## Command surface (all non-interactive)

| Command | Tokens | What it does |
|---|---|---|
| `doctor <profile> [--json]` | 0 | Inventory + `next_command`. |
| `fetch <profile> --dest DIR` | 0 | Download DEM / bathy tiles for the AOI (over 20 MB: needs `--allow-downloads`, else exit 77; `--dry-run` lists sizes). |
| `build-dem --land .. --bathy .. --out ..` | 0 | Fuse land + seabed into one DEM. |
| `run <profile>` | 0 | Window pipeline (one DEM). |
| `run-full <profile>` | 0 | Tiled full-map run over the AOI (`--bundle` also writes the bundle). |
| `bundle-full <profile>` | 0 | Enfusion bundle for a big map from its `run-full` output. |
| `enfusion <bundle> [--write]` | 0 | Import sheet; `--write` rewrites `ENFUSION_IMPORT.md` + `handoff/vegetation_outlines.txt` (lidar bundle: its lone trees too, and `--scattered N`; refused without lidar). |
| `trees <bundle>` | 0 | Place a built bundle's lone trees again and rescale its forests (lidar crowns, else NAIP; off roads; `--scattered N`, `none` for no limit, default what the bundle was built with). |
| `profiles [--json]` | 0 | List the presets. |
| `inspect <path>` | 0 | Report a raster/vector's CRS/res/bounds. |
| `wizard` | 0 | **Humans only. Do not call from an agent.** |
| `gui` | 0 | **Humans only.** Local web panel over the same commands. |

## Python API (import, don't shell out)

```python
from biome_brain.profile import load_profile
from biome_brain.doctor import inventory
from biome_brain.tiling import run_full

prof = load_profile("profiles/big-sur.yaml")
state = inventory(prof)                 # dict, same as doctor --json
if not state["checks"]["output_full"]["present"]:
    run_full(prof, out_root="out")      # returns 0 on success
```

`inventory()` returns the report as a dict (no printing). `run_full` /
`run_pipeline` return an int exit code and write their outputs to
`out/<profile>[_full]/`. Read `report.json` there for stats. No model needed.

## When tokens *are* worth spending

Only one task benefits from an LLM: **authoring a profile for a brand-new
region** (biome list, species, terrain `when:` rules). Copy `big-sur.yaml` and
edit it. The 21 CWHR biomes and rules are reusable across California. Everything
after that is free CLI compute.
