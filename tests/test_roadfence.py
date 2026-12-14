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
# one line per run, imagery holes, junctions, corners, stubs, canopy
# --------------------------------------------------------------------------- #
def _dists(rows, road):
    return np.array([road.distance(Point(q)) for g, _p in rows for q in g.coords])


def test_a_far_line_is_never_taken_and_the_distance_is_held_across_a_gap():
    road, dist = _straight()

    def read(ta):
        rows, cols = ta.shape
        c, r = np.meshgrid(np.arange(cols) + 0.5, np.arange(rows) + 0.5)
        x, y = ta.transform * (c, r)
        d = dist(x, y)
        v = 0.30 + _noise(x, y)
        v = np.where(np.abs(d) < 6.0, 0.05, v)
        gap = (x > E0 + 340) & (x < E0 + 460)               # the fence drops out here
        v = v + 0.15 * ((d > 12.0) & ~gap)                    # the fence, 12 m out
        v = v + 0.15 * ((d > 17.0) & gap)                     # a field edge in the gap only
        v = v + 0.15 * (d > 30.0)                             # a track far out, all along
        return v.astype("float32")
    rows, rep = _lines(road, read)
    d = _dists(rows, road)
    assert len(d) and sum(g.length for g, _p in rows) > 0.9 * SIZE
    # one line: held near 12 m through the gap, never the 17 m edge or the 30 m track
    assert d.min() > 10.5 and d.max() < 14.0
    assert rep["per_road"][0]["left"]["offset_max_m"] < 15.0


def test_a_line_beyond_the_reach_for_the_road_width_is_not_a_fence():
    road, dist = _straight()
    rows, _rep = _lines(road, _reader(dist, fence=24.0))      # 24 m beside an 8 m road
    assert rows == []
    # ... but 24 m beside a 14 m motorway is (35 m reach)
    rows, _rep = _lines(road, _reader(dist, fence=24.0, pave=8.0), hw="motorway")
    assert rows and abs(np.median(_dists(rows, road)) - 24.0) < 1.0


def test_no_fence_where_the_imagery_could_not_be_read():
    road, dist = _straight()
    good = _reader(dist, fence=14.0)
    calls = []

    def read(ta):                                   # the west tile fails
        x0 = ta.transform.c
        calls.append(x0)
        return None if x0 < E0 + 1 else good(ta)
    area = _area()
    tiles = roadfence.NdviTiles(area, read)
    rows, rep = roadfence.roadside_fence_lines([(road, "primary")], area,
                                               dict(roadfence.DEFAULTS),
                                               grass=np.ones(area.shape, bool), ndvi=tiles)
    assert rows and tiles.tiles_failed == 1 and tiles.tiles_read == 1
    assert len(calls) == 2                          # the failed tile is not asked again
    xs = np.array([q[0] for g, _p in rows for q in g.coords])
    assert xs.min() >= E0 + 512 - 1                 # nothing on the unread 512 m
    assert rep["no_imagery_m"] > 900


def test_a_partial_tile_counts_and_its_hole_is_not_fenced():
    road, dist = _straight()
    good = _reader(dist, fence=14.0)

    def read(ta):
        arr = good(ta)
        x0 = ta.transform.c
        if x0 > E0 + 1:
            return arr, 0
        arr[:, 200:] = np.nan                       # one NAIP image of it failed
        return arr, 1
    area = _area()
    tiles = roadfence.NdviTiles(area, read)
    rows, _rep = roadfence.roadside_fence_lines([(road, "primary")], area,
                                                dict(roadfence.DEFAULTS),
                                                grass=np.ones(area.shape, bool), ndvi=tiles)
    assert tiles.tiles_partial == 1 and tiles.tiles_read == 2 and tiles.tiles_failed == 0
    xs = np.array([q[0] for g, _p in rows for q in g.coords])
    assert not ((xs > E0 + 205) & (xs < E0 + 505)).any()


