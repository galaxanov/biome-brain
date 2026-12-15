"""The season of the grass (season.py): a name in output.season, --season or
`biome-brain season`. It starts from the satellite photo, moves only the grass,
moves the map and the ground paint together, and goes back without a trace."""

from __future__ import annotations

import inspect
import json
import os

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")

from PIL import Image                                      # noqa: E402

from biome_brain import cli, season as S                   # noqa: E402
from biome_brain.enfusion import build_surface_layers, grass_mottling, write_ndvi_png, write_surface_masks  # noqa: E402
from biome_brain.grasscolor import green_index, photo_grid   # noqa: E402
from biome_brain.manifest import WEATHER_MACHINES          # noqa: E402

from test_ground_surfaces import _area                     # noqa: E402

N, CELL = 300, 4.0


def test_settings():
    assert S.season_settings(None) == S.season_settings({}) == {"name": "satellite", "strength": 1.0, "weather": True}
    assert S.season_settings({"season": "Indian Summer"})["name"] == "indian-summer"
    assert S.season_settings({"season": "autumn"})["name"] == "indian-summer"
    got = S.season_settings({"season": {"name": "spring", "strength": 0.5, "weather": False}})
    assert got == {"name": "spring", "strength": 0.5, "weather": False}
    for bad in ("monsoon", 3, True, {"name": "spring", "strength": 2}, {"name": "spring", "strength": True},
                {"name": "spring", "weather": "no"}, {"name": "spring", "colour": 1}, ["spring"]):
        with pytest.raises(ValueError):
            S.season_settings({"season": bad})


def test_a_bad_season_stops_the_profile_load(tmp_path):
    from biome_brain.profile import ProfileError, load_profile
    src = open(os.path.join(os.path.dirname(__file__), "..", "profiles", "worldwide.yaml"), encoding="utf-8").read()
    f = tmp_path / "p.yaml"
    f.write_text(src.replace("\noutput:\n", "\noutput:\n  season: monsoon\n"), encoding="utf-8")
    with pytest.raises(ProfileError, match="output.season"):
        load_profile(str(f))


def test_one_list_of_names_and_a_weather_for_each():
    from biome_brain.webgui import choices
    assert S.NAMES == cli.SEASON_NAMES == choices.SEASONS
    assert all(s["weather"] in WEATHER_MACHINES for s in S.SEASONS.values())
    page = open(os.path.join(os.path.dirname(__file__), "..", "src", "biome_brain", "webgui", "static",
                             "index.html"), encoding="utf-8").read()
    box = page[page.index('<select id="season">'):]
    box = box[:box.index("</select>")]
    assert all(f'<option value="{n}">' in box for n in ("",) + S.NAMES)


def _hill():
    """A ridge running east-west, 300 m high, with the sea in the west."""
    y, x = np.mgrid[:N, :N]
    dem = 5 + 290 * np.exp(-((y - N / 2) / 45.0) ** 2) * np.clip((x - 60) / 60.0, 0, 1)
    sea = x < 30
    return np.where(sea, -10, dem).astype("float32"), sea


