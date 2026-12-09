"""The attache case and the merchant draw each item with a model of its own,
entry 2 * item of SS/<language>/ss_pzzl.dat - the handgun's (entry 70)
stretched in game, 08/12/2026, while Em/wep02.udas and SS/cmn/ss_wep02.dat
did not. A gun's case model is its in-hand body part turned and scaled
(catalog `case_model`); Export Character ARC of a weapon whose body was
reshaped writes it there too (case_models.py). Needs --game-dir."""
import os
import struct

import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import chararc

CASE_ENTRY = {"Em/wep01.udas": 66, "Em/wep02.udas": 70, "Em/wep03.udas": 74, "Em/wep04.udas": 78,
              "Em/wep05.udas": 82, "Em/wep07.udas": 88, "Em/wep10.udas": 94, "Em/wep11.udas": 96,
              "Em/wep14.udas": 108}


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/wep02.udas") or not game.exists("SS/eng/ss_pzzl.dat"):
        skip_missing("The weapons or the attache case models are not in this install")
    return game


def _target(rel):
    return chararc.catalog_lookup(rel)[1]


def _stretched(data, k=2.0):
    """A copy of a mesh .bin with every vertex x `k` from the origin."""
    from albam.engines.cie.case_models import _parse
    model = _parse(data)
    out = bytearray(data)
    at = model.header.offset_vertex_position
    for i in range(model.header.num_vertices):
        x, y, z = struct.unpack_from("<3f", out, at + 12 * i)
        struct.pack_into("<3f", out, at + 12 * i, x * k, y * k, z * k)
    return bytes(out)


def test_the_catalog_places_every_gun_seen_in_the_case():
    for rel, entry in CASE_ENTRY.items():
        info = _target(rel)["case_model"]
        assert info["entry"] == entry, rel
        assert len(info["matrix"]) == 12, rel


def test_a_dat_entry_is_replaced_and_the_others_kept(game):
    payload = game.payload("SS/eng/ss_pzzl.dat")
    before = chararc.dat_entries(payload)
    assert chararc.rebuild_dat(payload, {70: before[70][1]}) == payload
    longer = chararc.rebuild_dat(payload, {70: b"\x01" * (len(before[70][1]) + 100)})
    after = chararc.dat_entries(longer)
    assert len(after) == len(before)
    assert after[70][1].rstrip(b"\0") == b"\x01" * (len(before[70][1]) + 100)
    for i in (0, 69, 71, 74, len(before) - 1):
        assert after[i] == before[i], i


def test_the_case_fit_still_matches_the_game(game):
    from albam.engines.cie.case_models import fit_affine
    import numpy
    cases = chararc.dat_entries(game.payload("SS/eng/ss_pzzl.dat"))
    for rel in CASE_ENTRY:
        info = _target(rel)["case_model"]
        part = chararc.udas_entries(game.payload(rel))[info["part"]][1]
        matrix, _kept, _total, median = fit_affine(part, cases[info["entry"]][1])
        assert median < 3.0, rel
        assert numpy.allclose(numpy.asarray(matrix).ravel(), info["matrix"], atol=0.05), rel


def test_the_handgun_body_rebuilt_as_its_case_model_lands_where_the_case_has_it(game):
    import numpy
    from albam.engines.cie.case_models import _arrays, _parse, _slot_map, build_case_bin
    rel = "Em/wep02.udas"
    target = _target(rel)
    info = target["case_model"]
    entries = chararc.udas_entries(game.payload(rel))
    cases = chararc.dat_entries(game.payload("SS/eng/ss_pzzl.dat"))
    case_bin, case_tpl = cases[70][1], cases[71][1]
    mapping, main = _slot_map(entries[info["tpl"]][1], case_tpl, target["case_textures"],
                              0x02000002, 0x3b000001)
    assert mapping == {1: 2} and main == 2      # the gun texture 02000002 #5 -> case slot 2 (#90)
    built = _parse(build_case_bin(entries[info["part"]][1], case_bin, info["matrix"], mapping, main))
    case, part = _parse(case_bin), _parse(entries[info["part"]][1])
    assert built.header.num_bones == 1 and built.header.num_tpl == case.header.num_tpl
    carried = sum(sum(s.fcount for s in m.face_index.strips)
                  for m in case.materials if m.diffuse_map != 2)
    assert built.header.num_vertices == part.header.num_vertices + carried
    assert len(built.materials) == len(part.materials) + 1     # the shadow under it, carried over
    for m in built.materials:
        for field in ("diffuse_map", "bump_map", "opacity_map", "generic_specular_map"):
            assert getattr(m, field) in (0, 1, 2, 0xFF)
    # the gun's corners, without the shadow quad (300 x 200) the case lays under every item
    gun = _arrays(built)[0][:part.header.num_vertices]
    shown = sum(sum(s.fcount for s in m.face_index.strips) for m in case.materials if m.diffuse_map == 2)
    case_gun = _arrays(case)[0][:shown]
    assert numpy.allclose(gun.min(0), case_gun.min(0), atol=3)
    assert numpy.allclose(gun.max(0), case_gun.max(0), atol=3)


