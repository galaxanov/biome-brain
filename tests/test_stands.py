"""Open-ground bushes on the lidar shrub stands (stands.py, features.open_ground_instances)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.crs import CRS                                       # noqa: E402
from rasterio.transform import from_origin                        # noqa: E402

from biome_brain import features as F                             # noqa: E402
from biome_brain import stands as S                               # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402
from biome_brain.lidar import CHM_NODATA                          # noqa: E402

CRS_UTM = CRS.from_epsg(26910)
X0, Y1 = 500000.0, 4000200.0          # NW corner of the test map, 200 m square


def _chm_file(tmp_path, chm, name="chm.tif", x0=X0, y1=Y1, crs=CRS_UTM, res=1.0):
    """A 1 m canopy raster (half metres, like lidar.canopy_height)."""
    path = str(tmp_path / name)
    with rasterio.open(path, "w", driver="GTiff", width=chm.shape[1], height=chm.shape[0],
                       count=1, dtype="uint8", crs=crs, nodata=CHM_NODATA,
                       transform=from_origin(x0, y1, res, res)) as ds:
        ds.write(chm, 1)
    return path


def _area(n=100, cell=2.0):
    return TerrainArea(crs=CRS_UTM, transform=from_origin(X0, Y1, cell, cell),
                       cell_m=cell, rows=n, cols=n)


def _bump(chm, r, c, rad, top_m):
    """A round shrub, `top_m` tall in the middle, at least 0.5 m to its edge."""
    yy, xx = np.ogrid[:chm.shape[0], :chm.shape[1]]
    d = np.hypot(yy - r, xx - c)
    h = np.where(d <= rad, 0.5 + (top_m - 0.5) * (1 - d / max(rad, 1e-9)), 0.0)
    chm[:] = np.maximum(chm, np.rint(h / 0.5).astype("uint8"))


def _scene():
    """200 x 200 m at 1 m: one small clump, one long 6 m wide stand with
    three bumps, a 2 m2 speck, a tree, and an unsurveyed strip in the east."""
    chm = np.zeros((200, 200), "uint8")
    _bump(chm, 30, 30, 1.5, 1.0)                      # small clump (about 9 m2)
    chm[100:106, 20:180] = 2                          # a 960 m2 stand, 1 m tall ...
    for c in (40, 100, 160):                          # ... with three taller bumps
        _bump(chm, 103, c, 2.5, 2.0)
    chm[60, 60:62] = 3                                # 2 m2: too small
    _bump(chm, 150, 60, 3, 9.0)                       # a tree: over 5 m
    chm[:, 190:] = CHM_NODATA                         # no lidar
    return chm


def test_stand_bushes_grow_with_the_root_of_the_area():
    assert list(S.stand_bushes([4, 25, 26, 100, 150, 900, 52759])) == [1, 1, 2, 2, 3, 6, 46]


def test_stand_look_follows_the_canopy_height():
    rng = np.random.default_rng(0)
    h = np.array([0.5, 0.9, 1.0, 1.9, 2.0, 5.0])
    keys, scale = S.stand_look(h, rng)
    assert keys[0] in ("PLACEHOLDER_BUSH_B", "PLACEHOLDER_BUSH_C")
    assert keys[1] in ("PLACEHOLDER_BUSH_B", "PLACEHOLDER_BUSH_C")
    assert keys[2:4] == ["PLACEHOLDER_BUSH_A"] * 2
    assert keys[4:] == ["PLACEHOLDER_CHAPARRAL_A"] * 2
    base = S._stand_scale(h)
    assert base[0] == S.STAND_SCALE[0] and base[0] < base[1] < base[2] < base[3]
    assert base[4] == S.STAND_BIG_SCALE[0] and base[5] == S.STAND_BIG_SCALE[1]
    lo, hi = S.STAND_JITTER
    assert ((scale >= np.round(base * lo, 2) - 1e-9) & (scale <= np.round(base * hi, 2) + 1e-9)).all()


def test_bushes_of_one_canopy_step_are_not_all_one_size():
    # the canopy comes in 0.5 m steps: 500 low clumps of the same height still
    # take many sizes, none smaller than the floor times the jitter
    keys, scale = S.stand_look(np.full(500, 0.5), np.random.default_rng(1))
    assert len(np.unique(scale)) > 10
    assert scale.min() >= round(S.STAND_SCALE[0] * S.STAND_JITTER[0], 2) - 1e-9
    assert scale.max() <= round(S.STAND_SCALE[0] * S.STAND_JITTER[1], 2) + 1e-9
    assert 0.8 <= np.mean(scale) <= 0.9


def test_spots_sit_on_the_stands(tmp_path):
    path = _chm_file(tmp_path, _scene())
    area = _area()
    spots, seen = S.shrub_stand_spots(path, area, np.ones(area.shape, bool))
    x, z, rank = spots["x"], spots["z"], spots["rank"]
    row, col = 200 - z, x                             # 1 m raster rows/cols
    # the small clump: one bush, at its top
    small = np.hypot(row - 30, col - 30) < 3
    assert small.sum() == 1 and rank[small][0] == 0
    assert np.hypot(row[small] - 30.5, col[small] - 30.5)[0] < 1.0
    # the long stand: ceil(sqrt(960 / 25)) = 7 spots would fit, it has the
    # three bumps and the maxima between them, all 5 m apart, the top first
    long_ = (row >= 99) & (row <= 107)
    assert 3 <= long_.sum() <= 7
    assert len(np.unique(spots["stand"][long_])) == 1
    assert (rank[long_] == 0).sum() == 1
    for c in (40, 100, 160):
        assert (np.hypot(row[long_] - 103.5, col[long_] - (c + 0.5)) < 1.5).any()
    px = np.c_[x, z]
    d = np.hypot(*(px[:, None, :] - px[None, :, :]).transpose(2, 0, 1))
    assert d[np.triu_indices(len(px), 1)].min() >= S.STAND_GAP_M - 1e-6
    assert spots["stand_m2"][long_][0] == pytest.approx(6 * 160, abs=40)
    # nothing on the speck, the tree or where no lidar flew
    assert not (np.hypot(row - 60, col - 61) < 3).any()
    assert not (np.hypot(row - 150, col - 60) < 5).any()
    assert not (col >= 190).any()
    assert not seen[:, 95:].any() and seen[:, :95].all()


def test_spots_keep_to_the_ground_mask(tmp_path):
    path = _chm_file(tmp_path, _scene())
    area = _area()
    ground = np.ones(area.shape, bool)
    ground[:, :25] = False                            # west of x = 50 m: not open ground
    spots, _seen = S.shrub_stand_spots(path, area, ground)
    assert (spots["x"] >= 50).all()
    assert not (np.hypot(200 - spots["z"] - 30, spots["x"] - 30) < 3).any()


def test_strips_find_the_same_spots(tmp_path):
    # stands are joined across the strip seams: a stand cut by a seam is still
    # one stand with one top
    chm = _scene()
    chm[20:180, 120:126] = 2                          # a stand running north-south
    _bump(chm, 70, 123, 2.5, 2.2)
    path = _chm_file(tmp_path, chm)
    area = _area()
    ground = np.ones(area.shape, bool)
    whole, _ = S.shrub_stand_spots(path, area, ground)
    strips, _ = S.shrub_stand_spots(path, area, ground, strip_rows=7)
    a = sorted(zip(np.round(whole["x"], 3), np.round(whole["z"], 3), whole["rank"]))
    b = sorted(zip(np.round(strips["x"], 3), np.round(strips["z"], 3), strips["rank"]))
    assert a == b
    assert len(np.unique(strips["stand"])) == len(np.unique(whole["stand"]))


def test_priority_keeps_tops_before_other_spots():
    # every top before any second spot, every second spot before any third,
    # whatever the stand sizes; the big stands' tops before all other tops
    rng = np.random.default_rng(3)
    n = 3000
    m2 = np.exp(rng.uniform(np.log(4), np.log(60_000), n))
    rank = rng.integers(0, 4, n)
    first = np.zeros(n, bool)
    first[rng.choice(n, 50, replace=False)] = True
    p = S.stand_priority(rank, m2, rng, first=first)
    tier = np.where(first, 0, np.where(rank > 0, 2 + rank, np.where(m2 >= S.STAND_KEEP_M2, 1, 2)))
    order = np.argsort(-p, kind="stable")
    assert (np.diff(tier[order]) >= 0).all()


def test_priority_favours_the_bigger_stands_among_the_tops():
    rng = np.random.default_rng(4)
    m2 = np.r_[np.full(2000, 4.0), np.full(2000, 400.0)]
    keep = np.argsort(-S.stand_priority(np.zeros(4000, int), m2, rng))[:1000]
    big = (m2[keep] == 400.0).mean()
    assert 0.8 < big < 0.99                           # weight 20 vs 2, not all-or-nothing


def _ground_scene():
    biomes = [SimpleNamespace(code=1, kind="grass", key="annual_grassland"),
              SimpleNamespace(code=2, kind="forest", key="redwood")]
    bid = np.ones((100, 100), "uint8")
    reg = {"land": np.ones((100, 100), bool), "dem": np.full((100, 100), 8.0, "float32"),
           "dist_coast_m": np.full((100, 100), 2000.0, "float32"),
           "elev": np.full((100, 100), 8.0, "float32")}
    return bid, reg, biomes


def test_open_ground_bushes_go_on_the_stands_with_a_canopy(tmp_path):
    path = _chm_file(tmp_path, _scene())
    area = _area()
    bid, reg, biomes = _ground_scene()
    stats = {}
    dunes, grass = F.open_ground_instances(bid, area, reg, biomes, canopy=path, stats=stats)
    assert not dunes
    lidar = [b for b in grass if b["x"] < 190]
    grid = [b for b in grass if b["x"] >= 190]
    # the stands: the clump and the long stand, nothing else on surveyed ground
    assert len(lidar) == stats["stand_bushes"] and 4 <= len(lidar) <= 8
    assert stats["lidar_stands"] == 2 and stats["stands_with_bush"] == 2
    for b in lidar:
        r = 200 - b["z"]
        assert np.hypot(r - 30, b["x"] - 30) < 3 or 99 <= r <= 107
        assert b["y"] == 8.0
    # the unsurveyed strip keeps the grid (16 m, a third kept: a few bushes)
    assert stats["grid_bushes"] == len(grid)
    # without a canopy: the grid everywhere, as before
    _d, g2 = F.open_ground_instances(bid, area, reg, biomes)
    assert len(g2) > 3 * len(lidar)


def test_open_ground_budget_keeps_every_stand_top_first(tmp_path):
    chm = np.zeros((200, 200), "uint8")
    for r in range(10, 190, 12):                      # 15 x 15 small clumps
        for c in range(10, 190, 12):
            _bump(chm, r, c, 1.5, 1.0)
    chm[100:110, 2:198] = np.maximum(chm[100:110, 2:198], 2)   # one big stand joins a row
    path = _chm_file(tmp_path, chm)
    area = _area()
    bid, reg, biomes = _ground_scene()
    stats = {}
    spots, _seen = S.shrub_stand_spots(path, area, np.ones(area.shape, bool))
    m2 = dict(zip(spots["stand"], spots["stand_m2"]))
    big = {k for k, v in m2.items() if v >= S.STAND_KEEP_M2}
    assert len(big) == 1 and len(m2) > 150
    for budget in (150, len(m2) + 5):
        _d, grass = F.open_ground_instances(bid, area, reg, biomes, canopy=path,
                                            max_count=budget, stats=stats)
        assert len(grass) == budget == stats["stand_bushes"]
        kept = {(round(b["x"], 3), round(b["z"], 3)) for b in grass}
        on = np.array([(round(x, 3), round(z, 3)) in kept
                       for x, z in zip(spots["x"], spots["z"])])
        tops = spots["rank"] == 0
        # the big stand keeps its top, and no second spot while a top is left out
        assert on[tops & np.isin(spots["stand"], list(big))].all()
        if budget < len(m2):
            assert stats["stands_with_bush"] == budget and not on[~tops].any()
        else:
            assert on[tops].all() and on[~tops].sum() == 5


def test_export_scrub_gives_the_stands_a_bigger_share(tmp_path, monkeypatch):
    seen = {}

    def fake_open(*a, max_count=0, canopy=None, **kw):
        seen["open"], seen["canopy"] = max_count, canopy
        row = {"prefab": "PLACEHOLDER_BUSH_A", "kind": "scrub", "x": 0.0, "z": 0.0,
               "y": 0.0, "yaw": 0.0, "scale": 1.0}
        return [dict(row)] * 30, [dict(row)] * (max_count - 30)

    def fake_scrub(*a, max_count, **kw):
        seen["scrub"] = max_count
        return []

    import biome_brain.enfusion as E
    monkeypatch.setattr(F, "open_ground_instances", fake_open)
    monkeypatch.setattr(F, "scrub_instances", fake_scrub)
    monkeypatch.setattr(F, "_scrub_codes", lambda biomes: {})
    monkeypatch.setattr(F, "write_object_csv", lambda out, path: path)
    profile = SimpleNamespace(biomes=[])
    monkeypatch.setattr(E, "canopy_path", lambda p: "chm.tif")
    rep = F.export_scrub({}, None, str(tmp_path), profile=profile, biome_id=1, max_count=40_000)
    # the scrub fill gets what the open ground left of the 40,000
    assert seen == {"open": 10_000, "canopy": "chm.tif", "scrub": 30_000}
    assert rep["counts"]["dune_bushes"] + rep["counts"]["grassland_bushes"] == 10_000
    monkeypatch.setattr(E, "canopy_path", lambda p: None)
    F.export_scrub({}, None, str(tmp_path), profile=profile, biome_id=1, max_count=40_000)
    assert seen == {"open": 4_000, "canopy": None, "scrub": 36_000}


def test_dune_stands_all_keep_their_top_under_the_budget(tmp_path):
    chm = np.zeros((200, 200), "uint8")
    for r in range(10, 190, 12):                      # 15 x 15 small clumps
        for c in range(10, 190, 12):
            _bump(chm, r, c, 1.5, 1.0)
    path = _chm_file(tmp_path, chm)
    area = _area()
    bid, reg, biomes = _ground_scene()
    bid[:, :50] = 0                                   # west quarter: no biome, by the sea
    reg["dist_coast_m"][:, :50] = 100.0               # vegetated dune (enfusion.dune_mask)
    stats = {}
    dunes, grass = F.open_ground_instances(bid, area, reg, biomes, canopy=path,
                                           max_count=200, stats=stats)
    assert len(dunes) + len(grass) == 200
    assert len(dunes) == 15 * 8                       # every clump west of x = 100 m
    assert all(b["x"] < 100 for b in dunes) and all(b["x"] >= 100 for b in grass)


def test_a_canopy_in_another_crs_leaves_the_grid(tmp_path, capsys):
    # a canopy raster not in the map's CRS gives no stand spots and surveys no
    # cell, so open_ground_instances keeps the grid everywhere (with a note)
    chm = _scene()
    path = _chm_file(tmp_path, chm, crs=CRS.from_epsg(4326), x0=-123.0, y1=37.0, res=1e-5)
    area = _area()
    spots, seen = S.shrub_stand_spots(path, area, np.ones(area.shape, bool))
    assert len(spots["x"]) == 0 and not seen.any()
    assert "EPSG:4326" in capsys.readouterr().out
    bid, reg, biomes = _ground_scene()
    stats = {}
    _d, grass = F.open_ground_instances(bid, area, reg, biomes, canopy=path, stats=stats)
    _d, g2 = F.open_ground_instances(bid, area, reg, biomes)
    assert stats["stand_bushes"] == 0 and stats["grid_bushes"] == len(grass) == len(g2)
