"""Simple view: one editable object per group (Head / Body / Hands), split
back into the game's parts on export (albam.engines.cie.assembly)."""
import json
import os

import bpy
import pytest

from albam.engines.cie import assembly, replace
from tests.cie.lfs_paths import resolve_archive_hashes
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

DATASETS_DIR = os.path.join(os.path.dirname(__file__), "datasets")
with open(os.path.join(DATASETS_DIR, "bin_serialization_hashes.json")) as f:
    DATASET = json.load(f)


def pytest_generate_tests(metafunc):
    if "local_app_id" in metafunc.fixturenames and "local_archive_path_hash" in metafunc.fixturenames:
        metafunc.parametrize(("local_app_id", "local_archive_path_hash"),
                             [(d["app_id"], d["archive_path_hash"]) for d in DATASET],
                             ids=[f"{d['app_id']}-{d['archive_path_hash']}" for d in DATASET],
                             scope="session")


def _simple(local_app_id, archive_path):
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = local_app_id
    root = vfs.add_real_file(local_app_id, archive_path)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    col, _ = assembly.import_character(bpy.context, root)
    return col, assembly.build_group_objects(bpy.context, col)


def _cleanup():
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            for o in list(col.all_objects):
                bpy.data.objects.remove(o)
            bpy.data.collections.remove(col)


