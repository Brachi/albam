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
