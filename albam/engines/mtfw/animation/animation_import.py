"""Reading a .lmt into Blender.

One action per animation block, the bones a track needs but the .mod did not
provide, and the control rig for the limbs the game solves.
"""
import contextlib

import bpy
from mathutils import Matrix, Quaternion, Vector

from ....lib.blender import get_action_channels
from ....lib.kaitai_utils import parse
from ....registry import blender_registry
from ..bone import (
    get_anim_retarget, set_anim_retarget, set_chain_target,
    set_chain_target_space)
from ..structs.lmt import Lmt
from .ik_solver import (
    sample_rotation_frames, sample_translation_frames, two_bone_solve)
from .keyframes import (
    AXIS_FILE_TO_BLENDER, CONJUGATE_ROTATIONS_BY_VERSION, LMTKeyFrames,
    LMTKeyframeBounds, TRANSLATION_USAGES, USAGE, file_rotation_to_blender,
    quaternion_from_mt_float4)

# The axis swap lives in keyframes.py, next to its inverse, so the export can
# undo exactly what this module does.
_AXIS_FILE_TO_BLENDER = AXIS_FILE_TO_BLENDER
_CONJUGATE_ROTATIONS_BY_VERSION = CONJUGATE_ROTATIONS_BY_VERSION
_file_rotation_to_blender = file_rotation_to_blender

HACKY_BONE_INDEX_IK_FOOT_RIGHT = 19
HACKY_BONE_INDEX_IK_FOOT_LEFT = 23

# The IK chains each game hardcodes, as (root, mid, effector, control name).
#
# Version 67 .lmt files carry no IK at all: joint_type is 0 on every track, and
# the game applies its own solver at runtime from a uCnsIK/cCnsIK object that
# each class sets up in its own setup(). For Devil May Cry 4 Special Edition
# those are static tables in the executable, and all five player classes pass
# the same six anim ids - [14,15,16,18,19,20] - three per leg to
# cLegIkCtrl::init, which forwards them to cCnsIK::setBone0No/setBone1No/
# setEffNo. uModel->bone_map then resolves each id to a joint. See
# re5-dmc4/LMT67_IK.md §11 for the five setup() call sites and their tables.
#
# The numbers are anim ids, not bone indices, which is why they are the same
# here as the ids the tracks use. Entries are
# (root, middle joint, last joint, goal, chain length, control bone name).
#
# Legs use four ids, hip -> knee -> ankle -> foot, where the foot carries the
# goal's position and rotation. Shipped DMC4SE files show it: 138 of the 142
# blocks in pl2000AcA.lmt put position channels on 19 and 23 and key 17 and 21
# not at all (re5-dmc4/ALBAM_IK_V67_ALGO.md, which also measured it on REV2).
# DMC4SE also has a three-id leg shape from the executable's tables
# (re5-dmc4/LMT67_IK.md §11): [14,15,16,18,19,20].
#
# The arms of RE6/REV2 use 6 -> 7 -> 8 and 11 -> 12 -> 13. Their elbow (7/12)
# is usually keyed, so unlike a leg chain the middle joint's track is not a
# sign that the limb is ordinary FK. Their goal, ids 8/13, is stored relative
# to the neck (anim id 3), not in model space - see CHAIN_TARGET_SPACE below.
IK_CHAIN_TABLE = {
    "dmc4se": (
        (16, 17, 18, 19, 3, "IK_Foot.R"),
        (20, 21, 22, 23, 3, "IK_Foot.L"),
        (14, 15, 16, 16, 3, "IK_Leg.R"),
        (18, 19, 20, 20, 3, "IK_Leg.L"),
    ),
    "rev2": (
        (16, 17, 18, 19, 4, "IK_Foot.R"),
        (20, 21, 22, 23, 4, "IK_Foot.L"),
        (6, 7, 8, 8, 3, "IK_Hand.R"),
        (11, 12, 13, 13, 3, "IK_Hand.L"),
    ),
    "re6": (
        (16, 17, 18, 19, 4, "IK_Foot.R"),
        (20, 21, 22, 23, 4, "IK_Foot.L"),
        (6, 7, 8, 8, 3, "IK_Hand.R"),
        (11, 12, 13, 13, 3, "IK_Hand.L"),
    ),
}

# Where a chain's goal lives. Feet (19/23) are absolute model-space points;
# the RE6/REV2 hand targets (8/13) are neck-relative and are composed with the
# neck by the engine. The control bone for a neck-space goal is parented to
# the neck instead of sitting in model space.
CHAIN_TARGET_SPACE = {
    "re6": {8: "neck", 13: "neck"},
    "rev2": {8: "neck", 13: "neck"},
}


def _chain_target_space(app_id, goal):
    return CHAIN_TARGET_SPACE.get(app_id, {}).get(goal, "model")


# A limb is not stored as a finished pose. A track whose joint_type is one of
# these marks the root of a chain: the joint at root+1 is keyed by no track at
# all, and the joint this many places past the root carries a position channel
# which is the goal the chain is solved towards. The value says how long the
# chain is, not which limb it is - 42 is a biped's leg and 49 its arm, but a
# quadruped marks fore limbs 43 and hind limbs 42 - so neither the joint_type
# nor the bone id names a body part. Verified over every re5 character: 35422
# chains, none of them keying the joint at root+1.
CHAIN_TARGET_OFFSET = {37: 2, 38: 2, 42: 3, 43: 3, 44: 3, 48: 2, 49: 2}
ROOT_MOTION_BONE_ID = 255

# Apps whose position tracks on child joints are absolute model-space points -
# the limbs' IK goals - and not offsets in the parent's space. Measured on rev2:
# pl2200AcA.lmt's tracks on anim ids 19 and 23 hold the ankle's world position
# (plain2200's right ankle rests at x 0.08 and its track says 0.08, 0.45, 0.00
# with the foot a step forward). Applied as a parent-space offset they tear the
# limb apart - the shin stretches into a spike - so without a solver they are
# left alone: the leg keeps its keyed FK pose, and the track's own bytes stay in
# the block's track list, which is what the export writes back.
ABSOLUTE_POSITION_APPS = {"rev2"}
# These games' feet and wrists are solved by the engine from authored
# controllers. Their actions hold the final local pose; no IK target or
# constraint is created on the rig for them.
FINAL_POSE_APPS = {"re6", "rev2"}
# Runtime state that is not part of the editable pose. The game reads it
# unchanged; the importer keeps it in the block metadata but does not put it
# in the action. 255 is the root-motion carrier and is still needed while
# solving, so it stays in the action and is only kept as source on export.
ENGINE_STATE_ACTION_IDS = {"re6": frozenset(range(250, 255))}
ENGINE_STATE_IDS = {"re6": frozenset(range(250, 256))}
ROOT_MOTION_BONE_NAME = 'root_motion'
ROOT_BONE_NAME = '0'
LMT_ASSET_TYPE = "ANIMATION"


def _block_props(anim_object, app_id):
    return anim_object.albam_custom_properties.get_custom_properties_for_appid(
        app_id, asset_type=LMT_ASSET_TYPE)


