"""An edit of Ashley's cutscene model reaching her gameplay model too
(crossrig.convert_objects / chararc_ui.gameplay_exports and the Export
Character ARC operator). Needs --game-dir (re4uhd)."""
import os

import bpy
import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import assembly, chararc, crossrig

NORMAL, POPSTAR = "Evd/r117s00.evd", "Evd/s117s00.evd"
PART = "event/model/ev0100/"


@pytest.fixture
def bio4(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    bio4 = os.path.join(dirs["re4uhd"], "BIO4")
    if not chararc.GameFiles(bio4).exists(POPSTAR):
        skip_missing("Ashley's cutscenes are not in this install")
    return bio4


def _import(bio4, rel):
    for col in list(bpy.data.collections):      # left by earlier tests, same scene name
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)
    path = os.path.join(bio4, *rel.split("/")) + ".lfs"
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", path)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    col, _ = assembly.import_character(bpy.context, root, char_id="ashley")
    return col


def _part(col, name):
    return next(a for a in assembly.assembly_assets(col) if a.albam_asset.relative_path.endswith(name))


def _nudge(asset):
    for m in assembly.asset_meshes(asset):
        for v in m.data.vertices:
            v.co.z += 0.002


def _gameplay(bio4, col, rel):
    from albam.engines.cie.chararc_ui import gameplay_exports
    game = chararc.GameFiles(bio4)
    target = chararc.catalog_lookup(rel, char_id="ashley")[1]
    return gameplay_exports(bpy.context, col, target, game)


def _images(asset):
    return sorted({n.image.name for m in assembly.asset_meshes(asset) for mat in m.data.materials
                   for n in mat.node_tree.nodes if getattr(n, "image", None)})


def test_cutscene_parts_import_with_the_tpl_the_scene_gives_them(bio4, _clean_scene):  # noqa: F811
    """A part in an .evd has no entry number for the "nearest .tpl" rule:
    Ashley's face imported with slots 2-4 of the scene pack (not hers, 21-23)
    and its repaint never reached the game."""
    from albam.engines.cie.tpl_io import read_tpl
    col = _import(bio4, POPSTAR)
    face = {name.split(".")[0] for name in _images(_part(col, "ev0101.bin"))}
    assert face == {"0e117000_021", "0e117000_022", "0e117000_023"}
    # ev0105 is drawn with ev0104.tpl (the scene's set_parts packet says so);
    # s*.evd's copy of it is unreadable, so the normal outfit is checked.
    col = _import(bio4, NORMAL)
    payload = chararc.GameFiles(bio4).payload(NORMAL)
    _t, ents = chararc.evd_entries(payload)
    tpl = next(payload[o:o + s] for _i, n, o, s, _z in ents if n == PART + "ev0104.tpl")
    wanted = sorted({f"{x.pack_id:08x}_{x.texture_id:03d}" for x in read_tpl(tpl)[1]})
    got = sorted({name.split(".")[0] for name in _images(_part(col, "ev0105.bin"))})
    assert got and set(got) <= set(wanted)


def test_an_unedited_cutscene_model_exports_nothing_to_gameplay(bio4, _clean_scene):  # noqa: F811
    col = _import(bio4, POPSTAR)
    _rel, exported, _warnings = _gameplay(bio4, col, POPSTAR)
    assert exported == []


def test_edited_hair_reaches_pop_star_gameplay_with_its_bones(bio4, _clean_scene):  # noqa: F811
    col = _import(bio4, POPSTAR)
    _nudge(_part(col, "ev0103.bin"))
    rel, exported, _warnings = _gameplay(bio4, col, POPSTAR)
    files = dict(exported)
    assert rel == "Em/pl05.udas" and "pl05_004.bin" in files
    original = chararc.udas_entries(chararc.GameFiles(bio4).payload(rel))[4][1]
    exported_bones = crossrig.bone_rest_positions(files["pl05_004.bin"])
    assert set(exported_bones) == set(crossrig.bone_rest_positions(original))


