"""Cutscene support in R4CA packages: the .evd writer (chararc.rebuild_evd)
and build_cutscene_from_exports, which applies an edit of a character's
cutscene parts to every cutscene that carries them.

Synthetic .evd archives are written here; the last test rebuilds a real one
through --game-dir.
"""
import os
import struct

import pytest

from tests.skip_policy import skip_missing

from albam.engines.cie import chararc
from albam.engines.cie.tpl_io import TplSlot, build_tpl, read_tpl
from tests.cie.test_pack_writer import FAKE_DDS, FAKE_TGA, _build_pack, _entries

FACE = "event/model/ev0000/ev0001.bin"
HANDS = "event/model/ev0000/ev0002.bin"
CAMERA = "event/r100/s00/cam/cam_000.fcv"


def _build_evd(entries):
    """An .evd: 80-byte header, one 16-byte begin packet, the 64-byte file
    table, then entries on 32-byte boundaries. `entries` is
    [(name, bytes, size field or None for the real length)]."""
    header_size, packet = 80, struct.pack("<IIHHHH", 0, 0, 0, 0, 16, 0)
    table_offset = header_size + len(packet)
    data_start = -(-(table_offset + 64 * len(entries)) // 32) * 32
    table, body = bytearray(), bytearray()
    for name, data, size in entries:
        offset = data_start + len(body)
        size_word = len(data) if size is None else size
        table += name.encode().ljust(48, b"\x00") + struct.pack("<II", offset, size_word)
        table += b"\x00" * 8
        body += data + b"\x00" * (-len(data) % 32)
    head = bytearray(header_size)
    head[0:7] = b"testevd"
    struct.pack_into("<IIII", head, 64, header_size, len(packet), len(entries), table_offset)
    out = bytes(head) + packet + bytes(table)
    return out + b"\x00" * (data_start - len(out)) + bytes(body)


def _evd_dict(payload):
    _t, ents = chararc.evd_entries(payload)
    return {n: (payload[o:o + s], z) for _i, n, o, s, z in ents}


# ----------------------------------------------------------- writer
def test_rebuilding_an_evd_unchanged_is_identical():
    evd = _build_evd([(CAMERA, b"c" * 64, None), (FACE, b"f" * 320, 7), (HANDS, b"h" * 96, 9)])
    assert chararc.rebuild_evd(evd, {}) == evd


def test_a_replaced_entry_moves_only_what_follows_and_keeps_a_non_length_size():
    evd = _build_evd([(CAMERA, b"c" * 64, None), (FACE, b"f" * 320, 7), (HANDS, b"h" * 96, 9)])
    out = _evd_dict(chararc.rebuild_evd(evd, {FACE: b"F" * 1000}))
    assert out[FACE][0][:1000] == b"F" * 1000 and out[FACE][1] == 7     # .bin size kept
    assert out[CAMERA] == (b"c" * 64, 64) and out[HANDS] == (b"h" * 96, 9)


def test_a_size_that_measured_the_entry_follows_the_new_length():
    evd = _build_evd([(CAMERA, b"c" * 64, None), (FACE, b"f" * 320, 7)])
    out = _evd_dict(chararc.rebuild_evd(evd, {CAMERA: b"C" * 96}))
    assert out[CAMERA] == (b"C" * 96, 96)


def test_replacing_an_entry_the_evd_does_not_have_is_an_error():
    with pytest.raises(chararc.ArcError, match="not entries"):
        chararc.rebuild_evd(_build_evd([(CAMERA, b"c" * 64, None)]), {FACE: b"x"})


# ----------------------------------------------------------- cutscene builder
@pytest.fixture
def game(tmp_path):
    """Two cutscenes carrying the same face/hands parts; each scene's pack
    holds the same face image at a different index (as the game's do)."""
    bio4 = tmp_path / "BIO4"
    for d in ("Evd", "ImagePackHD", "ImagePack"):
        (bio4 / d).mkdir(parents=True)
    face_tex = FAKE_DDS + b"\x11"
    for evd, pack_id, files in (("r100s20", 0x0D100200, [(face_tex, 1), (FAKE_TGA, 0)]),
                                ("r101s00", 0x0D101000,
                                 [(FAKE_TGA, 0), (FAKE_DDS + b"\x22", 1), (face_tex, 1)])):
        (bio4 / "Evd" / f"{evd}.evd").write_bytes(_build_evd(
            [(CAMERA, evd.encode() * 8, None), (FACE, b"f" * 320, 7), (HANDS, b"h" * 96, 9)]))
        (bio4 / "ImagePackHD" / f"{pack_id:08x}.pack.yz2").write_bytes(_build_pack(pack_id, files))
        (bio4 / "ImagePack" / f"{pack_id:08x}.pack.yz2").write_bytes(_build_pack(pack_id, files))
    return chararc.GameFiles(str(bio4))


@pytest.fixture
def target():
    face_sha1 = chararc.sha1_hex(FAKE_DDS + b"\x11")
    return {
        "contexts": ["cutscene.main"],
        "cutscenes": [{"file": "Evd/r100s20.evd", "entries": [FACE, HANDS]},
                      {"file": "Evd/r101s00.evd", "entries": [FACE, HANDS]}],
        "entry_sha1": {FACE: chararc.sha1_hex(b"f" * 320), HANDS: chararc.sha1_hex(b"h" * 96)},
        "texture_index": {face_sha1: [["0d100200", 0], ["0d101000", 2]]},
    }


def test_an_edited_part_is_bound_in_every_cutscene(game, target):
    arc = chararc.build_cutscene_from_exports(
        {"id": "x"}, target, "Evd/r100s20.evd", [(FACE, b"NEWFACE." * 48), (HANDS, b"h" * 96)], game)
    assert sorted(b.target for b in arc.bindings) == [
        f"evd:Evd/r100s20.evd#{FACE}", f"evd:Evd/r101s00.evd#{FACE}"]


def test_an_edited_texture_lands_wherever_the_same_image_is(game, target):
    arc = chararc.build_cutscene_from_exports(
        {"id": "x"}, target, "Evd/r100s20.evd", [("0d100200_000.dds", FAKE_DDS + b"\x99")], game)
    assert sorted(b.target for b in arc.bindings) == [
        "pack:ImagePack/0d100200.pack.yz2#000", "pack:ImagePack/0d101000.pack.yz2#002",
        "pack:ImagePackHD/0d100200.pack.yz2#000", "pack:ImagePackHD/0d101000.pack.yz2#002"]


def test_baking_a_cutscene_package_rewrites_every_copy(game, target):
    arc = chararc.read_arc(chararc.write_arc(chararc.build_cutscene_from_exports(
        {"id": "x"}, target, "Evd/r100s20.evd",
        [(FACE, b"NEWFACE." * 48), ("0d100200_000.dds", FAKE_DDS + b"\x99")], game)))
    out = chararc.bake([arc], game).outputs
    for evd in ("Evd/r100s20.evd", "Evd/r101s00.evd"):
        assert _evd_dict(out[evd])[FACE][0] == b"NEWFACE." * 48
    textures = [d for _n, d in _entries(out["ImagePackHD/0d101000.pack.yz2"])]
    assert textures == [FAKE_TGA, FAKE_DDS + b"\x22", FAKE_DDS + b"\x99"]


def test_a_cutscene_install_that_differs_is_refused(game, target, tmp_path):
    arc = chararc.read_arc(chararc.write_arc(chararc.build_cutscene_from_exports(
        {"id": "x"}, target, "Evd/r100s20.evd", [(FACE, b"NEWFACE." * 48)], game)))
    path = os.path.join(game.bio4, "Evd", "r101s00.evd")
    with open(path, "wb") as f:
        f.write(_build_evd([(CAMERA, b"c" * 64, None), (FACE, b"modded!!" * 40, 7), (HANDS, b"h" * 96, 9)]))
    with pytest.raises(chararc.ArcError, match="not what the package was made to replace"):
        chararc.bake([arc], chararc.GameFiles(game.bio4))


# ----------------------------------------------------------- new textures
FACE_TPL = "event/model/ev0000/ev0001.tpl"
FACE_TPL_VARIANT = "event/model/ev0000/ev0001_r101.tpl"
INFO = struct.pack("<2H6If4B", 64, 64, 14, 0, 0, 0, 1, 1, 0.0, 0, 0, 0, 1)
FACE_TEX = FAKE_DDS + b"\x11"
NEW_TEX = FAKE_DDS + b"\x77"


def _tpl(*slots):
    return build_tpl(0x78563412, [TplSlot(INFO, p, t) for p, t in slots])


@pytest.fixture
def tex_game(tmp_path):
    """Scene 1 draws the face with ev0001.tpl from its pack; scene 2 with a
    variant of it (ev0001_r101.tpl, like Ashley's ev0101_r215.tpl) from a
    pack holding the face image at another index."""
    bio4 = tmp_path / "BIO4"
    for d in ("Evd", "ImagePackHD", "ImagePack"):
        (bio4 / d).mkdir(parents=True)
    scenes = (("r100s20", 0x0D100200, [(FACE_TEX, 1), (FAKE_TGA, 0)], FACE_TPL, [(0x0D100200, 0)]),
              ("r101s00", 0x0D101000, [(FAKE_TGA, 0), (FAKE_DDS + b"\x22", 1), (FACE_TEX, 1)],
               FACE_TPL_VARIANT, [(0x0D101000, 2)]))
    for evd, pack_id, files, tpl_name, slots in scenes:
        (bio4 / "Evd" / f"{evd}.evd").write_bytes(_build_evd(
            [(CAMERA, evd.encode() * 8, None), (FACE, b"f" * 320, 7), (tpl_name, _tpl(*slots), None)]))
        for folder in ("ImagePackHD", "ImagePack"):
            (bio4 / folder / f"{pack_id:08x}.pack.yz2").write_bytes(_build_pack(pack_id, files))
    return chararc.GameFiles(str(bio4))


@pytest.fixture
def tex_target(target):
    target["cutscenes"] = [{"file": "Evd/r100s20.evd", "entries": [FACE]},
                           {"file": "Evd/r101s00.evd", "entries": [FACE]}]
    target["texture_index"] = {chararc.sha1_hex(FACE_TEX): [["0d100200", 0], ["0d101000", 2]]}
    return target


def _bake_tex(tex_game, tex_target, exported):
    arc = chararc.build_cutscene_from_exports({"id": "x"}, tex_target, "Evd/r100s20.evd", exported, tex_game)
    return chararc.bake([chararc.read_arc(chararc.write_arc(arc))], tex_game).outputs


def _slots(evd_payload, name):
    return [(s.pack_id, s.texture_id) for s in read_tpl(_evd_dict(evd_payload)[name][0])[1]]


def test_a_new_texture_is_appended_to_every_scene_pack(tex_game, tex_target):
    out = _bake_tex(tex_game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x0D100200, 2))),
                                           ("0d100200_002.dds", NEW_TEX)])
    assert _slots(out["Evd/r100s20.evd"], FACE_TPL) == [(0x0D100200, 0), (0x0D100200, 2)]
    for folder in ("ImagePackHD", "ImagePack"):
        assert [d for _n, d in _entries(out[f"{folder}/0d100200.pack.yz2"])][-1] == NEW_TEX
        assert [d for _n, d in _entries(out[f"{folder}/0d101000.pack.yz2"])][-1] == NEW_TEX