def _block_secondary_props(anim_object, app_id):
    return anim_object.albam_custom_properties.get_custom_properties_secondary_for_appid(
        app_id, asset_type=LMT_ASSET_TYPE)


def set_block_index(anim_object, app_id, block_index):
    _block_props(anim_object, app_id).block_index = block_index


def get_block_index(anim_object, app_id):
    """Which slot of the file this block is, 0 for one that never recorded it.

    An empty albam did not import has nothing to say about its slot. They all
    answer 0, so a stable sort leaves them in the order it found them.
    """
    block_index = _block_props(anim_object, app_id).block_index
    return block_index if block_index >= 0 else 0


@blender_registry.register_import_function(app_id="re5", extension='lmt', albam_asset_type="ANIMATION")
@blender_registry.register_import_function(app_id="dmc4se", extension='lmt', albam_asset_type="ANIMATION")
@blender_registry.register_import_function(app_id="rev1", extension='lmt', albam_asset_type="ANIMATION")
@blender_registry.register_import_function(app_id="rev2", extension='lmt', albam_asset_type="ANIMATION")
@blender_registry.register_import_function(app_id="re6", extension='lmt', albam_asset_type="ANIMATION")
def load_lmt(vfile, context):
    app_id = vfile.app_id
    lmt_bytes = vfile.get_bytes()
    lmt = parse(Lmt, lmt_bytes, app_id)
    lmt_ver = lmt.version
    armature = context.scene.albam.import_options_lmt.armature
    mapping = _create_bone_mapping(armature, app_id)
    final_pose = app_id in FINAL_POSE_APPS
    rig_state = _capture_rig_state(armature, context.scene) if final_pose else None
    if final_pose:
        _mute_chain_ik(armature)
        _reset_pose_for_sampling(armature)
    block_actions = {}
    block_channels = {}
    block_objects = {}

    # DEBUG_BLOCK = 2
    DEBUG_BLOCK = None
    bl_object_name = vfile.display_name
    bl_object = bpy.data.objects.new(bl_object_name, None)
    # Recorded so export reads the armature this .lmt was actually imported
    # onto, rather than whichever one the import panel happens to point at
    # by the time export runs (#254).
    bl_object.albam_lmt_armature = armature
    bl_object.albam_lmt_armature_name = armature.name if armature else ""
    # A chain is declared per block, but the constraint that serves it lives on
    # the rig for good. Remember both so every action can say whether its chains
    # are active - see _key_chain_influence.
    chain_constraints = {}
    block_chains = []

    for block_index, block in enumerate(lmt.block_offsets):
        anim_object_name = f"{vfile.display_name}.{str(block_index).zfill(4)}"
        anim_object = bpy.data.objects.new(anim_object_name, None)
        anim_object.parent = bl_object
        # Which .lmt this block actually belongs to (#295) - independent of
        # where the Outliner lets it end up parented. See _lmt_blocks.
        anim_object.albam_lmt_block_owner = bl_object
        # Which slot of the file this block is, which is what identifies it.
        # The tree order it would otherwise be read back in is name order, and
        # names stop agreeing with block order - see _lmt_blocks.
        set_block_index(anim_object, app_id, block_index)
        if block.offset == 0:
            continue
        if DEBUG_BLOCK is not None and DEBUG_BLOCK != block_index:
            continue
        armature.animation_data_create()
        name = f"{armature.name}.{vfile.display_name}.{str(block_index).zfill(4)}"
        action = bpy.data.actions.new(name)
        action.use_fake_user = True
        channels = get_action_channels(action, armature.name)

        tracks = _block_secondary_props(anim_object, app_id)["tracks"]
        if final_pose:
            chains, chain_names = _table_chains(block.block_header.tracks, app_id)
            active_entries = _final_pose_chain_entries(
                armature, app_id, chains, mapping)
            valid_goals = {entry[3] for entry in active_entries}
            needed_bends = {
                entry[2] for entry in active_entries
                if _chain_target_space(app_id, entry[3]) != "neck"}
        else:
            chains, chain_names = _block_chains(
                block.block_header.tracks, lmt_ver, app_id,
                build_ik=bool(context.scene.albam.import_options_lmt.build_ik))
            active_entries = []
            valid_goals = set()
            needed_bends = set()
        target_samples = {}
        raw_bends = {}
        track_keys = get_track_keys((t.idx_anim_map, t.usage) for t in block.block_header.tracks)
        written_channels = set()
        for track_index, (track, key) in enumerate(zip(block.block_header.tracks, track_keys)):
            # Custom attributes for a track
            item = tracks.tracks.add()
            item.copy_custom_properties_from(track)
            # The custom property keeps its saved name; the struct field is idx_anim_map
            item.bone_index = track.idx_anim_map
            item.raw_data = track.data
            if (final_pose and track.idx_anim_map in
                    ENGINE_STATE_ACTION_IDS.get(app_id, ())):
                # Engine state is not part of the editable pose. Keep its
                # source payload (and bounds, if it has any) for the export,
                # but do not put it in the action.
                if getattr(track, "bounds", None):
                    b_item = item.track_bounds.add()
                    b_item.copy_custom_properties_from(track.bounds)
                continue
            bounds = None
            keyframes = LMTKeyFrames()
            # The decoder picks the key type by version - version 67's 8 bit
            # type is 255 wide, version 51's is not - so a decoder left at 0
            # dequantizes every bounded track against the wrong range. With
            # the bounds applied to the raw key instead of its fraction, a
            # player animation's scale of 1.0 came out as 33.
            keyframes.version = lmt_ver
            if lmt_ver > 51:  # parked with version 67 import; see load_lmt
                bounds_body = track.bounds
                if bounds_body:
                    b_item = item.track_bounds.add()
                    b_item.copy_custom_properties_from(track.bounds)
                    bounds = LMTKeyframeBounds(track.bounds)
                    keyframes.bounds = bounds

            bone_index = mapping.get(key)

            # Set motion root bone
            if bone_index is None and track.idx_anim_map == ROOT_MOTION_BONE_ID:
                bone_index = _get_or_create_root_motion_bone(armature, mapping, app_id)

            # Restore IK. Driven by the chain the block declares, not by a
            # fixed pair of bone ids: an arm, and every limb of a quadruped,
            # needs exactly the same treatment as a biped's feet.
            chain_target_space = _chain_target_space(app_id, track.idx_anim_map)
            if final_pose:
                is_chain_goal = (track.idx_anim_map in valid_goals and
                                 track.usage in (0, 1))
            else:
                is_chain_goal = _is_chain_goal_track(
                    track.idx_anim_map, chains, mapping)
            if is_chain_goal and chain_target_space == "neck" and mapping.get("3") is None:
                # A neck-relative goal has nowhere to live without the neck
                # joint. Leave the track as an ordinary bone channel rather
                # than creating a control the armature cannot transform.
                is_chain_goal = False
                chain_target_space = "model"
            if is_chain_goal:
                if final_pose:
                    # The target channels are sampled by the pose solver, not
                    # stored on an IK control. The goal itself is the mapped
                    # bone; it is also where the final pose's goal curves go.
                    bone_index = mapping.get(str(track.idx_anim_map))
                else:
                    bone_index = _get_or_create_ik_bone(
                        armature, track.idx_anim_map, bone_index, mapping,
                        chains[track.idx_anim_map], chain_constraints, app_id,
                        alias=chain_names.get(track.idx_anim_map))

            # LMT references service(?) bones absent in the imported armature
            if bone_index is None:
                bone_index = _create_missing_bones(armature,
                                                   track.idx_anim_map,
                                                   key,
                                                   mapping,
                                                   app_id)
            track_type = USAGE[track.usage]
            keyframes.track_type = USAGE[track.usage]
            if (app_id in ABSOLUTE_POSITION_APPS and track_type == "location"
                    and track.usage == 1
                    and not is_chain_goal
                    and armature.data.bones[bone_index].parent is not None):
                # an IK goal in model space, see ABSOLUTE_POSITION_APPS
                continue
            if track.len_data > 0:
                keyframes.decode_framedata(lmt_ver, track.buffer_type, track.data)
            else:
                frame = None
                rd = track.reference_data
                if track_type == "location":
                    frame = Vector((rd[0] / 100, rd[1] / 100, rd[2] / 100))
                elif track_type == "rotation_quaternion":
                    # MOTION_PARAM.value is MtFloat4 {x, y, z, w} - read in that
                    # order, not shuffled. On DMC4SE's pl000_01.lmt the constant
                    # rotation of the one joint that has a bind rotation (anim
                    # id 152, 175.5 degrees) sits 18 degrees from that bind read
                    # this way, and 129 degrees away read any other.
                    frame = quaternion_from_mt_float4(rd)
                elif track_type == "scale":
                    frame = Vector((rd[0], rd[1], rd[2]))
                keyframes.decoded_frames.append(frame)
            if not keyframes.decoded_frames:
                continue
            if final_pose and track.usage == 0 and track.idx_anim_map in needed_bends:
                raw_bends.setdefault(track.idx_anim_map, list(keyframes.decoded_frames))

            parent_space_track = (
                track.usage == 4 or
                (track.usage == 1 and
                 armature.data.bones[bone_index].parent))
            if not is_chain_goal and parent_space_track:
                keyframes.decoded_frames = _parent_space_to_local_translation(
                    keyframes.decoded_frames, armature, bone_index)

            # temporary hack for the root bone
            is_root_translation = track.usage == 1 and track.idx_anim_map == 0
            if is_root_translation and armature.data.bones[bone_index].parent is None:
                keyframes.decoded_frames = _parent_space_to_local_translation(
                    keyframes.decoded_frames, armature, bone_index)

            if is_chain_goal and track.usage in TRANSLATION_USAGES:
                if chain_target_space == "neck":
                    # A hand goal is stored in the neck's local space (anim id
                    # 3). Its control bone is a child of the neck with an
                    # identity local rest, so the file value only needs the
                    # Y-up -> Z-up axis swap; the neck's own transform composes
                    # the goal in the pose.
                    keyframes.decoded_frames = [
                        None if f is None else Vector((f.x, -f.z, f.y))
                        for f in keyframes.decoded_frames
                    ]
                else:
                    # A goal is a point in model space, and the control bone
                    # sits at the joint: the value has to become an offset from
                    # its rest head, in the bone's own axes. Just subtracting
                    # the rest (as a Y-up vector, ignoring the bone's
                    # orientation) left the goals up to 0.5 m off in y and z -
                    # the file says (0.08, 0.45, 0.00) for pl2200's right foot,
                    # the goal came out (0.08, -0.08, 0.37).
                    goal_bone = armature.data.bones[bone_index]
                    goal_rest_rotation = goal_bone.matrix_local.to_quaternion()
                    goal_rest_head = goal_bone.matrix_local.to_translation()
                    keyframes.decoded_frames = [
                        None if f is None else goal_rest_rotation.inverted() @ (
                            Vector((f.x, -f.z, f.y)) - goal_rest_head)
                        for f in keyframes.decoded_frames
                    ]

            # The lmt stores each joint's *absolute* local rotation: for a joint
            # whose bind rotation is 175 degrees the keys come out at 175 degrees
            # too. A pose bone's quaternion is relative to its rest, and that rest
            # now carries the joint's own frame, so the stored rotation has to lose
            # that frame first - otherwise a bone with a non-identity bind rotation
            # would turn by it twice. Identity-rest bones (74 of pl000's 75) are
            # unaffected either way.
            if track_type == "rotation_quaternion":
                if is_chain_goal and chain_target_space == "neck":
                    # The goal rotation is already neck-local, and the control
                    # bone is parented to the neck, so its pose basis is the
                    # file rotation in Blender axes - no rest-frame subtraction.
                    keyframes.decoded_frames = [
                        None if f is None else _file_rotation_to_blender(f, lmt_ver)
                        for f in keyframes.decoded_frames
                    ]
                elif armature.data.bones[bone_index].name == ROOT_MOTION_BONE_NAME:
                    # root_motion is not a joint: it is the importer's own
                    # carrier, and the bone 0 CHILD_OF reads it as a delta
                    # through its inverse matrix (root_motion's rest, inverted).
                    # Its world therefore has to be the file's rotation applied
                    # on top of its rest - R * rest - so that minus the rest is
                    # exactly R. Without the second rest the delta came out as
                    # R * rest^-1: a constant identity rotation on the root
                    # motion turned into a 90 degree tilt and laid a whole
                    # Revelations character on its back while its root motion
                    # still travelled correctly.
                    rest_rotation = armature.data.bones[bone_index].matrix_local.to_quaternion()
                    keyframes.decoded_frames = [
                        None if f is None else rest_rotation.inverted() @ _file_rotation_to_blender(
                            f, lmt_ver) @ rest_rotation
                        for f in keyframes.decoded_frames
                    ]
                else:
                    rest_rotation = armature.data.bones[bone_index].matrix_local.to_quaternion()
                    keyframes.decoded_frames = [
                        None if f is None else rest_rotation.inverted() @ _file_rotation_to_blender(
                            f, lmt_ver)
                        for f in keyframes.decoded_frames
                    ]

            if final_pose and is_chain_goal:
                target_samples.setdefault(track.idx_anim_map, {}).setdefault(
                    track_type, list(keyframes.decoded_frames))
                continue

            # One fcurve per joint and channel: a block can name the same joint
            # and usage twice, and Blender refuses the second curve with the same
            # data path. RE5's pl02action.lmt block 114 does exactly that for both
            # root joints (two usage 3 rotations, two translations on 254), which
            # used to abort that whole block's import. The first track wins; the
            # duplicate's own bytes were recorded above, so the export still puts
            # both back.
            channel_key = (bone_index, track_type)
            if channel_key in written_channels:
                continue
            err = _create_blender_action(
                action, keyframes, bone_index, track_type, block_index, track_index, channels)
            if err:
                continue
            written_channels.add(channel_key)
        if not final_pose:
            block_chains.append((channels, set(chains)))

        # building custom attributes of lmt metadata
        custom_properties = _block_props(anim_object, app_id)
        custom_properties.copy_custom_properties_from(block.block_header)
        custom_properties.action = action
        if app_id == "re5":
            tracks.source_action = action
        # Keyframes start at 1 and a constant track holds a single one, so the
        # keyed range alone would read 1 however long the block runs. The
        # manual range keeps the block's length where Blender shows it.
        action.use_frame_range = True
        action.frame_start = 1
        action.frame_end = max(1, block.block_header.num_frames)
        if lmt_ver < 67:
            col_events = _block_secondary_props(anim_object, app_id)["col_events"]
            col_events.copy_custom_properties_from(block.block_header.collision_events)
            for attr_index, attribute in enumerate(block.block_header.collision_events.attributes):
                item = col_events.attributes.add()
                item.copy_custom_properties_from(attribute)

            motion_se = _block_secondary_props(anim_object, app_id)["motion_se"]
            motion_se.copy_custom_properties_from(block.block_header.motion_sound_effects)
            for attr_index, attribute in enumerate(block.block_header.motion_sound_effects.attributes):
                item = motion_se.attributes.add()
                item.copy_custom_properties_from(attribute)
        else:
            seq_infos = _block_secondary_props(anim_object, app_id)["sequence_infos"]
            # seq_info.copy_custom_properties_from(block.block_header.sequence_infos)
            for s_index, s_info in enumerate(block.block_header.sequence_infos):
                item = seq_infos.sequence_info.add()
                item.copy_custom_properties_from(s_info)
                for attr_index, s_attr in enumerate(s_info.attributes):
                    a_item = item.attributes.add()
                    a_item.copy_custom_properties_from(s_attr)

            keyframe_infos = _block_secondary_props(anim_object, app_id)["keyframe_infos"]
            if len(block.block_header.key_infos) > 0:
                for k_index, k_info in enumerate(block.block_header.key_infos):
                    item = keyframe_infos.keyframe_info.add()
                    item.copy_custom_properties_from(k_info)
                    for kb_index, k_block in enumerate(k_info.keyframe_blocks):
                        k_item = item.keyframe_blocks.add()
                        k_item.copy_custom_properties_from(k_block)

        if final_pose:
            block_actions[block_index] = action
            block_channels[block_index] = channels
            block_objects[block_index] = anim_object
            custom_properties.generate_new = True
            specs = _final_pose_chain_specs(
                armature, app_id, active_entries, mapping, target_samples,
                raw_bends, max(1, block.block_header.num_frames))
            if specs:
                _solve_final_pose_chains(
                    armature, context.scene, action, channels, specs,
                    max(1, block.block_header.num_frames))

    if final_pose:
        obsolete_actions = _merge_final_pose_pairs(
            lmt, vfile, app_id, armature, block_actions, block_channels,
            block_objects)
        _restore_rig_state(armature, context.scene, rig_state)
        for action in obsolete_actions:
            bpy.data.actions.remove(action)
        _set_chain_influences_zero(armature)
    else:
        _key_chain_influence(block_chains, chain_constraints)
    return bl_object


