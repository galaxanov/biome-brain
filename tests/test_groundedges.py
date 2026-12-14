"""The late edge layers of the ground paint (groundedges.py): the tall-grass
verge beside roads and fences, raw cut banks, and the green creek fringe;
their place in the paint order, their materials, and the 5-materials-per-
block priority of Write-SurfaceLayers.ps1."""

from __future__ import annotations

import json
import os
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from PIL import Image                                       # noqa: E402
from rasterio.transform import from_origin                  # noqa: E402
from shapely.geometry import LineString                     # noqa: E402

from biome_brain import enfusion as E                       # noqa: E402
from biome_brain import groundedges as GE                   # noqa: E402
from biome_brain.area import TerrainArea                    # noqa: E402
from biome_brain.profile import load_profile                # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
ADDON = os.path.join(ROOT, "enfusion", "addon")
WRITER = os.path.join(ROOT, "enfusion", "tools", "Write-SurfaceLayers.ps1")
N, CELL = 100, 2.0
LEFT, TOP = 600000.0, 4020000.0


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(LEFT, TOP, CELL, CELL), cell_m=CELL, rows=N, cols=N)


def _ndvi_png(v):
    return np.where(np.isfinite(v), 1 + np.rint((np.clip(v, -1, 1) + 1) * 127), 0).astype("uint8")


def _save(path, arr):
    Image.fromarray(np.where(arr, 255, 0).astype("uint8"), mode="L").save(path)


def _bundle(tmp_path, *, ndvi=True):
    """A 200 m bundle. West half: a secondary road along z = 150 m (row 25)
    in a cut (the ground rises 45 degrees north of it) on a fill (falls 45
    degrees south), a house 12-16 m south of its east end, and a footway
    along z = 20 m. East half: a creek running south along x = 150 m (col 75,
    rows 35-58) in a 3 m trench, green east of it and dry west of it. Rows
    60-70: a 45-degree slope, bare in the west, green in the east. A fence
    along x = 20 m (col 10) from z = 0 to 56 m, scrub west of it. The cut and
    fill are NDVI 0.12: bare enough for a road cut, not for the grass rule."""
    area = _area()
    rows, cols = np.mgrid[0:N, 0:N]
    h = np.full((N, N), 20.0)
    h = np.where(rows <= 22, 20.0 + 2.0 * np.clip(23 - rows, 0, 5), h)     # cut: up to 30
    h = np.where(rows >= 27, 20.0 - 2.0 * np.clip(rows - 26, 0, 5), h)     # fill: down to 10
    h = np.where(rows >= 33, 10.0, h)
    h[:33, 50:] = 20.0                                                    # the east is flat
    dc = np.abs(cols - 75)
    creek = (rows >= 35) & (rows <= 58)
    h = np.where(creek & (dc <= 1), 7.0, np.where(creek & (dc == 2), 8.5, h))
    h = np.where(rows >= 60, 10.0 + 2.0 * np.clip(rows - 59, 0, 11), h)    # 45 deg up to 32
    bundle = tmp_path / "b"
    (bundle / "handoff").mkdir(parents=True)
    (bundle / "objects").mkdir()
    with rasterio.open(bundle / "heightmap.tif", "w", driver="GTiff", height=N, width=N, count=1,
                       dtype="float32", crs=area.crs, transform=area.transform) as ds:
        ds.write(h.astype("float32"), 1)
    (bundle / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:26910", "sea_level_m": 0.0,
        "grid": {"rows": N, "cols": N, "cell_m": CELL, "bounds": list(area.bounds)}}))
    hoff = bundle / "handoff"
    road_bed = (rows >= 24) & (rows <= 26) & (cols < 50)
    river_bed = creek & (dc <= 1)
    scrub = (rows >= 72) & (cols <= 9)
    masks = {"grass": np.ones((N, N), bool), "dry_grass": ~scrub, "sage_scrub": scrub,
             "dune": np.zeros((N, N), bool), "rock": np.zeros((N, N), bool),
             "riverbed": river_bed, "road_bed": road_bed}
    masks["dune"][0, 99] = True
    masks["rock"][0, 98] = True
    for name, m in masks.items():
        _save(hoff / f"surface_{name}.png", m)
    (hoff / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(masks)))
    if ndvi:
        v = np.full((N, N), 0.05, "float32")
        v[17:34, :50] = 0.12            # the cut and fill: bare for a road cut, not for the grass rule
        v[creek & (cols > 75)] = 0.30
        v[(rows >= 60) & (cols >= 50)] = 0.30
        Image.fromarray(_ndvi_png(v), mode="L").save(hoff / E.NDVI_PNG)
    house = np.zeros((N, N), bool)
    house[33:35, 44:47] = True
    _save(hoff / E.BUILDINGS_PNG, house)
    (bundle / "rivers.layer").write_text(
        "// rivers\n\nSplineShapeEntity River_1 { // stream | width: 7 | water: 3\n"
        " coords 151.000 7.000 130.000\n Points {\n"
        "  ShapePoint sp_0 {\n   Position 0.000 0.000 0.000\n  }\n"
        "  ShapePoint sp_1 {\n   Position 0.000 -2.000 -48.000\n  }\n }\n}\n")
    from biome_brain.objects import write_road_lines
    roads = gpd.GeoDataFrame({"highway": ["secondary", "footway"]}, geometry=[
        LineString([(LEFT, TOP - 51), (LEFT + 100, TOP - 51)]),
        LineString([(LEFT + 40, TOP - 181), (LEFT + 100, TOP - 181)])], crs=area.crs)
    write_road_lines(roads, area, str(bundle / "objects"))
    fences = gpd.GeoDataFrame({"obj_class": ["fence"], "kind": ["fence"]}, geometry=[
        LineString([(LEFT + 21, TOP - 200), (LEFT + 21, TOP - 144)])], crs=area.crs)
    fences.to_crs(4326).to_file(bundle / "objects" / "vectors.geojson", driver="GeoJSON")
    return bundle, area, rows, cols