def test_a_variant_tpl_grows_with_its_base(tex_game, tex_target):
    out = _bake_tex(tex_game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x0D100200, 2))),
                                           ("0d100200_002.dds", NEW_TEX)])
    assert _slots(out["Evd/r101s00.evd"], FACE_TPL_VARIANT) == [(0x0D101000, 2), (0x0D101000, 3)]


def test_a_scene_tpl_that_cannot_be_read_is_left_alone(tex_game, tex_target):
    """Pop Star Ashley's s*.evd: ev0104.tpl's table entry points at padding."""
    path = os.path.join(tex_game.bio4, "Evd", "r101s00.evd")
    with open(path, "wb") as f:
        f.write(_build_evd([(CAMERA, b"c" * 64, None), (FACE, b"f" * 320, 7),
                            (FACE_TPL_VARIANT, b" " * 64, None)]))
    game = chararc.GameFiles(tex_game.bio4)
    out = _bake_tex(game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x0D100200, 2))),
                                       ("0d100200_002.dds", NEW_TEX)])
    assert "Evd/r101s00.evd" not in out and "Evd/r100s20.evd" in out


def test_reusing_an_existing_image_points_to_it_in_each_scene(tex_game, tex_target):
    out = _bake_tex(tex_game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x0D100200, 1)))])
    assert _slots(out["Evd/r101s00.evd"], FACE_TPL_VARIANT) == [(0x0D101000, 2), (0x0D101000, 0)]
    assert "ImagePackHD/0d101000.pack.yz2" not in out