def test_gameplay_tpls_name_only_the_character_s_own_pack(bio4, _clean_scene):  # noqa: F811
    """Gameplay never loads a scene's pack: a slot left on one is a missing
    texture or a crash."""
    from albam.engines.cie.tpl_io import read_tpl
    col = _import(bio4, POPSTAR)
    _nudge(_part(col, "ev0100.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, POPSTAR)
    packs = {s.pack_id for n, d in exported if n.endswith(".tpl") for s in read_tpl(d)[1]}
    assert packs == {0x01000005}


def _bone_table(bin_bytes):
    from tests.cie.synthetic_bin import bone_table
    return {(bone_id, parent) for bone_id, parent, _xyz in bone_table(bin_bytes)}


def test_the_converted_body_keeps_the_gameplay_skeleton(bio4, _clean_scene):  # noqa: F811
    """The copies came with the cutscene part's bone table record; written
    out, the gameplay body lost (93, parent 18) and baking refused it."""
    col = _import(bio4, NORMAL)
    _nudge(_part(col, "ev0100.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, NORMAL)
    original = chararc.udas_entries(chararc.GameFiles(bio4).payload("Em/pl01.udas"))[0][1]
    assert _bone_table(dict(exported)["pl01_000.bin"]) >= _bone_table(original)


def test_the_face_s_new_textures_work_with_either_head_tpl(bio4, _clean_scene):  # noqa: F811
    """The game draws Pop Star's face with the 4-slot head .tpl in pl05 and
    the 7-slot one in pl15 (slots 4-6 there are hair): the converted face's
    textures went to 4-6 and showed hair in game."""
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.engines.cie.tpl_io import read_tpl
    col = _import(bio4, POPSTAR)
    _nudge(_part(col, "ev0101.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, POPSTAR)
    files = dict(exported)
    face = Re4UhdBin.from_bytes(files["pl05_002.bin"])
    face._read()
    slots = ("diffuse_map", "bump_map", "opacity_map", "custom_specular_map")
    used = {getattr(m, s) for m in face.materials for s in slots if getattr(m, s) != 0xFF}
    assert not used & {4, 5, 6}
    short, long_ = (read_tpl(files[n])[1] for n in ("pl05_005.tpl", "pl05_007.tpl"))
    assert [(s.pack_id, s.texture_id) for s in short[7:]] == [(s.pack_id, s.texture_id) for s in long_[7:]]
    assert len(long_) > 7


def test_the_cutscene_body_s_fingers_stay_out_of_the_gameplay_body(bio4, _clean_scene):  # noqa: F811
    col = _import(bio4, NORMAL)
    _nudge(_part(col, "ev0100.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, NORMAL)
    files = dict(exported)
    original = chararc.udas_entries(chararc.GameFiles(bio4).payload("Em/pl01.udas"))[0][1]
    assert crossrig.weighted_bones(files["pl01_000.bin"]) <= crossrig.weighted_bones(original)


def test_the_eyes_reach_gameplay_on_bones_their_part_uses(bio4, _clean_scene):  # noqa: F811
    """Only what gameplay draws in another part (the fingers, in the hand
    parts) is left out; the eyes' bones fold onto bones their part uses."""
    col = _import(bio4, POPSTAR)
    _nudge(_part(col, "ev0102.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, POPSTAR)
    files = dict(exported)
    original = chararc.udas_entries(chararc.GameFiles(bio4).payload("Em/pl05.udas"))[2][1]
    assert crossrig.weighted_bones(files["pl05_002.bin"]) <= crossrig.weighted_bones(original)
    assert not any("nothing of the edited cutscene part" in w for w in _warnings)


def test_two_cutscene_parts_join_one_gameplay_part(bio4, _clean_scene):  # noqa: F811
    col = _import(bio4, NORMAL)
    _nudge(_part(col, "ev0103.bin"))
    _nudge(_part(col, "ev0105.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, NORMAL)
    assert [n for n, _d in exported].count("pl01_004.bin") == 1


def test_one_export_covers_cutscenes_gameplay_and_the_twin(bio4, _clean_scene, tmp_path):  # noqa: F811
    col = _import(bio4, POPSTAR)
    _nudge(_part(col, "ev0103.bin"))
    vfs = bpy.context.scene.albam.vfs
    vfs.file_list_selected_index = next(i for i, vf in enumerate(vfs.file_list)
                                        if vf.is_root and vf.display_name.startswith("s117s00"))
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    targets = {b.target.split("#")[0] for b in chararc.read_arc(out.read_bytes()).bindings}
    assert {f"evd:{POPSTAR}", "udas:Em/pl05.udas", "udas:Em/pl15.udas"} <= targets


def test_the_normal_outfit_reaches_pl21_without_its_face(bio4, _clean_scene, tmp_path):  # noqa: F811
    """pl21 (the normal outfit with meshes of its own) gets the body; its face
    stays its own - pl01's face grimaces with pl21's facial animations."""
    col = _import(bio4, NORMAL)
    _nudge(_part(col, "ev0100.bin"))
    _nudge(_part(col, "ev0101.bin"))
    vfs = bpy.context.scene.albam.vfs
    vfs.file_list_selected_index = next(i for i, vf in enumerate(vfs.file_list)
                                        if vf.is_root and vf.display_name.startswith("r117s00"))
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    targets = {b.target for b in chararc.read_arc(out.read_bytes()).bindings}
    assert "udas:Em/pl21.udas#000" in targets
    assert not {"udas:Em/pl21.udas#002", "udas:Em/pl21.udas#003"} & targets
    assert "udas:Em/pl01.udas#002" in targets


def _reach(bin_bytes):
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    return max(abs(v.x) for v in parsed.vertex_positions)


def test_the_cutscene_body_s_hands_stay_out_of_the_gameplay_body(bio4, _clean_scene):  # noqa: F811
    """Ashley's cutscene body carries her hands; gameplay draws them in the
    hand parts (rigid on bones 10/16), and its body only touches those bones
    at the wrists, so they are not foreign to it: the cutscene hands went in
    whole and showed on top of the animated ones (in game, 03/12/2026)."""
    col = _import(bio4, NORMAL)
    _nudge(_part(col, "ev0100.bin"))
    _rel, exported, _warnings = _gameplay(bio4, col, NORMAL)
    original = chararc.udas_entries(chararc.GameFiles(bio4).payload("Em/pl01.udas"))[0][1]
    assert _reach(dict(exported)["pl01_000.bin"]) <= _reach(original) + 10


def test_new_geometry_on_the_hand_bones_stays_in_the_gameplay_body(bio4, _clean_scene):  # noqa: F811
    """Only the game's own hands leave: a jacket's cuffs, weighted to the
    hand bones as they should be, were cut off with them (in game, 03/12)."""
    import bmesh
    from albam.engines.cie.mesh import GLOBAL_SCALE
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    col = _import(bio4, NORMAL)
    mesh = assembly.asset_meshes(_part(col, "ev0100.bin"))[0]
    names = {g.index: g.name for g in mesh.vertex_groups}
    wrist = next(v.co.copy() for v in mesh.data.vertices
                 if v.groups and names[max(v.groups, key=lambda g: g.weight).group] == "10")
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    deform = bm.verts.layers.deform.verify()
    group = mesh.vertex_groups["10"].index
    from mathutils import Vector
    corners = [bm.verts.new(wrist + Vector(d)) for d in ((0.004, 0, 0), (0, 0.004, 0), (0, 0, 0.004))]
    for vert in corners:
        vert[deform][group] = 1.0
    bm.faces.new(corners)
    bm.to_mesh(mesh.data)
    bm.free()
    _rel, exported, _warnings = _gameplay(bio4, col, NORMAL)
    body = Re4UhdBin.from_bytes(dict(exported)["pl01_000.bin"])
    body._read()
    target = (wrist.x / GLOBAL_SCALE, wrist.z / GLOBAL_SCALE, -wrist.y / GLOBAL_SCALE)
    nearest = min(sum((a - b) ** 2 for a, b in zip((v.x, v.y, v.z), target)) ** 0.5
                  for v in body.vertex_positions)
    assert nearest < 15, "the new triangle at the wrist is in the gameplay body"
