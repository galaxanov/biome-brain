"""California's summer-dry ground: the surface classes (dry_grass, oak_floor,
redwood_floor, sage_scrub), the rules that paint them, and Biome Brain's own
ground materials. Workbench is the only thing that can load a material, so
what can be checked offline is checked here: every resource a ground or air
file names is real (tests/stock_resources.json: path -> GUID of just the
stock resources these files name, read from the game's resourceDatabase.rdb;
a new stock reference needs its line added there, GUID from Workbench's
"Copy Resource Name"), every surface has a default material, and each
material keeps the few lines that make it what it is."""

from __future__ import annotations

import glob
import json
import os
import re
from types import SimpleNamespace as B

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import load_profile               # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
ADDON = os.path.join(ROOT, "enfusion", "addon")
WRITER = os.path.join(ROOT, "enfusion", "tools", "Write-SurfaceLayers.ps1")
STOCK = json.load(open(os.path.join(HERE, "stock_resources.json"), encoding="utf-8"))
REF = re.compile(r'\{([0-9A-F]{16})\}([A-Za-z0-9_\-./ ]+?\.[A-Za-z0-9]+)(?=["\'\s,;)]|$)', re.M)


def _read(*parts):
    return open(os.path.join(*parts), encoding="utf-8").read()


def _mat(name):
    return _read(ADDON, "Terrains", "BiomeBrain", name)


def _defaults():
    block = re.search(r"\$defaults = @\{(.*?)\n\}", _read(WRITER), re.S).group(1)
    block = block.replace("$redSoil", re.search(r"\$redSoil = ('[^']+')", _read(WRITER)).group(1))
    return dict(re.findall(r"^\s*(\w+)\s*=\s*'([^']+)'", block, re.M))


def _area(cell=2.0, n=100):
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, n * cell, cell, cell), cell_m=cell,
                       rows=n, cols=n)


# --------------------------------------------------------------------------- #
# biome -> surface class
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind,key,want", [
    ("grass", "annual_grassland", "dry_grass"), ("grass", "valley_grassland", "dry_grass"),
    ("grass", "coastal_grassland", "dry_grass"),
    ("grass", "pasture", "grass"), ("grass", "montane_meadow", "grass"),
    ("grass", "grassland", "grass"),                 # the worldwide key: not California's
    ("grass", "alpine_fellfield", "grass"), ("water_edge", "wet_meadow", "grass"),
    ("forest", "coastal_oak_woodland", "oak_floor"), ("forest", "live_oak_woodland", "oak_floor"),
    ("forest", "valley_oak_savanna", "oak_floor"), ("forest", "oak_woodland", "oak_floor"),
    ("forest", "ponderosa_oak_forest", "pine_floor"),        # pine over oak: needles
    ("forest", "bigcone_canyon_oak", "forest_floor"),        # a closed oak forest keeps its litter floor
    ("forest", "montane_hardwood", "forest_floor"),
    ("forest", "montane_hardwood_conifer", "forest_floor"),  # listed: the explicit map wins
    ("forest", "redwood", "redwood_floor"), ("forest", "redwood_canyon", "redwood_floor"),
    ("forest", "redwood_forest", "redwood_floor"),
    ("forest", "closed_cone_pine_cypress", "pine_floor"),
    ("forest", "mixed_conifer_forest", "pine_floor"), ("forest", "red_fir_forest", "pine_floor"),
    ("forest", "pinyon_juniper", "pine_floor"), ("forest", "subalpine_forest", "pine_floor"),
    ("scrub", "coastal_scrub", "sage_scrub"), ("scrub", "coastal_sage_scrub", "sage_scrub"),
    ("scrub", "sagebrush_steppe", "sage_scrub"),
    ("scrub", "creosote_bush_scrub", "scrub"), ("scrub", "krummholz", "scrub"),
    ("scrub", "mixed_chaparral", "chaparral"), ("scrub", "montane_chaparral", "chaparral"),
    ("scrub", "vineyard", "crop"),
])
def test_surface_class_of_a_biome(kind, key, want):
    assert E.surface_for(B(kind=kind, key=key)) == want


def test_every_surface_a_shipped_profile_can_paint_has_a_place_and_a_material():
    defaults = _defaults()
    names = {"dune", "sand", "rock", "road_bed", "riverbed", "grass",      # painted by rule
             "dry_grass_green", "dry_grass_bare", "water_edge"}
    for path in glob.glob(os.path.join(ROOT, "profiles", "*.yaml")):
        prof = load_profile(path)
        names |= {E.surface_for(b) for b in prof.biomes}
        for surface, emat in ((prof.output or {}).get("surface_materials") or {}).items():
            assert surface in E.SURFACE_PAINT_ORDER, f"{os.path.basename(path)}: no surface {surface}"
            assert re.fullmatch(r"\{[0-9A-F]{16}\}\S+\.emat", emat), emat
    assert {"dry_grass", "oak_floor", "redwood_floor", "sage_scrub"} <= names
    for n in sorted(names):
        assert n in E.SURFACE_PAINT_ORDER, f"{n} would be painted last, over the roads"
        assert n in E.SURFACE_GRAY
        assert n in defaults, f"{n} has no default material in Write-SurfaceLayers.ps1"
    # ground, then cover, then the hard surfaces: roads and river beds stay on
    # top, under the gravel a main road has beside it (shoulder.py)
    order = E.SURFACE_PAINT_ORDER
    assert order[-3:] == ["riverbed", "road_bed", "shoulder"] and order.index("rock") > order.index("sand")
    for ground in ("dry_grass", "sage_scrub", "oak_floor", "redwood_floor"):
        assert order.index(ground) < order.index("dune")


# --------------------------------------------------------------------------- #
# the rules
# --------------------------------------------------------------------------- #
_BIOMES = [B(code=1, key="redwood", kind="forest"), B(code=2, key="coastal_scrub", kind="scrub"),
           B(code=3, key="annual_grassland", kind="grass"), B(code=4, key="pasture", kind="grass")]


