"""The .lmt keyframe codec: a track's bytes to poses and back again.

Every buffer type the format uses is decoded and encoded here, along with the
quantization each one applies. Nothing in this module touches Blender beyond
mathutils, which is what lets the codec tests drive it directly.
"""
import math
from io import BytesIO

from kaitaistruct import KaitaiStream
from mathutils import Quaternion, Vector

from ..axes import AXIS_FILE_TO_BLENDER as _AXIS_FILE_TO_BLENDER
from ..structs.lmt import Lmt


# usages that carry a position rather than a rotation or a scale
TRANSLATION_USAGES = {1, 4}
# Integer key formats that carry a MOTION_PARAM_EX (track67.ofs_bounds) and
# are dequantized by the engine as
#
#     value = vbottom + (raw - 8) / (2 ** bits - 16) * vrange
#
# The nMotion::MPARAM_* structs are:
#   4  MPARAM_LINEARKEY_16   (T_LINEARKEY_16)   3 x u16 + u16 frame
#   5  MPARAM_LINEARKEY_8    (T_LINEARKEY_8)    3 x u8  + u8  frame
#   7  MPARAM_POLAR3KEY_32   (T_POLAR3KEY_32)   4 x 7-bit + 4-bit frame
#   11 MPARAM_QUNIAXIAL_32   (T_QAXIS_X_32)     14-bit value + 14-bit w + 4
#   12 MPARAM_QUNIAXIAL_32   (T_QAXIS_Y_32)
#   13 MPARAM_QUNIAXIAL_32   (T_QAXIS_Z_32)
#   14 MPARAM_QUATKEY_48     (T_QUATKEY_48)     4 x 11-bit + 4-bit frame
#   15 MPARAM_QUATKEY_40     (T_QUATKEY_40)     4 x 9-bit  + 4-bit frame
BOUNDED_KEY_BITS = {
    4: 16,
    5: 8,
    7: 7,
    11: 14,
    12: 14,
    13: 14,
    14: 11,
    15: 9,
}
BOUNDS_BUFF_TYPES = list(BOUNDED_KEY_BITS)
# Quaternion key formats whose nMotion::fromQuat* decoder normalizes the
# result after dequantization (and after interpolation, during playback).
NORMALIZED_QUAT_TYPES = {6, 7, 11, 12, 13, 14, 15}
# Usage
# U_QUATERNION = 0x0, Local Rotation
# U_TRANSLATE = 0x1,  Local Position
# U_SCALE = 0x2, Local Scale
# U_NULL_QUATERNION = 0x3, Absolute Rotation
# U_NULL_TRANSLATE = 0x4, Absolute Position
# U_NULL_SCALE = 0x5, Unknown
USAGE = {
    0: "rotation_quaternion",  # Local rotation
    1: "location",  # Local Position
    2: "scale",  # Local Scale
    3: "rotation_quaternion",  # Absolute Rotation
    4: "location",  # Absolute Position
    5: "scale",  # Unknown
}
# the only channels of an action that are a bone's transform, and so the only
# ones an exported track can come from
BONE_TRACK_TYPES = set(USAGE.values())

APPID_VERSION_MAPPER = {
    "re0": 67,
    "re1": 67,
    "re5": 51,
    "re6": 67,
    "rev1": 67,
    "rev2": 67,
    "dd": 67,
    "dmc4se": 67,
    "dmc4": 49,
}

KEYFRAME_TYPES_51 = {
    1: Lmt.Vec3Frame12,  # LMTVec3 but tests didn't find it in re games
    2: Lmt.Vec3Frame12,
    3: Lmt.Vec3Frame16,
    4: Lmt.Quat3Frame,  # Lmt.Quatized16Vec3 for ver55+
    6: Lmt.QuatFramev14,  # nMotion::MPARAM_POLAR3KEY (T_POLAR3KEY)
    7: Lmt.Quatized32Quat,  # nMotion::MPARAM_POLAR3KEY_32 (T_POLAR3KEY_32)
    9: Lmt.Vec3Frame16,
    11: Lmt.XwQuat,  # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_X_32)
    12: Lmt.YwQuat,  # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_Y_32)
    13: Lmt.ZwQuat,  # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_Z_32)
    14: Lmt.Quatized11Quat,  # nMotion::MPARAM_QUATKEY_48 (T_QUATKEY_48)
    15: Lmt.Quatized9Quat,   # nMotion::MPARAM_QUATKEY_40 (T_QUATKEY_40)
}

