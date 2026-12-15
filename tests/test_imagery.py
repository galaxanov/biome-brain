"""Phase 3b imagery tests — pure NDVI logic, offline (no network).

The STAC/COG fetch is network and exercised separately; here we test ndvi_to_cover,
refine_canopy, and carve_gaps, plus the None (imagery-absent) no-op paths.
"""

from __future__ import annotations

import numpy as np
import pytest

from biome_brain import imagery as I


def test_ndvi_to_cover_clamps():
    ndvi = np.array([-0.5, I.NDVI_BARE, 0.35, I.NDVI_FULL, 0.9], "float32")
    cov = I.ndvi_to_cover(ndvi)
    assert cov[0] == 0.0                       # below bare -> 0
    assert cov[1] == 0.0                       # at bare -> 0
    assert abs(cov[2] - 0.5) < 1e-3            # midpoint
    assert cov[3] == 1.0                       # at full -> 1
    assert cov[4] == 1.0                       # above full -> clamp 1


def test_refine_canopy_blends():
    canopy = np.array([[0.2, 0.8]], "float32")
    ndvi = np.array([[I.NDVI_FULL, I.NDVI_BARE]], "float32")   # green=1.0, green=0.0
    out = I.refine_canopy(canopy, ndvi, weight=0.5)
    assert abs(out[0, 0] - (0.5 * 0.2 + 0.5 * 1.0)) < 1e-4
    assert abs(out[0, 1] - (0.5 * 0.8 + 0.5 * 0.0)) < 1e-4


def test_refine_canopy_none_is_noop():
    canopy = np.array([[0.3, 0.7]], "float32")
    assert I.refine_canopy(canopy, None) is canopy


def test_refine_canopy_keeps_nan_cells():
    canopy = np.array([[0.5, 0.5]], "float32")
    ndvi = np.array([[np.nan, I.NDVI_FULL]], "float32")
    out = I.refine_canopy(canopy, ndvi, weight=1.0)
    assert out[0, 0] == 0.5                     # no NDVI -> canopy unchanged
    assert out[0, 1] == 1.0                     # full green -> 1.0


def test_carve_gaps_clears_bare_in_biome():
    density = np.ones((1, 4), "float32")
    biome = np.array([[1, 1, 0, 1]], np.uint8)
    ndvi = np.array([[0.05, 0.5, 0.05, np.nan]], "float32")   # bare, green, bare(no biome), unknown
    out, gap = I.carve_gaps(density, ndvi, biome, veg_ndvi_min=0.15, gap_factor=0.0)
    assert out[0, 0] == 0.0 and gap[0, 0]       # bare + biome -> carved
    assert out[0, 1] == 1.0 and not gap[0, 1]   # green -> kept
    assert out[0, 2] == 1.0 and not gap[0, 2]   # bare but no biome -> untouched
    assert out[0, 3] == 1.0 and not gap[0, 3]   # NaN ndvi -> untouched


def test_carve_gaps_factor_scales():
    density = np.full((1, 2), 0.8, "float32")
    biome = np.ones((1, 2), np.uint8)
    ndvi = np.array([[0.0, 0.0]], "float32")
    out, _ = I.carve_gaps(density, ndvi, biome, veg_ndvi_min=0.15, gap_factor=0.25)
    assert np.allclose(out, 0.2)                # 0.8 * 0.25


def test_carve_gaps_none_is_noop():
    density = np.ones((2, 2), "float32")
    out, gap = I.carve_gaps(density, None, np.ones((2, 2), np.uint8))
    assert out is density and not gap.any()


def test_stac_non_dict_json_is_empty(monkeypatch):
    # a proxy/error page returning valid non-object JSON must soft-fail, not raise
    monkeypatch.setattr(I, "_http_json", lambda *a, **k: ["not", "a", "dict"])
    assert I.stac_search_naip((-121.9, 36.3, -121.8, 36.4)) == []


