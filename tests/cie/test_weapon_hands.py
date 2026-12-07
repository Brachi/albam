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


def _sw_hands_on_pl0b(game):
    """What a modder exports after Replace with selection of pl16's bare hands
    onto pl0b's hand poses 013-017: pl16's meshes drawn from a new body .tpl
    slot (9) holding pl16's bare hand image, appended to pl0b's pack (35)."""
    from albam.engines.cie.tpl_io import TplSlot, build_tpl
    from albam.engines.cie.weapon_hands import _pack_texture, repoint_slot
    own = chararc.udas_entries(game.payload("Em/pl0b.udas"))
    sw = chararc.udas_entries(game.payload("Em/pl16.udas"))
    magic, slots = read_tpl(own[1][1])
    skin_slot = read_tpl(sw[12][1])[1][0]
    exported = [("pl0b_001.tpl", build_tpl(magic, list(slots) + [TplSlot(slots[6].info, 0x0100000B, 35)])),
                ("0100000b_035.dds", _pack_texture(game, skin_slot.pack_id, skin_slot.texture_id))]
    exported += [(f"pl0b_{i:03d}.bin", repoint_slot(sw[i][1], 0, 9)) for i in (13, 14, 15, 16, 17)]
    return exported


def test_bare_hands_in_the_mod_give_the_weapon_bare_hands(game):
    import numpy
    from albam.engines.cie.weapon_hands import transfer_glove
    config = _target("Em/pl0b.udas")["sw_weapon_hands"]
    hands, skin, _size = transfer_glove(game, "Em/pl0b.udas", config, _sw_hands_on_pl0b(game))
    assert numpy.abs(hands[..., :3] - skin[..., :3]).mean() < 0.02


def test_a_recoloured_glove_in_the_mod_reaches_the_weapon_hands(game):
    from albam.engines.cie.weapon_hands import _encode, _pack_texture, _pixels, transfer_glove
    config = _target("Em/pl0b.udas")["sw_weapon_hands"]
    original = _pack_texture(game, 0x0100000B, 6)
    red = _pixels(original)
    red[..., 0], red[..., 1], red[..., 2] = 1.0, 0.0, 0.0
    before, _skin, _size = transfer_glove(game, "Em/pl0b.udas", config)
    red_glove = [("0100000b_006.dds", _encode(red, original))]
    after, _skin, _size = transfer_glove(game, "Em/pl0b.udas", config, red_glove)
    assert after[..., 0].mean() > before[..., 0].mean() + 0.1
    assert after[..., 1].mean() < before[..., 1].mean()


def test_export_of_bare_hands_puts_bare_hands_on_the_weapon(game):
    import numpy
    from albam.engines.cie.weapon_hands import _pixels, apply_sw_weapon_hands, transfer_glove
    config = _target("Em/pl0b.udas")["sw_weapon_hands"]
    exported, note = apply_sw_weapon_hands(_sw_hands_on_pl0b(game), "Em/pl0b.udas",
                                           _target("Em/pl0b.udas"), game)
    files = dict(exported)
    slot0 = read_tpl(files["pl0b_001.tpl"])[1][0]
    weapon = _pixels(files[f"0100000b_{slot0.texture_id:03d}.dds"])
    _glove, skin, _size = transfer_glove(game, "Em/pl0b.udas", config)
    assert numpy.abs(weapon[..., :3] - skin[..., :3]).mean() < 0.03
    assert "edited hands" in note


