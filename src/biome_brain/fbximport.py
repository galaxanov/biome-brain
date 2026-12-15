"""Import .fbx files into Workbench without its "model or animation?" question.

Workbench asks that question the first time it sees an .fbx that has no .meta.
This step reads the file, decides for itself, writes the .meta Workbench would
have written after the answer, and then has Workbench build the game file over
its NET API:

    biome-brain import-fbx <file.fbx> [...]  [--as model|animation]

The choice comes from the file (`choose`): a mesh and no animation curves is a
model; an armature with keyframes and no mesh is an animation. With both, or
neither, what the file says of itself (an object property `bb_import`, set by
the script that built it) or `--as` decides; without either the step stops.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import struct
import time
import zlib

KINDS = {"model": (".xob", "FBXResourceClass"), "animation": (".anm", "FBXAnimResourceClass")}
PLATFORMS = ("XBOX_ONE", "XBOX_SERIES", "PS4", "PS5", "HEADLESS")
# what every model's settings inherit from, per platform (stock configs)
COMMON = {"PC": "0877E7C4BB2B2C9A", "XBOX_ONE": "9D5B6207F7628CE2", "XBOX_SERIES": "DD9F02115C764647",
          "PS4": "53EC476BC921D99A", "PS5": "F62AA8E7B8EA9D26", "HEADLESS": "3A5B3356978039E8"}
COLLIDER = re.compile(r"^(UBX|UCX|UTM|USP|UCS|UCL)_")
GUID_TAIL = re.compile(r"_([0-9A-F]{16})$")


class FbxError(ValueError):
    """A file this step will not import, in words for the user."""


# --- reading the file ------------------------------------------------------ #
def _nodes(buf: bytes, pos: int, end: int, wide: bool):
    """(name, properties, children) of the binary FBX records in buf[pos:end]."""
    head, size = ("<QQQB", 25) if wide else ("<IIIB", 13)
    while pos + size <= end:
        stop, n, plen, nlen = struct.unpack_from(head, buf, pos)
        if stop == 0:
            return
        if not pos < stop <= end:
            raise FbxError("the file is damaged (a record runs past its end)")
        name = buf[pos + size:pos + size + nlen].decode("latin-1")
        p = pos + size + nlen
        yield name, _props(buf, p, n), (p + plen, stop)
        pos = stop


_SCALAR = {"Y": "<h", "C": "<?", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}


def _props(buf: bytes, p: int, n: int) -> list:
    out = []
    for _ in range(n):
        t = chr(buf[p])
        p += 1
        if t in _SCALAR:
            out.append(struct.unpack_from(_SCALAR[t], buf, p)[0])
            p += struct.calcsize(_SCALAR[t])
        elif t in "SR":
            m = struct.unpack_from("<I", buf, p)[0]
            out.append(buf[p + 4:p + 4 + m].decode("utf-8", "replace") if t == "S" else buf[p + 4:p + 4 + m])
            p += 4 + m
        elif t in "fdlibc":
            count, enc, m = struct.unpack_from("<III", buf, p)
            out.append((t, count, enc, p + 12, m))
            p += 12 + m
        else:
            raise FbxError(f"the file is damaged (unknown value type {t!r})")
    return out


def read(path: str) -> dict:
    """What is in an .fbx: the names of its meshes, armature bones and materials,
    the keyframes, and what it says it is (`says`)."""
    with open(path, "rb") as f:
        buf = f.read()
    if not buf.startswith(b"Kaydara FBX Binary"):
        raise FbxError(f"{os.path.basename(path)} is not a binary .fbx; save it as binary FBX")
    try:
        return _read(buf)
    except (struct.error, IndexError, zlib.error) as e:
        raise FbxError(f"{os.path.basename(path)} is damaged ({e})") from e


def _read(buf: bytes) -> dict:
    wide = struct.unpack_from("<I", buf, 23)[0] >= 7500
    out = {"meshes": {}, "bones": [], "materials": [], "keys": 0, "curves": 0, "says": None}
    models, mats, geoms, links = {}, {}, set(), []

    def name(v):
        return str(v).split("\x00")[0]
    for top, _p, span in _nodes(buf, 27, len(buf), wide):
        if top == "Connections":
            links = [p[1:3] for n, p, _s in _nodes(buf, *span, wide) if n == "C" and p[:1] == ["OO"]]
        if top != "Objects":
            continue
        for kind, p, inner in _nodes(buf, *span, wide):
            if kind == "Geometry" and p[-1] == "Mesh":
                geoms.add(p[0])
            elif kind == "Material":
                mats[p[0]] = name(p[1])
            elif kind == "Model":
                own = {}
                for n, _q, s in _nodes(buf, *inner, wide):
                    if n == "Properties70":
                        own = {q[0]: q[-1] for m, q, _s in _nodes(buf, *s, wide) if m == "P" and len(q) > 4}
                models[p[0]] = (name(p[1]), p[-1], own)
                if own.get("bb_import"):
                    out["says"] = str(own["bb_import"])
            elif kind == "AnimationCurve":
                keys = [q[0][1] for n, q, _s in _nodes(buf, *inner, wide) if n == "KeyTime" and q]
                out["curves"] += 1
                out["keys"] += sum(keys)
    has = {b for a, b in links if a in geoms}
    for i, (n, kind, own) in models.items():
        if kind == "Mesh" or i in has:
            out["meshes"][n] = {"usage": own.get("usage"), "materials": [mats[a] for a, b in links if b == i and a in mats]}
        elif kind in ("LimbNode", "Root", "Limb"):
            out["bones"].append(n)
    out["materials"] = list(mats.values())
    return out


# --- the choice ------------------------------------------------------------ #
def choose(info: dict, setting: str | None = None, what: str = "the file") -> str:
    """"model" or "animation". `setting` (--as) and the file's own word decide
    only where the content does not; a setting against clear content is refused."""
    for word in (setting, info.get("says")):
        if word is not None and word not in KINDS:
            raise FbxError(f"{what}: import type {word!r} is not 'model' or 'animation'")
    mesh, moving, bones = bool(info["meshes"]), info["keys"] > 0, bool(info["bones"])
    clear = "model" if mesh and not moving else "animation" if moving and bones and not mesh else None
    if clear:
        if setting and setting != clear:
            raise FbxError(f"{what}: asked to import as {setting}, but it holds "
                               + ("a mesh and no keyframes" if mesh else "keyframes and no mesh"))
        return clear
    word = setting or info.get("says")
    if word == "model" and not mesh:
        raise FbxError(f"{what}: asked to import as model, but there is no mesh in it")
    if word == "animation" and not (moving and bones):
        raise FbxError(f"{what}: asked to import as animation, but it has no armature with keyframes")
    if word:
        return word
    why = ("both a mesh and keyframes" if mesh else "keyframes but no armature" if moving
           else "neither a mesh nor keyframes")
    raise FbxError(f"{what}: cannot tell whether this is a model or an animation ({why}). "
                       "Say which with --as model or --as animation.")


# --- the .meta ------------------------------------------------------------- #
def guid_for(path: str) -> str:
    """A GUID that is the same on every machine for the same resource path."""
    return hashlib.sha256(("biome-brain:" + path).encode()).hexdigest()[:16].upper()


def meta_text(kind: str, rel: str, guid: str, info: dict, named: dict | None = None) -> str:
    """The .meta of the game file `rel` (path in the addon, ending .xob or .anm).
    named: {GUID: resource path} of the materials the file's slots name."""
    _ext, cls = KINDS[kind]
    named = named or {}

    def sub(n):                                     # the objects inside need GUIDs of their own
        return guid_for(f"{rel}#{n}")

    def slot(m):
        g = GUID_TAIL.search(m)
        return f"{{{g.group(1)}}}{named.get(g.group(1), '')}" if g else None
    out = [f'MetaFileClass {{\n Name "{{{guid}}}{rel}"\n Configurations {{\n  {cls} PC {{\n']
    if kind == "model":
        col = {n: q for n, q in info["meshes"].items() if COLLIDER.match(n)}
        seen = list(dict.fromkeys(m for n, q in info["meshes"].items() if n not in col for m in q["materials"]))
        out.append("   MaterialAssigns {\n")
        for m in seen:
            out.append(f'    MaterialAssignClass "{{{sub(m)}}}" {{\n     SourceMaterial "{m}"\n')
            if slot(m):
                out.append(f'     AssignedMaterial "{slot(m)}"\n')
            out.append("    }\n")
        out.append("   }\n")
        if col:
            out.append("   GeometryParams {\n")
            for n, q in col.items():
                out.append(f"    GeometryParam {n} {{\n")
                if q["usage"]:
                    out.append(f'     LayerPreset "{q["usage"]}"\n')
                got = [slot(m) for m in q["materials"]]
                if got and all(got):
                    out.append("     SurfaceProperties {\n" + "".join(f'      "{g}"\n' for g in got) + "     }\n")
                out.append("     Mass 0\n     Margin 0\n    }\n")
            out.append("   }\n")

    def common(p):
        return (f'   Common TXOCommonClass "{{{sub(p)}}}" : "{{{COMMON[p]}}}Configs/System/ResourceTypes/{p}/'
                'MeshObjectCommon.conf" {\n   }\n') if kind == "model" else ""
    out.append(common("PC") + "  }\n")
    for p in PLATFORMS:
        out.append(f"  {cls} {p} : PC {{\n{common(p)}  }}\n")
    return "".join(out) + " }\n}"