def test_ndvi_cache_restores_nan(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin
    from biome_brain.area import TerrainArea
    from biome_brain import rio as _rio
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 10, 1.0, 1.0), cell_m=1.0, rows=10, cols=10)
    cpath = I._ndvi_cache_path(str(tmp_path), area)
    arr = np.full((10, 10), 0.5, "float32"); arr[0, 0] = -9.0   # the nodata sentinel
    _rio.write_gtiff(cpath, arr, area, nodata=-9.0, dtype="float32")
    out = I.ndvi_grid(area, cache_dir=str(tmp_path))             # cache hit, no network
    assert np.isnan(out[0, 0])                                   # sentinel -> NaN
    assert abs(out[5, 5] - 0.5) < 1e-4                           # real value kept


def test_ndvi_corrupt_cache_soft_fails(tmp_path, monkeypatch):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin
    from biome_brain.area import TerrainArea
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 10, 1.0, 1.0), cell_m=1.0, rows=10, cols=10)
    cpath = I._ndvi_cache_path(str(tmp_path), area)
    open(cpath, "wb").write(b"not a tif")                        # corrupt cache file
    monkeypatch.setattr(I, "stac_search_naip", lambda *a, **k: [])  # no network fallback
    assert I.ndvi_grid(area, cache_dir=str(tmp_path)) is None    # soft-fail, no raise


