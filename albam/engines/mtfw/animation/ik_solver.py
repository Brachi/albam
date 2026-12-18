"""Two-bone solve and dense sampling for version 67 limb controllers.

The game solves the legs and wrists with fixed-length two-bone chains. Blender's
IK constraint has no authored bend direction, so on bent legs it can choose the
opposite knee branch between two frames (for example RE6 pl0000PeA block 56 at
frames 47-48). These helpers reproduce the game side of the solve: the thigh or
upperarm rotation chooses the bend plane, and a previous bend vector carries the
chain through a near-straight pose.
"""
import math

from mathutils import Quaternion, Vector


def two_bone_solve(start, target, guide_q, mid_q, first_link, second_link,
                   previous=None):
    """Return knee, end, root rotation, middle rotation, bend and reach error.

    `first_link` and `second_link` are the rest translations from the root to
    the middle joint and from the middle joint to the end joint, in their
    parents' local spaces. `guide_q` and `mid_q` are the world rotations the
    authored root and middle tracks would produce without IK.
    """
    l1, l2 = first_link.length, second_link.length
    if min(l1, l2) < 1e-8:
        raise ValueError("Cannot solve a zero-length limb")
    ray = target - start
    distance = ray.length
    axis = (ray / distance) if distance > 1e-8 else (guide_q @ first_link).normalized()
    reached = min(max(distance, abs(l1 - l2) + 1e-8), l1 + l2)
    along = (l1 * l1 - l2 * l2 + reached * reached) / (2 * reached)
    height = math.sqrt(max(0.0, l1 * l1 - along * along))
    hint = guide_q @ first_link
    bend = hint - axis * hint.dot(axis)
    if bend.length < 1e-7 and previous is not None:
        bend = previous - axis * previous.dot(axis)
    if bend.length < 1e-7:
        hint = guide_q @ Vector((0, 0, 1))
        bend = hint - axis * hint.dot(axis)
    if bend.length < 1e-7:
        hint = min((Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))),
                   key=lambda v: abs(v.dot(axis)))
        bend = hint - axis * hint.dot(axis)
    bend.normalize()
    knee = start + axis * along + bend * height
    end = start + axis * reached
    upper_q = (guide_q @ first_link).rotation_difference(knee - start) @ guide_q
    lower_q = (mid_q @ second_link).rotation_difference(end - knee) @ mid_q
    return knee, end, upper_q, lower_q, bend, abs(distance - reached)


def sample_rotation_frames(frames, count):
    """Sample a decoded sparse rotation track once per clip frame.

    `frames` is a decoded_frames list: one entry per frame, None where there is
    no key. Missing sections are filled with a shortest-path slerp and constant
    extrapolation, matching what the engine controllers read.
    """
    if count <= 0:
        return []
    keys = [(index + 1, value) for index, value in enumerate(frames)
            if value is not None]
    if not keys:
        return [Quaternion() for _ in range(count)]
    result = []
    key_index = 0
    previous = None
    for frame in range(1, count + 1):
        while key_index + 1 < len(keys) and keys[key_index + 1][0] <= frame:
            key_index += 1
        start_frame, start_q = keys[key_index]
        if frame <= start_frame or key_index + 1 == len(keys):
            q = start_q.copy()
        else:
            end_frame, end_q = keys[key_index + 1]
            factor = (frame - start_frame) / (end_frame - start_frame)
            a = start_q.copy()
            b = end_q.copy()
            if a.dot(b) < 0:
                b = -b
            q = a.slerp(b, factor)
        q.normalize()
        if previous is not None and q.dot(previous) < 0:
            q.negate()
        result.append(q)
        previous = q
    return result


def sample_translation_frames(frames, count):
    """Sample a sparse decoded location track once per clip frame.

    Positions interpolate linearly between the authored keys and hold the
    nearest key outside them, which is what the Blender action would do.
    """
    if count <= 0:
        return []
    keys = [(index + 1, value) for index, value in enumerate(frames)
            if value is not None]
    if not keys:
        return [Vector((0.0, 0.0, 0.0)) for _ in range(count)]
    result = []
    key_index = 0
    for frame in range(1, count + 1):
        while key_index + 1 < len(keys) and keys[key_index + 1][0] <= frame:
            key_index += 1
        start_frame, start = keys[key_index]
        if frame <= start_frame or key_index + 1 == len(keys):
            value = Vector(start)
        else:
            end_frame, end = keys[key_index + 1]
            factor = (frame - start_frame) / (end_frame - start_frame)
            value = Vector(start).lerp(Vector(end), factor)
        result.append(value)
    return result
