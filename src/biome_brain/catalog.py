"""Profile catalog — discover the bundled presets.

Lets a human or an agent list every profile YAML in a directory and see, for
each, what it is and what it needs, without opening and reading the files.

    biome-brain profiles              # human table
    biome-brain profiles --json       # machine-readable (for agents)
"""

from __future__ import annotations

import glob
import json
import os
from dataclasses import asdict, dataclass

from .profile import load_profile


@dataclass
class ProfileInfo:
    name: str
    path: str
    title: str          # first header comment line, trimmed
    biomes: int
    species: int
    needs_calveg: bool   # any biome claims a CALVEG code -> needs the CALVEG layer
    fetch_ready: bool    # True = runs in Fetch mode / with just a DEM (no CALVEG)


def _title(path: str) -> str:
    """First non-empty header comment line, without the leading '# '."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                if s.startswith("#"):
                    return s.lstrip("# ").strip()
                return ""  # hit real YAML before any comment
    except OSError:
        pass
    return ""


def profile_info(path: str) -> ProfileInfo:
    prof = load_profile(path)
    needs_calveg = any(
        (b.claims or {}).get("calveg") for b in prof.biomes
    )
    return ProfileInfo(
        name=prof.name,
        path=os.path.abspath(path),
        title=_title(path),
        biomes=len(prof.biomes),
        species=len(prof.species),
        needs_calveg=needs_calveg,
        fetch_ready=not needs_calveg,
    )


def list_profiles(profiles_dir: str = "profiles") -> list[ProfileInfo]:
    """Every *.yaml in profiles_dir that loads as a profile, sorted by name.

    A file that fails to load is skipped (not every YAML in the dir has to be a
    profile). Callers that need to surface load errors should load directly.
    """
    out: list[ProfileInfo] = []
    for path in sorted(glob.glob(os.path.join(profiles_dir, "*.yaml"))):
        try:
            out.append(profile_info(path))
        except Exception:
            continue
    out.sort(key=lambda p: p.name)
    return out


def print_catalog(infos: list[ProfileInfo]) -> None:
    if not infos:
        print("no profiles found")
        return
    wname = max(len(p.name) for p in infos)
    print(f"{'PROFILE':<{wname}}  MODE         BIOMES  TITLE")
    for p in infos:
        mode = "fetch-ready" if p.fetch_ready else "needs CALVEG"
        print(f"{p.name:<{wname}}  {mode:<11}  {p.biomes:>6}  {p.title}")
    print()
    print(f"{len(infos)} profiles. "
          "fetch-ready = runs in Fetch mode or with just a DEM (no CALVEG layer).")


def catalog_json(infos: list[ProfileInfo]) -> str:
    return json.dumps([asdict(p) for p in infos], indent=2)