def _create_blender_action(action, keyframes, bone_index, track_type, block_index, track_index, channels):
    data_path = f"pose.bones[\"{bone_index}\"].{track_type}"
    num_curv = 4 if track_type == "rotation_quaternion" else 3

    group_name = str(bone_index)
    group = channels.groups.get(group_name) or channels.groups.new(group_name)
    try:
        curves = [channels.fcurves.new(data_path=data_path, index=i) for i in range(num_curv)]
        for c in curves:
            c.group = group
    except RuntimeError as err:
        print('unknown error:', err, "Block index: {0}, Track index:{1}".format(
            block_index, track_index))
        return True
    for frame_index, frame_data in enumerate(keyframes.decoded_frames):
        if frame_data is None:
            continue
        for curve_idx, curve in enumerate(curves):
            curve.keyframe_points.add(1)
            curve.keyframe_points[-1].co = (frame_index + 1, frame_data[curve_idx])  # frame , value
            curve.keyframe_points[-1].interpolation = 'LINEAR'
    return False


def _key_chain_influence(block_chains, chain_constraints):
    """Switch each chain's constraint off in the blocks that do not declare it.

    The constraint is part of the rig and the chain is part of a block, so a
    constraint left at full influence keeps solving towards a control bone the
    current block never keys - it sits at its rest position and drags the limb
    to it. Keying influence per action makes the rig follow the data.
    """
    for channels, declared in block_chains:
        for target_bone_index, (owner, constraint_name) in chain_constraints.items():
            data_path = f'pose.bones["{owner}"].constraints["{constraint_name}"].influence'
            try:
                curve = channels.fcurves.new(data_path=data_path)
            except RuntimeError:
                continue
            curve.keyframe_points.add(1)
            curve.keyframe_points[-1].co = (1, 1.0 if target_bone_index in declared else 0.0)
            curve.keyframe_points[-1].interpolation = 'CONSTANT'


