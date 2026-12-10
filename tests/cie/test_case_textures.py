"""The attache case (and the merchant's screens) draw each gun with a small,
square copy of its in-hand texture kept in pack 3b0000LL (one copy per
language, the Japanese one in an order of its own) - found by painting
every texture of those packs, 08/12/2026. Export Character ARC of a weapon
whose texture was repainted writes the reduced copy there too
(case_textures.py). Needs --game-dir."""
import os

import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import chararc

# seen in game: weapon -> (in-hand texture of its own pack, case texture of 3b000001)
CASE_SEEN = {"Em/wep02.udas": (5, 90), "Em/wep04.udas": (4, 94), "Em/wep01.udas": (4, 84),
             "Em/wep03.udas": (2, 93), "Em/wep05.udas": (2, 99), "Em/wep07.udas": (4, 105),
             "Em/wep11.udas": (6, 117), "Em/wep10.udas": (7, 114), "Em/wep14.udas": (11, 127)}
# found by pixels (research/tools/gen_case_textures.py), not yet seen in game: the
# Striker's and the Chicago's packs hold their case texture's source twice
CASE_FOUND = {"Em/wep08.udas": ([3, 2], 108), "Em/wep12.udas": ([3, 4], 120), "Em/wep09.udas": ([6], 111),
              "Em/wep15.udas": ([2], 130)}
# Ada's guns in the case of Separate Ways and Assignment Ada: pack 2e (every
# language's copy in the same order); colours seen in game 09/12/2026
ADA_CASE_FOUND = {"Em/wep38.udas": (4, 77), "Em/wep39.udas": (6, 92), "Em/wep40.udas": (6, 89),
                  "Em/wep48.udas": (4, 104), "Em/wep54.udas": (4, 81)}


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/wep02.udas") or not game.pack_files(0x3b000001):
        skip_missing("The weapons or the attache case pack are not in this install")
    return game


def _target(rel):
    return chararc.catalog_lookup(rel)[1]


def test_the_catalog_knows_the_case_texture_of_every_gun_seen_in_game():
    for rel, (source, case) in CASE_SEEN.items():
        entries = _target(rel)["case_textures"]
        assert [e["source"] for e in entries] == [source], rel
        assert entries[0]["case"]["3b000001"] == case, rel


def _repainted(game, rel, index, rgb):
    import numpy
    from albam.engines.cie.weapon_hands import _encode, _pack_texture, _pixels
    pack_id = chararc._model_pack_id(rel)
    original = _pack_texture(game, pack_id, index)
    px = _pixels(original)
    px[..., :3] = rgb
    ext = "dds" if original[:4] == b"DDS " else "tga"
    return (f"{pack_id:08x}_{index:03d}.{ext}", _encode(numpy.ascontiguousarray(px), original))


def test_a_repainted_gun_repaints_its_case_texture_in_every_language(game):
    from albam.engines.cie.case_textures import apply_case_textures
    from albam.engines.cie.weapon_hands import _pack_texture, _pixels
    rel = "Em/wep02.udas"
    target = _target(rel)
    exported, note = apply_case_textures([_repainted(game, rel, 5, (1, 0, 0))], rel, target, game)
    added = dict(exported[1:])
    case = target["case_textures"][0]["case"]
    assert len(added) == len(case) and note
    for pack, index in case.items():
        name = [n for n in added if n.startswith(f"{pack}_{index:03d}.")]
        assert name, pack
        px = _pixels(added[name[0]])
        original = _pixels(_pack_texture(game, int(pack, 16), index))
        assert px.shape == original.shape
        assert px[..., 0].mean() > 0.9 and px[..., 1].mean() < 0.1


def test_an_unchanged_gun_texture_leaves_the_case_alone(game):
    from albam.engines.cie.case_textures import apply_case_textures
    from albam.engines.cie.weapon_hands import _pack_texture
    rel = "Em/wep02.udas"
    original = _pack_texture(game, 0x02000002, 5)
    ext = "dds" if original[:4] == b"DDS " else "tga"
    exported = [(f"02000002_005.{ext}", original)]
    assert apply_case_textures(exported, rel, _target(rel), game) == (exported, None)