def test_a_tpl_exported_under_its_bare_name_is_still_rewritten(tex_game, tex_target):
    """A whole-character export names the scene .tpl "ev0100.tpl", not
    "event/model/ev0100/ev0100.tpl": Ashley's jacket drew from slots the
    scene's .tpl never got (textures from past its end)."""
    out = _bake_tex(tex_game, tex_target, [("ev0001.tpl", _tpl((0x0D100200, 0), (0x0D100200, 2))),
                                           ("0d100200_002.dds", NEW_TEX)])
    assert _slots(out["Evd/r100s20.evd"], FACE_TPL) == [(0x0D100200, 0), (0x0D100200, 2)]
    assert _slots(out["Evd/r101s00.evd"], FACE_TPL_VARIANT) == [(0x0D101000, 2), (0x0D101000, 3)]


LEON_TEX = FAKE_DDS + b"\x55"


def test_a_slot_on_another_character_s_pack_is_copied_into_every_scene_pack(tex_game, tex_target):
    """Leon's jacket put on Ashley: its slots name Leon's pack (01000000),
    which no scene of hers loads."""
    for folder in ("ImagePackHD", "ImagePack"):
        with open(os.path.join(tex_game.bio4, folder, "01000000.pack.yz2"), "wb") as f:
            f.write(_build_pack(0x01000000, [(FAKE_TGA, 0), (LEON_TEX, 1)]))
    game = chararc.GameFiles(tex_game.bio4)
    out = _bake_tex(game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x01000000, 1)))])
    assert _slots(out["Evd/r100s20.evd"], FACE_TPL) == [(0x0D100200, 0), (0x0D100200, 2)]
    assert _slots(out["Evd/r101s00.evd"], FACE_TPL_VARIANT) == [(0x0D101000, 2), (0x0D101000, 3)]
    for folder in ("ImagePackHD", "ImagePack"):
        assert [d for _n, d in _entries(out[f"{folder}/0d100200.pack.yz2"])][-1] == LEON_TEX
        assert [d for _n, d in _entries(out[f"{folder}/0d101000.pack.yz2"])][-1] == LEON_TEX
        assert f"{folder}/01000000.pack.yz2" not in out


