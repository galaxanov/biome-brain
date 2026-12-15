"""`biome-brain preview`: the ground of a bundle as the game paints it, and its
checks, on small synthetic bundles. No network, no game files."""

import argparse
import json
import os

import numpy as np
import pytest
from PIL import Image

from biome_brain import cli, preview as pv

N = 256                                    # mask cells (2 m): 512 m, 8 x 8 blocks of 64 m


def bundle(root, surfaces: dict, height: float = 10.0, green=None) -> str:
    """A bundle folder: dry_grass under the given {surface: bool mask}."""
    h = os.path.join(root, "handoff")
    os.makedirs(h)
    layers = [("dry_grass", np.ones((N, N), bool))] + list(surfaces.items())
    for i, (name, m) in enumerate(layers):
        Image.fromarray(np.where(m, 255, 0).astype(np.uint8)).save(os.path.join(h, f"surface_{name}.png"))
    with open(os.path.join(h, "surface_layers.json"), "w") as f:
        json.dump({"layers": [{"order": i, "surface": n, "mask": f"surface_{n}.png", "gray": 100,
                               "material_prefab": ""} for i, (n, _m) in enumerate(layers)]}, f)
    with open(os.path.join(root, "report.json"), "w") as f:
        json.dump({"area": {"bounds": [1000.0, 2000.0, 1512.0, 2512.0], "cell_m": 2.0,
                            "rows": N, "cols": N}, "crs": "EPSG:26910"}, f)
    with open(os.path.join(root, "heightmap.asc"), "w") as f:
        f.write(f"ncols {N}\nnrows {N}\nxllcorner 1000\nyllcorner 2000\ncellsize 2\nNODATA_value -9999\n")
        row = " ".join([f"{height:.2f}"] * N) + "\n"
        f.write(row * N)
    sat = np.full((N, N, 3), (150, 130, 95), np.uint8)        # a dry-season photo
    if green is not None:
        sat[green] = (110, 130, 80)
    Image.fromarray(sat).save(os.path.join(root, "satellite_map.png"))
    return root


def rect(x0, z0, x1, z1):
    """Mask of a box given in local metres from the SW corner."""
    m = np.zeros((N, N), bool)
    m[int(N - z1 / 2):int(N - z0 / 2), int(x0 / 2):int(x1 / 2)] = True
    return m


def disc(x, z, r):
    yy, xx = np.mgrid[0:N, 0:N]
    return np.hypot(xx * 2 + 1 - x, (N - yy) * 2 - 1 - z) <= r


def run(tmp_path, b, **kw):
    rep = pv.run_preview(b, out_dir=str(tmp_path / "pv"), log=lambda *a: None, **kw)
    return rep, {c["id"]: c for z in rep["zones"] if z["name"] == "map" for c in z["checks"]}


def test_a_block_with_over_five_materials_is_counted(tmp_path):
    names = ["dry_grass_green", "dry_grass_bare", "sage_scrub", "chaparral", "oak_floor", "sand"]
    # six stripes of 8 m inside the block at x 64..128, z 64..128, over the dry grass
    surf = {n: rect(66 + 10 * i, 70, 74 + 10 * i, 122) for i, n in enumerate(names)}
    rep, c = run(tmp_path, bundle(str(tmp_path / "b"), surf))
    assert c["blocks_over_5"]["value"] == 1
    assert "max 5 materials" in rep["zones"][0]["paint_summary"]
    place = c["blocks_over_5"]["places"][0]
    assert place["value"] == 7 and (place["x"], place["z"]) == (96.5, 95.5)


def test_a_clean_bundle_raises_nothing(tmp_path):
    yy, xx = np.mgrid[0:N, 0:N]
    wavy = yy + 9 * np.sin(xx / 11.0) + 5 * np.sin(xx / 4.3 + 1) > N / 2   # no straight edges
    _rep, c = run(tmp_path, bundle(str(tmp_path / "b"), {"dry_grass_bare": wavy}))
    bad = [k for k, v in c.items() if not v["pass"]]
    assert bad == []


