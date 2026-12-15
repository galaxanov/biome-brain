"""What a bundle asks Workbench to place: report.json `totals`.

Count limits are off by default (limits.py), so this says how much a map
holds: per class the count, the count per km2 of land and the densest
1024 m square (the tile a big map is imported in, Build-EnfusionMap.ps1
-TileSize 1024, from the map's SW corner). Read from the bundle's own files,
so `objects`, `trees` and `enfusion --write` bring it up to date.

Classes: every object CSV the Workbench plugin imports, `building_entities`
(the doors, windows and furniture inside the buildings, hand-placed ones too),
`forest_trees` (what the forest generators are expected to plant: area x
FOREST_TREES_PER_HA x density scale), and, not counted as entities,
`forest_areas` (one generator each) and the road, road line and river
splines."""

from __future__ import annotations

import json
import os
import re

import numpy as np

from .objectrows import read_object_csv

SQUARE_M = 1024.0
# the files the plugin imports (BB_Features.c ImportObjects)
OBJECT_CSVS = ("buildings", "fences", "roadside_fences", "walls", "trees", "scrub", "rocks",
               "canyon", "outcrops", "powerlines", "powertowers", "guardrails", "sites", "handplaced")
LAYERS = (("road_splines", "roads.layer"), ("road_line_splines", "road_markings.layer"),
          ("river_splines", "rivers.layer"))
NOT_ENTITIES = ("forest_areas",) + tuple(k for k, _f in LAYERS)


