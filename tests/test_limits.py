"""Count limits: off by default, on with output.limits; the totals of a bundle."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest

from biome_brain import counts, limits, objects
from biome_brain.objectrows import ObjectRows, concat_rows, read_object_csv
from biome_brain.profile import ProfileError, load_profile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_PROFILE = """\
profile: t
sources: {}
biomes:
  annual_grassland: {kind: grass, weight: 0.0, when: null}
fallback: {biome: annual_grassland}
output: %s
"""


def _profile(tmp_path, output):
    p = tmp_path / "p.yaml"
    p.write_text(_PROFILE % output)
    return load_profile(str(p))


def test_no_shipped_profile_sets_a_limit():
    for name in sorted(os.listdir(os.path.join(ROOT, "profiles"))):
        if not name.endswith(".yaml"):
            continue
        prof = load_profile(os.path.join(ROOT, "profiles", name))
        assert limits.profile_limits(prof) == {}, name
        assert "scattered_trees" not in prof.output, name
        o = prof.output.get("objects")
        assert not (isinstance(o, dict) and {"building_entity_budget", "handplaced_max"} & set(o))


def test_limits_of_a_profile_are_checked_at_load(tmp_path):
    prof = _profile(tmp_path, "{limits: {fences: 6000, bushes: none, walls: off, sites: 0}}")
    assert limits.profile_limits(prof) == {"fences": 6000, "sites": 0}
    assert limits.object_limits(prof) == {"fences": 6000, "sites": 0}
    assert limits.profile_limits(_profile(tmp_path, "{limits: none}")) == {}
    every = {k: 7 for k in limits.LIMITS}
    assert limits.profile_limits(_profile(tmp_path, "{limits: %s}" % json.dumps(every))) == every
    for bad in ("{limits: {fence: 10}}", "{limits: {fences: -1}}", "{limits: {fences: lots}}",
                "{limits: {fences: 2.5}}", "{limits: {fences: true}}", "{limits: [1]}",
                "{limits: 500}", "{limits: {trees: 0}}", "{limits: {scattered_trees: 0.1}}",
                "{objects: {building_entity_budget: lots}}",
                "{objects: {mapping: {fence: {max: -3}}}}"):
        with pytest.raises(ProfileError):
            _profile(tmp_path, bad)


def test_the_default_mapping_has_no_limit(tmp_path):
    m = objects.resolve_mapping(str(tmp_path))
    assert not any(isinstance(e, dict) and "max" in e for e in m.values())
    assert objects.mapping_limits(m) == {}


def _old_file(tmp_path, snapshot, **edits):
    """The mapping files of a bundle built while the limits were built in."""
    old = objects.default_mapping()
    for key, n in objects._OLD_MAX.items():
        old[key]["max"] = n
    old["_settings"] = {"power_wires": False, "building_entity_budget": 60000,
                        "handplaced_max": 3000}
    if snapshot:
        (tmp_path / "prefab_mapping.defaults.json").write_text(json.dumps(old))
    for key, n in edits.items():
        if key in old:
            old[key]["max"] = n
        else:
            old["_settings"][key] = n
    (tmp_path / objects.MAPPING_FILE).write_text(json.dumps(old))


@pytest.mark.parametrize("snapshot", [True, False])
def test_the_old_built_in_numbers_of_a_bundle_are_no_limit(tmp_path, snapshot):
    _old_file(tmp_path, snapshot)
    assert objects.mapping_limits(objects.resolve_mapping(str(tmp_path))) == {}
    # a number somebody changed stays
    _old_file(tmp_path, snapshot, fence=100, guardrail=0, building_entity_budget=900)
    got = objects.mapping_limits(objects.resolve_mapping(str(tmp_path)))
    assert got == {"fences": 100, "guardrails": 0, "building_entities": 900}


def test_limits_travel_in_the_mapping_file_and_the_profile_wins(tmp_path):
    d = str(tmp_path)
    part = {"limits": {"fences": 50, "sites": 5}}
    objects.write_mapping(objects.resolve_mapping(d, part), os.path.join(d, objects.MAPPING_FILE))
    assert objects.mapping_limits(objects.resolve_mapping(d)) == {"fences": 50, "sites": 5}
    # an edit in the file stays, the profile's keys win over it
    path = os.path.join(d, objects.MAPPING_FILE)
    m = json.load(open(path))
    m["_settings"]["limits"]["walls"] = 9
    json.dump(m, open(path, "w"))
    got = objects.mapping_limits(objects.resolve_mapping(d, part))
    assert got == {"fences": 50, "sites": 5, "walls": 9}
    # dropped from the profile, the profile's are gone and the edit is not
    objects.write_mapping(objects.resolve_mapping(d, part), path)
    assert objects.mapping_limits(objects.resolve_mapping(d, {})) == {"walls": 9}
    m["_settings"]["limits"] = {"walls": "lots"}
    json.dump(m, open(path, "w"))
    with pytest.raises(objects.MappingError, match="walls"):
        objects.resolve_mapping(d)


def test_object_rows_read_like_the_dicts_they_stand_for(tmp_path):
    rng = np.random.default_rng(1)
    rows = [{"prefab": "PB_%d" % (i % 3), "kind": "scrub", "x": float(x), "y": 1.25,
             "z": float(z), "yaw": 33.3, "scale": 0.85}
            for i, (x, z) in enumerate(rng.uniform(0, 999, (50, 2)))]
    col = ObjectRows.from_rows(rows)
    assert col == rows and len(col) == 50 and bool(col) and not ObjectRows()
    assert list(col[:5]) == rows[:5] and col[7] == rows[7]
    assert col.take(col.x > 500) == [r for r in rows if r["x"] > 500]
    assert concat_rows([col[:20], ObjectRows(), col[20:]]) == rows and col[:20] + rows[20:] == rows
    a, b = str(tmp_path / "a.csv"), str(tmp_path / "b.csv")
    objects.write_object_csv(rows, a)
    objects.write_object_csv(col, b)
    assert open(a, "rb").read() == open(b, "rb").read()
    back = read_object_csv(b, "scrub")
    assert back.names == col.names and np.abs(back.xz - col.xz).max() < 0.001
    assert len(read_object_csv(str(tmp_path / "none.csv"))) == 0


def test_the_totals_of_a_bundle(tmp_path):
    (tmp_path / "objects").mkdir()
    (tmp_path / "handoff").mkdir()
    (tmp_path / "manifest.json").write_text(json.dumps({"grid": {"bounds": [0, 0, 2048, 2048]}}))
    (tmp_path / "report.json").write_text("{}")
    house = next(iter(objects.stockmodels.BUILDING_MODELS))
    inside = objects.stockmodels.BUILDING_MODELS[house]["nested"]
    line = '"%s" %.3f 10.000 %.3f 0.000 0 0 1\n'
    (tmp_path / "objects" / "buildings.csv").write_text(line % (house, 1500, 100))
    (tmp_path / "objects" / "scrub.csv").write_text(
        "".join(line % ("PLACEHOLDER_BUSH_A", 1100 + i, 50) for i in range(30))
        + "".join(line % ("PLACEHOLDER_BUSH_A", 10 + i, 1500) for i in range(20)))
    # 20 ha of forest at half density, across two squares: 5,000 trees
    (tmp_path / "handoff" / "vegetation_outlines.txt").write_text(
        "# outlines\nAREA coniferous 3 pine - 0.5\n824 0\n1224 0\n1224 500\n824 500\n")
    t = counts.refresh_totals(str(tmp_path))
    c = t["classes"]
    assert c["scrub"]["count"] == 50 and c["scrub"]["densest"]["count"] == 30
    assert c["scrub"]["densest"]["tile"] == "t1_0" and c["scrub"]["densest"]["x"] == 1024
    assert c["building_entities"]["count"] == inside
    assert c["forest_trees"]["count"] == 5000 and c["forest_areas"]["count"] == 1
    assert c["forest_trees"]["densest"]["count"] == 2500
    assert t["entities"]["count"] == 5000 + 50 + 1 + inside
    assert t["entities"]["densest"]["classes"]["forest_trees"] == 2500
    assert c["scrub"]["per_km2"] == pytest.approx(50 / 4.194304, abs=0.1)
    assert json.load(open(tmp_path / "report.json"))["totals"] == t
    line = counts.summary_line(t)
    assert "no count limits" in line and "\n" not in line and "50 bushes" in line


def test_the_entities_inside_town_models_are_counted():
    from biome_brain import stockmodels
    from biome_brain.handplaced import nested
    for prefab, info in {**stockmodels.TOWN_MODELS, **stockmodels.BUILDING_MODELS}.items():
        assert nested(prefab) == info["nested"]
