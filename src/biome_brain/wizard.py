"""Interactive terminal wizard — walks a human through a run.

HUMANS ONLY. It asks plain questions ("Do you have CALVEG data?") and runs the
right command. It refuses to start when stdin is not a TTY, so an AI agent or a
script never blocks on a prompt — agents use `doctor --json` + explicit commands
instead (see docs/AI_CONTROL.md).
"""

from __future__ import annotations

import glob
import os
import sys

from .doctor import inventory, print_report


def _ask(q: str, default: str | None = None) -> str:
    sfx = f" [{default}]" if default else ""
    try:
        a = input(f"  > {q}{sfx}: ").strip()
    except EOFError:
        return default or ""
    return a or (default or "")


def _yn(q: str, default: bool = True) -> bool:
    d = "Y/n" if default else "y/N"
    a = _ask(f"{q} ({d})").lower()
    if not a:
        return default
    return a.startswith("y")


def run_wizard(default_profile: str = "profiles/big-sur.yaml", out_root: str = "out",
               locked=None) -> int:
    """`locked` is runlock.locked_run when the CLI calls this: each build then
    runs as the one build of this PC. Without it (Python API) no lock is used."""
    from .profile import load_profile

    if not sys.stdin.isatty():
        print("wizard is interactive and needs a terminal. For automation use:\n"
              "  biome-brain doctor <profile> --json     # machine-readable state\n"
              "  biome-brain run-full <profile>          # non-interactive run")
        return 2

    if locked is not None:
        # Say so before the questions, not after them.
        from . import runlock
        if runlock.probe():
            return runlock.refuse()
    else:
        def locked(_kind, _label, fn, **_fields):
            return fn()

    print("Biome Brain setup wizard\n" + "-" * 34)

    # 1) pick a profile
    profiles = sorted(glob.glob("profiles/*.yaml"))
    if profiles:
        print("  profiles found:", ", ".join(os.path.basename(p) for p in profiles))
    pth = _ask("Which profile?", default_profile if os.path.exists(default_profile)
               else (profiles[0] if profiles else default_profile))
    if not os.path.exists(pth):
        print(f"  ! profile not found: {pth}")
        return 1
    profile = load_profile(pth)

    # 2) inventory + show it
    print()
    rep = inventory(profile, out_root=out_root)
    print_report(rep)
    print()

    # 3) walk the gaps conversationally
    C = rep["checks"]
    if not C["calveg"]["present"]:
        if _yn("CALVEG (USFS EVeg) is the primary species source. Do you have it?", default=False):
            p = _ask("Path to the CALVEG .gdb / .shp")
            if p and os.path.exists(os.path.expanduser(p)):
                print(f"  ok. Add this to the profile:\n    sources.calveg.path: {p}")
            else:
                print("  ! not found; leaving CALVEG unset.")
        else:
            print("  ok. Without CALVEG the map uses OSM + terrain rules only (coarser).")

    if not C["imagery"]["enabled"]:
        if _yn("Enable NAIP satellite (presence + density refine)? Needs internet.", default=False):
            print("  ok. Set sources.imagery.enabled: true in the profile.")

    # OSM: roads/water/buildings carve vegetation. On = more realistic, slower
    # first run (Overpass fetch); off = CALVEG + terrain only, fast.
    use_osm = _yn("Include OSM (roads, water, buildings carve vegetation)? "
                  "Slower on the first run", default=True)

    # 4) choose what to build. Offer the small WINDOW test first (fast, ~1 min),
    # so a first manual test is quick before the ~12 min full 1 m map.
    has_full = C["dem_tiles"]["present"] and C["aoi"]["present"]
    has_win = C["dem_window"]["present"]
    win_dem = C["dem_window"].get("path")
    print()

    if has_win and _yn(f"Quick WINDOW test first on {os.path.basename(win_dem)} "
                       f"(fast, recommended)?", default=True):
        from .pipeline import run_pipeline
        out_abs = os.path.abspath(out_root)
        rc = locked("run", f"Small map: {profile.name}",
                    lambda: run_pipeline(profile, dem_path=win_dem, out_root=out_root,
                                         debug=True, use_osm=use_osm),
                    profile=profile.name, out_dir=os.path.join(out_abs, profile.name))
        print(f"\n  window test -> {out_root}/{profile.name}/preview.png")
        if rc != 0 or not has_full:
            return rc
        if not _yn("Window test done. Build the FULL 1 m map now too?", default=False):
            return rc

    if has_full and _yn(f"Build the FULL 1 m map now? ({C['aoi'].get('hint','')})", default=True):
        from .tiling import run_full
        return locked("run_full", f"Big map: {profile.name}",
                      lambda: run_full(profile, out_root=out_root, debug=True, use_osm=use_osm),
                      profile=profile.name,
                      out_dir=os.path.join(os.path.abspath(out_root), profile.name + "_full"))

    print(f"\n  nothing built. Suggested next step:\n    {rep.get('next_command') or '(none)'}")
    return 0
