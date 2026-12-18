"""A limb chain's goal is a position in model space, not an offset from rest.

An .lmt does not store a finished pose for a limb. A track on the chain's root
carries a `joint_type`, the joint just past the root is keyed by nothing at all,
and the joint at the end of the chain carries a position channel which is the
goal that missing joint is solved from.

That goal is the end joint's own position in model space. Reading it instead as
an offset from where that joint rests is nearly harmless for a foot, which
rests close to the origin, and catastrophic for a hand, which rests at chest
height: the goal lands a metre above the character's head, no arm can reach it,
and the solver just points the limb at it.

A three-joint chain pins the space down exactly. Only the middle joint's
rotation can move the end joint, so the distance from the middle joint to the
goal must equal the last rest segment, with no freedom anywhere. A goal in the
wrong space misses by most of a limb.
"""
import json
import os
from types import SimpleNamespace

import bpy
import pytest

from albam.engines.mtfw.animation.animation_import import (
    _chain_target_space, _is_chain_goal_track, _table_chains, get_track_keys)
from tests.mtfw.conftest import _pose_restored, action_fcurves
from tests.mtfw.scripts.catalog_paths import resolve_hashes

# pl00action.lmt is the one sampled file that declares three-joint chains - it
# carries them in 5 of its 111 blocks, on the arms.
DATASET = [
    {"app_id": "re5", "mod_path_hash": "5d45d4682b062d49", "lmt_path_hash": "1cc34f3b754528ea"},
]


def pytest_generate_tests(metafunc):
    if ("local_app_id" in metafunc.fixturenames and
            "local_mod_path_hash" in metafunc.fixturenames and
            "local_lmt_path_hash" in metafunc.fixturenames):
        argnames = ("local_app_id", "local_mod_path_hash", "local_lmt_path_hash")
        argvalues = [(d["app_id"], d["mod_path_hash"], d["lmt_path_hash"]) for d in DATASET]
        ids = [f"{d['app_id']}-{d['lmt_path_hash']}" for d in DATASET]
        metafunc.parametrize(argnames, argvalues, ids=ids, scope="session")


def test_dataset_hashes_are_in_catalog():
    """No plaintext game asset path is ever committed. CI-safe."""
    for entry in DATASET:
        catalog_path = os.path.join(
            os.path.dirname(__file__), "datasets", f"{entry['app_id']}_catalog.json")
        with open(catalog_path) as f:
            catalog_hashes = {e["path_hash"] for e in json.load(f)}
        for key in ("mod_path_hash", "lmt_path_hash"):
            assert entry[key] in catalog_hashes, (
                f"{entry[key]!r} ({entry['app_id']}) is not in {catalog_path!r}")


def _track(idx, usage):
    return SimpleNamespace(idx_anim_map=idx, usage=usage)


def test_re6_arm_chains_accept_a_keyed_lowerarm():
    """The elbow is part of the RE6/REV2 arm chains, not a sign of FK."""
    tracks = [
        _track(6, 0), _track(7, 0), _track(8, 0), _track(8, 1),
        _track(11, 0), _track(12, 0), _track(13, 0), _track(13, 1),
    ]
    chains, names = _table_chains(tracks, "re6")
    assert chains == {8: 3, 13: 3}
    assert names == {8: "IK_Hand.R", 13: "IK_Hand.L"}
    assert _chain_target_space("re6", 8) == "neck"
    assert _chain_target_space("re6", 13) == "neck"


def test_rev2_shares_the_re6_arm_chains():
    tracks = [
        _track(6, 0), _track(7, 0), _track(8, 0), _track(8, 1),
        _track(11, 0), _track(12, 0), _track(13, 0), _track(13, 1),
    ]
    chains, names = _table_chains(tracks, "rev2")
    assert chains == {8: 3, 13: 3}
    assert names == {8: "IK_Hand.R", 13: "IK_Hand.L"}


