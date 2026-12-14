"""Map-wide budgets, recorded and replayed.

Some rules thin a whole map to a budget: at most SCRUB_MAX_BUSHES bushes
(features.scrub_instances widens the spacing by one factor), the open ground's
share of them (features._open_ground_capped), RIVER_ROCK_MAX boulders
(roadlayer.river_rocks) and the forest density factor that fits the tree total
(enfusion.forest_density_scale). A window of the map (a look tile) holds a part
of the demand, so it would thin less, or not at all, and look denser than the
same ground in the map.

A build records the factors it used (USED, written to report.json "budget");
a build of a window with `run --budget-from <map bundle>` replays the map's
factors (REPLAY) instead of computing its own, so its bushes, rocks and forests
are as dense as the map's. A factor not replayed is computed as before.
"""
from __future__ import annotations

import json
import os

USED: dict = {}
REPLAY: dict = {}


def record(key: str, value) -> None:
    USED[key] = value


def replay(key: str):
    return REPLAY.get(key)


def load_replay(bundle_dir: str) -> dict:
    """The factors a built map bundle recorded (report.json "budget"), set to
    be replayed. {} when the bundle has none (built before they were kept)."""
    REPLAY.clear()
    try:
        with open(os.path.join(bundle_dir, "report.json"), encoding="utf-8") as f:
            got = json.load(f).get("budget") or {}
    except (OSError, ValueError):
        got = {}
    REPLAY.update({k: v for k, v in got.items() if v is not None})
    return dict(REPLAY)
