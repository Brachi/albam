"""R4CA character packages - albam.engines.cie.chararc.

Everything here runs on synthetic containers written by the tests themselves
(no game data): a two-texture pack, and a UDAS holding a mesh stand-in and a
.tpl. The last test uses the install through --game-dir.
"""
import os
import struct

import pytest

from tests.skip_policy import skip_missing

from albam.engines.cie import chararc
from albam.engines.cie.archive import _build_dat_block
from albam.engines.cie.tpl_io import TplSlot, build_tpl, read_tpl
from tests.cie.test_pack_writer import FAKE_DDS, FAKE_TGA, _build_pack, _entries

PACK_ID = 0x01000000
INFO = struct.pack("<2H6If4B", 64, 64, 14, 0, 0, 0, 1, 1, 0.0, 0, 0, 0, 1)


def _build_udas(entries):
    """A little-endian UDAS: 8 signature words, a DAT block descriptor at
    0x20, the terminator, padding to 1024, then the DAT block."""
    block = _build_dat_block(entries)
    head = bytearray(1024)
    struct.pack_into("<8I", head, 0, *([0x12345678] * 8))
    struct.pack_into("<4I", head, 0x20, 0, len(block), 0, 1024)
    struct.pack_into("<4I", head, 0x40, 0xFFFFFFFF, 0, 0, 0)
    return bytes(head) + block


def _tpl(*texture_ids):
    return build_tpl(0x78563412, [TplSlot(INFO, PACK_ID, t) for t in texture_ids])


@pytest.fixture
def game(tmp_path):
    bio4 = tmp_path / "BIO4"
    (bio4 / "Em").mkdir(parents=True)
    (bio4 / "ImagePackHD").mkdir()
    (bio4 / "Em" / "pl00.udas").write_bytes(
        _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1)), ("BIN", b"MESH2..." * 10)]))
    (bio4 / "ImagePackHD" / "01000000.pack.yz2").write_bytes(
        _build_pack(PACK_ID, [(FAKE_DDS, 1), (FAKE_TGA, 0)]))
    return chararc.GameFiles(str(bio4))


def _arc(game, name, bindings):
    arc = chararc.CharacterArc(meta={"id": name, "name": name, "character": "leon"})
    for target, op, data, extra in bindings:
        rel = chararc.parse_target(target)[1]
        arc.bind(target, op, data, contexts=["gameplay.campaign"],
                 base_sha256=chararc.sha256_hex(game.payload(rel)), **extra)
    return chararc.read_arc(chararc.write_arc(arc))


# ----------------------------------------------------------- container
def test_a_package_round_trips_through_its_bytes(game):
    arc = chararc.CharacterArc(meta={"id": "x", "author": "me", "character": "leon"})
    arc.bind("udas:Em/pl00.udas#000", "replace", b"A" * 5000, contexts=["gameplay.campaign"])
    arc.bind("pack:ImagePackHD/01000000.pack.yz2#001", "replace", b"B" * 16)
    back = chararc.read_arc(chararc.write_arc(arc))
    assert back.meta["author"] == "me"
    assert [b.target for b in back.bindings] == [b.target for b in arc.bindings]
    assert back.blobs == arc.blobs
    assert back.manifest()["contexts_covered"] == ["gameplay.campaign"]


def test_identical_payloads_are_stored_once():
    arc = chararc.CharacterArc()
    for i in range(5):
        arc.bind(f"udas:Em/pl00.udas#{i:03d}", "replace", b"same mesh")
    back = chararc.read_arc(chararc.write_arc(arc))
    assert len(back.blobs) == 1 and len(back.bindings) == 5


@pytest.mark.parametrize("where", ["manifest", "blob"])
def test_a_corrupted_package_is_refused(where):
    arc = chararc.CharacterArc(meta={"id": "x"})
    arc.bind("udas:Em/pl00.udas#000", "replace", os.urandom(4000))
    data = bytearray(chararc.write_arc(arc, compress=False))
    offset = chararc.HEADER_SIZE + 10 if where == "manifest" else len(data) - 5
    data[offset] ^= 0xFF
    with pytest.raises(chararc.ArcError, match="corrupt"):
        chararc.read_arc(bytes(data))


def test_a_foreign_file_is_refused():
    with pytest.raises(chararc.ArcError, match="not an R4CA"):
        chararc.read_arc(b"ARC\x00" + b"\x00" * 100)


