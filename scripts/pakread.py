"""Read-only access to Arma Reforger's .pak archives (Enfusion PAC1), to
measure prefab footprints from their meshes. Nothing is extracted to disk
except an index cache (%TEMP%/biome_brain_pakindex.json, about 10 MB; or the
file BB_PAKINDEX names). The game folder: BB_REFORGER_ADDONS, else Steam's
default.

    python pakread.py cat Prefabs/Structures/.../X.et
    python pakread.py bounds "{GUID}Prefabs/.../X.et" [...]
"""
from __future__ import annotations

import glob
import json
import os
import re
import struct
import sys
import zlib

GAME = os.environ.get("BB_REFORGER_ADDONS") or \
    r"C:\Program Files (x86)\Steam\steamapps\common\Arma Reforger\addons"
HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.environ.get("BB_PAKINDEX") or os.path.join(
    __import__("tempfile").gettempdir(), "biome_brain_pakindex.json")
# a list of the game's prefabs, "{GUID}path" per line (only needed when a
# prefab names its parent by GUID alone)
PREFAB_LIST = os.environ.get("BB_PREFAB_LIST", "")


def _walk(buf, pos, prefix, out, pak):
    typ = buf[pos]
    n = buf[pos + 1]
    name = buf[pos + 2:pos + 2 + n].decode("utf-8", "replace")
    pos += 2 + n
    path = f"{prefix}/{name}" if prefix else name
    if typ == 0:
        cnt = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        for _ in range(cnt):
            pos = _walk(buf, pos, path, out, pak)
    else:
        off, csz, sz, _u1, comp, _ts = struct.unpack_from("<6I", buf, pos)
        pos += 24
        if path.endswith((".et", ".xob")):        # all this tool reads
            out[path.lower()] = (pak, off, csz, sz, comp, path)
    return pos


def build_index():
    out = {}
    os.makedirs(os.path.dirname(os.path.abspath(INDEX)), exist_ok=True)
    for pak in sorted(glob.glob(os.path.join(GAME, "*", "*.pak"))):
        with open(pak, "rb") as f:
            f.seek(12)
            pos = 12
            size = os.path.getsize(pak)
            while pos < size:
                f.seek(pos)
                tag = f.read(4)
                ln = struct.unpack(">I", f.read(4))[0]
                if tag == b"FILE":
                    buf = f.read(ln)
                    _walk(buf, 0, "", out, pak)
                    break
                pos += 8 + ln
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return out


_IDX = None


def index():
    global _IDX
    if _IDX is None:
        if os.path.exists(INDEX):
            with open(INDEX, encoding="utf-8") as f:
                _IDX = json.load(f)
        else:
            _IDX = build_index()
    return _IDX


def read(path) -> bytes:
    rec = index().get(path.lower().lstrip("/"))
    if rec is None:
        raise KeyError(path)
    pak, off, csz, sz, comp, _p = rec
    with open(pak, "rb") as f:
        f.seek(off)
        data = f.read(csz)
    if csz != sz or comp:
        data = zlib.decompress(data)
    return data


_GUIDS = None


def guid_path(guid):
    """{GUID} -> path of a prefab (from bench/prefabs.txt)."""
    global _GUIDS
    if _GUIDS is None:
        _GUIDS = {}
        if not PREFAB_LIST or not os.path.exists(PREFAB_LIST):
            return None
        with open(PREFAB_LIST, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\{([0-9A-F]{16})\}(\S+)", line.strip())
                if m:
                    _GUIDS[m.group(1)] = m.group(2)
    return _GUIDS.get(guid.upper())


def et_chain(resource):
    """[(path, text)] of a prefab and its ancestors, the prefab first."""
    m = re.match(r"\{([0-9A-Fa-f]{16})\}(.*)", resource)
    path = m.group(2) if m else resource
    out = []
    seen = set()
    while path and path not in seen:
        seen.add(path)
        try:
            text = read(path).decode("utf-8", "replace")
        except KeyError:
            break
        out.append((path, text))
        head = text.split("\n", 1)[0]
        pm = re.search(r':\s*"\{([0-9A-Fa-f]{16})\}([^"]*)"', head)
        if not pm:
            break
        path = pm.group(2) or guid_path(pm.group(1))
    return out


def mesh_of(resource):
    """The .xob path of the prefab's own MeshObject (nearest in the chain)."""
    for _p, text in et_chain(resource):
        top = text
        m = re.search(r'MeshObject\s+"\{[0-9A-Fa-f]{16}\}"\s*\{[^}]*?Object\s+"\{[0-9A-Fa-f]{16}\}([^"]+\.xob)"',
                      top, re.S)
        if m:
            return m.group(1)
    return None


def xob_bounds(path):
    """(min xyz, max xyz) from an XOB mesh header, or None."""
    data = read(path)
    # FORM <size> XOB? then chunks; HEAD holds the bounds as floats.
    if data[:4] != b"FORM":
        return None
    pos = 12
    while pos + 8 <= len(data):
        tag = data[pos:pos + 4]
        ln = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        if tag == b"HEAD":
            return data[pos + 8:pos + 8 + ln]
        pos += 8 + ln
    return None


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "index":
        print(len(build_index()))
    elif cmd == "cat":
        sys.stdout.write(read(sys.argv[2]).decode("utf-8", "replace"))
    elif cmd == "chain":
        for p, t in et_chain(sys.argv[2]):
            print("==", p)
            print(t[:1500])
    elif cmd == "mesh":
        for r in sys.argv[2:]:
            print(r, mesh_of(r))
