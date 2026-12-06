"""Phase 1 acceptance tests — unit (synthetic, always run) + integration (window,
skipped if the Point Sur DEM is absent)."""

from __future__ import annotations

import os
import time

import numpy as np
import pytest

from biome_brain import conditions as C
from biome_brain.area import TerrainArea
from biome_brain.landcover import resolve_biome_id

WINDOW = "data/point-sur/window/pointsur_8x4km.tif"
PROFILE = "profiles/big-sur.yaml"
_has_window = os.path.exists(WINDOW)


# ----------------------------------------------------------------- conditions
def test_when_compiles_and_evals():
    rasters = {"elev": np.array([10.0, 500.0, 900.0], "float32"),
               "slope_deg": np.array([5.0, 25.0, 40.0], "float32")}
    c = C.compile_when("elev < 700 and slope_deg >= 20", C.PHASE1_RASTERS)
    assert c.names == frozenset({"elev", "slope_deg"})
    np.testing.assert_array_equal(C.eval_when(c, rasters), [False, True, False])


def test_when_rejects_unknown_and_calls():
    with pytest.raises(C.WhenError):
        C.compile_when("badname > 1", C.PHASE1_RASTERS)
    with pytest.raises(C.WhenError):
        C.compile_when("abs(elev) > 1", C.PHASE1_RASTERS)


# ----------------------------------------------------------------- arbitration
class _B:
    def __init__(self, code, weight):
        self.code, self.weight = code, weight


def test_arbitration_weight_primary_order_tiebreak():
    land = np.ones((2, 3), bool)
    land[0, 0] = False                       # one non-land cell -> must stay 0
    biomes = [_B(1, 1.0), _B(2, 0.8), _B(3, 0.8)]
    masks = {1: np.array([[0, 0, 0], [0, 0, 1]], bool),   # highest weight where true
             2: np.array([[0, 1, 1], [1, 1, 1]], bool),   # ties with 3, declared first -> wins
             3: np.array([[0, 1, 1], [1, 1, 1]], bool)}
    bid, arb = resolve_biome_id(land, biomes, fallback_code=2, when_masks=masks)
    assert bid[0, 0] == 0                     # non-land stays 0
    assert bid[1, 2] == 1                     # weight 1.0 beats 0.8
    assert bid[0, 1] == 2                     # tie -> earlier declaration (code 2)


def test_arbitration_fallback():
    land = np.ones((1, 2), bool)
    biomes = [_B(1, 1.0), _B(9, 0.0)]
    masks = {1: np.array([[True, False]]), 9: np.ones((1, 2), bool)}
    bid, _ = resolve_biome_id(land, biomes, fallback_code=9, when_masks=masks)
    np.testing.assert_array_equal(bid, [[1, 9]])


# ----------------------------------------------------------------- terrain
def test_aspect_of_east_rising_plane():
    from affine import Affine
    from biome_brain.terrain import TerrainParams, build_terrain
    cols, rows = 64, 64
    col = np.arange(cols, dtype="float32")[None, :].repeat(rows, 0)
    dem = col.copy()                          # rises toward +east (increasing col)
    area = TerrainArea(crs=_crs(26910), transform=Affine(1, 0, 0, 0, -1, rows),
                       cell_m=1.0, rows=rows, cols=cols, nodata=-999999.0)
    reg = build_terrain(area, dem, -999999.0, TerrainParams())
    asp = reg["aspect_deg"][8:-8, 8:-8]       # drop edges
    # east-rising plane -> aspect ~270 (faces west/downslope). circular distance < 2 deg.
    d = np.abs((asp - 270 + 180) % 360 - 180)
    assert d.mean() < 2.0


def _crs(epsg):
    from rasterio.crs import CRS
    return CRS.from_epsg(epsg)


