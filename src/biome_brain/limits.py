"""Count limits: how many objects of each kind a build may place.

There are none unless the profile sets them (the owner, 2026-12-15: no caps
until we know what Workbench and a server can hold). Natural spacing, the real
canopy cover and the placement rules decide how many trees, bushes, fence
pieces and furniture a map gets; report.json `totals` (counts.py) says how
many that is, per km2 and in the densest 1024 m square.

`output.limits` in a profile turns limits on, one key per class:

    output:
      limits: {building_entities: 60000, bushes: 40000, trees_per_km2: 6000}

A key left out, or `none`, is no limit. LIMITS lists the keys. An unknown key
or a value that is not a whole number of 0 or more stops the profile load (the
two tree totals must be 1 or more). 0 places none of that class.

The older settings of single classes still work and win over this key when
they are set: output.scattered_trees, output.objects.building_entity_budget,
output.objects.handplaced_max, output.objects.outcrops.max and a class's "max"
in prefab_mapping.json (or output.objects.mapping).

The limits of the object step travel with the bundle in prefab_mapping.json
(`_settings.limits`), those of the tree step in handoff/forest_inputs.json, so
`biome-brain objects` and `trees` keep to them without the profile."""

from __future__ import annotations

# key -> (the number in force in every build until 2026-12-15, what it counts)
LIMITS = {
    "building_entities": (60_000, "doors, windows and furniture inside all buildings"),
    "fences": (6_000, "fence pieces"),
    "walls": (1_500, "wall pieces"),
    "roadside_fences": (3_000, "road-side fence pieces"),
    "guardrails": (3_000, "guard rail pieces"),
    "power_poles": (1_500, "power poles, on lines and loose together"),
    "sites": (500, "site objects"),
    "camp_tables": (10, "picnic tables per camp ground"),
    "handplaced": (3_000, "hand-placed rows"),
    "outcrops": (1_500, "outcrop rocks"),
    "river_boulders": (4_000, "river boulders"),
    "bushes": (40_000, "bushes of scrub, dunes and grassland together"),
    "trees": (60_000, "trees of the map, forests and lone trees together "
                      "(until 2026-12-15 on maps without a lidar canopy)"),
    "trees_per_km2": (6_000, "trees per km2 of land, forests and lone trees together "
                             "(until 2026-12-15 on maps with a lidar canopy)"),
    "scattered_trees": (None, "trees outside the mapped forests, groves and lone trees "
                              "(until 2026-12-15 a tenth of the tree total)"),
}
# the ones the last object step needs (objects.place_objects), kept in the
# bundle's prefab_mapping.json; outcrops goes to objects/outcrops.json
OBJECT_LIMITS = ("building_entities", "fences", "walls", "roadside_fences", "guardrails",
                 "power_poles", "sites", "camp_tables", "handplaced")
TREE_LIMITS = ("trees", "trees_per_km2")
_NONE_WORDS = ("none", "off", "no", "unlimited", "")


def is_none_word(value) -> bool:
    """True for a setting that says "no limit" in words (none, off, ...)."""
    return value is False or isinstance(value, str) and value.strip().lower() in _NONE_WORDS


def count_limit(value, what: str = "limit", least: int = 0) -> int | None:
    """A limit setting as a whole number, or None for no limit (unset, or one
    of the words none, off, no, unlimited). ValueError for anything else.
    YAML reads a bare `off` and `no` as false: that is no limit too."""
    if value is None or is_none_word(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise ValueError(f"{what} must be a whole number of {least} or more, or none "
                         f"(no limit), not {value!r}")
    return value


def check_limits(raw, what: str = "output.limits") -> dict:
    """{key: number} of a limits block, the unlimited keys left out.
    ValueError says what is wrong with it."""
    if raw is None or is_none_word(raw):
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{what} must be a block of class: number, not {raw!r}")
    out = {}
    for key, value in raw.items():
        if key not in LIMITS:
            raise ValueError(f"{what}: unknown class {key!r} (classes: {', '.join(LIMITS)})")
        if key == "scattered_trees" and isinstance(value, float) and 0 < value < 1:
            raise ValueError(f"{what}.scattered_trees is a count of trees, not a share of the "
                             f"total (got {value!r})")
        n = count_limit(value, f"{what}.{key}", least=1 if key in TREE_LIMITS else 0)
        if n is not None:
            out[key] = n
    return out


def profile_limits(profile) -> dict:
    """output.limits of a profile, as {key: number} ({} for none)."""
    out = getattr(profile, "output", None)
    return check_limits(out.get("limits")) if isinstance(out, dict) else {}


def object_limits(profile) -> dict:
    """The profile's limits the object step needs."""
    return {k: v for k, v in profile_limits(profile).items() if k in OBJECT_LIMITS}


def check_profile_limits(output) -> None:
    """ValueError for a wrong output.limits, or a wrong limit among the older
    settings of output.objects (building_entity_budget, mapping.<class>.max)."""
    if not isinstance(output, dict):
        return
    check_limits(output.get("limits"))
    o = output.get("objects")
    if not isinstance(o, dict):
        return
    if "building_entity_budget" in o:
        count_limit(o["building_entity_budget"], "output.objects.building_entity_budget")
    for key, entry in (o.get("mapping") or {}).items() if isinstance(o.get("mapping"), dict) else ():
        if isinstance(entry, dict) and "max" in entry:
            count_limit(entry["max"], f"output.objects.mapping.{key}.max")
