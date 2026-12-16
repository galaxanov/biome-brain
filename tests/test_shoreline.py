"""shoreline.py: the land runs into the sea without a step, on every map."""

from __future__ import annotations

import os
import re
from types import SimpleNamespace as NS

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                  # noqa: E402
from scipy import ndimage as nd                              # noqa: E402

from biome_brain import beach as BE                          # noqa: E402
from biome_brain import enfusion as E                        # noqa: E402
from biome_brain import shoreline as S                       # noqa: E402
from biome_brain.area import TerrainArea                     # noqa: E402
from biome_brain.profile import ProfileError, load_profile   # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CFG = S.shoreline_settings({})
SEA = 1.0


def _area(rows, cols, cell=2.0, e=0.0, n=0.0):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(e, n, cell, cell), cell_m=cell, rows=rows, cols=cols)


def _coast(slope, rows=200, cols=300, shore=150, flat=0.61, wave=10.0):
    """Lidar of a coast as the survey gives it: dead-flat water in the west, a
    foreshore rising at `slope` past sea_level_m, its line winding. Returns
    (raw, ocean, base): base has the old sea floor (a wall at the first cell)."""
    r, c = np.mgrid[0:rows, 0:cols]
    d = (c - shore - wave * np.sin(r / 17.0)) * 2.0
    raw = np.maximum(SEA + slope * d, flat).astype("float32")
    ocean = raw <= SEA
    out = nd.distance_transform_edt(ocean) * 2.0
    base = np.where(ocean, -1.1 - 12 * (1 - np.exp(-out / 90.0)), raw).astype("float32")
    return raw, ocean, base


def _shore(raw, ocean, base, **kw):
    return S.shore_heights(raw.copy(), base.copy(), ocean, np.zeros(raw.shape, bool),
                           kw.pop("area", _area(*raw.shape)), sea_level_m=SEA, cfg=CFG,
                           log=lambda *a: None, **kw)


def _steps(h, ocean):
    """Height change over one cell across the waterline."""
    out = []
    for a, b in ((np.s_[:, :-1], np.s_[:, 1:]), (np.s_[:-1], np.s_[1:])):
        x = ocean[a] != ocean[b]
        out.append(np.abs(h[a] - h[b])[x])
    return np.concatenate(out)


def test_sand_runs_through_the_waterline_without_a_step():
    raw, ocean, base = _coast(0.06)
    assert np.median(_steps(base, ocean)) > 2.0            # the wall there was
    h, shore = _shore(raw, ocean, base)
    assert _steps(h, ocean).max() < 0.35
    assert (h[ocean] < 0).mean() > 0.998 and h[ocean].max() < 0.1      # (the smoothing moves it a little)
    assert (h[~ocean] >= -0.01).mean() > 0.98
    # between 1:10 and 1:30 each side of the water, easing seaward
    d = nd.distance_transform_edt(ocean) * 2.0
    near, far = h[(d > 1) & (d < 5)].mean(), h[(d > 29) & (d < 33)].mean()
    assert 1 / 45 < -near / 2.5 < 1 / 6 and 1 / 45 < (near - far) / 28 < 1 / 10
    assert shore["rock"][ocean ^ nd.binary_dilation(ocean, iterations=3)].max() < 60


def test_the_waterline_is_a_curve_not_cell_edges():
    """Where the 0 m line crosses each row: the old one jumps by whole cells,
    the new one follows the winding shore within a fraction of a cell."""
    raw, ocean, base = _coast(0.06)
    h, _ = _shore(raw, ocean, base)

    def off(z):
        x = []
        for row in z:
            k = np.nonzero((row[:-1] < 0) & (row[1:] >= 0))[0][-1]
            x.append(k + row[k] / (row[k] - row[k + 1]))
        x = np.array(x)[8:-8]
        want = 150 + 10 * np.sin(np.arange(len(z)) / 17.0)[8:-8]
        return np.std(x - want)
    assert off(base) > 0.2 and off(h) < 0.15


def test_the_land_keeps_its_area_and_high_ground_its_height():
    raw, ocean, base = _coast(0.06)
    h, _ = _shore(raw, ocean, base)
    assert abs((h >= 0).sum() - (~ocean).sum()) < 0.01 * (~ocean).sum()
    high = raw > SEA + S.LAND_TOP_OVER_M
    assert np.abs(h - raw)[high].max() < 1e-4
    assert (np.diff(h[:, 170:], axis=1) > -0.01).all()      # no terrace where the lowering fades