def _chain_table_entry(app_id, goal):
    for entry in IK_CHAIN_TABLE.get(app_id, ()):
        if entry[3] == goal:
            return entry
    return None


def _final_pose_chain_entries(armature, app_id, chains, mapping):
    """Table chains whose joints and hierarchy actually exist on this rig."""
    bones = armature.data.bones
    entries = []
    for goal in chains:
        entry = _chain_table_entry(app_id, goal)
        if entry is None:
            continue
        root, mid, end, goal_id, _length, _name = entry
        root_name = mapping.get(str(root))
        mid_name = mapping.get(str(mid))
        end_name = mapping.get(str(end))
        goal_name = mapping.get(str(goal_id))
        if any(name is None or bones.get(name) is None
               for name in (root_name, mid_name, end_name)):
            continue
        if bones[mid_name].parent != bones[root_name]:
            continue
        if bones[end_name].parent != bones[mid_name]:
            continue
        if _chain_target_space(app_id, goal) == "neck":
            neck_name = mapping.get("3")
            neck_bone = bones.get(neck_name) if neck_name else None
            if neck_bone is None or neck_bone.parent is None:
                continue
            if neck_bone.parent not in bones[root_name].parent_recursive:
                continue
        else:
            if goal_name is None or bones.get(goal_name) is None:
                continue
            if bones[goal_name].parent != bones[end_name]:
                continue
        entries.append(entry)
    return entries


