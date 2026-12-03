"""Phase 2 land-cover tests — offline only (no OSM/CALVEG downloads).

Covers the pure logic: OSM tag classification, the raster burn-priority of the
vector helpers, buffered mask rasterization, and the exclude road/trail taxonomy.
Network fetches (osmnx) and the real EVeg file are exercised separately.
"""

from __future__ import annotations

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from shapely.geometry import LineString, Polygon, box   # noqa: E402
from rasterio.transform import from_origin               # noqa: E402

from biome_brain.area import TerrainArea                 # noqa: E402
from biome_brain import osm, exclude, rio                # noqa: E402


def _area(rows=100, cols=100, cell=1.0, origin=(0.0, 100.0)):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(origin[0], origin[1], cell, cell),
                       cell_m=cell, rows=rows, cols=cols)


# --------------------------------------------------------------------------- #
# OSM classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tags,expected", [
    ({"natural": "wood"}, "forest"),
    ({"landuse": "forest"}, "forest"),
    ({"natural": "scrub"}, "scrub"),
    ({"natural": "heath"}, "heath"),
    ({"natural": "grassland"}, "grassland"),
    ({"landuse": "meadow"}, "grassland"),
    ({"natural": "wetland"}, "wetland"),
    ({"landuse": "orchard"}, "orchard"),
    ({"landuse": "farmland"}, "farmland"),
    ({"natural": "bare_rock"}, "bare"),
    ({"natural": "water"}, "water"),
    ({"landuse": "residential"}, "urban"),
    ({"man_made": "pier"}, None),
])
def test_classify_landcover(tags, expected):
    assert osm.classify_landcover(tags) == expected


def test_forest_beats_residential():
    # a wood tagged inside a residential polygon must stay forest, not urban
    assert osm.classify_landcover({"natural": "wood", "landuse": "residential"}) == "forest"


# --------------------------------------------------------------------------- #
# Vector -> raster helpers
# --------------------------------------------------------------------------- #
def test_rasterize_field_priority_last_wins():
    """landcover_grid sorts so higher-priority classes burn LAST and win overlap."""
    a = _area()
    # two overlapping polygons: grassland (code high rank) and forest (rank 0)
    forest = box(10, 10, 60, 60)       # world coords (x east, y north)
    grass = box(40, 40, 90, 90)
    gdf = gpd.GeoDataFrame(
        {"lc_class": ["grassland", "forest"], "lc_code": [osm.CLASS_CODE["grassland"],
                                                          osm.CLASS_CODE["forest"]]},
        geometry=[grass, forest], crs=a.crs)
    # replicate landcover_grid ordering: priority (low rank) burns last
    rank = {n: i for i, n in enumerate(osm.LANDCOVER_CLASSES)}
    order = np.argsort([-rank[c] for c in gdf["lc_class"]])
    grid = rio.rasterize_field(gdf.iloc[order], a, "lc_code", fill=0, dtype="uint8")
    # overlap cell (around x50,y50): forest must win
    r, c = a.transform.__invert__() * (50, 50)
    assert grid[int(c), int(r)] == osm.CLASS_CODE["forest"]


def test_rasterize_mask_buffer_widens_line():
    a = _area()
    line = LineString([(20, 50), (80, 50)])      # horizontal line y=50
    thin = rio.rasterize_mask([line], a, buffer_m=0.0, all_touched=True)
    wide = rio.rasterize_mask([line], a, buffer_m=5.0)
    assert wide.sum() > thin.sum()
    # a 10 m-wide corridor (±5) over a 60 m line ~ 600+ cells
    assert wide.sum() > 500


def test_rasterize_empty_is_blank():
    a = _area()
    empty = gpd.GeoDataFrame({"lc_code": []}, geometry=[], crs=a.crs)
    grid = rio.rasterize_field(empty, a, "lc_code")
    assert grid.shape == a.shape and grid.max() == 0
    assert rio.rasterize_mask([], a).sum() == 0


# --------------------------------------------------------------------------- #
# Exclude taxonomy
# --------------------------------------------------------------------------- #
def test_footway_is_hard_path_is_trail():
    assert "footway" not in exclude.TRAIL_HIGHWAYS       # footway cuts canopy
    assert exclude.DEFAULT_ROAD_M["footway"] == 3
    for t in ("path", "pedestrian", "bridleway", "cycleway", "steps"):
        assert t in exclude.TRAIL_HIGHWAYS               # trails: understory only


def test_road_halfwidth_defaults():
    assert exclude._road_halfwidth("motorway", exclude.DEFAULT_ROAD_M) == 7.0
    assert exclude._road_halfwidth("unknown_class", exclude.DEFAULT_ROAD_M) == 4.0  # default 8 /2


# --------------------------------------------------------------------------- #
# Profile claims/candidates + CALVEG>OSM precedence
# --------------------------------------------------------------------------- #
from biome_brain import landcover                              # noqa: E402
from biome_brain.profile import load_profile, ProfileError     # noqa: E402

_PROF_YAML = """\
profile: t
geometry: {sieve_m2: 4}
sources: {calveg: {exclude: [URB]}}
biomes:
  redwood:
    kind: forest
    weight: 1.0
    claims: {calveg: [RDW]}
    candidates: {osm: [forest]}
    when: "elev < 10"
    mix: []
  grass:
    kind: grass
    weight: 0.0
    claims: {calveg: [AGS]}
    when: null
    mix: []
fallback: {biome: grass}
"""