def test_validation_flags_what_cannot_be_applied():
    arc = chararc.CharacterArc()
    arc.bind("udas:Em/pl00.udas", "replace", b"x")                   # no index
    arc.bind("udas:Em/pl00.udas#200", "append", b"x")                # append without ext
    arc.bind("file:../outside.bin", "replace", b"x")                 # escapes BIO4
    arc.bind("sdt:SS/eng/ss_term.sdt#001", "replace", b"x")          # unknown, required
    arc.bind("dat:SS/eng/ss_pzzl.dat#070", "append", b"x")           # dat entries are replaced
    arc.bind("fix:Title/x.fix#000", "replace", b"x", required=False)  # unknown, optional
    errors, warnings = chararc.validate_arc(arc)
    text = " ".join(errors)
    assert "needs an #index" in text and "extension" in text and "escapes" in text
    assert "'sdt'" in text and "dat entries can only be replaced" in text
    assert any("'fix'" in w and "skipped" in w for w in warnings)


# ----------------------------------------------------------- build
def test_unedited_exports_produce_no_bindings(game):
    exported = [(f"pl00_{i:03d}.{ext.lower()}", data)
                for i, (ext, data) in enumerate(chararc.udas_entries(game.payload("Em/pl00.udas")))]
    arc = chararc.build_from_exports({"id": "noop"}, "Em/pl00.udas", exported, game)
    assert arc.bindings == []


def test_exports_become_replace_and_append_bindings(game):
    exported = [("pl00_000.bin", b"EDITED.." * 6), ("pl00_003.bin", b"NEWMESH." * 10),
                ("01000000_000.dds", FAKE_DDS + b"\x01"), ("01000000_002.dds", FAKE_DDS + b"\x02")]
    arc = chararc.build_from_exports({"id": "e"}, "Em/pl00.udas", exported, game)
    got = {(b.target, b.op) for b in arc.bindings}
    assert got == {("udas:Em/pl00.udas#000", "replace"), ("udas:Em/pl00.udas#003", "append"),
                   ("pack:ImagePackHD/01000000.pack.yz2#000", "replace"),
                   ("pack:ImagePackHD/01000000.pack.yz2#002", "append")}


# ----------------------------------------------------------- bake
def test_bake_applies_replacements_and_appends(game):
    arc = _arc(game, "a", [
        ("udas:Em/pl00.udas#000", "replace", b"EDITED.." * 6, {}),
        ("udas:Em/pl00.udas#003", "append", b"EXTRA..." * 10, {"ext": "bin"}),
        ("pack:ImagePackHD/01000000.pack.yz2#001", "replace", FAKE_TGA + b"\x09", {}),
    ])
    report = chararc.bake([arc], game)
    entries = chararc.udas_entries(report.outputs["Em/pl00.udas"])
    assert [d for _e, d in entries] == [b"EDITED.." * 6, _tpl(0, 1), b"MESH2..." * 10, b"EXTRA..." * 10]
    assert entries[3][0] == "BIN"
    textures = [d for _n, d in _entries(report.outputs["ImagePackHD/01000000.pack.yz2"])]
    assert textures == [FAKE_DDS, FAKE_TGA + b"\x09"]


def test_an_unaligned_entry_comes_back_padded_to_the_dat_alignment(game):
    """A DAT entry's size is the distance to the next one, and entries start
    on 16-byte boundaries - so a payload whose length is not a multiple of 16
    reads back with zero padding. Shipped .bin/.tpl sizes are all aligned."""
    arc = _arc(game, "pad", [("udas:Em/pl00.udas#000", "replace", b"x" * 60, {})])
    entries = chararc.udas_entries(chararc.bake([arc], game).outputs["Em/pl00.udas"])
    assert entries[0][1] == b"x" * 60 + b"\x00" * 4


def test_two_packages_appending_textures_are_renumbered(game):
    """Both mods add "texture 2" to Leon's pack and point a .tpl at it; the
    second one's texture becomes number 3 and its .tpl is rewritten."""
    a = _arc(game, "hair", [
        ("pack:ImagePackHD/01000000.pack.yz2#002", "append", FAKE_DDS + b"\xa1", {}),
        ("udas:Em/pl00.udas#001", "replace", _tpl(0, 2), {}),
    ])
    b = _arc(game, "jacket", [
        ("pack:ImagePackHD/01000000.pack.yz2#002", "append", FAKE_DDS + b"\xb2", {}),
        ("udas:Em/pl00.udas#004", "append", _tpl(2, 1), {"ext": "tpl"}),
    ])
    report = chararc.bake([a, b], game)
    textures = [d for _n, d in _entries(report.outputs["ImagePackHD/01000000.pack.yz2"])]
    assert textures == [FAKE_DDS, FAKE_TGA, FAKE_DDS + b"\xa1", FAKE_DDS + b"\xb2"]
    entries = chararc.udas_entries(report.outputs["Em/pl00.udas"])
    assert [s.texture_id for s in read_tpl(entries[1][1])[1]] == [0, 2]   # hair: untouched
    assert [s.texture_id for s in read_tpl(entries[3][1])[1]] == [3, 1]   # jacket: 2 -> 3
    assert report.conflicts == []


