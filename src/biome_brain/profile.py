"""Load and validate a profile YAML into typed objects, compiling every `when:`.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import os

import sys
import warnings
from dataclasses import dataclass, field

from .conditions import PHASE1_RASTERS, CompiledWhen, compile_when


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Biome:
    key: str
    kind: str                 # forest | scrub | grass | water_edge | rock
    code: int                 # 1..N by declaration order (0 = ocean/none)
    weight: float
    when: str | None
    when_compiled: CompiledWhen | None
    mix: tuple = ()
    color: tuple = ()         # [r,g,b] preview color; falls back to export default
    # Phase 2 land-cover precedence (empty in a terrain-only profile):
    claims: dict = field(default_factory=dict)       # definite: {"calveg": ["RDW"]}
    candidates: dict = field(default_factory=dict)    # possible: {"calveg": [..], "osm": [..]}

    def claim_codes(self, source: str) -> list:
        return list((self.claims or {}).get(source, []) or [])

    def candidate_codes(self, source: str) -> list:
        return list((self.candidates or {}).get(source, []) or [])


@dataclass(frozen=True)
class RefineRule:
    """Move part of some biomes to another where a terrain rule holds, after
    land cover is placed (a CALVEG claim included): e.g. redwood down the
    canyon floors inside mapped hardwood-conifer."""
    to: str
    sources: tuple            # biome keys it may take ground from
    when: str
    when_compiled: CompiledWhen
    min_m2: float = 2000.0    # smaller patches stay as they were


@dataclass
class Profile:
    name: str
    area: dict
    terrain: dict
    sources: dict
    species: dict
    biomes: tuple
    fallback_biome: str
    geometry: dict
    output: dict
    raw: dict = field(default_factory=dict)
    refine: tuple = ()        # RefineRule, applied in order
    source_path: str | None = None   # the YAML file it was loaded from

    @property
    def fallback_code(self) -> int:
        for b in self.biomes:
            if b.key == self.fallback_biome:
                return b.code
        raise ProfileError(f"fallback biome {self.fallback_biome!r} not declared")

    @property
    def biome_by_code(self) -> dict:
        return {b.code: b for b in self.biomes}

    @property
    def dem_path(self) -> str | None:
        return (self.sources.get("dem", {}) or {}).get("path") or self.area.get("window")


def load_profile(path: str, allowed: frozenset = PHASE1_RASTERS) -> Profile:
    import yaml
    with open(path) as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict) or "biomes" not in raw:
        raise ProfileError(f"{path}: not a valid profile (no 'biomes')")

    biomes = []
    for i, (key, spec) in enumerate(raw["biomes"].items(), start=1):
        spec = spec or {}
        when = spec.get("when")
        try:
            compiled = compile_when(when, allowed)
        except Exception as e:
            raise ProfileError(f"biome {key!r} when: {e}") from e
        biomes.append(Biome(
            key=key, kind=spec.get("kind", "forest"), code=i,
            weight=float(spec.get("weight", 0.0)), when=when,
            when_compiled=compiled, mix=tuple(spec.get("mix", []) or ()),
            color=tuple(spec.get("color", []) or ()),
            claims=dict(spec.get("claims", {}) or {}),
            candidates=dict(spec.get("candidates", {}) or {}),
        ))

    refine = []
    for i, spec in enumerate(raw.get("refine", []) or []):
        spec = spec or {}
        try:
            compiled = compile_when(spec.get("when"), allowed)
        except Exception as e:
            raise ProfileError(f"refine[{i}] when: {e}") from e
        if compiled is None:
            raise ProfileError(f"refine[{i}] needs a when:")
        refine.append(RefineRule(
            to=spec.get("to"), sources=tuple(spec.get("from", []) or ()),
            when=spec["when"], when_compiled=compiled,
            min_m2=float(spec.get("min_m2", 2000.0))))

    fallback = (raw.get("fallback", {}) or {}).get("biome")
    prof = Profile(
        name=raw.get("profile", "unnamed"),
        area=raw.get("area", {}) or {},
        terrain=raw.get("terrain", {}) or {},
        sources=raw.get("sources", {}) or {},
        species=raw.get("species", {}) or {},
        biomes=tuple(biomes),
        fallback_biome=fallback,
        geometry=raw.get("geometry", {}) or {},
        output=raw.get("output", {}) or {},
        raw=raw,
        refine=tuple(refine),
        source_path=os.path.abspath(path),
    )
    _validate(prof)
    return prof


def scattered_count(value) -> float:
    """A scattered-tree number (output.scattered_trees, --scattered) as a
    float, or ValueError saying what is wrong with it. It is a count of trees:
    0 or more, finite, and not a share between 0 and 1 (0.1 would be a tenth
    of one tree, not a tenth of the map's trees)."""
    import math
    bad = f"must be a number of trees, 0 or more (got {value!r})"
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(bad)
    try:                                # text: the command line, or YAML's 1e6
        n = float(value)
    except ValueError:
        raise ValueError(bad) from None
    if not math.isfinite(n) or n < 0:
        raise ValueError(bad)
    if 0 < n < 1:
        raise ValueError(f"is a count of trees, not a share of the total (got {value!r}): "
                         "write the number of trees, for example 120000")
    return n


DUNE_FIELD_RELIEF_M = 0.30     # output.dune_fields default: ground this rough is dune
DUNE_FIELD_MAX_ELEV_M = 25.0   # ...and below this height


def dune_fields(output) -> list:
    """output.dune_fields: hand-drawn dune fields mapped as grassland (Point
    Sur's old dunes west of Highway 1). A list of
    {name, polygon: [[e, n], ...] in the profile's CRS, relief_m, max_elev_m}:
    the grass inside the polygon below max_elev_m whose ground is that rough
    (enfusion.dune_field_masks) is painted as dune, bare sand and wet swale;
    relief_m 0 takes all of it (a sand flat). Returns the parsed list ([] when
    unset); ValueError says what is wrong."""
    import math
    raw = output.get("dune_fields") if isinstance(output, dict) else None
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("must be a list of {name, polygon: [[e, n], ...]}")
    out = []
    for i, f in enumerate(raw):
        if not isinstance(f, dict) or "polygon" not in f:
            raise ValueError(f"[{i}] needs polygon: [[e, n], ...]")
        pts = f["polygon"]
        try:
            pts = [(float(p[0]), float(p[1])) for p in pts]
        except (TypeError, ValueError, IndexError, KeyError):
            raise ValueError(f"[{i}] polygon must be [[e, n], ...] pairs of numbers") from None
        if len(pts) < 3 or not all(math.isfinite(v) for p in pts for v in p):
            raise ValueError(f"[{i}] polygon needs 3 or more finite [e, n] points")
        field = {"name": str(f.get("name", f"dune_field_{i}")), "polygon": pts}
        for key, default in (("relief_m", DUNE_FIELD_RELIEF_M),
                             ("max_elev_m", DUNE_FIELD_MAX_ELEV_M)):
            v = f.get(key, default)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                    or (key == "relief_m" and v < 0):
                raise ValueError(f"[{i}] {key} must be a number{' of 0 or more' if key == 'relief_m' else ''} (got {v!r})")
            field[key] = float(v)
        out.append(field)
    return out


def _check_scrub_gate(name: str, img: dict) -> None:
    """sources.imagery.open_lidar (a bool) and the gate's limits (finite
    numbers: open_shrub_max 0..1, open_chm_max_m and open_shrub_min_m 0 or
    more), checked at load, not after the NDVI download of a long build."""
    import math
    v = img.get("open_lidar")
    if v is not None and not isinstance(v, bool):
        raise ProfileError(f"[{name}] sources.imagery.open_lidar: true or false, not {v!r}")
    for key, top in (("open_chm_max_m", None), ("open_shrub_min_m", None),
                     ("open_shrub_max", 1.0)):
        v = img.get(key)
        if v is None:
            continue
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        if not ok or v < 0 or (top is not None and v > top):
            rng = f"0..{top:g}" if top is not None else "a number, 0 or more"
            raise ProfileError(f"[{name}] sources.imagery.{key}: {rng}, not {v!r}")


def _validate(prof: Profile) -> None:
    keys = [b.key for b in prof.biomes]
    if len(keys) != len(set(keys)):
        raise ProfileError("duplicate biome keys")
    if prof.fallback_biome not in keys:
        raise ProfileError(f"fallback biome {prof.fallback_biome!r} not in biomes {keys}")
    for i, r in enumerate(prof.refine):
        for k in (r.to, *r.sources):
            if k not in keys:
                raise ProfileError(f"refine[{i}]: unknown biome {k!r} (biomes: {keys})")
        if not r.sources:
            raise ProfileError(f"refine[{i}] needs from: [biome, ...]")
    # output.limits and the count limits of output.objects (limits.py): off
    # unless set, and a wrong value stops the load
    from .limits import check_profile_limits, is_none_word
    try:
        check_profile_limits(prof.output)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    # output.scattered_trees: how many of the map's trees may stand outside the
    # mapped forests (enfusion.scattered_budget). A count, not a share.
    n = prof.output.get("scattered_trees") if isinstance(prof.output, dict) else None
    if n is not None and not is_none_word(n):
        try:
            scattered_count(n)
        except ValueError as e:
            raise ProfileError(f"output.scattered_trees {e}") from None
    from .enfusion import trees_per_crown
    try:
        trees_per_crown(prof.output)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    try:
        dune_fields(prof.output)
    except ValueError as e:
        raise ProfileError(f"output.dune_fields {e}") from None
    # output.town_green: town ground, trees and garden shrubs (towngreen.py)
    from .towngreen import town_settings
    try:
        town_settings(prof.output)
    except ValueError as e:
        raise ProfileError(f"output.town_green {e}") from None
    from .brush import brush_settings
    try:
        brush_settings(prof.output)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] output.brush: {e}") from None
    # output.shoreline (shoreline.py), output.beach and
    # terrain.ocean.sea_to_zero_m (beach.py)
    from .shoreline import shoreline_settings
    try:
        shoreline_settings(prof.output)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] output.shoreline: {e}") from None
    from .beach import beach_settings, sea_to_zero_m
    try:
        beach_settings(prof.output)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] output.beach: {e}") from None
    try:
        sea_to_zero_m(prof.raw)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    # sources.imagery.satmap_grade: checked at load, not after a long build
    img = prof.sources.get("imagery") if isinstance(prof.sources, dict) else None
    if isinstance(img, dict) and img.get("satmap_grade"):
        from .imagery import satmap_grade_settings
        try:
            g = satmap_grade_settings(img)
        except (TypeError, ValueError) as e:
            raise ProfileError(f"[{prof.name}] {e}") from None
        for k in (g or {}).get("biomes") or ():
            if k not in keys:
                raise ProfileError(f"[{prof.name}] sources.imagery.satmap_grade.biomes: "
                                   f"unknown biome {k!r} (biomes: {keys})")
    # output.season (season.py); an old satmap_grade becomes one, with a note
    from .season import from_old_grade, season_settings
    try:
        note = from_old_grade(prof)
        season_settings(prof.output if isinstance(prof.output, dict) else None)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    if note:
        print(f"  note   : [{prof.name}] {note}", file=sys.stderr)
    # sources.imagery lidar gate of the scrub openings (imagery.open_scrub_lidar_kwargs)
    if isinstance(img, dict):
        _check_scrub_gate(prof.name, img)
    # Weights should be non-increasing so 'weight-primary' == 'declaration-order' (decision 3).
    ws = [b.weight for b in prof.biomes]
    if any(a < b for a, b in zip(ws, ws[1:])):
        warnings.warn(
            f"[{prof.name}] biome weights are not non-increasing {ws}; "
            "weight-primary arbitration may diverge from declaration order.")
    # Lint: a CALVEG claim code is definite, so it may appear in only one claims list.
    seen: dict[str, str] = {}
    for b in prof.biomes:
        for code in b.claim_codes("calveg"):
            if code in seen:
                raise ProfileError(
                    f"[{prof.name}] CALVEG claim {code!r} is in two biomes: "
                    f"{seen[code]!r} and {b.key!r} (a claim must be unique)")
            seen[code] = b.key
    # output.headlands and output.objects.outcrops: a bad zone or cap stops the
    # load, not the object step at the end of a long build
    from .headland import headland_zones
    from .outcrops import check_outcrop_setting
    from .overhead import enabled as _lidar_power_lines
    try:
        headland_zones(prof.output if isinstance(prof.output, dict) else None)
        check_outcrop_setting(prof.output)
        _lidar_power_lines(prof)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    # output.objects.handplaced_max / placements: checked here, not at the end
    # of a long build
    from .handplaced import check_handplaced_settings
    try:
        check_handplaced_settings(prof.output if isinstance(prof.output, dict) else None)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    # sources.roads.drawn: roads drawn by hand (roads.drawn_roads)
    if isinstance(prof.sources.get("roads"), dict) and prof.sources["roads"].get("drawn"):
        from .roads import drawn_roads
        try:
            drawn_roads(prof.sources["roads"])
        except ValueError as e:
            raise ProfileError(f"[{prof.name}] {e}") from None
    # output.road_shape: the roads' line, bed and joins (roadshape)
    if isinstance(prof.output, dict) and "road_shape" in prof.output:
        from .roadshape import settings as road_shape
        try:
            road_shape(prof.output)
        except ValueError as e:
            raise ProfileError(f"[{prof.name}] {e}") from None
    # output.road_stripes: the painted lines of the main roads (roadlayer)
    if isinstance(prof.output, dict) and "road_stripes" in prof.output:
        from .roadlayer import road_stripes
        try:
            road_stripes(prof.output.get("road_stripes"))
        except ValueError as e:
            raise ProfileError(f"[{prof.name}] {e}") from None
    # output.environment / output.weather / output.swell_from_deg: a wrong value
    # should stop the load, not the end of a long build
    from .manifest import air_block
    from .ocean import swell_setting
    try:
        air_block(prof.output if isinstance(prof.output, dict) else None)
        swell_setting(prof.output if isinstance(prof.output, dict) else None)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
    # output.verge / cut_bank / creek_fringe: the late edge paint
    # and output.lush_canyons
    from .groundedges import validate_edges
    from .lushcanyon import validate as validate_lush
    try:
        validate_edges(prof.output if isinstance(prof.output, dict) else None)
        validate_lush(prof.output if isinstance(prof.output, dict) else None)
    except ValueError as e:
        raise ProfileError(f"[{prof.name}] {e}") from None