def test_ndvi_grid_does_not_cache_a_mosaic_with_a_failed_image(tmp_path, monkeypatch):
    from biome_brain import imagery
    area = _area(size=200, cell=1.0)
    left, bottom, right, top = area.bounds
    tif = tmp_path / "naip.tif"
    prof = {"driver": "GTiff", "width": 200, "height": 200, "count": 4, "dtype": "uint8",
            "crs": area.crs, "transform": area.transform}
    with rasterio.open(tif, "w", **prof) as ds:
        ds.write(np.full((4, 200, 200), 100, "uint8"))
    monkeypatch.setattr(imagery, "stac_search_naip", lambda *a, **k: ["good", "bad"])
    state = {"bad": None}
    monkeypatch.setattr(imagery, "sign_href",
                        lambda h, **k: str(tif) if h == "good" else state["bad"])
    monkeypatch.setattr(imagery, "_cog_path", lambda p: p)
    cache = tmp_path / "cache"
    st = {}
    arr = imagery.ndvi_grid(area, cache_dir=str(cache), status=st)
    assert arr is not None and st["failed"] == 1
    assert not list(cache.glob("*.tif"))            # not cached: read again next time
    state["bad"] = str(tif)
    st = {}
    arr = imagery.ndvi_grid(area, cache_dir=str(cache), status=st)
    assert st["failed"] == 0 and list(cache.glob("*.tif"))


def test_a_side_road_stops_short_of_the_main_roads_fence_at_a_junction():
    main = LineString([(E0 - 10, N0 + 400), (E0 + SIZE + 10, N0 + 400)])
    side = LineString([(E0 + 400, N0 + 400), (E0 + 400, N0 + SIZE + 10)])

    def read(ta):
        rows, cols = ta.shape
        c, r = np.meshgrid(np.arange(cols) + 0.5, np.arange(rows) + 0.5)
        x, y = ta.transform * (c, r)
        dm = y - (N0 + 400)
        ds = np.where(y > N0 + 400, np.abs(x - (E0 + 400)), 1e9)
        v = 0.30 + _noise(x, y)
        v = np.where((np.abs(dm) < 6.0) | (ds < 4.0), 0.05, v)
        v = v + 0.15 * ((np.abs(dm) > 14.0) & (ds > 12.0))   # fences: 14 m and 12 m out
        return v.astype("float32")
    area = _area()
    tiles = roadfence.NdviTiles(area, read)
    rows, _rep = roadfence.roadside_fence_lines(
        [(main, "primary"), (side, "tertiary")], area, dict(roadfence.DEFAULTS),
        grass=np.ones(area.shape, bool), ndvi=tiles)
    by = {}
    for g, p in rows:
        by.setdefault(p["road"], []).append(g)
    assert len(by.get("tertiary", [])) == 2                   # both sides of the side road
    for g in by["tertiary"]:
        ys = [q[1] for q in g.coords]
        # the side road's fences end past the main road's fence line (14 m) + the gap
        assert min(ys) - (N0 + 400) >= 14.0 + roadfence.DEFAULTS["junction_gap_m"] - 0.5
        assert not g.intersects(main.buffer(14.5))
    # the main road (the through road) keeps its fence across the side road's mouth
    north = [g for g in by["primary"] if np.mean([q[1] for q in g.coords]) > N0 + 400]
    assert any(min(q[0] for q in g.coords) < E0 + 380 and max(q[0] for q in g.coords) > E0 + 420
               for g in north)