def test_new_textures_numbered_past_the_pack_s_end_are_compacted(game):
    """Exported while a mod had grown Leon's pack (29 -> 33 textures), the
    mask's textures were numbered 33 and 34 on an original pack of 29; bake
    refused. They go right after the original's last texture instead, and
    the .tpl that uses them is rewritten to match."""
    arc = _arc(game, "mask", [
        ("pack:ImagePackHD/01000000.pack.yz2#006", "append", FAKE_DDS + b"\xa1", {}),
        ("pack:ImagePackHD/01000000.pack.yz2#005", "append", FAKE_DDS + b"\xa0", {}),
        ("udas:Em/pl00.udas#001", "replace", _tpl(0, 5, 6), {}),
    ])
    report = chararc.bake([arc], game)
    textures = [d for _n, d in _entries(report.outputs["ImagePackHD/01000000.pack.yz2"])]
    assert textures == [FAKE_DDS, FAKE_TGA, FAKE_DDS + b"\xa0", FAKE_DDS + b"\xa1"]
    entries = chararc.udas_entries(report.outputs["Em/pl00.udas"])
    assert [s.texture_id for s in read_tpl(entries[1][1])[1]] == [0, 2, 3]


def test_a_tpl_naming_a_texture_the_pack_lacks_is_refused(game):
    """That is a crash on load in game."""
    arc = _arc(game, "stale", [("udas:Em/pl00.udas#001", "replace", _tpl(0, 1, 7), {})])
    with pytest.raises(chararc.ArcError, match="crash"):
        chararc.bake([arc], game)


def test_two_packages_replacing_one_entry_report_a_conflict(game):
    a = _arc(game, "first", [("udas:Em/pl00.udas#002", "replace", b"A" * 16, {})])
    b = _arc(game, "second", [("udas:Em/pl00.udas#002", "replace", b"B" * 16, {})])
    report = chararc.bake([a, b], game)
    assert chararc.udas_entries(report.outputs["Em/pl00.udas"])[2][1] == b"B" * 16
    assert report.conflicts and "first overridden by second" in report.conflicts[0]


def test_a_package_made_for_other_files_is_refused(game):
    arc = chararc.CharacterArc(meta={"id": "stale"})
    arc.bind("udas:Em/pl00.udas#000", "replace", b"x", base_sha256="0" * 64)
    with pytest.raises(chararc.ArcError, match="not the file the package was made for"):
        chararc.bake([chararc.read_arc(chararc.write_arc(arc))], game)


def test_an_optional_unknown_target_is_skipped(game):
    arc = _arc(game, "future", [("udas:Em/pl00.udas#000", "replace", b"E" * 16, {})])
    arc.bind("fix:Title/x.fix#000", "replace", b"x", required=False)
    report = chararc.bake([arc], game)
    assert "Em/pl00.udas" in report.outputs
    assert any("fix:Title/x.fix" in s for s in report.skipped)


def test_merging_packages_keeps_every_target_once_the_last_winning():
    a, b = chararc.CharacterArc(), chararc.CharacterArc()
    a.bind("udas:Em/pl00.udas#000", "replace", b"A0", contexts=["x"])
    a.bind("udas:Em/pl00.udas#002", "replace", b"A2")
    b.bind("udas:Em/pl00.udas#002", "replace", b"B2")
    merged = chararc.merge_arcs({"id": "m"}, [a, b])
    got = {x.target: merged.blobs[x.blob] for x in merged.bindings}
    assert got == {"udas:Em/pl00.udas#000": b"A0", "udas:Em/pl00.udas#002": b"B2"}
    assert merged.meta == {"id": "m"} and merged.bindings[0].contexts == ["x"]


# ----------------------------------------------------------- twin copies
TWIN_PACK = 0x010000BB
TEX_A, TEX_B = FAKE_DDS + b"\x0a", FAKE_DDS + b"\x0b"