def test_the_floor_offshore_is_the_builds_own():
    raw, ocean, base = _coast(0.06)
    h, _ = _shore(raw, ocean, base)
    far = nd.distance_transform_edt(ocean) * 2.0 > S.FLOOR_BLEND_M + 8
    assert far.any() and np.abs(h - base)[far].max() < 0.05


def test_a_cliff_stays_steep_and_its_foot_is_no_even_wall():
    raw, ocean, base = _coast(1.2)
    h, shore = _shore(raw, ocean, base)
    top = raw > SEA + S.LAND_TOP_OVER_M
    assert np.abs(h - raw)[top].max() < 1e-4
    edge = ocean & nd.binary_dilation(~ocean, iterations=2)
    assert shore["rock"][edge].min() > 200
    first = h[edge]
    assert first.std() > 0.15 and first.max() > -0.9        # rough, and not one depth


def test_a_lidar_rock_off_the_shore_stays():
    raw, ocean, base = _coast(0.06)
    raw[90:97, 100:108] = 5.0
    ocean = raw <= SEA
    base[90:97, 100:108] = 5.0
    h, _ = _shore(raw, ocean, base)
    assert h[92:95, 102:106].min() > 4.6                    # (it goes down with the sea level, no more)


def test_roads_and_buildings_keep_their_heights():
    raw, ocean, base = _coast(0.04)
    road = np.zeros(raw.shape, bool)
    road[:, 172:175] = True
    h, _ = _shore(raw, ocean, base, protect=road)
    assert np.abs(h - raw)[road & (raw > SEA + S.PROTECT_OVER_M)].max() < 0.02
    assert np.abs(np.diff(h[:, 160:200], axis=1)).max() < 0.35     # and the ground beside them no wall


def test_a_trail_down_to_the_water_makes_no_pier():
    raw, ocean, base = _coast(0.06)
    trail = np.zeros(raw.shape, bool)
    trail[99:101, :] = ~ocean[99:101, :]
    h, _ = _shore(raw, ocean, base, protect=trail)
    assert np.abs(np.diff(h[85:115, 130:170], axis=0)).max() < 0.3
    assert _steps(h, ocean).max() < 0.35


def test_low_ground_behind_the_beach_does_not_flood():
    raw, ocean, base = _coast(0.06)
    raw[80:120, 185:195] = 0.8                             # a lagoon floor under sea level, inland
    base[80:120, 185:195] = 0.8
    h, _ = _shore(raw, ocean, base)
    assert h[80:120, 185:195].min() > 0


def test_higher_lidar_water_is_still_the_sea():
    """The northern tiles write the water at 1.14 m, over sea_level_m: the
    zero line goes over that level there, and no wall is left."""
    raw, ocean, base = _coast(0.06, flat=1.14)
    ocean = raw <= 1.145
    base = np.where(ocean, np.minimum(base, -1.1), raw).astype("float32")
    h, _ = _shore(raw, ocean, base)
    assert np.median(_steps(h, ocean)) < 0.35 and (h[ocean] < 0).mean() > 0.995


def test_a_window_gives_the_heights_of_the_whole_map(monkeypatch):
    raw, ocean, base = _coast(0.06, rows=420)
    full, info = _shore(raw, ocean, base)
    monkeypatch.setattr(S, "TILE", 100)                     # tiles of another size
    tiled, info2 = _shore(raw, ocean, base)
    assert np.abs(full - tiled).max() < 0.02
    assert (info["shallow"] != info2["shallow"]).mean() < 0.001
    cut = np.s_[140:420]
    part, _ = _shore(raw[cut], ocean[cut], base[cut],
                     area=_area(280, raw.shape[1], n=-140 * 2.0))
    assert np.abs(part[140:] - full[280:]).max() < 0.02     # past the margin


