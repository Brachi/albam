"""Replacing a character's model with an external one (albam.engines.cie.replace).

The weight/material tests build small meshes in Blender; the part tests
import a real character through --game-dir (hashed dataset).
"""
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


def _grid(name, n=6, z=0.0):
    """An n x n quad grid in XY at height z, linked to the scene."""
    verts = [(x / (n - 1), y / (n - 1), z) for y in range(n) for x in range(n)]
    faces = [(y * n + x, y * n + x + 1, (y + 1) * n + x + 1, (y + 1) * n + x)
             for y in range(n - 1) for x in range(n - 1)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


@pytest.fixture
def made():
    objs = []
    yield objs
    for o in objs:
        if o.name in bpy.data.objects:
            bpy.data.objects.remove(o)


# ----------------------------------------------------------- weights
def test_weights_come_from_the_nearest_original_surface(made):
    src = _grid("albam-test-src")
    made.append(src)
    left, right = src.vertex_groups.new(name="3"), src.vertex_groups.new(name="7")
    for v in src.data.vertices:
        (left if v.co.x < 0.5 else right).add([v.index], 1.0, "REPLACE")
    dst = _grid("albam-test-dst", n=4, z=0.01)
    made.append(dst)
    dst.vertex_groups.new(name="Spine").add([0], 1.0, "REPLACE")       # foreign name, dropped
    assert replace.transfer_weights(dst, [src]) == len(dst.data.vertices)
    names = {g.index: g.name for g in dst.vertex_groups}
    assert set(names.values()) <= {"3", "7"}
    corner = {names[g.group]: g.weight for g in dst.data.vertices[0].groups}
    assert corner == {"3": pytest.approx(1.0)}
    for v in dst.data.vertices:
        assert len(v.groups) <= replace.MAX_INFLUENCES
        assert sum(g.weight for g in v.groups) == pytest.approx(1.0, abs=1e-4)


def test_fitting_weights_keeps_three_bones_and_255_combinations(made):
    obj = _grid("albam-test-fit", n=30)
    made.append(obj)
    import random
    rng = random.Random(4)
    groups = [obj.vertex_groups.new(name=str(i)) for i in range(5)]
    for v in obj.data.vertices:          # smooth, 5-bone weights: hundreds of combinations
        for g in groups:
            g.add([v.index], rng.uniform(0.05, 1.0), "REPLACE")
    assert replace.count_weight_maps([obj]) > 255
    step, maps, influences = replace.fit_weights([obj])
    assert maps <= 255 and influences <= 3
    assert replace.count_weight_maps([obj], step=1) == maps
    for v in obj.data.vertices:
        assert len(v.groups) <= 3
        assert sum(g.weight for g in v.groups) == pytest.approx(1.0, abs=1e-6)


# ----------------------------------------------------------- materials
def test_a_principled_material_is_found_and_rewired(made):
    obj = _grid("albam-test-mat")
    made.append(obj)
    img = bpy.data.images.new("albam-test-base.png", 4, 4)
    nrm = bpy.data.images.new("albam-test-normal.png", 4, 4)
    mat = bpy.data.materials.new("albam-test-fbx")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    t1 = mat.node_tree.nodes.new("ShaderNodeTexImage")
    t1.image = img
    t2 = mat.node_tree.nodes.new("ShaderNodeTexImage")
    t2.image = nrm
    nm = mat.node_tree.nodes.new("ShaderNodeNormalMap")
    mat.node_tree.links.new(t1.outputs["Color"], bsdf.inputs["Base Color"])
    mat.node_tree.links.new(t2.outputs["Color"], nm.inputs["Color"])
    mat.node_tree.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    found = replace.material_images(mat)
    assert found["Diffuse BM"] == img and found["Normal NM"] == nrm
    assert found["Alpha BM"] is None
    bpy.data.materials.remove(mat)
    bpy.data.images.remove(img)
    bpy.data.images.remove(nrm)


def test_autoset_reports_re4_materials_new_textures_and_foreign_weights(made):
    """The user's own case: a mesh whose material is already RE4 (a copy of
    an imported one with a new image) used to report '0 materials converted'
    as if nothing were ready."""
    from albam.engines.cie.replace import autoset_message, autoset_re4
    group = bpy.data.node_groups.new("RE4UHD shader", "ShaderNodeTree")
    group.interface.new_socket("Diffuse BM", in_out="INPUT", socket_type="NodeSocketColor")
    mat = bpy.data.materials.new("albam-test-re4mat")
    mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    img = bpy.data.images.new("albam-test-mask.png", 4, 4)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img
    mat.node_tree.links.new(tex.outputs["Color"], node.inputs["Diffuse BM"])
    obj = _grid("albam-test-autoset")
    made.append(obj)
    obj.data.materials.append(mat)
    obj.vertex_groups.new(name="Head_Bone").add([0, 1], 1.0, "REPLACE")
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    try:
        summary = autoset_re4(bpy.context)
        assert summary["already_re4"] == 1 and summary["converted"] == 0
        assert summary["new_textures"] == ["albam-test-mask.png"]
        assert summary["foreign_weights"] == {obj.name: ["Head_Bone"]}
        text = autoset_message(summary)
        assert "1 already RE4" in text and "New textures" in text and "WARNING" in text
        props = img.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
        assert img.albam_asset.app_id == "re4uhd"
        assert props.tpl_index == -1 and props.pack_entry == "", "still a new texture for export"
    finally:
        bpy.data.materials.remove(mat)
        bpy.data.images.remove(img)
        bpy.data.node_groups.remove(group)


def test_autoset_gives_a_normal_mapped_material_the_shine_leon_s_use(made):
    """A copy of Leon's face material (no shine) with a normal map added: in
    game the normal map barely showed - RE4 shows it through specular
    highlights. Autoset copies the shine of a material with normal + shine."""
    from albam.engines.cie.replace import autoset_message, autoset_re4
    group = bpy.data.node_groups.new("RE4UHD shader", "ShaderNodeTree")
    for name in ("Diffuse BM", "Normal NM"):
        group.interface.new_socket(name, in_out="INPUT", socket_type="NodeSocketColor")

    def re4_material(name, normal=None):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        node = mat.node_tree.nodes.new("ShaderNodeGroup")
        node.node_tree = group
        if normal is not None:
            tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
            tex.image = normal
            mat.node_tree.links.new(tex.outputs["Color"], node.inputs["Normal NM"])
        return mat

    jacket = re4_material("albam-test-jacket")
    jp = jacket.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
    jp.material_flag, jp.bump_map, jp.generic_specular_map = 0x03, 4, 0
    jp.intensity_specular_r = jp.intensity_specular_g = jp.intensity_specular_b = 20
    jp.specular_scale = 45
    nrm = bpy.data.images.new("albam-test-mask-normal.png", 4, 4)
    mask = re4_material("albam-test-mask", normal=nrm)
    plain = re4_material("albam-test-plain")          # no normal map: left alone
    obj = _grid("albam-test-shine")
    made.append(obj)
    obj.data.materials.append(mask)
    obj.data.materials.append(plain)
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    try:
        # Other tests may leave Leon's real materials loaded; then the most
        # common of them wins, which is what a user's scene has anyway.
        donor = replace.specular_donor_values()
        if not any(replace.is_re4_material(m) for m in bpy.data.materials if m not in (jacket, mask, plain)):
            assert donor == (0, 20, 20, 20, 45)   # only the jacket to copy from
        summary = autoset_re4(bpy.context)
        mp = mask.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
        assert mp.material_flag & 0x02
        assert tuple(getattr(mp, f) for f in replace.SPECULAR_FIELDS) == donor
        pp = plain.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
        assert pp.generic_specular_map == 255 and pp.material_flag == 0
        assert summary["shine_added"] == ["albam-test-mask"]
        assert "Shine" in autoset_message(summary)
        mp.intensity_specular_r = 99                   # the user's own value is kept on re-run
        autoset_re4(bpy.context)
        assert mp.intensity_specular_r == 99
    finally:
        for m in (jacket, mask, plain):
            bpy.data.materials.remove(m)
        bpy.data.images.remove(nrm)
        bpy.data.node_groups.remove(group)


# ----------------------------------------------------------- real character
def _import(local_app_id, archive_path):
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = local_app_id
    root = vfs.add_real_file(local_app_id, archive_path)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    col, _ = assembly.import_character(bpy.context, root)
    return col


def _cleanup():
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)


