"""beach.py: Carmel's white sand beach (profile output.beach) and the game's
sea level (terrain.ocean.sea_to_zero_m). Both are off unless a profile sets
them, so every other profile (Point Sur above all) builds as before."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace as B

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import beach as BE                        # noqa: E402
from biome_brain import enfusion as E                      # noqa: E402
from biome_brain import imagery as I                       # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import ProfileError, load_profile  # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
CFG = BE.beach_settings({"beach": {}})


def _area(cell=2.0, n=50):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, n * cell, cell, cell), cell_m=cell,
                       rows=n, cols=n)


def _coast(n=50):
    """Sea in the west 10 columns, a no-biome beach in columns 10-29 (white,
    bare; past the 30 m beach band from column 25), vegetated dune in 30-34,
    a grass biome east of that."""
    land = np.ones((n, n), bool)
    land[:, :10] = False
    bid = np.zeros((n, n), "uint8")
    bid[:, 35:] = 1
    dc = np.zeros((n, n), "float32")
    dc[:, 10:] = (np.arange(n - 10) * 2.0 + 1.0)[None, :]
    z = np.where(land, 1.2 + 0.1 * np.maximum(np.arange(n) - 10, 0)[None, :], -0.3).astype("float32")
    reg = {"land": land, "ocean": ~land, "dist_coast_m": dc, "dem": z, "elev": z,
           "slope_deg": np.zeros((n, n), "float32")}
    ndvi = np.full((n, n), -0.02, "float32")
    ndvi[:, 30:35] = 0.3
    ndvi[:, 35:] = 0.2
    rgb = np.full((n, n, 3), 240, "uint8")
    rgb[:, 30:] = (90, 110, 80)
    return bid, reg, ndvi, rgb


def _biomes():
    return [B(code=1, key="annual_grassland", kind="grass", claims={}, mix=[],
              claim_codes=lambda src: [])]


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def test_settings_are_off_unless_set():
    assert BE.beach_settings({}) is None
    assert BE.beach_settings({"beach": {"enabled": False}}) is None
    assert BE.beach_settings({"beach": True}) == BE.BEACH_DEFAULTS
    cfg = BE.beach_settings({"beach": {"sand_ndvi_max": 0.08}})
    assert cfg["sand_ndvi_max"] == 0.08 and cfg["foam_blue_min"] == 5.0
    for bad in ({"sand_ndvi_max": "a"}, {"nope": 1}, {"seam_slope": -1}, {"foam_blue_min": True}):
        with pytest.raises(ValueError):
            BE.beach_settings({"beach": bad})


def test_sea_to_zero_setting():
    raw = {"terrain": {"ocean": {"sea_level_m": 1.0}}}
    assert BE.sea_to_zero_m(raw) == 0 and BE.bundle_sea_level(raw) == 0.0    # the shore step is on
    raw["output"] = {"shoreline": False}
    assert BE.bundle_sea_level(raw) == 1.0
    raw["terrain"]["ocean"]["sea_to_zero_m"] = 4.0
    assert BE.sea_to_zero_m(raw) == 4.0 and BE.bundle_sea_level(raw) == 0.0
    raw["terrain"]["ocean"]["sea_to_zero_m"] = 0.5          # under the sea level
    with pytest.raises(ValueError):
        BE.sea_to_zero_m(raw)


@pytest.mark.parametrize("name", ["point-sur-20k", "big-sur", "ca-central-coast"])
def test_other_profiles_have_no_beach_and_the_shore_step(name):
    p = load_profile(os.path.join(ROOT, "profiles", f"{name}.yaml"))
    assert BE.beach_settings(p.output) is None
    assert BE.sea_to_zero_m(p.raw) == 0
    assert BE.bundle_sea_level(p.raw) == 0.0              # output.shoreline is on by default
    sea = float(p.raw["terrain"]["ocean"].get("sea_level_m", 0.0))
    # the heights come back untouched
    z = np.linspace(-5, 10, 64, dtype="float32").reshape(8, 8)
    ocean = z < sea
    out, rep = BE.shore_heights(z, ~ocean, ocean, 2.0, p)
    assert rep == {} and np.array_equal(out, z)


def test_carmel_profile_sets_the_beach():
    p = load_profile(os.path.join(ROOT, "profiles", "carmel.yaml"))
    assert BE.beach_settings(p.output) is not None
    assert BE.sea_to_zero_m(p.raw) > p.raw["terrain"]["ocean"]["sea_level_m"]
    assert BE.bundle_sea_level(p.raw) == 0.0


def test_a_bad_beach_stops_the_profile_load(tmp_path):
    text = open(os.path.join(ROOT, "profiles", "carmel.yaml"), encoding="utf-8").read()
    bad = text.replace("sand_ndvi_max: 0.05", "sand_ndvi_max: lots")
    assert bad != text
    p = tmp_path / "bad.yaml"
    p.write_text(bad, encoding="utf-8")
    with pytest.raises(ProfileError, match="output.beach"):
        load_profile(str(p))


# --------------------------------------------------------------------------- #
# sand, not dune
# --------------------------------------------------------------------------- #
def test_bright_bare_coast_is_sand_and_never_dune():
    bid, reg, ndvi, rgb = _coast()
    sand = BE.sand_mask(bid, reg, ndvi, CFG, rgb)
    assert sand[:, 11:29].all()                    # the white beach
    assert not sand[:, 30:].any()                  # vegetated dune and grass
    assert not sand[:, :10].any()                  # the sea
    # the old rule called the white sand (NDVI -0.02) past the beach band dune
    old = E.dune_mask(bid, reg, ndvi)
    assert old[:, 25:29].all()
    new = E.dune_mask(bid, reg, ndvi, sand=sand)
    assert not new[:, 11:29].any() and new[:, 30:35].all()


def test_a_dark_bare_cell_is_not_beach_sand():
    bid, reg, ndvi, rgb = _coast()
    rgb[:, 24:27] = 60                             # asphalt, dark rock
    sand = BE.sand_mask(bid, reg, ndvi, CFG, rgb)
    assert not sand[:, 24:27].any() and sand[:, 11:23].all()
    # without the colours NDVI alone decides
    assert BE.sand_mask(bid, reg, ndvi, CFG)[:, 24:27].all()


def test_surface_masks_paint_the_beach_sand():
    bid, reg, ndvi, rgb = _coast()
    area = _area()
    before = E.build_surface_masks(bid, reg, area, _biomes(), ndvi=ndvi)
    after = E.build_surface_masks(bid, reg, area, _biomes(), ndvi=ndvi, beach=CFG, rgb=rgb)
    assert (before["dune"][:, 25:29] > 0).all()
    assert not (after["dune"][:, 11:29] > 0).any()
    assert (after["sand"][:, 11:29] > 0).all()
    assert (after["dune"][:, 30:35] > 0).all()     # the vegetated dune stays
    # nothing else moves
    for k in before:
        if k not in ("sand", "dune"):
            assert np.array_equal(before[k], after[k]), k


def test_no_dune_bushes_on_the_beach_sand():
    from biome_brain.features import open_ground_instances
    bid, reg, ndvi, rgb = _coast(n=60)
    area = _area(n=60)
    sand = BE.sand_mask(bid, reg, ndvi, CFG, rgb)
    d0, _ = open_ground_instances(bid, area, reg, _biomes(), ndvi=ndvi)
    d1, _ = open_ground_instances(bid, area, reg, _biomes(), ndvi=ndvi, sand=sand)
    on_sand = [r for r in d0 if sand[int((120 - r["z"]) / 2), int(r["x"] / 2)]]
    assert on_sand and len(d1) < len(d0)
    assert not [r for r in d1 if sand[int((120 - r["z"]) / 2), int(r["x"] / 2)]]


# --------------------------------------------------------------------------- #
# heights: the waterline ramp and the game's sea level
# --------------------------------------------------------------------------- #
def test_to_zero_moves_the_sea_level_line_and_keeps_high_ground():
    z = np.array([[-3.0, -0.2, 0.5, 1.0, 1.5, 2.5, 4.0, 9.0]], "float32")
    ocean = z < 1.0
    out = BE.to_zero(z, ocean, 1.0, 4.0)
    assert (out[ocean] <= -BE.SEA_UNDER_M).all()
    assert out[0, 0] == pytest.approx(-4.0)
    assert out[0, 3] == pytest.approx(0.0, abs=1e-6)      # the sea_level_m line at 0
    assert out[0, 6] == pytest.approx(4.0) and out[0, 7] == pytest.approx(9.0)
    assert (np.diff(out[0]) > 0).all()                    # no step, no pit
    # an inland hollow under sea level stays over the game's sea
    hollow = BE.to_zero(np.array([[0.5]], "float32"), np.array([[False]]), 1.0, 4.0)
    assert hollow[0, 0] == pytest.approx(BE.LAND_OVER_M)


def test_the_ramp_closes_the_lidar_coned_step():
    n = 30
    z = np.zeros((4, n), "float32")
    z[:, 15:] = 1.16 + 0.05 * np.arange(n - 15)[None, :]  # lidar beach face
    z[:, :15] = 0.05                                      # CoNED, near 0 m
    land = z >= 1.0
    sand = land.copy()
    out, up = BE.seam_ramp(z, land, ~land, sand, 2.0, CFG)
    assert up[:, 14].all()
    assert z[0, 15] - z[0, 14] > 1.0                      # the step before
    row = out[0, :16]
    assert (np.diff(row) >= -1e-6).all()                  # rises steadily to the land
    assert np.max(np.diff(row)) < 0.4                     # and no step left
    assert out[0, 14] < 1.16                              # never over the shore
    # a rocky shore (no sand) is left as it is
    out2, up2 = BE.seam_ramp(z, land, ~land, np.zeros_like(land), 2.0, CFG)
    assert not up2.any() and np.array_equal(out2, z)


def test_shore_heights_for_carmel():
    p = load_profile(os.path.join(ROOT, "profiles", "carmel.yaml"))
    bid, reg, ndvi, rgb = _coast()
    z = reg["dem"]
    out, rep = BE.shore_heights(z, reg["land"], reg["ocean"], 2.0, p, biome_id=bid,
                                reg=reg, ndvi=ndvi, rgb=rgb, log=lambda *a: None)
    assert rep["seam_cells"] > 0 and rep["sea_to_zero"]["top_m"] == 4.0
    assert (out[reg["ocean"]] < 0).all() and (out[reg["land"]] > 0).all()
    assert out[0, -1] == pytest.approx(z[0, -1])           # 4.1 m: over top_m


def test_the_ramp_runs_under_the_games_sea_level():
    """Carmel: lidar edge at 1.16 m, CoNED at 0 m, sea level 1.0 m. In the
    game's heights the edge is 0.21 m; the sea by it must stay under 0 and
    meet it with no more than the 0.26 m left between 0.21 and -0.05."""
    p = load_profile(os.path.join(ROOT, "profiles", "carmel.yaml"))
    n = 40
    z = np.zeros((8, n), "float32")
    z[:, 20:] = 1.16 + 0.05 * np.arange(n - 20)[None, :]
    z[:, :20] = 0.0
    land = z >= 1.0
    bid = np.zeros(z.shape, "uint8")
    reg = {"land": land, "ocean": ~land, "dem": z, "elev": z,
           "dist_coast_m": np.where(land, 40.0, 0.0).astype("float32"),
           "developed": np.zeros(z.shape, bool)}
    ndvi = np.where(land, -0.02, 0.0).astype("float32")
    rgb = np.full(z.shape + (3,), 240, "uint8")
    out, rep = BE.shore_heights(z, land, ~land, 2.0, p, biome_id=bid, reg=reg,
                                ndvi=ndvi, rgb=rgb, log=lambda *a: None)
    assert rep["seam_cells"] > 0
    assert (out[~land] <= -BE.SEA_UNDER_M + 1e-6).all()
    assert out[4, 20] == pytest.approx(0.11, abs=0.01)    # the toe: 0.1 x 1 m, 0.9 of it
    assert out[4, 20] - out[4, 19] < 0.2
    assert rep["toe_cells"] > 0
    assert (out[4, 20:] > 0).all()                         # the land stays land
    assert (np.diff(out[4, 10:21]) >= -1e-6).all()


# --------------------------------------------------------------------------- #
# the satellite map's shore
# --------------------------------------------------------------------------- #
def _shore_image():
    rgb = np.zeros((10, 30, 3), "uint8")
    rgb[:, :10] = (40, 60, 80)                       # sea
    rgb[:, 10:20] = (240, 242, 240)                  # white sand
    rgb[:, 12] = (241, 250, 253)                     # a line of surf on the sand
    rgb[:, 13] = (162, 199, 191)                     # turquoise swash
    rgb[:, 20:] = (90, 110, 80)                      # land plants
    rgb[0, 25] = (230, 120, 170)                     # a pink towel
    h = np.full((10, 30), 3.0, "float32")
    h[:, :10] = -1.0
    return rgb, h


def test_white_sand_is_not_surf_with_the_beach_settings():
    rgb, h = _shore_image()
    old, _ = I.clean_satellite(rgb, h, 0.0, 1.0)
    # the old rule took the white sand for foam and filled it from the plants
    assert (old[:, 15] != rgb[:, 15]).any()
    new, rep = I.clean_satellite(rgb, h, 0.0, 1.0, beach=CFG)
    assert (new[:, 14:20] == rgb[:, 14:20]).all()   # the sand keeps its colour
    assert (new[:, 12] != rgb[:, 12]).any()         # the surf goes
    assert (new[:, 13] != rgb[:, 13]).any()         # and so does the swash
    assert new[:, 12:14].mean() > 200               # filled with sand, not plants
    assert rep["shallows_blended_px"] > 0


def test_shallows_start_at_the_beach_colour():
    rgb, h = _shore_image()
    h[:, :10] = -np.linspace(3.0, 0.1, 10)[None, :]  # shoaling toward the beach
    new, _ = I.clean_satellite(rgb, h, 0.0, 1.0, beach=CFG)
    assert new[0, 9].mean() > new[0, 0].mean() + 40  # pale by the sand, dark offshore
    old, _ = I.clean_satellite(rgb, h, 0.0, 1.0)
    assert (old[:, :10] == new[:, :10]).sum() < new[:, :10].size


# --------------------------------------------------------------------------- #
# props
# --------------------------------------------------------------------------- #
def test_a_stair_flight_goes_where_the_bluff_fits_it():
    from shapely.geometry import LineString
    area = _area(cell=1.0, n=60)
    z = np.zeros((60, 60), "float32")
    x = np.arange(60)
    # a bluff falling 45 degrees from x=20 to x=23 (3 m), flat above and below
    prof = np.clip(23 - x, 0, 3).astype("float32") + 1.0
    z[:] = prof[None, :]
    ocean = np.zeros((60, 60), bool)
    ocean[:, 50:] = True
    line = LineString([(30.5, 30.5), (10.5, 30.5)])
    rows, notes = BE.stair_rows([line], z, area, ocean)
    assert notes["flights"] == 1 and len(rows) == 1
    r = rows[0]
    assert 19.0 <= r["x"] <= 21.5 and r["yaw"] == pytest.approx(90.0)   # downhill, east
    # a gentle slope takes none
    z2 = (5.0 - 0.1 * x[None, :].repeat(60, 0)).astype("float32")
    assert BE.stair_rows([line], z2, area, ocean)[0] == []


def test_the_plugin_sinks_only_the_placeholder_rocks():
    src = open(os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain",
                            "BB_Features.c"), encoding="utf-8").read()
    assert re.search(r'kind == "rocks" && placeholder && nums\.Count\(\) < 8\)[^\n]*\s*pos\[1\] = pos\[1\] - ROCK_SINK_M', src)


def test_beach_props_are_stock_models():
    names = [r for r, _d, _l in BE.STAIR_MODELS] + list(BE.DRIFTWOOD)
    catalogue = os.path.join(os.path.expanduser("~"), "BiomeBrain", "bench", "prefabs.txt")
    for n in names:
        assert re.match(r"^\{[0-9A-F]{16}\}Prefabs/.+\.et$", n), n
    if os.path.exists(catalogue):
        have = set(open(catalogue, encoding="utf-8").read().split())
        for n in names:
            assert n in have, n
