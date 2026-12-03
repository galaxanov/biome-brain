"""Load and validate a profile YAML into typed objects, compiling every `when:`.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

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
        ))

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
    )
    _validate(prof)
    return prof


def _validate(prof: Profile) -> None:
    keys = [b.key for b in prof.biomes]
    if len(keys) != len(set(keys)):
        raise ProfileError("duplicate biome keys")
    if prof.fallback_biome not in keys:
        raise ProfileError(f"fallback biome {prof.fallback_biome!r} not in biomes {keys}")
    # Weights should be non-increasing so 'weight-primary' == 'declaration-order' (decision 3).
    ws = [b.weight for b in prof.biomes]
    if any(a < b for a, b in zip(ws, ws[1:])):
        warnings.warn(
            f"[{prof.name}] biome weights are not non-increasing {ws}; "
            "weight-primary arbitration may diverge from declaration order.")
