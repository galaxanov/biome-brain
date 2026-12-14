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