def test_a_reshaped_gun_rebuilds_its_case_model_in_every_language(game):
    from albam.engines.cie.case_models import CASE_LANGUAGES, _arrays, _parse, add_case_models
    rel = "Em/wep02.udas"
    target = _target(rel)
    part = chararc.udas_entries(game.payload(rel))[2][1]
    exported = [("wep02_002.bin", _stretched(part))]
    arc = chararc.build_from_exports({"name": "t"}, rel, exported, game)
    note = add_case_models(arc, exported, rel, target, game)
    dat = [b for b in arc.bindings if b.target.startswith("dat:")]
    assert note and len(dat) == len(CASE_LANGUAGES)
    assert {chararc.parse_target(b.target)[2] for b in dat} == {70}
    outputs = chararc.bake([arc], game).outputs
    original = chararc.dat_entries(game.payload("SS/eng/ss_pzzl.dat"))
    baked = chararc.dat_entries(outputs["SS/eng/ss_pzzl.dat"])
    assert baked[74] == original[74] and baked[71] == original[71]
    assert baked[70] != original[70]
    # the handgun nearly fills its 300 x 200 cell already: the bigger one is fitted into it
    gun = _arrays(_parse(baked[70][1]))[0][:_parse(part).header.num_vertices]
    assert abs(gun[:, 0]).max() <= 150.5 and abs(gun[:, 1]).max() <= 100.5


def test_a_gun_whose_body_is_unchanged_leaves_the_case_model_alone(game):
    from albam.engines.cie.case_models import add_case_models
    rel = "Em/wep02.udas"
    part = chararc.udas_entries(game.payload(rel))[2][1]
    arc = chararc.CharacterArc(meta={"name": "t"})
    assert add_case_models(arc, [("wep02_002.bin", part)], rel, _target(rel), game) is None
    assert add_case_models(arc, [("pl00_000.bin", b"x")], "Em/pl00.udas", _target("Em/pl00.udas"),
                           game) is None
    assert not arc.bindings


def test_a_gun_too_big_for_its_case_cell_is_shrunk_into_it(game):
    from albam.engines.cie.case_models import _arrays, _parse, _slot_map, build_case_bin
    rel = "Em/wep02.udas"
    target = _target(rel)
    info = target["case_model"]
    entries = chararc.udas_entries(game.payload(rel))
    cases = chararc.dat_entries(game.payload("SS/eng/ss_pzzl.dat"))
    case_bin = cases[70][1]
    mapping, main = _slot_map(entries[info["tpl"]][1], cases[71][1], target["case_textures"],
                              0x02000002, 0x3b000001)
    big = _stretched(entries[info["part"]][1], 2.0)
    built = _parse(build_case_bin(big, case_bin, info["matrix"], mapping, main))
    gun = _arrays(built)[0][:_parse(big).header.num_vertices]
    # the cell is the shadow quad the case lays under the item: 300 x 200 for the handgun
    assert gun[:, 0].min() >= -150.5 and gun[:, 0].max() <= 150.5
    assert gun[:, 1].min() >= -100.5 and gun[:, 1].max() <= 100.5
    ext = gun.max(0) - gun.min(0)
    assert ext[0] > 290 or ext[1] > 190       # shrunk only as far as needed


def test_the_case_gun_keeps_its_normals_turned_with_it(game):
    """The case lights each item by its normals: written on the wrong axes
    the handgun showed up dark, without its shine, 08/12/2026."""
    import numpy
    from albam.engines.cie.case_models import _parse, _slot_map, build_case_bin
    rel = "Em/wep02.udas"
    target = _target(rel)
    info = target["case_model"]
    entries = chararc.udas_entries(game.payload(rel))
    cases = chararc.dat_entries(game.payload("SS/eng/ss_pzzl.dat"))
    mapping, main = _slot_map(entries[info["tpl"]][1], cases[71][1], target["case_textures"],
                              0x02000002, 0x3b000001)
    part = _parse(entries[info["part"]][1])
    built = _parse(build_case_bin(entries[info["part"]][1], cases[70][1], info["matrix"], mapping, main))

    def unit(normals):
        n = numpy.array([(v.x, v.y, v.z) for v in normals], float)
        return n / numpy.linalg.norm(n, axis=1)[:, None]
    rot = numpy.asarray(info["matrix"], float).reshape(3, 4)[:, :3]
    want = unit(part.normals) @ numpy.linalg.inv(rot)
    want /= numpy.linalg.norm(want, axis=1)[:, None]
    got = unit(built.normals)[:len(want)]
    assert (got * want).sum(1).min() > 0.999
