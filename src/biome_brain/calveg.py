# Logic ported from GameRealisticMap (https://github.com/jetelain/ArmaRealMap),
# (c) Julien Etelain, MIT. Reimplemented in Python; see NOTICE.
"""CALVEG / EVeg loader — the authoritative species source.

Reads the USFS Region 5 EVeg (CALVEG) polygons, keeps the CWHR vegetation-type
code per polygon, and rasterizes it onto the grid. A cell's CWHR_TYPE is mapped
to a biome by the profile's `claims`/`candidates` lists (not here) — this module
just produces the code grid, a polygon-id grid (for lint), and a canopy-cover
prior from the cover field.

Verified against S_USA.EVMid_R05_CentralCoast.gdb on 2026-12-02: layer
EVMid_R05_CentralCoast, EPSG:4269, type field CWHR_TYPE, cover field
TOTAL_TREE_CFA (canopy percent as a string). All target codes present except
DFR (absent in this extent).
"""

from __future__ import annotations

import numpy as np

from .area import TerrainArea
from . import rio

DEFAULT_TYPE_FIELD = "CWHR_TYPE"
DEFAULT_COVER_FIELD = "TOTAL_TREE_CFA"


def read_calveg(area: TerrainArea, path: str, *, layer: str | None = None,
                type_field: str = DEFAULT_TYPE_FIELD):
    """Read + clip + reproject the CALVEG polygons to the grid. Drops rows with
    no type code. Returns a GeoDataFrame in the grid CRS (possibly empty)."""
    gdf = rio.read_vector(path, area, layer=layer)
    if len(gdf) and type_field in gdf.columns:
        gdf = gdf[gdf[type_field].notna()].copy()
    return gdf


def _parse_cover(series) -> np.ndarray:
    """Parse a cover field (canopy percent, often a string) to a 0..1 float.
    Non-numeric entries become NaN."""
    import pandas as pd
    v = pd.to_numeric(series, errors="coerce").to_numpy(dtype="float64")
    # Values are percents 0..100; a few datasets use 0..1 already.
    with np.errstate(invalid="ignore"):
        v = np.where(v > 1.5, v / 100.0, v)
    return np.clip(v, 0.0, 1.0)


def calveg_grid(area: TerrainArea, gdf, *, type_field: str = DEFAULT_TYPE_FIELD,
                cover_field: str | None = DEFAULT_COVER_FIELD,
                all_touched: bool = False):
    """Rasterize CALVEG onto the grid.

    Returns (code_grid uint16, codes list, canopy float32|None, polyid uint32).
    code_grid[cell] = index into `codes` (0 = no CALVEG); codes[0] is None.
    canopy is the cover prior in 0..1 (NaN where no polygon / no cover value).
    """
    if gdf is None or len(gdf) == 0:
        codes = [None]
        return (np.zeros(area.shape, "uint16"), codes, None,
                np.zeros(area.shape, "uint32"))

    uniq = sorted(str(c) for c in gdf[type_field].dropna().unique())
    code_to_id = {c: i + 1 for i, c in enumerate(uniq)}
    codes = [None] + uniq

    g = gdf.copy()
    g["_cid"] = g[type_field].astype(str).map(code_to_id).fillna(0).astype("uint16")
    g["_pid"] = np.arange(1, len(g) + 1, dtype="uint32")
    code_grid = rio.rasterize_field(g, area, "_cid", fill=0, dtype="uint16",
                                    all_touched=all_touched)
    polyid = rio.rasterize_field(g, area, "_pid", fill=0, dtype="uint32",
                                 all_touched=all_touched)

    canopy = None
    if cover_field and cover_field in g.columns:
        # Look up each cell's cover by its WINNING polygon (polyid), so canopy
        # always agrees with code_grid on overlaps. A polygon with missing/
        # non-numeric cover stays NaN (unknown), distinct from a true 0% cover;
        # no-polygon cells (polyid 0) are NaN too.
        cov = _parse_cover(g[cover_field]).astype("float32")          # row-aligned to _pid-1
        lut = np.full(len(g) + 1, np.nan, dtype="float32")            # index 0 = no polygon
        lut[1:] = cov
        canopy = lut[polyid]
    return code_grid, codes, canopy, polyid


def codes_to_ids(codes: list, wanted) -> list[int]:
    """Indices in `codes` whose string is in `wanted` (a set/list of code strings)."""
    want = {str(w) for w in (wanted or [])}
    return [i for i, c in enumerate(codes) if c is not None and str(c) in want]


def mask_for_codes(code_grid: np.ndarray, codes: list, wanted) -> np.ndarray:
    ids = codes_to_ids(codes, wanted)
    if not ids:
        return np.zeros(code_grid.shape, bool)
    return np.isin(code_grid, ids)
