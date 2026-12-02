"""The weapons made only for Separate Ways Ada (her shotgun: wep13/19/42/45/46)
carry hands but no .tpl: they draw slot 0 of the character's body .tpl, her
bare hand on pl16 and the belt strip on Mercenaries Ada (pl0b) and
Assignment Ada (pl0c) - seen in game 02/12/2026. Export Character ARC of
pl0b/pl0c puts there her own glove, transferred onto pl16's hand UVs, and
moves the belt to a new last slot (weapon_hands.py). Needs --game-dir."""
import os

import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import chararc
from albam.engines.cie.tpl_io import read_tpl


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/pl0b.udas") or not game.exists("Em/pl16.udas"):
        skip_missing("Ada's models are not in this install")
    return game


def _target(rel):
    return chararc.catalog_lookup(rel)[1]


def _fields(bin_bytes):
    from albam.engines.cie.weapon_hands import texture_fields
    return texture_fields(bin_bytes)


def test_the_catalog_asks_for_the_fix_on_mercenaries_and_assignment_ada_only():
    with_fix = {t["model"] for c in chararc.load_catalog()["characters"].values()
                for t in c.get("targets", []) if t.get("sw_weapon_hands")}
    assert with_fix == {"Em/pl0b.udas", "Em/pl0c.udas"}


def test_slot_0_becomes_the_glove_and_the_belt_moves_to_a_new_last_slot(game):
    from albam.engines.cie.weapon_hands import apply_sw_weapon_hands
    exported, note = apply_sw_weapon_hands([], "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    files = dict(exported)
    _m, slots = read_tpl(files["pl0b_001.tpl"])
    _m, before = read_tpl(chararc.udas_entries(game.payload("Em/pl0b.udas"))[1][1])
    pack = chararc.pack_info(game.payload("ImagePackHD/0100000b.pack.yz2"))[1]
    assert (slots[0].pack_id, slots[0].texture_id) == (0x0100000B, len(pack))
    assert f"0100000b_{len(pack):03d}.dds" in files
    ids = [(s.pack_id, s.texture_id) for s in before]
    assert [(s.pack_id, s.texture_id) for s in slots[1:]] == ids[1:] + ids[:1]
    assert note


def test_the_body_and_knife_follow_the_belt_to_its_new_slot(game):
    from albam.engines.cie.weapon_hands import apply_sw_weapon_hands
    exported, _note = apply_sw_weapon_hands([], "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    files = dict(exported)
    original = chararc.udas_entries(game.payload("Em/pl0b.udas"))
    for i in (0, 10):
        was, now = _fields(original[i][1]), _fields(files[f"pl0b_{i:03d}.bin"])
        assert 0 in was and 0 not in now
        assert [9 if f == 0 else f for f in was] == now


def test_an_edited_tpl_keeps_its_new_slots_and_the_belt_goes_after_them(game):
    from albam.engines.cie.tpl_io import TplSlot, build_tpl
    from albam.engines.cie.weapon_hands import apply_sw_weapon_hands
    magic, slots = read_tpl(chararc.udas_entries(game.payload("Em/pl0b.udas"))[1][1])
    grown = build_tpl(magic, list(slots) + [TplSlot(slots[1].info, 0x0100000B, 35)])
    new_texture = ("0100000b_035.dds", chararc._original_entry(
        "pack", "ImagePackHD/0100000b.pack.yz2", game.payload("ImagePackHD/0100000b.pack.yz2"), 1, {}))
    exported, _note = apply_sw_weapon_hands([("pl0b_001.tpl", grown), new_texture], "Em/pl0b.udas",
                                            _target("Em/pl0b.udas"), game)
    files = dict(exported)
    _m, out = read_tpl(files["pl0b_001.tpl"])
    assert len(out) == 11 and (out[0].texture_id, out[9].texture_id, out[10].texture_id) == (36, 35, 0)
    assert "0100000b_036.dds" in files
    assert 10 in _fields(files["pl0b_000.bin"])


def test_a_model_that_already_has_the_fix_is_left_alone(game):
    from albam.engines.cie.weapon_hands import apply_sw_weapon_hands
    once, _n = apply_sw_weapon_hands([], "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    again, note = apply_sw_weapon_hands(once, "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    assert again == once and note is None


def test_the_transferred_glove_is_darker_than_the_bare_hand_it_replaces(game):
    import numpy
    from albam.engines.cie.weapon_hands import transfer_glove
    glove, skin, size = transfer_glove(game, "Em/pl0b.udas", _target("Em/pl0b.udas")["sw_weapon_hands"])
    assert glove.shape == skin.shape == (size[1], size[0], 4)
    changed = numpy.abs(glove[..., :3] - skin[..., :3]).sum(axis=2) > 0.05
    assert changed.mean() > 0.5
    assert glove[..., :3].mean() < skin[..., :3].mean()


def test_export_character_arc_of_mercenaries_ada_carries_the_glove_fix(
        game, tmp_path, _clean_scene):  # noqa: F811
    """What the modder does: Import whole character (from the game folder),
    edit, Export Character ARC."""
    import bpy
    from albam.engines.cie import assembly
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", os.path.join(game.bio4, "Em", "pl0b.udas.lfs"))
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    assert bpy.ops.albam.import_character() == {"FINISHED"}
    col = next(c for c in bpy.data.collections if c.get(assembly.ASSEMBLY_PROPERTY))
    body = next(a for a in assembly.assembly_assets(col)
                if a.albam_asset.relative_path.endswith("pl0b_000.bin"))
    for m in assembly.asset_meshes(body):
        for v in m.data.vertices:
            v.co.z += 0.002
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    out = tmp_path / "Ada.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    arc = chararc.read_arc(out.read_bytes())
    targets = {b.target for b in arc.bindings}
    assert "udas:Em/pl0b.udas#001" in targets
    assert any(t.startswith("pack:ImagePackHD/0100000b") for t in targets)
    baked = chararc.bake([arc], game).outputs
    entries = chararc.udas_entries(baked["Em/pl0b.udas"])
    assert read_tpl(entries[1][1])[1][0].texture_id >= 35
    assert 0 not in _fields(entries[0][1])