# Version 67 renumbers types 4 and 5 as the quantized vector formats
# nMotion::MPARAM_LINEARKEY_16 (T_LINEARKEY_16) and
# nMotion::MPARAM_LINEARKEY_8 (T_LINEARKEY_8). Version 51's ids 4 and 5 are
# different formats.
KEYFRAME_TYPES_67 = KEYFRAME_TYPES_51.copy()
KEYFRAME_TYPES_67.update({
    4: Lmt.Quatized16Vec3,  # nMotion::MPARAM_LINEARKEY_16 (T_LINEARKEY_16)
    5: Lmt.Quatized8Vec3,   # nMotion::MPARAM_LINEARKEY_8 (T_LINEARKEY_8)
})

# Versions up to 50 store the type-6 rotation as the older LMTPolarFrame
# instead of the 14-bit QuatFramev14: two 17-bit angles (x and y), a 19-bit w,
# three sign bits and an 8-bit duration - still one 8-byte record. DMC4 is
# version 49 and its files use types 2, 4, 6 and 9; of those only 6 differs
# from the version-51 table.
KEYFRAME_TYPES_49 = KEYFRAME_TYPES_51.copy()
KEYFRAME_TYPES_49[6] = Lmt.PolarFrame

KEYFRAME_TYPES = {
    49: KEYFRAME_TYPES_49,
    51: KEYFRAME_TYPES_51,
    67: KEYFRAME_TYPES_67
}

# Rotation buffer types that store x, y and z but no w, leaving decoding to
# rebuild it with LMTKeyFrames.restore_w().
W_REBUILT_FROM_XYZ_TYPES = {4}


# The widest duration each buffer type can carry, for the types that carry one
# at all. A track is walked by accumulating these until they pass the requested
# time, so a gap wider than the field can hold cannot be expressed in a single
# record.
KEYFRAME_DURATION_MAX = {
    3: 0xFFFFFFFF,  # Vec3Frame16, u4
    6: 0xFF,        # QuatFramev14, 8 bits
    9: 0xFFFFFFFF,  # Vec3Frame16, u4
}

# Which buffer types the engine decodes for a track, keyed by the channel whose
# usage selects the evaluator. A buffer type its evaluator does not handle falls
# through to a default that yields zeros, so the pose comes out wrong silently
# rather than failing.
EVALUATOR_BUFFER_TYPES_51 = {
    "rotation_quaternion": {3, 4, 6, 7},
    "location": {1, 2, 9},
    "scale": {1, 2, 9},
}


class ActionKey:
    def __init__(self):
        self.location = None  # Vector((0.0, 0.0, 0.0))
        self.rotation_quaternion = None  # Quaternion((1.0, 0.0, 0.0, 0.0))
        self.scale = None  # Vector((0.0, 0.0, 0.0))


class QuantizedKey:
    def __init__(self):
        self.w = 0
        self.x = 0
        self.y = 0
        self.z = 0


