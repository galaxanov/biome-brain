"""guardrails.py: crash barriers where a main road has a drop beside it."""

import json
import os

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")

from affine import Affine                                         # noqa: E402
from shapely.geometry import LineString                           # noqa: E402

from biome_brain import guardrails, objects, roadlayer            # noqa: E402
from biome_brain.area import TerrainArea                          # noqa: E402

CRS = "EPSG:32610"
E0, N0 = 600000.0, 4019000.0
SIZE = 400
ROAD_Z = 200.0          # the road runs east-west along this northing (local metres)


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(1.0, 0, E0, 0, -1.0, N0 + SIZE),
                       cell_m=1.0, rows=SIZE, cols=SIZE, nodata=-999999.0)


def _dem(drop_x=(0, SIZE), depth=20.0, level=50.0):
    """Level ground at 50 m, and south of the road (from 8 m off its centre) a
    drop of `depth`, between the eastings drop_x."""
    dem = np.full((SIZE, SIZE), level, "float32")
    rows = SIZE - 1 - np.arange(SIZE)                # row of each northing (cell lower edge)
    south = rows[: int(ROAD_Z - 8)]                  # northings 0 .. ROAD_Z - 8
    dem[np.ix_(south, np.arange(drop_x[0], drop_x[1]))] = level - depth
    return dem


def _roads(extra=(), highway="primary", bridge=None):
    geoms = [LineString([(E0 + 20, N0 + ROAD_Z), (E0 + 380, N0 + ROAD_Z)])]
    cols = {"highway": [highway]}
    for hw, line in extra:
        geoms.append(line)
        cols["highway"].append(hw)
    if bridge is not None:
        cols["bridge"] = [bridge] + ["F"] * len(extra)
    return gpd.GeoDataFrame(cols, geometry=geoms, crs=CRS)


def _build(tmp_path, dem, roads, mapping=None):
    """Write roads.layer the way a run does; returns (report, rail rows)."""
    odir = tmp_path / "objects"
    odir.mkdir(exist_ok=True)
    if mapping is not None:
        json.dump(mapping, open(odir / objects.MAPPING_FILE, "w"))
    rep = roadlayer.write_roads_layer(roads, _area(), dem, str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(odir / "roads_reference.csv"))
    path = odir / guardrails.CSV_NAME
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            q = line.index('"', 1)
            rows.append((line[1:q], [float(t) for t in line[q + 1:].split()]))
    return rep["guardrails"], rows


def test_rail_only_on_the_side_with_the_drop(tmp_path):
    rep, rows = _build(tmp_path, _dem(), _roads())
    assert rep["pieces"] == len(rows) > 20 and rep["runs"] == 1
    # primary -> striped, RG_Road_Asphalt_E_01 at RoadWidth 10 (roadlayer.ROAD_STRIPES):
    # 5 m to the paved edge, rail 0.75 m outside it
    assert all(abs(v[2] - (ROAD_Z - 5.75)) < 0.05 for _p, v in rows)
    # one unbroken rail: end to end along the road (pieces run along +X = yaw + 90)
    starts = sorted(v[0] for _p, v in rows)
    assert starts[0] < 25 and starts[-1] > 360
    assert all(abs((v[3] + 90) % 180 - 90) < 0.5 for _p, v in rows)
    # level road: the long pieces
    pieces = objects.default_mapping()["guardrail"]["prefab"]
    assert sum(p == pieces[0] for p, _v in rows) >= 25
    # the plugin needs a mapping file beside any CSV
    assert (tmp_path / "objects" / objects.MAPPING_FILE).exists()
    assert rep["length_m"] > 340


