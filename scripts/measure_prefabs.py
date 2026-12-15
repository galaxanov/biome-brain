"""Measure the footprint of prefabs from their mesh bounds (read-only on the
game's .pak files). Prints a markdown table (and writes JSON with --json).

    python measure_prefabs.py [--from docs/site-prefabs.md] [--json out.json] [resource ...]

Size = the XOB mesh bounding box of the prefab's own MeshObject (nearest in
its inheritance chain), the same source stockmodels.py sizes come from (its
Shed_01: 3.57 x 2.68, centre +0.08/-0.06, which this reproduces). Child
entities a prefab spawns (doors, furniture, attached parts) are not counted,
so a composite prefab may stand wider than measured.
"""
from __future__ import annotations

import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pakread as P  # noqa: E402

RES = re.compile(r"\{[0-9A-F]{16}\}Prefabs/[^\s`'\"|,)]+?\.et")


def bounds(xob):
    d = P.read(xob)
    if d[:4] != b"FORM":
        return None
    pos = 12
    while pos + 8 <= len(d):
        tag = d[pos:pos + 4]
        ln = struct.unpack(">I", d[pos + 4:pos + 8])[0]
        if tag == b"HEAD":
            v = struct.unpack_from("<6f", d, pos + 8 + 4)
            return v[:3], v[3:]
        pos += 8 + ln
    return None


def measure(res):
    chain = P.et_chain(res)
    if not chain:
        return {"resource": res, "status": "not in the paks"}
    xob = P.mesh_of(res)
    if not xob or xob.endswith("Common/Models/Default.xob"):
        return {"resource": res, "status": "no mesh of its own (a composite or logic prefab)"}
    try:
        b = bounds(xob)
    except KeyError:
        return {"resource": res, "status": f"mesh {xob} not in the paks"}
    if not b:
        return {"resource": res, "status": "mesh has no header"}
    (x0, y0, z0), (x1, y1, z1) = b
    sx, sz = x1 - x0, z1 - z0
    axis = "x" if sx >= sz else "z"
    return {"resource": res, "status": "measured", "mesh": xob,
            "long": round(max(sx, sz), 2), "short": round(min(sx, sz), 2), "axis": axis,
            "ox": round((x0 + x1) / 2, 2), "oz": round((z0 + z1) / 2, 2),
            "height": round(y1 - y0, 2), "y0": round(y0, 2),
            "size_x": round(sx, 2), "size_z": round(sz, 2)}


def main(argv):
    res = []
    if argv and argv[0] == "--from":
        with open(argv[1], encoding="utf-8") as f:
            res = sorted(set(RES.findall(f.read())))
        argv = argv[2:]
    js = None
    if argv[:1] == ["--json"]:
        js, argv = argv[1], argv[2:]
    res += argv
    out = [measure(r) for r in res]
    if js:
        with open(js, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print("| prefab | X (east at yaw 0) x Z (north) m | height m | centre from pivot (x, z) | note |")
    print("|---|---|---|---|---|")
    for m in out:
        name = m["resource"].rsplit("/", 1)[-1][:-3]
        if m["status"] == "measured":
            print(f"| `{name}` | {m['size_x']} x {m['size_z']} | {m['height']} | "
                  f"{m['ox']}, {m['oz']} | |")
        else:
            print(f"| `{name}` | unknown | | | {m['status']} |")


if __name__ == "__main__":
    main(sys.argv[1:])
