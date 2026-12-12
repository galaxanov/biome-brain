"""roadfence.py: fences beside main roads where the imagery shows a line
parallel to the road on grassland. Offline: synthetic NDVI, no NAIP."""

import json
import math
import os
import shutil

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString, Point                    # noqa: E402

from biome_brain import objects, roadfence                        # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 800
CELL = 2.0                     # the build grid of a big map; NDVI is read at 1 m


def _area(size=SIZE, cell=CELL):
    n = int(size / cell)
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(cell, 0, E0, 0, -cell, N0 + size),
                       cell_m=cell, rows=n, cols=n, nodata=-999999.0)


class _Biome:
    def __init__(self, code, kind):
        self.code, self.kind, self.key = code, kind, f"b{code}"


class _Prof:
    name = "t"
    biomes = [_Biome(1, "grass"), _Biome(2, "forest")]

    def __init__(self, on=True, imagery=True, **rs):
        self.sources = {"imagery": {"enabled": imagery}}
        self.output = {"objects": {"enabled": False,
                                   "roadside_fences": dict(rs, enabled=on)}}


def _noise(x, y):
    """Small, fixed texture (no randomness: the tests must not flicker)."""
    return 0.02 * np.sin(x * 0.37) * np.cos(y * 0.23) + 0.015 * np.sin((x + y) * 0.11)


def _reader(dist_fn, fence=14.0, side=1.0, pave=6.0, step=0.15):
    """reader(tile_area) giving NDVI from the signed distance to the road
    (dist_fn(x, y), + left): pavement inside `pave`, a fence `fence` m out on
    `side` (greener beyond it: grazed inside, not outside), none = no fence."""
    def read(ta):
        rows, cols = ta.shape
        c, r = np.meshgrid(np.arange(cols) + 0.5, np.arange(rows) + 0.5)
        x, y = ta.transform * (c, r)
        d = dist_fn(x, y)
        v = 0.30 + _noise(x, y)
        v = np.where(np.abs(d) < pave, 0.05, v)
        if fence is not None:
            v = v + step * ((d * side) > fence)
        return v.astype("float32")
    return read


def _straight():
    road = LineString([(E0 - 10, N0 + 400), (E0 + SIZE + 10, N0 + 400)])

    def dist(x, y):                       # + north = left of an eastbound road
        return y - (N0 + 400)
    return road, dist


def _curved(R=300.0):
    cx, cy = E0 + 400, N0 + 400 - R
    t = np.linspace(math.radians(150), math.radians(30), 200)
    road = LineString(np.column_stack([cx + R * np.cos(t), cy + R * np.sin(t)]))

    def dist(x, y):                       # clockwise arc: + outside = left
        return np.hypot(x - cx, y - cy) - R
    return road, dist


def _lines(road, reader, *, hw="primary", mapped=None, grass_all=True, cfg=None):
    area = _area()
    grass = np.ones(area.shape, bool) if grass_all else np.zeros(area.shape, bool)
    c = dict(roadfence.DEFAULTS, **(cfg or {}))
    tiles = roadfence.NdviTiles(area, reader)
    rows, rep = roadfence.roadside_fence_lines([(road, hw)], area, c, grass=grass,
                                               ndvi=tiles, mapped=mapped)
    return rows, rep


def _sides(rows, road):
    """{side: (length, median distance from the road)}."""
    out = {}
    for g, p in rows:
        d = [road.distance(Point(q)) for q in g.coords]
        L, D = out.get(p["side"], (0.0, []))
        out[p["side"]] = (L + g.length, D + d)
    return {s: (L, float(np.median(D))) for s, (L, D) in out.items()}


def test_a_fence_beside_a_straight_road_is_found_on_its_side_at_its_distance():
    road, dist = _straight()
    rows, rep = _lines(road, _reader(dist, fence=14.0, side=1.0))
    got = _sides(rows, road)
    assert set(got) == {"left"}
    length, off = got["left"]
    assert length > 0.9 * SIZE and abs(off - 14.0) < 1.0
    assert rep["per_road"][0]["left"]["offset_median_m"] == pytest.approx(14.0, abs=1.0)
    assert rep["per_road"][0]["right"]["fenced_m"] == 0