ALL_ON = {"verge": True, "cut_bank": True, "creek_fringe": True}


def _mask(bundle, name):
    p = bundle / "handoff" / f"surface_{name}.png"
    return np.asarray(Image.open(p)) > 127 if p.exists() else None


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def test_profile_keys_turn_each_layer_on_and_override_its_constants():
    assert GE.edge_settings(None) == {} and GE.edge_settings({"verge": False}) == {}
    s = GE.edge_settings({"verge": {"width_m": 6}, "cut_bank": {"rules": {"grass": (45.0, None, 0.05)}},
                          "creek_fringe": {"enabled": False}})
    assert set(s) == {"verge", "cut_bank"}
    assert s["verge"]["width_m"] == 6 and s["verge"]["fence_m"] == GE.VERGE_FENCE_M
    assert s["cut_bank"]["rules"]["grass"] == (45.0, None, 0.05)
    assert s["cut_bank"]["rules"]["creek"] == GE.CUT_BANK_RULES["creek"]
    for name in ("point-sur-20k", "big-sur"):
        prof = load_profile(os.path.join(ROOT, "profiles", name + ".yaml"))
        assert set(GE.edge_settings(prof.output)) == set(GE.EDGE_SURFACES)
    world = load_profile(os.path.join(ROOT, "profiles", "worldwide.yaml"))
    assert GE.edge_settings(world.output) == {}


def test_grass_and_scrub_kinds_include_the_split_grasses():
    assert all(GE.is_grass(s) for s in ("grass", "dry_grass", "green_grass", "bare_grass"))
    assert not any(GE.is_grass(s) for s in ("oak_floor", "sage_scrub", "dune", "verge"))
    assert all(GE.is_scrub(s) for s in ("scrub", "sage_scrub", "chaparral"))