class LMTKeyFrames:
    def __init__(self):
        self.version = 0
        self.bounds = None
        self.size = 0
        self.track_type = ""
        self.decoded_frames = []
        self.encoded_frames = []

    def decode_framedata(self, version, key_type, data):
        kfcls = KEYFRAME_TYPES[version].get(key_type, None)
        if kfcls is None:
            print("Unknown keyframe type:", key_type)
            return
        keyframe = kfcls()  # hack to get the size before reading
        for start in range(0, len(data), keyframe.size_):
            chunk = data[start: start + keyframe.size_]
            frame = kfcls(KaitaiStream(BytesIO(chunk)))
            frame._read()
            duration = getattr(frame, "duration", 1)
            dframe = None
            if self.track_type == "rotation_quaternion":
                if key_type == 4:  # Quat3Frame
                    dframe = self.restore_w(frame)
                elif key_type == 6 and version <= 50:
                    # LMTPolarFrame, not QuatFramev14 (that one starts at 51)
                    dframe = self.dequantize_polar(frame)
                elif key_type in (6, 7, 11, 12, 13, 14, 15):
                    dframe = self.dequantaize(frame, key_type)
                else:
                    dframe = self.to_quat(frame)
                if key_type in BOUNDS_BUFF_TYPES and self.bounds:
                    dframe = self.bounds.lerpq(dframe)
                if key_type in NORMALIZED_QUAT_TYPES:
                    # The engine's fromQuat* decoders normalize the result
                    # after dequantizing (nMotion::fromQuat48/fromQuat40 etc.).
                    # The stored components are not unit length; Blender's
                    # linear f-curve interpolation needs normalized keys to
                    # reproduce the engine's rotations.
                    if dframe.magnitude:
                        dframe = dframe.normalized()
            else:
                if key_type in BOUNDS_BUFF_TYPES and self.bounds:
                    # Bounds first need the key as its 0..1 fraction, then give
                    # the value in the file's own units: no second division.
                    dframe = self.bounds.lerp3(self.to_fraction(frame, key_type))
                    if self.track_type == "location":
                        dframe = dframe / 100
                else:
                    dframe = self.to_vec3(frame, self.track_type, key_type)
            self.decoded_frames.append(dframe)
            if duration:
                self.decoded_frames.extend([None] * (duration - 1))
        if self.track_type == "rotation_quaternion":
            self._align_quaternion_hemispheres()

    def _align_quaternion_hemispheres(self):
        """Make every key land on the same side as the one before it.

        q and -q name the same rotation and the files use both, but Blender
        interpolates the four f-curves as plain numbers: between a key and a
        negated neighbour the quaternion passes through zero, and the bone
        spins the long way round in between - seen as a hard tremor on a
        Revelations 2 clip, where a third of the 11 bit rotation tracks carry
        such a flip. Negating the key leaves every pose where the file put it.
        """
        previous = None
        for index, frame in enumerate(self.decoded_frames):
            if frame is None:
                continue
            if previous is not None and frame.dot(previous) < 0:
                frame = -frame
                self.decoded_frames[index] = frame
            previous = frame

    def encode_framedata(self, kf_type, bone_index, track, usage, static=False):
        # Track51 and Track67 share every field encode_framedata touches (the
        # extra ofs_bounds/bounds Track67 carries are filled in later by
        # export_lmt, not here), so one code path serializes both.
        # 49 (DMC4) is the same 51-family track/header layout
        track_cls = Lmt.Track51 if self.version in (49, 51) else Lmt.Track67
        dst_track = track_cls(_parent=None, _root=None)
        dst_track.buffer_type = kf_type
        dst_track.usage = usage
        dst_track.joint_type = 0
        dst_track.idx_anim_map = bone_index
        dst_track.reference_data = []

        if static:
            # A single value for the whole block (a non-animating bone).
            # Real re1/re6/... (v67) files store this with no track data at
            # all - the value lives purely in reference_data. This matters
            # because v67 renumbers several buffer_type ids to unrelated
            # physical layouts (e.g. type 4 is Quat3Frame - a bare
            # quaternion - in v51 but Quatized16Vec3 - a quantized location
            # triplet - in v67, see KEYFRAME_TYPES_67), and some of those
            # ids additionally require bounds data this exporter never
            # populates for freshly generated tracks. len_data=0 sidesteps
            # both problems, matching the real on-disk convention (re5/v51
            # doesn't use this shortcut: every sampled real single-frame v51
            # rotation track does carry one genuine kf_type 4 record).
            ((frame, value),) = track.items()
            if self.track_type == "rotation_quaternion":
                dst_track.reference_data = [value.x, value.y, value.z, value.w]
            elif self.track_type == "location":
                value = value * 100
                dst_track.reference_data = [value.x, value.y, value.z, 1.0]
            else:
                dst_track.reference_data = [value.x, value.y, value.z, 1.0]
            dst_track.data = b""
            self.encoded_frames.append(dst_track)
            return

        dst_raw_data = bytearray()
        kfcls = KEYFRAME_TYPES[self.version].get(kf_type, None)
        if kfcls is None:
            print("Unknown keyframe type:", kf_type)
            return
        self._check_buffer_type(kf_type)
        duration_max = KEYFRAME_DURATION_MAX.get(kf_type)
        i = 0
        frames_time = [ft for ft in track.keys()]
        for frame, value in track.items():
            kf = kfcls()
            if self.track_type == "rotation_quaternion" and kf_type == 6 and self.version <= 50:
                # LMTPolarFrame (type 6 before version 51) is stored as angles,
                # not as quantized quaternion components: its own fields get the
                # encoder's output instead of the w/x/y/z path below.
                if not dst_track.reference_data:
                    dst_track.reference_data = [value.x, value.y, value.z, value.w]
                kf.x, kf.y, kf.w, kf.flags = self.polar_from_quaternion(value)
            else:
                if self.track_type == "rotation_quaternion":
                    value = self.canonicalize(value, kf_type)
                    if not dst_track.reference_data:
                        dst_track.reference_data = [value.x, value.y, value.z, value.w]
                    value = self.quantaize(value, kf_type)
                    kf.w = value.w
                elif self.track_type == "location":
                    value = value * 100
                    if not dst_track.reference_data:
                        dst_track.reference_data = [value.x, value.y, value.z, 1.0]
                elif self.track_type == "scale":
                    if not dst_track.reference_data:
                        dst_track.reference_data = [value.x, value.y, value.z, 1.0]
                kf.x = value.x
                kf.y = value.y
                kf.z = value.z
            is_last = i + 1 >= len(frames_time)
            if is_last:
                # A zero duration is what ends the track. The engine walks
                # records by accumulating durations and stops on the first
                # zero, with no bound from len_data, so a last record that
                # carried a real duration would let it read past the track
                # and, for the last track in a file, past the buffer.
                duration = 0
            else:
                # Clamped to at least one: a zero here would terminate the
                # walk early and silently truncate the track, which is what
                # two keyframes sharing a frame number would otherwise
                # produce.
                duration = max(1, int(frames_time[i + 1] - frame))
                if duration_max is not None and duration > duration_max:
                    print(f"albam: keyframe gap of {duration} frames on bone "
                          f"{bone_index} exceeds what buffer type {kf_type} can "
                          f"store; clamped to {duration_max}")
                    duration = duration_max
            i += 1
            kf.duration = int(duration)
            stream = KaitaiStream(BytesIO(bytearray(kf.size_)))
            kf._check()
            kf._write(stream)
            dst_raw_data.extend(stream.to_byte_array())
        dst_track.data = bytes(dst_raw_data)
        self.encoded_frames.append(dst_track)

    def _check_buffer_type(self, kf_type):
        """Refuse a buffer type the channel's evaluator does not decode.

        Getting this wrong produces a file that loads and plays, with the
        affected bones simply frozen at zero - the evaluator falls through to
        a default rather than complaining - so it is worth failing loudly here
        instead.
        """
        if self.version not in (49, 51):
            return
        allowed = EVALUATOR_BUFFER_TYPES_51.get(self.track_type)
        if allowed is not None and kf_type not in allowed:
            raise ValueError(
                f"buffer type {kf_type} is not decoded for {self.track_type} "
                f"tracks; version 51 accepts {sorted(allowed)}"
            )

    def dequantaize(self, kf, key_type):
        dkf = Quaternion((0.0, 0.0, 0.0, 0.0))
        if key_type in (11, 12, 13):
            # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_{X,Y,Z}_32): one 14-bit
            # axis component plus 14-bit w. The remaining axes stay at 0 here
            # and take their values from vbottom in LMTKeyframeBounds.lerpq().
            bits = BOUNDED_KEY_BITS[key_type]
            for name in ("w", "x", "y", "z"):
                raw = getattr(kf, name, None)
                if raw is None:
                    continue
                if self.bounds:
                    value = self._bounded_fraction(raw, bits)
                else:
                    value = self.clip_and_divide(raw, qw=True)
                setattr(dkf, name, value)
        elif key_type == 7:
            # nMotion::MPARAM_POLAR3KEY_32 (T_POLAR3KEY_32).
            bits = BOUNDED_KEY_BITS[7]
            dkf.w = self._bounded_fraction(kf.w, bits)
            dkf.x = self._bounded_fraction(kf.x, bits)
            dkf.y = self._bounded_fraction(kf.y, bits)
            dkf.z = self._bounded_fraction(kf.z, bits)
        elif key_type in (14, 15):
            # nMotion::MPARAM_QUATKEY_48 (type 14) and MPARAM_QUATKEY_40
            # (type 15). Their word/byte-wise bit layout lives in the ksy
            # (quatized11_quat / quatized9_quat); the parser's instances put
            # the component integers back together. The engine's
            # fromQuat48/fromQuat40 helpers then use
            # (raw - 8) / (2 ** bits - 16) as the fraction of vrange, with
            # vbottom as the base, and normalize the result. The normalization
            # happens in decode_framedata once the bounds have been applied.
            bits = BOUNDED_KEY_BITS[key_type]
            for name in ("w", "x", "y", "z"):
                raw = getattr(kf, name, None)
                if raw is None:
                    continue
                if self.bounds:
                    value = self._bounded_fraction(raw, bits)
                else:
                    value = self.clip_and_divide(raw, bits=bits)
                setattr(dkf, name, value)
        elif key_type == 6:
            # nMotion::MPARAM_POLAR3KEY (T_POLAR3KEY): 4 signed 14-bit
            # components. The engine normalizes after this conversion.
            dkf.w = self.clip_and_divide(kf.w)
            dkf.x = self.clip_and_divide(kf.x)
            dkf.y = self.clip_and_divide(kf.y)
            dkf.z = self.clip_and_divide(kf.z)
        return dkf

    # LMTPolarFrame's constants, as its reader in the MaxScript
    # "MT Framework (LMT, MOD).ms" has them (LMTPolarFrame struct).
    POLAR_ANGLE_SCALE = 0.000011984317   # (pi/2) / 2**17, the 17-bit angles
    POLAR_W_SCALE = 0.0000019073523      # 2**-19, the 19-bit w

    @staticmethod
    def _polar_sine(value):
        """The script's polynomial for the polar angles.

        sin(v) on the [0, pi/2] an angle covers, to ~1e-8:
        v - 0.16652186 v^3 + 0.008199913 v^5 - 0.00016147594 v^7.
        """
        v2 = value * value
        return value * (1.0 + v2 * (-0.16652186 + v2 * (0.008199913 - v2 * 0.00016147594)))

    def dequantize_polar(self, frame):
        """An LMTPolarFrame record as a unit quaternion.

        Follows the MaxScript's LMTPolarFrame reader (which in turn mirrors the
        engine): the x and y fields are angles, z and w use the same angles
        shifted by a quarter turn, the 19-bit w field feeds the scalar part
        (scalar = 1 - W^2), and the three flag bits flip the sign of x, y, z.
        """
        x_angle = frame.x * self.POLAR_ANGLE_SCALE
        y_angle = frame.y * self.POLAR_ANGLE_SCALE
        vx = self._polar_sine(x_angle)
        vy = self._polar_sine(y_angle)
        vz = self._polar_sine(x_angle - math.pi / 2)
        vw = self._polar_sine(y_angle - math.pi / 2)
        w = 1.0 - (frame.w * self.POLAR_W_SCALE) ** 2
        sin_half = math.sqrt(max(0.0, 1.0 - w * w))
        qx = -(vx * vw * sin_half)
        qy = vy * sin_half
        qz = vz * vw * sin_half
        if frame.flags & 1:
            qx = -qx
        if frame.flags & 2:
            qy = -qy
        if frame.flags & 4:
            qz = -qz
        return Quaternion((w, qx, qy, qz))

    def polar_from_quaternion(self, value):
        """A rotation as LMTPolarFrame's fields: (x, y, w, flags).

        The inverse of dequantize_polar. The two angles come out of asin / atan2
        of the quaternion - the decoder's polynomial is sin to ~1e-8 - the 19-bit
        w from the scalar part (w = 1 - W^2, so the scalar is always >= 0 and a
        negative w is written negated first). Round-tripping a real DMC4 record
        through decode -> encode lands within 0.04 degrees.
        """
        w, x, y, z = value.w, value.x, value.y, value.z
        norm = math.sqrt(w * w + x * x + y * y + z * z)
        if norm:
            w, x, y, z = w / norm, x / norm, y / norm, z / norm
        if w < 0:
            w, x, y, z = -w, -x, -y, -z
        sin_half = math.sqrt(max(0.0, 1.0 - w * w))
        if sin_half < 1e-9:
            return 0, 0, 0, 0
        beta = math.asin(min(1.0, abs(y) / sin_half))
        cos_beta = math.cos(beta)
        if cos_beta < 1e-9:
            alpha = 0.0
        else:
            alpha = math.atan2(abs(x) / (sin_half * cos_beta),
                               abs(z) / (sin_half * cos_beta))
        x_field = min(131071, max(0, round(alpha / self.POLAR_ANGLE_SCALE)))
        y_field = min(131071, max(0, round(beta / self.POLAR_ANGLE_SCALE)))
        w_field = min(524287, max(0, round(math.sqrt(max(0.0, 1.0 - w)) / self.POLAR_W_SCALE)))
        flags = (1 if x < 0 else 0) | (2 if y < 0 else 0) | (4 if z < 0 else 0)
        return x_field, y_field, w_field, flags

    @staticmethod
    def _bounded_fraction(raw, bits):
        """The engine's quantized fraction: (raw - 8) / (2 ** bits - 16)."""
        return (raw - 8) / float((1 << bits) - 16)

    def canonicalize(self, kf, key_type):
        """The unit, w >= 0 form of a rotation, for buffer types that drop w.

        Two things have to hold for a rotation to survive a type that stores
        only x, y and z. restore_w() rebuilds w as a positive square root, so a
        quaternion stored with w < 0 decodes to a different rotation; negating
        all four components names the same rotation with w >= 0, which does
        survive. And that square root, 1 - x^2 - y^2 - z^2, is only the right w
        if x, y and z came from a unit quaternion - real files miss unit norm by
        a fraction, which is harmless in itself since scaling a quaternion does
        not change the rotation it names, but leaves restore_w solving for the
        wrong w. The error is worst where w is small, so a norm off by 4e-4
        comes back as a rotation off by degrees.

        Types that store w need neither: they keep whatever sign and scale they
        were given.
        """
        if key_type not in W_REBUILT_FROM_XYZ_TYPES:
            return kf
        if kf.magnitude:
            kf = kf.normalized()
        if kf.w >= 0:
            return kf
        return Quaternion((-kf.w, -kf.x, -kf.y, -kf.z))

    def restore_w(self, kf):
        # Always the positive root: see canonicalize(), which is what keeps
        # that from silently changing the rotation.
        #
        # Clamped at zero because the radicand can go slightly negative: a
        # quantized x/y/z whose components already sum past unit norm is
        # ordinary in real files (w near zero is where it shows up), and an
        # unclamped sqrt raises there - so albam could write a track it could
        # not read back. Zero is the limit the value is approaching anyway.
        w = math.sqrt(max(0.0, 1.0 - kf.x**2 - kf.y**2 - kf.z**2))
        frame = Quaternion((w, kf.x, kf.y, kf.z))
        return frame

    def to_quat(self, kf):
        return Quaternion((kf.w, kf.x, kf.y, kf.z))

    def to_vec3(self, kf, track_type, key_type):
        dkf = Vector((kf.x, kf.y, kf.z))
        if key_type == 4:
            dkf = dkf / 65535.0  # restore 16
        elif key_type == 5 and self.version == 67:
            dkf = dkf / 255.0  # restore 8
        if track_type == "location":
            dkf = dkf / 100
        return dkf

    def to_fraction(self, kf, key_type):
        """The 0..1 key a bounded track dequantizes by.

        nMotion::MPARAM_LINEARKEY_16/_8 and the other bounded key structs store
        the component as an unsigned field where 8 is zero and the range is
        2 ** bits - 16:

            fraction = (raw - 8) / (2 ** bits - 16)

        MOTION_PARAM_EX's bounds are applied to *that* fraction, in the file's
        units - not to the integer. Doing it the other way round (bounds on the
        raw key, then dividing by the range) turned a scale of 1.0 into 0.004
        on DMC4SE's player animations: the bones shrank to nothing and the
        skinned mesh ballooned around them.
        """
        bits = BOUNDED_KEY_BITS.get(key_type)
        if bits is None:
            divisor = 1.0
            offset = 0.0
        else:
            divisor = float((1 << bits) - 16)
            offset = 8.0
        return Vector(((kf.x - offset) / divisor,
                       (kf.y - offset) / divisor,
                       (kf.z - offset) / divisor))

    def quantaize(self, kf, type):
        qkf = QuantizedKey()
        if type == 6:
            qkf.w = self.unclip_and_multiply(kf.w)
            qkf.x = self.unclip_and_multiply(kf.x)
            qkf.y = self.unclip_and_multiply(kf.y)
            qkf.z = self.unclip_and_multiply(kf.z)
        else:
            return kf
        return qkf

    def clip_and_divide(self, num, qw=False, bits=14):
        """
        Restore a sign from an usigned int value and convert to float

        `bits` is the width the field was read with: 14 for the types that
        store a 14 bit component, 11 and 9 for types 14 and 15. The sign lives
        in the top half of the range and w counts double, so w keeps its sign
        without ever leaving [-1, 1].
        """
        RANGE_ALL = 2 ** bits
        RANGE_SPLIT = (2 ** (bits - 1)) - 1
        DIVIDER = (2 ** (bits - 2)) if not qw else (2 ** (bits - 1))
        if num > RANGE_SPLIT:
            num -= RANGE_ALL
        return num / DIVIDER

    def unclip_and_multiply(self, val, qw=False):
        RANGE_ALL = 2 ** 14
        # RANGE_SPLIT = 2 ** 13 - 1
        DIVIDER = 8192 if qw else 4096

        signed = int(round(val * DIVIDER))
        # Map negative signed back to unsigned storage representation
        if signed < 0:
            orig = signed + RANGE_ALL
        else:
            orig = signed
        # Clamp
        if orig < 0:
            orig = 0
        if orig > RANGE_ALL:
            orig = RANGE_ALL

        return int(orig)


