"""Which placed prefabs are replicated entities, read from the installed game.

Reads the game's .pak files read only (nothing is downloaded or written into
the game folder) and, for each prefab given, walks its inheritance chain and
its child entities. It reports:
  * the entity class of the prefab,
  * whether the prefab or any ancestor carries an RplComponent (the node that
    makes an entity a replication item; Enfusion Script API "Replication"),
  * other components that point at networked state (doors, actions,
    destruction, hit zones),
  * child entities (doors, windows, furniture of a house) and how many of them
    carry an RplComponent themselves (counted with nesting).

Usage:
  python -I prefab_rpl.py [--game DIR] [--json OUT] PREFAB [PREFAB ...]
  python -I prefab_rpl.py --from-layer path/to/world.layer [--json OUT]

A PREFAB is a resource name ("{GUID}Prefabs/...et") or a plain path
("Prefabs/...et"). --from-layer takes every prefab a world layer names.

The .et reading is a text scan, not a full parser: components that a child
prefab removes, or that a script adds at run time, are not seen.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import struct
import sys
import zlib

DEFAULT_GAME = r"C:/Program Files (x86)/Steam/steamapps/common/Arma Reforger"
RES_RE = re.compile(r'\{([0-9A-F]{16})\}([^"\s]+\.et)')
HEADER_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:[A-Za-z0-9_]*\s*)?:\s*"\{[0-9A-F]{16}\}([^"]+\.et)"\s*\{')
ROOT_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:[A-Za-z0-9_]*\s*)?(?::\s*"\{[0-9A-F]{16}\}([^"]+\.et)")?\s*\{')
NET_HINTS = ("RplComponent", "DoorComponent", "ActionsManagerComponent", "SCR_DestructionMultiPhaseComponent",
             "SCR_DestructibleBuildingComponent", "HitZoneContainerComponent", "SCR_HitZoneContainerComponent",
             "SCR_DestructionDamageManagerComponent", "InventoryItemComponent", "SCR_EditableEntityComponent",
             "SignalsManagerComponent", "SoundComponent", "SCR_BaseInteractiveLightComponent",
             "SCR_FlammableHitZone", "RplStateOverride")


def pak_entries(path):
    """File table of one Enfusion .pak: (name, offset, packed size, size, compressed)."""
    with open(path, "rb") as f:
        size = os.path.getsize(path)
        off, b = 12, b""
        while off < size:
            f.seek(off)
            tag = f.read(4)
            n = struct.unpack(">I", f.read(4))[0]
            if tag == b"FILE":
                b = f.read(n)
                break
            off += 8 + n
    pos = 0

    def walk(prefix):
        nonlocal pos
        typ, ln = b[pos], b[pos + 1]
        name = b[pos + 2:pos + 2 + ln].decode("utf-8", "replace")
        pos += 2 + ln
        if typ == 0:
            cnt = struct.unpack("<I", b[pos:pos + 4])[0]
            pos += 4
            p = prefix + name + "/" if name else prefix
            for _ in range(cnt):
                yield from walk(p)
        else:
            o, c, u = struct.unpack("<III", b[pos:pos + 12])
            comp = b[pos + 18]
            pos += 24
            yield prefix + name, o, c, u, comp
    if b:
        yield from walk("")


class Paks:
    def __init__(self, game):
        self.index = {}
        paks = sorted(glob.glob(os.path.join(game, "addons", "*", "*.pak")))
        if not paks:
            sys.exit(f"no .pak files under {game}/addons")
        for pak in paks:
            for name, o, c, u, comp in pak_entries(pak):
                if name.endswith(".et"):
                    self.index.setdefault(name.lower(), (pak, o, c, u, comp))

    def read(self, path):
        e = self.index.get(path.lower())
        if not e:
            return None
        pak, o, c, u, comp = e
        with open(pak, "rb") as f:
            f.seek(o)
            d = f.read(c)
        if comp:
            d = zlib.decompress(d)
        return d.decode("utf-8", "replace")


def strip_res(name):
    m = RES_RE.search(name)
    return m.group(2) if m else name.strip('"')


class Inspector:
    def __init__(self, paks):
        self.paks = paks
        self.cache = {}

    def info(self, path, depth=0):
        path = strip_res(path)
        key = path.lower()
        if key in self.cache:
            return self.cache[key]
        self.cache[key] = None                    # guards against loops
        text = self.paks.read(path)
        if text is None:
            r = {"path": path, "found": False}
            self.cache[key] = r
            return r
        lines = text.splitlines()
        cls, parent = None, None
        for ln in lines:
            if ln.strip():
                m = ROOT_RE.match(ln)
                if m:
                    cls, parent = m.group(1), m.group(2)
                break
        own = {h: (h in text) for h in NET_HINTS}
        # child entities: entity headers below the root line (depth > 0), not the root
        children = []
        for ln in lines[1:]:
            m = HEADER_RE.match(ln)
            if m and not m.group(1).endswith(("Component", "Class", "Data", "Config")):
                children.append(m.group(2))
        par = self.info(parent, depth + 1) if parent else None
        inherited = {h: own[h] or bool(par and par.get("found") and par["net"].get(h)) for h in NET_HINTS}
        if par and par.get("found") and par.get("class") and not cls:
            cls = par["class"]
        kids = [self.info(c, depth + 1) for c in children]
        kids_found = [k for k in kids if k and k.get("found")]
        par_children = (par or {}).get("children_total", 0) if par and par.get("found") else 0
        par_rpl_children = (par or {}).get("children_rpl", 0) if par and par.get("found") else 0
        r = {
            "path": path, "found": True, "class": cls, "parent": parent,
            "net": inherited,
            "rpl_component": inherited["RplComponent"],
            "children_direct": len(children),
            # nested count: direct children, their own children, and the parent prefab's children
            "children_total": len(children) + sum(k.get("children_total", 0) for k in kids_found) + par_children,
            "children_rpl": sum(1 for k in kids_found if k.get("rpl_component"))
                            + sum(k.get("children_rpl", 0) for k in kids_found) + par_rpl_children,
        }
        self.cache[key] = r
        return r


def prefabs_in_layer(path):
    seen = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            for m in RES_RE.finditer(ln):
                p = m.group(2)
                if "m_Prefab" in ln or ":" in ln:
                    seen[p] = seen.get(p, 0) + 1
    return seen


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prefabs", nargs="*")
    ap.add_argument("--game", default=DEFAULT_GAME)
    ap.add_argument("--from-layer")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    names = list(a.prefabs)
    if a.from_layer:
        names += sorted(prefabs_in_layer(a.from_layer))
    if not names:
        ap.error("give prefabs or --from-layer")
    ins = Inspector(Paks(a.game))
    out = []
    for n in names:
        r = ins.info(n)
        out.append(r)
        if not r.get("found"):
            print(f"{'?':5} {'':34} {strip_res(n)}  (not in the paks)")
            continue
        hints = ",".join(h for h, v in r["net"].items() if v and h != "RplComponent")
        print(f"{'RPL' if r['rpl_component'] else '-':5} {str(r['class'])[:34]:34} {r['path']}  "
              f"children {r['children_total']} (rpl {r['children_rpl']})  {hints}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