def test_no_drop_no_rail_and_a_stale_csv_goes(tmp_path):
    (tmp_path / "objects").mkdir()
    (tmp_path / "objects" / guardrails.CSV_NAME).write_text('"OLD" 1 2 3 0 0 0 1\n')
    rep, rows = _build(tmp_path, _dem(depth=2.0), _roads())
    assert rep["pieces"] == 0 and rows == []
    # emptied, not removed: the build script's copy into the addon never
    # deletes, so a removed file would leave the old rails to be placed again
    assert (tmp_path / "objects" / guardrails.CSV_NAME).read_text() == ""
    assert not (tmp_path / "objects" / objects.MAPPING_FILE).exists()


def test_a_bank_down_to_a_terrace_gets_no_rail(tmp_path):
    # 6 m down, then level (597954,4029091 on Highway 1: no rail in truth)
    rep, _rows = _build(tmp_path, _dem(depth=6.0), _roads())
    assert rep["pieces"] == 0
    # a 10 m bank down to a beach that stays level: none either
    rep, _rows = _build(tmp_path, _dem(depth=10.0), _roads())
    assert rep["pieces"] == 0
    # the same bank with a cliff 20 m out, inside the 30 m looked at: a rail
    dem = _dem(depth=10.0)
    dem[SIZE - 1 - np.arange(int(ROAD_Z - 20))] = 20.0
    rep, _rows = _build(tmp_path, dem, _roads())
    assert rep["runs"] == 1
    # a wide level pullout before the cliff: no rail at the asphalt
    dem = np.full((SIZE, SIZE), 50.0, "float32")
    dem[SIZE - 1 - np.arange(int(ROAD_Z - 16))] = 0.0
    rep, _rows = _build(tmp_path, dem, _roads())
    assert rep["pieces"] == 0


def test_a_rail_runs_on_past_the_worst_place(tmp_path):
    # 12 m under it falls 30 m, east and west of it 12 m: enough to run on
    # (over 0.6 of FALL_M), not to start a rail
    rep, rows = _build(tmp_path, _dem(depth=12.0), _roads())
    assert rep["pieces"] == 0
    dem = _dem(depth=12.0)
    dem[np.ix_(SIZE - 1 - np.arange(int(ROAD_Z - 8)), np.arange(200, 212))] = 20.0
    rep, rows = _build(tmp_path, dem, _roads())
    xs = [v[0] for _p, v in rows]
    assert rep["runs"] == 1 and 175 <= min(xs) <= 185 and max(xs) <= 232
    assert 46 <= rep["length_m"] <= 54


def test_short_drops_get_no_rail(tmp_path):
    rep, rows = _build(tmp_path, _dem(drop_x=(100, 116)), _roads())        # 16 m of drop
    assert rep["pieces"] == 0
    rep, rows = _build(tmp_path, _dem(drop_x=(100, 160)), _roads())        # 60 m
    xs = [v[0] for _p, v in rows]
    assert rows and 95 <= min(xs) <= 105 and 150 <= max(xs) <= 162


def test_only_main_roads_get_rails(tmp_path):
    for hw in ("tertiary", "residential", "track", "path"):
        rep, _rows = _build(tmp_path, _dem(), _roads(highway=hw))
        assert rep["pieces"] == 0, hw
    rep, rows = _build(tmp_path, _dem(), _roads(highway="secondary"))
    # secondary -> RG_Road_Asphalt_E_01 at RoadWidth 8 (roadlayer.ROAD_WIDTH_M),
    # 4 m to the paved edge
    assert rows and all(abs(v[2] - (ROAD_Z - 4.75)) < 0.05 for _p, v in rows)


def test_a_joining_road_keeps_its_mouth_open(tmp_path):
    # the drop starts 14 m out, so the side road's own ground is level
    side = LineString([(E0 + 200, N0 + ROAD_Z), (E0 + 200, N0 + 120)])
    rep, rows = _build(tmp_path, _dem(), _roads(extra=[("residential", side)]))
    # residential is 5 m wide: 2.5 + 1.5 m each side of x = 200 stays clear
    for _p, v in rows:
        length = 12.0 if "12m" in _p else 6.0 if "6m" in _p else 3.0
        assert v[0] + length <= 196.0 + 0.5 or v[0] >= 204.0 - 0.5
    assert rep["runs"] == 2 and min(v[0] for _p, v in rows) < 30 and max(v[0] for _p, v in rows) > 350