# --------------------------------------------------------------------------- #
# the rules
# --------------------------------------------------------------------------- #
def test_verge_beside_the_road_and_the_fence_not_the_trail_house_or_scrub(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path)
    rep = GE.write_ground_edges(str(bundle), area, ALL_ON)
    v = _mask(bundle, "verge")
    bed = (rows >= 24) & (rows <= 26) & (cols < 50)
    assert not (v & bed).any()                                   # never on the road
    assert v[27:29, 0:30].all()                                  # 4 m south of the bed
    assert v[21:24, 0:30].any(axis=0).all()                      # and north (the cut takes its top)
    assert not v[:, 0:50][(rows[:, :50] < 19) | ((rows[:, :50] > 30) & (rows[:, :50] < 70))].any()
    assert not v[20:31, 40:50].any()                             # within 25 m of the house
    assert not v[86:96, 25:50].any()                             # the footway has none
    assert v[75:99, 11].all() and not v[75:99, 0:10].any()       # the fence: grass side only
    assert rep["layers_ha"]["verge"] == pytest.approx(v.sum() * 4 / 1e4, abs=0.01)


def test_cut_banks_above_roads_beside_creeks_and_on_bare_steep_grass(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path)
    rep = GE.write_ground_edges(str(bundle), area, ALL_ON)
    cut = _mask(bundle, "cut_bank")
    assert cut[18:23, 0:40].any(axis=0).all()                    # the road cut, above the road
    assert not cut[27:33, 0:50].any()                            # the fill below it stays grass
    assert cut[36:58, 73].all() and not cut[36:58, 77].any()     # dry west bank; the green east bank not
    assert cut[60:71, 0:50].any(axis=0).all()                    # steep bare grass
    assert not cut[60:71, 50:].any()                             # steep green grass
    assert not (cut & _mask(bundle, "riverbed")).any()
    assert set(rep["cut_bank_rules_ha"]) == set(GE.CUT_BANK_RULES)
    assert sum(rep["cut_bank_rules_ha"].values()) == pytest.approx(rep["layers_ha"]["cut_bank"], abs=0.01)
    assert rep["cut_bank_rules_ha"]["road"] > 0 and rep["cut_bank_rules_ha"]["creek"] > 0


def test_creek_fringe_near_the_channel_always_farther_where_green(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path)
    GE.write_ground_edges(str(bundle), area, ALL_ON)
    f, cut = _mask(bundle, "creek_fringe"), _mask(bundle, "cut_bank")
    body = slice(37, 57)
    assert f[body, 77:80].all()                                  # green east: 2-6 m out
    assert not f[body, 80:].any()
    assert not f[body, 69:73].any()                              # dry west: only the near band...
    assert cut[body, 73].all() and not f[body, 73].any()         # ...which the cut bank takes here
    assert not (f & _mask(bundle, "riverbed")).any() and not (f & cut).any()
    assert not f[:30].any() and not f[64:].any()          # (it rounds the creek's end)


def test_without_imagery_slope_alone_on_grass_and_no_bare_grass_rule(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path, ndvi=False)
    rep = GE.write_ground_edges(str(bundle), area, ALL_ON)
    cut = _mask(bundle, "cut_bank")
    assert cut[18:23, 0:40].any(axis=0).all()                    # road cut by slope alone
    assert cut[36:58, 73].all() and cut[36:58, 77].all()         # both creek banks
    assert not cut[68:71].any() and rep["cut_bank_rules_ha"]["grass"] == 0   # past the creek's 15 m


def test_small_cut_patches_are_left_out(tmp_path):
    bundle, area, rows, cols = _bundle(tmp_path)
    # a lone 45 degree step of two cells in the flat, bare east field
    with rasterio.open(bundle / "heightmap.tif", "r+") as ds:
        h = ds.read(1)
        h[12, 60] += 5.0
        ds.write(h, 1)
    GE.write_ground_edges(str(bundle), area, {"cut_bank": True})
    assert not _mask(bundle, "cut_bank")[10:15, 58:63].any()
    GE.write_ground_edges(str(bundle), area, {"cut_bank": {"min_m2": 0}})
    assert _mask(bundle, "cut_bank")[10:15, 58:63].any()