def test_a_fence_beside_a_curved_road_is_found_on_its_side_at_its_distance():
    road, dist = _curved()
    rows, _rep = _lines(road, _reader(dist, fence=18.0, side=-1.0))
    got = _sides(rows, road)
    assert set(got) == {"right"}                       # inside the curve
    length, off = got["right"]
    assert length > 0.8 * road.length and abs(off - 18.0) < 1.0


def test_the_pavement_edge_alone_or_no_grassland_gives_no_fence():
    road, dist = _straight()
    rows, rep = _lines(road, _reader(dist, fence=None))
    assert rows == [] and rep["grass_m"] > 1000
    rows, rep = _lines(road, _reader(dist, fence=14.0), grass_all=False)
    assert rows == [] and rep["grass_m"] == 0
    # a minor road is not a main road
    rows, rep = _lines(road, _reader(dist, fence=14.0), hw="track")
    assert rows == [] and rep["roads"] == 0


def test_a_mapped_fence_along_the_road_is_not_doubled():
    road, dist = _straight()
    mapped = [LineString([(E0 + 100, N0 + 414.5), (E0 + 500, N0 + 414.5)])]
    rows, _rep = _lines(road, _reader(dist, fence=14.0), mapped=mapped)
    assert rows
    for g, _p in rows:
        for x, _y in g.coords:
            assert not (E0 + 100 < x < E0 + 500)
    # a mapped fence across the road takes nothing away
    across = [LineString([(E0 + 300, N0 + 350), (E0 + 300, N0 + 450)])]
    rows2, _rep = _lines(road, _reader(dist, fence=14.0), mapped=across)
    assert sum(g.length for g, _p in rows2) > 0.9 * SIZE


def test_the_settings_switch():
    assert roadfence.settings(_Prof(on=False)) is None
    cfg = roadfence.settings(_Prof(min_share=0.5))
    assert cfg["min_share"] == 0.5 and cfg["roads"][0] == "motorway"
    assert not roadfence.objects_on(_Prof())           # enabled: false = settings only
    p = _Prof()
    p.output = {"objects": True}
    assert roadfence.objects_on(p) and roadfence.settings(p) is None


# --------------------------------------------------------------------------- #
# the build step and a re-pick
# --------------------------------------------------------------------------- #
def _bundle(tmp_path, *, prof, reader):
    area = _area()
    b = tmp_path / "bundle"
    odir = b / "objects"
    odir.mkdir(parents=True)
    left, bottom, right, top = area.bounds
    json.dump({"crs": CRS, "grid": {"bounds": [left, bottom, right, top], "cell_m": CELL,
                                    "rows": area.rows, "cols": area.cols}},
              open(b / "manifest.json", "w"))
    dem = np.full(area.shape, 30.0, "float32")
    with open(b / "heightmap.asc", "w") as f:
        f.write(f"ncols {area.cols}\nnrows {area.rows}\nxllcorner {left}\nyllcorner {bottom}\n"
                f"cellsize {CELL}\nNODATA_value -9999\n")
        np.savetxt(f, dem, fmt="%.3f")
    road, _dist = _straight()
    side_road = LineString([(E0 + 400, N0 + 400), (E0 + 400, N0 + SIZE + 10)])
    rg = gpd.GeoDataFrame({"highway": ["primary", "tertiary_link"]},
                          geometry=[road, side_road], crs=CRS)
    src = {"buildings": gpd.GeoDataFrame({"building": []}, geometry=[], crs=CRS),
           "fence": gpd.GeoDataFrame({"kind": ["fence"]},
                                     geometry=[LineString([(E0 + 50, N0 + 100),
                                                           (E0 + 250, N0 + 100)])], crs=CRS),
           "wall": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "powerline": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "powertower": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "site": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS)}
    unknown = objects.write_object_sources(src, area, str(odir))
    objects.write_road_lines(rg, area, str(odir))
    biome = np.ones(area.shape, "uint8")
    rep = roadfence.export_roadside_fences(str(b), area, prof, biome_id=biome, dem=dem,
                                           reader=reader)
    orep = objects.place_bundle_objects(str(b), area, unknown=unknown)
    return b, area, rep, orep, road, side_road


