"""Tiling correctness — the core of a tile must equal the whole-grid result.

Covers: tile geometry (cover without gaps/overlap, core-slice, edge clamp),
per-window DEM mosaic alignment, and the key invariant — build_terrain on a
tile (core + margin, with the two globals injected) reproduces the whole-grid
terrain inside the core, bit-for-bit for local stages.
"""

from __future__ import annotations

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
pytest.importorskip("scipy")
from rasterio.transform import from_origin                       # noqa: E402

from biome_brain.area import TerrainArea                         # noqa: E402
from biome_brain.terrain import TerrainParams, build_terrain     # noqa: E402
from biome_brain import tiling                                   # noqa: E402


def _area(rows, cols, cell=1.0, e0=0.0, n1=None):
    n1 = n1 if n1 is not None else rows * cell
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(e0, n1, cell, cell), cell_m=cell,
                       rows=rows, cols=cols, nodata=-999999.0)


def _synthetic_dem(rows, cols):
    """A smooth hill with a nodata ocean strip on the west edge."""
    yy, xx = np.mgrid[0:rows, 0:cols].astype("float32")
    dem = (200.0 + 0.05 * xx + 0.03 * yy
           + 20.0 * np.sin(xx / 40.0) * np.cos(yy / 35.0)).astype("float32")
    dem[:, :60] = -999999.0                      # ocean strip (nodata) on the west
    return dem


# --------------------------------------------------------------------------- #
def test_tile_specs_cover_without_gaps():
    area = _area(500, 700)
    specs = list(tiling.tile_specs(area, core_px=256, margin_px=32))
    covered = np.zeros(area.shape, int)
    for sp in specs:
        covered[sp.r0:sp.r1, sp.c0:sp.c1] += 1
        # read window contains the core and is clamped to the grid
        assert sp.rr0 <= sp.r0 and sp.cc0 <= sp.c0
        assert sp.rr1 >= sp.r1 and sp.cc1 >= sp.c1
        assert sp.rr0 >= 0 and sp.cc0 >= 0 and sp.rr1 <= area.rows and sp.cc1 <= area.cols
    assert (covered == 1).all(), "cores must tile the grid exactly once"


def test_core_slice_indexes_core():
    area = _area(400, 400)
    for sp in tiling.tile_specs(area, core_px=128, margin_px=40):
        rs, cs = sp.core_slice
        assert rs.stop - rs.start == sp.r1 - sp.r0
        assert cs.stop - cs.start == sp.c1 - sp.c0
        # the core slice of a read-shaped array lands back at the core origin
        arr = np.zeros((sp.rr1 - sp.rr0, sp.cc1 - sp.cc0))
        arr[rs, cs] = 1
        assert arr.sum() == (sp.r1 - sp.r0) * (sp.c1 - sp.c0)


def test_sub_area_transform_aligns():
    area = _area(300, 300, cell=1.0, e0=1000.0, n1=5000.0)
    sp = next(s for s in tiling.tile_specs(area, 128, 32) if s.r0 > 0 and s.c0 > 0)
    sub = tiling._sub_area(area, sp.rr0, sp.cc0, sp.rr1, sp.cc1)
    # the sub origin equals the parent origin shifted by the read offset
    assert sub.transform.c == pytest.approx(area.transform.c + sp.cc0 * area.cell_m)
    assert sub.transform.f == pytest.approx(area.transform.f - sp.rr0 * area.cell_m)
    assert sub.rows == sp.rr1 - sp.rr0 and sub.cols == sp.cc1 - sp.cc0