RENAMED = "event/model/ev0c00/pl0c0a.bin"
RENAMED_TPL = "event/model/ev0c00/pl0c0a.tpl"


def test_a_scene_naming_a_part_otherwise_gets_the_edit_under_its_own_name(tmp_path, target):
    """Ada's spy body is em/pl02/pl020a.bin in the s*.evd but
    event/model/ev0c00/pl0c0a.bin, the same bytes, in two island scenes."""
    bio4 = tmp_path / "BIO4"
    (bio4 / "Evd").mkdir(parents=True)
    (bio4 / "Evd" / "r100s20.evd").write_bytes(_build_evd([(CAMERA, b"c" * 64, None), (FACE, b"f" * 320, 7)]))
    (bio4 / "Evd" / "r405s00.evd").write_bytes(
        _build_evd([(CAMERA, b"d" * 64, None), (RENAMED, b"f" * 320, 7)]))
    target["cutscenes"] = [{"file": "Evd/r100s20.evd", "entries": [FACE]},
                           {"file": "Evd/r405s00.evd", "entries": [RENAMED], "aliases": {FACE: RENAMED}}]
    game = chararc.GameFiles(str(bio4))
    arc = chararc.build_cutscene_from_exports(
        {"id": "x"}, target, "Evd/r100s20.evd", [(FACE, b"NEWFACE." * 48)], game)
    assert sorted(b.target for b in arc.bindings) == [
        f"evd:Evd/r100s20.evd#{FACE}", f"evd:Evd/r405s00.evd#{RENAMED}"]
    out = chararc.bake([chararc.read_arc(chararc.write_arc(arc))], game).outputs
    assert _evd_dict(out["Evd/r405s00.evd"])[RENAMED][0] == b"NEWFACE." * 48