def test_settings(tmp_path):
    assert S.shoreline_settings({}) == S.shoreline_settings({"shoreline": True}) == S.shoreline_settings(None) == S.DEFAULTS
    assert S.shoreline_settings({"shoreline": False}) is None
    assert S.shoreline_settings({"shoreline": {"enabled": False}}) is None
    assert S.shoreline_settings({"shoreline": {"wet_up_m": 0}})["wet_up_m"] == 0
    for bad in (3, {"enabled": 1}, {"nope": 1}, {"top_over_m": 0}, {"floor_blend_m": "x"},
                {"floor_blend_m": float("nan")}, {"floor_blend_m": 900}, {"wet_up_m": True}):
        with pytest.raises(ValueError):
            S.shoreline_settings({"shoreline": bad})
    src = open(os.path.join(ROOT, "profiles", "ca-central-coast.yaml"), encoding="utf-8").read()
    assert re.search(r"^output:", src, re.M)
    p = tmp_path / "bad.yaml"
    p.write_text(re.sub(r"^output:.*$", "output:\n  shoreline: {nope: 1}", src, count=1, flags=re.M), encoding="utf-8")
    with pytest.raises(ProfileError, match="shoreline"):
        load_profile(str(p))


def test_the_bundles_sea_is_at_zero_unless_switched_off():
    ocean = {"terrain": {"ocean": {"sea_level_m": 1.0}}}
    assert BE.bundle_sea_level(ocean) == 0.0
    assert BE.bundle_sea_level({**ocean, "output": {"shoreline": False}}) == 1.0


def _reg(raw, ocean):
    dc = nd.distance_transform_edt(~ocean).astype("float32") * 2.0
    gy, gx = np.gradient(raw, 2.0)
    return {"land": ~ocean, "ocean": ocean, "dem": raw.copy(), "dist_coast_m": dc,
            "slope_deg": np.degrees(np.arctan(np.hypot(gx, gy))).astype("float32")}


def test_apply_shore_ships_the_same_land_everywhere():
    raw, ocean, base = _coast(0.06)
    reg, area = _reg(raw, ocean), _area(*raw.shape)
    prof = NS(output={}, raw={})
    hm, rep = S.apply_shore(reg, area, prof, void=np.zeros(raw.shape, bool), sea_level_m=SEA,
                            heightmap=base.copy(), log=lambda *a: None)
    assert rep["changed_cells"] and np.array_equal(hm[~ocean], reg["dem"][~ocean])
    assert reg["dem"][ocean].min() >= -S.REG_SEA_M and hm.min() < -8
    # without a sea floor of the build the beach still goes under
    reg = _reg(raw, ocean)
    hm, _ = S.apply_shore(reg, area, prof, void=np.zeros(raw.shape, bool), sea_level_m=SEA,
                          log=lambda *a: None)
    assert (hm[ocean] < 0).mean() > 0.998 and _steps(hm, ocean).max() < 0.35
    # off: nothing changes
    reg = _reg(raw, ocean)
    same, rep = S.apply_shore(reg, area, NS(output={"shoreline": False}, raw={}), void=ocean & False,
                              sea_level_m=SEA, heightmap=base)
    assert same is base and rep is None and "shore" not in reg and np.array_equal(reg["dem"], raw)


def _paint(slope, rgb=None, **masks):
    raw, ocean, base = _coast(slope)
    reg, area = _reg(raw, ocean), _area(*raw.shape)
    S.apply_shore(reg, area, NS(output={}, raw={}), void=np.zeros(raw.shape, bool), sea_level_m=SEA,
                  heightmap=base, log=lambda *a: None)
    m = {k: np.where(v & ~ocean, 255, 0).astype("uint8") for k, v in masks.items()}
    S.paint_shore(m, reg, area, rgb=rgb)
    return {k: v > 0 for k, v in m.items()}, reg, ocean


def test_the_swash_and_the_shallows_are_wet_sand():
    d = np.arange(300)[None, :].repeat(200, 0)
    m, reg, ocean = _paint(0.06, sand=d < 175, dry_grass=d >= 175)
    h = reg["dem"]
    wet = m["wet_sand"]
    assert wet[(h > 0) & (h < 0.2)].mean() > 0.95 and not wet[h > 1.3].any()
    first = ocean & nd.binary_dilation(~ocean, iterations=5)
    assert wet[first].mean() > 0.97                         # no dark weedy sea bed at the beach
    assert m["sand"].any() and not (m["sand"] & wet).any()  # one paint per cell
    assert sum(v.astype(int) for v in m.values()).max() == 1