def test_re6_arm_chain_needs_a_keyed_upperarm_root():
    """A wrist with both channels but no arm root is not an authored IK chain."""
    tracks = [
        _track(7, 0), _track(8, 0), _track(8, 1),
        _track(12, 0), _track(13, 0), _track(13, 1),
    ]
    chains, _names = _table_chains(tracks, "re6")
    assert chains == {}


def test_dmc4se_has_no_lmt_chain_table():
    """DMC4SE's runtime leg IK is not declared by LMT; import stays FK."""
    patterns = {
        "arm": [
            _track(6, 0), _track(7, 0), _track(8, 0), _track(8, 1),
            _track(11, 0), _track(12, 0), _track(13, 0), _track(13, 1),
        ],
        "old_foot_r": [_track(16, 0), _track(18, 0), _track(19, 0), _track(19, 1)],
        "old_foot_l": [_track(20, 0), _track(22, 0), _track(23, 0), _track(23, 1)],
        "executable_leg_r": [_track(14, 0), _track(16, 0), _track(16, 1)],
        "executable_leg_l": [_track(18, 0), _track(20, 0), _track(20, 1)],
    }
    for name, tracks in patterns.items():
        chains, names = _table_chains(tracks, "dmc4se")
        assert chains == {}, name
        assert names == {}, name


def test_a_keyed_knee_still_keeps_the_leg_fk():
    """Keyed knees mean the block authored the legs itself; no IK constraint."""
    tracks = [
        _track(16, 0), _track(17, 0), _track(19, 0), _track(19, 1),
        _track(20, 0), _track(21, 0), _track(23, 0), _track(23, 1),
    ]
    chains, _names = _table_chains(tracks, "re6")
    assert chains == {}
    assert _chain_target_space("re6", 19) == "model"
    assert _chain_target_space("re6", 23) == "model"


def test_goal_channels_stay_on_the_chain_when_usage_order_reverses():
    """RE6 hands key translation before rotation, so the second key is "<id>_1"."""
    keys = get_track_keys([(8, 1), (8, 0)])
    assert keys == ["8", "8_1"]
    # The pre-import armature has the hand mapped as "8", not the synthetic
    # control key "8_1"; the second channel still belongs to the goal.
    assert _is_chain_goal_track(8, {8: 3}, {"8": "hand"})


@pytest.fixture(scope="session")
def chain_rig(game_fs_root, local_app_id, local_mod_path_hash, local_lmt_path_hash):
    bpy.context.scene.albam.apps.app_selected = local_app_id
    resolved = resolve_hashes(game_fs_root, {local_mod_path_hash, local_lmt_path_hash})

    assert bpy.context.scene.albam.vfs.select_vfile(
        local_app_id, resolved[local_mod_path_hash].lstrip("/"))
    assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    latest = len(bpy.context.scene.albam.exportable.file_list) - 1
    armature = bpy.context.scene.albam.exportable.file_list[latest].bl_object
    assert armature and armature.type == "ARMATURE"
    bpy.context.scene.albam.import_options_lmt.armature = armature

    assert bpy.context.scene.albam.vfs.select_vfile(
        local_app_id, resolved[local_lmt_path_hash].lstrip("/"))
    assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    actions = [a for a in bpy.data.actions if a.name.startswith(f"{armature.name}.")]
    assert actions
    return armature, actions


