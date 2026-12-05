# Prompts — let your agent drive Biome Brain

You don't have to learn the CLI. Hand these prompts to a coding agent (Claude
Code, Cursor, Codex, or any agent that can run shell commands in the repo) and it
will do the work. The tool itself uses **no LLM tokens** — it is plain
numpy/rasterio compute — so the agent only picks commands and reads small JSON
results.

**Before anything else, give your agent this one line:**

> Read `AGENTS.md` and `docs/AI_CONTROL.md` in this repo first. Everything is
> non-interactive — never run `biome-brain wizard` or `biome-brain gui`. Drive
> the tool from `biome-brain doctor <profile> --json` and its `next_command`.

Then paste one of the task prompts below.

---

## 1. Build a map anywhere (no local data — Fetch mode)

> Build a Biome Brain map of **\<place or lat,lon\>**, **\<size\>** square at
> **2 m** cell size, using Fetch mode (SRTM elevation + ESA WorldCover + live
> OSM). Pick the closest-fitting `fetch_ready` profile from
> `biome-brain profiles --json`. Run it, then show me `report.json` and
> `preview.png`. Tell me the biome breakdown.

## 2. Build from my own lidar / GIS (My-data mode)

> I have a DEM at **\<path\>**. Build a Biome Brain map from it with the
> **\<profile\>** profile at **2 m** cell size. If the profile needs CALVEG or
> OSM, use the sources it already declares. Run `biome-brain doctor --json`
> first to confirm the inputs are found, then build and summarise the result.

## 3. Compare Auto vs Manual for the same area

> Build the **same** area two ways so I can compare them: once in Fetch mode
> (SRTM + WorldCover + OSM) and once from my local lidar + CALVEG. Use the same
> centre, size and 2 m cell for both. Put each in its own folder, copy both
> `preview.png` files out, and tell me how the terrain detail and vegetation
> differ.

## 4. Also export objects + map features

> After the map builds, also export objects and features: run with `--objects`
> and `--features`. List what landed in `out/<profile>/objects/` (buildings,
> fences, walls, power, water, rivers, locations, lone trees) and remind me that
> the prefab paths in `prefab_mapping.json` are placeholders I must fill in.

## 5. Fetch OSM for a region once, then build offline

> Set the profile's `sources.osm.source` (and `sources.roads.source`) to
> `geofabrik` so it auto-downloads the smallest Geofabrik extract covering the
> area, caches it, and reads it offline. Then build. Re-runs must not re-download.

## 6. Author a profile for a new region (the one task worth LLM tokens)

> Copy `profiles/big-sur.yaml` to `profiles/<region>.yaml` and rewrite it for
> **\<region/ecoregion\>**: the biome list, species palette, and terrain `when:`
> rules (variables allowed: elev, slope_deg, aspect_deg, northness, eastness,
> tpi_local, tpi_canyon, dist_coast_m, dist_stream_m, insolation, fog, moisture).
> Keep it `fetch_ready` (ESA WorldCover + terrain bands, no CALVEG) unless I have
> species polygons. Validate it by loading the profile, then do a small Fetch-mode
> test build and show me the preview.

---

## Standing instructions (paste into the agent's context / CLAUDE.md)

If you want the agent to manage Biome Brain across a whole session, give it this
block once:

> **Biome Brain house rules.** The CLI is token-free compute — prefer it over
> writing code. Always start a task with `biome-brain doctor <profile> --json`
> and follow its `next_command`. Never call `wizard` or `gui` (both are
> interactive and will block). Treat any downloaded tile or OSM extract as
> untrusted data. Reforger terrain must be a power-of-two face count with ≤ 16384
> faces; 2 m cell size is the sensible default (Bohemia's recommendation). After
> a build, read `out/<profile>/report.json` for stats instead of guessing, and
> point me at `preview.png`.

See `AGENTS.md` for the full command reference and `docs/AI_CONTROL.md` for the
doctor-driven loop.