@pytest.fixture
def twins(tmp_path):
    """Two model archives with the same mesh and their own packs holding the
    same two images in opposite order - Pop Star Ashley's pl05 and pl15."""
    bio4 = tmp_path / "BIO4"
    (bio4 / "Em").mkdir(parents=True)
    for folder in ("ImagePackHD", "ImagePack"):
        (bio4 / folder).mkdir()
        (bio4 / folder / "010000aa.pack.yz2").write_bytes(_build_pack(0x010000AA, [(TEX_A, 1), (TEX_B, 1)]))
        (bio4 / folder / "010000bb.pack.yz2").write_bytes(_build_pack(TWIN_PACK, [(TEX_B, 1), (TEX_A, 1)]))
    tpl_a = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in (0, 1)])
    tpl_b = build_tpl(0x78563412, [TplSlot(INFO, TWIN_PACK, t) for t in (1, 0)])
    (bio4 / "Em" / "plaa.udas").write_bytes(_build_udas([("BIN", b"MESH0..." * 10), ("TPL", tpl_a),
                                                         ("BIN", b"ONLYAA.." * 10)]))
    (bio4 / "Em" / "plbb.udas").write_bytes(_build_udas([("BIN", b"MESH0..." * 10), ("TPL", tpl_b)]))
    return chararc.GameFiles(str(bio4))


def _twin_source_arc(game):
    grown = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in (0, 1, 2)])
    return _arc(game, "src", [
        ("udas:Em/plaa.udas#000", "replace", b"EDITED.." * 6, {}),
        ("udas:Em/plaa.udas#001", "replace", grown, {}),
        ("pack:ImagePackHD/010000aa.pack.yz2#002", "append", FAKE_DDS + b"\x99", {"ext": "dds"}),
        ("pack:ImagePack/010000aa.pack.yz2#002", "append", FAKE_DDS + b"\x99", {"ext": "dds"}),
    ])


def test_an_edit_goes_to_the_twin_with_its_own_pack(twins):
    arc = _twin_source_arc(twins)
    skipped = chararc.add_twin(arc, "Em/plaa.udas", "Em/plbb.udas", twins)
    assert skipped == []
    out = chararc.bake([arc], twins).outputs
    entries = chararc.udas_entries(out["Em/plbb.udas"])
    assert entries[0][1] == b"EDITED.." * 6
    slots = read_tpl(entries[1][1])[1]
    assert [(s.pack_id, s.texture_id) for s in slots] == [(TWIN_PACK, 1), (TWIN_PACK, 0), (TWIN_PACK, 2)]
    for folder in ("ImagePackHD", "ImagePack"):
        textures = [d for _n, d in _entries(out[f"{folder}/010000bb.pack.yz2"])]
        assert textures == [TEX_B, TEX_A, FAKE_DDS + b"\x99"]


def test_a_repainted_texture_goes_where_the_twin_keeps_that_image(twins):
    arc = _arc(twins, "src", [("pack:ImagePackHD/010000aa.pack.yz2#000", "replace", TEX_A + b"!", {})])
    assert chararc.add_twin(arc, "Em/plaa.udas", "Em/plbb.udas", twins) == []
    out = chararc.bake([arc], twins).outputs
    assert [d for _n, d in _entries(out["ImagePackHD/010000bb.pack.yz2"])] == [TEX_B, TEX_A + b"!"]


SCENE_PACK = 0x0E117000
TEX_C = FAKE_DDS + b"\x0c"


def test_scene_pack_textures_move_into_the_model_s_own_pack(twins, tmp_path):
    """A gameplay part made from a cutscene part comes with .tpl slots on the
    scene's pack, which gameplay never loads: the images go into the
    character's own pack (reused when it has them) and the slots follow."""
    for folder in ("ImagePackHD", "ImagePack"):
        with open(os.path.join(twins.bio4, folder, "0e117000.pack.yz2"), "wb") as f:
            f.write(_build_pack(SCENE_PACK, [(TEX_C, 1), (TEX_A, 1)]))
    game = chararc.GameFiles(twins.bio4)
    tpl = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, 1), TplSlot(INFO, SCENE_PACK, 0),
                                 TplSlot(INFO, SCENE_PACK, 1), TplSlot(INFO, SCENE_PACK, 2)])
    new_scene_texture = FAKE_DDS + b"\x0d"
    out = dict(chararc.localize_textures([("plaa_001.tpl", tpl)], "Em/plaa.udas", game,
                                         {(SCENE_PACK, 2): new_scene_texture}))
    slots = [(s.pack_id, s.texture_id) for s in read_tpl(out["plaa_001.tpl"])[1]]
    assert slots == [(0x010000AA, 1), (0x010000AA, 2), (0x010000AA, 0), (0x010000AA, 3)]
    assert out["010000aa_002.dds"] == TEX_C and out["010000aa_003.dds"] == new_scene_texture