def _square_sums(x, z, shape, weight=None) -> np.ndarray:
    """Count (or sum of weight) per square of SQUARE_M, [row from the south, column]."""
    rows, cols = shape
    c = np.clip((np.asarray(x) // SQUARE_M).astype("int64"), 0, cols - 1)
    r = np.clip((np.asarray(z) // SQUARE_M).astype("int64"), 0, rows - 1)
    return np.bincount(r * cols + c, weights=weight, minlength=rows * cols).reshape(shape).astype(float)


def _spline_starts(path) -> np.ndarray:
    """x, z of every spline entity of a .layer file."""
    if not os.path.exists(path):
        return np.zeros((0, 2))
    with open(path, encoding="utf-8") as f:
        text = f.read()
    got = re.findall(r"^SplineShapeEntity [^\n]*\n\s*coords (\S+) \S+ (\S+)", text, re.M)
    return np.array(got, "float64").reshape(-1, 2)


def _forest_squares(path, shape) -> tuple[np.ndarray, np.ndarray]:
    """(trees, generator areas) per square from handoff/vegetation_outlines.txt."""
    import shapely
    from .enfusion import FOREST_TREES_PER_HA, read_outline_file
    trees, areas = np.zeros(shape), np.zeros(shape)
    rows, cols = shape
    for ftype, scale, poly in read_outline_file(path):
        if ftype == "scrub" or poly.is_empty:
            continue
        x0, z0, x1, z1 = poly.bounds
        c0, c1 = (int(np.clip(v // SQUARE_M, 0, cols - 1)) for v in (x0, x1))
        r0, r1 = (int(np.clip(v // SQUARE_M, 0, rows - 1)) for v in (z0, z1))
        p = poly.representative_point()
        areas[int(np.clip(p.y // SQUARE_M, 0, rows - 1)), int(np.clip(p.x // SQUARE_M, 0, cols - 1))] += 1
        n = poly.area / 10_000.0 * FOREST_TREES_PER_HA * scale
        if (r0, c0) == (r1, c1):
            trees[r0, c0] += n
            continue
        g = poly if poly.is_valid else shapely.make_valid(poly)
        cells = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
        part = shapely.area(shapely.intersection(g, shapely.box(
            [c * SQUARE_M for _r, c in cells], [r * SQUARE_M for r, _c in cells],
            [(c + 1) * SQUARE_M for _r, c in cells], [(r + 1) * SQUARE_M for r, _c in cells])))
        if part.sum() > 0:
            for (r, c), a in zip(cells, part):
                trees[r, c] += n * a / part.sum()
    return trees, areas


def bundle_squares(bundle: str, size_m: tuple[float, float]) -> dict:
    """{class: counts per square} of a bundle `size_m` (east, north) wide."""
    from .handplaced import nested
    shape = (max(1, int(np.ceil(size_m[1] / SQUARE_M - 1e-6))),
             max(1, int(np.ceil(size_m[0] / SQUARE_M - 1e-6))))
    out, inside = {}, np.zeros(shape)
    for name in OBJECT_CSVS:
        rows = read_object_csv(os.path.join(bundle, "objects", name + ".csv"))
        out[name] = _square_sums(rows.x, rows.z, shape)
        if name in ("buildings", "handplaced") and len(rows):
            per = np.array([nested(p) for p in rows.names], "float64")[rows.code]
            inside += _square_sums(rows.x, rows.z, shape, per)
    out["building_entities"] = inside
    out["forest_trees"], out["forest_areas"] = _forest_squares(
        os.path.join(bundle, "handoff", "vegetation_outlines.txt"), shape)
    for name, file in LAYERS:
        xz = _spline_starts(os.path.join(bundle, file))
        out[name] = _square_sums(xz[:, 0], xz[:, 1], shape)
    return out


def _entry(squares: np.ndarray, land_km2: float) -> dict:
    n = float(squares.sum())
    r, c = np.unravel_index(int(squares.argmax()), squares.shape)
    return {"count": round(n), "per_km2": round(n / land_km2, 1) if land_km2 else None,
            "densest": {"count": round(float(squares[r, c])), "tile": f"t{c}_{r}",
                        "x": int(c * SQUARE_M), "z": int(r * SQUARE_M)} if n else None}


def bundle_totals(bundle: str, size_m=None, land_km2: float | None = None,
                  limits: dict | None = None) -> dict:
    """The `totals` block of report.json (see the module text). size_m and
    land_km2 default to the bundle's manifest.json and
    handoff/forest_inputs.json (else the whole square); `limits` to those the
    bundle records."""
    from .enfusion import _read_forest_inputs
    if size_m is None:
        with open(os.path.join(bundle, "manifest.json")) as f:
            left, bottom, right, top = json.load(f)["grid"]["bounds"]
        size_m = (right - left, top - bottom)
    if land_km2 is None:
        v = _read_forest_inputs(os.path.join(bundle, "handoff")).get("land_km2")
        land_km2 = float(v) if v else size_m[0] * size_m[1] / 1e6
    squares = bundle_squares(bundle, size_m)
    entities = sum(v for k, v in squares.items() if k not in NOT_ENTITIES)
    entry = _entry(entities, land_km2)
    if entry["densest"]:
        d = entry["densest"]
        r, c = int(d["z"] // SQUARE_M), int(d["x"] // SQUARE_M)
        d["classes"] = {k: round(float(v[r, c])) for k, v in sorted(
            squares.items(), key=lambda kv: -kv[1][r, c])
            if v[r, c] >= 0.5 and k not in NOT_ENTITIES}
    return {"square_m": int(SQUARE_M), "land_km2": round(land_km2, 2),
            "limits": limits or {}, "entities": entry,
            "classes": {k: _entry(v, land_km2) for k, v in squares.items()}}


def summary_line(t: dict) -> str:
    """One line for the console: what the map holds."""
    e, c = t["entities"], t["classes"]
    names = (("building_entities", "inside buildings"), ("forest_trees", "forest trees"),
             ("scrub", "bushes"), ("trees", "lone trees"))
    parts = [f"{c[k]['count']:,} {label}" for k, label in names if c[k]["count"]]
    rest = e["count"] - sum(c[k]["count"] for k, _l in names)
    if rest:
        parts.append(f"{rest:,} other objects")
    d = e["densest"]
    return (f"  totals : {e['count']:,} entities ({', '.join(parts) or 'none'}), "
            f"{e['per_km2']:,.0f} per km2 of land"
            + (f"; densest {t['square_m']} m square {d['tile']}: {d['count']:,}" if d else "")
            + ("; limits: " + ", ".join(f"{k} {v:,}" for k, v in t["limits"].items())
               if t["limits"] else "; no count limits"))


def bundle_limits(bundle: str, profile=None) -> dict:
    """The count limits in force in a bundle ({} for none): the object step's
    from prefab_mapping.json, the tree step's from forest_inputs.json, the
    outcrops' from outcrops.json; bushes and river boulders are placed by the
    feature export only: the profile's, else what report.json recorded."""
    from .enfusion import _read_forest_inputs
    from .limits import LIMITS, profile_limits
    from .objects import MAPPING_FILE, _read_json, mapping_limits, resolve_mapping
    odir = os.path.join(bundle, "objects")
    got = {}
    if os.path.exists(os.path.join(odir, MAPPING_FILE)):
        got.update(mapping_limits(resolve_mapping(odir)))
    inputs = _read_forest_inputs(os.path.join(bundle, "handoff"))
    got.update(inputs.get("limits") or {}, scattered_trees=inputs.get("scattered"),
               outcrops=(_read_json(os.path.join(odir, "outcrops.json")) or {}).get("limit"))
    old = (((_read_json(os.path.join(bundle, "report.json")) or {}).get("totals") or {}).get("limits")
           if profile is None else profile_limits(profile)) or {}
    got.update({k: old.get(k) for k in ("bushes", "river_boulders")})
    return {k: int(got[k]) for k in LIMITS if got.get(k) is not None}


def report_totals(bundle: str, area, profile, report: dict, land_km2: float) -> dict:
    """Put `totals` into a build's report and print its line."""
    left, bottom, right, top = area.bounds
    report["totals"] = bundle_totals(bundle, (right - left, top - bottom), land_km2,
                                     bundle_limits(bundle, profile))
    print(summary_line(report["totals"]))
    return report["totals"]


def refresh_totals(bundle: str) -> dict | None:
    """Bring `totals` in a built bundle's report.json up to date after a step
    that changed its objects or forests. A report that does not change is not
    touched (the Workbench build's resume signature includes it)."""
    from .objects import _write_if_changed
    path = os.path.join(bundle, "report.json")
    if not (os.path.exists(path) and os.path.exists(os.path.join(bundle, "manifest.json"))):
        return None
    with open(path, encoding="utf-8") as f:
        report = json.load(f)
    totals = bundle_totals(bundle, limits=bundle_limits(bundle))
    if report.get("totals") != totals:
        report["totals"] = totals
        _write_if_changed(path, json.dumps(report, indent=2, default=str))
    return totals
