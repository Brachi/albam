"""bpy.ops.albam.export_character_arc, driven end to end for RE4UHD.

Import a model from the install through the real import operator, edit it,
export it, package it as a character .arc - and check the package holds only
the edited entry and bakes back into an archive identical to the original
except for that entry. Needs --game-dir (re4uhd).
"""
import json
import os

import bpy

from tests.skip_policy import skip_missing

from tests.cie.lfs_paths import resolve_archive_hashes
from tests.cie.test_bin_serialization import _is_mesh_bin
from tests.cie.test_pack_operator import _clean_scene, _exported_root_names  # noqa: F401

DATASETS_DIR = os.path.join(os.path.dirname(__file__), "datasets")
with open(os.path.join(DATASETS_DIR, "bin_serialization_hashes.json")) as f:
    DATASET = json.load(f)


def pytest_generate_tests(metafunc):
    if "local_app_id" in metafunc.fixturenames and "local_archive_path_hash" in metafunc.fixturenames:
        metafunc.parametrize(("local_app_id", "local_archive_path_hash"),
                             [(d["app_id"], d["archive_path_hash"]) for d in DATASET],
                             ids=[f"{d['app_id']}-{d['archive_path_hash']}" for d in DATASET],
                             scope="session")


def _import_and_export(local_app_id, archive_path, edit):
    from albam.engines.cie.mesh import AUTO_TPL
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = local_app_id
    root = vfs.add_real_file(local_app_id, archive_path)
    models = [vf for vf in vfs.file_list
              if vf.tree_node.root_id == root.name and not vf.is_root and
              vf.display_name.lower().endswith(".bin") and _is_mesh_bin(vf.get_bytes())]
    assert models, "this archive should hold a mesh .bin"
    vfile = models[0]
    bpy.context.scene.albam.import_options_bin.tpl_file_id = AUTO_TPL
    vfs.file_list_selected_index = vfs.file_list.find(vfile.name)
    assert bpy.ops.albam.import_vfile() == {"FINISHED"}

    if edit:
        obj = next(o for o in bpy.data.objects if o.type == "MESH")
        for v in obj.data.vertices:
            v.co.z += 0.01

    exportable = bpy.context.scene.albam.exportable
    exportable.file_list_selected_index = 0
    before = _exported_root_names()
    assert bpy.ops.albam.export() == {"FINISHED"}
    new_root = next(iter(_exported_root_names() - before))
    exported = bpy.context.scene.albam.exported
    exported.file_list_selected_index = exported.file_list.find(new_root)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    return vfile


def test_an_edited_model_becomes_a_package_holding_only_the_edit(
        game_root, local_app_id, local_archive_path_hash, _clean_scene, tmp_path):  # noqa: F811
    from albam.engines.cie import chararc
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    bio4, rel = chararc.bio4_relative(archive_path)
    if bio4 is None:
        skip_missing("this dataset's archive is not inside a BIO4 folder")

    vfile = _import_and_export(local_app_id, archive_path, edit=True)
    assert bpy.ops.albam.export_character_arc.poll()
    out = tmp_path / "Character.arc"
    result = bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="test", author="tests")
    assert result == {"FINISHED"}

    arc = chararc.read_arc(out.read_bytes())
    index = int(vfile.display_name.rsplit(".", 1)[0].rpartition("_")[2])
    udas_targets = [b.target for b in arc.bindings if b.target.startswith("udas:")]
    assert udas_targets == [chararc.make_target("udas", rel, index)], (
        "only the edited model should be in the package")
    assert arc.meta["author"] == "tests" and arc.meta["source_archive"] == rel

    game = chararc.GameFiles(bio4)
    baked = chararc.bake([arc], game).outputs[rel]
    original = chararc.udas_entries(game.payload(rel))
    after = chararc.udas_entries(baked)
    assert len(after) == len(original)
    changed = [i for i, (a, b) in enumerate(zip(original, after)) if a != b]
    assert changed == [index]