def _final_pose_chain_specs(armature, app_id, active_entries, mapping,
                            target_samples, raw_bends, frame_count):
    """Sample the source target tracks for the chains that will be solved."""
    specs = []
    for root, mid, end, goal, _length, _name in active_entries:
        kind = "arm" if _chain_target_space(app_id, goal) == "neck" else "leg"
        targets = target_samples.get(goal, {})
        pos_frames = targets.get("location")
        rot_frames = targets.get("rotation_quaternion")
        if (not pos_frames or not rot_frames or
                not any(value is not None for value in pos_frames) or
                not any(value is not None for value in rot_frames)):
            raise ValueError(
                f"Chain goal {goal} has no decoded target position/rotation")
        target_pos = sample_translation_frames(pos_frames, frame_count)
        target_rot = sample_rotation_frames(rot_frames, frame_count)
        bend_samples = None
        if kind == "leg":
            bend_frames = raw_bends.get(end)
            if bend_frames is None:
                bend_samples = [Quaternion() for _ in range(frame_count)]
            else:
                bend_samples = sample_rotation_frames(bend_frames, frame_count)
        specs.append({
            "kind": kind,
            "root": mapping.get(str(root)),
            "mid": mapping.get(str(mid)),
            "end": mapping.get(str(end)),
            "goal": mapping.get(str(goal)),
            "neck": mapping.get("3") if kind == "arm" else None,
            "target_pos": target_pos,
            "target_rot": target_rot,
            "bend": bend_samples,
        })
    return specs


def _assign_action(armature, action):
    animation_data = armature.animation_data_create()
    animation_data.action = action
    slots = getattr(action, "slots", None)
    if slots:
        slot = next((item for item in slots
                     if item.target_id_type == "OBJECT"), None)
        if slot is None and len(slots):
            slot = slots[0]
        if slot is not None:
            animation_data.action_slot = slot


def _mute_chain_ik(armature):
    for pose_bone in armature.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.type == "IK" and constraint.name.startswith("chain."):
                constraint.mute = True


def _reset_pose_for_sampling(armature):
    for pose_bone in armature.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
        pose_bone.location = (0.0, 0.0, 0.0)
        pose_bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pose_bone.scale = (1.0, 1.0, 1.0)


def _relative_rest(bone):
    if bone.parent is not None:
        return bone.parent.matrix_local.inverted_safe() @ bone.matrix_local
    return bone.matrix_local


def _group(channels, groups_cache, bone_name):
    group = groups_cache.get(bone_name)
    if group is None:
        group = channels.groups.get(bone_name) or channels.groups.new(bone_name)
        groups_cache[bone_name] = group
    return group


def _write_dense_curve(channels, groups_cache, bone_name, kind, samples):
    if not samples:
        return
    group = _group(channels, groups_cache, bone_name)
    for index in range(len(samples[0])):
        curve = channels.fcurves.new(
            data_path=f'pose.bones["{bone_name}"].{kind}', index=index)
        curve.group = group
        curve.extrapolation = "CONSTANT"
        curve.keyframe_points.add(len(samples))
        coords = []
        for frame, sample in enumerate(samples, 1):
            coords.extend((frame, sample[index]))
        curve.keyframe_points.foreach_set("co", coords)
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
        curve.update()


def _remove_bone_curves(channels, bone_names):
    prefixes = tuple(f'pose.bones["{name}"].' for name in bone_names)
    for curve in list(channels.fcurves):
        if curve.data_path.startswith(prefixes):
            channels.fcurves.remove(curve)


def _solve_final_pose_chains(armature, scene, action, channels, specs,
                             frame_count):
    """Bake the source controllers into final local limb transforms."""
    if not specs or frame_count < 1:
        return
    _assign_action(armature, action)
    _reset_pose_for_sampling(armature)
    _mute_chain_ik(armature)

    bones = armature.data.bones
    states = []
    solved = {}
    for spec in specs:
        rest_goal = None
        if spec["kind"] == "leg":
            rest_goal = _relative_rest(bones[spec["goal"]])
        states.append({
            "spec": spec,
            "rest_root": _relative_rest(bones[spec["root"]]),
            "rest_mid": _relative_rest(bones[spec["mid"]]),
            "rest_end": _relative_rest(bones[spec["end"]]),
            "rest_goal": rest_goal,
            "previous_bend": None,
        })
        names = [spec["root"], spec["mid"], spec["end"]]
        if spec["kind"] == "leg":
            names.append(spec["goal"])
        for name in names:
            if name in solved:
                continue
            solved[name] = {
                "location": [],
                "rotation_quaternion": [],
                "scale": [],
            }
    if not solved:
        return

    previous_quaternions = {name: None for name in solved}
    root_motion_pose = armature.pose.bones.get(ROOT_MOTION_BONE_NAME)
    root_motion_rest_inv = None
    if root_motion_pose is not None:
        root_motion_rest_inv = bones[ROOT_MOTION_BONE_NAME].matrix_local.inverted_safe()

    for frame_index in range(frame_count):
        scene.frame_set(frame_index + 1)
        if root_motion_pose is not None:
            root_motion_delta = root_motion_pose.matrix @ root_motion_rest_inv
        else:
            root_motion_delta = Matrix.Identity(4)
        for state in states:
            spec = state["spec"]
            root_pose = armature.pose.bones[spec["root"]]
            mid_pose = armature.pose.bones[spec["mid"]]
            root_world = root_pose.matrix.copy()
            parent_world = (root_pose.parent.matrix.copy()
                            if root_pose.parent is not None else Matrix.Identity(4))
            root_position = root_world.translation.copy()
            root_rotation = root_world.to_quaternion()
            scale = root_world.to_scale()
            mid_rotation = mid_pose.matrix.to_quaternion()
            target_basis = Matrix.LocRotScale(
                spec["target_pos"][frame_index],
                spec["target_rot"][frame_index],
                Vector((1.0, 1.0, 1.0)))
            if spec["kind"] == "leg":
                target_world = (root_motion_delta @
                                bones[spec["goal"]].matrix_local @ target_basis)
                target_rotation = target_world.to_quaternion()
                foot_rotation = target_rotation @ spec["bend"][frame_index]
                ankle = (target_world.translation -
                         foot_rotation @ state["rest_goal"].translation)
                solve_target = ankle
            else:
                neck_pose = armature.pose.bones[spec["neck"]]
                target_world = neck_pose.matrix @ target_basis
                target_rotation = target_world.to_quaternion()
                foot_rotation = None
                ankle = None
                solve_target = target_world.translation

            knee, _end, upper_q, lower_q, bend_used, _miss = two_bone_solve(
                root_position, solve_target, root_rotation, mid_rotation,
                state["rest_mid"].translation, state["rest_end"].translation,
                state["previous_bend"])
            state["previous_bend"] = bend_used

            root_desired = Matrix.LocRotScale(root_position, upper_q, scale)
            mid_desired = Matrix.LocRotScale(knee, lower_q, scale)
            if spec["kind"] == "leg":
                end_desired = Matrix.LocRotScale(solve_target, foot_rotation, scale)
                goal_desired = Matrix.LocRotScale(
                    target_world.translation, target_rotation, scale)
                bases = {
                    spec["root"]: state["rest_root"].inverted_safe()
                    @ parent_world.inverted_safe() @ root_desired,
                    spec["mid"]: state["rest_mid"].inverted_safe()
                    @ root_desired.inverted_safe() @ mid_desired,
                    spec["end"]: state["rest_end"].inverted_safe()
                    @ mid_desired.inverted_safe() @ end_desired,
                    spec["goal"]: state["rest_goal"].inverted_safe()
                    @ end_desired.inverted_safe() @ goal_desired,
                }
            else:
                end_desired = Matrix.LocRotScale(
                    target_world.translation, target_rotation, scale)
                bases = {
                    spec["root"]: state["rest_root"].inverted_safe()
                    @ parent_world.inverted_safe() @ root_desired,
                    spec["mid"]: state["rest_mid"].inverted_safe()
                    @ root_desired.inverted_safe() @ mid_desired,
                    spec["end"]: state["rest_end"].inverted_safe()
                    @ mid_desired.inverted_safe() @ end_desired,
                }

            for bone_name, basis in bases.items():
                location, rotation, bone_scale = basis.decompose()
                rotation.normalize()
                previous = previous_quaternions[bone_name]
                if previous is not None and rotation.dot(previous) < 0:
                    rotation.negate()
                previous_quaternions[bone_name] = rotation.copy()
                solved[bone_name]["location"].append(tuple(location))
                solved[bone_name]["rotation_quaternion"].append(tuple(rotation))
                solved[bone_name]["scale"].append(tuple(bone_scale))

    _remove_bone_curves(channels, solved)
    groups_cache = {}
    for bone_name, pose in solved.items():
        for kind in ("location", "rotation_quaternion", "scale"):
            _write_dense_curve(channels, groups_cache, bone_name, kind, pose[kind])


