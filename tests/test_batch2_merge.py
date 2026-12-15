"""The second ground batch together with the first: shrub stands and dune
fields share the open-ground bushes, the edge and headland paint respect the
first batch's surfaces (green / bare grass, the dune fields)."""

from __future__ import annotations

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import features as F                      # noqa: E402
from biome_brain.lidar import CHM_NODATA                   # noqa: E402

from test_ground_surfaces import _BIOMES, _area, _dune_scene   # noqa: E402


def _chm(tmp_path, n_m=200):
    """A 1 m canopy (half metres) over the 200 m test map: a clump every 8 m."""
    chm = np.zeros((n_m, n_m), "uint8")
    for r in range(4, n_m, 8):
        for c in range(4, n_m, 8):
            chm[r - 1:r + 2, c - 1:c + 2] = 2         # 1 m tall, 9 m2
    path = str(tmp_path / "chm.tif")
    with rasterio.open(path, "w", driver="GTiff", width=n_m, height=n_m, count=1,
                       dtype="uint8", crs=rasterio.crs.CRS.from_epsg(26910),
                       nodata=CHM_NODATA, transform=from_origin(0, n_m, 1, 1)) as ds:
        ds.write(chm, 1)
    return path


def test_stand_bushes_and_dune_fields_share_the_open_ground(tmp_path):
    bid, reg, ndvi, field = _dune_scene()
    area = _area()
    chm = _chm(tmp_path)
    f = E.dune_field_masks(bid, reg, area, _BIOMES, [field], ndvi)
    cell = lambda r: (int((200 - r["z"]) / 2), int(r["x"] / 2))
    for budget in (0, 300):
        stats = {}
        d1, g1 = F.open_ground_instances(bid, area, reg, _BIOMES, ndvi=ndvi, canopy=chm,
                                         dune_fields=[field], max_count=budget, stats=stats)
        d0, g0 = F.open_ground_instances(bid, area, reg, _BIOMES, ndvi=ndvi, canopy=chm,
                                         max_count=budget)
        assert d1 and g1 and stats["lidar_stands"] > 0
        # the field's dune grass takes dune bushes on its stands, grass none
        assert all(f["dune"][cell(r)] for r in d1 if f["field"][cell(r)])
        assert not any(f["field"][cell(r)] for r in g1)
        assert not any(f["sand"][cell(r)] for r in d1 + g1)
        # the bushes move, none are added, the budget holds
        assert len(d1) + len(g1) <= len(d0) + len(g0)
        if budget:
            assert len(d1) + len(g1) <= budget


def test_edge_paint_takes_the_split_grass_and_leaves_the_dune_fields():
    from biome_brain.groundedges import is_grass
    for s in ("grass", "dry_grass", "dry_grass_green", "dry_grass_bare", "rocky_grass"):
        assert is_grass(s), s
    for s in ("sand", "dune", "water_edge", "rock", "sage_scrub", "oak_floor", "road_bed"):
        assert not is_grass(s), s


def test_headland_rock_wins_over_the_grass_split_and_the_dune_field():
    n = 100
    area = _area(n=n)
    bid = np.full((n, n), 3, np.uint8)                # annual grass
    slope = np.zeros((n, n), "float32"); slope[30:70, 30:70] = 40.0
    reg = {"land": np.ones((n, n), bool), "slope_deg": slope,
           "elev": np.full((n, n), 20.0), "dem": np.full((n, n), 20.0)}
    zone = [{"name": "t", "center": [100.0, 100.0], "radius_m": 150.0}]
    field = {"name": "f", "polygon": [(-10, -10), (210, -10), (210, 210), (-10, 210)],
             "relief_m": 0.0, "max_elev_m": 50.0}
    for ndvi, fields, ground in ((0.3, None, "dry_grass_green"), (0.15, [field], "dune")):
        nd = np.full((n, n), ndvi, "float32")
        m = E.build_surface_masks(bid, reg, area, _BIOMES, ndvi=nd, headlands=zone,
                                  dune_fields=fields)
        rock = m["rock"] > 0
        assert rock[35:65, 35:65].all()               # 40 degrees, green: rock on a headland
        assert (m[ground] > 0)[5:20, 5:20].all()      # the flat ground keeps its paint
        for s in ("dry_grass", "dry_grass_green", "dry_grass_bare", "dune", "sand",
                  "water_edge", "rocky_grass"):
            if s in m:
                assert not (m[s][rock] > 0).any(), s


# --------------------------------------------------------------------------- #
# the first batch's look caveats: hard dune edges, the mint lawn, pale discs
# --------------------------------------------------------------------------- #
def test_cell_random_is_fixed_to_the_world():
    t = _area(n=100).transform
    a = E.cell_random(t, slice(0, 100), slice(0, 100), seed=3)
    b = E.cell_random(t, slice(40, 60), slice(10, 90), seed=3)
    assert (a[40:60, 10:90] == b).all() and 0 <= a.min() and a.max() < 1
    assert 0.45 < a.mean() < 0.55 and np.abs(np.diff(a, axis=1)).mean() > 0.2   # white, not smooth


def test_fray_edges_dithers_a_band_and_keeps_the_area():
    n = 100
    m = np.zeros((n, n), bool); m[:, :50] = True
    rnd = E.cell_random(_area(n=n).transform, slice(0, n), slice(0, n), seed=1)
    f = E.fray_edges(m, 2.0, 8.0, rnd)
    assert f[:, :46].all() and not f[:, 54:].any()        # far from the edge: as it was
    band = f[:, 46:54]
    assert 0.35 < band.mean() < 0.65                       # a speckled band, about as much
    assert band[:, 0].mean() > 0.8 and band[:, -1].mean() < 0.2
    # where it may not grow, the edge stays put
    g = E.fray_edges(m, 2.0, 8.0, rnd, allowed=m)
    assert (g == m).all()