def test_bridges_get_no_rail(tmp_path):
    rep, _rows = _build(tmp_path, _dem(), _roads(bridge="T"))
    assert rep["pieces"] == 0
    ref = (tmp_path / "objects" / "roads_reference.csv").read_text().splitlines()
    assert ref[0].endswith(",bridge") and ref[1].endswith(",1")
    rep, _rows = _build(tmp_path, _dem(), _roads(bridge="F"))
    assert rep["pieces"] > 0


def test_a_road_hanging_over_a_gorge_gets_no_rail(tmp_path):
    # a 40 m wide, 30 m deep gorge across the road: its spline spans it in the
    # air (nobody built the bridge), and a rail there would float
    dem = _dem(depth=0.0)
    dem[:, 180:220] = 20.0
    rep, rows = _build(tmp_path, dem, _roads())
    assert all(not (170 <= v[0] <= 222) for _p, v in rows)


def test_the_cap_asks_for_a_deeper_drop(tmp_path):
    # a cliff along the west half; along the east half a 4 m step first, the
    # cliff 12 m off the centre
    dem = _dem(depth=4.0)
    dem[np.ix_(SIZE - 1 - np.arange(int(ROAD_Z - 8)), np.arange(0, 200))] = 30.0
    dem[np.ix_(SIZE - 1 - np.arange(int(ROAD_Z - 12)), np.arange(200, SIZE))] = 30.0
    m = objects.default_mapping()
    rep, rows = _build(tmp_path, dem, _roads(), mapping=m)
    full = len(rows)
    assert rep["drop_m"] == 2.0 and max(v[0] for _p, v in rows) > 350
    m["guardrail"]["max"] = full - 5
    rep, rows = _build(tmp_path, dem, _roads(), mapping=m)
    assert 0 < len(rows) <= full - 5 and rep["drop_m"] >= 4.0
    assert max(v[0] for _p, v in rows) < 215           # the shallow half lost its rail
    m["guardrail"]["max"] = 0                          # 0 = no rails at all
    rep, rows = _build(tmp_path, dem, _roads(), mapping=m)
    assert rep["pieces"] == 0 and rows == []


def test_a_mapped_rail_is_laid_as_mapped_and_replaces_the_worked_out_one(tmp_path):
    odir = tmp_path / "objects"
    odir.mkdir()
    # mapped on the south side from x = 100 to 200, 5 m off the centre line,
    # and a second one on the north side where the terrain asks for none
    south = LineString([(E0 + 100, N0 + ROAD_Z - 5), (E0 + 200, N0 + ROAD_Z - 5)])
    north = LineString([(E0 + 250, N0 + ROAD_Z + 5), (E0 + 298, N0 + ROAD_Z + 5)])
    v = gpd.GeoDataFrame({"obj_class": ["guard_rail", "guard_rail"], "kind": [None, None]},
                         geometry=[south, north], crs=CRS).to_crs("EPSG:4326")
    v.to_file(odir / "vectors.geojson", driver="GeoJSON")
    rep, rows = _build(tmp_path, _dem(), _roads())
    assert abs(rep["mapped_m"] - 148.0) < 0.5
    on_north = [v for _p, v in rows if v[2] > ROAD_Z]
    assert len(on_north) == 4 and all(abs(v[2] - (ROAD_Z + 5)) < 0.05 for v in on_north)
    for _p, v in rows:
        if v[2] < ROAD_Z and 100 <= v[0] <= 190:
            assert abs(v[2] - (ROAD_Z - 5)) < 0.05          # the mapped line, not 5.75 m
    # beyond the mapped rail the worked-out one carries on
    assert any(v[0] > 300 and abs(v[2] - (ROAD_Z - 5.75)) < 0.05 for _p, v in rows)