def _capture_rig_state(armature, scene):
    """Remember the user's current pose/action before sampling source actions."""
    animation_data = armature.animation_data
    state = {
        "action": animation_data.action if animation_data else None,
        "slot": getattr(animation_data, "action_slot", None) if animation_data else None,
        "frame": scene.frame_current,
        "poses": {},
        "ik_mutes": {},
    }
    for pose_bone in armature.pose.bones:
        state["poses"][pose_bone.name] = (
            pose_bone.rotation_mode,
            pose_bone.location.copy(),
            pose_bone.rotation_quaternion.copy(),
            pose_bone.rotation_euler.copy(),
            pose_bone.scale.copy(),
        )
        for constraint in pose_bone.constraints:
            if constraint.type == "IK" and constraint.name.startswith("chain."):
                state["ik_mutes"][constraint.as_pointer()] = constraint.mute
    return state


def _restore_rig_state(armature, scene, state):
    """Put back the view the user had before the import sampled its actions."""
    animation_data = armature.animation_data_create()
    old_mutes = state["ik_mutes"]
    for pose_bone in armature.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.type != "IK" or not constraint.name.startswith("chain."):
                continue
            pointer = constraint.as_pointer()
            if pointer in old_mutes:
                constraint.mute = old_mutes[pointer]
            else:
                # Newly created chains must not start solving against an older
                # action that has no influence curve for them.
                constraint.mute = True
    animation_data.action = state["action"]
    if (state["action"] is not None and state["slot"] is not None and
            hasattr(animation_data, "action_slot")):
        try:
            animation_data.action_slot = state["slot"]
        except (TypeError, ValueError):
            pass
    scene.frame_set(state["frame"])
    for name, (mode, location, rotation, euler, scale) in state["poses"].items():
        pose_bone = armature.pose.bones.get(name)
        if pose_bone is None:
            continue
        pose_bone.rotation_mode = mode
        pose_bone.location = location
        pose_bone.rotation_quaternion = rotation
        pose_bone.rotation_euler = euler
        pose_bone.scale = scale
    for pose_bone in armature.pose.bones:
        if pose_bone.name in state["poses"]:
            continue
        pose_bone.rotation_mode = "QUATERNION"
        pose_bone.location = (0.0, 0.0, 0.0)
        pose_bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pose_bone.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()


def _is_body_pair(lower_tracks, upper_tracks, lower_header, upper_header):
    if (lower_header.num_frames, lower_header.loop_frame, lower_header.attr) != (
            upper_header.num_frames, upper_header.loop_frame, upper_header.attr):
        return False
    legs = {str(index) for index in range(16, 24)}
    torso = {str(index) for index in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13)}
    lower_rotations = {str(track.idx_anim_map) for track in lower_tracks
                       if track.usage == 0}
    upper_rotations = {str(track.idx_anim_map) for track in upper_tracks
                       if track.usage == 0}
    lower_keys = {(track.idx_anim_map, track.usage) for track in lower_tracks}
    upper_keys = {(track.idx_anim_map, track.usage) for track in upper_tracks}
    return (len(lower_rotations & legs) >= 4 and
            not (lower_rotations & torso) and
            len(upper_rotations & torso) >= 4 and
            not (upper_rotations & legs) and
            lower_keys.isdisjoint(upper_keys))


def _curve_is_moving(fcurve):
    values = [point.co[1] for point in fcurve.keyframe_points]
    if len(values) < 2:
        return False
    first = values[0]
    return any(abs(value - first) > 1e-6 for value in values[1:])


def _copy_curve(channels, groups_cache, source):
    destination = channels.fcurves.new(
        data_path=source.data_path, index=source.array_index)
    if source.group is not None:
        destination.group = _group(channels, groups_cache, source.group.name)
    destination.extrapolation = source.extrapolation
    points = source.keyframe_points
    count = len(points)
    if count:
        destination.keyframe_points.add(count)
        coords = [0.0] * (count * 2)
        points.foreach_get("co", coords)
        destination.keyframe_points.foreach_set("co", coords)
        for point in destination.keyframe_points:
            point.interpolation = "LINEAR"
    destination.update()


def _merge_action_channels(lower_channels, upper_channels, action_name,
                           armature):
    """Copy compatible lower/upper layers into the one Action both share."""
    action = bpy.data.actions.new(action_name)
    action.use_fake_user = True
    channels = get_action_channels(action, armature.name)
    chosen = {}
    for priority, source_channels in ((0, lower_channels), (1, upper_channels)):
        for curve in list(source_channels.fcurves):
            key = (curve.data_path, curve.array_index)
            previous = chosen.get(key)
            if previous is None:
                chosen[key] = (curve, priority)
                continue
            old_curve, old_priority = previous
            if _curve_is_moving(curve) and not _curve_is_moving(old_curve):
                chosen[key] = (curve, priority)
            elif priority > old_priority and _curve_is_moving(curve):
                chosen[key] = (curve, priority)
    groups_cache = {}
    for curve, _priority in chosen.values():
        _copy_curve(channels, groups_cache, curve)
    return action, channels


def _merge_final_pose_pairs(lmt, vfile, app_id, armature, block_actions,
                            block_channels, block_objects):
    """Point both source blocks of a body pair at one shared final-pose Action."""
    obsolete = []
    for lower_index in range(0, len(lmt.block_offsets) - 1, 2):
        upper_index = lower_index + 1
        if (lower_index not in block_actions or
                upper_index not in block_actions):
            continue
        lower_block = lmt.block_offsets[lower_index]
        upper_block = lmt.block_offsets[upper_index]
        if not _is_body_pair(lower_block.block_header.tracks,
                             upper_block.block_header.tracks,
                             lower_block.block_header, upper_block.block_header):
            continue
        label = f"{lower_index:04d}+{upper_index:04d}"
        action_name = f"{armature.name}.{vfile.display_name}.{label}"
        action, _channels = _merge_action_channels(
            block_channels[lower_index], block_channels[upper_index],
            action_name, armature)
        action.use_frame_range = True
        action.frame_start = 1
        action.frame_end = max(1, lower_block.block_header.num_frames)
        for block_index in (lower_index, upper_index):
            properties = _block_props(block_objects[block_index], app_id)
            properties.action = action
            properties.generate_new = True
        obsolete.extend((block_actions[lower_index], block_actions[upper_index]))
    return obsolete