def test_terrain_core_equivalence():
    """A tile core (margin >= max reach) reproduces the whole-grid terrain."""
    rows = cols = 512
    dem = _synthetic_dem(rows, cols)
    area = _area(rows, cols)
    p = TerrainParams(tpi_canyon_m=120.0, tpi_local_m=30.0)   # margin must exceed 120 px

    full = build_terrain(area, dem, -999999.0, p, phase=2)

    # one interior tile, core 160x160 at (160,160), margin 160 (> tpi_canyon 120)
    margin = 160
    r0, c0, r1, c1 = 192, 192, 352, 352
    rr0, cc0, rr1, cc1 = r0 - margin, c0 - margin, r1 + margin, c1 + margin
    sub = tiling._sub_area(area, rr0, cc0, rr1, cc1)
    dem_sub = dem[rr0:rr1, cc0:cc1]

    # inject the globals the full run would (here: recompute from the full grid,
    # sliced to the tile — this is what the coarse scaffold approximates).
    ocean_sub = full["ocean"][rr0:rr1, cc0:cc1]
    distc_sub = full["dist_coast_m"][rr0:rr1, cc0:cc1]
    tile = build_terrain(sub, dem_sub, -999999.0, p, phase=2,
                         ocean_override=ocean_sub, dist_coast_override=distc_sub)

    cs = (slice(r0 - rr0, r1 - rr0), slice(c0 - cc0, c1 - cc0))
    for key in ("slope_deg", "aspect_deg", "tpi_local", "tpi_canyon",
                "insolation", "fog", "moisture", "land"):
        a = full[key][r0:r1, c0:c1]
        b = tile[key][cs]
        if a.dtype == bool:
            assert np.array_equal(a, b), f"{key} core mismatch"
        else:
            assert np.allclose(a, b, atol=1e-4), \
                f"{key} core mismatch: max |d| = {np.abs(a - b).max()}"


def test_terrain_core_equivalence_edge_tile():
    """A tile whose core touches the real grid edge still matches (clamped margin)."""
    rows = cols = 384
    dem = _synthetic_dem(rows, cols)
    area = _area(rows, cols)
    p = TerrainParams(tpi_canyon_m=80.0, tpi_local_m=20.0)
    full = build_terrain(area, dem, -999999.0, p, phase=2)

    margin = 128
    r0, c0, r1, c1 = 0, 0, 128, 128                 # top-left core at the grid edge
    rr0, cc0 = max(0, r0 - margin), max(0, c0 - margin)
    rr1, cc1 = min(rows, r1 + margin), min(cols, c1 + margin)
    sub = tiling._sub_area(area, rr0, cc0, rr1, cc1)
    tile = build_terrain(sub, dem[rr0:rr1, cc0:cc1], -999999.0, p, phase=2,
                         ocean_override=full["ocean"][rr0:rr1, cc0:cc1],
                         dist_coast_override=full["dist_coast_m"][rr0:rr1, cc0:cc1])
    cs = (slice(r0 - rr0, r1 - rr0), slice(c0 - cc0, c1 - cc0))
    for key in ("slope_deg", "tpi_canyon", "moisture"):
        assert np.allclose(full[key][r0:r1, c0:c1], tile[key][cs], atol=1e-4), \
            f"{key} edge-core mismatch"


def test_bundle_dist_coast_on_grids_that_are_not_whole_2m_cells(monkeypatch):
    # a 4 m map (k = 0.5) used to give an empty array, a 3 m one misplaced cells
    import numpy as np
    from rasterio.transform import from_origin
    from rasterio.crs import CRS
    from biome_brain import bundle_full, tiling
    from biome_brain.area import TerrainArea
    for cell in (1.0, 2.0, 3.0, 4.0):
        n = int(round(240 / cell))
        area = TerrainArea(crs=CRS.from_epsg(26910), transform=from_origin(0, 240, cell, cell),
                           cell_m=cell, rows=n, cols=n, nodata=-9999.0)
        ca = TerrainArea(crs=area.crs, transform=from_origin(0, 240, 2.0, 2.0), cell_m=2.0,
                         rows=120, cols=120, nodata=-9999.0)
        xs = (np.arange(120) + 0.5) * 2.0
        dist = np.tile(xs, (120, 1)).astype("float32")          # distance = x (sea on the west)
        monkeypatch.setattr(tiling, "coarse_scaffold", lambda *a, **k: (None, dist, ca))
        out = bundle_full.dist_coast(None, area, None)
        assert out.shape == (n, n)
        x = (np.arange(n) + 0.5) * cell
        assert np.allclose(out[n // 2], x, atol=1.5), cell