def test_a_grown_tpl_s_shorter_sibling_grows_the_same_way(tmp_path):
    """Ashley's head .tpl files: one of 4 slots and one of 7 starting with the
    same 4 images, the game picking either for the face depending on the
    file. New face textures in the 7-slot one (slots 7, 8) must also be at
    7, 8 in the 4-slot one, padded in between."""
    bio4 = tmp_path / "BIO4"
    (bio4 / "Em").mkdir(parents=True)
    for folder in ("ImagePackHD", "ImagePack"):
        (bio4 / folder).mkdir()
        (bio4 / folder / "010000aa.pack.yz2").write_bytes(
            _build_pack(0x010000AA, [(FAKE_DDS + bytes([i]), 1) for i in range(7)]))
    short = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in range(4)])
    long_ = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in range(7)])
    (bio4 / "Em" / "plaa.udas").write_bytes(_build_udas([("BIN", b"FACE...." * 8), ("TPL", short),
                                                         ("BIN", b"HAIR...." * 8), ("TPL", long_)]))
    game = chararc.GameFiles(str(bio4))
    grown = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in (*range(7), 7, 8)])
    out = dict(chararc.sync_sibling_tpls([("plaa_003.tpl", grown)], "Em/plaa.udas", game))
    slots = [s.texture_id for s in read_tpl(out["plaa_001.tpl"])[1]]
    assert slots == [0, 1, 2, 3, 0, 0, 0, 7, 8]
    assert out["plaa_003.tpl"] == grown


def test_a_pose_only_the_twin_has_takes_the_edit_of_its_named_source(twins):
    """pl15_010 is a left-hand pose pl05 lacks, the same mesh as pl05_014
    posed otherwise: left alone, it showed the original hand in a mod that
    replaced every hand of pl05. The catalog names its source part."""
    rel = os.path.join(twins.bio4, "Em", "plbb.udas")
    entries = chararc.udas_entries(open(rel, "rb").read())
    with open(rel, "wb") as f:
        f.write(_build_udas(entries + [("BIN", b"POSE...." * 10)]))
    game = chararc.GameFiles(twins.bio4)
    arc = _arc(game, "src", [("udas:Em/plaa.udas#000", "replace", b"EDITED.." * 6, {})])
    assert chararc.add_twin(arc, "Em/plaa.udas", "Em/plbb.udas", game, fills={2: 0}) == []
    entries = chararc.udas_entries(chararc.bake([arc], game).outputs["Em/plbb.udas"])
    assert entries[0][1] == entries[2][1] == b"EDITED.." * 6


def test_an_entry_the_twin_lacks_is_reported(twins):
    arc = _arc(twins, "src", [("udas:Em/plaa.udas#002", "replace", b"EDITED.." * 6, {})])
    assert chararc.add_twin(arc, "Em/plaa.udas", "Em/plbb.udas", twins) == ["udas:Em/plaa.udas#002"]


# ----------------------------------------------------------- copies with their own meshes
CC_PACK = 0x010000CC
TEX_X, TEX_N = FAKE_DDS + b"\x0e", FAKE_DDS + b"\x0f"


@pytest.fixture
def own_mesh_copy(tmp_path):
    """plaa; plbb, its byte copy laid out in another order (pl01 and the
    castle's pl11); plcc, laid out like plbb but with meshes and a pack of its
    own (pl21: the same outfit, its face rigged to its own expressions)."""
    bio4 = tmp_path / "BIO4"
    (bio4 / "Em").mkdir(parents=True)
    packs = {"010000aa": [TEX_A, TEX_B], "010000bb": [TEX_B, TEX_A], "010000cc": [TEX_B, TEX_X]}
    for folder in ("ImagePackHD", "ImagePack"):
        (bio4 / folder).mkdir()
        for name, images in packs.items():
            (bio4 / folder / f"{name}.pack.yz2").write_bytes(
                _build_pack(int(name, 16), [(img, 1) for img in images]))

    def tpl(pack, ids):
        return build_tpl(0x78563412, [TplSlot(INFO, pack, t) for t in ids])
    (bio4 / "Em" / "plaa.udas").write_bytes(_build_udas([
        ("BIN", b"BODY...." * 8), ("TPL", tpl(0x010000AA, (0, 1))), ("BIN", b"FACE...." * 8)]))
    (bio4 / "Em" / "plbb.udas").write_bytes(_build_udas([
        ("TPL", tpl(0x010000BB, (1, 0))), ("BIN", b"FACE...." * 8), ("BIN", b"BODY...." * 8)]))
    (bio4 / "Em" / "plcc.udas").write_bytes(_build_udas([
        ("TPL", tpl(CC_PACK, (1, 0))), ("BIN", b"FACEcc.." * 8), ("BIN", b"BODYcc.." * 8)]))
    return chararc.GameFiles(str(bio4))


