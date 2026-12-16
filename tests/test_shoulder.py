"""shoulder.py: pale gravel beside the main roads, as wide as the photo shows it."""
import json

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
from PIL import Image                                       # noqa: E402
from rasterio.transform import from_origin                  # noqa: E402
from shapely.geometry import LineString                     # noqa: E402

from biome_brain import enfusion as E                       # noqa: E402
from biome_brain import groundedges as GE                   # noqa: E402
from biome_brain import roadlayer, shoulder as S            # noqa: E402
from biome_brain.area import TerrainArea                    # noqa: E402

W, H, CELL = 600, 200, 2.0                 # metres east-west, north-south
LEFT, TOP = 600000.0, 4020000.0
ROAD = 100                                 # the mapped road: metres south of the top edge
ASPHALT, GRAVEL = (152, 153, 141), (189, 182, 164)
PASTURE, WOOD = (112, 130, 92), (40, 52, 38)


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910), cell_m=CELL,
                       transform=from_origin(LEFT, TOP, CELL, CELL), rows=H // 2, cols=W // 2)


def _photo(shift=4):
    """1 m pixels. The asphalt, 8 m wide, lies `shift` m south of the mapped
    line. West to east: 2 m of gravel on its north side (x 40-140); pasture to
    the asphalt (140-240); a pullout 10 m wide on its south side (240-300);
    trees over the road, a pale clearing 12 m off it (340-440); gravel again
    on the north side (460-560)."""
    p = np.full((H, W, 3), PASTURE, "uint8")
    mid = ROAD + shift
    p[mid - 4:mid + 4] = ASPHALT
    p[mid - 6:mid - 4, 40:140] = GRAVEL
    p[mid + 4:mid + 14, 240:300] = GRAVEL
    p[:, 340:440] = WOOD
    p[mid + 16:mid + 26, 360:420] = GRAVEL
    p[mid - 6:mid - 4, 460:560] = GRAVEL
    return np.clip(p + np.random.default_rng(1).normal(0, 3, p.shape), 0, 255).astype("uint8")


LINE = LineString([(LEFT + 10, TOP - ROAD), (LEFT + 590, TOP - ROAD)])


def _px(x, y):
    return TOP - y - 0.5, x - LEFT - 0.5


@pytest.mark.parametrize("shift", [-5, 0, 2, 4, 5])
def test_the_width_comes_from_the_photo_though_the_road_lies_beside_the_line(shift):
    w = S.measure(_photo(shift), _px, LINE)
    x = 10 + np.arange(len(w)) * S.STEP_M
    north, south = w[:, 0], w[:, 1]                      # the line runs east: left is north
    at = lambda a, b: (x >= a) & (x <= b)                # noqa: E731
    assert (abs(north[at(48, 132)] - 2.0) <= 0.75).all()
    assert (north[at(152, 450)] == 0).all()
    assert (abs(south[at(248, 292)] - 10.0) <= 1.0).all()
    assert (south[at(40, 230)] == 0).all() and (south[at(312, 590)] == 0).all()
    assert (north[at(468, 552)] > 1.0).all()


def test_no_gravel_without_the_asphalt_in_sight():
    """Under trees the road cannot be seen: a clearing in the wood is no proof."""
    w = S.measure(_photo(), _px, LINE)
    x = 10 + np.arange(len(w)) * S.STEP_M
    assert (w[(x >= 345) & (x <= 435)] == 0).all()
    dark = np.full((H, W, 3), WOOD, "uint8")
    dark[ROAD + 16:ROAD + 26] = GRAVEL
    assert (S.measure(dark, _px, LINE) == 0).all()


def test_green_or_darker_ground_is_no_gravel():
    a = np.array(ASPHALT, float)
    assert S.pale(np.array(GRAVEL, float), a)
    assert S.pale(np.array((170, 152, 125), float), a)           # ochre, no lighter
    assert not S.pale(np.array(PASTURE, float), a)
    assert not S.pale(np.array((165, 180, 140), float), a)       # light green spring grass
    assert not S.pale(np.array((120, 110, 100), float), a)       # dark soil