class LMTKeyframeBounds:
    """nMotion::MOTION_PARAM_EX - the range a compressed track dequantizes by.

    `value = vbottom + fraction * vrange`, with fraction the normalized key
    (0..1 for the u16 key types, 0..1/255 for the u8 one). Was named after
    Crazy's 010 template (`addin`/`offset`) before the engine's own names came
    out of the DMC4SE PDB.
    """

    def __init__(self, bound):
        self.vrange = bound.vrange
        self.vbottom = bound.vbottom
        self.map = ["x", "y", "z", "w"]

    def lerp3(self, fraction):
        """fraction: imported vector keyframe"""
        # Returns only x, y, z (as point3)
        return Vector((
            self.vbottom[0] + fraction.x * self.vrange[0],
            self.vbottom[1] + fraction.y * self.vrange[1],
            self.vbottom[2] + fraction.z * self.vrange[2],
        ))

    def lerpq(self, fraction):
        """fraction: imported quaternion keyframe"""
        # Returns quaternion (x, y, z, w)
        return Quaternion((
            self.vbottom[3] + fraction.w * self.vrange[3],
            self.vbottom[0] + fraction.x * self.vrange[0],
            self.vbottom[1] + fraction.y * self.vrange[1],
            self.vbottom[2] + fraction.z * self.vrange[2],
        ))