def test_inside_a_sharp_corner_the_fence_keeps_off_the_other_leg():
    corner = (E0 + 450, N0 + 250)
    a = math.radians(120.0)                                     # turns 120 degrees left
    end = (corner[0] + 500 * math.cos(a), corner[1] + 500 * math.sin(a))
    road = LineString([(E0 - 10, N0 + 250), corner, end])

    def dist(x, y):                                             # + left of travel
        from shapely import points, distance
        p = points(np.column_stack([x.ravel(), y.ravel()]))
        d = distance(road, p).reshape(x.shape)
        # left = inside the corner: north of leg 1 and left of leg 2
        s1 = y - corner[1]
        s2 = -(x - corner[0]) * math.sin(a) + (y - corner[1]) * math.cos(a)
        left = np.where(x <= corner[0], s1 > 0, (s1 > 0) & (s2 < 0) | (s2 > 0) & (s1 > 0))
        return np.where(left, d, -d)
    rows, _rep = _lines(road, _reader(dist, fence=14.0))
    d = _dists(rows, road)
    assert len(d)
    # no fence point comes onto the other leg (nearer the road than the fence's own
    # distance less a little): before, the inside fence came within 0.8 m of it
    assert d.min() > 11.5


def test_a_short_stub_of_road_side_fence_is_left_out():
    road, dist = _straight()
    # a mapped fence along all but the last few metres of the road
    mapped = [LineString([(E0 - 10, N0 + 414.5), (E0 + 770, N0 + 414.5)])]
    rows, rep = _lines(road, _reader(dist, fence=14.0), mapped=mapped)
    assert rows == [] and rep["short_left_out"] >= 1


class _Canopy:
    def __init__(self, x0, x1):
        self.x0, self.x1 = x0, x1

    def height(self, x, y):
        return np.where((np.asarray(x) > self.x0) & (np.asarray(x) < self.x1), 20.0, 0.0)


def test_no_fence_under_tall_lidar_canopy():
    road, dist = _straight()
    area = _area()
    tiles = roadfence.NdviTiles(area, _reader(dist, fence=14.0))
    rows, _rep = roadfence.roadside_fence_lines(
        [(road, "primary")], area, dict(roadfence.DEFAULTS), grass=np.ones(area.shape, bool),
        ndvi=tiles, canopy=_Canopy(E0 + 300, E0 + 330))
    xs = np.array([q[0] for g, _p in rows for q in g.coords])
    assert len(xs) and not ((xs > E0 + 300) & (xs < E0 + 330)).any()
    assert ((xs > E0 + 330) & (xs < E0 + 400)).any()


def test_the_canopy_raster_reader(tmp_path):
    area = _area()
    tif = tmp_path / "chm.tif"
    data = np.zeros((800, 800), "float32")
    data[100:110, 200:210] = 24.0                       # one tree, 1 m cells
    with rasterio.open(tif, "w", driver="GTiff", width=800, height=800, count=1,
                       dtype="float32", crs=area.crs,
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE)) as ds:
        ds.write(data, 1)
    can = roadfence.Canopy(str(tif), area.crs)
    h = can.height(np.array([E0 + 205, E0 + 210.5, E0 + 300]),
                   np.array([N0 + SIZE - 105, N0 + SIZE - 105, N0 + 10]))
    can.close()
    assert h[0] == 24.0 and h[1] == 24.0 and h[2] == 0.0      # 1 m around the crown too


# --------------------------------------------------------------------------- #
# the build step and a re-pick
# --------------------------------------------------------------------------- #
def _bundle(tmp_path, *, prof, reader, fence_source=True, waters=None):
    area = _area()
    b = tmp_path / "bundle"
    odir = b / "objects"
    odir.mkdir(parents=True, exist_ok=True)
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
           "fence": (gpd.GeoDataFrame({"kind": ["fence"]},
                                      geometry=[LineString([(E0 + 50, N0 + 100),
                                                            (E0 + 250, N0 + 100)])], crs=CRS)
                     if fence_source else None),
           "wall": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "powerline": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "powertower": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS),
           "site": gpd.GeoDataFrame({"kind": []}, geometry=[], crs=CRS)}
    unknown = objects.write_object_sources(src, area, str(odir))
    objects.write_road_lines(rg, area, str(odir))
    biome = np.ones(area.shape, "uint8")
    rep = roadfence.export_roadside_fences(str(b), area, prof, biome_id=biome, dem=dem,
                                           reader=reader, waters=waters)
    orep = objects.place_bundle_objects(str(b), area, unknown=unknown)
    return b, area, rep, orep, road, side_road