def test_a_model_without_case_textures_is_left_alone(game):
    from albam.engines.cie.case_textures import apply_case_textures
    exported = [("pl00_000.bin", b"x")]
    assert apply_case_textures(exported, "Em/pl00.udas", _target("Em/pl00.udas"), game) == (exported, None)


def test_the_case_copy_is_an_area_average_of_the_gun_texture():
    import numpy
    from albam.engines.cie.case_textures import _resized
    px = numpy.zeros((4, 8, 4), numpy.float32)
    px[:2, :4] = (1, 0, 0, 1)       # top-left quarter red
    px[2:, 4:] = (0, 0, 1, 1)       # bottom-right quarter blue
    px[:, 0, 1] = 1.0               # a green line on the first column
    out = _resized(px, 2, 2)
    assert out.shape == (2, 2, 4)
    assert numpy.allclose(out[0, 0], (1, 0.25, 0, 1))
    assert numpy.allclose(out[1, 1], (0, 0, 1, 1))
    assert numpy.allclose(out[0, 1], 0) and numpy.allclose(out[1, 0], (0, 0.25, 0, 0))
    assert _resized(px, 8, 16).shape == (8, 16, 4)      # enlarging: nearest texel


def test_the_catalog_knows_the_case_texture_found_for_the_other_guns():
    for rel, (sources, case) in CASE_FOUND.items():
        entries = _target(rel)["case_textures"]
        assert [e["source"] for e in entries] == sources, rel
        assert {e["case"]["3b000001"] for e in entries} == {case}, rel


def test_the_catalog_knows_the_case_texture_of_adas_guns():
    for rel, (source, case) in ADA_CASE_FOUND.items():
        entries = _target(rel)["case_textures"]
        assert [e["source"] for e in entries] == [source], rel
        assert set(entries[0]["case"]) == {f"2e00000{n}" for n in (0, 1, 2, 3, 4, 5, 6, 9)}, rel
        assert set(entries[0]["case"].values()) == {case}, rel


def test_a_repainted_ada_gun_repaints_her_case_texture(game):
    from albam.engines.cie.case_textures import apply_case_textures
    rel = "Em/wep48.udas"
    exported, note = apply_case_textures([_repainted(game, rel, 4, (1, 0, 0))], rel, _target(rel), game)
    added = {n.split(".")[0] for n, _d in exported[1:]}
    assert note and added == {f"2e00000{n}_104" for n in (0, 1, 2, 3, 4, 5, 6, 9)}


def test_a_texture_held_twice_and_repainted_twice_is_copied_once(game):
    from albam.engines.cie.case_textures import apply_case_textures
    rel = "Em/wep08.udas"
    target = _target(rel)
    painted = [_repainted(game, rel, 2, (1, 0, 0)), _repainted(game, rel, 3, (0, 1, 0))]
    exported, note = apply_case_textures(painted, rel, target, game)
    added = [n.lower() for n, _d in exported[2:]]
    assert note and len(added) == len(set(added)) == len(target["case_textures"][0]["case"])


def test_shrinking_by_whole_factors_averages_blocks_like_the_general_resample():
    """The fast path (blocks of whole pixels) gives what the general area
    average gives: 2048 -> 1024 and -> 256 took 1.8 s each the general way."""
    import numpy
    from albam.engines.cie import case_textures
    px = numpy.random.default_rng(3).random((64, 128, 4), numpy.float32) * 255
    for h, w in ((32, 64), (8, 16), (64, 32), (16, 128)):
        fast = case_textures._resized(px, h, w)
        general = case_textures._area_resized(px, h, w)
        assert fast.shape == (h, w, 4)
        assert numpy.allclose(fast, general, atol=1e-3)


def test_shrinking_to_any_size_halves_first_and_stays_close_to_the_area_average():
    """Blender's own numpy took 19 s per 2048 resample the general way
    (09/12/2026): any shrink first halves while it can stay above the target."""
    import numpy
    from albam.engines.cie import case_textures
    y, x = numpy.mgrid[0:256, 0:512].astype(numpy.float32)
    px = numpy.stack([x / 2, y, (x + y) / 3, numpy.full_like(x, 255)], axis=2)
    for h, w in ((75, 150), (100, 300), (256, 300)):
        out = case_textures._resized(px, h, w)
        assert out.shape == (h, w, 4)
        assert numpy.abs(out - case_textures._area_resized(px, h, w)).max() < 2.0