def addon_of(path: str) -> str:
    """The addon a file lies in: the nearest folder above it with an addon.gproj."""
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if any(f.endswith(".gproj") for f in os.listdir(d)):
            return d
        up = os.path.dirname(d)
        if up == d:
            raise FbxError(f"{path} is not inside an addon (no addon.gproj in any folder above it)")
        d = up


def materials_in(addon: str) -> dict:
    """{GUID: path} of the addon's own materials, from their .meta files."""
    out = {}
    for root, _d, files in os.walk(addon):
        for f in files:
            if f.endswith((".emat.meta", ".gamemat.meta")):
                with open(os.path.join(root, f), encoding="utf-8", errors="replace") as h:
                    m = re.search(r'Name "\{([0-9A-F]{16})\}([^"]+)"', h.read())
                if m:
                    out[m.group(1)] = m.group(2)
    return {**STOCK, **out}


STOCK = {"1A05231C3FD1627A": "Common/Materials/Game/concrete.gamemat",
         "1780FBB7FA2F25FC": "Common/Materials/Game/asphalt.gamemat"}


def prepare(path: str, setting: str | None = None, addon: str | None = None) -> dict:
    """Choose the type and write the .meta, unless there is one already (it may
    hold settings made by hand, and its GUID is in use). What was decided."""
    addon = addon or addon_of(path)
    name = os.path.basename(path)
    info = read(path)
    kind = choose(info, setting, name)
    ext = KINDS[kind][0]
    stem = os.path.splitext(os.path.abspath(path))[0]
    other = stem + KINDS["animation" if kind == "model" else "model"][0] + ".meta"
    if os.path.exists(other):
        raise FbxError(f"{name} is a{'n' if kind == 'animation' else ''} {kind}, but {os.path.basename(other)} "
                           "says it was imported as the other type. Delete that file and what it made, then run again.")
    meta = stem + ext + ".meta"
    rel = os.path.relpath(stem + ext, addon).replace(os.sep, "/")
    made = not os.path.exists(meta)
    if made:
        # moved into place whole: a running Workbench reads it the moment it appears
        tmp = os.path.join(addon, f".bb_{guid_for(rel)}.tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(meta_text(kind, rel, guid_for(rel), info, materials_in(addon)))
        os.replace(tmp, meta)
    return {"fbx": os.path.abspath(path), "kind": kind, "out": stem + ext, "meta": meta, "made": made, "info": info}


# --- Workbench ------------------------------------------------------------- #
def call(func: str, params: dict | None = None, port: int = 5775, timeout: float = 600) -> dict:
    """One call of Workbench's NET API (the wire format of Invoke-Workbench.ps1)."""
    def put(v):
        b = v.encode()
        return struct.pack("<i", len(b)) + b
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=10)
    except OSError as e:
        raise FbxError(f"Workbench does not answer on 127.0.0.1:{port}. Open the addon first "
                       "(enfusion/tools/Start-Workbench.ps1 -Gproj <addon>/addon.gproj -Wait).") from e
    with s:
        s.settimeout(timeout)
        s.sendall(struct.pack("<i", 1) + put("BiomeBrain") + put("JsonRPC") + put(json.dumps({**(params or {}), "APIFunc": func})))

        def take(n):
            b = b""
            while len(b) < n:
                q = s.recv(n - len(b))
                if not q:
                    raise OSError("Workbench closed the connection")
                b += q
            return b
        err = take(struct.unpack("<i", take(4))[0]).decode()
        body = take(struct.unpack("<i", take(4))[0]).decode()
    if err != "Ok":
        raise FbxError(f"Workbench could not run {func}: {err} {body}")
    return json.loads(body) if body.strip() else {}


def import_files(paths, setting: str | None = None, log=print, caller=call, wait_s: float = 30) -> list[dict]:
    """Choose, write the .meta and have the running Workbench build each file.
    Every file is decided first: one that is unclear stops the step before
    Workbench is asked for anything."""
    jobs = [prepare(p, setting) for p in paths]
    for j in jobs:
        before = os.path.getmtime(j["out"]) if os.path.exists(j["out"]) else None
        log(f"{os.path.basename(j['fbx'])}: {j['kind']}" + ("" if j["made"] else " (keeps its .meta)"))
        ans = str(caller("BB_ImportSource", {"AbsPath": j["fbx"], "OutPath": j["out"]}).get("Result"))
        if ans.startswith("ERROR"):
            raise FbxError(ans)
        end = time.time() + wait_s
        while not os.path.exists(j["out"]) or os.path.getmtime(j["out"]) == before:
            if time.time() > end:
                raise FbxError(f"Workbench did not write {j['out']} ({ans}); see its console.log")
            time.sleep(0.2)
        log(f"  {ans}: {os.path.getsize(j['out']) / 1e6:.2f} MB")
        j["answer"] = ans
    return jobs