def _write(tmp_path, text):
    p = tmp_path / "p.yaml"
    p.write_text(text)
    return str(p)


def test_profile_parses_claims_and_candidates(tmp_path):
    prof = load_profile(_write(tmp_path, _PROF_YAML))
    rw = prof.biomes[0]
    assert rw.key == "redwood" and rw.code == 1
    assert rw.claim_codes("calveg") == ["RDW"]
    assert rw.candidate_codes("osm") == ["forest"]


def test_duplicate_claim_lint(tmp_path):
    bad = _PROF_YAML.replace("claims: {calveg: [AGS]}", "claims: {calveg: [RDW]}")
    with pytest.raises(ProfileError, match="two biomes"):
        load_profile(_write(tmp_path, bad))


def _reg(shape=(20, 20)):
    return {"land": np.ones(shape, bool), "elev": np.full(shape, 100.0),
            "calveg_code": np.zeros(shape, "uint16"),
            "calveg_codes": [None, "RDW", "AGS", "URB"],
            "osm_code": np.zeros(shape, "uint8")}


def test_claim_beats_false_when(tmp_path):
    prof = load_profile(_write(tmp_path, _PROF_YAML))
    reg = _reg()
    reg["calveg_code"][0:3, 0:3] = 1          # RDW; redwood.when (elev<10) is FALSE
    bid = landcover.build_landcover(reg, prof, 1.0)
    assert bid[1, 1] == 1                      # redwood, by claim, despite false when
    assert reg["lc_source"][1, 1] == landcover.SRC_CALVEG


def test_exclusion_is_no_biome(tmp_path):
    prof = load_profile(_write(tmp_path, _PROF_YAML))
    reg = _reg()
    reg["calveg_code"][5:8, 5:8] = 3          # URB -> excluded
    bid = landcover.build_landcover(reg, prof, 1.0)
    assert bid[6, 6] == 0
    assert reg["lc_source"][6, 6] == 0
    assert int(reg["calveg_exclude"].sum()) == 9


def test_sieve_legacy_fallback_preserves_claims(monkeypatch):
    """On old rasterio (no mask= kwarg) the sieve fallback must RESTORE non-arbitrated
    cells to their biome_id, never zero them — else CALVEG claims get wiped."""
    import rasterio.features as rf
    orig = rf.sieve

    def no_mask_sieve(arr, size, out=None, mask=None, connectivity=4):
        if mask is not None:
            raise TypeError("legacy rasterio has no mask kwarg")
        return orig(arr, size, connectivity=connectivity)

    monkeypatch.setattr(rf, "sieve", no_mask_sieve)
    biome_id = np.full((30, 30), 7, np.uint8)   # all one claim biome
    biome_id[:5, :5] = 0                          # a little ocean
    arbitrated = np.zeros((30, 30), bool)         # nothing arbitrated -> all are claims
    out = landcover.sieve_biome_id(biome_id, arbitrated, 100, 1.0)
    assert (out[5:, 5:] == 7).all()               # claims preserved, NOT zeroed
    assert (out[:5, :5] == 0).all()               # ocean stays 0


def test_calveg_canopy_missing_cover_is_nan():
    import geopandas as gpd
    from shapely.geometry import box
    from rasterio.transform import from_origin
    from biome_brain import calveg
    from biome_brain.area import TerrainArea
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 100, 1.0, 1.0), cell_m=1.0, rows=100, cols=100)
    gdf = gpd.GeoDataFrame(
        {"CWHR_TYPE": ["RDW", "COW"], "TOTAL_TREE_CFA": ["55", ""]},   # 2nd has no cover
        geometry=[box(5, 5, 45, 45), box(55, 55, 95, 95)], crs=area.crs)
    cg, codes, canopy, polyid = calveg.calveg_grid(area, gdf)
    r1, c1 = (~area.transform) * (25, 25)      # inside RDW poly
    r2, c2 = (~area.transform) * (75, 75)      # inside COW poly (no cover)
    assert abs(canopy[int(c1), int(r1)] - 0.55) < 1e-3   # numeric cover kept
    assert np.isnan(canopy[int(c2), int(r2)])            # missing cover -> NaN, not 0.0
    assert np.isnan(canopy[0, 99])                        # no polygon -> NaN


def test_osm_candidate_needs_true_when(tmp_path):
    prof = load_profile(_write(tmp_path, _PROF_YAML))
    reg = _reg()
    reg["osm_code"][0:3, 0:3] = osm.CLASS_CODE["forest"]   # osm forest, but when false
    bid = landcover.build_landcover(reg, prof, 1.0)
    assert bid[1, 1] == 2                      # grass fallback, not redwood (when false)
    # now make redwood's when true -> osm forest candidate wins
    reg2 = _reg(); reg2["elev"][:] = 5.0
    reg2["osm_code"][0:3, 0:3] = osm.CLASS_CODE["forest"]
    bid2 = landcover.build_landcover(reg2, prof, 1.0)
    assert bid2[1, 1] == 1                      # redwood via osm candidate + true when
    assert reg2["lc_source"][1, 1] == landcover.SRC_OSM
