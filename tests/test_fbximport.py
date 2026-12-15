"""The .fbx import: model or animation is chosen from the file itself, the .meta
is written before Workbench sees the file, and an unclear file stops the step."""
import os
import re
import struct

import pytest

from biome_brain import cli, fbximport as fi

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --- a small writer of binary FBX, enough for what the reader looks at ------ #
def prop(v):
    if isinstance(v, str):
        b = v.encode()
        return b"S" + struct.pack("<I", len(b)) + b
    if isinstance(v, list):
        return b"l" + struct.pack("<III", len(v), 0, 8 * len(v)) + struct.pack(f"<{len(v)}q", *v)
    return b"L" + struct.pack("<q", v)


def node(pos, name, props=(), kids=(), wide=False):
    head = "<QQQB" if wide else "<IIIB"
    p = b"".join(prop(v) for v in props)
    body = struct.pack("B", 0)[:0] + name.encode() + p
    at = pos + struct.calcsize(head) + len(body)
    inner = b""
    for k in kids:
        inner += node(at + len(inner), *k, wide=wide)
    if kids:
        inner += b"\0" * struct.calcsize(head)
    end = at + len(inner)
    return struct.pack(head, end, len(props), len(p), len(name)) + body + inner


def fbx(path, mesh=False, bones=False, keys=0, says=None, wide=False):
    objs, links = [], []

    def model(i, name, kind, **own):
        ps = [("P", [k, "KString", "", "U", v]) for k, v in own.items()]
        objs.append(("Model", [i, name + "\0\1Model", kind], [("Properties70", [], ps)] if ps else []))
    if mesh:
        own = {"bb_import": says} if says else {}
        for i, (n, mat, extra) in enumerate((("Thing_LOD0", "Mat_B1B5B7A1C0DE0001", own),
                                             ("UTM_Thing", "concrete_1A05231C3FD1627A", {"usage": "Building"}))):
            objs.append(("Geometry", [10 + i, n + "\0\1Geometry", "Mesh"]))
            model(20 + i, n, "Mesh", **extra)
            objs.append(("Material", [30 + i, mat + "\0\1Material", ""]))
            links += [("C", ["OO", 10 + i, 20 + i]), ("C", ["OO", 30 + i, 20 + i])]
    if bones:
        model(40, "Root", "LimbNode")
    if keys:
        objs.append(("AnimationCurve", [50, "\0\1AnimCurve", ""], [("KeyTime", [list(range(keys))])]))
    data = b"Kaydara FBX Binary  \0\x1a\0" + struct.pack("<I", 7500 if wide else 7400)
    for top in (("Objects", [], objs), ("Connections", [], links)):
        data += node(len(data), *top, wide=wide)
    path.write_bytes(data + b"\0" * 200)
    return str(path)


@pytest.mark.parametrize("wide", [False, True])
def test_a_mesh_is_a_model_and_moving_bones_are_an_animation(tmp_path, wide):
    m = fi.read(fbx(tmp_path / "m.fbx", mesh=True, wide=wide))
    assert set(m["meshes"]) == {"Thing_LOD0", "UTM_Thing"} and m["keys"] == 0
    assert m["meshes"]["UTM_Thing"] == {"usage": "Building", "materials": ["concrete_1A05231C3FD1627A"]}
    assert fi.choose(m) == "model"
    a = fi.read(fbx(tmp_path / "a.fbx", bones=True, keys=4, wide=wide))
    assert a["keys"] == 4 and a["bones"] == ["Root"] and fi.choose(a) == "animation"
    # a rigged model in its rest pose moves nothing: a model
    assert fi.choose(fi.read(fbx(tmp_path / "r.fbx", mesh=True, bones=True, wide=wide))) == "model"


def test_an_unclear_file_needs_a_word(tmp_path):
    both = fi.read(fbx(tmp_path / "b.fbx", mesh=True, bones=True, keys=4))
    with pytest.raises(fi.FbxError, match="both a mesh and keyframes.*--as model or --as animation"):
        fi.choose(both, what="b.fbx")
    assert fi.choose(both, "model") == "model" and fi.choose(both, "animation") == "animation"
    said = fi.read(fbx(tmp_path / "s.fbx", mesh=True, bones=True, keys=4, says="animation"))
    assert fi.choose(said) == "animation" and fi.choose(said, "model") == "model"
    for kw, why in (({}, "neither"), ({"bones": True}, "neither"), ({"keys": 2}, "no armature")):
        with pytest.raises(fi.FbxError, match=why):
            fi.choose(fi.read(fbx(tmp_path / "u.fbx", **kw)))


def test_a_setting_the_file_contradicts_is_refused(tmp_path):
    m, a = fi.read(fbx(tmp_path / "m.fbx", mesh=True)), fi.read(fbx(tmp_path / "a.fbx", bones=True, keys=2))
    for info, word in ((m, "animation"), (a, "model"), (fi.read(fbx(tmp_path / "n.fbx")), "model")):
        with pytest.raises(fi.FbxError, match=f"asked to import as {word}"):
            fi.choose(info, word)
    with pytest.raises(fi.FbxError, match="not 'model' or 'animation'"):
        fi.choose(m, "mesh")