def _set_chain_influences_zero(armature):
    """Make existing live-IK chains inert for actions without influence keys.

    Older actions carry their own influence curves and still override this;
    the final-pose actions imported now have no IK constraint channels at all.
    """
    for pose_bone in armature.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.type == "IK" and constraint.name.startswith("chain."):
                constraint.influence = 0.0


def _find_chains(tracks, version):
    """{target bone id: how many joints the solver owns}, for one block.

    Only for version 51, where the chain convention was measured. Every one of
    re1's 168607 tracks carries joint_type 0, so version 67 either does not use
    the field or uses it for something else, and it puts position channels on
    82 different child bones where 51 uses them on two - so the reading that a
    position channel marks a chain's goal does not carry over either. Applying
    51's table there would be guessing.

      Read from the root track's joint_type rather than matched against bone ids,
      because the same value marks different limbs on different skeletons.

      Version 67's chains are the same skeleton's limbs, but the file no longer
      says where they start or how long they are: DMC4SE's feet are still anim
      ids 19 and 23 (140 of the 142 motions in pl2000AcA.lmt put a position
      channel on exactly those two), while 51 also names the chain root through
      joint_type, which 67 leaves at 0. Rebuilding the IK rig there needs the
      game's own anim id -> chain table, which no shipped file holds.
      """
    chains = {}
    if version != 51:
        return chains
    for track in tracks:
        offset = CHAIN_TARGET_OFFSET.get(track.joint_type)
        if offset is not None:
            chains[track.idx_anim_map + offset] = offset
    return chains


def _table_chains(tracks, app_id):
    """The chains the game hardcodes for `app_id`, for one block.

    Returns ({goal anim id: chain length}, {goal anim id: control bone name}).

    A chain is only built for a block that actually leaves the joint between the
    root and the effector to a solver: its goal carries a rotation and a
    position, and the joint between them is keyed by nothing. A block that keys
    its knees poses the limb itself, and a constraint there would throw that
    pose away. This is the file saying where it stopped, not a guess at which
    limbs exist - those come from the table.

    Revisions 67's arm chains are the exception to the unkeyed-middle rule:
    the lowerarm (7/12) is keyed in their blocks and carries the bend, so an
    arm chain is accepted whether or not its middle joint has a track.
    """
    chains, names = {}, {}
    if app_id not in IK_CHAIN_TABLE:
        return chains, names
    usages = {}
    for track in tracks:
        usages.setdefault(track.idx_anim_map, set()).add(track.usage)
    for root, mid, last, goal, chain_length, name in IK_CHAIN_TABLE[app_id]:
        if not {0, 1} <= usages.get(goal, set()):
            continue
        if app_id in FINAL_POSE_APPS and 0 not in usages.get(root, set()):
            continue
        target_space = _chain_target_space(app_id, goal)
        if target_space != "neck" and usages.get(mid):
            continue
        chains[goal] = chain_length
        names[goal] = name
    return chains, names


def _block_chains(tracks, version, app_id, build_ik):
    """Both sources of chains: the game's table, or version 51's joint types."""
    if build_ik:
        chains, names = _table_chains(tracks, app_id)
        if chains:
            return chains, names
    return _find_chains(tracks, version), {}


def _is_chain_goal_track(track_bone_index, chains, mapping):
    """Whether this track belongs to a chain goal on the rig.

    The anim id identifies the goal; the track key does not. A goal can have two
    channels, and when they arrive out of usage order (RE6 arms key translation
    before rotation), get_track_keys names the second one "<id>_1". That key has
    no armature bone in the pre-import mapping, but both channels still belong
    on the goal's control bone.
    """
    return (track_bone_index in chains and
            mapping.get(str(track_bone_index)) is not None)


def get_track_keys(tracks):
    """The animation id each of a block's tracks belongs to, in track order.

    `tracks` is the block's (bone_index, usage) pairs. A bone is keyed once per
    usage, in increasing usage order, except for the bones carrying placement,
    which can be keyed again for the same usage. A usage that does not increase
    therefore starts another bone sharing the same id: the first is "<id>", the
    next "<id>_1", and so on - the ids import gives the bones it creates for
    them. Export reads the same keys off the tracks it encodes, to tell which
    of the block's stored tracks each one takes the place of.
    """
    last_usage = {}
    repeats = {}
    keys = []
    for bone_index, usage in tracks:
        if bone_index in last_usage and last_usage[bone_index] >= usage:
            repeats[bone_index] = repeats.get(bone_index, 0) + 1
        last_usage[bone_index] = usage
        repeat = repeats.get(bone_index, 0)
        keys.append(str(bone_index) if repeat == 0 else f"{bone_index}_{repeat}")
    return keys


def _create_bone_mapping(armature_obj, app_id):
    """animation bone id -> bone name, from each pose bone's anim_retarget.

    A branch here used to drop a rig's parentless second bone holding id 0,
    comparing the id against the integer 0 while it has always been a string.
    It never fired, so it is dropped rather than switched on with nothing
    covering it.
    """
    bone_names = {}
    for b_idx, mapped_bone in enumerate(armature_obj.pose.bones):
        animation_bone_id = get_anim_retarget(mapped_bone, app_id)
        if not animation_bone_id:
            print(f"WARNING: {armature_obj.name}->{mapped_bone.name} doesn't contain a mapped bone")
            continue
        if animation_bone_id in bone_names:
            print(f"WARNING: bone_id {b_idx} already mapped. TODO")
        bone_names[animation_bone_id] = mapped_bone.name
    return bone_names


@contextlib.contextmanager
def _armature_in_edit_mode(armature):
    """Edit mode on `armature`, and object mode again however the block ends.

    A bone can only be created in edit mode, which is modal and global - it
    acts on whatever happens to be active - so the armature has to be made
    active first. Restoring the mode in a finally matters: a raise in the
    middle would otherwise leave Blender in edit mode, where every later
    operator here fails.
    """
    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        yield armature.data.edit_bones
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')


def _create_missing_bones(armature, bone_index, key, mapping, app_id):
    """A bone to hang a track on when the rig maps nothing to that anim id.

    The name Blender settles on is the one to return, not the one asked for.
    Bone names are unique, and a rig can already carry a bone *named* for a
    number that is some other bone's anim id - the two are separate spaces, a
    bone named "104" answering to anim id 77 is ordinary. Blender then makes
    the new bone "104.001", and returning the requested name instead hands the
    caller that unrelated existing bone: the track lands on it, overwriting
    whatever it was doing, and export reads it back as that bone's own id, so
    the original id disappears from the file and a duplicate takes its place.
    """
    with _armature_in_edit_mode(armature) as edit_bones:
        blender_bone = edit_bones.new(key)
        bone_name = blender_bone.name
        mapping[key] = bone_name
        blender_bone.tail[2] += 0.01
    set_anim_retarget(armature.pose.bones[bone_name], app_id, key)
    return bone_name