def test_paint_edges_follow_no_straight_line():
    d = np.arange(300)[None, :].repeat(200, 0)
    m, reg, ocean = _paint(0.06, sand=d < 175, dry_grass=d >= 175)
    top = np.array([np.nonzero(r)[0].max() for r in m["wet_sand"]], float)
    line = np.array([np.nonzero(r)[0].max() for r in ocean], float)
    assert np.std(top - line) > 0.7                         # frayed, not an offset of the waterline


def test_the_beach_band_is_no_copy_of_the_coast():
    raw, ocean, base = _coast(0.06)
    reg, area = _reg(raw, ocean), _area(*raw.shape)
    assert np.array_equal(E.beach_band(reg), reg["dist_coast_m"] <= E.BEACH_BAND_M)
    S.apply_shore(reg, area, NS(output={}, raw={}), void=ocean & False, sea_level_m=SEA,
                  heightmap=base, log=lambda *a: None)
    band, dc = E.beach_band(reg) & ~ocean, reg["dist_coast_m"]
    edge = np.array([dc[r][band[r]].max() for r in range(len(band))])
    assert edge.std() > 2.5 and 10 < edge.min() and edge.max() < 50
    dune = E.dune_mask(np.zeros(raw.shape, "uint8"), {**reg, "elev": reg["dem"]})
    assert not (dune & band).any() and (dune | band | ocean)[raw < 20].all()


def test_a_rocky_shore_is_rock_not_a_strip_of_sand():
    m, reg, ocean = _paint(1.2)
    strip = ~ocean & (reg["dist_coast_m"] <= 4)
    assert m["rock"][strip].mean() > 0.9 and not m.get("sand", np.zeros(1, bool)).any()


def test_the_photo_tells_a_low_rock_shelf_from_sand():
    raw, ocean, _ = _coast(0.3)
    pale = np.full(raw.shape + (3,), (200, 186, 160), "uint8")
    grey = np.full(raw.shape + (3,), (105, 104, 100), "uint8")
    strip = ~ocean & (_reg(raw, ocean)["dist_coast_m"] <= 6)
    for rgb, key, share in ((pale, "rock", 0.1), (grey, "rock", 0.75)):
        m, _, _ = _paint(0.3, rgb=rgb)
        got = m.get(key, np.zeros(raw.shape, bool))[strip].mean()
        assert got < share if rgb is pale else got > share, got


def test_the_writer_keeps_the_sea_bed_off_painted_ground():
    w = open(os.path.join(ROOT, "enfusion", "tools", "Write-SurfaceLayers.ps1"), encoding="utf-8").read()
    assert re.search(r"sea = Math\.Min\(sea, open\);", w)
    assert re.search(r'KeepFirst = \{[^}]*"wet_sand"', w) and "keep[seaMat] = true" in w
    assert '"wet_sand"' in re.search(r"Families.*?\};", w, re.S).group(0)
    guid = re.search(r"wet_sand\s+= '\{([0-9A-F]{16})\}Terrains/BiomeBrain/BB_WetSand_01\.emat'", w).group(1)
    d = os.path.join(ROOT, "enfusion", "addon", "Terrains", "BiomeBrain")
    meta = open(os.path.join(d, "BB_WetSand_01.emat.meta"), encoding="utf-8").read()
    assert guid in meta
    o = E.SURFACE_PAINT_ORDER
    assert o.index("sand") < o.index("wet_sand") < o.index("rock") and "wet_sand" in E.SURFACE_GRAY
    rgb = lambda n: np.array([float(x) for x in re.search(
        r"^ Color (\S+) (\S+) (\S+)", open(os.path.join(d, n), encoding="utf-8").read(), re.M).groups()])
    dry, wet = rgb("BB_Sand_01.emat"), rgb("BB_WetSand_01.emat")
    assert (wet < 0.7 * dry).all()                          # darker than the dry sand
    for c in (dry, wet):                                    # the photos' pale grey-buff, on a grey texture
        assert 0.65 < c[2] / c[0] < 0.75 and 0.88 < c[1] / c[0] < 0.92