def test_an_edit_reaches_a_copy_with_its_own_meshes_but_not_its_face(own_mesh_copy):
    game = own_mesh_copy
    grown = build_tpl(0x78563412, [TplSlot(INFO, 0x010000AA, t) for t in (0, 1, 2)])
    arc = _arc(game, "src", [
        ("udas:Em/plaa.udas#000", "replace", b"EDITED.." * 6, {}),
        ("udas:Em/plaa.udas#001", "replace", grown, {}),
        ("pack:ImagePackHD/010000aa.pack.yz2#002", "append", TEX_N, {"ext": "dds"}),
        ("pack:ImagePack/010000aa.pack.yz2#002", "append", TEX_N, {"ext": "dds"}),
    ])
    skipped = chararc.add_layout_twin(arc, "Em/plaa.udas", "Em/plcc.udas", "Em/plbb.udas", [1], game)
    assert skipped == []
    out = chararc.bake([arc], game).outputs
    entries = chararc.udas_entries(out["Em/plcc.udas"])
    assert entries[2][1] == b"EDITED.." * 6
    assert entries[1][1] == b"FACEcc.." * 8                 # its own face stays
    # the copied body is drawn with the source's images, not the copy's variants
    assert [(s.pack_id, s.texture_id) for s in read_tpl(entries[0][1])[1]] == \
        [(CC_PACK, 2), (CC_PACK, 0), (CC_PACK, 3)]
    for folder in ("ImagePackHD", "ImagePack"):
        assert [d for _n, d in _entries(out[f"{folder}/010000cc.pack.yz2"])] == [TEX_B, TEX_X, TEX_A, TEX_N]


def test_an_unedited_body_still_brings_the_source_s_tpl(own_mesh_copy):
    """The copy's .tpl names its own image variants (other UV layouts): a
    body copied over without its .tpl would be drawn with them."""
    game = own_mesh_copy
    arc = _arc(game, "src", [("udas:Em/plaa.udas#000", "replace", b"EDITED.." * 6, {})])
    chararc.add_layout_twin(arc, "Em/plaa.udas", "Em/plcc.udas", "Em/plbb.udas", [1], game)
    entries = chararc.udas_entries(chararc.bake([arc], game).outputs["Em/plcc.udas"])
    assert [(s.pack_id, s.texture_id) for s in read_tpl(entries[0][1])[1]] == [(CC_PACK, 2), (CC_PACK, 0)]


def test_a_face_only_edit_leaves_the_copy_alone(own_mesh_copy):
    game = own_mesh_copy
    arc = _arc(game, "src", [("udas:Em/plaa.udas#002", "replace", b"EDITED.." * 6, {})])
    skipped = chararc.add_layout_twin(arc, "Em/plaa.udas", "Em/plcc.udas", "Em/plbb.udas", [1], game)
    assert skipped == ["udas:Em/plaa.udas#002"]
    assert not [b for b in arc.bindings if "plcc" in b.target or "010000cc" in b.target]


# ----------------------------------------------------------- real install
def test_rebuilding_leon_unchanged_is_identical(pytestconfig):
    """Byte-identical rebuild of the real pl00.udas, through chararc."""
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/pl00.udas"):
        skip_missing("Em/pl00.udas not found in this install")
    payload = game.payload("Em/pl00.udas")
    assert chararc.rebuild_udas(payload, chararc.udas_entries(payload)) == payload


def test_a_part_left_from_an_older_export_is_named_with_the_way_out(pytestconfig):
    """Cowgirl Ashley: parts exported one at a time across albam versions -
    the hair from before the hands moved onto the body .tpl, the .tpl from
    after - left the hair addressing a slot the newer .tpl did not have. The
    refusal must say what to do: export every part again."""
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/pl05.udas"):
        skip_missing("Em/pl05.udas not found in this install")
    payload = game.payload("Em/pl05.udas")
    entries = chararc.udas_entries(payload)
    hair = bytearray(entries[4][1])
    b = Re4UhdBin.from_bytes(bytes(hair))
    b._read()
    hair[b.header.offset_materials + 12] = 60          # first material's diffuse slot
    entries[4] = ("BIN", bytes(hair))
    with pytest.raises(chararc.ArcError, match="export every part"):
        chararc._check_meshes({"Em/pl05.udas": chararc.rebuild_udas(payload, entries)}, game)


