"""Lush canyon floors (lushcanyon.py, canyonplants.py): where the zone lies,
what it paints, and what stands in it."""

from __future__ import annotations

import json
import os
import re

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from PIL import Image                                      # noqa: E402
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import canyonplants as CP                 # noqa: E402
from biome_brain import lushcanyon as L                    # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.groundedges import write_ground_edges     # noqa: E402
from biome_brain.profile import ProfileError, load_profile  # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain", "BB_Features.c")
LEFT, BOTTOM, CELL, N = 600000.0, 4000000.0, 2.0, 200       # a 400 m map
ZONE_M = 22.0                                               # trees to 22 m either side


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(LEFT, BOTTOM + N * CELL, CELL, CELL),
                       cell_m=CELL, rows=N, cols=N)


def _xz():
    """Local x, z of every cell centre."""
    c = (np.arange(N) + 0.5) * CELL
    return np.meshgrid(c, (N - np.arange(N) - 0.5) * CELL)


def _bundle(tmp_path, *, grade=0.03, wall=False, canopy=True, ndvi=0.35, surface="sage_scrub",
            roads=(), base=50.0, tall=14.0):
    """A creek along x = 200 in a V-shaped canyon: flat for 24 m each side, then
    a 35 degree wall (or a cliff at 14 m on the east side), woods to ZONE_M."""
    b = tmp_path / "b"
    hoff = b / "handoff"
    hoff.mkdir(parents=True)
    (b / "objects").mkdir()
    area = _area()
    x, z = _xz()
    d = np.abs(x - 200.0)
    bed = base + grade * z
    h = bed + 0.02 * d + np.maximum(0.0, d - 24.0) * 0.7
    if wall:
        h = np.where(x > 214.0, bed + np.minimum((x - 214.0) * 2.2, 18.0), h)
    h = h.astype("float32")
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", width=N, height=N, count=1,
                       dtype="float32", crs=area.crs, transform=area.transform) as ds:
        ds.write(h, 1)
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {N}\nnrows {N}\nxllcorner {LEFT}\nyllcorner {BOTTOM}\ncellsize {CELL}\n"
                "NODATA_value -9999\n")
        np.savetxt(f, h, fmt="%.3f")
    layers = []
    for i, (name, m) in enumerate((("grass", np.ones((N, N), bool)),
                                   (surface, d < 60), ("riverbed", d < 9))):
        Image.fromarray(np.where(m, 255, 0).astype("uint8")).save(hoff / f"surface_{name}.png")
        layers.append({"order": i, "surface": name, "mask": f"surface_{name}.png", "gray": 1,
                       "material_prefab": ""})
    (hoff / "surface_layers.json").write_text(json.dumps({"layers": layers}))
    if ndvi is not None:
        Image.fromarray(np.full((N, N), int(1 + (ndvi + 1) * 127), "uint8")).save(hoff / "ndvi.png")
    chm = None
    if canopy:
        chm = tmp_path / "chm.tif"
        n1 = int(N * CELL)
        c = np.arange(n1) + 0.5
        cx, cz = np.meshgrid(c, n1 - c)
        crown = tall * np.clip(1.2 - 0.08 * np.hypot((cx + 4) % 8 - 4, (cz + 4) % 8 - 4), 0.6, 1.0)
        a = np.where(np.abs(cx - 200) < ZONE_M, crown * 2, 0).astype("uint8")      # half metres
        with rasterio.open(chm, "w", driver="GTiff", width=n1, height=n1, count=1, dtype="uint8",
                           crs=area.crs, transform=from_origin(LEFT, BOTTOM + n1, 1, 1)) as ds:
            ds.write(a, 1)
    (hoff / "forest_inputs.json").write_text(json.dumps(
        {"canopy": str(chm) if chm else None, "land_km2": 0.16, "sea_level_m": 1.0}))
    pts = "\n".join(f"  ShapePoint p{i} {{\n   Position 0 0 {v}\n  }}" for i, v in enumerate(range(0, 400, 10)))
    (b / "rivers.layer").write_text(
        "SplineShapeEntity River_1 { // stream | Test Creek | width: 5 | water: 4\n"
        f" coords 200 {base} 2\n Points {{\n{pts}\n }}\n}}\n")
    if roads:
        import geopandas as gpd
        from shapely.geometry import LineString
        from biome_brain.objects import write_road_lines
        g = gpd.GeoDataFrame({"highway": [hw for hw, _p in roads]}, crs=area.crs, geometry=[
            LineString([(LEFT + px, BOTTOM + pz) for px, pz in p]) for _hw, p in roads])
        write_road_lines(g, area, str(b / "objects"))
    return b, area