def test_a_creek_that_stops_on_the_beach_is_led_to_the_sea():
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import LineString
    raw, ocean, base = _coast(0.06, wave=0.0)
    h, _ = _shore(raw, ocean, base)
    area = _area(*raw.shape)
    y = -200.0
    g = gpd.GeoDataFrame({"name": ["short", "inland", "upper", "lower"]}, geometry=[
        LineString([(500, y), (330, y)]), LineString([(560, y + 60), (450, y + 60)]),
        LineString([(500, y - 60), (340, y - 60)]), LineString([(340, y - 60), (330, y - 90)])],
        crs=area.crs)
    out = S.lines_to_sea(g, area, h)
    end = lambda i: out.geometry.iloc[i].coords[-1]
    assert 285 < end(0)[0] < 300 and abs(end(0)[1] - y) < 8      # past the waterline at x 302
    assert end(1)[0] == 450 and end(2) == (340, y - 60)          # too far; runs on as another line
    assert end(3)[0] < 300
    assert S.lines_to_sea(g, area, raw) is g                     # no sea under 0 m (shoreline: false)


def test_a_small_map_whose_sea_floor_is_a_flat_metre_gets_a_shelf():
    raw, ocean, base = _coast(0.06)
    reg = _reg(raw, ocean)
    hm, _ = S.apply_shore(reg, _area(*raw.shape), NS(output={}, raw={}), void=np.zeros(raw.shape, bool),
                          sea_level_m=SEA, heightmap=np.where(ocean, -1.0, raw).astype("float32"),
                          log=lambda *a: None)
    d = nd.distance_transform_edt(ocean) * 2.0
    assert hm[(d > 100) & (d < 120)].max() < -2.2
    prof = [hm[(d > a) & (d <= a + 10)].mean() for a in range(0, 200, 10)]
    assert (np.diff(prof) < 0).all()                        # ever deeper: no bar, no flat


PS = __import__("shutil").which("powershell")


@pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
def test_a_crowded_shore_block_keeps_its_beach(tmp_path):
    """Six grounds, wet sand and the sea bed in one column of blocks: the beach
    stays, the painted shallows show no sea bed, the sea beyond has it."""
    import json
    import subprocess
    from PIL import Image
    n, tools = 128, os.path.abspath(os.path.join(ROOT, "enfusion", "tools"))
    asc = tmp_path / "heightmap.asc"
    row = [f"{v:.2f}" for v in np.interp(np.arange(n), [0, 70, 80, 127], [-20, -1.0, 0.0, 12.0])]
    asc.write_text(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\nNODATA_value -9999\n"
                   + (" ".join(row) + "\n") * n)
    hand = tmp_path / "handoff"
    hand.mkdir()
    # block column 2 is cells 64-95: sea bed to 66, then wet sand, sand, dune
    # (the weakest: 3 cells), cut bank, golden grass
    at = {"wet_sand": (67, 82), "sand": (82, 85), "dune": (85, 88), "cut_bank": (88, 92),
          "dry_grass": (92, 128)}
    order = ["grass"] + [s for s in E.SURFACE_PAINT_ORDER if s in at]
    Image.fromarray(np.zeros((n, n), np.uint8)).save(hand / "surface_grass.png")
    for s, (a, b) in at.items():
        m = np.zeros((n, n), np.uint8)
        m[:, a:b] = 255
        Image.fromarray(m).save(hand / f"surface_{s}.png")
    (hand / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(dict.fromkeys(order, 1))))
    addon, terr = tmp_path / "addon", tmp_path / "addon" / "Terrain"
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                        f"""$ErrorActionPreference = 'Stop'
& '{tools}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -Cells {n} -CellSize 2
& '{tools}\\Write-TerrainHeights.ps1' -Asc '{asc}' -TerrainDir '{terr}' -NoBackup
& '{tools}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{hand}'
"""], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("surfaces:"))
    share = {k: float(v) for k, v in re.findall(r"(\w+) ([0-9.]+)%", line)}
    assert "max 5 materials in a block" in line and "4 of 16 blocks had more than 5 materials" in line
    # shares of the map's width: every ground of the crowded blocks is there
    assert share["BB_Sand_01"] > 1.5 and share["BeachGrass_01"] > 1.5 and share["BB_CutBank_01"] > 2
    assert share["BB_WetSand_01"] > 13                      # 15 cells, and the 3 of sea bed in its block
    assert 48 < share["SeaBed_01"] < 51.5                   # only the blocks out at sea (cells 0-63)
    assert (addon / "Terrains" / "BiomeBrain" / "BB_WetSand_01.emat.meta").exists()