def test_rails_are_rewritten_from_a_bundle_without_a_run(tmp_path):
    rep, rows = _build(tmp_path, _dem(), _roads())
    os.remove(tmp_path / "objects" / guardrails.CSV_NAME)
    m = objects.resolve_mapping(str(tmp_path / "objects"))
    m["guardrail"] = {"prefab": "{0123456789ABCDEF}Prefabs/My/Rail.et", "spacing_m": 4.0,
                      "yaw_offset": 270.0, "max": 3000}
    again = guardrails.write_guardrails(str(tmp_path / "roads.layer"), _dem(), _area(),
                                        str(tmp_path / "objects"), mapping=m)
    text = (tmp_path / "objects" / guardrails.CSV_NAME).read_text().splitlines()
    assert again["pieces"] == len(text) >= 85
    assert all(line.startswith('"{0123456789ABCDEF}Prefabs/My/Rail.et"') for line in text)


def test_an_unstriped_primary_keeps_its_own_generator_width(tmp_path):
    odir = tmp_path / "objects"
    odir.mkdir()
    rep = roadlayer.write_roads_layer(_roads(), _area(), _dem(), str(tmp_path / "roads.layer"),
                                      ref_csv_path=str(odir / "roads_reference.csv"),
                                      stripes={"primary": False})
    rows = [ln for ln in (odir / guardrails.CSV_NAME).read_text().splitlines() if ln]
    # RG_Road_Asphalt_E_02 (RoadWidth 8): 4 m to the paved edge
    assert rep["guardrails"]["pieces"] and all(
        abs(float(r[r.index('"', 1) + 1:].split()[2]) - (ROAD_Z - 4.75)) < 0.05 for r in rows)


def test_the_drop_is_looked_for_past_the_class_width_not_the_drawn_asphalt(tmp_path):
    """A striped Highway 1 is drawn 10 m wide (RoadWidth 10, not the 8 m of
    its class's RG_Road_Asphalt_E_02): its rail stands 1 m further out, but
    the drop is still looked for 2-6 m past the class's 4 m half width, so
    the same rails stand where they stood before the road was widened."""
    def rails(dem, stripes, sub):
        d = tmp_path / sub
        (d / "objects").mkdir(parents=True)
        rep = roadlayer.write_roads_layer(_roads(), _area(), dem, str(d / "roads.layer"),
                                          ref_csv_path=str(d / "objects" / "roads_reference.csv"),
                                          stripes=stripes)
        rows = [ln for ln in (d / "objects" / guardrails.CSV_NAME).read_text().splitlines() if ln]
        return rep["guardrails"], [[float(t) for t in r[r.index('"', 1) + 1:].split()] for r in rows]

    # ground falling away 11 m off the centre: past 4 + 6 m, inside 5 + 6 m
    far = np.full((SIZE, SIZE), 50.0, "float32")
    far[np.ix_(SIZE - 1 - np.arange(int(ROAD_Z - 11)), np.arange(SIZE))] = 30.0
    for i, stripes in enumerate((None, {"primary": False})):
        rep, _rows = rails(far, stripes, f"far{i}")
        assert rep["pieces"] == 0, stripes
    # a drop 8 m off: the same rail either way, 1 m further out on the wide road
    wide, wrows = rails(_dem(), None, "wide")
    narrow, nrows = rails(_dem(), {"primary": False}, "narrow")
    assert wide["runs"] == narrow["runs"] == 1 and wide["pieces"] == narrow["pieces"] > 20
    assert all(abs(v[2] - (ROAD_Z - 5.75)) < 0.05 for v in wrows)
    assert all(abs(v[2] - (ROAD_Z - 4.75)) < 0.05 for v in nrows)
    assert sorted(round(v[0], 1) for v in wrows) == sorted(round(v[0], 1) for v in nrows)