# ----------------------------------------------------------- integration (window)
@pytest.mark.skipif(not _has_window, reason="Point Sur window DEM not present")
def test_full_run_acceptance(tmp_path):
    import geopandas as gpd
    import rasterio
    from biome_brain.pipeline import run_pipeline
    from biome_brain.profile import load_profile

    prof = load_profile(PROFILE)
    t0 = time.time()
    # seabed=False: this window has ocean, and the seabed step would fetch
    # GEBCO/CUDEM. Keep the acceptance run offline; the seabed path has its own
    # mocked test (test_seabed_pipeline.py).
    rc = run_pipeline(prof, dem_path=WINDOW, out_root=str(tmp_path), seabed=False)
    dt = time.time() - t0
    assert rc == 0
    assert dt < 120.0, f"pipeline took {dt:.1f}s (>120s)"

    out = tmp_path / prof.name
    with rasterio.open(out / "biome_id.tif") as b:
        bid, btr, bcrs = b.read(1), b.transform, b.crs
    with rasterio.open(out / "rasters" / "dem.tif") as d:
        dem, dnod = d.read(1), d.nodata
    # ocean always empty: every DEM-nodata cell is biome 0 (no biome off land).
    # Phase 2 also zeroes excluded land (CALVEG urban/marine/barren/water), so the
    # reverse direction no longer holds — biome 0 is ocean OR an exclusion. Bound
    # the zeroed land so a bug that wiped everything still fails.
    ocean = dem == dnod
    assert bool((bid[ocean] == 0).all())
    land = ~ocean
    excl_land = land & (bid == 0)
    assert excl_land.sum() < 0.6 * land.sum(), "too much land has no biome — exclusion bug?"
    # alignment
    with rasterio.open(out / "rasters" / "slope_deg.tif") as s:
        assert s.crs == bcrs and s.transform == btr and s.shape == bid.shape
    assert bcrs.to_epsg() == 26910
    # splines valid, correct CRS, all biomes present
    gdf = gpd.read_file(out / "splines" / "biomes.geojson")
    assert gdf.crs.to_epsg() == 26910
    assert bool(gdf.geometry.is_valid.all())
    # major Point Sur biomes present (21-biome profile codes): 1 redwood,
    # 4 coastal_oak_woodland, 5 mixed_chaparral, 21 annual_grassland.
    present = set(int(x) for x in gdf["biome_id"])
    assert present.issuperset({1, 4, 5, 21})
    assert len(present) >= 8   # the multi-biome engine resolved a diverse landscape


# --------------------------------------------- coastal water-fill (sea_level_m)
def test_ocean_land_masks_sea_level_demotes_waterfill_band():
    """USGS lidar encodes near-shore water as a ~0.7 m constant, not nodata.
    sea_level_m demotes those ocean-connected low cells to ocean, keeps real land,
    and leaves an inland low spot (not reachable through water) as land."""
    from biome_brain.terrain import ocean_land_masks
    nd = -999999.0
    dem = np.full((40, 40), 50.0, "float32")   # real land everywhere
    dem[:, :8] = nd                             # open ocean on the left border
    dem[:, 8:12] = 0.7                          # water-fill band touching the ocean
    dem[20:23, 30:33] = 0.5                     # inland low pit, NOT ocean-connected

    # sea_level_m = 0 (default): the 0.7 m band reads as land (the artifact).
    oc0, land0, _ = ocean_land_masks(dem, nd, 1.0, min_ocean_area_m2=10.0,
                                     sea_level_m=0.0)
    assert land0[0, 10]      # water-fill band is land -> would be vegetated
    assert not oc0[0, 10]

    # sea_level_m = 1.0: the ocean-connected band becomes ocean.
    oc1, land1, _ = ocean_land_masks(dem, nd, 1.0, min_ocean_area_m2=10.0,
                                     sea_level_m=1.0)
    assert oc1[0, 10] and not land1[0, 10]      # band demoted to ocean
    assert land1[0, 20] and not oc1[0, 20]      # real 50 m land preserved
    assert land1[21, 31] and not oc1[21, 31]    # inland low pit stays land
