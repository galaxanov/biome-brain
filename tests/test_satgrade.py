"""The old season grade (sources.imagery.satmap_grade): still checked, read as
output.season: summer, and in no shipped profile. Seasons: test_season.py."""
import os

import pytest

from biome_brain import imagery as I

PROFILES = os.path.join(os.path.dirname(__file__), "..", "profiles")


def _cfg(**kw):
    return I.satmap_grade_settings({"satmap_grade": {"season": "summer", **kw}})


def test_settings_off_unless_asked():
    assert I.satmap_grade_settings(None) is None
    assert I.satmap_grade_settings({}) is None
    assert I.satmap_grade_settings({"satmap_grade": False}) is None
    assert I.satmap_grade_settings({"satmap_grade": {"enabled": False}}) is None
    assert I.satmap_grade_settings({"satmap_grade": {"strength": 0}}) is None
    on = I.satmap_grade_settings({"satmap_grade": True})
    assert on["ratio"] == I.SATGRADE_SEASONS["summer"]
    assert on["strength"] == I.SATGRADE_STRENGTH and on["ndvi"] == I.SATGRADE_NDVI
    assert on["bare_ndvi"] == I.SATGRADE_BARE_NDVI
    c = _cfg(strength=0.5, ratio=[1, 0.9, 0.6], ndvi=[0.05, 0.25], biomes=["grass"])
    assert c["ratio"] == (1.0, 0.9, 0.6) and c["strength"] == 0.5
    assert c["ndvi"] == (0.05, 0.25) and c["biomes"] == ["grass"]


@pytest.mark.parametrize("bad", [{"season": "monsoon"}, {"strength": 1.5},
                                 {"ratio": [1, 0.8]}, {"ndvi": [0.3, 0.1]},
                                 {"bare_ndvi": [-0.1, 0.0]}, {"bare_ndvi": [0.2, 0.0]}, "gold",
                                 {"strength": None}, {"ndvi": 0.1}, {"bare_ndvi": None},
                                 {"ratio": 1}, {"strength": [0.5]}])
def test_settings_refuse_bad_values(bad):
    with pytest.raises(ValueError):
        I.satmap_grade_settings({"satmap_grade": bad})


def test_no_shipped_profile_has_the_old_grade():
    from biome_brain.profile import load_profile
    from biome_brain.season import SATELLITE, season_settings
    for name in os.listdir(PROFILES):
        if name.endswith(".yaml"):
            p = load_profile(os.path.join(PROFILES, name))
            assert I.satmap_grade_settings(p.sources.get("imagery")) is None, p.name
            assert season_settings(p.output)["name"] == SATELLITE, p.name


OLD = "    satmap_grade: {season: summer, strength: 0.7}\n"


def _with_grade(tmp_path, grade=OLD, season=None):
    """point-sur-20k as it was before the season option."""
    src = open(os.path.join(PROFILES, "point-sur-20k.yaml"), encoding="utf-8").read()
    at = "    cache_dir: data/point-sur/naip_cache\n"
    assert src.count(at) == 1 and src.count("  season: satellite\n") == 1
    src = src.replace(at, grade + at).replace("  season: satellite\n", f"  season: {season}\n" if season else "")
    f = tmp_path / "p.yaml"
    f.write_text(src, encoding="utf-8")
    return str(f)


def test_an_old_profile_loads_and_is_read_as_the_summer_season(tmp_path, capsys):
    from biome_brain.profile import load_profile
    p = load_profile(_with_grade(tmp_path))
    assert p.output["season"] == {"name": "summer", "strength": 0.7, "weather": False}
    out = capsys.readouterr()
    assert "now output.season" in out.err and "satmap_grade" in out.err and not out.out
    # a season of its own wins, with a note too
    p = load_profile(_with_grade(tmp_path, season="satellite"))
    assert p.output["season"] == "satellite" and "no longer used" in capsys.readouterr().err
    # a grade that was off says nothing
    p = load_profile(_with_grade(tmp_path, grade="    satmap_grade: {enabled: false}\n"))
    assert "season" not in p.output and not capsys.readouterr().err


def test_profile_load_refuses_a_bad_grade(tmp_path):
    from biome_brain.profile import load_profile, ProfileError
    for new in ("satmap_grade: {season: winter}",
                "satmap_grade: {biomes: [no_such_biome]}",
                "satmap_grade: {strength: null}",          # a wrong type: a message, not a traceback
                "satmap_grade: {ndvi: 0.1}"):
        with pytest.raises(ProfileError):
            load_profile(_with_grade(tmp_path, grade=f"    {new}\n"))
