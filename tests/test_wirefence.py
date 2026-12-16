"""Our own ranch fence (wirefence.py, assets/fence): real sizes, posts that stand
upright on a slope, pieces that meet, and a profile switch that leaves other maps alone."""
import json
import math
import os
import re
import sys
import types

import numpy as np
import pytest

from biome_brain import fbximport, grounding as G, handplaced, notches, objects, prefab_sizes
from biome_brain import wirefence as wf
from biome_brain.profile import ProfileError, load_profile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "assets", "fence"))
import fence_shapes as fs                                        # noqa: E402

PLACED = wf.NAMES[:-1]
STOCK = json.load(open(os.path.join(ROOT, "tests", "stock_resources.json"), encoding="utf-8"))


def _read(rel):
    with open(os.path.join(notches.ADDON, rel), encoding="utf-8") as f:
        return f.read()


# --- shapes ---------------------------------------------------------------- #
def test_the_fence_has_the_sizes_of_the_californian_standard():
    assert 1.02 <= fs.WIRES[-1] <= 1.12 and fs.WIRES[0] >= 0.36 and fs.WIRES[-1] - fs.WIRES[-2] >= 0.25
    assert wf.DEPTH_M + wf.HEIGHT_M == pytest.approx(1.8) and wf.POST_EVERY_M <= 5.0
    for name, length, rise, look in wf.PIECES:
        for p in fs.posts_of(name, length, rise, look):
            assert p.kind == "steel" or 0.11 <= 2 * p.r <= 0.13
            assert math.degrees(math.atan(math.hypot(p.dx, p.dy))) <= 3.01      # upright, whatever the slope


@pytest.mark.parametrize("name", wf.NAMES)
def test_levels_get_lighter_and_bodies_are_closed_and_convex(name):
    tris = [fs.triangles(name, k) for k in range(fs.LODS)]
    assert tris[0] <= 300 and tris[-1] <= 24
    assert all(b <= 0.65 * a for a, b in zip(tris, tris[1:]))
    for lod in range(fs.LODS):
        for pts, faces, uv, _m, _s in fs.parts(name, lod):
            assert len(uv) == sum(map(len, faces)) and max(i for f in faces for i in f) < len(pts)
    for _n, pts, faces, _usage in fs.colliders(name):
        p, mid = np.array(pts), np.mean(pts, 0)
        edges = [(f[i], f[i - 1]) for f in faces for i in range(len(f))]
        assert len(set(edges)) == len(edges) == 24 and all((b, a) in edges for a, b in edges)
        for f in faces:
            n = np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]])
            assert n @ (mid - p[f[0]]) < 0 and ((p - p[f[0]]) @ n < 1e-3).all()


@pytest.mark.parametrize("lod", range(fs.LODS))
def test_no_post_or_bar_shows_its_inside(lod):
    """The game draws no back faces: every side of a closed timber looks out."""
    for name in wf.NAMES:
        for pts, faces, _uv, mat, _s in fs.parts(name, lod):
            if mat == "wire":
                continue
            p = np.array(pts)
            for f in faces:
                n = np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]])
                if len(faces) == 1:                              # a sawn top, or an end of the lying post
                    assert n[2] > 0 or (name == wf.BROKEN and n[0] * (p[:, 0].mean() - 0.7) > 0), (name, mat)
                else:
                    assert n @ (p[list(f)].mean(0) - p.mean(0)) > -1e-6, (name, mat)


def test_wires_go_on_from_one_piece_to_the_next():
    ends = []
    for name, length, rise, look in wf.PIECES:
        got = [pts for pts, _f, _u, m, _s in fs.piece(name, length, rise, look, 2) if m == "wire"]
        assert len(got) == 4
        first, last = [np.mean(p[:2], 0) for p in got], [np.mean(p[-2:], 0) for p in got]
        x1 = wf.ahead(length, rise)
        ends += [first, [q - (x1, 0, x1 * rise) for q in last]]
        assert math.hypot(x1, x1 * rise) == pytest.approx(length)
    assert np.allclose(ends, ends[0], atol=1e-9)


