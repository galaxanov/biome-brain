"""Shared test setup.

Biome Brain allows one build per PC and keeps that lock in a per-user state
folder (see biome_brain/runlock.py). Tests must never take, read or wait on
the real one: a real build may be running on this machine. So the state
folder is pointed at a temp folder as soon as pytest starts, and each test
gets its own. Child processes started by a test inherit it.
"""

from __future__ import annotations

import os
import tempfile

import pytest

os.environ["BIOME_BRAIN_STATE_DIR"] = tempfile.mkdtemp(prefix="bb-test-state-")
for _k in ("BIOME_BRAIN_RUN_ID", "BIOME_BRAIN_ORIGIN", "BIOME_BRAIN_LABEL"):
    os.environ.pop(_k, None)


@pytest.fixture(autouse=True)
def _own_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BIOME_BRAIN_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture
def holders(tmp_path):
    """Start real processes that hold the build lock (lockhelp.Holders); any
    still running are ended when the test is over."""
    from lockhelp import Holders
    h = Holders(tmp_path)
    try:
        yield h
    finally:
        h.close()


@pytest.fixture(autouse=True)
def _no_surface_lookup(monkeypatch):
    """No test asks OpenStreetMap for the surface of roads (roadsurface.py)."""
    from biome_brain import roadsurface

    def refuse(url, **_kw):
        raise OSError(f"a test asked for {url[:60]}")
    monkeypatch.setattr(roadsurface, "_fetch_json", refuse)
    monkeypatch.setattr(roadsurface, "_overture_rows", refuse)
