"""Phase 3a density tests — pure logic, offline.

canopy_factor (CALVEG cover vs per-kind fill), edge_factor (setback ramp),
class quantization, the end-to-end build_density, and the density-class spline
split in export.
"""

from __future__ import annotations

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
pytest.importorskip("scipy")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import density as D                       # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import load_profile               # noqa: E402


_PROF = """\
profile: t
geometry:
  sieve_m2: 4
  density: {setback_m: 3.0, class_breaks: [0.3, 0.7]}
sources: {}
biomes:
  redwood:   {kind: forest, weight: 1.0, when: null}
  chaparral: {kind: scrub,  weight: 0.9, when: null}
  grass:     {kind: grass,  weight: 0.0, when: null}
fallback: {biome: grass}
"""


def _prof(tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text(_PROF)
    return load_profile(str(p))


def _reg(shape=(20, 20), canopy=None, hard=None):
    land = np.ones(shape, bool)
    reg = {"land": land, "ocean": ~land}
    if canopy is not None:
        reg["calveg_canopy"] = canopy
    if hard is not None:
        reg["hard_clear"] = hard
    return reg


# ----------------------------------------------------------------- canopy
def test_canopy_uses_calveg_where_present(tmp_path):
    prof = _prof(tmp_path)
    bid = np.ones((20, 20), np.uint8)          # all redwood (forest)
    canopy = np.full((20, 20), np.nan, "float32")
    canopy[5, 5] = 0.42
    cf = D.canopy_factor(_reg(canopy=canopy), prof, bid)
    assert abs(cf[5, 5] - 0.42) < 1e-4         # known cover kept
    assert abs(cf[0, 0] - 0.6) < 1e-4          # forest NaN -> kind default 0.6


def test_canopy_grass_and_scrub_fill_full(tmp_path):
    prof = _prof(tmp_path)
    bid = np.zeros((20, 20), np.uint8)
    bid[:, :10] = 2                            # chaparral (scrub)
    bid[:, 10:] = 3                            # grass
    cf = D.canopy_factor(_reg(), prof, bid)    # no canopy at all -> all NaN
    assert abs(cf[0, 0] - 1.0) < 1e-4          # scrub NaN -> 1.0
    assert abs(cf[0, 15] - 1.0) < 1e-4         # grass NaN -> 1.0


def test_canopy_zero_off_biome(tmp_path):
    prof = _prof(tmp_path)
    bid = np.ones((20, 20), np.uint8)
    bid[0, 0] = 0                              # no biome
    cf = D.canopy_factor(_reg(), prof, bid)
    assert cf[0, 0] == 0.0


# ----------------------------------------------------------------- edge
def test_edge_ramps_from_hard_clear(tmp_path):
    bid = np.ones((1, 20), np.uint8)
    hard = np.zeros((1, 20), bool)
    hard[0, 0] = True                          # clear at the left edge
    ef = D.edge_factor(_reg((1, 20), hard=hard), bid, cell_m=1.0, setback_m=3.0)
    assert ef[0, 0] == 0.0                     # the cleared cell: 0
    assert ef[0, 1] < ef[0, 3]                 # ramps up away from the clear
    assert ef[0, 10] == 1.0                    # far away: full


def test_edge_zero_setback_is_binary(tmp_path):
    bid = np.ones((1, 10), np.uint8)
    hard = np.zeros((1, 10), bool); hard[0, 0] = True
    ef = D.edge_factor(_reg((1, 10), hard=hard), bid, cell_m=1.0, setback_m=0.0)
    assert ef[0, 0] == 0.0 and ef[0, 5] == 1.0


def test_edge_all_land_no_edge_is_full():
    # fully inland tile: no ocean, no hard_clear -> every planted cell is 1.0,
    # NOT a fabricated corner wedge from distance_transform_edt on all-foreground.
    bid = np.ones((20, 20), np.uint8)
    ef = D.edge_factor(_reg((20, 20)), bid, cell_m=10.0, setback_m=15.0)
    assert np.array_equal(ef, np.ones((20, 20), "float32"))


def test_zone_factor_halo_halved():
    bid = np.ones((1, 4), np.uint8)
    zone = np.array([[1, 2, 1, 2]], np.uint8)       # core, halo, core, halo
    zf = D.zone_factor(_reg((1, 4)), bid, zone, halo_factor=0.5)
    assert list(zf[0]) == [1.0, 0.5, 1.0, 0.5]


# ----------------------------------------------------------------- classify
def test_classify_breaks():
    bid = np.ones((1, 5), np.uint8)
    dens = np.array([[0.0, 0.2, 0.3, 0.6, 0.9]], "float32")
    cls = D.classify(dens, bid, (0.3, 0.7))
    assert list(cls[0]) == [1, 1, 2, 2, 3]     # <.3 ->1, [.3,.7) ->2, >=.7 ->3
    bid0 = bid.copy(); bid0[0, 0] = 0
    assert D.classify(dens, bid0, (0.3, 0.7))[0, 0] == 0   # no biome -> 0


def test_params_validate_breaks(tmp_path):
    bad = _PROF.replace("class_breaks: [0.3, 0.7]", "class_breaks: [0.7, 0.3]")
    p = tmp_path / "b.yaml"; p.write_text(bad)
    prof = load_profile(str(p))
    with pytest.raises(ValueError, match="class_breaks"):
        D.DensityParams.from_profile(prof)


# ----------------------------------------------------------------- end to end
def test_build_density_end_to_end(tmp_path):
    prof = _prof(tmp_path)
    bid = np.ones((20, 20), np.uint8)          # all redwood
    canopy = np.full((20, 20), 0.9, "float32")  # dense cover
    zone = np.ones((20, 20), np.uint8)
    reg = _reg(canopy=canopy)
    dens, cls = D.build_density(reg, prof, bid, zone, cell_m=1.0)
    assert dens.shape == (20, 20)
    # interior (far from any edge) is dense; CALVEG 0.9 * zone 1 * edge 1
    assert dens[10, 10] > 0.8 and cls[10, 10] == 3
    assert reg["density"] is dens and reg["density_class"] is cls


def test_zone_halo_ring(tmp_path):
    from biome_brain.zones import build_zone
    prof = _prof(tmp_path)                       # redwood(forest), chaparral(scrub), grass
    land = np.ones((21, 21), bool)
    bid = np.full((21, 21), 3, np.uint8)         # grass everywhere
    bid[10, 10] = 1                              # one redwood (woody) core cell
    zone = build_zone(bid, prof.biomes, land, None, halo_m=3.0, cell_m=1.0)
    assert zone[10, 10] == 1                      # core
    assert zone[10, 12] == 2                      # within 3 m -> halo
    assert zone[10, 7] == 2                       # other side
    assert zone[0, 0] == 0                        # far away -> none
    # halo never overwrites core, and core+halo stay on land
    assert (zone[zone == 1] == 1).all()


def test_zone_halo_zero_is_core_only(tmp_path):
    from biome_brain.zones import build_zone
    prof = _prof(tmp_path)
    land = np.ones((10, 10), bool)
    bid = np.ones((10, 10), np.uint8)            # all redwood core
    zone = build_zone(bid, prof.biomes, land, None, halo_m=0.0)
    assert set(np.unique(zone)) == {1}           # no halo when halo_m=0


def test_density_tif_honors_nodata(tmp_path):
    # off-biome / ocean cells must be written as the declared nodata (-1.0),
    # not as a valid planted 0.0.
    from biome_brain.export import export_phase1
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 30, 1.0, 1.0), cell_m=1.0,
                       rows=30, cols=30)
    prof = _prof(tmp_path)
    land = np.ones((30, 30), bool); land[:, :5] = False     # a strip of ocean
    reg = {"dem": np.full((30, 30), 10.0, "float32"), "land": land, "ocean": ~land}
    bid = np.ones((30, 30), np.uint8); bid[~land] = 0        # no biome on ocean
    zone = np.ones((30, 30), np.uint8)
    density, dclass = D.build_density(reg, prof, bid, zone, cell_m=1.0)
    export_phase1(reg, bid, zone, area, prof, str(tmp_path / "o"),
                  density=density, density_class=dclass)
    with rasterio.open(tmp_path / "o" / prof.name / "density.tif") as d:
        arr, nod = d.read(1), d.nodata
    assert nod == -1.0
    assert (arr[~land] == -1.0).all()                        # ocean -> nodata
    assert (arr[land] >= 0).all()                            # land -> valid factor


def test_spline_split_by_density_class(tmp_path):
    from biome_brain.export import write_biome_splines
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 100, 1.0, 1.0), cell_m=1.0,
                       rows=100, cols=100)
    biomes = _prof(tmp_path).biomes
    bid = np.ones((100, 100), np.uint8)        # all redwood
    cls = np.ones((100, 100), np.uint8)
    cls[:, 50:] = 3                            # left half sparse, right half dense
    out = tmp_path / "s.geojson"
    write_biome_splines(bid, area, biomes, min_area_m2=10, min_hole_m2=4,
                        simplify_m=1.0, path=str(out), class_grid=cls)
    gdf = gpd.read_file(out)
    classes = set(int(x) for x in gdf["density_class"])
    assert classes == {1, 3}                   # split produced both classes
    assert len(gdf) >= 2
