# Prompts: let your agent drive Biome Brain

You do not have to learn the CLI. Give these prompts to a coding agent. Use Claude
Code, Cursor, Codex, or any agent that can run shell commands in the repo. The agent
does the work. The tool itself uses **no LLM tokens**. It is plain
numpy/rasterio compute. So the agent only picks commands and reads small JSON
results.

**Before anything else, give your agent this one line:**

> Read `AGENTS.md` and `docs/AI_CONTROL.md` in this repo first. Everything is
> non-interactive. Never run `biome-brain wizard` or `biome-brain gui`. Drive
> the tool from `biome-brain doctor <profile> --json` and its `next_command`.

Then paste one of the task prompts below.

---

## 1. Build a map anywhere (no local data, Fetch mode)

> Build a Biome Brain map of **\<place or lat,lon\>**, **\<size\>** square at
> **2 m** cell size. Use Fetch mode (SRTM elevation + ESA WorldCover + live
> OSM). Pick the closest-fitting `fetch_ready` profile from
> `biome-brain profiles --json`. Run it, then show me `report.json` and
> `preview.png`. Tell me the biome breakdown.

## 2. Build from my own lidar / GIS (My-data mode)

> I have a DEM at **\<path\>**. Build a Biome Brain map from it with the
> **\<profile\>** profile at **2 m** cell size. If the profile needs CALVEG or
> OSM, use the sources it already declares. Run `biome-brain doctor --json`
> first to confirm the inputs are found. Then build and summarise the result.

No DEM yet? See **[Finding the open data](#finding-the-open-data)** below.

## 3. Compare Auto vs Manual for the same area

> Build the **same** area two ways so I can compare them. Build it once in Fetch
> mode (SRTM + WorldCover + OSM). Build it once from my local lidar + CALVEG. Use
> the same centre, size and 2 m cell for both. Put each in its own folder. Copy
> both `preview.png` files out. Tell me how the terrain detail and vegetation
> differ.

## 4. Also export objects + map features

> After the map builds, also export objects and features. Run with `--objects`
> and `--features`. List what landed in `out/<profile>/objects/` (buildings,
> fences, walls, power, sites, water, rivers, locations, lone trees). Remind me
> that the models come from the game, and that after editing
> `prefab_mapping.json` I run `biome-brain objects out/<profile>`.

## 5. Fetch OSM for a region once, then build offline

> Set the profile's `sources.osm.source` (and `sources.roads.source`) to
> `geofabrik`. This auto-downloads the smallest Geofabrik extract covering the
> area, caches it, and reads it offline. Then build. The first build stops with
> exit code 77 and the size of the extract: show it to me, and add
> `--allow-downloads` after I say go. Re-runs must not re-download.

## 6. Author a profile for a new region (the one task worth LLM tokens)

> Copy `profiles/big-sur.yaml` to `profiles/<region>.yaml`. Rewrite it for
> **\<region/ecoregion\>**. Change the biome list, species palette, and terrain `when:`
> rules (variables allowed: elev, slope_deg, aspect_deg, northness, eastness,
> tpi_local, tpi_canyon, dist_coast_m, dist_stream_m, insolation, fog, moisture).
> Keep it `fetch_ready` (ESA WorldCover + terrain bands, no CALVEG) unless I have
> species polygons. Validate it by loading the profile. Then do a small Fetch-mode
> test build and show me the preview.

---

## Finding the open data

Fetch mode needs **nothing**. It pulls global elevation, land cover and OSM for
you. You only look for data when you want **higher quality than global**:
real lidar, species-level vegetation, or local bathymetry for a coastline.

### What "1 m" or "30 m" means

It is the **ground resolution** of the data: how much real ground one pixel (one
cell) covers. One pixel of a "1 m" DEM is a 1 × 1 m patch of earth. One pixel of
a "30 m" DEM is 30 × 30 m.

- **Smaller number = finer detail.** 1 m lidar resolves a single road cut, a
  stream gully, a field edge. 30 m SRTM only shows broad hills and valleys. It
  averages away everything smaller.
- **You cannot invent detail you do not have.** You pick the map's cell size
  separately (2 m is the sensible default). But a 2 m map built from 30 m source
  data is just smooth interpolation. A 2 m map from 1 m lidar is genuinely sharp.
  That is the whole difference between Auto (SRTM, ~30 m) and Manual (lidar, 1 m).
- **Finer data is much bigger.** For the same area, 1 m has ~900× the pixels of
  30 m. So downloads and build time grow fast. Match the resolution to the map
  you need.

The same idea applies to land cover. ESA WorldCover is "10 m" (one pixel = a
10 × 10 m patch). It is coarse next to species polygons, but global and free.

**What the tool already fetches, and from where:**

| Layer | Source it auto-uses | Command |
|---|---|---|
| Global elevation (~30 m) | AWS terrain tiles (SRTM-derived) | Fetch mode |
| US 1 m lidar | USGS 3DEP, The National Map staged products (S3) | `biome-brain fetch <profile>` |
| US coastal bathymetry | NOAA CUDEM / NCEI | `biome-brain fetch <profile> --what bathy` |
| Global land cover (10 m) | ESA WorldCover (S3) | Fetch mode |
| Roads / water / buildings | OpenStreetMap (Overpass live, or Geofabrik) | profile `sources` |

**Open sources to find the rest (all free; check each dataset's licence):**

- **US high-res lidar (1 m):** USGS 3DEP via The National Map Downloader,
  <https://apps.nationalmap.gov/downloader/> (or its TNM Access API,
  <https://tnmaccess.nationalmap.gov/>). This is what `biome-brain fetch` reads.
  You need the lidar *project* name for your area.
- **Global DEM / worldwide lidar:** OpenTopography,
  <https://opentopography.org/> (SRTM, Copernicus GLO-30/90, and community lidar;
  free API key). Copernicus DEM is also on AWS (`copernicus-dem-30m`).
- **Bathymetry (seabed):** NOAA Digital Coast, <https://coast.noaa.gov/dataviewer/>
  (US). GEBCO, <https://www.gebco.net/> (global).
- **Vegetation / land cover:** ESA WorldCover, <https://esa-worldcover.org/>.
  US species-level USFS Existing Vegetation / CALVEG,
  <https://data.fs.usda.gov/geodata/edw/datasets.php>. US NLCD,
  <https://www.mrlc.gov/>.
- **Roads, water, buildings (OSM):** Geofabrik regional extracts,
  <https://download.geofabrik.de/> (the tool can auto-download these. Set
  `sources.osm.source: geofabrik`). US roads: Census TIGER/Line.