def test_stac_search_bad_bbox_returns_empty(monkeypatch):
    # force the HTTP helper to raise -> soft empty result, never an exception
    def boom(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(I, "_http_json", boom)
    assert I.stac_search_naip((-121.9, 36.3, -121.8, 36.4)) == []
    assert I.sign_href("https://example/x.tif") is None


def test_dry_grass_openings_in_scrub_become_grassland():
    # CALVEG paints whole chaparral hillsides; NAIP shows the grass between
    from types import SimpleNamespace
    from biome_brain.imagery import open_scrub_to_grass
    biomes = [SimpleNamespace(code=1, key="redwood", kind="forest"),
              SimpleNamespace(code=2, key="mixed_chaparral", kind="scrub"),
              SimpleNamespace(code=3, key="annual_grassland", kind="grass")]
    bid = np.full((100, 100), 2, "uint8"); bid[:, 70:] = 1        # forest east
    ndvi = np.full((100, 100), 0.4, "float32")
    ndvi[10:40, 10:40] = 0.08                    # a 900 m2 dry meadow in the chaparral
    ndvi[60:63, 10:13] = 0.08                    # a 9 m2 bare spot between bushes
    ndvi[10:40, 75:95] = 0.08                    # a clearing in the forest
    out, opened = open_scrub_to_grass(bid, ndvi, biomes, "annual_grassland")
    assert (out[15:35, 15:35] == 3).all()
    assert (out[60:63, 10:13] == 2).all()        # too small: stays scrub
    assert (out[:, 70:] == 1).all()              # forests keep their clearings
    assert opened.sum() == (out == 3).sum()
    same, none = open_scrub_to_grass(bid, None, biomes, "annual_grassland")
    assert same is bid and not none.any()


def _scrub_biomes():
    from types import SimpleNamespace
    return [SimpleNamespace(code=1, key="redwood", kind="forest"),
            SimpleNamespace(code=2, key="coastal_scrub", kind="scrub"),
            SimpleNamespace(code=3, key="annual_grassland", kind="grass")]


def test_lidar_keeps_dormant_sage_that_ndvi_would_open():
    # summer sage is as brown as the grass in NAIP; the lidar sees its height
    from biome_brain.imagery import open_scrub_to_grass
    bid = np.full((100, 100), 2, "uint8")
    ndvi = np.full((100, 100), 0.08, "float32")          # all brown in summer
    chm = np.zeros((100, 100), "float32")
    shrub = np.zeros((100, 100), "float32")
    chm[:, 50:] = 1.2; shrub[:, 50:] = 0.9                # a sage stand in the east
    chm[:, 40:50] = np.nan; shrub[:, 40:50] = np.nan      # a strip the lidar missed
    old, _ = open_scrub_to_grass(bid, ndvi, _scrub_biomes(), "annual_grassland")
    assert (old[2:-2, 2:-2] == 3).all()                   # NDVI alone opened everything
    out, opened = open_scrub_to_grass(bid, ndvi, _scrub_biomes(), "annual_grassland",
                                      chm=chm, shrub=shrub)
    assert (out[2:-2, 2:38] == 3).all()                   # bare grass still opens
    assert (out[2:-2, 40:48] == 3).all()                     # no lidar: the NDVI rule
    assert (out[:, 53:] == 2).all()                       # the sage stays scrub
    assert opened.sum() == (out == 3).sum()


def test_lidar_gate_each_limit_holds_on_its_own():
    from biome_brain.imagery import OPEN_CHM_MAX_M, OPEN_SHRUB_MAX, open_scrub_to_grass
    bid = np.full((60, 90), 2, "uint8")
    ndvi = np.full((60, 90), 0.08, "float32")
    chm = np.zeros((60, 90), "float32"); shrub = np.zeros((60, 90), "float32")
    # west: a few tall bushes, low mean height but a third of the ground covered
    shrub[:, :30] = 0.35; chm[:, :30] = 0.3
    # middle: one tall tree over thin grass, small share but a high mean height
    shrub[:, 30:60] = 0.1; chm[:, 30:60] = 0.8
    # east: grass with an odd bush, under both limits
    shrub[:, 60:] = 0.1; chm[:, 60:] = 0.1
    assert 0.3 < OPEN_CHM_MAX_M <= 0.8 and 0.1 < OPEN_SHRUB_MAX <= 0.35
    out, _ = open_scrub_to_grass(bid, ndvi, _scrub_biomes(), "annual_grassland",
                                 chm=chm, shrub=shrub)
    assert (out[:, :28] == 2).all() and (out[:, 32:58] == 2).all()
    assert (out[2:-2, 63:-2] == 3).all()   # (the opening rounds the map corners)
    # either array alone gates by its own limit; None turns a limit off
    only_h, _ = open_scrub_to_grass(bid, ndvi, _scrub_biomes(), "annual_grassland", chm=chm)
    assert (only_h[2:-2, 2:28] == 3).all() and (only_h[:, 32:58] == 2).all()
    no_h, _ = open_scrub_to_grass(bid, ndvi, _scrub_biomes(), "annual_grassland",
                                  chm=chm, shrub=shrub, chm_max_m=None)
    assert (no_h[2:-2, 32:58] == 3).all() and (no_h[:, :28] == 2).all()


def test_lidar_shrub_grid_reads_half_metres_onto_the_grid(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    from biome_brain.area import TerrainArea
    from biome_brain.imagery import lidar_shrub_grid
    # 1 m CHM in half metres, 255 unsurveyed; grid at 2 m over part of it
    raw = np.zeros((40, 40), "uint8")
    raw[:, 20:] = 4                                       # 2.0 m shrubs in the east
    raw[0:10, 0:10] = 255                                 # unsurveyed corner (NW)
    raw[20:22, 0:2] = [[2, 0], [0, 0]]                    # one 1.0 m bush in a 2 m cell
    p = tmp_path / "chm.tif"
    with rasterio.open(p, "w", driver="GTiff", height=40, width=40, count=1,
                       dtype="uint8", crs="EPSG:26910", nodata=255,
                       transform=from_origin(1000.0, 2040.0, 1.0, 1.0)) as ds:
        ds.write(raw, 1)
    from rasterio.crs import CRS
    utm = CRS.from_epsg(26910)
    area = TerrainArea(crs=utm, transform=from_origin(1000.0, 2040.0, 2.0, 2.0),
                       cell_m=2.0, rows=20, cols=20)
    h, s = lidar_shrub_grid(str(p), area)
    assert h.shape == (20, 20)
    assert np.isnan(h[0:5, 0:5]).all() and np.isnan(s[0:5, 0:5]).all()
    assert np.allclose(h[:, 10:], 2.0) and np.allclose(s[:, 10:], 1.0)
    assert abs(h[10, 0] - 0.25) < 1e-5 and abs(s[10, 0] - 0.25) < 1e-5
    assert h[15, 5] == 0.0 and s[15, 5] == 0.0
    # a grid the lidar does not reach: all NaN, no error
    far = TerrainArea(crs=utm, transform=from_origin(9000.0, 9040.0, 2.0, 2.0),
                      cell_m=2.0, rows=20, cols=20)
    h2, s2 = lidar_shrub_grid(str(p), far)
    assert np.isnan(h2).all() and np.isnan(s2).all()


def test_scrub_lidar_gate_is_optional(tmp_path):
    from types import SimpleNamespace
    from biome_brain.imagery import open_scrub_lidar_kwargs
    area = None                                           # never read without a raster
    no_canopy = SimpleNamespace(sources={"imagery": {"enabled": True}})
    assert open_scrub_lidar_kwargs(no_canopy, area) == {}
    missing = SimpleNamespace(sources={"canopy": {"path": str(tmp_path / "nope.tif")}})
    assert open_scrub_lidar_kwargs(missing, area) == {}
    p = tmp_path / "chm.tif"; p.write_bytes(b"x")
    off = SimpleNamespace(sources={"canopy": {"path": str(p)},
                                   "imagery": {"open_lidar": False}})
    assert open_scrub_lidar_kwargs(off, area) == {}


def test_profile_load_checks_the_scrub_gate_keys(tmp_path):
    # a string "false" left the gate on; a word for a limit stopped a build
    # after the NDVI download: both are refused when the profile loads
    import os
    from biome_brain.profile import ProfileError, load_profile
    src = open(os.path.join(os.path.dirname(__file__), "..", "profiles", "point-sur-20k.yaml"),
               encoding="utf-8").read()
    old = "    open_scrub_to: annual_grassland\n"
    assert old in src
    f = tmp_path / "p.yaml"
    for extra in ('open_lidar: "false"', "open_chm_max_m: high", "open_shrub_max: 1.5",
                  "open_shrub_min_m: -1", "open_chm_max_m: .nan", "open_shrub_max: true"):
        f.write_text(src.replace(old, old + "    " + extra + "\n"), encoding="utf-8")
        with pytest.raises(ProfileError, match="sources.imagery.open_"):
            load_profile(str(f))
    for extra in ("open_lidar: false", "open_chm_max_m: 0.6", "open_shrub_max: 0.2",
                  "open_shrub_min_m: 0"):
        f.write_text(src.replace(old, old + "    " + extra + "\n"), encoding="utf-8")
        load_profile(str(f))


def test_the_scrub_the_lidar_keeps_adds_no_bush(tmp_path, monkeypatch):
    # the lidar gate gives dormant sage back to scrub; the scrub fill grew
    # into it while its cap was not full (+107 bushes in the 5 km window).
    # The bushes stay at what the NDVI rule alone gives
    from types import SimpleNamespace
    from rasterio.crs import CRS
    from rasterio.transform import from_origin
    from biome_brain import enfusion as E
    from biome_brain import features as F
    from biome_brain.area import TerrainArea
    from biome_brain.imagery import open_scrub_to_grass
    n = 120
    area = TerrainArea(crs=CRS.from_epsg(26910), transform=from_origin(0, n * 2.0, 2.0, 2.0),
                       cell_m=2.0, rows=n, cols=n)
    biomes = [SimpleNamespace(code=1, key="redwood", kind="forest", forest_type=None),
              SimpleNamespace(code=2, key="coastal_scrub", kind="scrub", forest_type=None),
              SimpleNamespace(code=3, key="annual_grassland", kind="grass", forest_type=None)]
    bid0 = np.full((n, n), 2, "uint8")
    ndvi = np.full((n, n), 0.4, "float32"); ndvi[:, 40:100] = 0.08   # brown: grass or dormant sage
    chm = np.zeros((n, n), "float32"); chm[:, 70:] = 1.2            # the lidar sees sage east
    shrub = np.zeros((n, n), "float32"); shrub[:, 70:] = 0.9
    gated, _ = open_scrub_to_grass(bid0, ndvi, biomes, "annual_grassland", cell_m=2.0,
                                   chm=chm, shrub=shrub)
    ndvi_only, _ = open_scrub_to_grass(bid0, ndvi, biomes, "annual_grassland", cell_m=2.0)
    assert (gated == 2).sum() > (ndvi_only == 2).sum()
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "dem": np.zeros((n, n), "float32")}
    # the canopy raster itself (uint8 half metres at 1 m): the open-ground
    # bushes stand on its shrub stands (stands.py)
    import rasterio
    chm_file = tmp_path / "chm.tif"
    raw = np.kron(np.rint(chm / 0.5).astype("uint8"), np.ones((2, 2), "uint8"))
    with rasterio.open(str(chm_file), "w", driver="GTiff", width=2 * n, height=2 * n, count=1,
                       dtype="uint8", crs=CRS.from_epsg(26910), nodata=255,
                       transform=from_origin(0, n * 2.0, 1.0, 1.0)) as ds:
        ds.write(raw, 1)
    # the scatter's rule: with output.brush on, the lidar's shrub sets the count
    prof = SimpleNamespace(biomes=biomes, output={"brush": False},
                           sources={"canopy": {"path": str(chm_file)},
                                    "imagery": {"enabled": True, "open_scrub_to": "annual_grassland"}})
    monkeypatch.setattr(E, "canopy_path", lambda p: str(chm_file))
    total = lambda r: sum(r["counts"].values())
    base = F.export_scrub(reg, area, str(tmp_path), profile=prof, biome_id=ndvi_only, ndvi=ndvi,
                          max_count=40000)
    now = F.export_scrub(reg, area, str(tmp_path), profile=prof, biome_id=gated, ndvi=ndvi,
                         max_count=40000)
    # (the NDVI-only grid is rebuilt from the gated one: within a few bushes)
    assert total(base) * 0.97 <= total(now) <= total(base) + max(5, total(base) * 0.002)
    # without the gate (no canopy raster) the fill grows as it always did
    monkeypatch.setattr(E, "canopy_path", lambda p: None)
    free = F.export_scrub(reg, area, str(tmp_path), profile=prof, biome_id=gated, ndvi=ndvi,
                          max_count=40000)
    assert total(free) > total(now)


def test_flat_lidar_water_above_sea_level_is_sea_but_beaches_stay_land():
    # Point Sur: one lidar tile writes its water as a dead-flat 1.14 m, above the
    # 1.0 m sea level; it read as land 14 cm above the water (a pale flat in game)
    from biome_brain.terrain import ocean_land_masks
    nd = -999999.0
    dem = np.full((60, 80), nd, "float32")              # no-return sea on the west
    dem[:, 20:40] = 1.14                                # flat water fill
    dem[:, 40:50] = np.linspace(1.2, 3.0, 10)[None, :]  # a sloping beach
    dem[:, 50:] = 30.0                                  # cliffs, land
    ocean0, land0, _ = ocean_land_masks(dem, nd, 2.0, 100.0, sea_level_m=1.0)
    assert land0[:, 20:40].all()                        # the old rule kept it as land
    ocean, land, _ = ocean_land_masks(dem, nd, 2.0, 100.0, sea_level_m=1.0,
                                      flat_water_max_m=1.6)
    assert ocean[:, :40].all() and not land[:, 20:40].any()
    assert land[:, 40:].all()                           # the beach slopes: still land
    lake = dem.copy(); lake[:, :50] = 30.0; lake[20:30, 60:70] = 1.14   # inland flat
    _o, l2, _ = ocean_land_masks(lake, nd, 2.0, 100.0, sea_level_m=1.0, flat_water_max_m=1.6)
    assert l2[20:30, 60:70].all()                       # not ocean-connected: land


def test_clean_satellite_colours_sea_floor_and_takes_surf_off_the_cliffs():
    rgb = np.zeros((40, 60, 3), "uint8")
    rgb[:, :20] = (230, 235, 240)                       # sun glint on the sea
    rgb[:, 20:30] = (20, 60, 140)                       # deep blue pass
    rgb[:, 30:] = (110, 120, 70)                        # green land
    rgb[:, 30:33] = (240, 240, 240)                     # surf on the cliff foot
    rgb[:, 33:35] = (30, 80, 150)                       # water on land (photo shift)
    rgb[10:12, 50:52] = (245, 245, 245)                 # a white roof inland
    h = np.full((40, 60), 50.0, "float32")
    h[:, :30] = np.linspace(-120, -1, 30)[None, :]      # sea floor rising to the shore
    out, rep = I.clean_satellite(rgb, h, 1.0, 2.5)
    assert rep["sea_px"] == 40 * 30
    # sea: one depth palette, glint and the blue pass gone, shallows lighter
    assert tuple(out[5, 0]) == tuple(I.SEAFLOOR_RGB[-1]) or out[5, 0].max() < 60
    assert out[5, 29].mean() > out[5, 0].mean()
    assert not ((out[:, :30].min(-1) > 185).any())
    # shore: surf and water replaced by the nearest land colour
    assert (out[:, 30:35] == (110, 120, 70)).all()
    # inland white roof (over 40 m from the sea) kept
    assert tuple(out[10, 50]) == (245, 245, 245)


def test_clean_satellite_png_in_strips_matches_one_pass(tmp_path, monkeypatch):
    # a big satellite map is cleaned in overlapping strips (memory); the result
    # must be the same picture as one pass over the whole image
    rasterio = pytest.importorskip("rasterio")
    from affine import Affine
    from PIL import Image
    rng = np.random.default_rng(3)
    rows, cols = 300, 200
    yy, xx = np.mgrid[0:rows, 0:cols]
    shore = 80 + 30 * np.sin(yy / 25.0)                 # a wavy coast, sea to the west
    h = np.where(xx < shore, -0.5 * (shore - xx), 2.0 + 0.1 * (xx - shore)).astype("float32")
    rgb = np.dstack([rng.integers(60, 140, (rows, cols)) for _ in range(3)]).astype("uint8")
    rgb[(xx >= shore) & (xx < shore + 4)] = (240, 240, 240)       # surf on the beach
    rgb[(xx < shore)] = (20, 60, 150)
    def bundle(d):
        d.mkdir()
        prof = {"driver": "GTiff", "height": rows // 2, "width": cols // 2, "count": 1,
                "dtype": "float32", "crs": "EPSG:26910", "nodata": -9999.0,
                "transform": Affine(2.0, 0, 600000, 0, -2.0, 4020000)}
        with rasterio.open(str(d / "heightmap.tif"), "w", **prof) as ds:
            ds.write(h[::2, ::2], 1)
        Image.fromarray(rgb, "RGB").save(str(d / "satellite_map.png"))
        return str(d)
    one = I.clean_satellite_png(bundle(tmp_path / "one"), sea_level_m=0.0)
    monkeypatch.setattr(I, "CLEAN_STRIP_PX", 40 * cols)            # 40-row strips
    strips = I.clean_satellite_png(bundle(tmp_path / "strips"), sea_level_m=0.0)
    a = np.asarray(Image.open(tmp_path / "one" / "satellite_map.png"))
    b = np.asarray(Image.open(tmp_path / "strips" / "satellite_map.png"))
    assert (a != b).any(-1).mean() < 0.002
    assert strips["sea_px"] == one["sea_px"]
    assert abs(strips["shore_fixed_px"] - one["shore_fixed_px"]) <= 0.01 * one["shore_fixed_px"] + 2
