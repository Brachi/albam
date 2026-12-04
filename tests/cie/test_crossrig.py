"""The bone map between a character's cutscene and gameplay skeletons
(albam/engines/cie/crossrig.py): Ashley's cutscene model is edited, and the
edit reaches her gameplay model with its weights renumbered, not
re-transferred. Synthetic bones first; the last tests read the install."""
import os

import pytest

from tests.skip_policy import skip_missing
from tests.cie.synthetic_bin import build_mesh_bin

from albam.engines.cie import chararc, crossrig

ROOT = 0xFF
ONE_BONE = [((0, 0, 0), (100, 0, 0), 1)]


def _bin(bones):
    return build_mesh_bin(bones, ONE_BONE, [0, 0, 0, 0])


def test_rest_positions_add_up_the_chain():
    b = _bin([(0, ROOT, 1.0, 2.0, 3.0), (1, 0, 10.0, 0.0, 0.0), (2, 1, 0.0, 5.0, 0.0)])
    assert crossrig.bone_rest_positions(b) == {0: (1.0, 2.0, 3.0), 1: (11.0, 2.0, 3.0), 2: (11.0, 7.0, 3.0)}


def test_weighted_bones_are_the_ones_carrying_weight():
    b = build_mesh_bin([(0, ROOT, 0, 0, 0), (4, 0, 1, 0, 0)], [((4, 0, 0), (100, 0, 0), 1)], [0, 0, 0, 0])
    assert crossrig.weighted_bones(b) == {4}


def test_same_id_same_place_maps_with_no_shift():
    cut = _bin([(0, ROOT, 0, 0, 0), (1, 0, 10, 0, 0)])
    gp = _bin([(0, ROOT, 0, 0, 0), (1, 0, 10.2, 0, 0)])
    m = crossrig.build_bone_map(cut, gp)
    assert m.mapping == {0: 0, 1: 1} and m.delta[1] == (0.0, 0.0, 0.0) and m.unmatched == []


def test_same_id_and_parent_elsewhere_maps_with_the_rest_pose_shift():
    """Ashley's fingers: same bones, a different rest pose."""
    cut = _bin([(0, ROOT, 0, 0, 0), (1, 0, 10, 0, 0)])
    gp = _bin([(0, ROOT, 0, 0, 0), (1, 0, 10, 20, 0)])
    m = crossrig.build_bone_map(cut, gp)
    assert m.mapping[1] == 1 and m.delta[1] == (0.0, 20.0, 0.0)


def test_another_id_in_the_same_place_maps_by_position():
    """Her cutscene face numbers its bones its own way."""
    cut = _bin([(0, ROOT, 0, 0, 0), (7, 0, 0, 50, 0)])
    gp = _bin([(0, ROOT, 0, 0, 0), (3, 0, 0, 51, 0)])
    m = crossrig.build_bone_map(cut, gp)
    assert m.mapping[7] == 3 and m.delta[7] == (0.0, 1.0, 0.0)


def test_a_bone_with_no_counterpart_falls_to_its_parent():
    cut = _bin([(0, ROOT, 0, 0, 0), (1, 0, 0, 50, 0), (9, 1, 0, 0, 80)])
    gp = _bin([(0, ROOT, 0, 0, 0), (1, 0, 0, 50, 0)])
    m = crossrig.build_bone_map(cut, gp)
    assert m.mapping[9] == 1 and m.delta[9] == (0.0, 0.0, 0.0) and m.unmatched == [9]


# ----------------------------------------------------------- real install
@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Evd/r117s00.evd"):
        skip_missing("Ashley's cutscene r117s00 is not in this install")
    return game


def _evd_part(game, rel, name):
    payload = game.payload(rel)
    _t, ents = chararc.evd_entries(payload)
    return next(payload[o:o + s] for _i, n, o, s, _z in ents if n == "event/model/ev0100/" + name)


def _udas_part(game, rel, index):
    return chararc.udas_entries(game.payload(rel))[index][1]


def test_ashley_s_cutscene_body_maps_one_to_one_with_finger_shifts(game):
    cut, gp = _evd_part(game, "Evd/r117s00.evd", "ev0100.bin"), _udas_part(game, "Em/pl01.udas", 0)
    m = crossrig.build_bone_map(cut, gp)
    assert m.mapping == {i: i for i in m.mapping} and m.unmatched == []
    assert {i for i, d in m.delta.items() if any(d)} == set(range(93, 120)) | {122, 125}


def test_ashley_s_cutscene_hair_is_her_pop_star_hair(game):
    cut, gp = _evd_part(game, "Evd/s117s00.evd", "ev0103.bin"), _udas_part(game, "Em/pl05.udas", 4)
    m = crossrig.build_bone_map(cut, gp)
    assert m.unmatched == [] and not any(any(d) for d in m.delta.values())


def test_ashley_s_cutscene_face_lands_on_bones_her_gameplay_face_uses(game):
    cut, gp = _evd_part(game, "Evd/r117s00.evd", "ev0101.bin"), _udas_part(game, "Em/pl01.udas", 2)
    m = crossrig.build_bone_map(cut, gp)
    gp_ids = set(crossrig.bone_rest_positions(gp))
    assert set(m.mapping.values()) <= gp_ids
