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
              "Em/wep05.udas": 82, "Em/wep07.udas": 88, "Em/wep08.udas": 90, "Em/wep09.udas": 92,
              "Em/wep10.udas": 94, "Em/wep11.udas": 96, "Em/wep12.udas": 104, "Em/wep14.udas": 108,
              "Em/wep33.udas": 296, "Em/wep06.udas": 84, "Em/wep15.udas": 110}
# Ada's guns, in the case of Separate Ways and Assignment Ada (omk_pzzl.dat,
# pack 2e: painting it numbered those cases, 09/12/2026)
ADA_CASE_ENTRY = {"Em/wep38.udas": 66, "Em/wep39.udas": 96, "Em/wep40.udas": 94, "Em/wep48.udas": 142,
                  "Em/wep54.udas": 78}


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
        assert info.get("archive", "ss_pzzl") == "ss_pzzl", rel
    for rel, entry in ADA_CASE_ENTRY.items():
        info = _target(rel)["case_model"]
        assert (info["entry"], info["archive"]) == (entry, "omk_pzzl"), rel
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
    """Each gun's part, through its matrix, lies on the case model's gun (not
    the shadow quad under it) and is as big. Fitted on shared UVs or, for the
    Striker, on closest points: checked on the geometry either way."""
    import numpy
    from mathutils import kdtree
    from albam.engines.cie.case_models import _arrays, _parse
    for rel in list(CASE_ENTRY) + list(ADA_CASE_ENTRY):
        info = _target(rel)["case_model"]
        cases = chararc.dat_entries(game.payload(f"SS/eng/{info.get('archive', 'ss_pzzl')}.dat"))
        case = _parse(cases[info["entry"]][1])
        corners, first, gun = _arrays(case)[0], 0, []
        for m in case.materials:
            count = sum(s.fcount for s in m.face_index.strips)
            if m.opacity_map == 0xFF:
                gun.extend(corners[first:first + count])
            first += count
        gun = numpy.array(gun)
        m = numpy.asarray(info["matrix"], float).reshape(3, 4)
        moved = _arrays(_parse(chararc.udas_entries(game.payload(rel))[info["part"]][1]))[0]
        moved = moved @ m[:, :3].T + m[:, 3]
        tree = kdtree.KDTree(len(gun))
        for i, v in enumerate(gun):
            tree.insert(v, i)
        tree.balance()
        extent = numpy.linalg.norm(gun.max(0) - gun.min(0))
        assert numpy.median([tree.find(v)[2] for v in moved]) < 0.02 * extent, rel
        # as big, give or take what the case model carries the part does not (the mine
        # thrower's is a fifth longer): a gun shrunk inside it is near it everywhere too
        assert abs(numpy.linalg.norm(moved.max(0) - moved.min(0)) / extent - 1) < 0.25, rel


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


def test_a_reshaped_ada_gun_rebuilds_her_case_model_and_leaves_leons_alone(game):
    from albam.engines.cie.case_models import add_case_models, case_languages
    rel = "Em/wep48.udas"
    part = chararc.udas_entries(game.payload(rel))[1][1]
    exported = [("wep48_001.bin", _stretched(part, 1.2))]
    arc = chararc.build_from_exports({"name": "t"}, rel, exported, game)
    assert add_case_models(arc, exported, rel, _target(rel), game)
    dat = {chararc.parse_target(b.target)[1].lower(): chararc.parse_target(b.target)[2]
           for b in arc.bindings if b.target.startswith("dat:")}
    assert dat == {f"ss/{lang}/omk_pzzl.dat": 142 for lang in case_languages("omk_pzzl").values()}
    outputs = chararc.bake([arc], game).outputs
    assert not [r for r in outputs if "ss_pzzl" in r.lower()]
    original = chararc.dat_entries(game.payload("SS/eng/omk_pzzl.dat"))
    baked = chararc.dat_entries(outputs["SS/eng/omk_pzzl.dat"])
    assert baked[142] != original[142] and baked[143] == original[143] and baked[66] == original[66]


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


# The riot gun's case texture (175, 142 in Japanese) is no copy of its in-hand
# one and no other item draws it: its case model is redrawn with the in-hand
# UVs, so that texture and the model change together (catalog "redrawn").
RIOT = "Em/wep33.udas"


def _riot_export(game, part=None, texture=None):
    entries = chararc.udas_entries(game.payload(RIOT))
    exported = [("wep33_001.bin", part if part is not None else entries[1][1])]
    if texture is not None:
        exported.append(texture)
    return exported


def _riot_case(game, exported):
    from albam.engines.cie.case_models import add_case_models
    from albam.engines.cie.case_textures import apply_case_textures
    target = _target(RIOT)
    exported, texture_note = apply_case_textures(exported, RIOT, target, game)
    arc = chararc.build_from_exports({"name": "t"}, RIOT, exported, game)
    model_note = add_case_models(arc, exported, RIOT, target, game)
    return exported, arc, texture_note, model_note


