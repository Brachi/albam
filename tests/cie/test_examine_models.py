"""The gun examined from the attache case is a model of its own,
SS/item/idmNNN.bin (NNN = the item in hex, idm023 for the handgun) with a
.tpl into pack 43000NNN: a finer mesh than the in-hand one, with UVs of its
own, in the same place as the in-hand body part turned and scaled (catalog
`examine_model`). Export Character ARC of a gun whose body or textures
changed rebuilds it from the in-hand part and textures (examine_models.py).
Needs --game-dir."""
import os

import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import chararc

WEAPONS = ("Em/wep01.udas", "Em/wep02.udas", "Em/wep03.udas", "Em/wep04.udas", "Em/wep05.udas",
           "Em/wep07.udas", "Em/wep08.udas", "Em/wep09.udas", "Em/wep10.udas", "Em/wep11.udas",
           "Em/wep12.udas", "Em/wep14.udas", "Em/wep33.udas", "Em/wep06.udas", "Em/wep15.udas",
           "Em/wep48.udas", "Em/wep54.udas")
# the Killer7 examined is a remodel of the one in hand (its fit: 1.6% of its size)
FIT_TOLERANCE = {"Em/wep06.udas": 0.02}
HANDGUN = "Em/wep02.udas"
EXAMINE_PACK = 0x43000023


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists(HANDGUN) or not game.exists("SS/item/idm023.bin"):
        skip_missing("The weapons or the examine models are not in this install")
    return game


def _target(rel):
    return chararc.catalog_lookup(rel)[1]


def _moved(part_bin, matrix):
    import numpy
    from albam.engines.cie.case_models import _arrays, _parse
    m = numpy.asarray(matrix, float).reshape(3, 4)
    return _arrays(_parse(part_bin))[0] @ m[:, :3].T + m[:, 3]


def _stretched(data, k=2.0):
    from tests.cie.test_case_models import _stretched
    return _stretched(data, k)


def _handgun_export(game, part=None, texture=None):
    entries = chararc.udas_entries(game.payload(HANDGUN))
    exported = [("wep02_002.bin", part if part is not None else entries[2][1])]
    if texture is not None:
        exported.append(("02000002_005.dds", texture))
    return exported


def test_the_catalog_places_every_gun_on_its_examine_model(game):
    import numpy
    from mathutils import kdtree
    from albam.engines.cie.case_models import _arrays, _parse
    for rel in WEAPONS:
        info = _target(rel)["examine_model"]
        idm = _arrays(_parse(game.payload(info["file"] + ".bin")))[0]
        part = chararc.udas_entries(game.payload(rel))[info["part"]][1]
        tree = kdtree.KDTree(len(idm))
        for i, v in enumerate(idm):
            tree.insert(v, i)
        tree.balance()
        moved = _moved(part, info["matrix"])
        miss = [tree.find(v)[2] for v in moved]
        extent = numpy.linalg.norm(idm.max(0) - idm.min(0))
        assert numpy.median(miss) < FIT_TOLERANCE.get(rel, 0.015) * extent, rel
        # as big as the examine model too: a gun shrunk inside it is near it everywhere
        # (the Broken Butterfly's first fit, at half its size)
        assert abs(numpy.linalg.norm(moved.max(0) - moved.min(0)) / extent - 1) < 0.15, rel


def test_a_reshaped_gun_rebuilds_its_examine_model_from_the_in_hand_part(game):
    import numpy
    from albam.engines.cie.case_models import _arrays, _parse, _tpl_slots
    from albam.engines.cie.examine_models import add_examine_models
    info = _target(HANDGUN)["examine_model"]
    part = _stretched(chararc.udas_entries(game.payload(HANDGUN))[2][1])
    exported = _handgun_export(game, part=part)
    arc = chararc.build_from_exports({"name": "t"}, HANDGUN, exported, game)
    note = add_examine_models(arc, exported, HANDGUN, _target(HANDGUN), game)
    assert note
    targets = {b.target for b in arc.bindings}
    assert {"file:SS/item/idm023.bin", "file:SS/item/idm023.tpl"} <= targets
    assert not chararc.validate_arc(arc)[0]
    outputs = chararc.bake([arc], game).outputs
    built = _parse(outputs["SS/item/idm023.bin"])
    # the stretched part itself, where the examine model sits - not shrunk to the old one
    assert numpy.allclose(_arrays(built)[0], _moved(part, info["matrix"]), atol=0.01)
    slots = _tpl_slots(outputs["SS/item/idm023.tpl"])
    assert slots == [(EXAMINE_PACK, i) for i in range(len(slots))]
    assert built.header.num_tpl == len(slots)
    assert all(m.diffuse_map < len(slots) for m in built.materials)


def test_the_examine_textures_are_the_in_hand_ones(game):
    from albam.engines.cie.examine_models import add_examine_models
    from albam.engines.cie.weapon_hands import _pack_texture
    entries = chararc.udas_entries(game.payload(HANDGUN))
    exported = _handgun_export(game, part=_stretched(entries[2][1]))
    arc = chararc.build_from_exports({"name": "t"}, HANDGUN, exported, game)
    add_examine_models(arc, exported, HANDGUN, _target(HANDGUN), game)
    outputs = chararc.bake([arc], game).outputs
    pack = next(r for r in game.pack_files(EXAMINE_PACK) if r.startswith("ImagePackHD"))
    out = outputs[pack]
    # the handgun body's .tpl (entry 1) draws 02000002 textures 4 and 5
    for slot, source in enumerate((4, 5)):
        assert chararc._original_entry("pack", pack, out, slot, {}) == _pack_texture(game, 0x02000002, source)


def test_a_repainted_gun_rebuilds_its_examine_model_with_the_new_paint(game):
    from albam.engines.cie.examine_models import add_examine_models
    from albam.engines.cie.weapon_hands import _pack_texture
    paint = bytearray(_pack_texture(game, 0x02000002, 5))
    paint[-64:] = b"\x7f" * 64
    exported = _handgun_export(game, texture=bytes(paint))
    arc = chararc.build_from_exports({"name": "t"}, HANDGUN, exported, game)
    assert add_examine_models(arc, exported, HANDGUN, _target(HANDGUN), game)
    outputs = chararc.bake([arc], game).outputs
    assert "SS/item/idm023.bin" in outputs
    pack = next(r for r in game.pack_files(EXAMINE_PACK) if r.startswith("ImagePackHD"))
    assert chararc._original_entry("pack", pack, outputs[pack], 1, {}) == bytes(paint)


def test_an_untouched_gun_leaves_its_examine_model_alone(game):
    from albam.engines.cie.examine_models import add_examine_models
    exported = _handgun_export(game)
    arc = chararc.CharacterArc(meta={"name": "t"})
    assert add_examine_models(arc, exported, HANDGUN, _target(HANDGUN), game) is None
    assert not arc.bindings