# --- files ----------------------------------------------------------------- #
@pytest.mark.parametrize("name", wf.NAMES)
def test_the_files_the_build_imports_from(name):
    info = fbximport.read(os.path.join(notches.MODELS, wf.ASSETS, name + ".fbx"))
    assert fbximport.choose(info) == "model"
    assert {n for n in info["meshes"] if "_LOD" in n} == {f"{name}_LOD{k}" for k in range(fs.LODS)}
    assert {n: v["usage"] for n, v in info["meshes"].items() if "_LOD" not in n} == {
        c[0]: c[3] for c in fs.colliders(name)}
    meta = _read(f"{wf.ASSETS}/{name}.xob.meta")
    assert f'Name "{{{wf.model_guid(name)}}}{wf.ASSETS}/{name}.xob"' in meta
    for m in info["meshes"][f"{name}_LOD0"]["materials"]:
        guid = re.search(rf'SourceMaterial "{m}"\s+AssignedMaterial "\{{([0-9A-F]{{16}})\}}([^"]+)"', meta)
        assert m.endswith(guid.group(1)) and os.path.exists(os.path.join(notches.ADDON, guid.group(2)))
    assert len(info["meshes"][f"{name}_LOD3"]["materials"]) == 1
    if name in PLACED:
        et = _read(wf.resource(name)[18:])
        assert notches.ready(wf.resource(name))
        assert "PoleFence_02_Base.et" in et and len(re.search(r"LODFactors \{\s+(.+)", et).group(1).split()) == fs.LODS
        assert wf.model_guid(wf.BROKEN) in et                    # a vehicle leaves our stump, not the stock fence's


def test_materials_use_the_game_s_textures():
    d = os.path.join(notches.ADDON, wf.ASSETS, "Data")
    seen = 0
    for f in sorted(os.listdir(d)):
        if f.endswith(".emat"):
            t = open(os.path.join(d, f), encoding="utf-8").read()
            assert "BCRMap" in t and "NMOMap" in t and "SurfaceProperties" in t and t.startswith("MatPBRBasic")
            for guid, path in re.findall(r'"\{(\w{16})\}([^"]+\.edds)"', t):
                assert STOCK[path] == guid, path
                seen += 1
    assert seen == 9


def test_sizes_and_feet_are_the_shapes():
    assert prefab_sizes.MEASURED[wf.resource(wf.END)] == pytest.approx(fs.size(wf.END), abs=0.02)
    for name, length, rise, look in wf.PIECES:
        kind, _h, span, feet, _d = G.model(wf.resource(name))
        assert kind == "fence" and span == pytest.approx((0, wf.ahead(length, rise), rise), abs=0.006)
        posts = fs.posts_of(name, length, rise, look)
        assert feet[:, 0] == pytest.approx([p.x for p in posts], abs=0.01)
        assert handplaced.has_size(wf.resource(name))


# --- on the ground --------------------------------------------------------- #
def _area(n=120, cell=2.0):
    import rasterio
    return types.SimpleNamespace(
        crs="EPSG:26910", cell_m=cell, rows=n, cols=n, bounds=(600000.0, 4000000.0, 600000.0 + n * cell, 4000000.0 + n * cell),
        transform=rasterio.transform.from_origin(600000.0, 4000000.0 + n * cell, cell, cell))


def _lay(dem, coords, area, entry=None):
    import geopandas as gpd
    from shapely.geometry import LineString
    g = gpd.GeoDataFrame(geometry=[LineString([(600000.0 + x, 4000000.0 + z) for x, z in coords])], crs=area.crs)
    return objects.line_instances(g, area, {"dem": dem}, entry or wf.entry(), kind="fence")


def _name(r):
    return r["prefab"].rsplit("/", 1)[-1][:-3]


@pytest.mark.parametrize("rise", [0.0, 0.1, -0.22, 0.38, -0.5])
def test_on_a_slope_posts_stand_and_pieces_meet(rise):
    area = _area()
    x = np.arange(area.cols) * area.cell_m
    dem = np.broadcast_to((300 + rise * x).astype("float32"), (area.rows, area.cols))
    rows = [r for r in _lay(dem, [(20, 100), (120, 100)], area) if "m_" in _name(r)]
    ground, at = G.sampler(dem, area), []
    for r in rows:
        made = next(p[2] for p in wf.PIECES if p[0] == _name(r))
        assert abs(math.atan(made) - math.atan(rise)) == pytest.approx(
            min(abs(math.atan(q) - math.atan(rise)) for q in wf.RISES), abs=1e-6)
        kind, h, span, feet, doors = G.model(r["prefab"])
        s = G.seat(kind, h, span, feet, doors, ground, [r["x"]], [r["z"]], [r["yaw"]], [1.0])
        right, up, _f = G._axes(np.array([r["yaw"]]), s.up)
        assert math.degrees(math.acos(min(up[0][1], 1))) < 4.5 and s.gap[0] <= 0
        pivot = np.array([r["x"], s.y[0], r["z"]])
        at.append((pivot, pivot + span[1] * right[0] + span[1] * span[2] * up[0]))
    assert len(at) > 10
    for (_a, end), (start, _b) in zip(at, at[1:]):
        assert np.abs(end - start)[1] < 0.15 and np.linalg.norm(end - start) < 0.35


