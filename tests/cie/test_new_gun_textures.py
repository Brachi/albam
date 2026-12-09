"""A gun replaced with one that draws a texture of its own (a new texture of
the weapon's pack): its case model and the model of the character holding it
on the inventory screen (SS/cmn/ss_wepNN.dat, pack 2000NNNN) need that texture
too. Found 09/12/2026 on a mod putting another gun in place of Ada's Blacktail
(Em/wep54.udas): the gun in hand drew its new texture 7, while the case model
drew the Blacktail's case texture over it and the inventory screen kept the
Blacktail. Needs --game-dir."""
import os

import numpy
import pytest

from albam.engines.cie import chararc
from tests.cie.test_case_models import _stretched
from tests.skip_policy import skip_missing

REL = "Em/wep54.udas"
PACK = 0x02000054


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists(REL) or not game.exists("SS/eng/omk_pzzl.dat"):
        skip_missing("Ada's Blacktail or her attache case is not in this install")
    return game


def _new_gun_export(game):
    """wep54's body 1.2x bigger and drawing a new texture 7 (its .tpl [4, 7])."""
    from albam.engines.cie.tpl_io import TplSlot, build_tpl, read_tpl
    from albam.engines.cie.weapon_hands import _encode, _pack_texture, _pixels, repoint_slot
    entries = chararc.udas_entries(game.payload(REL))
    magic, slots = read_tpl(entries[1][1])
    tpl = build_tpl(magic, list(slots) + [TplSlot(slots[0].info, PACK, 7)])
    part = repoint_slot(_stretched(entries[2][1], 1.2), 0, 1)
    original = _pack_texture(game, PACK, 4)
    px = _pixels(original)
    px[..., :3] = (0.1, 0.9, 0.2)
    texture = _encode(numpy.ascontiguousarray(px), original)
    return [("wep54_001.tpl", tpl), ("wep54_002.bin", part), ("02000054_007.dds", texture)], texture


def _package(game, exported):
    from albam.engines.cie.case_models import add_case_models
    from albam.engines.cie.case_textures import apply_case_textures
    from albam.engines.cie.menu_models import add_menu_models
    target = chararc.catalog_lookup(REL)[1]
    exported, _note = apply_case_textures(exported, REL, target, game)
    arc = chararc.build_from_exports({"name": "t"}, REL, exported, game)
    notes = [add_case_models(arc, exported, REL, target, game),
             add_menu_models(arc, exported, REL, target, game)]
    return chararc.bake([arc], game).outputs, notes


def _drawn_slots(bin_bytes):
    from albam.engines.cie.weapon_hands import texture_fields
    return set(texture_fields(bin_bytes)) - {0xFF}


def test_a_new_texture_of_the_gun_goes_into_its_case(game):
    from albam.engines.cie.tpl_io import read_tpl
    exported, _texture = _new_gun_export(game)
    outputs, notes = _package(game, exported)
    assert notes[0]
    for language in ("eng", "jpn"):
        rel = f"SS/{language}/omk_pzzl.dat"
        pack_id = 0x2e000000 | (1 if language == "eng" else 0)
        shipped = chararc.dat_entries(game.payload(rel))
        now = chararc.dat_entries(outputs[rel])
        slots = read_tpl(now[79][1])[1]
        before = read_tpl(shipped[79][1])[1]
        # the case's own slots kept, one more for the new texture, at the end of its pack
        assert [(s.pack_id, s.texture_id) for s in slots[:len(before)]] == \
            [(s.pack_id, s.texture_id) for s in before]
        count = len(chararc.pack_info(game.payload(game.pack_files(pack_id)[0]))[1])
        assert (slots[-1].pack_id, slots[-1].texture_id) == (pack_id, count) and len(slots) == len(before) + 1
        assert len(slots) - 1 in _drawn_slots(now[78][1])
        for pack_rel in game.pack_files(pack_id):
            out_rel = pack_rel[:-4] if pack_rel.lower().endswith(".lfs") else pack_rel
            assert len(chararc.pack_info(outputs[out_rel])[1]) == count + 1


def test_the_inventory_screen_holds_the_new_gun_with_its_texture(game):
    from albam.engines.cie.tpl_io import read_tpl
    exported, texture = _new_gun_export(game)
    outputs, notes = _package(game, exported)
    assert notes[1]
    rel = "SS/cmn/ss_wep54.dat"
    shipped, now = chararc.dat_entries(game.payload(rel)), chararc.dat_entries(outputs[rel])
    slots = read_tpl(now[0][1])[1]
    # the Blacktail's texture copy stays slot 0 (part 59 draws it), the new one after it
    assert [(s.pack_id, s.texture_id) for s in slots] == [(0x20000054, 0), (0x20000054, 1)]
    assert now[1] != shipped[1] and _drawn_slots(now[1][1]) == {1}
    assert now[2] == shipped[2] and now[3] == shipped[3]       # her hands, as they are
    for pack_rel in game.pack_files(0x20000054):
        out_rel = pack_rel[:-4] if pack_rel.lower().endswith(".lfs") else pack_rel
        assert chararc._original_entry("pack", out_rel, outputs[out_rel], 1, {}) == texture


def test_her_new_gun_is_examined_with_its_new_texture(game):
    """Ada's Blacktail is examined from idm027, Leon's Blacktail's too: she
    asked for it rebuilt all the same (09/12/2026)."""
    from albam.engines.cie.examine_models import add_examine_models
    from albam.engines.cie.tpl_io import read_tpl
    exported, texture = _new_gun_export(game)
    arc = chararc.build_from_exports({"name": "t"}, REL, exported, game)
    assert add_examine_models(arc, exported, REL, chararc.catalog_lookup(REL)[1], game)
    outputs = chararc.bake([arc], game).outputs
    slots = read_tpl(outputs["SS/item/idm027.tpl"])[1]
    assert [(s.pack_id, s.texture_id) for s in slots] == [(0x43000027, 0), (0x43000027, 1)]
    for pack_rel in game.pack_files(0x43000027):
        out_rel = pack_rel[:-4] if pack_rel.lower().endswith(".lfs") else pack_rel
        assert chararc._original_entry("pack", out_rel, outputs[out_rel], 1, {}) == texture


def test_a_gun_left_as_it_is_leaves_the_inventory_screen_alone(game):
    from albam.engines.cie.menu_models import add_menu_models
    entries = chararc.udas_entries(game.payload(REL))
    exported = [("wep54_002.bin", entries[2][1])]
    arc = chararc.build_from_exports({"name": "t"}, REL, exported, game)
    assert add_menu_models(arc, exported, REL, chararc.catalog_lookup(REL)[1], game) is None
    assert not arc.bindings