def _dds(size, fourcc=b"DXT1", mips=None):
    """A DXT DDS of `size` x `size` with its whole mip chain (zeros)."""
    mips = mips or size.bit_length()
    block = 8 if fourcc == b"DXT1" else 16
    head = bytearray(128)
    head[:4] = b"DDS "
    struct.pack_into("<IIII", head, 4, 124, 0x81007, size, size)
    struct.pack_into("<I", head, 20, max(1, size // 4) ** 2 * block)
    struct.pack_into("<I", head, 28, mips)
    head[84:88] = fourcc
    body = sum(max(1, (size >> m) // 4) ** 2 * block for m in range(mips))
    return bytes(head) + b"\0" * body


def test_leon_s_texture_pack_is_fitted_to_what_his_inventory_holds(tmp_path):
    """Leon's no-jacket pack (01000008) with 8 new 1024x1024 textures: 11.2
    MB, and opening the inventory crashed; at 7.05 MB it opened. The new
    textures are halved, largest first, until the pack fits - the ones the
    game shipped are left alone."""
    from albam.engines.cie.structs.pack import Pack
    bio4 = tmp_path / "BIO4"
    (bio4 / "ImagePackHD").mkdir(parents=True)
    shipped = [(_dds(256), True) for _ in range(4)]
    (bio4 / "ImagePackHD" / "01000008.pack.yz2").write_bytes(_build_pack(0x01000008, shipped))
    game = chararc.GameFiles(str(bio4))
    rel = "ImagePackHD/01000008.pack.yz2"
    new = [(_dds(1024, b"DXT5" if i % 2 else b"DXT1"), True) for i in range(8)]
    outputs = {rel: _build_pack(0x01000008, shipped + new)}
    assert len(outputs[rel]) > 8 * 1024 * 1024
    notes = chararc.fit_texture_budget(outputs, game)
    assert len(outputs[rel]) <= chararc.LEON_PACK_BUDGET_MB["ImagePackHD"] * 1e6
    assert notes and "01000008" in notes[0]
    pack = Pack.from_bytes(outputs[rel])
    pack._read()
    sizes = [struct.unpack_from("<I", bytes(e.data.raw_data), 16)[0] for e in pack.file_entries]
    assert sizes[:4] == [256] * 4
    assert max(sizes[4:]) <= 1024 and min(sizes[4:]) >= 256
    for e in pack.file_entries[4:]:
        data = bytes(e.data.raw_data)
        w, mips = struct.unpack_from("<I", data, 16)[0], struct.unpack_from("<I", data, 28)[0]
        assert len(data) == len(_dds(w, data[84:88], mips))


def test_other_characters_texture_packs_are_left_as_they_are(tmp_path):
    bio4 = tmp_path / "BIO4"
    (bio4 / "ImagePackHD").mkdir(parents=True)
    (bio4 / "ImagePackHD" / "01000016.pack.yz2").write_bytes(_build_pack(0x01000016, [(_dds(256), True)]))
    game = chararc.GameFiles(str(bio4))
    rel = "ImagePackHD/01000016.pack.yz2"
    outputs = {rel: _build_pack(0x01000016, [(_dds(256), True)] + [(_dds(2048), True)] * 3)}
    before = outputs[rel]
    assert chararc.fit_texture_budget(outputs, game) == []
    assert outputs[rel] == before


# ------------------------------------------- textures of a mod imported over
@pytest.fixture
def modded_pack(tmp_path, monkeypatch):
    """pl00 drawn from a pack Fluffy shows with a mod installed: the install's
    copy holds 4 textures (the mod added 2 and 3), Fluffy's Backup the
    game's 2."""
    from albam.engines.cie import fluffy
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    root = tmp_path / "Resident Evil 4"
    for d in ("Em", "ImagePackHD"):
        (root / "BIO4" / d).mkdir(parents=True)
    (root / "BIO4" / "Em" / "pl00.udas").write_bytes(
        _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1))]))
    added = (b"DDS " + b"\x21" * 220, b"DDS " + b"\x42" * 220)
    (root / "BIO4" / "ImagePackHD" / "01000000.pack.yz2").write_bytes(
        _build_pack(PACK_ID, [(FAKE_DDS, 1), (FAKE_TGA, 0), (added[0], 1), (added[1], 1)]))
    (root / "ModdedByFluffyModManager.txt").write_text("x")
    fmm = tmp_path / "modmanager" / "Games" / "RE4"
    (fmm / "Mods").mkdir(parents=True)
    (fmm / "Backup" / "BIO4" / "ImagePackHD").mkdir(parents=True)
    (fmm / "Backup" / "BIO4" / "ImagePackHD" / "01000000.pack.yz2").write_bytes(
        _build_pack(PACK_ID, [(FAKE_DDS, 1), (FAKE_TGA, 0)]))
    (fmm / "installed.ini").write_text(
        f"GameInstallPath={root}\n\n[v3]\nfile=BIO4\\ImagePackHD\\01000000.pack.yz2\n")
    fluffy.remember_mods_dir(str(fmm / "Mods"))
    return chararc.GameFiles(str(root / "BIO4")), added


