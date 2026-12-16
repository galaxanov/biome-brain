"""Our own guard rail on wooden posts (woodrail.py, assets/fence): real sizes, its front to
the road, its ends in the ground, and a profile switch that leaves other maps alone."""
import json
import math
import os
import re
import sys

import numpy as np
import pytest

from biome_brain import fbximport, grounding as G, guardrails, handplaced, notches, objects
from biome_brain import wirefence, woodrail as wr
from biome_brain.profile import ProfileError, load_profile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "assets", "fence"))
import rail_shapes as rs                                         # noqa: E402

SOUND = [n for n, _ln in wr.PIECES]


def _read(rel):
    with open(os.path.join(notches.ADDON, rel), encoding="utf-8") as f:
        return f.read()


# --- shapes ---------------------------------------------------------------- #
def test_the_rail_has_the_sizes_of_the_drawings():
    pts = np.array(rs.rail(SOUND[0], 7.62, 0)[0][0])
    assert pts[:, 2].max() == pytest.approx(0.787, abs=0.002) and np.ptp(pts[:, 2]) == pytest.approx(0.311)
    assert np.ptp(pts[:, 1]) == pytest.approx(0.083) and np.ptp(pts[:, 0]) == pytest.approx(7.62)
    for name, ln in wr.PIECES:                                   # joints halfway between posts
        x = wr.posts(ln)
        assert x[0] == pytest.approx(0.9525) and ln - x[-1] == pytest.approx(0.9525)
        assert all(b - a == pytest.approx(1.905) for a, b in zip(x, x[1:]))


@pytest.mark.parametrize("name", wr.NAMES)
def test_levels_get_lighter_and_bodies_are_closed_and_convex(name):
    tris = [rs.triangles(name, k) for k in range(rs.LODS)]
    assert tris[0] <= 400 and tris[-1] <= 24
    assert all(b <= 0.65 * a for a, b in zip(tris, tris[1:]))
    for lod in range(rs.LODS):
        for pts, faces, uv, _m, _s in rs.parts(name, lod):
            assert len(uv) == sum(map(len, faces)) and max(i for f in faces for i in f) < len(pts)
    for _n, pts, faces, usage in rs.colliders(name):
        p, mid = np.array(pts), np.mean(pts, 0)
        edges = [(f[i], f[i - 1]) for f in faces for i in range(len(f))]
        assert usage == "BuildingView" and len(set(edges)) == 24 and all((b, a) in edges for a, b in edges)
        for f in faces:
            n = np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]])
            assert n @ (mid - p[f[0]]) < 0 and ((p - p[f[0]]) @ n < 1e-2).all()


@pytest.mark.parametrize("lod", range(rs.LODS))
def test_the_front_faces_the_road(lod):
    for name in wr.NAMES:
        for pts, faces, _uv, mat, _s in rs.parts(name, lod):
            p = np.array(pts)
            for f in faces:
                n = np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]])
                if mat == "rail":
                    assert n[1] > -1e-9, name
                elif len(set(map(tuple, p))) == 8:               # a timber's side looks away from its middle
                    assert n @ (p[list(f)].mean(0) - p.mean(0)) > 0, (name, mat)


def test_an_end_meets_the_rail_and_goes_into_the_ground():
    for lod in range(rs.LODS):
        def edge(name, x):
            p = np.array(rs.rail(name, dict(wr.PIECES).get(name, wr.END_M), lod)[0][0])
            return p[np.isclose(p[:, 0], x)][:, 1:]
        for name, high, low in ((wr.END, 0.0, wr.END_M), (wr.START, wr.END_M, 0.0)):
            assert np.allclose(edge(name, high), edge(SOUND[0], 0.0))
            assert edge(name, low)[:, 1].max() < -0.05 and edge(name, low)[:, 0].max() < -0.4


# --- files ----------------------------------------------------------------- #
@pytest.mark.parametrize("name", wr.NAMES)
def test_the_files_the_build_imports_from(name):
    info = fbximport.read(os.path.join(notches.MODELS, wr.ASSETS, name + ".fbx"))
    assert fbximport.choose(info) == "model"
    assert {n for n in info["meshes"] if "_LOD" in n} == {f"{name}_LOD{k}" for k in range(rs.LODS)}
    assert {n: v["usage"] for n, v in info["meshes"].items() if "_LOD" not in n} == {
        c[0]: c[3] for c in rs.colliders(name)}
    meta = _read(f"{wr.ASSETS}/{name}.xob.meta")
    assert f'Name "{{{wr.model_guid(name)}}}{wr.ASSETS}/{name}.xob"' in meta
    for m in info["meshes"][f"{name}_LOD0"]["materials"]:
        guid = re.search(rf'SourceMaterial "{m}"\s+AssignedMaterial "\{{([0-9A-F]{{16}})\}}([^"]+)"', meta)
        assert m.endswith(guid.group(1)) and os.path.exists(os.path.join(notches.ADDON, guid.group(2)))
    if name in wr.PLACED:
        et = _read(wr.resource(name)[18:])
        assert notches.ready(wr.resource(name)) and handplaced.has_size(wr.resource(name))
        assert "CrashBarrier_01_Base.et" in et and wr.model_guid(name + "_dst") in et


def test_no_guid_is_used_twice():
    ids = [f(n) for m in (wirefence, wr) for n in m.NAMES for f in (m.prefab_guid, m.model_guid)]
    assert len(set(ids)) == len(ids)


# --- along a road ---------------------------------------------------------- #
def _road(path, pts, hw="primary"):
    x0, z0 = pts[0]
    rows = "\n".join(f'  ShapePoint "{{{i:016X}}}" {{\n   Position {x - x0:.3f} 0.000 {z - z0:.3f}\n  }}'
                     for i, (x, z) in enumerate(pts))
    path.write_text(f"SplineShapeEntity Road_0 {{  // {hw} | prefab: RG_Road_Asphalt_E_01 | width: 10\n"
                    f" coords {x0:.3f} 100.000 {z0:.3f}\n Points {{\n{rows}\n }}\n}}\n")
    return str(path)


