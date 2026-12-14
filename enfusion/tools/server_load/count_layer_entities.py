"""Count the placed entities of an Enfusion world's text layers, by class and prefab.

Usage:
  python -I count_layer_entities.py WORLD_LAYERS_DIR_OR_FILE [--rpl prefab_rpl.json] [--json OUT]

Every entity with a position ("coords" line) counts once, under the innermost
entity header above it that names a prefab (or its class when none does).
Entities in "$grp" blocks (one prefab, many instances) count one per instance.
Forest-generator trees baked into the layer are counted like any other entity.

With --rpl (the JSON written by prefab_rpl.py) it adds how many of the counted
entities carry an RplComponent and how many replicated child entities (doors,
windows, furniture) their prefabs bring along: an estimate of the loadtime
replication nodes the world inserts on the server and on every client.

Read only. Text layers only (a packed/binary world is not read).
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

HDR = re.compile(r'^\s*(\$grp\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\s+[A-Za-z0-9_]+)?\s*(?::\s*"\{[0-9A-F]{16}\}([^"]+)")?\s*\{\s*$')
NAMED = re.compile(r'^\s*"[^"]*"\s*\{\s*$')
OPEN_ONLY = re.compile(r'^\s*\{\s*$')
PROP_BLOCK_SUFFIX = ("Component", "Data", "Class", "Config", "Object", "Point", "Level", "Outline", "Phase",
                     "Spawnable", "Mapping", "Tree", "Short", "Middle")


def layer_files(path):
    if os.path.isfile(path):
        return [path]
    out = []
    for root, _dirs, files in os.walk(path):
        out += [os.path.join(root, f) for f in files if f.endswith(".layer")]
    return sorted(out)


def count(path):
    by_prefab = collections.Counter()
    by_class = collections.Counter()
    pclass = {}
    for fn in layer_files(path):
        stack = []          # frames: (kind, cls, prefab) kind in entity|grp|inst|prop
        with open(fn, encoding="utf-8", errors="replace") as f:
            for ln in f:
                s = ln.strip()
                if not s:
                    continue
                if s.endswith("{"):
                    m = HDR.match(ln)
                    if m:
                        grp, cls, prefab = bool(m.group(1)), m.group(2), m.group(3)
                        if grp:
                            stack.append(("grp", cls, prefab))
                        elif prefab or not cls.endswith(PROP_BLOCK_SUFFIX) and cls[0].isupper() and \
                                (cls.endswith(("Entity", "Tree")) or cls in ("Tree", "Building", "GenericEntity")):
                            stack.append(("entity", cls, prefab))
                        else:
                            stack.append(("prop", cls, None))
                    elif NAMED.match(ln) or OPEN_ONLY.match(ln):
                        top = stack[-1] if stack else None
                        if top and top[0] == "grp":
                            stack.append(("inst", top[1], top[2]))
                        else:
                            stack.append(("prop", None, None))
                    else:
                        stack.append(("prop", None, None))
                    # one-line blocks "x { ... }" are not used in layers
                    if s.endswith("}") and not s.endswith("{"):
                        stack.pop()
                    continue
                if s == "}" or s.startswith("}"):
                    if stack:
                        stack.pop()
                    continue
                if s.startswith("coords "):
                    for kind, cls, prefab in reversed(stack):
                        if kind in ("entity", "inst"):
                            key = prefab or ("<" + (cls or "?") + ">")
                            by_prefab[key] += 1
                            by_class[cls or "?"] += 1
                            pclass[key] = cls
                            break
    return by_prefab, by_class, pclass


def category(prefab, cls):
    p = (prefab or "").lower()
    if cls == "Tree" or "/vegetation/" in p:
        if "/bush" in p or "/b_" in p:
            return "bush"
        if "debris" in p:
            return "debris"
        return "tree"
    if "/rocks/" in p:
        return "rock"
    if "/walls/" in p or "barrier" in p:
        return "fence_wall_rail"
    if "/structures/" in p:
        return "building_site"
    if cls in ("PolylineShapeEntity", "SplineShapeEntity") or "generator" in (cls or "").lower() or "/generators/" in p \
            or "wegenerators" in p:
        return "shape_generator"
    return "other"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--rpl")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if not layer_files(a.path):
        sys.exit(f"no .layer files at {a.path}")
    by_prefab, by_class, pclass = count(a.path)
    rpl = {}
    if a.rpl:
        with open(a.rpl, encoding="utf-8") as f:
            for r in json.load(f):
                if r.get("found"):
                    rpl[r["path"].lower()] = r
    cats = collections.Counter()
    rpl_roots = rpl_children = nested_children = 0
    unknown = 0
    for pf, n in by_prefab.items():
        cats[category(pf, pclass.get(pf))] += n
        r = rpl.get(pf.lower())
        if r:
            rpl_roots += n if r.get("rpl_component") else 0
            rpl_children += n * r.get("children_rpl", 0)
            nested_children += n * r.get("children_total", 0)
        elif a.rpl and not pf.startswith("<"):
            unknown += n
    total = sum(by_prefab.values())
    out = {
        "path": os.path.abspath(a.path),
        "layer_files": layer_files(a.path),
        "entities_with_coords": total,
        "by_category": dict(cats.most_common()),
        "by_class": dict(by_class.most_common()),
        "by_prefab": dict(by_prefab.most_common()),
    }
    if a.rpl:
        out["replication_estimate"] = {
            "placed_entities_with_rplcomponent": rpl_roots,
            "replicated_child_entities_of_placed_prefabs": rpl_children,
            "child_entities_of_placed_prefabs": nested_children,
            "placed_entities_of_prefabs_not_inspected": unknown,
            "note": "children come from the prefab files (prefab_rpl.py), not from the layer; "
                    "entities placed without a prefab are never counted as replicated",
        }
    print(f"{total:,} entities with a position in {len(out['layer_files'])} layer file(s)")
    for k, v in cats.most_common():
        print(f"  {k:18} {v:>10,}")
    print("by class:")
    for k, v in by_class.most_common(15):
        print(f"  {k:36} {v:>10,}")
    if a.rpl:
        e = out["replication_estimate"]
        print(f"replication: {e['placed_entities_with_rplcomponent']:,} placed entities with an RplComponent, "
              f"{e['replicated_child_entities_of_placed_prefabs']:,} replicated child entities "
              f"({e['child_entities_of_placed_prefabs']:,} children in all); "
              f"{e['placed_entities_of_prefabs_not_inspected']:,} placed entities of prefabs not inspected")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
