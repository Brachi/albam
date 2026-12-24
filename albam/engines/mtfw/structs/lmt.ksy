meta:
  endian: le
  bit-endian: le
  file-extension: lmt
  id: lmt
  ks-version: '0.11'
  title: MTFramework animation format

params:
  - {id: app_id, type: str}  # TODO: enum

seq:
  - {id: id_magic, contents: [0x4c, 0x4d, 0x54, 0x00]}
  - {id: version, type: u2}
  - {id: num_block_offsets, type: u2}
  - {id: block_offsets, type: block_offset, repeat: expr, repeat-expr: num_block_offsets}

instances:
  use_64bit_ofs:
    value: _root.app_id == "umvc3"

types:
  block_offset:
    seq:
      - {id: offset, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
    instances:
      is_used:
        value: offset != 0
      lmt_ver:
        value: _parent.version
      block_header:
        pos: offset
        type:
          switch-on: lmt_ver
          cases:
            49: block_header51   # DMC4: the same MOTION_INFO / TRACK layout as 51
            51: block_header51
            67: block_header67
        if: is_used

  block_header51: # MOTION_INFO
    seq:
      - {id: ofs_frame, type: u4}
      - {id: num_tracks, type: u4}
      - {id: num_frames, type: u4}
      - {id: loop_frame, type: s4}
      - {id: init_position, type: f4, repeat: expr, repeat-expr: 3}
      - {id: filler, type: u4}
      - {id: init_quaterion, type: f4, repeat: expr, repeat-expr: 4}
      - {id: collision_events, type: event_collision}
      - {id: motion_sound_effects, type: motion_se}
    instances:
      tracks:
        {pos: ofs_frame, type: track51, repeat: expr, repeat-expr: num_tracks}

  block_header67: # nMotion::MOTION_INFO (64 bytes)
    seq:
      - {id: ofs_frame, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}  # param
      - {id: num_tracks, type: u4}     # param_num
      - {id: num_frames, type: u4}     # frame_num
      # Signed, and -1 is the "no loop" sentinel: 2510 of the shipped blocks
      # carry 0xffffffff, 1927 carry 0, the rest a frame number.
      - {id: loop_frame, type: s4}
      # Aligns the two vectors below to 16 bytes.
      - {id: unk_01, size: 12, if: _root.use_64bit_ofs}
      - {id: init_position, type: f4, repeat: expr, repeat-expr: 3}   # base_trans
      - {id: filler, type: u4}
      - {id: init_quaterion, type: f4, repeat: expr, repeat-expr: 4}  # base_quat
      - id: attr
        type: b16
        doc: MOTION_ATTRIBUTE (A_SCALE_GLOBAL=1, A_SCALE_INHERIT_WDIR=2, A_DIFF_MOTION=4, A_NON_COMPRESS=0x80)
      - id: kf_num
        type: b5
        doc: number of KEYFRAME_INFO blocks
      - id: seq_num
        type: b3
        doc: number of SEQUENCE_INFO blocks (the engine fixes up at most 4)
      - id: duplicate
        type: b3
        doc: DUPLICATE_FLAG (1 = motion, 2 = sequence, 4 = keyframe data shared with another motion)
      - {id: reserved, type: b5}
      # Aligns the two offsets below to 8 bytes.
      - {id: unk_02, size: 4, if: _root.use_64bit_ofs}
      - {id: ofs_sequence_infos, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
      - {id: ofs_keyframe_infos, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
      - id: padding
        type: u4
        doc: tail padding - MOTION_INFO is 0x40 bytes
      - {id: unk_04, type: f4, if: _root.use_64bit_ofs}
    instances:
      tracks:
        {pos: ofs_frame, type: track67, repeat: expr, repeat-expr: num_tracks}
      sequence_infos:
        {pos: ofs_sequence_infos, type: sequence_info, repeat: expr, repeat-expr: seq_num}
      key_infos:
        {pos: ofs_keyframe_infos, type: keyframe_info, repeat: expr, repeat-expr: kf_num}

  track51: # MOTION_PARAM
    seq:
      - {id: buffer_type, type: u1}
      - {id: usage, type: u1}
      - {id: joint_type, type: u1}
      - {id: idx_anim_map, type: u1}
      - {id: weight, type: f4}
      - {id: len_data, type: u4}
      - {id: ofs_data, type: u4}
      - {id: reference_data, type: f4, repeat: expr, repeat-expr: 4}
    instances:
      data:
        {pos: ofs_data, size: len_data}
  
  track67:
    seq:
      - {id: buffer_type, type: u1}
      - {id: usage, type: u1}
      - {id: joint_type, type: u1}
      - {id: idx_anim_map, type: u1}
      - {id: weight, type: f4}
      - {id: len_data, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
      - {id: ofs_data, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
      - {id: reference_data, type: f4, repeat: expr, repeat-expr: 4}
      - {id: ofs_bounds, type: {switch-on: _root.use_64bit_ofs, cases: {true: u8, false: u4, _: u4}}}
    instances:
      data:
        {pos: ofs_data, size: len_data}
      is_used:
        value: ofs_bounds != 0
      bounds:
        {pos: ofs_bounds, type: float_buffer, if: is_used}
       
  attr:
    seq:
      - {id: group, type: u4}
      - {id: frame, type: u4}
  
  seq_info_attr: # rMotion::SEQ_TRACK without the (runtime only) mpComment pointer
    seq:
      - id: index
        type: u2
        doc: event id / flag word (usually 0)
      - id: work
        type: u2
        doc: flag word (0x2000, 0xE000, 0xE020 ...)
      - id: frame
        type: u4
        doc: frame the event fires on - never past MOTION_INFO.frame_num


  float_buffer: # nMotion::MOTION_PARAM_EX (32 bytes) - dequantization range
    doc: |
      Reached through MOTION_PARAM.pparamex (track67.ofs_bounds). Compressed
      track types store their keys as integers and this struct holds the range
      that turns them back into floats:

          value = vbottom + key / keyMax * vrange

      (keyMax is 65535 for u16 keys and 255 for u8 keys.) Verified on the
      T_LINEARKEY_16 / T_LINEARKEY_8 translate streams of shipped files: they
      decode into smooth, plausible bone translations.
    seq:
      - {id: vrange, type: f4, repeat: expr, repeat-expr: 4}   # per component span
      - {id: vbottom, type: f4, repeat: expr, repeat-expr: 4}  # per component base
  
  sequence_info:
    seq:
      - {id: work, type: u2, repeat: expr, repeat-expr: 32}
      - {id: num_seq, type: u4}
      - {id: ofs_seq, type: u4}
    instances:
      attributes:
        {pos: ofs_seq, type: seq_info_attr, repeat: expr, repeat-expr: num_seq} # type is a placeholder for now
        
  keyframe_block: # nMotion::KEYINFO_U32 (16 bytes)
    doc: |
      Serialized order, verified against the 2306 keys of the shipped files:
        +0 u8  curve     KEY_CURVE (0 const, 1 linear, 2 hermite)
        +1 u2  frame     keyframe number (never past MOTION_INFO.frame_num)
        +3 u8  reserved  always 0xcd
        +4 f32 value     the key value
        +8 f32 param[2]  curve tangents / u16 params, depending on the key type
    seq:
      - id: curve
        type: u1
        doc: KEY_CURVE - 0 const, 1 linear, 2 hermite
      - id: frame
        type: u2
        doc: keyframe number
      - {id: reserved, type: u1}
      - {id: value, type: f4}
      - {id: param_f0, type: f4}
      - {id: param_f1, type: f4}
        
  keyframe_info: # nMotion::KEYFRAME_INFO (12 bytes)
    seq:
      - id: type
        type: b8
        doc: KEYFRAME_TYPE - 0 = S32, 1 = F32
      - id: attr
        type: b8
        doc: KEYFRAME_ATTR - bit0 = KF_ATTR_EXCURVE
      - id: work
        type: b16
        doc: runtime scratch value, 0 in files
      - {id: num_key, type: u4}
      - {id: ofs_seq, type: u4}
    instances:
      keyframe_blocks:
        {pos: ofs_seq, type: keyframe_block, repeat: expr, repeat-expr: num_key}
      
  event_collision:
    seq:
      - {id: event_id, type: u2, repeat: expr, repeat-expr: 32}
      - {id: num_events, type: u4}
      - {id: ofs_events, type: u4}
    instances:
      attributes:
        {pos: ofs_events, type: attr, repeat: expr, repeat-expr: num_events}
  
  motion_se:
    seq:
      - {id: event_id, type: u2, repeat: expr, repeat-expr: 32}
      - {id: num_events, type: u4}
      - {id: ofs_events, type: u4}
    instances:
      attributes:
        {pos: ofs_events, type: attr, repeat: expr, repeat-expr: num_events}
  
  
  vec3_frame12: # nMotion::MPARAM_VECTOR3 (T_VECTOR3)
    doc: |
      nMotion::MPARAM_VECTOR3 - the engine's T_VECTOR3 record (12 bytes).
      There is no frame field; getFrame() returns 1.0.
    seq:
      - {id: x, type: f4}
      - {id: y, type: f4}
      - {id: z, type: f4}
    instances:
      size_:
        value: 12
  
  vec3_frame16: # nMotion::MPARAM_LINEARKEY (T_LINEARKEY)
    doc: |
      nMotion::MPARAM_LINEARKEY - the engine's T_LINEARKEY record (16 bytes).
      x/y/z are float values and frame is the u32 key duration.
    seq:
      - {id: x, type: f4}
      - {id: y, type: f4}
      - {id: z, type: f4}
      - {id: duration, type: u4}
    instances:
      size_:
        value: 16
  
  quatized8_vec3: # nMotion::MPARAM_LINEARKEY_8 (T_LINEARKEY_8)
    doc: |
      nMotion::MPARAM_LINEARKEY_8 - the engine's T_LINEARKEY_8 record
      (4 bytes): three u8 components plus a u8 frame. Decode with
      vbottom + (raw - 8) / 240 * vrange.
    seq:
    - {id: x, type: u1}
    - {id: y, type: u1}
    - {id: z, type: u1}
    - {id: duration, type: u1}
    instances:
      size_:
        value: 4

  quatized16_vec3: # nMotion::MPARAM_LINEARKEY_16 (T_LINEARKEY_16)
    doc: |
      nMotion::MPARAM_LINEARKEY_16 - the engine's T_LINEARKEY_16 record
      (8 bytes): three u16 components plus a u16 frame. Decode with
      vbottom + (raw - 8) / 65520 * vrange.
    seq:
      - {id: x, type: u2}
      - {id: y, type: u2}
      - {id: z, type: u2}
      - {id: duration, type: u2}
    instances:
      size_:
        value: 8
        
  quat3_frame: # legacy v51 single-frame rotation, w rebuilt from x/y/z
    doc: |
      Legacy LMT v51 type-4 single-frame rotation: three floats (x, y, z);
      the engine rebuilds w from them. Not a DMC4SE v67 MPARAM record.
    seq:
     - {id: x, type: f4}
     - {id: y, type: f4}
     - {id: z, type: f4}
    instances:
      size_:
        value: 12
      
  quat_framev14: # nMotion::MPARAM_POLAR3KEY (T_POLAR3KEY)
    doc: |
      nMotion::MPARAM_POLAR3KEY - the engine's T_POLAR3KEY record (8 bytes).
      Four signed 14-bit two's-complement components (w low, then z, y, x)
      plus an 8-bit frame. The decoder normalizes the quaternion. Despite
      the PDB name this is not a polar-angle representation in DMC4SE/REV2.
    seq:
      - {id: w, type: b14}
      - {id: z, type: b14}
      - {id: y, type: b14}
      - {id: x, type: b14}
      - {id: duration, type: b8}
    instances:
      size_:
        value: 8
     
  quatized32_quat: # nMotion::MPARAM_POLAR3KEY_32 (T_POLAR3KEY_32)
    doc: |
      nMotion::MPARAM_POLAR3KEY_32 - the engine's T_POLAR3KEY_32 record
      (4 bytes). Despite the "polar" PDB name, the decoder reads four
      7-bit components (w low, then z, y, x) plus a 4-bit frame, and
      normalizes the quaternion.
    seq:
      - {id: w, type: b7}
      - {id: z, type: b7}
      - {id: y, type: b7}
      - {id: x, type: b7}
      - {id: duration, type: b4}
    instances:
      size_:
        value: 4

  xw_quat: # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_X_32)
    doc: |
      nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_X_32 record
      (4 bytes): value:14 (the x component), w:14, frame:4. The y/z
      components come from MOTION_PARAM_EX.vbottom, then the quaternion
      is normalized.
    seq:
      - {id: x, type: b14}
      - {id: w, type: b14}
      - {id: duration, type: b4}
    instances:
      size_:
        value: 4
    
  yw_quat: # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_Y_32)
    doc: |
      nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_Y_32 record
      (4 bytes): value:14 (the y component), w:14, frame:4.
    seq:
      - {id: y, type: b14}
      - {id: w, type: b14}
      - {id: duration, type: b4}
    instances:
      size_:
        value: 4
  
  zw_quat: # nMotion::MPARAM_QUNIAXIAL_32 (T_QAXIS_Z_32)
    doc: |
      nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_Z_32 record
      (4 bytes): value:14 (the z component), w:14, frame:4.
    seq:
      - {id: z, type: b14}
      - {id: w, type: b14}
      - {id: duration, type: b4}
    instances:
      size_:
        value: 4
    
  quatized11_quat: # nMotion::MPARAM_QUATKEY_48 (T_QUATKEY_48)
    doc: |
      nMotion::MPARAM_QUATKEY_48 - the engine's T_QUATKEY_48 record
      (6 bytes, three u16 words). The components are packed word-wise,
      not as a contiguous bit stream: the high bits of a split component
      are in the earlier word and its low bits are in the next one, as in
      the PDB bitfields x0:11, y0:5, y1:6, z0:10, z1:1, w0:11, frame:4.

          word0 = x | ((y >> 6) << 11)
          word1 = (y & 0x3f) | ((z >> 1) << 6)
          word2 = (z & 1) | (w << 1) | (frame << 12)

      so x = x0, y = (y0 << 6) | y1, z = (z0 << 1) | z1 and w = w0.
      The engine dequantizes each component with
      (raw - 8) / 2032 * vrange + vbottom and normalizes the quaternion.
    seq:
      - {id: word0, type: u2}
      - {id: word1, type: u2}
      - {id: word2, type: u2}
    instances:
      x: {value: 'word0 & 0x7ff'}
      y: {value: '((word0 >> 11) << 6) | (word1 & 0x3f)'}
      z: {value: '((word1 >> 6) << 1) | (word2 & 1)'}
      w: {value: '(word2 >> 1) & 0x7ff'}
      duration: {value: 'word2 >> 12'}
      size_:
        value: 6
  
  quatized9_quat: # nMotion::MPARAM_QUATKEY_40 (T_QUATKEY_40)
    doc: |
      nMotion::MPARAM_QUATKEY_40 - the engine's T_QUATKEY_40 record
      (5 bytes). MSVC packs its unsigned-char bitfields in 1-byte units
      as x0:8, x1:1, y0:7, y1:2, z0:6, z1:3, w0:5, w1:4, frame:4.
      The fields are split with the high bits first:

          byte0 = x >> 1
          byte1 = (x & 1) | ((y >> 2) << 1)
          byte2 = (y & 3) | ((z >> 3) << 2)
          byte3 = (z & 7) | ((w >> 4) << 3)
          byte4 = (w & 0xF) | (frame << 4)

      so x = (x0 << 1) | x1, y = (y0 << 2) | y1,
      z = (z0 << 3) | z1 and w = (w0 << 4) | w1. All 40 bits are used,
      including z bit 3 and w bits 4-5. The engine dequantizes with
      (raw - 8) / 496 * vrange + vbottom and normalizes the quaternion.
    seq:
      - {id: b0, type: u1}
      - {id: b1, type: u1}
      - {id: b2, type: u1}
      - {id: b3, type: u1}
      - {id: b4, type: u1}
    instances:
      x: {value: '(b0 << 1) | (b1 & 1)'}
      y: {value: '((b1 >> 1) << 2) | (b2 & 3)'}
      z: {value: '((b2 >> 2) << 3) | (b3 & 7)'}
      w: {value: '((b3 >> 3) << 4) | (b4 & 0xf)'}
      duration: {value: 'b4 >> 4'}
      size_:
        value: 5
 
      
  polar_frame: # legacy polar key; DMC4SE/REV2 type 6 is quat_framev14
    doc: |
      Legacy 17/17/19-bit polar representation plus flags and duration.
      DMC4SE and REV2 do not use this shape for T_POLAR3KEY; their type 6
      is quat_framev14.
    seq:
      - {id: x, type: b17}
      - {id: y, type: b17}
      - {id: w, type: b19}
      - {id: flags, type: b3}
      - {id: duration, type: b8}
    instances:
      size_:
        value: 8
  
  vec3:
    seq:
      - {id: x, type: f4}
      - {id: y, type: f4}
      - {id: z, type: f4}
      
  vec4: # nMotion::MPARAM_QUATERNION4 (T_QUATERNION4)
    doc: |
      nMotion::MPARAM_QUATERNION4 - the engine's T_QUATERNION4 record
      (16 bytes, x/y/z/w floats); getFrame() returns 1.0.
    seq:
      - {id: x, type: f4}
      - {id: y, type: f4}
      - {id: z, type: f4}
      - {id: w, type: f4}