def _area(n=200, cell=2.0):
    import rasterio

    from biome_brain.area import TerrainArea
    return TerrainArea(crs="EPSG:26910", transform=rasterio.transform.from_origin(600000.0, 4000000.0 + n * cell, cell, cell),
                       cell_m=cell, rows=n, cols=n, nodata=-9999.0)


@pytest.mark.parametrize("north", [True, False])
@pytest.mark.parametrize("east_falls", [True, False])
def test_the_road_is_on_the_rail_s_front_side_and_both_ends_go_down(tmp_path, north, east_falls):
    area = _area()
    x = (np.arange(area.cols) + 0.5) * area.cell_m
    off = (x - 200) if east_falls else (200 - x)
    dem = np.broadcast_to((100 - 1.3 * np.clip(off - 6, 0, 40)).astype("float32"), (area.rows, area.cols))
    pts = [(200.0, float(z)) for z in range(100, 301, 10)]
    layer = _road(tmp_path / "roads.layer", pts if north else pts[::-1])
    rows, rep = guardrails.guardrail_rows(layer, dem, area, wr.entry(3000, 2.0))
    names = [r["prefab"].rsplit("/", 1)[-1][:-3] for r in rows]
    assert rep["runs"] == 1 and names.count(wr.START) == names.count(wr.END) == 1 and len(rows) > 15
    spans = {}
    for r, name in zip(rows, names):
        yaw = math.radians(r["yaw"])
        ahead, front = np.array([math.cos(yaw), -math.sin(yaw)]), np.array([math.sin(yaw), math.cos(yaw)])
        assert front @ np.array([200 - r["x"], 0.0]) > 0         # model +Z looks at the road
        a = np.array([r["x"], r["z"]])
        spans[name if "End" in name or "Start" in name else len(spans)] = (a, a + r["length_m"] * ahead)
    first, last = spans.pop(wr.START), spans.pop(wr.END)
    chain = [first] + sorted(spans.values(), key=lambda s: np.linalg.norm(s[0] - first[0])) + [last]
    for (_a, end), (start, _b) in zip(chain, chain[1:]):
        assert np.linalg.norm(end - start) < 0.05                # one rail from end to end
    z = sorted((first[0][1], last[1][1]))
    assert 98 <= z[0] and z[1] <= 302


def test_mapped_rails_are_turned_to_the_road_and_a_short_one_has_no_ends(tmp_path):
    from shapely.geometry import LineString
    area = _area()
    dem = np.full((area.rows, area.cols), 100.0, "float32")
    layer = _road(tmp_path / "roads.layer", [(200.0, float(z)) for z in range(50, 351, 10)])
    for line in ([(206, 100), (206, 160)], [(206, 160), (206, 100)], [(194, 100), (194, 160)], [(206, 100), (206, 106)]):
        rows, _rep = guardrails.guardrail_rows(layer, dem, area, wr.entry(), mapped=LineString(line))
        assert rows
        for r in rows:
            assert math.sin(math.radians(r["yaw"])) * (200 - r["x"]) > 0
        assert any(wr.END in r["prefab"] for r in rows) == (LineString(line).length > 20)


def test_posts_stay_in_the_ground_on_a_grade():
    for grade in (0.0, 0.07, -0.12):
        def ground(x, z):
            return 100 + grade * np.asarray(x, float)
        for name in wr.PLACED:
            kind, h, span, feet, doors = G.model(wr.resource(name))
            s = G.seat(kind, h, span, feet, doors, ground, [50.0], [50.0], [0.0], [1.0])
            assert kind == "piece" and s.gap[0] < -0.5
            assert math.degrees(math.atan(np.hypot(*s.up[0]))) == pytest.approx(abs(math.degrees(math.atan(grade))), abs=0.2)


# --- the switch ------------------------------------------------------------ #
def test_the_profile_turns_it_on_and_a_re_pick_keeps_it(tmp_path):
    stock = objects.default_mapping()["guardrail"]
    assert "BiomeBrain" not in json.dumps(stock)
    m = objects.resolve_mapping(str(tmp_path), {"guardrail_model": "wood"})
    assert m["guardrail"]["prefab"] == [wr.resource(n) for n in SOUND]
    assert (m["guardrail"]["max"], m["guardrail"]["drop_m"]) == (stock["max"], stock["drop_m"])
    assert m["fence"] == objects.default_mapping()["fence"]
    objects.write_mapping(m, str(tmp_path / objects.MAPPING_FILE))
    assert objects.resolve_mapping(str(tmp_path))["guardrail"] == m["guardrail"]
    assert objects.resolve_mapping(str(tmp_path), {"guardrail_model": "stock"})["guardrail"] == stock


def test_point_sur_and_big_sur_have_it_and_no_other_map(tmp_path):
    on = set()
    for f in sorted(os.listdir(os.path.join(ROOT, "profiles"))):
        objs = (load_profile(os.path.join(ROOT, "profiles", f)).output or {}).get("objects")
        if objects.guardrail_model(objs if isinstance(objs, dict) else None) == "wood":
            on.add(f)
    assert on == {"big-sur.yaml", "point-sur-20k.yaml"}
    with open(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"), encoding="utf-8") as f:
        text = f.read()
    p = tmp_path / "p.yaml"
    p.write_text(text.replace("guardrail_model: wood\n", "guardrail_model: steel\n"), encoding="utf-8")
    with pytest.raises(ProfileError, match="guardrail_model"):
        load_profile(str(p))