def test_textures_an_installed_mod_added_ride_along_with_the_package(modded_pack):
    """Imported with "RE2 Ada mod v3" installed and edited, the export named
    its textures 35-39 in the .tpl but wrote none of them (unchanged since
    import): the package only worked on top of v3 (seen 07/12/2026)."""
    game, added = modded_pack
    exported = [("pl00_001.tpl", _tpl(0, 1, 3))]
    out, note = chararc.carry_installed_textures(exported, "Em/pl00.udas", game)
    files = dict(out)
    # numbered on with no gap: 2 rides along too, though no slot names it
    assert files["01000000_002.dds"] == added[0] and files["01000000_003.dds"] == added[1]
    assert "2-3" in note


def test_textures_the_export_already_writes_are_left_as_they_are(modded_pack):
    game, _added = modded_pack
    mine = b"DDS " + b"\x63" * 220
    exported = [("pl00_001.tpl", _tpl(0, 1, 2)), ("01000000_002.dds", mine)]
    out, note = chararc.carry_installed_textures(exported, "Em/pl00.udas", game)
    assert out == exported and note is None


def test_a_slot_past_every_copy_of_the_pack_stops_the_export(modded_pack):
    game, _added = modded_pack
    with pytest.raises(chararc.ArcError, match="texture 5"):
        chararc.carry_installed_textures([("pl00_001.tpl", _tpl(0, 5))], "Em/pl00.udas", game)


def test_parts_an_installed_mod_changed_are_listed(modded_pack, tmp_path):
    """Imported over an installed mod, a part left alone in Blender is still
    the mod's, not the game's: Export left it out as unedited, and the
    package gave Mercenaries Ada her gloves back (07/12/2026)."""
    from albam.engines.cie import fluffy
    game, _added = modded_pack
    root = tmp_path / "Resident Evil 4"
    fmm = tmp_path / "modmanager" / "Games" / "RE4"
    original = _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1)), ("BIN", b"MESH2..." * 10)])
    modded = _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1, 2)), ("BIN", b"HAND2..." * 10)])
    (fmm / "Backup" / "BIO4" / "Em").mkdir(parents=True)
    (fmm / "Backup" / "BIO4" / "Em" / "pl00.udas").write_bytes(original)
    (root / "BIO4" / "Em" / "pl00.udas").write_bytes(modded)
    (fmm / "installed.ini").write_text((fmm / "installed.ini").read_text() + "file=BIO4\\Em\\pl00.udas\n")
    fluffy.remember_mods_dir(str(fmm / "Mods"))
    game = chararc.GameFiles(str(root / "BIO4"))
    assert chararc.parts_from_installed_mod(game, "Em/pl00.udas") == {"pl00_001.tpl", "pl00_002.bin"}


def test_with_nothing_installed_no_part_is_the_mod_s(game):
    assert chararc.parts_from_installed_mod(game, "Em/pl00.udas") == set()


def test_a_weapon_s_own_pack_is_numbered_like_its_file():
    """Weapons draw from ImagePack(HD)/020000NN, NN being the file's digits:
    wep38.udas -> 02000038 (seen on all 47 wep files with a .tpl). Export
    read "p38" as the number and failed on every weapon."""
    assert chararc._model_pack_id("Em/wep38.udas") == 0x02000038
    assert chararc._model_pack_id("Em/wep01.udas") == 0x02000001
    assert chararc._model_pack_id("Em/pl0b.udas") == 0x0100000B
    assert chararc._model_pack_id("Em/pl15.udas") == 0x01000015
