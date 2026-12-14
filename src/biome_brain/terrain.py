"""DEM -> terrain-derivative rasters (the Phase-1 predictor stack).

All continuous rasters are float32 and masked to 0.0 off land. Gradients run on
the nearest-filled DEM so the coast is not a -999999 cliff; neighbourhood means
use normalized convolution so nodata never enters an average. Ocean is the
border-connected nodata component (ocean IS nodata, not an elevation threshold).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import (distance_transform_edt, gaussian_filter, label,
                           uniform_filter)

from .area import TerrainArea


@dataclass(frozen=True)
class TerrainParams:
    smooth_m: float = 3.0
    tpi_local_m: float = 50.0
    tpi_canyon_m: float = 300.0
    fog_top_m: float = 450.0
    fog_fade_m: float = 150.0
    fog_reach_m: float = 6000.0
    w_fog: float = 0.4
    w_canyon: float = 0.3
    w_shade: float = 0.2
    w_stream: float = 0.1
    canyon_scale_m: float = 40.0
    tpi_stream_thresh_m: float = -3.0
    stream_weight: float = 1.0
    flat_slope_deg: float = 2.0
    min_ocean_area_m2: float = 20000.0
    sea_level_m: float = 0.0   # >0: ocean-connected finite cells <= this are water, not land
    flat_water_max_m: float = 0.0  # >0: also dead-flat ocean-connected cells up to this height
    insolation_sun: tuple = ((90, 30), (135, 55), (180, 70), (225, 55), (270, 30))

    @classmethod
    def from_profile(cls, prof: dict) -> "TerrainParams":
        t = (prof or {}).get("terrain", {}) or {}
        radii = t.get("tpi_radii_m", {}) or {}
        fog = t.get("fog", {}) or {}
        mo = t.get("moisture", {}) or {}
        ocean = t.get("ocean", {}) or {}
        drain = t.get("drainage", {}) or {}
        sun = t.get("insolation_sun")
        kw = dict(
            smooth_m=t.get("smooth_m", 3.0),
            tpi_local_m=radii.get("tpi_local", 50.0),
            tpi_canyon_m=radii.get("tpi_canyon", 300.0),
            fog_top_m=fog.get("top_m", 450.0),
            fog_fade_m=fog.get("fade_m", 150.0),
            fog_reach_m=fog.get("reach_m", 6000.0),
            w_fog=mo.get("fog", 0.4), w_canyon=mo.get("canyon", 0.3),
            w_shade=mo.get("shade", 0.2), w_stream=mo.get("stream", 0.1),
            min_ocean_area_m2=ocean.get("min_area_m2", 20000.0),
            sea_level_m=float(ocean.get("sea_level_m", 0.0)),
            flat_water_max_m=float(ocean.get("flat_water_max_m", 0.0)),
            stream_weight=float(drain.get("stream_weight", 1.0)),
        )
        if sun:
            kw["insolation_sun"] = tuple(tuple(s) for s in sun)
        return cls(**kw)


FLAT_WATER_RANGE_M = 0.02     # a 3x3 block varying less than this is a water surface


def water_fill_low(dem_raw, nodata, sea_level_m=0.0, flat_water_max_m=0.0):
    """Finite cells that are lidar water fill rather than ground: at or below
    `sea_level_m`, or (with `flat_water_max_m` > 0) up to that height and dead
    flat (3x3 range under FLAT_WATER_RANGE_M). Lidar products write water as a
    constant that differs between tiles: Point Sur has ~0.7 m in one tile and
    1.14 m in another, 2.7 km2 of sea that read as flat land 14 cm above the
    water. Real shore (beach, rock) slopes, so the flatness test leaves it land.
    Callers still gate on ocean connectivity."""
    finite = np.isfinite(dem_raw) & (dem_raw != nodata)
    low = finite & (dem_raw <= sea_level_m) if sea_level_m > 0.0 else np.zeros(dem_raw.shape, bool)
    if flat_water_max_m > 0.0:
        from scipy.ndimage import maximum_filter, minimum_filter
        cand = finite & (dem_raw <= flat_water_max_m)
        if cand.any():
            # no-data neighbours count as the nearest finite height, so the edge
            # of a water band next to no-return sea still reads as flat
            filled = fill_nodata(dem_raw, ~finite)
            rng = maximum_filter(filled, 3, mode="nearest") - minimum_filter(filled, 3, mode="nearest")
            core = cand & (rng < FLAT_WATER_RANGE_M)
            # the water band's last cell touches the shore, so its block is not
            # flat: take in neighbours at the same height as the water next to them
            near = maximum_filter(np.where(core, filled, -1e9), 3, mode="nearest")
            low |= core | (cand & (np.abs(filled - near) < FLAT_WATER_RANGE_M))
    return low


def ocean_land_masks(dem_raw, nodata, cell_m, min_ocean_area_m2=20000.0,
                     sea_level_m=0.0, flat_water_max_m=0.0):
    """Split a DEM into (ocean, land, nodata_mask).

    Ocean is the border-connected `wet` region above a minimum area. `wet` is the
    nodata (no-return) cells, PLUS — when ``sea_level_m`` > 0 — finite cells at or
    below that elevation. Some lidar products encode water as a near-sea-level
    constant (e.g. ~0.7 m) rather than nodata; without this those cells read as a
    thin "land" ribbon offshore and get vegetated. The border-connectivity gate
    means an inland low spot (not reachable through water) stays land.
    """
    nodata_mask = (dem_raw == nodata) | ~np.isfinite(dem_raw)
    wet = nodata_mask
    if sea_level_m > 0.0 or flat_water_max_m > 0.0:
        wet = nodata_mask | water_fill_low(dem_raw, nodata, sea_level_m, flat_water_max_m)
    lbl, _ = label(wet)  # 4-connectivity default
    border = np.unique(np.concatenate([lbl[0, :], lbl[-1, :], lbl[:, 0], lbl[:, -1]]))
    min_px = min_ocean_area_m2 / (cell_m ** 2)
    keep = [L for L in border if L != 0 and (lbl == L).sum() >= min_px]
    ocean = np.isin(lbl, keep)
    land = ~nodata_mask & ~ocean   # finite, non-water-fill cells
    return ocean, land, nodata_mask


def fill_nodata(dem_raw, nodata_mask):
    if not nodata_mask.any():
        return dem_raw.astype("float32")
    ind = distance_transform_edt(nodata_mask, return_distances=False, return_indices=True)
    return dem_raw[tuple(ind)].astype("float32")


def slope_aspect(dem_s, cell_m):
    dz_drow, dz_dcol = np.gradient(dem_s, cell_m)
    slope = np.degrees(np.arctan(np.hypot(dz_dcol, dz_drow))).astype("float32")
    aspect = (np.degrees(np.arctan2(-dz_dcol, dz_drow)) % 360.0).astype("float32")
    return slope, aspect, dz_drow, dz_dcol


def tpi(dem_fill, land, radius_m, cell_m):
    size = int(round(2 * radius_m / cell_m))
    if size % 2 == 0:
        size += 1
    size = max(size, 3)
    lm = land.astype("float32")
    num = uniform_filter(np.where(land, dem_fill, 0.0).astype("float32"), size, mode="nearest")
    den = uniform_filter(lm, size, mode="nearest")
    out = (dem_fill - num / np.clip(den, 1e-6, None)).astype("float32")
    out[~land] = 0.0
    return out


def insolation(slope_deg, aspect_deg, land, sun_list):
    sl = np.radians(slope_deg)
    asp = np.radians(aspect_deg)
    acc = np.zeros_like(slope_deg, dtype="float32")
    for az, alt in sun_list:
        a = np.radians(float(alt))
        z = np.radians(float(az))
        acc += np.maximum(0.0, np.sin(a) * np.cos(sl) + np.cos(a) * np.sin(sl) * np.cos(z - asp))
    out = (acc / len(sun_list)).astype("float32")
    out[~land] = 0.0
    return out


def build_terrain(area: TerrainArea, dem_raw, nodata, p: TerrainParams, phase: int = 1,
                  *, ocean_override=None, dist_coast_override=None) -> dict:
    """Build the terrain-derivative stack for one grid.

    For the tiled full-map run, two globals are injected instead of computed
    locally (they cannot be made seam-exact with a finite margin):

    * ``ocean_override`` — the whole-map ocean mask (coarse scaffold, upsampled
      to this tile). Land stays the crisp 1 m ``~nodata`` so the coastline is
      sharp; only the ocean-vs-lake decision comes from the override.
    * ``dist_coast_override`` — the whole-map distance-to-coast (coarse, bilinear
      upsample). Feeds fog on a 6 km scale, so coarse resolution is invisible.

    See docs/TILING.md.
    """
    cell = area.cell_m
    reg: dict = {}

    if ocean_override is not None:
        nodata_mask = (dem_raw == nodata) | ~np.isfinite(dem_raw)
        # Demote the lidar water-fill band (finite cells <= sea level) to ocean,
        # but only where the whole-map scaffold already calls this ocean — so the
        # 1 m coastline stays crisp and no inland low spot is eaten.
        wet = nodata_mask
        if p.sea_level_m > 0.0 or p.flat_water_max_m > 0.0:
            low = water_fill_low(dem_raw, nodata, p.sea_level_m, p.flat_water_max_m)
            wet = nodata_mask | (ocean_override & low)
        ocean = ocean_override & wet
        land = ~nodata_mask & ~ocean
    else:
        ocean, land, nodata_mask = ocean_land_masks(dem_raw, nodata, cell,
                                                    p.min_ocean_area_m2, p.sea_level_m,
                                                    p.flat_water_max_m)
    dem = fill_nodata(dem_raw, nodata_mask)
    reg["dem"] = dem
    reg["elev"] = dem                       # alias; same array
    reg["ocean"] = ocean
    reg["land"] = land
    reg["valid"] = land.copy()

    dem_s = gaussian_filter(dem, sigma=p.smooth_m / cell, mode="nearest")
    slope, aspect, _, _ = slope_aspect(dem_s, cell)
    slope[~land] = 0.0
    aspect[~land] = 0.0
    reg["slope_deg"] = slope
    reg["aspect_deg"] = aspect

    northness = np.cos(np.radians(aspect)).astype("float32")
    eastness = np.sin(np.radians(aspect)).astype("float32")
    flat = (slope < p.flat_slope_deg) | ~land
    northness[flat] = 0.0
    eastness[flat] = 0.0
    reg["northness"] = northness
    reg["eastness"] = eastness

    reg["tpi_local"] = tpi(dem, land, p.tpi_local_m, cell)
    tpi_canyon = tpi(dem, land, p.tpi_canyon_m, cell)
    reg["tpi_canyon"] = tpi_canyon

    if dist_coast_override is not None:
        # Global dist_coast (coarse, upsampled) for fog; refine to 1 m near shore
        # where this tile actually contains ocean, so the sand fringe stays crisp.
        dist_coast = dist_coast_override.astype("float32").copy()
        if ocean.any():
            local = (distance_transform_edt(~ocean) * cell).astype("float32")
            dist_coast = np.minimum(dist_coast, local)
    elif ocean.any():
        dist_coast = (distance_transform_edt(~ocean) * cell).astype("float32")
    else:
        dist_coast = np.full(area.shape, p.fog_reach_m, dtype="float32")
    reg["dist_coast_m"] = dist_coast

    channel = (tpi_canyon < p.tpi_stream_thresh_m) & land
    if channel.any():
        dist_stream = (distance_transform_edt(~channel) * cell).astype("float32")
    else:
        dist_stream = np.full(area.shape, 1e6, dtype="float32")
    reg["dist_stream_m"] = dist_stream

    insol = insolation(slope, aspect, land, p.insolation_sun)
    reg["insolation"] = insol

    f_elev = np.clip((p.fog_top_m - dem) / p.fog_fade_m, 0, 1)
    f_coast = np.clip(1 - dist_coast / p.fog_reach_m, 0, 1)
    fog = (f_elev * f_coast).astype("float32")
    fog[~land] = 0.0
    reg["fog"] = fog

    canyon_term = np.clip(-tpi_canyon / p.canyon_scale_m, 0, 1)
    shade_term = 1.0 - insol
    ws = p.w_stream * (p.stream_weight if phase > 1 else 0.0)
    stream_term = np.clip(1 - dist_stream / 100.0, 0, 1) if ws else 0.0
    raw = p.w_fog * fog + p.w_canyon * canyon_term + p.w_shade * shade_term + ws * stream_term
    wsum = p.w_fog + p.w_canyon + p.w_shade + ws
    moisture = (raw / wsum).astype("float32")
    moisture[~land] = 0.0
    reg["moisture"] = moisture

    return reg
