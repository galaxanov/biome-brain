"""A bush budget too thin for a big map's scrub goes beside its roads."""

from __future__ import annotations

import types

import numpy as np

from biome_brain import features as F


def _fill(road=True, n=1000, count=400):
    area = types.SimpleNamespace(rows=n, cols=n, cell_m=2.0)
    reg = {"dem": np.zeros((n, n), "float32")}
    if road:
        reg["road_bed"] = np.zeros((n, n), bool)
        reg["road_bed"][:, 500:503] = True               # x = 1000 m
    return F.scrub_instances(np.ones((n, n), np.uint8), None, area, reg, {1: "chaparral"},
                             max_count=count)


def test_a_thin_budget_fills_the_scrub_beside_the_road():
    rows = _fill()
    assert len(rows) == 400                              # the cap holds, and is used
    off = np.abs(np.array([r["x"] for r in rows]) - 1003)
    assert off.max() < 150 and len(_fill(count=800)) == 800
    # at the spacing SCRUB_WIDEN_MAX allows (5.5 m x 4): one per 484 m2
    strip = [r for r in rows if abs(r["x"] - 1003) < 30]
    assert 0.6 < len(strip) * 484 / (60 * 2000) < 1.4


def test_no_road_or_a_budget_that_is_enough_thins_evenly_as_before(monkeypatch):
    x = np.array([r["x"] for r in _fill(road=False)])
    assert x.min() < 200 and x.max() > 1800
    many = _fill(count=20_000)                           # widened 2.6 times: under the limit
    monkeypatch.setattr(F, "SCRUB_WIDEN_MAX", 1e9)       # the old rule
    plain = _fill(count=20_000)
    assert [(r["x"], r["z"]) for r in many] == [(r["x"], r["z"]) for r in plain]