def _piece_rows(path):
    out = []
    for line in path.read_text().splitlines():
        q = line.index('"', 1)
        out.append((line[1:q], [float(t) for t in line[q + 1:].split()]))
    return out


def test_the_build_and_a_repick_lay_the_same_roadside_fences(tmp_path):
    road, dist = _straight()
    b, area, rep, orep, road, side_road = _bundle(
        tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0))
    assert (b / "objects" / roadfence.FILE).exists() and rep["lines"] >= 1
    rf = orep["roadside_fences"]
    assert rf["pieces"] > 60 and orep["counts"]["roadside_fence"] == rf["pieces"]
    built = (b / "objects" / roadfence.CSV).read_bytes()
    mapped = (b / "objects" / "fences.csv").read_bytes()
    # the road-side pieces are the lighter post fence, beside the road, and
    # opened where the side road crosses them
    roads = objects._Roads(objects.bundle_roads(str(b), area))
    lengths = dict(objects._entry_pieces(objects.default_mapping()["roadside_fence"]))
    rows = _piece_rows(b / "objects" / roadfence.CSV)
    assert len(rows) == rf["pieces"]
    for prefab, v in rows:
        assert prefab in lengths
        e, n = objects._piece_middle((v[0] + E0, v[2] + N0, v[3] - 270.0, lengths[prefab]))
        assert not roads.on_surface(e, n)
        assert abs(road.distance(Point(e, n)) - 14.0) < 1.5
        assert abs(e - (E0 + 400)) > 3.5                   # the side road crossing is open
    assert not any(p in lengths for p, _v in _piece_rows(b / "objects" / "fences.csv"))
    copy = tmp_path / "copy"
    shutil.copytree(b, copy)
    again = objects.refresh_bundle_objects(str(copy))
    assert again["roadside_fences"]["pieces"] == rf["pieces"]
    assert (copy / "objects" / roadfence.CSV).read_bytes() == built
    assert (copy / "objects" / "fences.csv").read_bytes() == mapped


def test_build_and_repick_agree_when_the_mapped_fence_source_is_unknown(tmp_path):
    road, dist = _straight()
    b, area, rep, orep, *_ = _bundle(tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0),
                                     fence_source=False)
    assert "fence" in orep["kept"]                         # the mapped fences: no source
    rf = orep["roadside_fences"]
    assert rf["pieces"] > 60
    built = (b / "objects" / roadfence.CSV).read_bytes()
    copy = tmp_path / "copy"
    shutil.copytree(b, copy)
    again = objects.refresh_bundle_objects(str(copy))
    assert again["roadside_fences"]["pieces"] == rf["pieces"]
    assert (copy / "objects" / roadfence.CSV).read_bytes() == built


def test_no_imagery_or_option_off_gives_no_roadside_fence(tmp_path, capsys):
    road, dist = _straight()
    b, _a, rep, orep, *_ = _bundle(tmp_path / "a", prof=_Prof(imagery=False),
                                   reader=None)
    assert rep["lines"] == 0 and "imagery" in capsys.readouterr().out
    assert not (b / "objects" / roadfence.FILE).exists() and "roadside_fences" not in orep
    b, _a, rep, orep, *_ = _bundle(tmp_path / "b", prof=_Prof(), reader=lambda ta: None)
    assert rep["lines"] == 0 and rep["note"] == "no imagery could be read"
    assert not (b / "objects" / roadfence.FILE).exists()
    assert not (b / "objects" / roadfence.CSV).exists()
    b, _a, rep, orep, *_ = _bundle(tmp_path / "c", prof=_Prof(on=False),
                                   reader=_reader(dist, fence=14.0))
    assert rep is None and not (b / "objects" / roadfence.FILE).exists()
    mapped_only = orep["counts"]["fence"]
    assert mapped_only > 0 and "roadside_fences" not in orep