def test_layers_take_their_place_in_the_paint_order_and_go_when_turned_off(tmp_path):
    bundle, area, _rows, _cols = _bundle(tmp_path)
    mats = {"verge": "{0123456789ABCDEF}Terrains/x.emat"}
    GE.write_ground_edges(str(bundle), area, {**ALL_ON, "surface_materials": mats})
    doc = json.loads((bundle / "handoff" / "surface_layers.json").read_text())
    order = [lyr["surface"] for lyr in doc["layers"]]
    assert order == ["grass", "dry_grass", "sage_scrub", "verge", "creek_fringe", "dune",
                     "cut_bank", "rock", "riverbed", "road_bed"]
    assert [lyr["order"] for lyr in doc["layers"]] == list(range(len(order)))
    assert doc["layers"][3]["material_prefab"] == mats["verge"]
    first = {n: _mask(bundle, n) for n in GE.EDGE_SURFACES}
    # a second run sees the same ground and replaces, not stacks
    GE.write_ground_edges(str(bundle), area, ALL_ON)
    doc = json.loads((bundle / "handoff" / "surface_layers.json").read_text())
    assert [lyr["surface"] for lyr in doc["layers"]] == order
    assert all((first[n] == _mask(bundle, n)).all() for n in GE.EDGE_SURFACES)
    # turned off: png and layer go
    GE.write_ground_edges(str(bundle), area, {"cut_bank": True})
    doc = json.loads((bundle / "handoff" / "surface_layers.json").read_text())
    assert [lyr["surface"] for lyr in doc["layers"]].count("verge") == 0
    assert _mask(bundle, "verge") is None and _mask(bundle, "creek_fringe") is None
    GE.write_ground_edges(str(bundle), area, {})
    assert _mask(bundle, "cut_bank") is None


def test_the_paint_order_puts_the_edges_between_ground_and_hard_surfaces():
    o = E.SURFACE_PAINT_ORDER
    for s in ("verge", "creek_fringe"):
        assert o.index("dry_grass") < o.index(s) < o.index("dune")
    assert o.index("sand") < o.index("cut_bank") < o.index("rock") < o.index("riverbed")
    assert all(s in E.SURFACE_GRAY for s in GE.EDGE_SURFACES)


# --------------------------------------------------------------------------- #
# materials and the writer
# --------------------------------------------------------------------------- #
def _read(*parts):
    return open(os.path.join(*parts), encoding="utf-8").read()


def test_each_edge_has_its_own_material_and_ground_cover():
    block = re.search(r"\$defaults = @\{(.*?)\n\}", _read(WRITER), re.S).group(1)
    d = dict(re.findall(r"^\s*(\w+)\s*=\s*'([^']+)'", block, re.M))
    assert d["verge"].endswith("BB_Verge_01.emat")
    assert d["cut_bank"].endswith("BB_CutBank_01.emat")          # not the leaf-litter road bed
    assert d["creek_fringe"].endswith("BB_CreekFringe_01.emat")
    mat = lambda n: _read(ADDON, "Terrains", "BiomeBrain", n)
    conf = lambda n: _read(ADDON, "Configs", "Clutter", "BiomeBrain", n)
    verge, gold = mat("BB_Verge_01.emat"), mat("BB_GoldenGrass_01.emat")
    height = lambda s: float(re.search(r"^ Height (\S+)", s, re.M).group(1))
    assert height(mat("BB_cp_Verge_01.emat")) > height(mat("BB_cp_GoldenGrass_01.emat")) + 0.2
    assert "BB_cp_Verge_01.emat" in verge and "BB_c_set_Verge_01.conf" in verge
    same = lambda key: re.search(r"^ %s .*$" % key, verge, re.M).group(0) == re.search(r"^ %s .*$" % key, gold, re.M).group(0)
    assert all(same(k) for k in ("BCRMap", "SurfaceProperties", "SatMapBlend"))
    tall = conf("BB_c_collection_verge_01.conf")
    for plant in ("BB_c_verge_oat_grass_01.conf", "c_Carduus_acanthoides_Dry_01.conf",
                  "c_Rumex_crispus_01_dense.conf"):
        assert plant in tall
    cut = mat("BB_CutBank_01.emat")
    assert "PlantMat" not in cut and "c_set_Dirt_01.conf" in cut and "dirt.gamemat" in cut
    assert "ForestClearing" not in cut
    fringe = mat("BB_CreekFringe_01.emat")
    assert "PlantMat" in fringe and "BB_c_set_CreekFringe_01.conf" in fringe
    assert "c_Urtica_dioica_01_dense.conf" in conf("BB_c_collection_creek_fringe_01.conf")