def test_steep_golden_grass_stays_grass_as_scrub_does():
    # dry grass is under ROCK_NDVI_MAX all summer, so the satellite cannot save
    # it from the rock rule: 17.5% of Point Sur's grassland was painted granite
    n = 100
    bid = np.full((n, n), 3, np.uint8); bid[:, 50:] = 4          # dry grass | pasture
    slope = np.zeros((n, n), "float32"); slope[0] = 45.0; slope[1] = 60.0
    ndvi = np.full((n, n), 0.1, "float32")
    reg = {"land": np.ones((n, n), bool), "slope_deg": slope}
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    assert m["dry_grass"][0, :50].all() and not m["rock"][0, :50].any()    # 45 deg: grass
    assert m["rock"][1, :50].all() and not m["dry_grass"][1, :50].any()    # 60 deg: rock
    assert m["rock"][0, 50:].all()                    # other grass keeps the 38 deg rule


def test_bare_coast_with_no_biome_is_sand_not_the_base_layers_grass():
    n = 100
    bid = np.full((n, n), 3, np.uint8)
    bid[:, :40] = 0                                   # no biome on the west 80 m
    dc = np.tile(np.arange(n, dtype="float32") * 2.0, (n, 1))    # metres from the sea
    elev = np.full((n, n), 5.0, "float32"); elev[50:, :] = 80.0  # a high headland south
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "dist_coast_m": dc, "elev": elev}
    ndvi = np.full((n, n), -0.2, "float32")           # bare sand everywhere...
    ndvi[:25, 20:40] = 0.1                            # ...but dune plants here
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    assert m["sand"][:50, :20].all()                  # beach behind the 6 m fringe
    assert m["dune"][:25, 20:40].all() and not m["sand"][:25, 20:40].any()
    assert m["sand"][25:50, 20:40].all()              # bare sand between the dune plants
    assert not m["sand"][:, 40:].any()                # land with a biome keeps it
    assert not m["sand"][50:, 4:].any()               # high ground is not a beach
    assert m["sand"][50:, :4].all()                   # the shoreline fringe is, at any height
    # where the satellite saw nothing (no NDVI), land behind the beach band is
    # unknown, not sand: it stays as it was
    ndvi[:50, 20:40] = np.nan
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    assert not m["sand"][:50, 20:40].any() and m["sand"][:50, :15].all()


def test_golden_grass_is_mottled_green_gold_and_bare_by_the_satellite():
    # one golden material on 41.5% of Point Sur's land, in patches up to 165 ha
    n = 100
    bid = np.full((n, n), 3, np.uint8)
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32")}
    ndvi = np.full((n, n), 0.1, "float32")
    ndvi[:, :33] = 0.3                                # green
    ndvi[:, 66:] = -0.1                               # bare soil
    ndvi[50, 50] = 0.6                                # one green cell in the gold: too small
    ndvi[:10] = np.nan                                # the satellite saw nothing here
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    assert m["dry_grass_green"][20:, :30].all() and not m["dry_grass_green"][:, 36:].any()
    assert m["dry_grass"][20:, 36:63].all()           # the lone green cell stays gold
    assert m["dry_grass_bare"][20:, 69:].all() and not m["dry_grass_bare"][:, :63].any()
    assert m["dry_grass"][:4].all()                   # no NDVI near: golden
    split = sum((m[k] > 0).astype(int) for k in ("dry_grass", "dry_grass_green", "dry_grass_bare"))
    assert (split == 1).all()                         # every cell once
    order = [l["surface"] for l in E.build_surface_layers(m)["layers"]]
    assert order[:3] == ["dry_grass", "dry_grass_green", "dry_grass_bare"]
    # worked in strips of rows: the strips leave no seam
    dry = np.ones((n, n), bool)
    g1, b1 = E.grass_mottling(dry, ndvi, 2.0)
    g2, b2 = E.grass_mottling(dry, ndvi, 2.0, strip=7)
    assert (g1 == g2).all() and (b1 == b2).all()
    # without imagery nothing changes
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES)
    assert set(m) == {"dry_grass"}


def test_the_lawn_only_where_the_turf_is_green():
    from biome_brain import osm
    n = 100
    bid = np.full((n, n), 4, np.uint8)                # pasture...
    bid[:, 50:] = 0                                   # ...and a ranch with no biome
    urban = np.zeros((n, n), np.uint8); urban[:, 50:] = osm.CLASS_CODE["urban"]
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "osm_code": urban}
    ndvi = np.full((n, n), 0.1, "float32"); ndvi[:50] = 0.3     # green north, dry south
    ndvi[90:, :10] = np.nan
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi)
    # irrigated pasture and lawn: the olive green grass, not the stock lawn
    assert m["dry_grass_green"][:50].all() and not m["grass"][:50].any()
    assert m["dry_grass"][55:85].all()                # dry pasture and the ranch yard
    assert m["grass"][92:, :8].all()                  # the satellite saw nothing: as it was
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES)        # no imagery
    assert m["grass"][:, :50].all() and m["dry_grass"][:, 50:].all()
    # a wet meadow (kind water_edge, surface grass) is not pasture: it stays
    # green at NDVI 0.15 (the satellite grade leaves it alone too)
    bid[:, :50] = 6
    wet = _BIOMES + [B(code=6, key="wet_meadow", kind="water_edge")]
    m = E.build_surface_masks(bid, reg, _area(), wet, ndvi=np.full((n, n), 0.15, "float32"))
    assert m["grass"][:, :50].all() and not m["dry_grass"][:, :50].any()


def _dune_scene(n=100):
    """West half hummocks (1 m, 20 m apart), east half flat, all annual grass
    but a strip of scrub; a high terrace on the south rows."""
    y, x = np.mgrid[0:n, 0:n] * 2.0
    dem = np.full((n, n), 5.0)
    dem[:, :50] += np.sin(x[:, :50] * np.pi / 10) * np.sin(y[:, :50] * np.pi / 10)
    elev = np.full((n, n), 5.0); elev[85:] = 40.0
    bid = np.full((n, n), 3, np.uint8); bid[:, :4] = 2
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "dem": dem, "elev": elev}
    ndvi = np.full((n, n), 0.1, "float32")
    ndvi[:, 4:16] = -0.1                              # bare sand
    ndvi[:, 16:30] = 0.24                             # a wet swale (dune grass over 0.25 is green anywhere)
    ndvi[50, 40] = -0.3                               # one bare cell: left out
    # the polygon: all but the north 20 rows (y > 160 m), in map metres
    field = {"name": "t", "polygon": [(-10, -10), (210, -10), (210, 160), (-10, 160)],
             "relief_m": 0.3, "max_elev_m": 25.0}
    return bid, reg, ndvi, field