def test_the_shady_side_and_the_sea_side_stay_green_longest():
    dem, sea = _hill()
    north, south = np.s_[115:130, 200:280], np.s_[170:185, 200:280]
    at = {n: S.season_index(n, dem, sea, CELL) for n in S.SEASONS}
    for n in ("spring", "early-summer"):
        assert at[n][north].mean() > at[n][south].mean() + 0.01, n
    for n in at:                                              # by the sea, the same height
        assert at[n][20, 35] > at[n][20, 290] + 0.015, n
    inland = np.s_[10:30, 250:290]
    means = [at[n][inland].mean() for n in S.SEASONS]
    assert means[0] > 0.04 and means[0] > means[1] > means[2] and means[3] < -0.02
    # higher ground is more golden while the hills turn
    assert at["early-summer"][N // 2, 285] < at["early-summer"][20, 285]


def test_a_shift_keeps_brightness_and_blue_and_leaves_crowns_and_roofs():
    rgb = np.array([[(150, 142, 118), (30, 40, 25), (240, 238, 230), (110, 127, 93)]], "uint8")
    out = S.shift_colour(rgb, np.full((1, 4), 0.06, "float32"), np.full((1, 4), 130.0, "float32"))
    assert np.abs(out.astype(int).sum(-1) - rgb.astype(int).sum(-1)).max() <= 1
    assert (out[..., 2] == rgb[..., 2]).all()
    assert green_index(out)[0, 0] == pytest.approx(float(green_index(rgb)[0, 0]) + 0.06, abs=0.006)
    assert (out[0, 1] == rgb[0, 1]).all() and (out[0, 2] == rgb[0, 2]).all()


def test_no_pixel_is_driven_past_the_photos_own_gold_or_green():
    """Straw pushed on turns pink, grass turns neon."""
    i = np.linspace(-0.12, 0.25, 60)
    s = 240.0
    rgb = np.stack([s * (1 - i) / 2, s * (1 + i) / 2, np.full(60, 100.0)], -1)[None].astype("uint8")
    was, lum = green_index(rgb)[0], np.full((1, 60), 110.0, "float32")
    gold = green_index(S.shift_colour(rgb, np.full((1, 60), -0.12, "float32"), lum))[0]
    green = green_index(S.shift_colour(rgb, np.full((1, 60), 0.12, "float32"), lum))[0]
    assert (gold <= was + 0.006).all() and (gold >= np.minimum(was, S.GOLD_END[1]) - 0.006).all()
    assert (green >= was - 0.006).all() and (green <= np.maximum(was, S.GREEN_END[1]) + 0.006).all()
    assert (np.diff(gold) > -0.012).all() and (S.shift_colour(rgb, np.zeros((1, 60), "float32"), lum) == rgb).all()


@pytest.fixture
def bundle(tmp_path):
    """A small finished bundle: grass on a hill, a scrub strip, the sea."""
    b = tmp_path / "b"
    hoff = b / "handoff"
    os.makedirs(hoff)
    dem, sea = _hill()
    area = _area(n=N, cell=CELL) if "cell" in inspect.signature(_area).parameters else None
    if area is None:
        from affine import Affine
        from biome_brain.area import TerrainArea
        area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910), cell_m=CELL, rows=N, cols=N, nodata=-9999.0,
                           transform=Affine(CELL, 0, 600000, 0, -CELL, 4020000 + N * CELL))
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", width=N, height=N, count=1, dtype="float32",
                       crs=area.crs, transform=area.transform, nodata=-9999.0) as ds:
        ds.write(dem, 1)
    rng = np.random.default_rng(1)
    from scipy import ndimage
    wob = ndimage.gaussian_filter(rng.normal(size=(2 * N, 2 * N)), 10)
    i = 0.02 + 0.03 * wob / wob.std()
    s = 260 + rng.normal(size=i.shape) * 8
    rgb = np.clip(np.stack([s * (1 - i) / 2, s * (1 + i) / 2, np.full(i.shape, 105.0)], -1), 0, 255).astype("uint8")
    scrub = np.zeros((N, N), bool)
    scrub[:, 200:215] = True
    rgb[np.repeat(np.repeat(scrub, 2, 0), 2, 1)] = (70, 85, 60)
    rgb[np.repeat(np.repeat(sea, 2, 0), 2, 1)] = (40, 60, 80)
    Image.fromarray(rgb).save(b / "satellite_map.png")
    ndvi = np.full((N, N), 0.1, "float32")
    ndvi[40:80, 100:140] = -0.2
    write_ndvi_png(str(hoff), ndvi)
    grass = ~sea & ~scrub
    q = np.where(np.isfinite(ndvi), (1 + np.rint((ndvi + 1) * 127) - 1) / 127 - 1, np.nan)
    green, bare = grass_mottling(grass, q, CELL, transform=area.transform, photo=photo_grid(str(b), area))
    masks = {k: np.where(v, 255, 0).astype("uint8") for k, v in
             (("dry_grass", grass & ~green & ~bare), ("dry_grass_green", green), ("dry_grass_bare", bare),
              ("scrub", scrub))}
    write_surface_masks(masks, area, str(hoff))
    layers = build_surface_layers(masks, {"dry_grass_green": "{0123456789ABCDEF}Mine/Green.emat"})
    (hoff / "surface_layers.json").write_text(json.dumps(layers, indent=2))
    left, bottom, right, top = area.bounds
    (b / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:26910", "grid": {"rows": N, "cols": N, "cell_m": CELL, "bounds": [left, bottom, right, top]},
        "weather_machine": WEATHER_MACHINES["ca-coast-summer"], "sea_level_m": 0.0}))
    (b / "report.json").write_text(json.dumps({"handoff": {"surface_layers": []}}))
    return b, area, grass, scrub, sea


def _state(b):
    out = {}
    for d, _dirs, files in os.walk(b):
        for f in files:
            if f.endswith(".png"):
                out[os.path.relpath(os.path.join(d, f), b)] = open(os.path.join(d, f), "rb").read()
    return out


def test_a_season_moves_map_and_paint_together_and_only_the_grass(bundle):
    b, area, grass, scrub, sea = bundle
    before = photo_grid(str(b), area).copy()
    share = {}
    for name in S.SEASONS:
        rep = S.apply_season(str(b), name, log=lambda *_: None)
        now = photo_grid(str(b), area)
        assert (now[scrub | sea] == before[scrub | sea]).all()
        green = np.asarray(Image.open(b / "handoff" / "surface_dry_grass_green.png")) > 0 \
            if (b / "handoff" / "surface_dry_grass_green.png").exists() else np.zeros((N, N), bool)
        share[name] = green[grass].mean()
        # the paint is the shifted map's own colour: green cells are greener
        idx = green_index(now)
        if 0.02 < share[name] < 0.98:
            assert idx[green].mean() > idx[grass & ~green].mean() + 0.02
        man = json.load(open(b / "manifest.json"))
        assert man["weather_machine"] == WEATHER_MACHINES[S.SEASONS[name]["weather"]]
        assert man["season"]["name"] == name and rep["px_changed"] > 0
        split = sum((np.asarray(Image.open(p)) > 0).astype(int) for p in (b / "handoff").glob("surface_dry_grass*.png"))
        assert (split[grass] == 1).all() and not split[~grass].any()      # every grass cell has one paint
    assert share["spring"] > 0.85 > share["early-summer"] > share["summer"]
    assert share["summer"] < 0.35 and share["indian-summer"] < 0.35


