"""Regression tests for the baked v67 limb solve."""
import math
from types import SimpleNamespace

import pytest
from mathutils import Quaternion, Vector

from albam.engines.mtfw.animation.animation_import import _is_body_pair
from albam.engines.mtfw.animation.ik_solver import (
    sample_rotation_frames, sample_translation_frames, two_bone_solve)


def test_two_bone_solve_preserves_links_and_reaches():
    start = Vector((0.0, 0.0, 0.0))
    target = Vector((0.5, 0.5, 0.0))
    knee, end, upper_q, lower_q, bend, miss = two_bone_solve(
        start, target, Quaternion(), Quaternion(),
        Vector((1.0, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)))
    assert (knee - start).length == pytest.approx(1.0, abs=1e-6)
    assert (end - knee).length == pytest.approx(1.0, abs=1e-6)
    assert (end - target).length == pytest.approx(0.0, abs=1e-6)
    assert miss == pytest.approx(0.0, abs=1e-6)
    assert bend.length == pytest.approx(1.0, abs=1e-6)
    assert knee.z == pytest.approx(0.0, abs=1e-6)
    assert all(math.isfinite(value) for value in (*upper_q, *lower_q))


def test_two_bone_solve_clamps_an_unreachable_target():
    knee, end, upper_q, lower_q, bend, miss = two_bone_solve(
        Vector(), Vector((10.0, 0.0, 0.0)), Quaternion(), Quaternion(),
        Vector((1.0, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)))
    assert (knee).length == pytest.approx(1.0, abs=1e-6)
    assert (end - knee).length == pytest.approx(1.0, abs=1e-6)
    assert end.length == pytest.approx(2.0, abs=1e-6)
    assert miss == pytest.approx(8.0, abs=1e-6)
    assert all(math.isfinite(value) for value in (*upper_q, *lower_q, *bend))


def test_two_bone_solve_uses_previous_bend_at_alignment():
    knee, _end, _upper_q, _lower_q, _bend, _miss = two_bone_solve(
        Vector(), Vector((0.0, 1.0, 0.0)), Quaternion(), Quaternion(),
        Vector((0.0, 1.0, 0.0)), Vector((0.0, 1.0, 0.0)),
        previous=Vector((0.0, 0.0, 1.0)))
    assert knee.z > 0.8


def test_sample_rotation_frames_slerps_sparse_keys():
    quarter = Quaternion((0.0, 0.0, 1.0), math.pi / 2.0)
    frames = [Quaternion(), None, None, quarter]
    sampled = sample_rotation_frames(frames, 4)
    assert len(sampled) == 4
    assert sampled[0].angle == pytest.approx(0.0, abs=1e-6)
    assert abs(sampled[3].dot(quarter)) == pytest.approx(1.0, abs=1e-6)
    assert sampled[1].angle == pytest.approx(math.pi / 6.0, abs=1e-6)
    assert sampled[2].angle == pytest.approx(math.pi / 3.0, abs=1e-6)
    assert sampled[1].axis.z == pytest.approx(1.0, abs=1e-6)
    assert sampled[2].axis.z == pytest.approx(1.0, abs=1e-6)
    for rotation in sampled:
        assert sum(component * component for component in rotation) == pytest.approx(1.0, abs=1e-6)


def test_sample_translation_frames_interpolates_sparse_keys():
    frames = [Vector((0.0, 0.0, 0.0)), None, None, Vector((3.0, 0.0, 0.0))]
    sampled = sample_translation_frames(frames, 4)
    assert tuple(sampled[0]) == pytest.approx((0.0, 0.0, 0.0))
    assert tuple(sampled[1]) == pytest.approx((1.0, 0.0, 0.0))
    assert tuple(sampled[2]) == pytest.approx((2.0, 0.0, 0.0))
    assert tuple(sampled[3]) == pytest.approx((3.0, 0.0, 0.0))


def _track(index, usage):
    return SimpleNamespace(idx_anim_map=index, usage=usage)


def _header(frames=100, loop=-1, attr=0):
    return SimpleNamespace(num_frames=frames, loop_frame=loop, attr=attr)


def _layer_pair():
    lower = [
        _track(16, 0), _track(18, 0), _track(19, 0), _track(19, 1),
        _track(20, 0), _track(22, 0), _track(23, 0), _track(23, 1),
    ]
    upper = [
        _track(1, 0), _track(2, 0), _track(3, 0), _track(4, 0),
        _track(5, 0), _track(6, 0), _track(7, 0), _track(8, 0),
        _track(8, 1), _track(11, 0), _track(12, 0), _track(13, 0),
        _track(13, 1),
    ]
    return lower, upper


def test_body_pair_detector_matches_complementary_layers():
    lower, upper = _layer_pair()
    assert _is_body_pair(lower, upper, _header(), _header())
    assert not _is_body_pair(lower, upper, _header(frames=100), _header(frames=99))
    assert not _is_body_pair(lower, upper, _header(attr=0), _header(attr=1))
    assert not _is_body_pair(lower + [_track(1, 0)], upper, _header(), _header())