def test_a_dune_field_is_the_rough_grass_inside_its_polygon():
    bid, reg, ndvi, field = _dune_scene()
    f = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field], ndvi)["field"]
    assert f[25:80, 4:50].all()                       # hummocks (the scrub edge stays put)
    assert f[25:80, 50:56].all()                      # within DUNE_FIELD_REACH_M of them
    edge = f[25:80, 56:64]                            # the edge frays into the grass
    assert 0.2 < edge.mean() < 0.8 and edge[:, 0].mean() > edge[:, -1].mean()
    assert not f[:, 66:].any()                        # flat pasture beyond
    assert not f[:18].any()                           # outside the polygon
    assert not f[87:].any()                           # above max_elev_m
    assert not f[:, :4].any()                         # scrub is not grass
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, ndvi=ndvi, dune_fields=[field])
    assert (m["sand"][25:80, 8:12] > 0).mean() > 0.9    # its edges fray, its middle is sand
    # sand and dune grass interlock across a band, not along a line
    band = m["sand"][25:80, 15:19] > 0
    assert 0.1 < band.mean() < 0.9
    # the swale only in the hollows (ground under its Gaussian), never on a crest
    dem = reg["dem"]
    from scipy import ndimage
    hollow = (dem - ndimage.gaussian_filter(dem, E.DUNE_CREST_SIGMA_M / 2.0)) < 0
    # (painted the olive green grass, not the stock coastal grass)
    assert "water_edge" not in m
    swale = m[E.DUNE_SWALE_SURFACE][25:80, 17:29] > 0
    # (hollows here are narrower than the fray band, so some crosses their rim)
    low = hollow[25:80, 17:29]
    assert swale[low].mean() > 2.5 * swale[~low].mean()
    # dune grass between, frayed by a little sand on the windy crests
    dune = m["dune"][25:80, 33:48] > 0
    assert dune.mean() > 0.6 and (dune | (m["sand"][25:80, 33:48] > 0)).all()
    for g in E.GRASS_SURFACES:
        if g != E.DUNE_SWALE_SURFACE:
            assert g not in m or not m[g][f].any()
    assert m["dry_grass"][25:80, 66:].all()           # the grass beyond is golden as before
    # without NDVI the whole field is dune grass, but where the scrub beside it
    # is painted across the edge
    m = E.build_surface_masks(bid, reg, _area(), _BIOMES, dune_fields=[field])
    inn = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field])["scrub_in"]
    assert m["dune"][f & ~inn].all() and "sand" not in m
    # relief_m 0: all the grass of the polygon below max_elev_m (a sand flat)
    flat = E.dune_field_masks(bid, reg, _area(), _BIOMES, [{**field, "relief_m": 0.0}])["field"]
    assert flat[25:80, 4:].all() and not flat[87:].any()
    # a field off the map, or none, changes nothing
    far = {**field, "polygon": [(5000, 5000), (5100, 5000), (5100, 5100)]}
    assert E.dune_field_masks(bid, reg, _area(), _BIOMES, [far], ndvi) == {}
    assert E.dune_field_masks(bid, reg, _area(), _BIOMES, [], ndvi) == {}


def test_dune_sand_frays_into_the_grass_and_holds_the_crests():
    # from 25 m the sand was cream ovals with crisp rims on the grass (a
    # camouflage pattern): the limit is warped by world-fixed noise and raised
    # on crests, where the wind keeps the sand open
    n = 100
    y, x = np.mgrid[0:n, 0:n] * 2.0
    dem = 5.0 + np.sin(x * np.pi / 20) * np.sin(y * np.pi / 20)
    bid = np.full((n, n), 3, np.uint8)
    reg = {"land": np.ones((n, n), bool), "slope_deg": np.zeros((n, n), "float32"),
           "dem": dem, "elev": np.full((n, n), 5.0)}
    ndvi = np.full((n, n), E.DUNE_SAND_NDVI_MAX + 0.02, "float32")   # sparse dune grass, near the sand limit
    field = {"name": "t", "polygon": [(-10, -10), (210, -10), (210, 210), (-10, 210)],
             "relief_m": 0.0, "max_elev_m": 25.0}
    f = E.dune_field_masks(bid, reg, _area(), _BIOMES, [field], ndvi)
    from scipy import ndimage
    crest = (dem - ndimage.gaussian_filter(dem, E.DUNE_CREST_SIGMA_M / 2.0)) > 0
    inner = np.zeros((n, n), bool); inner[5:-5, 5:-5] = True
    on_crest, in_hollow = f["sand"][crest & inner].mean(), f["sand"][~crest & inner].mean()
    assert on_crest > 0.6 and in_hollow < 0.4         # an even NDVI, but sand on the crests
    assert 0.05 < f["sand"][~crest & inner].mean()    # the noise frays it into the hollows too
    # the same ground gives the same sand wherever the window starts
    shift = TerrainArea(crs=_area().crs, transform=from_origin(40, 200, 2.0, 2.0),
                        cell_m=2.0, rows=n, cols=n)   # 20 cells east
    reg2 = {k: (v[:, 20:] if isinstance(v, np.ndarray) else v) for k, v in reg.items()}
    reg2 = {k: np.pad(v, ((0, 0), (0, 20)), mode="edge") for k, v in reg2.items()}
    f2 = E.dune_field_masks(np.pad(bid[:, 20:], ((0, 0), (0, 20)), mode="edge"), reg2, shift,
                            _BIOMES, [{**field, "polygon": [(-10, -10), (410, -10), (410, 210), (-10, 210)]}],
                            np.pad(ndvi[:, 20:], ((0, 0), (0, 20)), mode="edge"))
    assert (f2["sand"][20:80, 10:60] == f["sand"][20:80, 30:80]).mean() > 0.97