def test_seasons_do_not_add_up_and_satellite_goes_back_to_the_byte(bundle):
    b, *_ = bundle
    quiet = dict(log=lambda *_: None)
    first, layers = _state(b), (b / "handoff" / "surface_layers.json").read_text()
    S.apply_season(str(b), "indian-summer", **quiet)
    once = _state(b)
    assert (b / S.PHOTO).exists() and once["satellite_map.png"] != first["satellite_map.png"]
    S.apply_season(str(b), "spring", **quiet)
    S.apply_season(str(b), "indian-summer", **quiet)
    assert _state(b) == once
    S.apply_season(str(b), "satellite", **quiet)
    assert _state(b) == first
    assert json.loads((b / "handoff" / "surface_layers.json").read_text()) == json.loads(layers)
    man = json.load(open(b / "manifest.json"))
    assert man["weather_machine"] == WEATHER_MACHINES["ca-coast-summer"] and man["season"] == {"name": "satellite"}


def test_a_grass_that_was_gone_comes_back_with_the_profiles_material(bundle):
    b, *_ = bundle
    S.apply_season(str(b), {"name": "summer"}, log=lambda *_: None)
    S.apply_season(str(b), "spring", log=lambda *_: None)
    doc = json.load(open(b / "handoff" / "surface_layers.json"))
    by = {lyr["surface"]: lyr for lyr in doc["layers"]}
    assert by["dry_grass_green"]["material_prefab"] == "{0123456789ABCDEF}Mine/Green.emat"
    assert [lyr["order"] for lyr in doc["layers"]] == list(range(len(doc["layers"])))
    assert doc["layers"][-1]["surface"] == "scrub"


def test_weather_is_left_alone_when_asked_or_when_it_is_the_users_own(bundle):
    b, *_ = bundle
    S.apply_season(str(b), {"name": "spring", "weather": False}, log=lambda *_: None)
    assert json.load(open(b / "manifest.json"))["weather_machine"] == WEATHER_MACHINES["ca-coast-summer"]
    S.apply_season(str(b), "satellite", log=lambda *_: None)
    man = json.load(open(b / "manifest.json"))
    man["weather_machine"] = own = "{0123456789ABCDEF}Mine/W.conf"
    (b / "manifest.json").write_text(json.dumps(man))
    S.apply_season(str(b), "indian-summer", log=lambda *_: None)
    assert json.load(open(b / "manifest.json"))["weather_machine"] == own


def test_the_command(bundle, capsys):
    b, *_ = bundle
    assert cli.main(["season", str(b), "indian-summer", "--strength", "0.5"]) == 0
    assert "indian-summer" in capsys.readouterr().out
    assert json.load(open(b / "manifest.json"))["season"]["strength"] == 0.5
    assert cli.main(["season", str(b), "satellite"]) == 0
    os.remove(b / "satellite_map.png")
    assert cli.main(["season", str(b), "spring"]) == 1
    assert "satellite map" in capsys.readouterr().out


def test_dune_fields_keep_the_photo_and_their_green(bundle):
    b, area, grass, *_ = bundle
    dunes = np.zeros((N, N), bool)
    dunes[220:280, 60:120] = True
    Image.fromarray(np.where(dunes, 255, 0).astype("uint8")).save(b / "handoff" / "dune_field_mask.png")
    before = photo_grid(str(b), area).copy()
    was = np.asarray(Image.open(b / "handoff" / "surface_dry_grass_green.png")).copy()
    S.apply_season(str(b), "summer", log=lambda *_: None)
    assert (photo_grid(str(b), area)[dunes] == before[dunes]).all()
    now = np.asarray(Image.open(b / "handoff" / "surface_dry_grass_green.png"))
    assert (now[dunes] == was[dunes]).all()


def test_builds_end_with_the_season_and_drop_an_old_one_first():
    from biome_brain import bundle_full, pipeline
    for src in (inspect.getsource(pipeline.run_pipeline), inspect.getsource(bundle_full.bundle_full)):
        assert src.index("season.forget(") < src.index("export_enfusion(reg") \
            < src.index("write_manifest(o") < src.index("season.finish_build(")


def test_the_tree_finder_reads_the_photo_not_the_season(bundle):
    b, *_ = bundle
    assert S.photo_path(str(b)).endswith("satellite_map.png")
    S.apply_season(str(b), "spring", log=lambda *_: None)
    assert S.photo_path(str(b)).endswith(S.PHOTO)
    S.forget(str(b))
    assert S.photo_path(str(b)).endswith("satellite_map.png") and not (b / "handoff" / S.KEPT).exists()