def test_the_build_and_a_repick_lay_the_same_roadside_fences(tmp_path):
    road, dist = _straight()
    b, area, rep, orep, road, side_road = _bundle(
        tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0))
    assert (b / "objects" / roadfence.FILE).exists() and rep["lines"] >= 1
    rf = orep["roadside_fences"]
    assert rf["pieces"] > 60 and orep["counts"]["fence"] > rf["pieces"]
    built = (b / "objects" / "fences.csv").read_bytes()
    # the road-side pieces are the lighter post fence, beside the road, and
    # opened where the side road crosses them
    roads = objects._Roads(objects.bundle_roads(str(b), area))
    names = {p for p, _l in objects._entry_pieces(objects.default_mapping()["roadside_fence"])}
    n_road_side = 0
    for line in built.decode().splitlines():
        q = line.index('"', 1)
        prefab = line[1:q]
        if prefab not in names:
            continue
        n_road_side += 1
        v = [float(t) for t in line[q + 1:].split()]
        ln = dict((p, l) for p, l in objects._entry_pieces(
            objects.default_mapping()["roadside_fence"]))[prefab]
        e, n = objects._piece_middle((v[0] + E0, v[2] + N0, v[3] - 270.0, ln))
        assert not roads.on_surface(e, n)
        assert abs(road.distance(Point(e, n)) - 14.0) < 1.5
        assert abs(e - (E0 + 400)) > 3.5                   # the side road crossing is open
    assert n_road_side == rf["pieces"]
    copy = tmp_path / "copy"
    shutil.copytree(b, copy)
    again = objects.refresh_bundle_objects(str(copy))
    assert again["roadside_fences"]["pieces"] == rf["pieces"]
    assert (copy / "objects" / "fences.csv").read_bytes() == built


def test_no_imagery_or_option_off_gives_no_roadside_fence(tmp_path, capsys):
    road, dist = _straight()
    b, _a, rep, orep, *_ = _bundle(tmp_path / "a", prof=_Prof(imagery=False),
                                   reader=None)
    assert rep["lines"] == 0 and "imagery" in capsys.readouterr().out
    assert not (b / "objects" / roadfence.FILE).exists() and "roadside_fences" not in orep
    b, _a, rep, orep, *_ = _bundle(tmp_path / "b", prof=_Prof(), reader=lambda ta: None)
    assert rep["lines"] == 0 and rep["note"] == "no imagery could be read"
    assert not (b / "objects" / roadfence.FILE).exists()
    b, _a, rep, orep, *_ = _bundle(tmp_path / "c", prof=_Prof(on=False),
                                   reader=_reader(dist, fence=14.0))
    assert rep is None and not (b / "objects" / roadfence.FILE).exists()
    mapped_only = orep["counts"]["fence"]
    assert mapped_only > 0 and "roadside_fences" not in orep


def test_the_roadside_cap_does_not_take_from_the_mapped_fences(tmp_path):
    road, dist = _straight()
    b, area, _rep, orep, *_ = _bundle(tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0))
    full = orep["roadside_fences"]["pieces"]
    mapped = orep["counts"]["fence"] - full
    m = json.load(open(b / "objects" / objects.MAPPING_FILE))
    m["roadside_fence"]["max"] = 10
    json.dump(m, open(b / "objects" / objects.MAPPING_FILE, "w"), indent=2)
    again = objects.refresh_bundle_objects(str(b))
    rf = again["roadside_fences"]
    assert rf["pieces"] <= 10 and rf["left_out_cap"] == full - rf["pieces"]
    assert again["counts"]["fence"] - rf["pieces"] == mapped