def test_edge_noise_is_fixed_to_the_world():
    a = from_origin(1000, 5000, 2.0, 2.0)
    n1 = E.edge_noise(a, slice(0, 50), slice(0, 80))
    n2 = E.edge_noise(a, slice(10, 50), slice(30, 80))             # a part of the same grid
    assert np.allclose(n1[10:, 30:], n2, atol=1e-6)
    b = from_origin(1060, 5000, 2.0, 2.0)                            # 30 cells east
    assert np.allclose(E.edge_noise(b, slice(0, 50), slice(0, 50)), n1[:, 30:], atol=1e-6)
    assert -1.01 <= n1.min() < -0.2 and 0.2 < n1.max() <= 1.01
    # smooth at the cell scale, varied over tens of metres
    assert np.abs(np.diff(n1, axis=1)).mean() < 0.15 and n1.std() > 0.15


def test_green_and_bare_grass_fray_into_the_gold():
    # the green/gold split followed a smooth NDVI contour: a straight seam and
    # round bare discs. Warped by world-fixed noise, the border wanders
    n = 120
    dry = np.ones((n, n), bool)
    ndvi = np.tile(np.linspace(0.1, 0.4, n, dtype="float32"), (n, 1))   # a smooth west-east ramp
    g0, _ = E.grass_mottling(dry, ndvi, 2.0)
    g1, _ = E.grass_mottling(dry, ndvi, 2.0, transform=_area(n=n).transform)
    first = lambda g: np.array([np.argmax(r) if r.any() else n for r in g])
    assert np.ptp(first(g0)) <= 1                     # without: one straight seam
    assert np.ptp(first(g1)) >= 6                     # with: it wanders 12 m or more
    assert abs(g1.mean() - g0.mean()) < 0.08          # about as much green
    # strips leave no seam with the noise on either
    g2, _ = E.grass_mottling(dry, ndvi, 2.0, strip=7, transform=_area(n=n).transform)
    assert (g1 == g2).all()


def test_a_dune_field_moves_the_grass_bushes_and_adds_none():
    from biome_brain import features as F
    bid, reg, ndvi, field = _dune_scene()
    area = _area()
    f = E.dune_field_masks(bid, reg, area, _BIOMES, [field], ndvi)
    cell = lambda r: (int((200 - r["z"]) / 2), int(r["x"] / 2))
    dunes, grass = F.open_ground_instances(bid, area, reg, _BIOMES, ndvi=ndvi, dune_fields=[field])
    assert dunes and grass
    assert all(f["dune"][cell(r)] for r in dunes)     # dune bushes on the field's dune grass
    assert not any(f["field"][cell(r)] for r in grass)
    d0, g0 = F.open_ground_instances(bid, area, reg, _BIOMES, ndvi=ndvi)
    assert not d0 and len(g0) > len(grass)
    assert len(dunes) + len(grass) <= len(d0) + len(g0)   # none added
    assert len(dunes) >= (len(d0) + len(g0) - len(grass)) * 0.95


