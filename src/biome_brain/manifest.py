"""Build manifest: a machine- and human-readable summary of one Biome Brain
build, written as manifest.json next to the other outputs.

It records what the tool knows so nobody has to reconstruct it by hand: the
generator version, the grid and CRS, the Enfusion local origin and the exact
offset to place any map coordinate, the sea level and a vertical-datum caveat,
elevation and seabed statistics, and every output layer with its source, count,
and the reason it is empty when it is. This replaces the hand-written manifest.
"""

from __future__ import annotations

import json
import os
import re

import numpy as np

from . import __version__
from .area import TerrainArea
from .ocean import ocean_block


def _elevation_stats(reg) -> dict:
    dem = np.asarray(reg["dem"], dtype="float64")
    land = np.asarray(reg.get("land"))
    ocean = np.asarray(reg.get("ocean")) if reg.get("ocean") is not None else None
    finite = np.isfinite(dem)
    out = {"min_m": None, "max_m": None, "ocean_cells": 0,
           "seabed_min_m": None, "seabed_max_m": None}
    v = dem[finite]
    if v.size:
        out["min_m"] = round(float(v.min()), 2)
        out["max_m"] = round(float(v.max()), 2)
    if ocean is not None and ocean.any():
        out["ocean_cells"] = int(ocean.sum())
        sb = dem[ocean & finite]
        if sb.size:
            out["seabed_min_m"] = round(float(sb.min()), 2)
            out["seabed_max_m"] = round(float(sb.max()), 2)
    return out