def test_a_reshaped_riot_gun_takes_its_in_hand_texture_into_the_case(game):
    from albam.engines.cie.weapon_hands import _pack_texture, _pixels
    entries = chararc.udas_entries(game.payload(RIOT))
    reshaped = _riot_export(game, part=_stretched(entries[1][1], 1.2))
    exported, arc, texture_note, model_note = _riot_case(game, reshaped)
    assert texture_note and model_note
    added = {n.lower(): d for n, d in exported[1:]}
    assert {n.split(".")[0] for n in added} >= {"3b000001_175", "3b000000_142"}
    hand = _pixels(_pack_texture(game, 0x02000033, 5))
    case = _pixels(next(d for n, d in added.items() if n.startswith("3b000001_175.")))
    # the in-hand texture, at the case copy's size: its average colour
    assert abs(case[..., :3].mean() - hand[..., :3].mean()) < 0.03
    assert len([b for b in arc.bindings if b.target.startswith("dat:")]) == 8


def test_a_repainted_riot_gun_redraws_its_case_model_too(game):
    from tests.cie.test_case_textures import _repainted
    exported, arc, texture_note, model_note = _riot_case(
        game, _riot_export(game, texture=_repainted(game, RIOT, 5, (1, 0, 0))))
    assert texture_note and model_note
    assert {chararc.parse_target(b.target)[2] for b in arc.bindings if b.target.startswith("dat:")} == {296}


def test_an_untouched_riot_gun_leaves_the_case_alone(game):
    exported, arc, texture_note, model_note = _riot_case(game, _riot_export(game))
    assert texture_note is None and model_note is None


# The game loads ss_pzzl.dat into memory it set aside: at 1,450,336 bytes
# (four guns rebuilt) the merchant crashed, at 1,440,000 it played (09/12/2026).
def _grown_case(game, grow):
    """The game's files with case entries grown ({entry: bytes added}) and the
    riot gun's redrawn texture changed, as a bake leaves them."""
    from albam.engines.cie.case_models import CASE_ARCHIVE
    rel = CASE_ARCHIVE.format("eng")
    entries = chararc.dat_entries(game.payload(rel))
    dat = chararc.rebuild_dat(game.payload(rel), {i: entries[i][1] + bytes(n) for i, n in grow.items()})
    outputs = {rel: dat}
    for pack_rel in game.pack_files(0x3b000001):
        out_rel = pack_rel[:-4] if pack_rel.lower().endswith(".lfs") else pack_rel
        bodies = _pack_with(game.payload(pack_rel), 175, b"DDS " + bytes([0x11]) * 200)
        outputs[out_rel] = bodies
    return rel, outputs


def _pack_with(payload, index, data):
    from albam.engines.cie.archive import _assemble_pack, _build_pack_entry
    from albam.engines.cie.structs.pack import Pack
    pack = Pack.from_bytes(payload)
    pack._read()
    entries = list(pack.file_entries)
    datas = [bytes(e.data.raw_data) for e in entries]
    datas[index] = data
    return _assemble_pack(struct.unpack_from("<I", payload)[0],
                          [(_build_pack_entry(e, d), True) for e, d in zip(entries, datas)])


def test_an_attache_case_file_over_what_played_gets_its_largest_rebuilt_models_back(game):
    from albam.engines.cie.case_models import CASE_ARCHIVE_BUDGET, fit_case_budget
    rel, outputs = _grown_case(game, {90: 30000, 296: 64000})
    assert len(outputs[rel]) > CASE_ARCHIVE_BUDGET
    notes = fit_case_budget(outputs, game)
    original = chararc.dat_entries(game.payload(rel))
    now = chararc.dat_entries(outputs[rel])
    assert len(outputs[rel]) <= CASE_ARCHIVE_BUDGET
    assert now[296] == original[296]          # the one that grew most
    assert now[90] != original[90]            # the rest stays rebuilt
    assert notes and "296" in notes[0]
    # the riot gun's redrawn case texture goes back with its model
    for pack_rel in game.pack_files(0x3b000001):
        out_rel = pack_rel[:-4] if pack_rel.lower().endswith(".lfs") else pack_rel
        shipped = chararc._original_entry("pack", pack_rel, game.payload(pack_rel), 175, {})
        assert chararc._original_entry("pack", out_rel, outputs[out_rel], 175, {}) == shipped


def test_an_attache_case_file_within_what_played_is_left_alone(game):
    from albam.engines.cie.case_models import fit_case_budget
    rel, outputs = _grown_case(game, {90: 30000})
    before = dict(outputs)
    assert fit_case_budget(outputs, game) == []
    assert outputs == before


def test_her_attache_case_file_over_what_played_gets_its_largest_rebuilt_models_back(game):
    """omk_pzzl.dat, Ada's case: at 1,871,168 bytes (her Blacktail replaced
    with a 27,905-corner gun) the merchant crashed (09/12/2026)."""
    from albam.engines.cie.case_models import CASE_ARCHIVE_BUDGET, fit_case_budget
    rel = "SS/eng/omk_pzzl.dat"
    if not game.exists(rel):
        skip_missing("Ada's attache case is not in this install")
    entries = chararc.dat_entries(game.payload(rel))
    outputs = {rel: chararc.rebuild_dat(game.payload(rel), {78: entries[78][1] + bytes(1100000),
                                                            66: entries[66][1] + bytes(50000)})}
    notes = fit_case_budget(outputs, game)
    now = chararc.dat_entries(outputs[rel])
    assert len(outputs[rel]) <= CASE_ARCHIVE_BUDGET
    assert now[78] == entries[78] and now[66] != entries[66]
    assert notes and "78" in notes[0]