def test_chain_goal_is_the_joints_own_position(chain_rig):
    from albam.engines.mtfw.bone import get_anim_retarget, get_chain_target

    armature, actions = chain_rig
    app_id = armature.albam_asset.app_id
    by_anim_id = {}
    for pose_bone in armature.pose.bones:
        anim_id = get_anim_retarget(pose_bone, app_id)
        if anim_id and "_" not in anim_id:
            by_anim_id[anim_id] = pose_bone.bone

    exact = []
    for control in armature.pose.bones:
        if not get_chain_target(control, app_id):
            continue
        target_id = int(get_anim_retarget(control, app_id).split("_")[0])
        middle, target = by_anim_id.get(str(target_id - 1)), by_anim_id.get(str(target_id))
        if middle is None or target is None:
            continue
        constraint = armature.pose.bones[target.name].constraints.get(f"chain.{target_id}")
        if constraint is None or constraint.chain_count != 2:
            continue  # only the exactly determined chains pin the space down
        exact.append((control.name, middle.name,
                      (target.head_local - middle.head_local).length))
    assert exact, "expected this file to declare a three-joint chain"

    checked = 0
    # frame_set leaves the rig on the last block's last frame, and every later
    # test in the session would measure that pose instead of the rest one.
    with _pose_restored(armature):
        for action in actions:
            keyed = {
                fcurve.data_path.split('"')[1]
                for fcurve in action_fcurves(action)
                if 'pose.bones["' in fcurve.data_path
            }
            if not any(name in keyed for name, _, _ in exact):
                continue  # this block declares no such chain
            armature.animation_data.action = action
            slots = getattr(action, "slots", None)
            if slots:
                armature.animation_data.action_slot = next(
                    (s for s in slots if s.target_id_type == "OBJECT"), slots[0])
            frames = sorted({
                int(round(kp.co[0]))
                for fcurve in action_fcurves(action)
                for kp in fcurve.keyframe_points
            })
            for frame in frames:
                bpy.context.scene.frame_set(frame)
                evaluated = armature.evaluated_get(bpy.context.evaluated_depsgraph_get())
                for control_name, middle_name, segment in exact:
                    if control_name not in keyed:
                        continue
                    goal = evaluated.pose.bones[control_name].matrix.to_translation()
                    middle = evaluated.pose.bones[middle_name].matrix.to_translation()
                    assert (goal - middle).length == pytest.approx(segment, abs=1e-3), (
                        f"{action.name} frame {frame}: {control_name} sits "
                        f"{(goal - middle).length:.4f} from {middle_name}, but the joint "
                        f"it drives is fixed at {segment:.4f} - the goal is in the wrong space"
                    )
                    checked += 1
    assert checked, "no posed goal was measured"


@pytest.fixture(scope="session")
def reimported_actions(chain_rig, game_fs_root, local_app_id, local_lmt_path_hash):
    """The actions a second import of the same .lmt onto the same rig produces.

    Shuffling animations means loading more than one .lmt onto a character, and
    the control bones and their constraints survive the first import. What must
    survive with them is the bookkeeping that lets a later block say its chain
    is inactive.
    """
    armature, first_actions = chain_rig
    resolved = resolve_hashes(game_fs_root, {local_lmt_path_hash})
    bpy.context.scene.albam.import_options_lmt.armature = armature

    before = set(bpy.data.actions)
    assert bpy.context.scene.albam.vfs.select_vfile(
        local_app_id, resolved[local_lmt_path_hash].lstrip("/"))
    assert bpy.ops.albam.import_vfile() == {"FINISHED"}
    return armature, [a for a in bpy.data.actions if a not in before]


def test_a_second_import_still_keys_its_chains(reimported_actions):
    """A constraint the rig already carries is still keyed off where unused.

    The constraint belongs to the rig for good, but the record of which
    constraint serves which chain is rebuilt per file. Lose it and the second
    file's actions key no influence at all, so every chain keeps solving
    towards a goal those blocks never move - the limb is dragged to the
    control bone's rest position for the whole animation.
    """
    armature, actions = reimported_actions
    assert actions, "expected the second import to create its own actions"

    influence_paths = {
        f'pose.bones["{bone.name}"].constraints["{constraint.name}"].influence'
        for bone in armature.pose.bones
        for constraint in bone.constraints
        if constraint.type == "IK"
    }
    assert influence_paths, "expected the rig to carry IK constraints"

    keyed = {
        fcurve.data_path
        for action in actions
        for fcurve in action_fcurves(action)
    }
    assert influence_paths & keyed, (
        "no action from the second import keys any chain's influence")