def test_discs_rectangles_and_straight_edges_are_found(tmp_path):
    surf = {"dry_grass_bare": disc(120, 400, 9) | disc(300, 420, 12) | rect(380, 380, 420, 400),
            "sage_scrub": rect(80, 60, 400, 260)}
    _rep, c = run(tmp_path, bundle(str(tmp_path / "b"), surf))
    d = c["discs_rectangles"]
    assert not d["pass"] and d["discs"] == 2 and d["rectangles"] == 1
    found = {(round(p["x"], -1), round(p["z"], -1)) for p in d["places"]}
    assert (120, 400) in found and (300, 420) in found
    e = c["straight_edges"]
    assert not e["pass"] and e["value"] > 0.9


def test_sand_high_and_green_patch_in_dry_grass_are_found(tmp_path):
    surf = {"sand": rect(60, 60, 160, 160), "dry_grass_green": disc(350, 350, 40)}
    _rep, c = run(tmp_path, bundle(str(tmp_path / "b"), surf, height=60.0, green=disc(350, 350, 40)))
    s = c["sand_out_of_place"]
    assert not s["pass"] and abs(s["value"] - 1.0) < 0.15        # 1 ha of sand above 40 m
    g = c["green_in_dry_grass"]
    assert not g["pass"]
    assert any(abs(p["x"] - 350) < 10 and abs(p["z"] - 350) < 10 for p in g["places"])


def test_a_pale_photo_spot_in_dry_grass_is_found(tmp_path):
    root = bundle(str(tmp_path / "b"), {})
    sat = np.full((N, N, 3), (110, 95, 70), np.uint8)
    sat[disc(200, 300, 10)] = (250, 245, 235)
    Image.fromarray(sat).save(os.path.join(root, "satellite_map.png"))
    _rep, c = run(tmp_path, root, options={"pale_share": 0.0})
    (p,) = c["pale_spots"]["places"]
    assert abs(p["x"] - 200) < 4 and abs(p["z"] - 300) < 4


def test_against_shows_only_new_findings(tmp_path):
    same = {"dry_grass_green": disc(350, 350, 40)}
    green = disc(350, 350, 40)
    b = bundle(str(tmp_path / "new"), same, green=green)
    o = bundle(str(tmp_path / "old"), same, green=green)
    rep = pv.run_preview(b, against=o, out_dir=str(tmp_path / "pv"), log=lambda *a: None)
    z = rep["zones"][0]
    g = next(c for c in z["checks"] if c["id"] == "green_in_dry_grass")
    assert g["all_patches"] == 1 and g["pass"]              # there before too
    assert not any(p.get("new") for p in g["places"])
    assert z["changed"]["ha"] == 0
    assert os.path.exists(z["images"]["before_after_changed"])


def test_cli_exits_0_with_findings_and_takes_no_lock(tmp_path, capsys):
    b = bundle(str(tmp_path / "b"), {"dry_grass_bare": disc(120, 400, 9)})
    assert cli._lock_plan(argparse.Namespace(cmd="preview", bundle=b)) is None
    out = str(tmp_path / "pv")
    rc = cli.main(["preview", b, "--out", out, "--zone", "1064,2336,1192,2464", "--json"])
    assert rc == 0
    js = json.loads(capsys.readouterr().out)
    assert js["zones"][0]["checks"]
    assert os.path.exists(os.path.join(out, "preview.json"))