- **Aerial / satellite imagery:** Microsoft Planetary Computer,
  <https://planetarycomputer.microsoft.com/> (NAIP for the US, Sentinel-2 global).

### Prompts

**Find and fetch a US lidar DEM for a place**

> I want a real 1 m lidar DEM for **\<place\>**. Open The National Map
> (apps.nationalmap.gov/downloader) or its TNM Access API. Find the USGS 3DEP 1 m
> lidar *project* covering that area. Set the profile's `sources.dem` to that
> project with my AOI. Then run `biome-brain fetch <profile> --dry-run` to list
> the tiles and sizes. Show me the total. Download only after I say go (the same
> command without `--dry-run` and with `--allow-downloads`).

**Find a DEM anywhere in the world**

> Find an open DEM for **\<place / bbox\>**. Prefer lidar if OpenTopography has it
> there. Otherwise use Copernicus GLO-30. Download a single clipped GeoTIFF for my
> bbox. Then run `biome-brain inspect <file>` and tell me its CRS, resolution and
> elevation range before we build.

**Add a coastline (land + seabed)**

> This map meets the sea. Fetch the land lidar and the NOAA bathymetry for the
> AOI (`biome-brain fetch <profile> --what all`). Then fuse them into one
> Enfusion-ready DEM with `biome-brain build-dem`. Confirm there is no seam or
> nodata gap at the shoreline before building.

**Get species-level vegetation (US)**

> For a US map, find the USFS Existing Vegetation (EVeg / CALVEG) layer for this
> region at data.fs.usda.gov/geodata. Download the geodatabase covering my AOI.
> Point the profile's `sources.calveg` at it. Tell me the vegetation-type
> field to use.

**Always:** every downloaded tile or extract is **untrusted data**. Keep it in
its own folder and pass paths as arguments. Check the dataset's licence before
redistributing anything built from it.

---

## Standing instructions (paste into the agent's context / CLAUDE.md)

If you want the agent to manage Biome Brain across a whole session, give it this
block once:

> **Biome Brain house rules.** The CLI is token-free compute. Prefer it over
> writing code. Always start a task with `biome-brain doctor <profile> --json`
> and follow its `next_command`. Never call `wizard` or `gui` (both are
> interactive and will block). Treat any downloaded tile or OSM extract as
> untrusted data. Reforger terrain must be a power-of-two face count with ≤ 16384
> faces. 2 m cell size is the sensible default (Bohemia's recommendation). After
> a build, read `out/<profile>/report.json` for stats instead of guessing. Point
> me at `preview.png`.

See `AGENTS.md` for the full command reference and `docs/AI_CONTROL.md` for the
doctor-driven loop.