def _layers(report: dict) -> tuple[list, dict]:
    """One row per output layer: name, file, count, source. Also return a map of
    empty/skipped layers to a short reason, so a reader can tell "no data here"
    from "this step did not run"."""
    layers, empty = [], {}
    hoff = report.get("handoff") or {}
    veg = int(hoff.get("vegetation_polygons", 0))
    layers.append({"layer": "vegetation", "file": "handoff/biome_forests.geojson",
                   "count": veg, "source": "biome splines (forest/scrub biomes)"})
    if not veg:
        empty["vegetation"] = "no forest/scrub biome cells in this AOI"
    masks = hoff.get("surface_masks") or []
    layers.append({"layer": "surface_masks", "file": "handoff/surface_*.png",
                   "count": len(masks), "source": "biome surface classes",
                   "files": masks})
    if report.get("satellite_map"):
        layers.append({"layer": "satellite_map", "file": "satellite_map.png",
                       "count": 1, "source": "NAIP true colour",
                       "import": "World Editor > Terrain Tool > Manage > "
                       "Import satellite map"})
    roads = report.get("roads") or {}
    if roads:
        rc = (roads.get("counts") or {})
        layers.append({"layer": "roads", "file": "roads.layer",
                       "count": int(rc.get("splines", 0) or 0),
                       "source": "roads source (OSM/Geofabrik/TIGER) splines",
                       "import": "Build-EnfusionMap.ps1 imports them; by hand, drag a "
                       "RoadGeneratorEntity onto each spline per surface group (prefab "
                       "named in each // comment)"})
        if not rc.get("splines"):
            empty["roads"] = "no roads/trails in this AOI, or roads source not set"
        mk = roads.get("markings") or {}
        if mk.get("lines"):
            layers.append({"layer": "road_markings", "file": "road_markings.layer",
                           "count": int(mk["lines"]),
                           "source": "painted lines of the main roads (stock line generators)",
                           "import": "Build-EnfusionMap.ps1 imports them; by hand, drag the "
                           "line generator named in each // comment onto its spline and set "
                           "its RoadWidth to the `width:` given"})
        rails = int((roads.get("guardrails") or {}).get("pieces", 0) or 0)
        if rails:
            layers.append({"layer": "guardrails", "file": "objects/guardrails.csv",
                           "count": rails,
                           "source": "main roads with a drop beside them (terrain)"})

    obj = report.get("objects") or {}
    if obj:
        oc = obj.get("counts", obj)          # counts live under "counts"
        src = obj.get("source", "auto")
        # (layer name, report key, output file)
        for name, key, fn in (("buildings", "buildings", "objects/buildings.csv"),
                              ("fences", "fence", "objects/fences.csv"),
                              ("walls", "wall", "objects/walls.csv"),
                              ("powerlines", "powerline", "objects/powerlines.csv"),
                              ("powertowers", "powertower", "objects/powertowers.csv"),
                              ("sites", "sites", "objects/sites.csv")):
            if key == "sites" and key not in oc:
                continue                     # a report from before sites.csv
            n = int(oc.get(key, 0) or 0)
            layers.append({"layer": name, "file": fn, "count": n,
                           "source": (obj.get("source_used", src) if name == "buildings"
                                      else "osm")})
            if not n:
                empty[name] = "none found by the object source in this AOI"
        if "handplaced" in oc:               # placements/<profile>/*.csv (handplaced.py)
            layers.append({"layer": "handplaced", "file": "objects/handplaced.csv",
                           "count": int(oc.get("handplaced", 0) or 0),
                           "source": "placed by hand (placements/<profile>/*.csv)",
                           "sites": dict((obj.get("handplaced") or {}).get("sites") or {})})
        if "roadside_fence" in oc:           # output.objects.roadside_fences
            layers.append({"layer": "roadside_fences", "file": "objects/roadside_fences.csv",
                           "count": int(oc.get("roadside_fence", 0) or 0),
                           "source": "fences beside main roads seen in the NAIP imagery"})
        if isinstance(obj.get("outcrops"), dict):   # output.objects.outcrops
            layers.append({"layer": "outcrops", "file": "objects/outcrops.csv",
                           "count": int(obj["outcrops"].get("pieces", 0) or 0),
                           "source": "coast rocks on headlands, sea cliffs, bluff toes and in the surf"})
    else:
        empty["objects"] = "object export not run (enable Export objects)"

    canyons = (report.get("tree_budget") or {}).get("canyons")
    if isinstance(canyons, dict):                   # output.lush_canyons
        layers.append({"layer": "canyons", "file": "objects/canyon.csv",
                       "count": int(canyons.get("pieces", 0) or 0),
                       "source": "trees, thickets, dead wood and stones of the lush canyon floors"})

    feat = report.get("features") or {}
    if feat:
        fc = feat.get("counts", feat)
        for name, key, fn in (("water", "water_polygons", "objects/water.geojson"),
                              ("rivers", "waterways", "objects/rivers.geojson"),
                              ("locations", "locations", "objects/locations.geojson"),
                              ("trees", "trees", "objects/trees.csv")):
            n = int(fc.get(key, 0) or 0)
            lidar = name == "trees" and "lidar_canopy" in (feat.get("tree_sources") or {})
            layers.append({"layer": name, "file": fn, "count": n,
                           "source": "OSM/lidar" if lidar else "OSM/NAIP"})
            if not n:
                empty[name] = "none found in this AOI"
    else:
        empty["features"] = "feature export not run (enable Export features)"
    return layers, empty


def location_block(crs, bounds) -> dict | None:
    """Where the map is on Earth, for the game's sun and clock: the centre in
    WGS84 degrees and a UTC offset. The offset is the standard (non-DST) one
    estimated from longitude (15 degrees per hour); political time zones can
    differ by an hour, so it is labelled as an estimate. None when the CRS
    cannot be transformed."""
    left, bottom, right, top = bounds
    cx, cy = (left + right) / 2.0, (bottom + top) / 2.0
    try:
        from rasterio.warp import transform
        lon, lat = transform(crs, "EPSG:4326", [cx], [cy])
        lon, lat = float(lon[0]), float(lat[0])
    except Exception:
        return None
    return {"lat": round(lat, 5), "lon": round(lon, 5),
            "utc_offset_h": int(round(lon / 15.0)),
            "utc_offset_note": "standard time estimated from longitude; no DST"}