def test_bare_hands_in_the_mod_give_the_other_weapons_bare_hands(game):
    """The other weapons (handgun, rifle) carry hands drawn with the glove slot
    (6) of the body .tpl and pl0b's glove UVs: hands no longer drawn with it
    give that slot a new image, the mod's hands on those UVs (seen in game
    07/12/2026: shotgun bare, handgun and rifle still gloved)."""
    from albam.engines.cie.weapon_hands import _pack_texture, _pixels, apply_sw_weapon_hands
    exported, _note = apply_sw_weapon_hands(_sw_hands_on_pl0b(game), "Em/pl0b.udas",
                                            _target("Em/pl0b.udas"), game)
    files = dict(exported)
    slots = read_tpl(files["pl0b_001.tpl"])[1]
    assert slots[6].pack_id == 0x0100000B and slots[6].texture_id not in (6, slots[0].texture_id)
    hands = _pixels(files[f"0100000b_{slots[6].texture_id:03d}.dds"])
    glove = _pixels(_pack_texture(game, 0x0100000B, 6))
    assert hands.shape == glove.shape
    assert hands[..., :3].mean() > glove[..., :3].mean() + 0.1
    again, note = apply_sw_weapon_hands(exported, "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    assert again == exported and note is None


def test_hands_still_drawn_with_the_glove_keep_the_glove_slot(game):
    from albam.engines.cie.weapon_hands import apply_sw_weapon_hands
    own = chararc.udas_entries(game.payload("Em/pl0b.udas"))
    moved = [(f"pl0b_{i:03d}.bin", own[i][1]) for i in (13, 14)]
    exported, _note = apply_sw_weapon_hands(moved, "Em/pl0b.udas", _target("Em/pl0b.udas"), game)
    slots = read_tpl(dict(exported)["pl0b_001.tpl"])[1]
    assert (slots[6].pack_id, slots[6].texture_id) == (0x0100000B, 6)


def _import_whole(game, model):
    import bpy
    from albam.engines.cie import assembly
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    # the name, not the item: adding another file reallocates the list
    root = vfs.add_real_file("re4uhd", os.path.join(game.bio4, "Em", f"{model}.udas.lfs")).name
    vfs.file_list_selected_index = vfs.file_list.find(root)
    assert bpy.ops.albam.import_character(simple=False) == {"FINISHED"}
    col = next(c for c in bpy.data.collections if c.get(assembly.ASSEMBLY_PROPERTY) == f"{model}.udas.lfs")
    return root, col


def test_replacing_mercenaries_hands_with_sw_hands_gives_the_weapon_bare_hands(
        game, tmp_path, _clean_scene):  # noqa: F811
    """The modder's way: Import whole character of pl0b and pl16, Replace with
    selection each pl0b hand pose with pl16's (Replace whole group off),
    Export Character ARC."""
    import bpy
    import numpy
    from albam.engines.cie import assembly
    from albam.engines.cie.weapon_hands import _pixels, transfer_glove
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)
    root, merc = _import_whole(game, "pl0b")
    _sw_root, sw = _import_whole(game, "pl16")

    def mesh(col, name):
        asset = next(a for a in assembly.assembly_assets(col) if a.albam_asset.relative_path.endswith(name))
        return assembly.asset_meshes(asset)[0]

    for i in (13, 14, 15, 16, 17):
        new, old = mesh(sw, f"pl16_{i:03d}.bin"), mesh(merc, f"pl0b_{i:03d}.bin")
        with bpy.context.temp_override(active_object=old, object=old, selected_objects=[new, old]):
            assert bpy.ops.albam.replace_part(whole_group=False) == {"FINISHED"}
    vfs = bpy.context.scene.albam.vfs
    vfs.file_list_selected_index = vfs.file_list.find(root)
    out = tmp_path / "Ada.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    baked = chararc.bake([chararc.read_arc(out.read_bytes())], game).outputs
    entries = chararc.udas_entries(baked["Em/pl0b.udas"])
    original = chararc.udas_entries(game.payload("Em/pl0b.udas"))
    assert all(entries[i][1] != original[i][1] for i in (13, 14, 15, 16, 17))
    # Mercenaries opens only Ada's own pack (0100000b): pl16's hand image is
    # copied into it, not named in Separate Ways Ada's pack (01000016)
    for i, (kind, data) in enumerate(entries):
        if kind == "TPL":
            assert {s.pack_id for s in read_tpl(data)[1]} <= {0, 0x0100000B}, i
    slot0 = read_tpl(entries[1][1])[1][0]
    hd = next(k for k in baked if k.startswith("ImagePackHD/0100000b"))
    weapon = _pixels(chararc._original_entry("pack", hd, baked[hd], slot0.texture_id, {}))
    _glove, skin, _size = transfer_glove(game, "Em/pl0b.udas", _target("Em/pl0b.udas")["sw_weapon_hands"])
    if weapon.shape != skin.shape:
        pytest.fail(f"weapon hands {weapon.shape} vs bare hand {skin.shape}")
    assert numpy.abs(weapon[..., :3] - skin[..., :3]).mean() < 0.05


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