def test_an_edit_of_pop_star_ashley_also_goes_to_her_second_copy(
        pytestconfig, _clean_scene, tmp_path):  # noqa: F811
    """Pop Star Ashley ships twice (pl05 and pl15, same meshes); the game
    showed pl15 while a mod replaced only pl05."""
    from albam.engines.cie import chararc
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl05.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl05.udas is not in this install")
    _import_and_export("re4uhd", path, edit=True)
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    targets = {b.target.split("#")[0] for b in chararc.read_arc(out.read_bytes()).bindings}
    assert {"udas:Em/pl05.udas", "udas:Em/pl15.udas"} <= targets


def test_an_unedited_model_packages_at_most_its_own_entry(
        game_root, local_app_id, local_archive_path_hash, _clean_scene, tmp_path):  # noqa: F811
    """An unedited export is not byte-identical to the shipped .bin (strip
    order and normal clustering may differ - the round trip albam guarantees
    is geometric), so the model's own entry may be packaged. Nothing else
    may: untouched textures are not exported and other entries not bound."""
    from albam.engines.cie import chararc
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    bio4, rel = chararc.bio4_relative(archive_path)
    if bio4 is None:
        skip_missing("this dataset's archive is not inside a BIO4 folder")
    vfile = _import_and_export(local_app_id, archive_path, edit=False)
    out = tmp_path / "Unedited.arc"
    result = bpy.ops.albam.export_character_arc(filepath=str(out))
    index = int(vfile.display_name.rsplit(".", 1)[0].rpartition("_")[2])
    if result == {"CANCELLED"}:
        assert not out.exists()   # byte-identical export: nothing to package
        return
    arc = chararc.read_arc(out.read_bytes())
    assert [b.target for b in arc.bindings] == [chararc.make_target("udas", rel, index)]


def test_new_face_textures_resolve_alike_in_both_head_tpls_of_pl15(
        pytestconfig, _clean_scene, tmp_path):  # noqa: F811
    """Cowgirl Ashley: a face imported with the 4-slot head .tpl (as older
    scenes have it) got its new textures at slots 4-5. pl15 draws the face
    with its 7-slot head .tpl, where 4-5 are hair: the face showed hair."""
    from albam.engines.cie import chararc
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.engines.cie.tpl_io import read_tpl
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl05.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl05.udas is not in this install")
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", path)
    in_root = [vf for vf in vfs.file_list if vf.tree_node.root_id == root.name]
    face = next(vf for vf in in_root if vf.display_name == "pl05_002.bin")
    short = next(vf for vf in in_root if vf.display_name == "pl05_005.tpl")
    vfs.file_list_selected_index = vfs.file_list.find(face.name)
    from albam.engines.cie.mesh import AUTO_TPL
    bpy.context.scene.albam.import_options_bin.tpl_file_id = short.name
    try:
        assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    finally:
        bpy.context.scene.albam.import_options_bin.tpl_file_id = AUTO_TPL
    new = bpy.data.images.new("cowgirl_face", 64, 64)
    for obj in (o for o in bpy.data.objects if o.type == "MESH"):
        for mat in obj.data.materials:
            for node in mat.node_tree.nodes:
                if getattr(node, "image", None) is not None:
                    node.image = new
    exportable = bpy.context.scene.albam.exportable
    exportable.file_list_selected_index = 0
    before = _exported_root_names()
    assert bpy.ops.albam.export() == {"FINISHED"}
    exported = bpy.context.scene.albam.exported
    new_root = next(iter(_exported_root_names() - before))
    exported.file_list_selected_index = exported.file_list.find(new_root)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    baked = chararc.bake([chararc.read_arc(out.read_bytes())], game).outputs
    pl15 = chararc.udas_entries(baked["Em/pl15.udas"])
    face_bin = Re4UhdBin.from_bytes(pl15[2][1])
    face_bin._read()
    used = {getattr(m, s) for m in face_bin.materials
            for s in ("diffuse_map", "bump_map", "opacity_map", "custom_specular_map")} - {0xFF}
    heads = [[(s.pack_id, s.texture_id) for s in read_tpl(pl15[i][1])[1]] for i in (4, 7)]
    for slot in used:
        assert all(slot < len(h) for h in heads) and heads[0][slot] == heads[1][slot], slot