def test_small_bare_discs_are_left_golden():
    n = 120
    dry = np.ones((n, n), bool)
    ndvi = np.full((n, n), 0.12, "float32")
    yy, xx = np.ogrid[:n, :n]
    ndvi[np.hypot(yy - 30, xx - 30) <= 2.5] = -0.2        # a 10 m disc
    ndvi[np.hypot(yy - 80, xx - 80) <= 15] = -0.2         # a 60 m patch
    _g, bare = E.grass_mottling(dry, ndvi, 2.0, transform=_area(n=n).transform)
    assert not bare[20:41, 20:41].any()                   # the pale disc is gone
    assert bare[73:88, 73:88].all()                       # the big patch stays...
    rim = np.abs(np.hypot(yy - 80, xx - 80) - 15) <= 1.5
    assert 0.2 < bare[rim].mean() < 0.8                   # ...with a ragged rim


def test_green_pasture_and_the_swale_are_olive_not_the_stock_lawn():
    bid, reg, ndvi, field = _dune_scene()
    bid[:, 70:] = 4                                       # pasture east, green
    ndvi[:, 70:] = 0.4
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, dune_fields=[field])
    assert "grass" not in m or not (m["grass"][:, 70:] > 0).any()
    assert (m["dry_grass_green"][:, 72:] > 0).all()
    assert "water_edge" not in m                          # the swale too


def test_bare_scrub_rock_adds_no_crumbs():
    """The bare-scrub rule (38 degrees) adds rock only in patches of
    SCRUB_BARE_MIN_PATCH_M2 or more: one noisy NDVI pixel is no rock (each
    crumb is one more material in its 64 m terrain block). A small bare spot
    beside the other rules' rock is not added either: only the cells this
    rule adds are measured."""
    from biome_brain import headland as H
    n = 60
    slope = np.full((n, n), 45.0)
    ndvi = np.full((n, n), 0.5)
    ndvi[5, 5] = 0.0                       # one bare pixel: 4 m2 at 2 m
    ndvi[20:30, 20:30] = 0.0               # 400 m2 bare patch
    ndvi[40:42, 40:42] = 0.0               # 16 m2 beside other rock
    scrub = np.ones((n, n), bool)
    land = np.ones((n, n), bool)
    other = np.zeros((n, n), bool)
    other[40:50, 42:50] = True
    raw = H.scrub_bare_rock(slope, ndvi, scrub, land)
    assert raw[5, 5] and raw[40, 40]       # without cell_m: the old cell rule
    got = H.scrub_bare_rock(slope, ndvi, scrub, land, rock=other, cell_m=2.0)
    assert not got[5, 5]
    assert got[20:30, 20:30].all()
    assert not got[40:42, 40:42].any()
    assert H.SCRUB_BARE_MIN_PATCH_M2 == 300.0


def test_frayed_edges_come_in_clumps_the_paint_blur_keeps():
    """Single random cells vanish in the writer's 3 m blur (the edge was one
    crisp contour again in the game): clump_random keeps neighbours together,
    spreads over 0..1 and is fixed to the world."""
    t = _area(n=200).transform
    a = E.clump_random(t, slice(0, 200), slice(0, 200), seed=3)
    assert np.array_equal(a[40:60, 10:90], E.clump_random(t, slice(40, 60), slice(10, 90), seed=3))
    assert 0.0 <= a.min() and a.max() < 1.0
    counts = np.histogram(a, bins=4, range=(0, 1))[0] / a.size
    assert counts.min() > 0.15 and counts.max() < 0.35
    near = np.corrcoef(a[:, :-1].ravel(), a[:, 1:].ravel())[0, 1]
    cell = E.cell_random(t, slice(0, 200), slice(0, 200), seed=3)
    assert near > 0.6 > 0.1 > abs(np.corrcoef(cell[:, :-1].ravel(), cell[:, 1:].ravel())[0, 1])


def test_scrub_and_dune_field_interlock_in_paint_only():
    """Scrub met the sand along its biome's hard edge. Paint crosses it both
    ways; the field itself (and so the bushes) does not change."""
    bid, reg, ndvi, field = _dune_scene()
    bid[:, :20] = 2                                    # scrub wide enough for the band
    f = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field], ndvi)
    assert f["scrub_out"].any() and f["scrub_in"].any()
    assert (bid[f["scrub_out"]] == 2).all() and f["field"][f["scrub_in"]].all()
    half = int(E.DUNE_SCRUB_FRAY_M / 2 / 2) + 1
    assert not f["scrub_out"][:, :20 - half].any() and not f["scrub_in"][:, 20 + half:].any()
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, dune_fields=[field])
    scrub = next(n for n in ("scrub", "sage_scrub", "chaparral") if n in m)
    assert m["dune"][f["scrub_out"]].all() and not m[scrub][f["scrub_out"]].any()
    assert m[scrub][f["scrub_in"]].all() and not m["sand"][f["scrub_in"]].any()


def test_green_dune_grass_is_painted_olive_wherever_it_stands():
    """Beach grass blades on green ground read as mint: over
    DUNE_GREEN_NDVI_MIN they are painted as the swale, crest or hollow, and
    still count as dune ground for the bushes."""
    bid, reg, ndvi, field = _dune_scene()
    ndvi[:, 30:45] = 0.4
    f = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field], ndvi)
    g = f["green"]
    assert g.any() and f["dune"][g].all()
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, dune_fields=[field])
    g = g & ~f["scrub_in"]
    assert m[E.DUNE_SWALE_SURFACE][g].all() and not m["dune"][g].any()