def test_replacing_the_main_part_keeps_its_whole_bone_table(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """The regression the game crashed on: a replaced main part exported only
    the bones its new mesh was weighted to (36 of 119)."""
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.registry import blender_registry
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    try:
        col = _import(local_app_id, archive_path)
        main = max(assembly.assembly_assets(col),
                   key=lambda a: len(assembly.asset_meshes(a)[0].get("cie.bone_ids") or []))
        original = assembly.asset_meshes(main)[0]
        original_ids = sorted(set(original["cie.bone_ids"]))
        new = _grid("albam-test-newpart", n=8)
        new.matrix_world = original.matrix_world.copy()
        new.location = original.location
        props = new.data.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
        assert props.num_tpl == 0 and "cie.bone_ids" not in new.keys()
        report = replace.replace_part([new], main)
        assert report["weight_maps"] <= 255
        assert sorted(set(new["cie.bone_ids"])) == original_ids
        vfiles = blender_registry.export_registry[("re4uhd", "bin")](main)
        parsed = Re4UhdBin.from_bytes(vfiles[0].data_bytes)
        parsed._read()
        assert sorted({b.bone_id for b in parsed.bones}) == original_ids
    finally:
        _cleanup()


def test_replacing_a_whole_group_hides_the_group_s_other_parts(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    try:
        col = _import(local_app_id, archive_path)
        by_group = {}
        for a in assembly.assembly_assets(col):
            by_group.setdefault(a.get(assembly.GROUP_PROPERTY), []).append(a)
        group, parts = max(by_group.items(), key=lambda kv: len(kv[1]))
        if len(parts) < 2:
            # A model with one part per group (not every dataset archive is a
            # multi-part character): replacing a whole group is replacing the
            # part, which test_replacing_the_main_part_... already covers.
            return
        target = parts[0]
        new = _grid("albam-test-group", n=6)
        new.matrix_world = assembly.asset_meshes(target)[0].matrix_world.copy()
        report = replace.replace_part([new], target, whole_group=True)
        assert new in assembly.asset_meshes(target)
        assert sorted(report["hidden"]) == sorted(p.name for p in parts if p is not target)
        for other in parts[1:]:
            assert other.get(replace.HIDDEN_PROPERTY)
            assert [len(m.data.vertices) for m in assembly.asset_meshes(other)] == [3]
        others = [a for g, ps in by_group.items() if g != group for a in ps]
        assert not any(a.get(replace.HIDDEN_PROPERTY) for a in others), "other groups untouched"
    finally:
        _cleanup()


def test_a_hidden_part_exports_as_one_invisible_triangle(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.registry import blender_registry
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    try:
        col = _import(local_app_id, archive_path)
        part = min(assembly.assembly_assets(col),
                   key=lambda a: len(assembly.asset_meshes(a)[0].data.vertices))
        replace.hide_part(part)
        assert not assembly.is_unedited(part)
        vfiles = blender_registry.export_registry[("re4uhd", "bin")](part)
        parsed = Re4UhdBin.from_bytes(vfiles[0].data_bytes)
        parsed._read()
        assert len(parsed.vertex_positions) == 3
        positions = {(v.x, v.y, v.z) for v in parsed.vertex_positions}
        assert len(positions) == 1
    finally:
        _cleanup()


def test_autoset_fits_a_hand_weighted_part_to_the_game_s_limits(made):
    """A body weighted by hand and placed under Ada's armature had 4821
    weight combinations (the game takes 255) and nothing fitted them: only
    Replace with selection did. Autoset does now, on the part's shown meshes."""
    import random
    from albam.engines.cie.replace import autoset_message, autoset_re4
    arm = bpy.data.objects.new("albam-test-part", bpy.data.armatures.new("albam-test-part"))
    bpy.context.scene.collection.objects.link(arm)
    made.append(arm)
    arm.albam_asset.app_id = "re4uhd"
    group = bpy.data.node_groups.new("RE4UHD shader", "ShaderNodeTree")
    group.interface.new_socket("Diffuse BM", in_out="INPUT", socket_type="NodeSocketColor")
    mat = bpy.data.materials.new("albam-test-weights")
    mat.use_nodes = True
    mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = group
    obj = _grid("albam-test-heavy-weights", n=30)
    made.append(obj)
    obj.parent = arm
    obj.data.materials.append(mat)
    rng = random.Random(7)
    groups = [obj.vertex_groups.new(name=str(i)) for i in range(5)]
    for v in obj.data.vertices:
        for g in groups:
            g.add([v.index], rng.uniform(0.05, 1.0), "REPLACE")
    assert replace.count_weight_maps([obj]) > 255
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    try:
        summary = autoset_re4(bpy.context)
        assert replace.count_weight_maps([obj]) <= 255
        assert all(sum(1 for g in v.groups if g.weight > 0) <= 3 for v in obj.data.vertices)
        assert summary["weights_fitted"] and "Weights fitted" in autoset_message(summary)
    finally:
        bpy.data.materials.remove(mat)
        bpy.data.node_groups.remove(group)
