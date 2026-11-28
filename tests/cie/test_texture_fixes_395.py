"""Regression tests for the RE4UHD texture findings of issue #395.

https://github.com/Brachi/albam/issues/395 ("#377 - textures"):

1. a shared image remembered only the first importer's .tpl, so exporting a
   second model unedited treated its own texture as foreign;
2. Pack item wrote companion texture packs over shipped ones with no backup;
3. a texture imported from another model's .tpl got the template slot's info
   instead of its own;
4. (tests/cie/test_pack_writer.py) an unmatched replacement was dropped;
5. num_tpl was raised only on the model that added a texture.

Plus the weight-map budget warning (no shipped model exceeds 255).
None of these need game data.
"""
import struct
import warnings

import bpy
import pytest

APP_ID = "re4uhd"


@pytest.fixture
def image():
    img = bpy.data.images.new("albam-test-395", 4, 4)
    yield img
    bpy.data.images.remove(img)


def _props(id_block):
    return id_block.albam_custom_properties.get_custom_properties_for_appid(APP_ID)


# ---------------------------------------------------------------- 1. shared image
def test_an_image_remembers_every_tpl_it_was_imported_under(image):
    from albam.engines.cie.textures import record_tpl_slot, tpl_slot_for
    cp = _props(image)
    cp.tpl_id, cp.tpl_index = "pl00_001.tpl", 3
    record_tpl_slot(cp, "pl00_001.tpl", 3)
    record_tpl_slot(cp, "pl00_013.tpl", 3)
    assert tpl_slot_for(cp, "pl00_001.tpl") == 3
    assert tpl_slot_for(cp, "pl00_013.tpl") == 3
    assert tpl_slot_for(cp, "pl00_099.tpl") is None


def test_recording_the_same_tpl_twice_keeps_the_first_slot(image):
    from albam.engines.cie.textures import record_tpl_slot, tpl_slot_for
    cp = _props(image)
    record_tpl_slot(cp, "a.tpl", 1)
    record_tpl_slot(cp, "a.tpl", 1)
    record_tpl_slot(cp, "a.tpl", 7)
    assert tpl_slot_for(cp, "a.tpl") == 1
    assert cp.tpl_slots == "a.tpl=1"


def test_a_scene_saved_before_tpl_slots_still_resolves_its_own_slot(image):
    from albam.engines.cie.textures import tpl_slot_for
    cp = _props(image)
    cp.tpl_id, cp.tpl_index, cp.tpl_slots = "old.tpl", 4, ""
    assert tpl_slot_for(cp, "old.tpl") == 4
    assert tpl_slot_for(cp, "other.tpl") is None


def test_a_second_model_sharing_the_image_exports_it_as_its_own(image):
    """Before the fix the second .tpl's model treated the shared image as
    foreign and tried to append a duplicate slot - which here, with no .tpl
    in the VFS, fails outright instead of silently growing the file."""
    from albam.engines.cie.textures import TextureExport, record_tpl_slot
    cp = _props(image)
    cp.tpl_id, cp.tpl_index = "first.tpl", 2
    record_tpl_slot(cp, "first.tpl", 2)
    record_tpl_slot(cp, "second.tpl", 2)
    material = bpy.data.materials.new("albam-test-395-mat")
    try:
        export = TextureExport(APP_ID, "model", "second.tpl",
                               [(material, "diffuse_map", image)], {})
    finally:
        bpy.data.materials.remove(material)
    assert export.slots == {image.name: 2}
    assert export.vfiles == [] and export.num_slots is None


# ---------------------------------------------------------------- 2. backups
def test_pack_backs_up_an_original_once(tmp_path):
    from albam.blender_ui.export_panel import ORIGINAL_BACKUP_SUFFIX, _backup_original
    target = tmp_path / "01000000.pack.yz2.lfs"
    target.write_bytes(b"shipped")
    backup = _backup_original(str(target))
    assert backup == str(target) + ORIGINAL_BACKUP_SUFFIX
    target.write_bytes(b"albam output")
    # a second save must not replace the original with albam's own output
    assert _backup_original(str(target)) is None
    assert (tmp_path / (target.name + ORIGINAL_BACKUP_SUFFIX)).read_bytes() == b"shipped"