def test_files_it_cannot_read(tmp_path):
    (tmp_path / "t.fbx").write_text("; FBX 7.4.0 project file")
    with pytest.raises(fi.FbxError, match="not a binary"):
        fi.read(str(tmp_path / "t.fbx"))
    whole = open(fbx(tmp_path / "m.fbx", mesh=True), "rb").read()
    (tmp_path / "cut.fbx").write_bytes(whole[:120])
    with pytest.raises(fi.FbxError, match="damaged"):
        fi.read(str(tmp_path / "cut.fbx"))


def addon(tmp_path):
    (tmp_path / "addon.gproj").write_text("GameProject {}")
    d = tmp_path / "Assets" / "Thing"
    d.mkdir(parents=True)
    (d / "Mat.emat.meta").write_text('MetaFileClass {\n Name "{B1B5B7A1C0DE0001}Assets/Thing/Mat.emat"\n}')
    return d


def test_the_meta_is_there_before_workbench_is_called(tmp_path):
    d = addon(tmp_path)
    seen = []

    def wb(func, params):
        seen.append((func, os.path.exists(params["OutPath"] + ".meta")))
        open(params["OutPath"], "w").close()
        return {"Result": "{X}y"}
    jobs = fi.import_files([fbx(d / "m.fbx", mesh=True), fbx(d / "a.fbx", bones=True, keys=3)],
                           log=lambda *_: None, caller=wb)
    assert seen == [("BB_ImportSource", True)] * 2 and [j["kind"] for j in jobs] == ["model", "animation"]
    m = (d / "m.xob.meta").read_text()
    assert m.count("{") == m.count("}") and "FBXResourceClass PC {" in m and "FBXResourceClass HEADLESS : PC" in m
    assert 'SourceMaterial "Mat_B1B5B7A1C0DE0001"' in m
    assert 'AssignedMaterial "{B1B5B7A1C0DE0001}Assets/Thing/Mat.emat"' in m
    assert 'SourceMaterial "concrete' not in m            # a collider's material is no slot
    assert 'GeometryParam UTM_Thing {\n     LayerPreset "Building"' in m
    assert '"{1A05231C3FD1627A}Common/Materials/Game/concrete.gamemat"' in m
    guids = re.findall(r'(?:Name|Class) "\{([0-9A-F]{16})\}', m)
    assert len(guids) == len(set(guids)) == 8             # the file's, one slot, six platforms
    a = (d / "a.anm.meta").read_text()
    assert "FBXAnimResourceClass PC {" in a and "GeometryParams" not in a
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_a_meta_that_exists_is_kept(tmp_path):
    d = addon(tmp_path)
    p = fbx(d / "m.fbx", mesh=True)
    assert fi.prepare(p)["made"]
    (d / "m.xob.meta").write_text("set by hand")
    assert not fi.prepare(p)["made"] and (d / "m.xob.meta").read_text() == "set by hand"
    (d / "m.xob.meta").rename(d / "m.anm.meta")           # imported as the wrong type before
    with pytest.raises(fi.FbxError, match="m.anm.meta"):
        fi.prepare(p)


def test_one_unclear_file_stops_all_before_workbench_is_asked(tmp_path):
    d = addon(tmp_path)
    calls = []
    with pytest.raises(fi.FbxError):
        fi.import_files([fbx(d / "m.fbx", mesh=True), fbx(d / "b.fbx", mesh=True, bones=True, keys=2)],
                        caller=lambda *a: calls.append(a))
    assert not calls


def test_the_command(tmp_path, capsys):
    d = addon(tmp_path)
    m, b = fbx(d / "m.fbx", mesh=True), fbx(d / "b.fbx", mesh=True, bones=True, keys=2)
    assert cli.main(["import-fbx", "--check", m]) == 0
    assert capsys.readouterr().out == "m.fbx: model\n" and not (d / "m.xob.meta").exists()
    assert cli.main(["import-fbx", "--check", m, b]) == 1
    assert "cannot tell" in capsys.readouterr().err
    assert cli.main(["import-fbx", "--check", "--as", "animation", b]) == 0


def test_the_plugin_never_registers_or_reads_files_itself():
    """Registering an .fbx without a .meta is what brings up Workbench's question;
    FileIO brings up its script permission box."""
    with open(os.path.join(REPO, "enfusion/scripts/WorkbenchGame/BiomeBrain/BB_NetApi.c"), encoding="utf-8") as f:
        body = f.read().split("class BB_ImportSource : NetApiHandler")[1].split("//-----")[0]
    assert "RebuildResourceFile" in body and "RegisterResourceFile" not in body and "FileIO." not in body