@pytest.fixture
def character(game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    try:
        yield _simple(local_app_id, path)
    finally:
        _cleanup()


def _show_collection_of(obj):
    """Click the eye of the collection holding `obj` (pl16 Body...), hidden
    while the group object stands for its parts."""
    for c in obj.users_collection:
        assembly._layer_collection(bpy.context.view_layer.layer_collection, c).hide_viewport = False


def _parts_by_name(col):
    return {os.path.basename(a.albam_asset.relative_path): a for a in assembly.assembly_assets(col)}


def test_each_group_becomes_one_object_standing_for_its_parts(character):
    col, gobjs = character
    covered = assembly.parts_behind_group_objects(col)
    game_group = {key: group for key, _label, group, _which in assembly.SIMPLE_GROUPS}
    for gobj in gobjs:
        parts = assembly.group_object_parts(gobj)
        expected = game_group[gobj[assembly.GROUP_OBJECT_PROPERTY]]
        assert parts and all(p.get(assembly.GROUP_PROPERTY) == expected for p in parts)
        assert len(gobj.data.vertices) == sum(len(m.data.vertices)
                                              for p in parts for m in assembly.asset_meshes(p))
        assert all(not m.visible_get() for p in parts for m in assembly.asset_meshes(p))
    assert all(a.name in covered for a in assembly.assembly_assets(col)
               if a.get(assembly.GROUP_PROPERTY) in ("head", "body", "hands"))


def test_revealing_hidden_objects_does_not_bring_the_parts_back(character):
    """Alt+H (Show Hidden) after Import whole character showed every game
    part on top of the Head / Body / Hands objects: two bodies in the
    viewport. The parts stay out of sight until their collection is shown."""
    col, gobjs = character
    for obj in bpy.context.view_layer.objects:  # what Alt+H does (needs a 3D view to run)
        obj.hide_set(False)
    for gobj in gobjs:
        assert gobj.visible_get()
        for p in assembly.group_object_parts(gobj):
            assert not any(m.visible_get() for m in assembly.asset_meshes(p)), p.name


def test_the_hair_is_an_object_of_its_own(character):
    col, gobjs = character
    by_key = {g[assembly.GROUP_OBJECT_PROPERTY]: g for g in gobjs}
    if "hair" not in by_key:
        return  # this archive's head group has no separate hair
    hair = set(by_key["hair"][assembly.PARTS_PROPERTY])
    head = set(by_key["head"][assembly.PARTS_PROPERTY])
    assert hair and head and not hair & head


def test_hair_is_told_apart_in_two_and_three_part_heads():
    from types import SimpleNamespace

    def part(n_materials):
        return SimpleNamespace(type="MESH", data=SimpleNamespace(materials=[None] * n_materials))
    leon = [part(6), part(1), part(39)]                    # head, face, hair
    assert assembly.hair_parts(leon) == [leon[2]]
    ada_dress = [part(4), part(40)]                        # pl02: head+face in one, hair
    assert assembly.hair_parts(ada_dress) == [ada_dress[1]]
    plain = [part(6), part(2)]                             # a head and a face: no hair
    assert assembly.hair_parts(plain) == []
    assert assembly.hair_parts([part(40)]) == []


def test_an_untouched_character_syncs_to_nothing(character):
    col, _gobjs = character
    assert assembly.sync_assembly(col) == []
    assert all(assembly.is_unedited(a) for a in assembly.assembly_assets(col))


def test_replacing_a_group_object_fills_its_main_part_and_hides_the_rest(character):
    col, gobjs = character
    gobj = max(gobjs, key=lambda g: len(g[assembly.PARTS_PROPERTY]))
    parts = assembly.group_object_parts(gobj)
    mesh = bpy.data.meshes.new("albam-test-newgroup")
    mesh.from_pydata([(0, 0, 1.5), (0.1, 0, 1.5), (0, 0.1, 1.6), (0.1, 0.1, 1.6)], [], [(0, 1, 3, 2)])
    new = bpy.data.objects.new("albam-test-newgroup", mesh)
    bpy.context.scene.collection.objects.link(new)
    replace.replace_group_object([new], gobj)
    changed = assembly.sync_assembly(col)
    assert parts[0] in changed and not parts[0].get(replace.HIDDEN_PROPERTY)
    for other in parts[1:]:
        assert other.get(replace.HIDDEN_PROPERTY)
    assert len(assembly.asset_meshes(parts[0])[0].data.vertices) == 4
    assert assembly.sync_assembly(col) == [], "a second sync with nothing new changes nothing"


def test_a_group_hidden_in_the_viewport_exports_as_nothing_when_asked(character):
    col, gobjs = character
    gobj = gobjs[0]
    before = len(gobj.data.vertices)
    gobj.hide_set(True)
    changed = assembly.sync_assembly(col, visible_only=True)
    parts = assembly.group_object_parts(gobj)
    assert set(parts) <= set(changed) and all(p.get(replace.HIDDEN_PROPERTY) for p in parts)
    assert len(gobj.data.vertices) == before, "the object's own geometry is untouched"


def test_temporary_hiding_leaves_the_scene_as_it_was(character):
    from albam.registry import blender_registry
    col, _gobjs = character
    covered = assembly.parts_behind_group_objects(col)
    loose = [a for a in assembly.assembly_assets(col) if a.name not in covered]
    if not loose:
        return  # every part is behind a group object in this archive
    asset = loose[0]
    mesh = assembly.asset_meshes(asset)[0]
    data, groups = mesh.data, [g.name for g in mesh.vertex_groups]
    weighted = sum(1 for v in data.vertices if v.groups)
    with replace.temporarily_hidden(asset):
        vfiles = blender_registry.export_registry[("re4uhd", "bin")](asset)
    assert mesh.data == data and [g.name for g in mesh.vertex_groups] == groups
    assert weighted and sum(1 for v in data.vertices if v.groups) == weighted, "the part's weights survive"
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(vfiles[0].data_bytes)
    parsed._read()
    assert len(parsed.vertex_positions) == 3


def test_a_part_over_the_corner_limit_spills_whole_islands(monkeypatch):
    """Two disjoint quads: with a limit of 4 corners, the second quad moves
    to the next part instead of overflowing the first."""
    mesh = bpy.data.meshes.new("albam-test-spill")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
                      (3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0)], [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    obj = bpy.data.objects.new("albam-test-spill", mesh)
    try:
        monkeypatch.setattr(assembly, "MAX_PART_CORNERS", 4)
        parts = assembly._partition(obj, 2)
        assert sorted(len(v) for v in parts.values()) == [1, 1]
        with pytest.raises(ValueError, match="reduce it to about"):
            assembly._partition(obj, 1)
        # A part the game draws rigidly is no place for the rest.
        with pytest.raises(ValueError, match="reduce it to about"):
            assembly._partition(obj, 2, targets={0})
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)