def test_pack_makes_no_backup_of_a_file_that_does_not_exist(tmp_path):
    from albam.blender_ui.export_panel import _backup_original
    assert _backup_original(str(tmp_path / "new.lfs")) is None
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------- 3. slot info
def test_a_slot_built_from_an_image_carries_the_image_s_own_info(image):
    from albam.engines.cie.structs.tpl import Tpl
    from albam.engines.cie.textures import (TplSlot, _info_from_properties, _with_size,
                                            build_tpl)
    cp = _props(image)
    cp.pixel_format_type, cp.wrap_s, cp.wrap_t = 14, 1, 2
    cp.min_filter, cp.mag_filter, cp.lod_bias = 5, 1, -0.5
    cp.enable_lod, cp.min_lod, cp.max_lod, cp.is_compressed = 1, 0, 9, 1
    info = _with_size(_info_from_properties(cp), 256, 128)
    data = build_tpl(0x78563412, [TplSlot(info, 0x01000000, 7)])
    tpl = Tpl.from_bytes(data)
    tpl._read()
    entry = tpl.tpl_entries[0].image_data
    assert (entry.width, entry.height) == (256, 128)
    assert (entry.pixel_format_type, entry.wrap_s, entry.wrap_t) == (14, 1, 2)
    assert (entry.min_filter, entry.mag_filter) == (5, 1)
    assert entry.lod_bias == pytest.approx(-0.5)
    assert (entry.enable_lod, entry.min_lod, entry.max_lod, entry.is_compressed) == (1, 0, 9, 1)
    assert (entry.ids.pack_id, entry.ids.texture_id) == (0x01000000, 7)


# ---------------------------------------------------------------- 5. num_tpl
@pytest.fixture
def two_models_sharing_a_tpl():
    made = []
    for name in ("albam-test-395-a", "albam-test-395-b"):
        mesh = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
        props = _props(mesh)
        props.tpl_id, props.num_tpl = "shared.tpl", 8
        made.append((obj, mesh))
    other_mesh = bpy.data.meshes.new("albam-test-395-other")
    _props(other_mesh).tpl_id, _props(other_mesh).num_tpl = "other.tpl", 8
    yield made, other_mesh
    for obj, mesh in made:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)
    bpy.data.meshes.remove(other_mesh)


def test_growing_a_tpl_raises_num_tpl_on_every_model_sharing_it(two_models_sharing_a_tpl):
    from albam.engines.cie.mesh import _propagate_num_tpl
    (a, mesh_a), (_b, mesh_b) = two_models_sharing_a_tpl[0]
    other = two_models_sharing_a_tpl[1]
    raised = _propagate_num_tpl(a, 10, APP_ID)
    assert _props(mesh_a).num_tpl == 10
    assert _props(mesh_b).num_tpl == 10
    assert _props(other).num_tpl == 8, "a model with another .tpl must not change"
    assert mesh_b.name in raised


# ---------------------------------------------------------------- weight budget
def test_more_weight_maps_than_any_shipped_model_warns():
    from albam.engines.cie.mesh import SHIPPED_MAX_WEIGHT_MAPS, _warn_weight_map_budget
    from albam.exceptions import AlbamExportWarning
    with pytest.warns(AlbamExportWarning, match="bone-weight combinations"):
        _warn_weight_map_budget("model", SHIPPED_MAX_WEIGHT_MAPS + 1)


def test_the_shipped_maximum_does_not_warn():
    from albam.engines.cie.mesh import SHIPPED_MAX_WEIGHT_MAPS, _warn_weight_map_budget
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _warn_weight_map_budget("model", SHIPPED_MAX_WEIGHT_MAPS)
