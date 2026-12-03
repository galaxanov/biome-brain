"""ESA WorldCover land-cover loader — the global, no-CALVEG "what grows here" slot.

CALVEG gives species, but only in California. Everywhere else, ESA WorldCover
(10 m, global, free, keyless) is the coarse land-cover source. This loader warps a
WorldCover raster onto the heightmap grid and maps its 11 classes to Biome Brain's
land-cover vocabulary (the same `osm.CLASS_CODE` the OSM slot uses), so it fills
the `osm_code` layer and every biome `candidates: {osm: [...]}` rule applies
unchanged. Terrain arbitration then refines the coarse classes into biomes.

Honest limit: this is BIOME-level, not species. The profile's biome->species mix
supplies species, as it does for CALVEG gaps. A region with a species-level
dataset can add it as a first-class source like CALVEG (see docs/ROADMAP.md).

Get a tile at https://esa-worldcover.org (v100=2020, v200=2021). Categorical, so
it is resampled NEAREST — never interpolated.
"""

from __future__ import annotations

import numpy as np

from .area import TerrainArea
from .osm import CLASS_CODE

# ESA WorldCover class value -> Biome Brain land-cover class name (osm vocab).
# WorldCover v100/v200 legend (same codes both versions).
WORLDCOVER_NAME = {
    10: "forest",      # Tree cover
    20: "scrub",       # Shrubland
    30: "grassland",   # Grassland
    40: "farmland",    # Cropland
    50: "urban",       # Built-up
    60: "bare",        # Bare / sparse vegetation
    70: "bare",        # Snow and ice (no snow class; treat as bare)
    80: "water",       # Permanent water bodies
    90: "wetland",     # Herbaceous wetland
    95: "wetland",     # Mangroves
    100: "heath",      # Moss and lichen (low cover -> heath)
}


def worldcover_grid(area: TerrainArea, path: str):
    """Return a class grid (uint8) on `area`, in osm.CLASS_CODE codes (0 = none).

    Reads `path` (an ESA WorldCover GeoTIFF), reprojects/resamples NEAREST onto the
    heightmap grid, and remaps WorldCover class values to our land-cover codes.
    Unknown source values (e.g. 0/nodata) become 0 (no land cover).
    """
    import os
    import rasterio
    from rasterio.warp import Resampling, reproject
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"WorldCover raster not found: {path}")
    src_vals = np.zeros(area.shape, dtype="uint8")
    with rasterio.open(path) as src:
        reproject(
            source=rasterio.band(src, 1), destination=src_vals,
            src_transform=src.transform, src_crs=src.crs,
            dst_transform=area.transform, dst_crs=area.crs,
            src_nodata=src.nodata, dst_nodata=0, resampling=Resampling.nearest,
        )
    # Remap WorldCover value -> our class code. Build a 0..100 lookup table once.
    lut = np.zeros(101, dtype="uint8")
    for wc_val, name in WORLDCOVER_NAME.items():
        lut[wc_val] = CLASS_CODE[name]
    code = np.where(src_vals <= 100, lut[np.clip(src_vals, 0, 100)], 0).astype("uint8")
    return code