def test_a_group_put_away_to_edit_its_parts_directly_keeps_those_edits(character):
    """The modder hid "pl16 Body" and replaced pl16_000's mesh directly, with
    "Export only visible meshes" on: the hidden group object made export
    hide the whole body in game, and the part's own edit was never used."""
    from albam.engines.cie.chararc_ui import export_whole_character
    col, gobjs = character
    by_key = {g[assembly.GROUP_OBJECT_PROPERTY]: g for g in gobjs}
    body = by_key.get("body")
    if body is None:
        return
    main = assembly.group_object_parts(body)[0]
    mesh = assembly.asset_meshes(main)[0]
    body.hide_set(True)
    _show_collection_of(mesh)
    mesh.hide_set(False)
    for v in mesh.data.vertices:
        v.co.z += 0.01
    assert assembly.worked_on_part_by_part(body)
    settings = bpy.context.scene.albam.export_settings
    before = getattr(settings, "export_visible", False)
    settings.export_visible = True
    try:
        files, _skipped = export_whole_character(col)
    finally:
        settings.export_visible = before
    names = [n for n, _d in files]
    assert os.path.basename(main.albam_asset.relative_path) in names
    assert not any(p.get(replace.HIDDEN_PROPERTY) for p in assembly.group_object_parts(body))


def test_a_new_mesh_named_ahead_of_the_original_keeps_the_part_s_bones(character):
    """Ada's body: the modder's "ASkin" sorted ahead of the imported mesh in
    the part, and the exporter took the part's header and bone table from
    it - none - so the body was written with no bones. The original was
    hidden, so it must not be written either."""
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    col, gobjs = character
    body = next((g for g in gobjs if g[assembly.GROUP_OBJECT_PROPERTY] == "body"), None)
    if body is None:
        return
    part = assembly.group_object_parts(body)[0]
    orig = assembly.asset_meshes(part)[0]
    me = bpy.data.meshes.new("ASkin")
    me.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0), (0.1, 0.1, 0)], [], [(0, 1, 3, 2)])
    me.uv_layers.new(name="uv")
    me.materials.append(orig.data.materials[0])
    skin = bpy.data.objects.new("ASkin", me)
    for c in orig.users_collection:
        c.objects.link(skin)
    skin.parent = orig.parent
    mod = next((m for m in orig.modifiers if m.type == "ARMATURE"), None)
    if mod:
        skin.modifiers.new("Armature", "ARMATURE").object = mod.object
    skin.vertex_groups.new(name="0").add([0, 1, 2, 3], 1.0, "REPLACE")
    body.hide_set(True)
    _show_collection_of(orig)
    orig.hide_set(True)
    assert assembly.asset_meshes(part)[0] is skin          # sorts first, as in the scene
    settings = bpy.context.scene.albam.export_settings
    before = getattr(settings, "export_visible", False)
    settings.export_visible = True
    try:
        files, _ = export_whole_character(col)
    finally:
        settings.export_visible = before
    data = dict(files)[os.path.basename(part.albam_asset.relative_path)]
    b = Re4UhdBin.from_bytes(data)
    b._read()
    assert len(b.bones) == len(orig.get("cie.bone_ids")), "the part kept its whole bone table"
    assert len(b.vertex_positions) <= 8, "only the new quad: the hidden original was left out"