def to_signed_32(value):
    """The same 32 bits, as a value Blender's signed IntProperty can hold."""
    return value - 0x100000000 if value > 0x7FFFFFFF else value


def to_unsigned_32(value):
    """Undo to_signed_32, for a field the format declares as u4."""
    return value + 0x100000000 if value < 0 else value


def quaternion_from_mt_float4(value):
    """A rotation held in MOTION_PARAM.value, as a Blender quaternion.

    `value` is an MtFloat4, and the format stores x, y, z then w - the same order
    the keyframe structs use, which is why the keyed path reads its fields
    straight through. A track with no key data keeps its rotation here instead,
    and those four floats have to be taken in that order: reading them as
    (w, y, z, x) twists every joint that never moves. On DMC4SE's pl000_01.lmt
    the one joint with a bind rotation of its own (anim id 152) lands 19 degrees
    from that bind read this way, 121 degrees away the other.
    """
    return Quaternion((value[3], value[0], value[1], value[2]))


# File space is Y up, Blender's armature is Z up. The swap matrix itself is
# shared with the mod import (mtfw/axes.py); a stored *joint rotation* has to be
# carried across too: with it, DMC4SE's pl000_01.lmt block 0 stands at a 5 degree
# spine tilt instead of 34, and pl000_04.lmt's at 3.5 instead of 46 - i.e. the
# character is upright in the poses the file says are upright. A rotation about
# the file's own up axis becomes a rotation about Blender's, and nothing else
# changes.
AXIS_FILE_TO_BLENDER = _AXIS_FILE_TO_BLENDER.to_quaternion()