def _zone(b, area, **over):
    return L.lush_mask(str(b), area, {**L.DEFAULTS, **over})


def _rows(b):
    out = []
    for line in (b / "objects" / "canyon.csv").read_text().splitlines():
        if line.startswith('"'):
            name, rest = line[1:].split('"')
            v = [float(t) for t in rest.split()]
            out.append((name, *v))
    return out


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def test_on_unless_switched_off_and_a_wrong_value_stops_the_profile_load(tmp_path):
    assert L.settings(None) == L.DEFAULTS and L.settings({"lush_canyons": True}) == L.DEFAULTS
    assert L.settings({"lush_canyons": False}) is None
    assert L.settings({"lush_canyons": {"enabled": False}}) is None
    assert L.settings({"lush_canyons": {"cover_min": 0.6}})["cover_min"] == 0.6
    for bad in (3, {"covr": 1}, {"cover_min": "x"}, {"cover_min": 1.5}, {"plants": 1}, {"redwood_m": -1}):
        with pytest.raises(ValueError, match="lush_canyons"):
            L.validate({"lush_canyons": bad})
    text = open(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"), encoding="utf-8").read()
    p = tmp_path / "p.yaml"
    p.write_text(re.sub(r"(?m)^output:\s*$", "output:\n  lush_canyons: {cover_min: 7}", text, count=1),
                 encoding="utf-8")
    with pytest.raises(ProfileError, match="cover_min"):
        load_profile(str(p))


# --------------------------------------------------------------------------- #
# the zone
# --------------------------------------------------------------------------- #
def test_the_zone_is_as_wide_as_the_canopy_not_a_fixed_strip(tmp_path):
    b, area = _bundle(tmp_path)
    x, _z = _xz()
    on = _zone(b, area) == L.FLOOR
    d = np.abs(x - 200)
    inner = slice(20, 180)
    assert on[inner][d[inner] < ZONE_M - 3].mean() > 0.98
    assert not on[d > ZONE_M + L.ROUND_M].any()


def test_brown_canopy_is_lush_only_at_the_water_and_bare_ground_is_not(tmp_path):
    """Low NDVI close to the creek is a wall's or a bridge's shadow on the trees."""
    b, area = _bundle(tmp_path, ndvi=-0.1)
    x, _z = _xz()
    on = _zone(b, area) == L.FLOOR
    assert on.any() and np.abs(x - 200)[on].max() <= L.SHADE_M + 2
    b, area = _bundle(tmp_path / "2", tall=0.5, ndvi=0.0)  # gravel, nothing over half a metre
    assert not _zone(b, area).any()


def test_a_missing_crown_does_not_break_the_green_bank_but_gravel_does(tmp_path):
    b, area = _bundle(tmp_path)
    chm = tmp_path / "chm.tif"
    with rasterio.open(chm, "r+") as ds:
        a = ds.read(1)
        a[150:200, 180:220] = 0                              # 50 m of creek without a crown
        ds.write(a, 1)
    x, z = _xz()
    gap = (np.abs(x - 200) < 7) & (z > 210) & (z < 240)
    nd = np.asarray(Image.open(b / "handoff" / "ndvi.png")).copy()
    nd[(z > 190) & (z < 260)] = int(1 + 1.10 * 127)          # 0.10: neither green nor bare
    Image.fromarray(nd).save(b / "handoff" / "ndvi.png")
    assert (_zone(b, area) == L.FLOOR)[gap].all()
    nd[(z > 190) & (z < 260)] = int(1 + 0.95 * 127)
    Image.fromarray(nd).save(b / "handoff" / "ndvi.png")
    assert (_zone(b, area) == L.FLOOR)[gap].mean() < 0.2


def test_a_hillside_gully_gets_ground_only_and_is_narrow(tmp_path):
    b, area = _bundle(tmp_path, grade=0.3)
    codes = _zone(b, area)
    x, _z = _xz()
    inner = (slice(25, 175), slice(None))
    assert (codes[inner] == L.GULLY).any() and not (codes[inner] == L.FLOOR).any()
    assert np.abs(x - 200)[codes == L.GULLY].max() <= L.GULLY_REACH[0] + 4
    assert not L.planted(np.where(codes == L.GULLY, codes, 0)).any()


def test_without_lidar_the_maps_decide_and_dry_scrub_stays_dry(tmp_path):
    b, area = _bundle(tmp_path, canopy=False, ndvi=None, surface="forest_floor")
    x, _z = _xz()
    on = _zone(b, area) == L.FLOOR
    assert on.any() and np.abs(x - 200)[on].max() <= L.BLIND_M + 4
    b, area = _bundle(tmp_path / "2", canopy=False, ndvi=None, surface="scrub")
    assert not _zone(b, area).any()


def test_under_redwood_the_zone_keeps_to_the_water(tmp_path):
    b, area = _bundle(tmp_path, surface="redwood_floor")
    x, _z = _xz()
    on = _zone(b, area, redwood_m=10.0) == L.FLOOR
    assert on.any() and np.abs(x - 200)[on].max() <= 14.0


def test_never_on_the_beach(tmp_path):
    b, area = _bundle(tmp_path, grade=0.03, base=0.0)      # the south end is under the sea
    codes = _zone(b, area)
    h = rasterio.open(b / "heightmap.tif").read(1)
    assert codes.any() and not codes[h <= 1.0 + L.SHORE_UP_M].any()


def test_steep_rock_beside_the_creek_is_a_wall_with_plants(tmp_path):
    b, area = _bundle(tmp_path, wall=True)
    codes = _zone(b, area)
    x, _z = _xz()
    wall = codes == L.WALL_V
    inner = slice(20, 180)
    assert wall[inner][(x[inner] > 216) & (x[inner] < 221)].mean() > 0.9
    assert x[wall].min() > 211                             # the flat side has none
    write_ground_edges(str(b), area, {})
    layers = json.loads((b / "handoff" / "surface_layers.json").read_text())["layers"]
    assert [lyr["surface"] for lyr in layers][-3:] == ["canyon_floor", "canyon_wall", "riverbed"]
    L.write_canyon_plants(str(b), area)
    on_wall = [r for r in _rows(b) if x_is_wall(r, codes)]
    assert any("GraniteRock" in r[0] for r in on_wall) and any("Rubus" in r[0] for r in on_wall)


def x_is_wall(r, codes):
    return codes[int((N * CELL - r[3]) / CELL), int(r[1] / CELL)] == L.WALL_V


# --------------------------------------------------------------------------- #
# the paint
# --------------------------------------------------------------------------- #
def test_the_paint_goes_to_the_waters_edge_and_running_it_again_changes_nothing(tmp_path):
    b, area = _bundle(tmp_path)
    hand = {}
    write_ground_edges(str(b), area, {}, handoff=hand)
    hoff = b / "handoff"
    floor = np.asarray(Image.open(hoff / "surface_canyon_floor.png")) > 127
    bed = np.asarray(Image.open(hoff / "surface_riverbed.png")) > 127
    x, _z = _xz()
    d = np.abs(x - 200)
    inner = slice(20, 180)
    assert not bed[inner][d[inner] > 2.0 + L.PEBBLE_M + 0.1].any()      # was 9 m each side
    assert bed[inner][d[inner] < 2.0].all()
    assert floor[inner][(d[inner] > 3) & (d[inner] < ZONE_M - 3)].mean() > 0.98
    assert hand["lush_canyons"]["floor_ha"] > 1 and "canyon_floor" in hand["surface_layers"]
    before = {p.name: p.read_bytes() for p in hoff.iterdir()}
    write_ground_edges(str(b), area, {})
    assert before == {p.name: p.read_bytes() for p in hoff.iterdir()}


def test_switching_it_off_takes_an_earlier_builds_layers_and_plants_out(tmp_path):
    b, area = _bundle(tmp_path)
    write_ground_edges(str(b), area, {})
    assert L.write_canyon_plants(str(b), area)["pieces"] and (b / "objects" / "canyon.csv").exists()
    write_ground_edges(str(b), area, {"lush_canyons": False})
    assert not (b / "handoff" / "surface_canyon_floor.png").exists()
    assert not (b / "handoff" / L.MASK_PNG).exists()
    assert "canyon_floor" not in (b / "handoff" / "surface_layers.json").read_text()
    assert L.write_canyon_plants(str(b), area) == {} and not (b / "objects" / "canyon.csv").exists()


def test_paint_only(tmp_path):
    b, area = _bundle(tmp_path)
    write_ground_edges(str(b), area, {"lush_canyons": {"plants": False}})
    assert (b / "handoff" / "surface_canyon_floor.png").exists()
    assert L.write_canyon_plants(str(b), area) == {}


# --------------------------------------------------------------------------- #
# the plants
# --------------------------------------------------------------------------- #
TRAIL = (("path", [(212.0, 5.0), (212.0, 395.0)]),)
TREE_KEYS = {k for _h, t in CP.CANOPY for k, *_o in t} | {r[0] for r in CP.REDWOODS}


def _planted(tmp_path, **kw):
    b, area = _bundle(tmp_path, **kw)
    write_ground_edges(str(b), area, {})
    codes, red = L.read_zone(str(b))
    canopy = json.loads((b / "handoff" / "forest_inputs.json").read_text())["canopy"]
    rows, rep = CP.place(str(b), area, codes, canopy=canopy, redwood=red)
    return b, area, codes, rows, rep


def test_a_closed_wood_in_layers_at_natural_spacing(tmp_path):
    from scipy.spatial import cKDTree
    _b, _a, codes, rows, rep = _planted(tmp_path)
    ha = (codes == L.FLOOR).sum() * 4 / 1e4
    trees = [r for r in rows if r["kind"] == "canopy"]
    assert 200 < len(trees) / ha < 700
    assert {"canopy", "thicket", "shrub", "wood", "stone"} <= set(rep["by_kind"])
    xy = np.array([(r["x"], r["z"]) for r in trees])
    assert cKDTree(xy).query(xy, k=2)[0][:, 1].min() > 2.0
    # as tall as the lidar says (the test wood is 14 m)
    tall = [CP.MODELS[r["model"]][1] * r["scale"] for r in trees]
    assert 8 < np.median(tall) < 16
    # pale and leaning at the water, none of it in the water
    assert min(abs(r["x"] - 200) for r in trees if 8 < r["z"] < 385) >= 2.0 + CP.WATER_CLEAR_M - 0.1
    assert rep["models"]["pale_3sw"] > 0 and rep["models"]["willow_2s"] > 0


def test_a_trail_stays_free_of_trunks_and_logs(tmp_path):
    _b, _a, _c, rows, _rep = _planted(tmp_path, roads=TRAIL)
    from biome_brain.roadlayer import tag_for_highway
    half = tag_for_highway("path")["width"] / 2
    rows = [r for r in rows if 12 < r["z"] < 388]                   # past its ends there is no trail
    for r in rows:
        gap = abs(r["x"] - 212.0) - half
        assert gap > 0.15, r
        if r["kind"] == "canopy":
            assert gap > CP.ROAD_CLEAR_M - 0.01
        if r["model"].startswith("log") and abs(r["dy"]) > 0:      # the whole log
            e = CP.MODELS[r["model"]][2] * r["scale"] * abs(np.sin(np.radians(r["yaw"])))
            assert gap > e * 0.9, r
    near = [r for r in rows if r["kind"] == "canopy" and abs(r["x"] - 212) < 6]
    assert len(near) > 10                                           # and the crowns hang over it


def test_ivy_grows_beside_a_foot_trail_only_and_closes_round_the_trunk(tmp_path):
    """A sleeve is two pieces that turn their corners away from the trunk."""
    trail = [(188.0, 0.0), (188.0, 400.0)]
    got = {}
    for hw in ("path", "track"):
        (tmp_path / hw).mkdir()
        b, area = _bundle(tmp_path / hw, roads=[(hw, trail)])
        got[hw] = CP.place(str(b), area, _zone(b, area), canopy=str(tmp_path / hw / "chm.tif"))[0]
    assert not [r for r in got["track"] if r["kind"] == "ivy"]
    ivy = [r for r in got["path"] if r["kind"] == "ivy"]
    sleeves = [r for r in ivy if r["model"] == "ivy_sleeve"]
    assert sleeves and len(sleeves) % 2 == 0
    trunks = [r for r in got["path"] if r["model"] in CP.SLEEVED]
    n = len(sleeves) // 2
    for p, q in zip(sleeves[:n], sleeves[n:]):
        x, z = (p["x"] + q["x"]) / 2, (p["z"] + q["z"]) / 2
        t = min(trunks, key=lambda r: np.hypot(r["x"] - x, r["z"] - z))
        assert np.hypot(t["x"] - x, t["z"] - z) < 0.01 and abs(x - 188) < CP.IVY_TRUNK_M + 2
        assert abs((p["yaw"] - q["yaw"]) % 360 - 180) < 0.01
        # the trunk stands on the model's -X, +Z side, the block's corner the piece wraps
        a = np.radians(p["yaw"])
        dx, dz = x - p["x"], z - p["z"]
        r_ = 0.9 * CP.SLEEVED[t["model"]] * t["scale"]
        assert abs(dx * np.cos(a) - dz * np.sin(a) + r_) < 0.01
        assert abs(dx * np.sin(a) + dz * np.cos(a) - r_) < 0.01


def test_trunks_stay_off_a_lane_as_wide_as_the_game_draws_it(tmp_path):
    from biome_brain.roadlayer import surface_half
    lane = (("residential", TRAIL[0][1]),)
    _b, _a, _c, rows, _rep = _planted(tmp_path, roads=lane)
    trees = [r for r in rows if r["kind"] == "canopy" and 12 < r["z"] < 388]
    assert trees and min(abs(r["x"] - 212.0) for r in trees) > surface_half("residential")


def test_tall_crowns_are_redwoods_only_where_the_map_has_them(tmp_path):
    _b, _a, _c, rows, _rep = _planted(tmp_path, tall=30.0, surface="redwood_floor")
    assert any(r["model"].startswith("redwood") for r in rows)
    _b, _a, _c, rows, _rep = _planted(tmp_path / "2", tall=30.0, surface="forest_floor")
    assert not any(r["model"].startswith("redwood") for r in rows)
    assert any(r["model"] == "maple_3s" for r in rows)


def test_the_rest_of_the_bundle_keeps_out_of_the_zone(tmp_path):
    b, area = _bundle(tmp_path)
    write_ground_edges(str(b), area, {})
    from biome_brain.objects import write_object_csv
    write_object_csv([{"prefab": "PLACEHOLDER_BUSH_A", "x": x, "y": 0, "z": 200.0, "yaw": 0, "scale": 1}
                      for x in (195.0, 320.0)], str(b / "objects" / "scrub.csv"))
    rep = L.write_canyon_plants(str(b), area)
    left = (b / "objects" / "scrub.csv").read_text().splitlines()
    assert rep["bushes_removed"] == 1 and len(left) == 1 and " 320.000" in left[0]
    codes, _red = L.read_zone(str(b))
    zone = L.zone_shape(codes, CELL)
    assert abs(zone.area - L.planted(codes).sum() * 4) < 1
    from shapely.geometry import Point
    assert zone.contains(Point(195, 200)) and not zone.contains(Point(320, 200))


def test_the_forest_outlines_are_cut_at_the_zone(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain import enfusion as E
    b, area = _bundle(tmp_path)
    gpd.GeoDataFrame({"forest_type": ["deciduous"], "density_class": [3], "biome": ["montane_hardwood"],
                      "kind": ["forest"]}, geometry=[box(LEFT + 100, BOTTOM + 20, LEFT + 300, BOTTOM + 380)],
                     crs=area.crs).to_file(b / "handoff" / "biome_forests.geojson", driver="GeoJSON")
    write_ground_edges(str(b), area, {})
    E.write_bundle_vegetation_outlines(str(b), crs=area.crs, bounds=list(area.bounds))
    codes, _red = L.read_zone(str(b))
    zone = L.zone_shape(codes, CELL)
    polys = [p for t, _s, p in E.read_outline_file(str(b / "handoff" / "vegetation_outlines.txt"))
             if t != "scrub"]
    assert polys and sum(p.intersection(zone).area for p in polys) < 0.01 * zone.area
    first = (b / "objects" / "canyon.csv").read_bytes()
    assert json.loads((b / "handoff" / "tree_budget.json").read_text())["canyons"]["pieces"] > 100
    E.write_bundle_vegetation_outlines(str(b), crs=area.crs, bounds=list(area.bounds))   # `trees`, `enfusion`
    assert (b / "objects" / "canyon.csv").read_bytes() == first


def test_plants_hold_to_the_world_not_to_the_window():
    ix, iz = np.meshgrid(np.arange(300000, 300080), np.arange(2000000, 2000080))
    ix, iz = ix.ravel(), iz.ravel()
    x, z = (ix + CP.hash01(ix, iz, 1)) * 2.0, (iz + CP.hash01(ix, iz, 2)) * 2.0
    big = CP.spread(x, z, CP.hash01(ix, iz, 4), 5.0)
    part = ix >= 300030
    small = CP.spread(x[part], z[part], CP.hash01(ix[part], iz[part], 4), 5.0)
    far = ix[part] >= 300050
    assert (big[part][far] == small[far]).mean() > 0.99
    assert 0 < CP.hash01(ix, iz).mean() - 0.48 < 0.04


# --------------------------------------------------------------------------- #
# the files the plugin reads
# --------------------------------------------------------------------------- #
def test_rows_are_grouped_in_blocks_a_tile_can_skip():
    rows = [{"prefab": "{A}a.et", "x": x, "y": 1.0, "z": 10.0, "yaw": 5, "scale": 1.0, "dy": d}
            for x, d in ((700.0, 0.0), (10.0, -0.25), (20.0, 0.0))]
    lines = CP.csv_text(rows).splitlines()
    assert lines[0] == "#block 0 0 256 256" and lines[3] == "#block 512 0 768 256"
    assert lines[1].split('"')[2].split() == ["10.00", "1.00", "10.00", "5", "0", "0", "1", "-0.25"]
    assert len(lines[2].split('"')[2].split()) == 7
    src = open(PLUGIN, encoding="utf-8").read()
    assert 'line.StartsWith("#block ")' in src and '"canyon"' in src
    assert 'kind == "handplaced" || kind == "canyon"' in src
    assert "return HandOffset(name) > 0;" in src        # a log over a creek keeps its height


def test_every_model_is_the_games_own_and_every_table_names_one():
    seen = set()
    for _h, table in CP.CANOPY:
        seen |= {r[0] for r in table}
    for table in (CP.REDWOODS, CP.THICKET, CP.SHRUBS, CP.LOGS, CP.OTHER_WOOD, CP.STONES, CP.RIBS, CP.LEDGES):
        seen |= {r[0] for r in table}
    assert seen | {"ivy_sleeve"} == set(CP.MODELS)
    assert set(CP.SLEEVED) <= set(CP.MODELS)
    stock = json.load(open(os.path.join(HERE, "stock_resources.json"), encoding="utf-8"))
    for name in CP.PREFABS.values():
        m = re.fullmatch(r"\{([0-9A-F]{16})\}(Prefabs/\S+\.et)", name)
        assert m and stock.get(m.group(2)) == m.group(1), name
    assert len(set(CP.PREFABS.values())) == len(CP.PREFABS)


def test_the_canyon_ground_is_dark_fern_and_the_wall_grey_rock():
    d = os.path.join(ROOT, "enfusion", "addon")

    def read(p):
        return open(os.path.join(d, p), encoding="utf-8").read()
    floor, wall = read("Terrains/BiomeBrain/BB_CanyonFloor_01.emat"), read("Terrains/BiomeBrain/BB_CanyonWall_01.emat")
    assert " SatMapBlend 0\n" in floor and "BB_c_set_CanyonFloor_01.conf" in floor
    assert "soil_forest" in floor and "stone.gamemat" in wall and "BB_c_set_CanyonWall_01.conf" in wall
    assert read("Configs/Clutter/BiomeBrain/BB_c_set_CanyonFloor_01.conf").count("canyon_fern_01") == 3
    # taller ferns, not more of them than the game's own
    for n in ("01", "02"):
        c = read(f"Configs/Clutter/BiomeBrain/BB_c_tall_fern_{n}.conf")
        assert " Density 1\n" in c and " Overlap 0.9\n" in c
    ps1 = open(os.path.join(ROOT, "enfusion", "tools", "Write-SurfaceLayers.ps1"), encoding="utf-8").read()
    assert '"redwood_floor", "canyon_floor" }' in ps1 and '"rock", "canyon_wall" }' in ps1