def test_a_mesh_carrying_another_part_s_record_does_not_change_the_skeleton(character):
    """Ada's model, built from a copy of pl16_000, went into pl16_010: the
    exporter took its (pl16_000) record and re-parented pl16_010's repeated
    root bone - the game crashed."""
    from collections import Counter
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    col, gobjs = character
    body = next((g for g in gobjs if g[assembly.GROUP_OBJECT_PROPERTY] == "body"), None)
    parts = assembly.group_object_parts(body) if body else []
    if len(parts) < 2:
        return
    donor, target = assembly.asset_meshes(parts[0])[0], parts[1]
    orig = assembly.asset_meshes(target)[0]
    want = Counter(zip(orig["cie.bone_ids"], orig["cie.bone_parents"]))
    me = bpy.data.meshes.new("ASkin")
    me.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
    me.uv_layers.new(name="uv")
    me.materials.append(orig.data.materials[0])
    skin = bpy.data.objects.new("ASkin", me)
    for c in orig.users_collection:
        c.objects.link(skin)
    skin.parent = orig.parent
    for key in donor.keys():
        if key.startswith("cie."):
            skin[key] = donor[key]                                  # the other part's record
    skin.vertex_groups.new(name="0").add([0, 1, 2], 1.0, "REPLACE")
    body.hide_set(True)
    _show_collection_of(orig)
    orig.hide_set(True)
    settings = bpy.context.scene.albam.export_settings
    before = getattr(settings, "export_visible", False)
    settings.export_visible = True
    try:
        files, _ = export_whole_character(col)
    finally:
        settings.export_visible = before
    b = Re4UhdBin.from_bytes(dict(files)[os.path.basename(target.albam_asset.relative_path)])
    b._read()
    have = Counter((bn.bone_id, bn.parent) for bn in b.bones)
    assert all(have[k] >= n for k, n in want.items()), "the part's own skeleton was kept"


def test_an_edited_group_object_keeps_its_weights_in_the_parts(character):
    """Writing a group object back into its parts put the new mesh in the
    part and then cleared the part's vertex groups - which clears the
    weights of the mesh it holds, the new one: an edited body exported
    whole on bone 0 and stood in the T-pose in game (02/12/2026)."""
    col, gobjs = character
    gobj = max(gobjs, key=lambda g: len(g.data.vertices))
    weighted = sum(1 for v in gobj.data.vertices if any(g.weight > 0 for g in v.groups))
    assert weighted == len(gobj.data.vertices)
    for v in gobj.data.vertices:
        v.co.z += 0.001
    changed = assembly.sync_group(gobj)
    assert changed
    for part in changed:
        for m in assembly.asset_meshes(part):
            assert all(any(g.weight > 0 for g in v.groups) for v in m.data.vertices), part.name


def test_a_piece_moved_into_a_hidden_part_keeps_its_weights(character):
    """A spill into a part hidden in game makes the piece that part's whole
    mesh (_add_piece_to_part, replaces=True): the swap kept the names but
    cleared the weights the piece's mesh carries."""
    col, _gobjs = character
    part = next(a for a in assembly.assembly_assets(col) if assembly.asset_meshes(a))
    replace.hide_part(part)
    mesh = bpy.data.meshes.new("albam-test-piece")
    mesh.from_pydata([(0, 0, 1.5), (0.1, 0, 1.5), (0, 0.1, 1.6)], [], [(0, 1, 2)])
    piece = bpy.data.objects.new("albam-test-piece", mesh)
    bpy.context.scene.collection.objects.link(piece)
    piece.vertex_groups.new(name="2").add([0, 1, 2], 1.0, "REPLACE")
    assembly._add_piece_to_part(piece, part, replaces=True)
    receiver = assembly.asset_meshes(part)[0]
    assert all(v.groups for v in receiver.data.vertices)
    assert [g.name for g in receiver.vertex_groups] == ["2"]


def _sphere(name, smooth):
    import bmesh
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=1.0)
    bm.to_mesh(me)
    bm.free()
    me.polygons.foreach_set("use_smooth", [smooth] * len(me.polygons))
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def test_a_flat_shaded_mesh_is_named_with_what_shade_smooth_saves():
    """Leon's RE8 body came in flat shaded: every face its own normal, so each
    vertex was written 3-5 times and the strips broke at every triangle -
    177229 face corners, about 109000 once smooth."""
    flat, smooth = _sphere("albam-test-flat", False), _sphere("albam-test-smooth", True)
    try:
        before = assembly.estimate_corners(flat.data)
        note = assembly.flat_shading_note([flat, smooth])
        assert "albam-test-flat" in note and "albam-test-smooth" not in note
        assert "Shade Smooth" in note and str(before) in note
        assert not any(p.use_smooth for p in flat.data.polygons), "the mesh itself is left as it was"
        assert assembly.flat_shading_note([smooth]) == ""
    finally:
        for obj in (flat, smooth):
            me = obj.data
            bpy.data.objects.remove(obj)
            bpy.data.meshes.remove(me)