def _bundle(tmp_path, *, bluff=False, highway="primary", photo=True, bridge="F"):
    """A bundle with the road and the photo. bluff: the ground falls 45
    degrees from 8 m south of the road's line."""
    area = _area()
    b = tmp_path / "b"
    (b / "handoff").mkdir(parents=True)
    (b / "objects").mkdir()
    dem = np.full(area.shape, 50.0, "float32")
    if bluff:
        south = np.arange(area.rows) * CELL - (ROAD + 8)
        dem -= np.clip(south, 0, 40)[:, None].astype("float32")
    with rasterio.open(b / "heightmap.tif", "w", driver="GTiff", height=area.rows, width=area.cols,
                       count=1, dtype="float32", crs=area.crs, transform=area.transform) as ds:
        ds.write(dem, 1)
    (b / "manifest.json").write_text(json.dumps({
        "crs": "EPSG:26910", "sea_level_m": 0.0,
        "grid": {"rows": area.rows, "cols": area.cols, "cell_m": CELL, "bounds": list(area.bounds)}}))
    roads = gpd.GeoDataFrame({"highway": [highway], "bridge": [bridge]}, geometry=[LINE], crs=area.crs)
    roadlayer.write_roads_layer(roads, area, dem, str(b / "roads.layer"),
                                ref_csv_path=str(b / "objects" / "roads_reference.csv"))
    bed = np.zeros(area.shape, bool)
    bed[ROAD // 2 - 2:ROAD // 2 + 2, 5:295] = True
    masks = {"grass": np.ones(area.shape, bool), "road_bed": bed}
    for n, m in masks.items():
        Image.fromarray(np.where(m, 255, 0).astype("uint8"), mode="L").save(b / "handoff" / f"surface_{n}.png")
    (b / "handoff" / "surface_layers.json").write_text(json.dumps(E.build_surface_layers(masks)))
    if photo:
        Image.fromarray(_photo()).save(b / "satellite_map.png")
    return str(b), area


def _edges(bundle, area, **output):
    return GE.write_ground_edges(bundle, area, {"shoulder": True, **output})


def _mask(bundle, area, name):
    m = GE._png(f"{bundle}/handoff/surface_{name}.png", area.shape)
    return None if m is None else m >= 128


def test_the_layer_is_painted_beside_our_road_over_its_bed(tmp_path):
    bundle, area = _bundle(tmp_path)
    rep = _edges(bundle, area)
    m = _mask(bundle, area, S.SHOULDER)
    r = ROAD // 2                                # cells r-2 .. r+1 are the road bed
    # 5 m of road + 10 m of pullout south of the mapped line, 5 + 2 m north
    assert m[r:r + 7, 125:145].all() and not m[r + 9:, :].any()
    assert m[r - 3, 25:65].all() and not m[:r - 5].any()
    # the bed beside it is gravel too, the bed through the pasture and wood is not
    assert m[r - 2:r + 2, 25:65].all() and not m[r - 2:r + 2, 85:105].any()
    assert not m[:, 170:215].any()
    doc = json.load(open(f"{bundle}/handoff/surface_layers.json"))
    assert [x["surface"] for x in doc["layers"]] == ["grass", "road_bed", "shoulder"]
    assert rep["shoulder"]["road_side_m"] in range(220, 290)
    assert rep["shoulder"]["pullout_m"] in range(50, 70)
    # a second run paints the same, and turned off it is gone
    _edges(bundle, area)
    assert (_mask(bundle, area, S.SHOULDER) == m).all()
    GE.write_ground_edges(bundle, area, {"shoulder": False})
    assert _mask(bundle, area, S.SHOULDER) is None


def test_the_gravel_ends_where_the_ground_falls_away(tmp_path):
    bundle, area = _bundle(tmp_path, bluff=True)
    _edges(bundle, area)
    m = _mask(bundle, area, S.SHOULDER)
    assert m is not None and not m[ROAD // 2 + 6:].any()
    with rasterio.open(f"{bundle}/heightmap.tif") as ds:         # and none lies on the foot of a bank
        slope = np.hypot(*np.gradient(ds.read(1), CELL))
    assert not (m & ~_mask(bundle, area, "road_bed") & (slope > S.MAX_SLOPE)).any()


def test_the_verge_starts_beyond_the_gravel(tmp_path):
    bundle, area = _bundle(tmp_path)
    _edges(bundle, area, verge=True)
    v, m = _mask(bundle, area, "verge"), _mask(bundle, area, S.SHOULDER)
    r = ROAD // 2
    assert not (v & m).any()
    edge = r + int(np.flatnonzero(~m[r:, 135])[0])       # first cell past the pullout
    assert v[edge:edge + 2, 135].all() and not v[edge + 3:, 135].any()


@pytest.mark.parametrize("kw", [{"highway": "residential"}, {"photo": False}, {"bridge": "T"}])
def test_only_main_roads_on_the_ground_that_a_photo_shows(tmp_path, kw):
    bundle, area = _bundle(tmp_path, **kw)
    _edges(bundle, area)
    assert _mask(bundle, area, S.SHOULDER) is None


def test_bushes_trees_and_forest_keep_off(tmp_path):
    from biome_brain import bundle_trees
    bundle, area = _bundle(tmp_path)
    row = '"{0}" {1} 50.0 {2} 0 0 0 1\n'
    path = f"{bundle}/objects/scrub.csv"
    # local metres, z from the south edge: the pullout is at z 85-95
    open(path, "w").write(row.format("PLACEHOLDER_BUSH_A", 270, 90) + row.format("PLACEHOLDER_BUSH_A", 270, 60))
    _edges(bundle, area)
    left = open(path).read().splitlines()
    assert len(left) == 1 and " 60" in left[0]
    import shapely
    assert bundle_trees._road_mask(bundle, area)[55, 135]
    poly = S.polygons(bundle, area)
    assert poly.contains(shapely.Point(270, 90)) and not poly.contains(shapely.Point(270, 60))


def test_the_material_ships_and_grows_nothing():
    import os
    root = os.path.join(os.path.dirname(__file__), "..", "enfusion")
    emat = open(os.path.join(root, "addon/Terrains/BiomeBrain/BB_Shoulder_01.emat")).read()
    assert "PlantMat" not in emat and "ClutterConfig" not in emat
    meta = open(os.path.join(root, "addon/Terrains/BiomeBrain/BB_Shoulder_01.emat.meta")).read()
    name = meta.split('"')[1]
    writer = open(os.path.join(root, "tools/Write-SurfaceLayers.ps1"), encoding="utf-8").read()
    assert f"shoulder     = '{name}'" in writer
    keep = next(ln for ln in writer.splitlines() if "KeepFirst =" in ln)
    assert '"shoulder"' in keep


def test_wrong_settings_stop_the_profile_load():
    GE.validate_edges({"shoulder": {"max_m": 12}})
    for bad in ({"shoulder": {"width": 2}}, {"shoulder": {"max_m": -1}}, {"shoulder": 3}):
        with pytest.raises(ValueError, match="output.shoulder"):
            GE.validate_edges(bad)