def _follow_root_motion(armature, bone_name, root_motion_bone):
    """Make one bone ride the root motion bone, rotation included.

    Root motion is a whole-character transform, so a bone that only copies its
    position turns nowhere: a block that spins the character around plays as a
    twist in place, and a chain's goal keeps reaching for the point it would
    have reached before the turn.

    CHILD_OF rather than a copy pair, for two reasons. It applies the target's
    transform as a delta from the target's own rest, which a world-space
    COPY_ROTATION does not - that copies the absolute rotation, root motion's
    90 degree rest orientation and all, and lays the character on its face.
    And it does it without making anything an actual child, which matters
    because both import and export decide how to convert a translation by
    asking whether a bone has a parent.

    The inverse matrix is what makes the delta a delta: at rest the constraint
    has to be an identity, or every rig gains root motion's rest orientation
    the moment the constraint is added.
    """
    pose_bone = armature.pose.bones[bone_name]
    constraint = pose_bone.constraints.new('CHILD_OF')
    constraint.target = armature
    constraint.subtarget = root_motion_bone
    constraint.inverse_matrix = armature.data.bones[root_motion_bone].matrix_local.inverted()


def _get_or_create_ik_bone(armature, track_bone_index, bone_index, mapping, chain_count,
                           chain_constraints, app_id, alias=None):
    """A control bone carrying a chain's goal, with the chain constrained to it.

    The goal is a point in space rather than a rotation of the bone it belongs
    to, so it cannot live on the target bone itself: put there, it translates
    that bone away from its parent and drags the limb with it. `chain_count`
    reaches from the target back through the limb.

    Hand goals in RE6/REV2 are stored relative to the neck, not in model space.
    Their control bone is a child of the neck with an identity rest so the
    file's target values stay in the neck's local frame.
    """
    if track_bone_index == HACKY_BONE_INDEX_IK_FOOT_RIGHT:
        bone_name = "IK_Foot.R"
    elif track_bone_index == HACKY_BONE_INDEX_IK_FOOT_LEFT:
        bone_name = "IK_Foot.L"
    elif alias:
        bone_name = alias
    else:
        bone_name = f"IK_Target.{track_bone_index}"
    target_space = _chain_target_space(app_id, track_bone_index)
    neck_name = mapping.get("3") if target_space == "neck" else None
    if target_space == "neck" and neck_name is None:
        target_space = "model"
    # The control bone and its constraint outlive the import that made them,
    # but chain_constraints is rebuilt per file: a second .lmt on the same rig
    # has to find the existing constraint again, or none of its actions key
    # influence and every chain stays wherever the previous file left it.
    pose_bone = armature.pose.bones[mapping.get(str(track_bone_index))]
    constraint_name = f"chain.{track_bone_index}"
    if bone_name in armature.data.bones:
        set_chain_target(armature.pose.bones[bone_name], app_id)
        set_chain_target_space(armature.pose.bones[bone_name], app_id, target_space)
        if constraint_name in pose_bone.constraints:
            chain_constraints[track_bone_index] = (pose_bone.name, constraint_name)
        return bone_name

    with _armature_in_edit_mode(armature) as edit_bones:
        blender_bone = edit_bones.new(bone_name)
        if target_space == "neck":
            anchor = edit_bones[neck_name]
            blender_bone.head = anchor.head
            blender_bone.tail = anchor.tail
            blender_bone.roll = anchor.roll
            blender_bone.parent = anchor
            blender_bone.use_connect = False
        else:
            blender_bone.head = edit_bones[bone_index].head
            blender_bone.tail = edit_bones[bone_index].tail

    # chain_target marks the bone as carrying a goal rather than a joint's own
    # transform, so export leaves its position channel alone exactly as import did
    set_anim_retarget(armature.pose.bones[bone_name], app_id, str(track_bone_index) + "_1")
    set_chain_target(armature.pose.bones[bone_name], app_id)
    set_chain_target_space(armature.pose.bones[bone_name], app_id, target_space)

    # constrain the chain to the goal
    constraint = pose_bone.constraints.new('IK')
    constraint.name = constraint_name
    constraint.target = armature
    constraint.subtarget = bone_name
    constraint.chain_count = chain_count
    constraint.use_rotation = True
    chain_constraints[track_bone_index] = (pose_bone.name, constraint_name)

    if target_space != "neck":
        # A neck-space goal is already parented to the neck, which follows the
        # root-motion carrier through the skeleton. A second root-motion
        # constraint would apply the same motion twice.
        root_motion_bone = _get_or_create_root_motion_bone(armature, mapping, app_id)
        _follow_root_motion(armature, bone_name, root_motion_bone)

    return bone_name


def _get_or_create_root_motion_bone(armature, mapping, app_id):
    bone_name = ROOT_MOTION_BONE_NAME
    if bone_name in armature.data.bones:
        return bone_name

    with _armature_in_edit_mode(armature) as edit_bones:
        blender_bone = edit_bones.new(bone_name)
        blender_bone.tail[2] += 0.01
    set_anim_retarget(armature.pose.bones[bone_name], app_id, str(ROOT_MOTION_BONE_ID))

    root_bone_name = mapping.get(ROOT_BONE_NAME)
    if root_bone_name is None:
        raise ValueError(
            f"The armature has no bone for animation id {ROOT_BONE_NAME}, so root motion "
            "has nothing to move. Check the skeleton's Anim Retarget bone properties."
        )
    _follow_root_motion(armature, root_bone_name, bone_name)

    return bone_name


def _parent_space_to_local_translation(decoded_frames, armature, bone_index):
    '''
    LMT frames are usually stored in parent space, Blender uses local space
    This function does the conversion and switches Y/Z axis
    '''
    local_space_frames = []
    for frame in decoded_frames:
        if frame is None:
            local_space_frames.append(None)
            continue
        bone = armature.data.bones[bone_index]
        # the frame is a point in file space, which is Y up; the armature and
        # every matrix below are Blender's Z up. Without the swap a climb's
        # 1 m rise came out as 1 m of travel and the pelvis bobbed back and
        # forth instead of up and down - the character "wobbled".
        frame_blender = Vector((frame.x, -frame.z, frame.y))
        if bone.parent:
            parent_space = bone.parent.matrix_local.inverted() @ bone.matrix_local

        else:
            # the bone's own rest, rotation included: root_motion's rest is a 90
            # degree turn (it points along +Z), and that turn is exactly what
            # maps the file's Y up onto Blender's Z up for it - dropping it
            # rotated the whole root motion by 90 degrees.
            parent_space = bone.matrix_local
        local_space_frame = (
            parent_space.inverted() @ Matrix.Translation(frame_blender)).to_translation()
        local_space_frames.append(local_space_frame)
    return local_space_frames