def test_dune_fields_in_a_profile(tmp_path):
    from biome_brain.profile import ProfileError, dune_fields
    ok = {"dune_fields": [{"polygon": [[0, 0], [10, 0], [10, 10]]}]}
    assert dune_fields(ok) == [{"name": "dune_field_0", "polygon": [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)],
                                "relief_m": 0.3, "max_elev_m": 25.0}]
    assert dune_fields({}) == [] and dune_fields(None) == []
    for bad in ({"dune_fields": {"polygon": []}}, {"dune_fields": [{"polygon": [[0, 0], [1, 1]]}]},
                {"dune_fields": [{"polygon": [[0, "a"], [1, 1], [2, 2]]}]},
                {"dune_fields": [{"polygon": [[0, 0], [1, 0], [1, 1]], "relief_m": -1}]},
                {"dune_fields": [{"name": "x"}]}):
        with pytest.raises(ValueError):
            dune_fields(bad)
    text = open(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"), encoding="utf-8").read()
    p = tmp_path / "p.yaml"
    p.write_text(text.replace("relief_m: 0.25", "relief_m: -0.3"), encoding="utf-8")
    with pytest.raises(ProfileError, match="dune_fields"):
        load_profile(str(p))
    # Point Sur's: the dune field west of Highway 1 and the tombolo flat, both
    # on the 20 km map and the 5 km test window
    for name in ("point-sur-20k", "big-sur"):
        fields = dune_fields(load_profile(os.path.join(ROOT, "profiles", name + ".yaml")).output)
        assert [f["name"] for f in fields] == ["el_sur_dunes", "point_sur_tombolo"]
        for f in fields:
            e, n = zip(*f["polygon"])
            assert 598224 <= min(e) and max(e) <= 603344 and 4016688 <= min(n) and max(n) <= 4021808
            # Highway 1 runs from about E 599500 at N 4019800 to E 600200 at
            # N 4018600 here: every corner stays at least 100 m west of it
            for pe, pn in f["polygon"]:
                hwy = 599500 + (4019800 - pn) * (700 / 1200)
                assert pe <= hwy - 100, (f["name"], pe, pn)


# --------------------------------------------------------------------------- #
# the materials
# --------------------------------------------------------------------------- #
def _own_guids():
    out = {}
    for d, _dirs, files in os.walk(ADDON):
        for f in files:
            if f.endswith(".meta"):
                m = re.search(r'Name "\{([0-9A-F]{16})\}([^"]+)"', _read(d, f))
                out[m.group(2)] = m.group(1)
    return out


def test_every_resource_the_ground_and_air_files_name_is_real():
    from biome_brain import manifest
    own = _own_guids()
    assert len(set(own.values())) == len(own), "two Biome Brain files share a GUID"
    assert not set(own.values()) & set(STOCK.values())
    texts = {}
    for d, _dirs, fs in os.walk(ADDON):                  # materials, ground cover, weather
        for f in fs:
            if not f.endswith(".meta"):
                texts[f] = open(os.path.join(d, f), encoding="utf-8", errors="replace").read()
    for path in [WRITER] + glob.glob(os.path.join(ROOT, "profiles", "*.yaml")):
        texts[os.path.basename(path)] = open(path, encoding="utf-8", errors="replace").read()
    # the plugin's environment code (the rest of the file belongs to other tests)
    c = _read(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain", "BB_Features.c")
    texts["BB_Features.c ApplyEnvironment"] = c[c.index("void ApplyEnvironment("):
                                                c.index("//! First entity whose class name is cls")]
    texts["manifest.py WEATHER_MACHINES"] = "\n".join('"%s"' % v for v in manifest.WEATHER_MACHINES.values())
    seen = 0
    for name, text in texts.items():
        for guid, rel in REF.findall(text):
            seen += 1
            want = own.get(rel) if "/BiomeBrain/" in rel else STOCK.get(rel)
            assert want is not None, f"{name} names {rel}: not a known resource"
            assert want == guid, f"{name}: {rel} is {{{want}}}, not {{{guid}}}"
    assert seen > 200


def test_default_materials_fit_their_surface():
    d = _defaults()
    assert d["dry_grass"].endswith("BB_GoldenGrass_01.emat")
    assert d["oak_floor"].endswith("BB_OakFloor_01.emat")
    assert d["redwood_floor"].endswith("BB_RedwoodFloor_01.emat")
    assert d["sage_scrub"].endswith("BB_SageScrub_01.emat")
    assert d["sand"].endswith("BB_Sand_01.emat")          # not the sea bed: it grows seaweed
    assert d["grass"].endswith("Grass_01.emat")           # lawns, pasture and meadows stay green
    assert d["dry_grass_green"].endswith("BB_GreenGrass_01.emat")
    assert d["dry_grass_bare"].endswith("BB_GrassBare_01.emat")


def test_the_mottled_grass_materials_and_their_family():
    # a block over five materials hands a dropped one's ground to a relative:
    # the green and bare grass must go to the golden grass, not to scrub or sand
    fam = re.search(r"Families = \{(.*?)\};", _read(WRITER), re.S).group(1)
    grass = next(f for f in re.findall(r"new\[\] \{([^}]*)\}", fam) if '"dry_grass"' in f)
    assert {'"dry_grass_green"', '"dry_grass_bare"', '"water_edge"'} <= {s.strip() for s in grass.split(",")}
    green, bare, gold = _mat("BB_GreenGrass_01.emat"), _mat("BB_GrassBare_01.emat"), _mat("BB_GoldenGrass_01.emat")
    middle = lambda s: float(re.search(r"^ MiddleBCRBlend (\S+)", s, re.M).group(1))
    # green: the stock mountain grass texture, dulled to olive, with olive blades
    # and the golden clutter (the stock MountainGrass set's yellow flowers read
    # as a spring meadow, and two sets met in a hard seam at eye height)
    assert "MountainGrass_01_BCR" in green and middle(green) > 0   # differs past the clutter range
    assert "c_set_MountainGrass_01.conf" not in green and "cp_MountainGrass_01.emat" not in green
    assert "BB_cp_GreenGrass_01.emat" in green and "BB_c_set_GoldenGrass_01.conf" in green
    r, g, b = (float(v) for v in re.search(r"^ Color (\S+) (\S+) (\S+)", green, re.M).groups())
    assert g > r                                      # out of a brown texture, the photo's green (test_grasscolor)
    cp_green, cp_gold0 = _mat("BB_cp_GreenGrass_01.emat"), _mat("BB_cp_GoldenGrass_01.emat")
    tint = lambda s: [float(v) for v in re.search(r"^ Color (\S+) (\S+) (\S+)", s, re.M).groups()]
    assert tint(cp_green)[0] / tint(cp_green)[1] < tint(cp_gold0)[0] / tint(cp_gold0)[1]   # less orange
    # the blades take the photo's colour as much as the golden ones do: the
    # ground follows the photo (an earlier green, with the stock grass set's own
    # blades, read as mint in the game; look again when this one is seen there)
    lerp = lambda s: float(re.search(r"^ SatMapLerp (\S+)", s, re.M).group(1))
    assert lerp(cp_green) == lerp(cp_gold0) == 0.6
    strip = lambda s: re.sub(r"^ (Color|SatMapLerp) .*$", "", s, flags=re.M)
    assert strip(cp_green) == strip(cp_gold0)         # the same blades otherwise
    # bare: red-brown soil, short sparse golden blades, no clutter
    assert "ForestClearing_Deciduous_01_BCR" in bare and "ClutterConfig" not in bare
    assert "BB_cp_GrassBare_01.emat" in bare and middle(bare) > 0
    cp, cp_gold = _mat("BB_cp_GrassBare_01.emat"), _mat("BB_cp_GoldenGrass_01.emat")
    num = lambda s, k: float(re.search(r"^ %s (\S+)" % k, s, re.M).group(1))
    assert num(cp, "Height") < num(cp_gold, "Height") / 2 and num(cp, "Plants") < num(cp_gold, "Plants")
    # both grow blades (Write-SurfaceLayers reads PlantMat in our own files)
    assert re.search(r"^\s*PlantMat\s", green, re.M) and re.search(r"^\s*PlantMat\s", bare, re.M)
    assert "BB_GoldenGrass_01" not in green + bare and gold
    # the three grasses blend the satellite map alike, so a
    # green or bare patch shows no step in tone against the gold far away
    sat = lambda s, k: float(re.search(r"^ %s (\S+)" % k, s, re.M).group(1))
    assert sat(green, "SatMapBlend") == sat(bare, "SatMapBlend") == sat(gold, "SatMapBlend")
    assert num(cp, "SatMapLerp") == num(cp_gold, "SatMapLerp")


def test_footsteps_and_ground_cover_of_each_material():
    step = lambda s: re.search(r'SurfaceProperties "\{[0-9A-F]{16}\}Common/Materials/Game/([^"]+)\.gamemat"', s).group(1)
    blend = lambda s: float(re.search(r"^ SatMapBlend (\S+)", s, re.M).group(1))
    grass, oak, red = _mat("BB_GoldenGrass_01.emat"), _mat("BB_OakFloor_01.emat"), _mat("BB_RedwoodFloor_01.emat")
    sage, sand, bare = _mat("BB_SageScrub_01.emat"), _mat("BB_Sand_01.emat"), _mat("BB_RedSoilBare_01.emat")
    assert step(grass) == "grass_dry_tall" and step(sand) == "sand" and step(sage) == "grass_dry"
    assert step(oak) == "foliage_fallen_leaves" and step(red) == "soil_forest_coniferous"
    # the satellite shows tree crowns over a closed forest floor, and cloud and
    # surf over a beach: those keep their own colour
    assert blend(red) == 0 and blend(sand) == 0
    assert 0.2 <= blend(grass) <= 0.7 and blend(sage) >= 0.4
    # open oak woodland is the golden grass with leaf litter: from across a
    # valley it must read as the grass does (same blades, textures, far colour
    # and satellite blend), not as brown polygons on the gold
    same = lambda key: re.search(r"^ %s .*$" % key, grass, re.M).group(0) == re.search(r"^ %s .*$" % key, oak, re.M).group(0)
    assert all(same(k) for k in ("PlantMat", "BCRMap", "BCRMiddleMap", "MiddleColor", "MiddleBCRBlend",
                                 "SatMapBlend", "SatMapBrightness")
               if k not in ("PlantMat", "MiddleColor"))
    # the forest floors kept their own tint when the grass was set to the photo
    # (test_grasscolor): the oak floor has the golden blades and far colour the
    # grass had before
    old, new = _mat("BB_cp_OakGrass_01.emat"), _mat("BB_cp_GoldenGrass_01.emat")
    assert "BB_cp_OakGrass_01.emat" in oak and "\n MiddleColor 1.2 0.92 0.64 1" in oak.replace("\r", "")
    assert re.sub(r"^ Color .*$", "", old, flags=re.M) == re.sub(r"^ Color .*$", "", new, flags=re.M)
    litter = _read(ADDON, "Configs", "Clutter", "BiomeBrain", "BB_c_collection_oak_floor_01.conf")
    assert "c_fallen_leaves_02.conf" in litter and "c_fallen_leaves_01.conf" in litter
    # nothing grows on sand or on a road bed
    assert "ClutterConfig" not in sand and "PlantMat" not in sand
    assert "ClutterConfig" not in bare and "PlantMat" not in bare
    assert "BB_cp_GoldenGrass_01.emat" in grass and "BB_c_set_GoldenGrass_01.conf" in grass
    assert "BB_c_set_OakFloor_01.conf" in oak and "BB_c_set_RedwoodFloor_01.conf" in red
    assert "BB_c_set_SageScrub_01.conf" in sage
    # flat files, as every Biome Brain material tested in Workbench is
    for name in os.listdir(os.path.join(ADDON, "Terrains", "BiomeBrain")):
        if name.endswith(".emat"):
            assert re.match(r"\w+ \{\r?\n", _mat(name)), f"{name} inherits; not a pattern proven here"


def test_redwood_floor_grows_ferns_whatever_the_mask_picks():
    conf = lambda n: _read(ADDON, "Configs", "Clutter", "BiomeBrain", n)
    cols = re.findall(r'^  "\{[0-9A-F]{16}\}([^"]+)"', conf("BB_c_set_RedwoodFloor_01.conf"), re.M)
    assert len(cols) == 6 and cols[0].endswith("BB_c_collection_redwood_floor_01.conf")
    assert sum(c.endswith("c_collection_fern_mixed.conf") for c in cols) == 4
    base = conf("BB_c_collection_redwood_floor_01.conf")
    assert "c_Dryopteris_filix-mas_01_small.conf" in base and "c_fallen_needles_01.conf" in base
    assert "picea" not in base.lower() and "coppice" not in base.lower()   # no spruce seedlings


def test_a_clutter_set_without_a_mask_names_one_collection():
    # every stock set without a DistributionMap names one collection (the
    # game's sets with more carry a mask or inherit one, which picks between
    # them); what a second entry does without one is not known, so ours do
    # not have one
    sets = glob.glob(os.path.join(ADDON, "Configs", "Clutter", "BiomeBrain", "BB_c_set_*.conf"))
    assert len(sets) >= 5
    for f in sets:
        text = open(f, encoding="utf-8").read()
        cols = re.findall(r'^  "\{[0-9A-F]{16}\}([^"]+)"', text, re.M)
        assert cols, os.path.basename(f)
        if "DistributionMap " not in text:
            assert len(cols) == 1, f"{os.path.basename(f)}: {len(cols)} collections and no mask"


def test_golden_grass_breaks_into_tussocks_dead_stalks_and_mounds():
    # Point Sur's summer grass is grazed turf with taller tussocks, dead
    # thistle and dock stalks, yarrow and low grey sage mounds (study A, 1 m
    # scale), not an even carpet: one collection, everywhere on the gold
    conf = lambda n: _read(ADDON, "Configs", "Clutter", "BiomeBrain", n)
    cset = conf("BB_c_set_GoldenGrass_01.conf")
    assert "DistributionMap" not in cset
    assert re.findall(r'^  "\{[0-9A-F]{16}\}([^"]+)"', cset, re.M) == [
        "Configs/Clutter/BiomeBrain/BB_c_collection_golden_forbs_01.conf"]
    col = conf("BB_c_collection_golden_forbs_01.conf")
    occ = {re.search(r"/(\w+)\.conf", c).group(1): int(o) for c, o in re.findall(
        r'ClutterConfig "([^"]+)"\s*\n\s*Occurrence (\d+)', col)}
    assert sum(occ.values()) <= 100 and len(occ) == len(re.findall("ClutterDefinition", col))
    # what the two stock collections held (tall oat grass, dry thistle) stays
    # the most common; the new forbs, tussocks and mounds share about a third
    assert max(occ, key=occ.get) == "c_Arrhenatherum_elatius_01"
    assert occ["c_Carduus_acanthoides_Dry_01"] >= 5
    new = ("BB_c_oat_grass_01", "c_Carduus_acanthoides_Dry_aut_01", "c_Rumex_crispus_01_aut",
           "c_Achillea_millefolium_01_dense", "BB_c_golden_sage_mound_01")
    assert all(occ[n] > 0 for n in new) and 20 <= sum(occ[n] for n in new) <= 45
    # the GPU: the grass views lost 10-17% fps and up to 30% of the 1% low
    # with the forbs at full weight; the rusty autumn dock and thistle read
    # orange from 25 m. Half weight, and the sage mounds as sparse as the oat
    # tussocks
    assert occ["c_Rumex_crispus_01_aut"] <= 4 and occ["c_Carduus_acanthoides_Dry_aut_01"] <= 3
    # the sage mounds: the sage scrub's Artemisia at half size (0.5-0.8 m)
    mound, sage = conf("BB_c_golden_sage_mound_01.conf"), conf("BB_c_sage_shrub_01.conf")
    model = lambda s: re.search(r'^ Model "([^"]+)"', s, re.M).group(1)
    num = lambda s, k: float(re.search(r"^ %s (\S+)" % k, s, re.M).group(1))
    assert model(mound) == model(sage)
    assert (num(mound, "MinScale"), num(mound, "MaxScale")) == (0.5, 0.8)
    assert num(mound, "Density") <= 0.3 and num(mound, "MaxDrawDistance") <= 0.6
    # lower grass blades, so the tussocks and stalks stand out of them
    blades = _mat("BB_cp_GoldenGrass_01.emat")
    assert num(blades, "Height") == 0.55
    # the blades and the far ground take more of the satellite's mottling
    assert num(blades, "SatMapLerp") == 0.6
    grass = _mat("BB_GoldenGrass_01.emat")
    assert num(grass, "SatMapBlend") == 0.6
    # past the detail range the autumn middle texture, tinted gold, carries
    # on where the clutter ends (about 100 m), instead of a plain colour
    assert 0 < num(grass, "MiddleBCRBlend") <= 1
    r, g, b = (float(v) for v in re.search(r"^ MiddleColor (\S+) (\S+) (\S+)", grass, re.M).groups())
    assert b > r      # the straw of the photo out of a browner texture (test_grasscolor)
    assert "MountainGrass_01_Middle_aut_BCR" in grass


def test_clutter_definition_ids_are_unique():
    ids = []
    for f in glob.glob(os.path.join(ADDON, "Configs", "Clutter", "BiomeBrain", "*.conf")):
        ids += re.findall(r'ClutterDefinition "\{([0-9A-F]{16})\}"', open(f, encoding="utf-8").read())
    assert len(ids) >= 20 and len(ids) == len(set(ids))


def test_profiles_keep_shrubs_off_the_road_beds():
    for name in ("point-sur-20k", "big-sur"):
        mats = load_profile(os.path.join(ROOT, "profiles", name + ".yaml")).output["surface_materials"]
        assert mats["road_bed"].endswith("BB_RedSoilBare_01.emat")
        assert mats["rock"].endswith("BB_Rock_01.emat")


def test_summer_dry_grassland_of_the_southern_presets_is_golden():
    # their grass biome is keyed `grassland` / `mountain_grassland`: a key rule
    # would also turn the worldwide profile's grassland gold, so the profiles say it
    for name in ("ca-south-coast-chaparral", "ca-transverse-ranges"):
        prof = load_profile(os.path.join(ROOT, "profiles", name + ".yaml"))
        assert {E.surface_for(b) for b in prof.biomes if b.kind == "grass"} == {"grass"}
        assert prof.output["surface_materials"]["grass"].endswith("BB_GoldenGrass_01.emat")
    world = load_profile(os.path.join(ROOT, "profiles", "worldwide.yaml"))
    assert "surface_materials" not in (world.output or {})


# --------------------------------------------------------------------------- #
# the ground-paint writer and the five materials a terrain block holds
# --------------------------------------------------------------------------- #
PS = __import__("shutil").which("powershell")
TOOLS = os.path.abspath(os.path.join(ROOT, "enfusion", "tools"))


@pytest.mark.skipif(PS is None, reason="needs Windows PowerShell")
def test_a_crowded_block_keeps_its_road_and_takes_the_materials_with_it(tmp_path):
    import subprocess
    from PIL import Image
    n = 128                                           # one tile: 4 x 4 blocks of 32 cells
    asc = tmp_path / "heightmap.asc"
    with open(asc, "w") as f:
        f.write(f"ncols {n}\nnrows {n}\nxllcorner 0\nyllcorner 0\ncellsize 2.0\nNODATA_value -9999\n")
        for _ in range(n):
            f.write(" ".join(["50"] * n) + "\n")
    hand = tmp_path / "handoff"; hand.mkdir()
    # eight surfaces side by side in the west blocks: six grounds 4 cells wide,
    # a 3-cell road (the weakest of them), then rock to the east edge
    stripes = ["dry_grass", "sage_scrub", "forest_floor", "oak_floor", "pine_floor", "redwood_floor"]
    masks = {s: np.zeros((n, n), np.uint8) for s in stripes + ["rock", "road_bed"]}
    for i, s in enumerate(stripes):
        masks[s][:, i * 4:i * 4 + 4] = 255
    masks["road_bed"][:, 24:27] = 255
    masks["rock"][:, 27:] = 255
    order = ["grass"] + [s for s in E.SURFACE_PAINT_ORDER if s in masks]
    Image.fromarray(np.zeros((n, n), np.uint8)).save(hand / "surface_grass.png")   # base: its mask is not read
    for s, m in masks.items():
        Image.fromarray(m).save(hand / f"surface_{s}.png")
    bare = [k for k in _own_guids() if k.endswith("BB_RedSoilBare_01.emat")][0]
    (hand / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(
        dict.fromkeys(order, 1), {"road_bed": "{%s}%s" % (_own_guids()[bare], bare)})))
    addon, terr = tmp_path / "addon", tmp_path / "addon" / "Terrain"
    script = f"""$ErrorActionPreference = 'Stop'
& '{TOOLS}\\New-BiomeBrainAddon.ps1' -AddonDir '{addon}' -Title t -Cells {n} -CellSize 2
& '{TOOLS}\\Write-TerrainHeights.ps1' -Asc '{asc}' -TerrainDir '{terr}' -NoBackup
& '{TOOLS}\\Write-SurfaceLayers.ps1' -TerrainDir '{terr}' -Handoff '{hand}'
"""
    r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    line = next(l for l in r.stdout.splitlines() if l.startswith("surfaces:"))
    share = {k: float(v) for k, v in re.findall(r"(\w+) ([0-9.]+)%", line)}
    # the base (a lawn here) is under none of it: no fringe of it along the
    # edges, and it takes none of the block's five places (8 materials, not 9)
    assert "4 of 16 blocks had more than 5 materials (up to 8)" in line
    assert share["Grass_01"] == 0
    # the road bed is the weakest of the eight and still there
    assert share["BB_RedSoilBare_01"] > 1.5
    assert "max 5 materials in a block" in line
    # a forest floor that had to go went to another forest floor
    assert re.search(r"([0-9.]+)% of the map went to a like material", line)
    assert float(re.search(r"([0-9.]+)% of the map went to a like material", line).group(1)) > 0
    # the materials came with their ground cover
    assert (addon / "Terrains" / "BiomeBrain" / "BB_GoldenGrass_01.emat.meta").exists()
    assert (addon / "Configs" / "Clutter" / "BiomeBrain" / "BB_c_set_GoldenGrass_01.conf.meta").exists()
    head = (terr / "Terrain.terr").read_bytes()
    for name in (b"BB_GoldenGrass_01.emat", b"BB_OakFloor_01.emat", b"BB_RedwoodFloor_01.emat",
                 b"BB_SageScrub_01.emat", b"BB_RedSoilBare_01.emat", b"Rock_01.emat"):
        assert name in head
    # grass blades (GRAS, GCTD): 64 m blocks in 6 x 6 cells; bit i of a cell =
    # the block's material i grows grass there
    import struct

    def chunks(b):
        o, out = 12, {}
        while o + 8 <= len(b):
            size = struct.unpack(">I", b[o + 4:o + 8])[0]
            out[b[o:o + 4].decode()] = b[o + 8:o + 8 + size]
            o += 8 + size
        return out
    assert struct.unpack("<fH", chunks(head)["GRAS"]) == (pytest.approx(64 / 6), 6)
    names = [m.decode() for m in re.findall(rb"/(\w+)\.emat", chunks(head)["MATS"])]
    tile = chunks((terr / ".Data" / "Terrain_0.ttile").read_bytes())
    lrs, o, mats = tile["LRS2"], 0, {}
    while o < len(lrs):
        block, count = struct.unpack("<iH", lrs[o:o + 6])
        mats[block] = [names[i] for i in struct.unpack(f"<{count}H", lrs[o + 6:o + 6 + 2 * count])]
        o += 6 + 2 * count
    g = tile["GCTD"]
    assert struct.unpack("<H", g[:2])[0] == 37 and (len(g) - 2) % 41 == 0
    cells = {}
    for o in range(2, len(g), 41):
        bx, bz = struct.unpack("<HH", g[o:o + 4])
        c = np.frombuffer(g[o + 5:o + 41], np.uint8)
        assert g[o + 4] == np.bitwise_or.reduce(c)
        cells[bz * 4 + bx] = c.reshape(6, 6)
    assert set(cells) == {0, 4, 8, 12}                  # the rock to the east grows nothing
    grown = {mats[0][i] for i in range(5) if (cells[0] >> i & 1).any()}
    assert grown and grown <= {"BB_GoldenGrass_01", "BB_SageScrub_01", "BB_OakFloor_01"}
    assert cells[0][:, 0].all() and not cells[0][:, 5].any()      # grass in the west, rock in the east


def test_a_dune_field_sees_the_same_ground_whatever_the_sea_holds():
    # a window build carries the sea floor's depths, a tiled bundle 0 m: the
    # relief filter fills the sea with the nearest land first
    bid, reg, ndvi, field = _dune_scene()
    reg = dict(reg); land = np.ones_like(reg["land"]); land[:, 90:] = False
    reg["land"] = land
    deep, flat = dict(reg), dict(reg)
    deep["dem"] = reg["dem"].copy(); deep["dem"][:, 90:] = -30.0
    flat["dem"] = reg["dem"].copy(); flat["dem"][:, 90:] = 0.0
    near = {**field, "relief_m": 0.3}
    a = E.dune_field_masks(bid, deep, _area(), _BIOMES, [near], ndvi)
    b = E.dune_field_masks(bid, flat, _area(), _BIOMES, [near], ndvi)
    assert (a["field"] == b["field"]).all() and (a["sand"] == b["sand"]).all()
    assert not a["field"][:, 66:90].any()             # the flat land by the sea is no dune


def test_a_closed_forest_floor_lies_under_the_crowns(tmp_path):
    """Bixby's south slope: redwood floor filled the whole mapped polygon, a
    bare dark slab with straight edges where the lidar sees shrubs."""
    n = 200
    a = np.zeros((2 * n, 2 * n), "uint8")                       # 1 m cells, half metres
    a[:, :200] = 30                                             # 15 m crowns in the west half
    a[:80, 300:] = 255                                          # not surveyed in a corner
    chm = str(tmp_path / "chm.tif")
    with rasterio.open(chm, "w", driver="GTiff", width=2 * n, height=2 * n, count=1, dtype="uint8",
                       crs="EPSG:26910", transform=from_origin(0, 2 * n, 1, 1)) as ds:
        ds.write(a, 1)
    floor = np.zeros((n, n), "uint8")
    floor[20:180, 20:180] = 255
    masks = {"redwood_floor": floor, "sage_scrub": np.where(floor, 0, 255).astype("uint8")}
    before = {k: v.copy() for k, v in masks.items()}
    assert E.thin_forest_floors(masks, _area(n=n), chm) > 0
    red, sage = masks["redwood_floor"] > 0, masks["sage_scrub"] > 0
    assert red[60:140, 40:85].all()                             # under the crowns
    assert sage[60:140, 120:170].mean() > 0.95                  # the slab without any is sage
    assert red[26:30, 160:174].mean() > 0.9                     # unseen: as the map has it
    assert (red ^ sage).all()                                   # every cell one surface
    strips = {k: v.copy() for k, v in before.items()}
    E.thin_forest_floors(strips, _area(n=n), chm, strip=37)
    assert all((strips[k] == masks[k]).all() for k in masks)    # the same however it is cut


def test_the_forest_floor_is_dark_from_afar():
    """The stock deciduous floor's far colour is salmon: ours is that material
    with the far colour of a shaded floor."""
    mat = _mat("BB_ForestFloor_01.emat")
    r, g, b = map(float, re.search(r"^ MiddleColor (\S+) (\S+) (\S+)", mat, re.M).groups())
    assert g >= r > b and g < 0.1
    assert "PlantMat" not in mat and re.search(r"^ SatMapBlend 0$", mat, re.M)
    for name in ("point-sur-20k", "big-sur"):
        p = load_profile(os.path.join(ROOT, "profiles", name + ".yaml"))
        assert p.output["surface_materials"]["forest_floor"].endswith("BB_ForestFloor_01.emat")