def test_a_folder_without_surfaces_exits_2(tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    assert cli.main(["preview", str(tmp_path / "empty")]) == 2


def test_settings_of_an_older_paint_writer(tmp_path):
    """DropFirst and CrumbShare came with the edge strips; a script without
    them drops by paint alone."""
    s = pv.wsl_settings()
    assert s["drop_first"][0] == "verge" and s["drop_first"][1] == "creek_fringe" and s["crumb_share"] > 0
    old = tmp_path / "old.ps1"
    old.write_text('KeepFirst = { "road_bed" };\nMaxPerBlock = 5\n')
    s = pv.wsl_settings(str(old))
    assert s["drop_first"] == [] and s["crumb_share"] == 0.0


def test_every_batch_2_surface_has_a_material_and_a_colour():
    s = pv.wsl_settings()
    for name in ("verge", "cut_bank", "creek_fringe", "rocky_grass"):
        assert "BB_" in s["defaults"][name]
        assert not pv.material_colour(s["defaults"][name]).get("missing")


def test_the_verge_leaves_an_over_full_block_first(tmp_path):
    names = ["dry_grass_bare", "sage_scrub", "chaparral", "sand"]
    surf = {n: rect(66 + 10 * i, 70, 74 + 10 * i, 122) for i, n in enumerate(names)}
    surf["verge"] = rect(106, 66, 126, 126)            # more paint than any stripe, and still the first to go
    rep, c = run(tmp_path, bundle(str(tmp_path / "b"), surf))
    place = c["blocks_over_5"]["places"][0]
    assert place["value"] == 6
    assert len(place["dropped"]) == 1 and "verge" in place["dropped"][0].lower()


def _layer(path, splines):
    with open(path, "w") as f:
        for head, pts in splines:
            x0, z0 = pts[0]
            f.write(f"SplineShapeEntity {head} {{{{ // secondary | width: 8 |\n".replace("{{", "{"))
            f.write(f" coords {x0:.3f} 10.000 {z0:.3f}\n Points {{\n")
            for i, (x, z) in enumerate(pts):
                f.write(f"  ShapePoint sp_{i} {{\n   Position {x - x0:.3f} 0.000 {z - z0:.3f}\n  }}\n")
            f.write(" }\n}\n")


def test_edge_strips_away_from_what_they_edge(tmp_path):
    surf = {"verge": rect(0, 90, 512, 96) | rect(100, 300, 200, 400),          # beside the road, and 1 ha astray
            "creek_fringe": rect(0, 450, 512, 456) | rect(300, 200, 400, 300)}
    b = bundle(str(tmp_path / "b"), surf)
    _layer(os.path.join(b, "roads.layer"), [("Road_1", [(0, 100), (512, 100)])])
    _layer(os.path.join(b, "rivers.layer"), [("River_1", [(0, 460), (512, 460)])])
    _rep, c = run(tmp_path, b)
    v = c["verge_off_road"]
    assert not v["pass"] and v["value"] == pytest.approx(1.0, abs=0.1)
    w = c["creek_fringe_off_creek"]
    assert not w["pass"] and w["value"] == pytest.approx(1.0, abs=0.1)
    assert c["green_in_dry_grass"]["pass"]              # a creek fringe is meant to be green


def test_steep_paint_on_flat_ground_is_found(tmp_path):
    surf = {"cut_bank": rect(100, 100, 200, 200), "rocky_grass": rect(300, 300, 400, 400)}
    _rep, c = run(tmp_path, bundle(str(tmp_path / "b"), surf))
    assert not c["cut_bank_on_flat"]["pass"] and not c["rocky_grass_on_flat"]["pass"]


def test_new_flags_are_only_what_the_change_brought(tmp_path):
    old = bundle(str(tmp_path / "old"), {"dry_grass_bare": disc(120, 400, 9)})
    new = bundle(str(tmp_path / "new"), {"dry_grass_bare": disc(120, 400, 9), "cut_bank": rect(100, 100, 200, 200)})
    rep = pv.run_preview(new, against=old, out_dir=str(tmp_path / "pv"), log=lambda *a: None)
    ids = {f["id"]: f["why"] for f in rep["zones"][0]["new_flags"]}
    assert ids["cut_bank_on_flat"] == "new"
    assert "discs_rectangles" not in ids or ids["discs_rectangles"] == "worse"
    rep = pv.run_preview(old, against=old, out_dir=str(tmp_path / "pv2"), log=lambda *a: None)
    z = rep["zones"][0]
    assert any(not c["pass"] for c in z["checks"]) and z["new_flags"] == []
    ck = [{"id": "x", "title": "t", "value": 14, "threshold": 1, "unit": "u", "pass": False}]
    assert pv.new_flags(ck, {"x": {"value": 10, "pass": False}}) == []
    assert pv.new_flags(ck, {"x": {"value": 9, "pass": False}})[0]["why"] == "worse"