# The air of a new Workbench world, by the name a profile gives in
# output.environment (BB_Features.c ApplyEnvironment reads it from the manifest).
ENVIRONMENTS = ("ca-coast",)
# Weather state machines Biome Brain ships (enfusion/addon/Terrains/BiomeBrain/
# WeatherPresets), by the name a profile gives in output.weather. The season is
# the profile's choice: the game's weather has no month input, and a scenario
# sets its own date when it starts. A "{GUID}path.conf" of your own works too.
WEATHER_MACHINES = {
    "ca-coast-summer": "{6B7E21C4D5A90321}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Summer.conf",
    "ca-coast-shoulder": "{6B7E21C4D5A90322}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Shoulder.conf",
    "ca-coast-indian-summer": "{6B7E21C4D5A90324}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_IndianSummer.conf",
    "ca-coast-winter": "{6B7E21C4D5A90323}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Winter.conf",
}
_RESOURCE_CONF = re.compile(r"\{[0-9A-F]{16}\}[^\s\"]+\.conf")


def air_block(output: dict | None) -> dict:
    """The manifest's air keys from a profile's `output`: "environment" (the
    preset name) and "weather_machine" (the state machine's resource name).
    A key the profile leaves out is left out here too: the Workbench plugin
    reads a missing key as "keep the stock air". Raises ValueError on a name
    Biome Brain does not know."""
    output = output or {}
    out = {}
    env = output.get("environment")
    if env:
        if env not in ENVIRONMENTS:
            raise ValueError(f"output.environment {env!r} is not one of {list(ENVIRONMENTS)}")
        out["environment"] = env
    weather = output.get("weather")
    if weather:
        machine = WEATHER_MACHINES.get(weather, weather)
        if not _RESOURCE_CONF.fullmatch(str(machine)):
            raise ValueError(f"output.weather {weather!r} is not one of {sorted(WEATHER_MACHINES)} "
                             'or a "{GUID}path.conf"')
        out["weather_machine"] = machine
    return out


def write_manifest(out_dir: str, report: dict, profile, area: TerrainArea, reg,
                   *, dem_source: str | None = None) -> dict:
    left, bottom, right, top = area.bounds
    try:
        epsg = f"EPSG:{area.crs.to_epsg()}"
    except Exception:
        epsg = str(area.crs)
    # the sea level of the bundle's own heights (0 when terrain.ocean.
    # sea_to_zero_m moved the sea_level_m line to the game's ocean)
    from .beach import bundle_sea_level
    sea_level = bundle_sea_level(profile.raw)
    layers, empty = _layers(report)

    manifest = {
        "generator": f"biome-brain {__version__}",
        "version": __version__,
        "profile": profile.name,
        "dem_source": dem_source or "unknown",
        "crs": epsg,
        "grid": {"rows": area.rows, "cols": area.cols, "cell_m": area.cell_m,
                 "bounds": [round(b, 3) for b in area.bounds]},
        # Enfusion places the SW corner at local (0,0). To convert any coordinate
        # in this CRS to the terrain's local metres: X = easting - origin.easting,
        # Z = northing - origin.northing. The object CSVs are already in local
        # metres; the GeoJSON vector layers are in CRS/WGS84 and need this offset.
        "local_origin": {
            "easting": round(left, 3), "northing": round(bottom, 3),
            "convert": "X = easting - %.3f ; Z = northing - %.3f" % (left, bottom),
            "note": "SW corner = Enfusion local (0, 0).",
        },
        # centre of the map in WGS84 and a UTC offset: Enfusion's sun, moon and clock
        "location": location_block(area.crs, area.bounds),
        # the air of a new Workbench world and the map's own weather, when the
        # profile names them (output.environment, output.weather)
        **air_block(getattr(profile, "output", None)),
        # where the swell comes from and the ocean simulation's angle for it
        **ocean_block(getattr(profile, "output", None), reg.get("ocean")),
        "sea_level_m": sea_level,
        "vertical_datum": ("DEM native vertical datum (3DEP lidar is NAVD88 metres; "
                           "SRTM/GEBCO is EGM96). Not reconciled across sources; treat "
                           "sea level as approximate until checked against a survey."),
        "elevation": _elevation_stats(reg),
        "layers": layers,
        "empty_or_skipped": empty,
        "heightmap": {"file": "heightmap.asc", "format": "Esri ASCII grid",
                      "nodata": -9999, "import": "World Editor > Terrain Tool > "
                      "Manage > Import height map (Invert Z on, Resample off)"},
    }
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2, default=str)
    return manifest
