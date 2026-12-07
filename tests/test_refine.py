"""Profile `refine:` rules: terrain re-classing after land cover."""

from __future__ import annotations

import numpy as np
import pytest

from biome_brain.profile import ProfileError, load_profile
from biome_brain.refine import apply_refine

PROFILE = """
profile: t
biomes:
  redwood: {kind: forest, when: null}
  mixed:   {kind: forest, when: null}
  grass:   {kind: grass, when: null}
fallback: {biome: grass}
refine:
  - to: redwood
    from: [mixed]
    when: "tpi_canyon < -15"
    min_m2: 100
"""


def _profile(tmp_path, text=PROFILE):
    p = tmp_path / "p.yaml"
    p.write_text(text)
    return load_profile(str(p))


def test_canyon_floor_in_mixed_becomes_redwood_but_grass_stays(tmp_path):
    prof = _profile(tmp_path)
    code = {b.key: b.code for b in prof.biomes}
    bid = np.full((60, 60), code["mixed"], np.uint8)
    bid[:, 40:] = code["grass"]
    tpi = np.zeros((60, 60))
    tpi[20:40, 10:50] = -30.0                       # a canyon across mixed and grass
    tpi[5, 5] = -30.0                               # one stray cell
    out, moved = apply_refine(bid, {"tpi_canyon": tpi}, prof.biomes, prof.refine)
    assert (out[20:40, 12:38] == code["redwood"]).all()
    assert (out[:, 40:] == code["grass"]).all()     # not a source biome
    assert out[5, 5] == code["mixed"]               # speckle opened away
    assert moved["redwood"] == int((out == code["redwood"]).sum())


def test_patches_under_min_area_stay(tmp_path):
    prof = _profile(tmp_path)
    code = {b.key: b.code for b in prof.biomes}
    bid = np.full((40, 40), code["mixed"], np.uint8)
    tpi = np.zeros((40, 40))
    tpi[5:13, 5:13] = -30.0                         # 64 m2 < 100
    out, _ = apply_refine(bid, {"tpi_canyon": tpi}, prof.biomes, prof.refine)
    assert (out == code["mixed"]).all()


def test_refine_names_must_be_biomes(tmp_path):
    with pytest.raises(ProfileError, match="unknown biome"):
        _profile(tmp_path, PROFILE.replace("from: [mixed]", "from: [oak]"))
    with pytest.raises(ProfileError, match="when"):
        _profile(tmp_path, PROFILE.replace('"tpi_canyon < -15"', '"foo < 1"'))


def test_big_sur_moves_canyons_to_redwood():
    prof = load_profile("profiles/big-sur.yaml")
    assert prof.refine and prof.refine[0].to == "redwood"
    assert "montane_hardwood_conifer" in prof.refine[0].sources
