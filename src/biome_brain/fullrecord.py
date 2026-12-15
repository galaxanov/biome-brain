"""What a `run-full` made its masks from, so `bundle-full` can tell old ones.

`bundle-full` builds the whole map on the masks in `<out>/<profile>_full`. It
used to look only whether the files were there, so a bundle made after an edit
to the profile or an update of Biome Brain silently stood on the old biome map.
`run-full` now leaves `run_full.json` beside the masks: whether it finished,
how many tiles it made, and a short hash per profile section and of the code
that makes the masks.
"""

from __future__ import annotations

import hashlib
import json
import os

RECORD = "run_full.json"
# the profile sections the masks are made from (`output` only by its splines)
SECTIONS = ("aoi", "tiling", "sources", "terrain", "exclude", "biomes", "fallback",
            "refine", "geometry")
# `sources` entries the masks do not read, or that do not change what is read
_NOT_READ = {"imagery": ("satmap_file", "satmap_m_per_px", "satmap_max_px", "satmap_grade",
                         "cache_dir"),
             "osm": ("cache_dir", "cache_days")}
# the modules whose code decides a mask cell
_CODE = ("tiling", "terrain", "landcover", "refine", "density", "zones", "imagery", "calveg",
         "exclude", "roadshape", "osm", "worldcover", "conditions", "resample")


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def _settings(profile) -> dict:
    raw = profile.raw
    out = {}
    for name in SECTIONS:
        val = raw.get(name)
        if name == "sources":
            val = {k: ({a: b for a, b in v.items() if a not in _NOT_READ.get(k, ())}
                       if isinstance(v, dict) else v) for k, v in (val or {}).items()}
        # the order of the biomes is their priority; elsewhere order says nothing
        out[name] = _hash(json.dumps(val or None, sort_keys=name != "biomes", default=str))
    out["output.splines"] = _hash(json.dumps((profile.output or {}).get("splines") or None,
                                             sort_keys=True, default=str))
    out["output.road_shape"] = _hash(json.dumps((profile.output or {}).get("road_shape"),
                                                sort_keys=True, default=str))
    return out


def _code() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    text = []
    for m in _CODE:
        with open(os.path.join(here, m + ".py"), encoding="utf-8") as f:
            text.append(f.read())                     # text mode: line endings do not count
    return _hash("\0".join(text))


def write(full_dir: str, profile, *, tiles: int, of: int, finished: bool) -> None:
    """Called before the first tile (finished=False: a run that is cut short
    leaves that) and after the last."""
    path = os.path.join(full_dir, RECORD)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"finished": finished, "tiles": tiles, "of_tiles": of,
                   "settings": _settings(profile), "code": _code()}, f, indent=2)
    os.replace(path + ".tmp", path)


def check(full_dir: str, profile) -> tuple[str | None, list[str]]:
    """(why the masks cannot be used or None, what is doubtful about them)."""
    try:
        with open(os.path.join(full_dir, RECORD), encoding="utf-8") as f:
            rec = json.load(f)
    except FileNotFoundError:
        return None, ["nothing says what they were made from (an older Biome Brain made them)"]
    except (OSError, ValueError) as e:
        return None, [f"{RECORD} cannot be read ({e})"]
    if not rec.get("finished"):
        return "the run-full that made them did not finish", []
    doubts = []
    if rec.get("tiles", 0) < rec.get("of_tiles", 0):
        doubts.append(f"only {rec['tiles']} of {rec['of_tiles']} tiles were made (--limit-tiles): "
                      "the rest of the map is empty")
    was, now = rec.get("settings") or {}, _settings(profile)
    changed = [k for k in now if was.get(k) != now[k]]
    if changed:
        doubts.append("the profile changed since: " + ", ".join(changed))
    if rec.get("code") != _code():
        doubts.append("the Biome Brain code that makes them changed since")
    return None, doubts