# Every version stores the joint's local rotation in the file's Y-up axes.
# Version 51 got away with not conjugating while the bones were all the same
# vertical rest frame C (rest * basis gave world C*q and the deformation
# C*q*C^-1 came out right); the rest frame now comes from the joint's own
# matrix (identity on RE5), so the swap has to be applied to the rotation
# itself. Without it RE5's spine leans and the arm IK no longer reaches its
# goal (pl00action.lmt block 100, frame 1: goal 0.481 m from an elbow that
# main posed 0.268 m from it). DMC4's 49 is the same: with the swap left off
# pl000_01.lmt frame 2 leans the neck 0.26 m sideways and lifts a foot to
# z=0.61 instead of its ground height 0.11; with it the pose stands upright.
CONJUGATE_ROTATIONS_BY_VERSION = {67: True, 51: True, 49: True}


def file_rotation_to_blender(rotation, version):
    """A stored joint rotation, expressed in Blender's axes."""
    if not CONJUGATE_ROTATIONS_BY_VERSION.get(version, False):
        return rotation
    return AXIS_FILE_TO_BLENDER @ rotation @ AXIS_FILE_TO_BLENDER.inverted()


def blender_rotation_to_file(rotation, version):
    """The inverse of file_rotation_to_blender: an action's rotation, as stored.

    Both directions live here so a change to one cannot silently leave the other
    behind - which is exactly how the generated export ended up up to 158 degrees
    away from the file it was built from, while repacking stayed byte exact.
    """
    if not CONJUGATE_ROTATIONS_BY_VERSION.get(version, False):
        return rotation
    return AXIS_FILE_TO_BLENDER.inverted() @ rotation @ AXIS_FILE_TO_BLENDER