def test_the_writer_drops_the_edge_strips_first_and_hands_them_to_the_grass():
    w = _read(WRITER)
    assert re.search(r'DropFirst = \{ "creek_fringe", "verge" \}', w)
    fam = re.search(r"Families = \{(.*?)\};", w, re.S).group(1)
    grass = re.search(r'new\[\] \{ "grass"[^}]*\}', fam).group(0)
    assert '"verge"' in grass and '"creek_fringe"' in grass
    assert re.search(r'new\[\] \{ "road_bed"[^}]*"cut_bank"[^}]*\}', fam)


PS = __import__("shutil").which("powershell")
TOOLS = os.path.abspath(os.path.join(ROOT, "enfusion", "tools"))


@pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
def test_a_crowded_block_loses_its_verge_before_a_weaker_ground(tmp_path):
    import subprocess
    n = 128
    asc = tmp_path / "heightmap.asc"
    with open(asc, "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\nNODATA_value -9999\n")
        for _ in range(n):
            f.write(" ".join(["50"] * n) + "\n")
    hand = tmp_path / "handoff"
    hand.mkdir()
    # six surfaces in the west blocks: the verge 8 cells wide, the strongest
    # extra; five grounds of 4 cells; the rest of the map is golden grass
    stripes = [("verge", 8), ("sage_scrub", 4), ("forest_floor", 4), ("oak_floor", 4),
               ("pine_floor", 4), ("redwood_floor", 4)]
    masks, x = {"dry_grass": np.ones((n, n), bool)}, 0
    for s, w in stripes:
        masks[s] = np.zeros((n, n), bool)
        masks[s][:, x:x + w] = True
        masks["dry_grass"][:, x:x + w] = False
        x += w
    order = ["grass"] + [s for s in E.SURFACE_PAINT_ORDER if s in masks]
    Image.fromarray(np.zeros((n, n), np.uint8)).save(hand / "surface_grass.png")
    for s, m in masks.items():
        _save(hand / f"surface_{s}.png", m)
    (hand / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(dict.fromkeys(order, 1))))
    addon, terr = tmp_path / "addon", tmp_path / "addon" / "Terrain"
    script = f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -Cells {n} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{asc}' -TerrainDir '{terr}' -NoBackup
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{hand}'
"""
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("surfaces:"))
    share = {k: float(v) for k, v in re.findall(r"(\w+) ([0-9.]+)%", line)}
    assert "had more than 5 materials" in line
    # the verge was the biggest extra in its blocks and went anyway, to the
    # golden grass; the 4-cell forest floors stayed or went to each other
    assert share["BB_Verge_01"] == 0
    assert (addon / "Terrains" / "BiomeBrain" / "BB_Verge_01.emat.meta").exists()
    assert (addon / "Configs" / "Clutter" / "BiomeBrain" / "BB_c_set_Verge_01.conf.meta").exists()