def test_a_renamed_tpl_is_rewritten_and_the_scene_tpl_of_the_old_name_left_alone(tex_game, tex_target):
    """In Ada's island scenes the body draws with pl0c0a.tpl; the
    em/pl02/pl020a.tpl there belongs to another model (her hookshot)."""
    path = os.path.join(tex_game.bio4, "Evd", "r101s00.evd")
    with open(path, "wb") as f:
        f.write(_build_evd([(CAMERA, b"c" * 64, None), (RENAMED, b"f" * 320, 7),
                            (RENAMED_TPL, _tpl((0x0D101000, 2)), None),
                            (FACE_TPL, _tpl((0x0D101000, 0)), None)]))
    tex_target["cutscenes"][1] = {"file": "Evd/r101s00.evd", "entries": [RENAMED],
                                  "aliases": {FACE: RENAMED, FACE_TPL: RENAMED_TPL}}
    game = chararc.GameFiles(tex_game.bio4)
    out = _bake_tex(game, tex_target, [(FACE_TPL, _tpl((0x0D100200, 0), (0x0D100200, 2))),
                                       ("0d100200_002.dds", NEW_TEX)])
    assert _slots(out["Evd/r101s00.evd"], RENAMED_TPL) == [(0x0D101000, 2), (0x0D101000, 3)]
    assert _slots(out["Evd/r101s00.evd"], FACE_TPL) == [(0x0D101000, 0)]


def test_evd_targets_are_addressed_by_entry_name():
    assert chararc.parse_target(f"evd:Evd/r100s20.evd#{FACE}") == ("evd", "Evd/r100s20.evd", FACE)
    assert chararc.make_target("evd", "Evd/r100s20.evd", FACE) == f"evd:Evd/r100s20.evd#{FACE}"
    with pytest.raises(chararc.ArcError):
        chararc.parse_target("udas:Em/pl00.udas#abc")


# ----------------------------------------------------------- real install
def test_rebuilding_a_real_cutscene_unchanged_is_identical(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    target = next((t for t in chararc.load_catalog()["characters"]["leon"]["targets"]
                   if t["id"] == "cutscene.main"), None)
    rel = target and target.get("canonical")
    if not rel or not game.exists(rel):
        skip_missing("the catalog's canonical cutscene is not in this install")
    payload = game.payload(rel)
    assert chararc.rebuild_evd(payload, {}) == payload