def test_an_edited_pop_star_hand_also_fills_the_pose_only_pl15_has(
        pytestconfig, _clean_scene, tmp_path):  # noqa: F811
    from albam.engines.cie import chararc
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl05.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl05.udas is not in this install")
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", path)
    hand = next(vf for vf in vfs.file_list
                if vf.tree_node.root_id == root.name and vf.display_name == "pl05_014.bin")
    vfs.file_list_selected_index = vfs.file_list.find(hand.name)
    assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    for obj in (o for o in bpy.data.objects if o.type == "MESH"):
        for v in obj.data.vertices:
            v.co.z += 0.01
    exportable = bpy.context.scene.albam.exportable
    exportable.file_list_selected_index = 0
    before = _exported_root_names()
    assert bpy.ops.albam.export() == {"FINISHED"}
    new_root = next(iter(_exported_root_names() - before))
    exported = bpy.context.scene.albam.exported
    exported.file_list_selected_index = exported.file_list.find(new_root)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    arc = chararc.read_arc(out.read_bytes())
    blobs = {b.target: arc.blobs[b.blob] for b in arc.bindings}
    assert blobs["udas:Em/pl15.udas#010"] == blobs["udas:Em/pl05.udas#014"]


def test_a_hand_imported_with_the_head_tpl_still_gets_its_new_texture(
        pytestconfig, _clean_scene, tmp_path):  # noqa: F811
    """Cowgirl Ashley's pl05_014 hand sat in an older scene bound to the head's
    7-slot .tpl: its new skin was written as a slot of that .tpl, while the
    game draws the hands with the body's (slot 11 there: a bump map)."""
    from albam.engines.cie import chararc
    from albam.engines.cie.mesh import AUTO_TPL
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.engines.cie.tpl_io import read_tpl
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl05.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl05.udas is not in this install")
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", path)
    in_root = [vf for vf in vfs.file_list if vf.tree_node.root_id == root.name]
    hand = next(vf for vf in in_root if vf.display_name == "pl05_014.bin")
    head = next(vf for vf in in_root if vf.display_name == "pl05_007.tpl")
    vfs.file_list_selected_index = vfs.file_list.find(hand.name)
    bpy.context.scene.albam.import_options_bin.tpl_file_id = head.name
    try:
        assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    finally:
        bpy.context.scene.albam.import_options_bin.tpl_file_id = AUTO_TPL
    new = bpy.data.images.new("cowgirl_hands", 64, 64)
    for obj in (o for o in bpy.data.objects if o.type == "MESH"):
        for mat in obj.data.materials:
            for node in mat.node_tree.nodes:
                if getattr(node, "image", None) is not None:
                    node.image = new
    exportable = bpy.context.scene.albam.exportable
    exportable.file_list_selected_index = 0
    before = _exported_root_names()
    assert bpy.ops.albam.export() == {"FINISHED"}
    new_root = next(iter(_exported_root_names() - before))
    exported = bpy.context.scene.albam.exported
    exported.file_list_selected_index = exported.file_list.find(new_root)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    out = tmp_path / "Ashley.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    baked = chararc.bake([chararc.read_arc(out.read_bytes())], game).outputs
    entries = chararc.udas_entries(baked["Em/pl05.udas"])
    original_count = len(chararc.pack_info(game.payload("ImagePackHD/01000005.pack.yz2"))[1])
    body = read_tpl(entries[1][1])[1]
    bin_ = Re4UhdBin.from_bytes(entries[14][1])
    bin_._read()
    used = {m.diffuse_map for m in bin_.materials}
    assert used and all(s < len(body) and body[s].texture_id >= original_count for s in used)