def test_a_line_gets_posts_at_its_corners_and_braces_at_its_ends():
    area = _area()
    dem = np.full((area.rows, area.cols), 50.0, "float32")
    rows = _lay(dem, [(20, 20), (100, 20), (100, 100)], area)
    heavy = [(_name(r), r["x"], r["z"], r["yaw"]) for r in rows if "m_" not in _name(r)]
    assert [h[0] for h in heavy] == [wf.END, wf.BRACE, wf.BRACE]
    assert heavy[0][1:3] == pytest.approx((100, 20), abs=0.6)
    for name, x, z, yaw in heavy[1:]:                            # the bar runs along the fence, inward
        dx, dz = math.cos(math.radians(yaw)), -math.sin(math.radians(yaw))
        assert (dx, dz) == pytest.approx((1, 0) if z < 30 else (0, -1), abs=1e-6)
    short = [_name(r) for r in _lay(dem, [(20, 20), (36, 20)], area)]
    assert short.count(wf.END) == 2 and wf.BRACE not in short
    ring = [_name(r) for r in _lay(dem, [(20, 20), (60, 20), (60, 60), (20, 60), (20, 20)], area)]
    assert ring.count(wf.END) == 4 and wf.BRACE not in ring


def test_at_the_map_s_edge_the_slope_is_read_inside():
    area = _area()
    dem = np.full((area.rows, area.cols), 300.0, "float32")
    assert all(not re.search(r"_[UD]\d", _name(r)) for r in _lay(dem, [(200, 100), (240, 100)], area))


# --- the switch ------------------------------------------------------------ #
def test_the_profile_turns_it_on_and_a_re_pick_keeps_it(tmp_path):
    stock = objects.default_mapping()
    assert not any("BiomeBrain" in json.dumps(stock[k]) for k in ("fence", "roadside_fence"))
    m = objects.resolve_mapping(str(tmp_path), {"fence_model": "wire"})
    for key in ("fence", "roadside_fence"):
        assert m[key]["prefab"][0] == wf.resource(wf.NAMES[0]) and m[key]["max"] == stock[key]["max"]
    objects.write_mapping(m, str(tmp_path / objects.MAPPING_FILE))
    again = objects.resolve_mapping(str(tmp_path))               # biome-brain objects <bundle>
    assert again["fence"] == m["fence"] and again["wall"] == stock["wall"]
    back = objects.resolve_mapping(str(tmp_path), {"fence_model": "stock"})
    assert back["fence"] == stock["fence"] and back["roadside_fence"] == stock["roadside_fence"]
    mine = {"prefab": "{0123456789ABCDEF}Prefabs/My/Fence.et", "spacing_m": 4.0}
    got = objects.resolve_mapping(str(tmp_path / "x"), {"fence_model": "wire", "mapping": {"fence": mine}})
    assert got["fence"] == mine and "end_post" in got["roadside_fence"]


def test_point_sur_and_big_sur_have_it_and_no_other_map():
    on = set()
    for f in sorted(os.listdir(os.path.join(ROOT, "profiles"))):
        out = load_profile(os.path.join(ROOT, "profiles", f)).output
        if objects.fence_model((out or {}).get("objects") if isinstance((out or {}).get("objects"), dict) else None) == "wire":
            on.add(f)
    assert on == {"big-sur.yaml", "point-sur-20k.yaml"}


def test_a_wrong_fence_stops_the_profile_load(tmp_path):
    text = open(os.path.join(ROOT, "profiles", "point-sur-20k.yaml"), encoding="utf-8").read()
    assert text.count("fence_model: wire\n") == 1
    p = tmp_path / "p.yaml"
    p.write_text(text.replace("fence_model: wire\n", "fence_model: barbed\n"), encoding="utf-8")
    with pytest.raises(ProfileError, match="fence_model"):
        load_profile(str(p))