def test_switching_the_option_off_after_a_build_removes_the_roadside_fences(tmp_path):
    road, dist = _straight()
    b, _a, rep, orep, *_ = _bundle(tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0))
    assert (b / "objects" / roadfence.FILE).exists() and (b / "objects" / roadfence.CSV).exists()
    mapped = (b / "objects" / "fences.csv").read_bytes()
    b, _a, rep, orep, *_ = _bundle(tmp_path, prof=_Prof(on=False),
                                   reader=_reader(dist, fence=14.0))
    assert rep is None and "roadside_fences" not in orep
    assert not (b / "objects" / roadfence.FILE).exists()
    assert not (b / "objects" / roadfence.CSV).exists()
    assert (b / "objects" / "fences.csv").read_bytes() == mapped


def test_a_build_without_the_waterways_places_no_roadside_fence(tmp_path, capsys):
    road, dist = _straight()
    b, _a, rep, orep, *_ = _bundle(tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0),
                                   waters=lambda: False)
    assert rep["lines"] == 0 and rep["note"] == "no waterways"
    out = capsys.readouterr().out
    assert out.count("waterways could not be loaded") == 1
    assert not (b / "objects" / roadfence.FILE).exists() and "roadside_fences" not in orep


def test_a_build_without_features_loads_the_waterways_and_stops_at_a_stream(tmp_path,
                                                                           monkeypatch):
    from biome_brain import features
    road, dist = _straight()
    stream = LineString([(E0 + 600, N0 - 10), (E0 + 600, N0 + SIZE + 10)])
    asked = []

    def fetch(area, tags, name, **kw):
        asked.append(name)
        g = [stream] if name == "waterways" else []
        return gpd.GeoDataFrame({"waterway": ["stream"] * len(g)}, geometry=g, crs=CRS)
    monkeypatch.setattr(features, "_fetch", fetch)
    prof = _Prof()
    area = _area()
    waters = features.load_waters(area, prof, cache_dir=str(tmp_path / "osm"))
    assert sorted(asked) == ["water_poly", "waterways"] and waters.length > 0
    b, _a, rep, orep, *_ = _bundle(tmp_path, prof=prof, reader=_reader(dist, fence=14.0),
                                   waters=lambda: waters)
    assert rep["lines"] >= 2                       # cut at the stream
    gj = gpd.read_file(b / "objects" / roadfence.FILE).to_crs(CRS)
    assert gj.geometry.distance(stream).min() >= roadfence.DEFAULTS["water_m"]
    # no OSM and no fresh cache: none could be loaded
    assert features.load_waters(area, prof, cache_dir=str(tmp_path / "none"),
                                use_osm=False) is False

    def broken(*a, **k):
        raise RuntimeError("OSM download failed")
    monkeypatch.setattr(features, "_fetch", broken)
    assert features.load_waters(area, prof, cache_dir=str(tmp_path / "osm")) is False


def test_the_roadside_cap_does_not_take_from_the_mapped_fences(tmp_path):
    road, dist = _straight()
    b, area, _rep, orep, *_ = _bundle(tmp_path, prof=_Prof(), reader=_reader(dist, fence=14.0))
    full = orep["roadside_fences"]["pieces"]
    mapped = orep["counts"]["fence"]
    m = json.load(open(b / "objects" / objects.MAPPING_FILE))
    m["roadside_fence"]["max"] = 10
    json.dump(m, open(b / "objects" / objects.MAPPING_FILE, "w"), indent=2)
    again = objects.refresh_bundle_objects(str(b))
    rf = again["roadside_fences"]
    assert rf["pieces"] <= 10 and rf["left_out_cap"] == full - rf["pieces"]
    assert again["counts"]["fence"] == mapped
