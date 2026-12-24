# This is a generated file! Please edit source .ksy file and use kaitai-struct-compiler to rebuild
# type: ignore

import kaitaistruct
from kaitaistruct import ReadWriteKaitaiStruct, KaitaiStream, BytesIO


if getattr(kaitaistruct, 'API_VERSION', (0, 9)) < (0, 11):
    raise Exception("Incompatible Kaitai Struct Python API: 0.11 or later is required, but you have %s" % (kaitaistruct.__version__))

class Lmt(ReadWriteKaitaiStruct):
    def __init__(self, app_id, _io=None, _parent=None, _root=None):
        super(Lmt, self).__init__(_io)
        self._parent = _parent
        self._root = _root or self
        self.app_id = app_id

    def _read(self):
        self.id_magic = self._io.read_bytes(4)
        if not self.id_magic == b"\x4C\x4D\x54\x00":
            raise kaitaistruct.ValidationNotEqualError(b"\x4C\x4D\x54\x00", self.id_magic, self._io, u"/seq/0")
        self.version = self._io.read_u2le()
        self.num_block_offsets = self._io.read_u2le()
        self.block_offsets = []
        for i in range(self.num_block_offsets):
            _t_block_offsets = Lmt.BlockOffset(self._io, self, self._root)
            try:
                _t_block_offsets._read()
            finally:
                self.block_offsets.append(_t_block_offsets)

        self._dirty = False


    def _fetch_instances(self):
        pass
        for i in range(len(self.block_offsets)):
            pass
            self.block_offsets[i]._fetch_instances()



    def _write__seq(self, io=None):
        super(Lmt, self)._write__seq(io)
        self._io.write_bytes(self.id_magic)
        self._io.write_u2le(self.version)
        self._io.write_u2le(self.num_block_offsets)
        for i in range(len(self.block_offsets)):
            pass
            self.block_offsets[i]._write__seq(self._io)



    def _check(self):
        if len(self.id_magic) != 4:
            raise kaitaistruct.ConsistencyError(u"id_magic", 4, len(self.id_magic))
        if not self.id_magic == b"\x4C\x4D\x54\x00":
            raise kaitaistruct.ValidationNotEqualError(b"\x4C\x4D\x54\x00", self.id_magic, None, u"/seq/0")
        if len(self.block_offsets) != self.num_block_offsets:
            raise kaitaistruct.ConsistencyError(u"block_offsets", self.num_block_offsets, len(self.block_offsets))
        for i in range(len(self.block_offsets)):
            pass
            if self.block_offsets[i]._root != self._root:
                raise kaitaistruct.ConsistencyError(u"block_offsets", self._root, self.block_offsets[i]._root)
            if self.block_offsets[i]._parent != self:
                raise kaitaistruct.ConsistencyError(u"block_offsets", self, self.block_offsets[i]._parent)

        self._dirty = False

    class Attr(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Attr, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.group = self._io.read_u4le()
            self.frame = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Attr, self)._write__seq(io)
            self._io.write_u4le(self.group)
            self._io.write_u4le(self.frame)


        def _check(self):
            self._dirty = False


    class BlockHeader51(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.BlockHeader51, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_tracks = False
            self.tracks__enabled = True

        def _read(self):
            self.ofs_frame = self._io.read_u4le()
            self.num_tracks = self._io.read_u4le()
            self.num_frames = self._io.read_u4le()
            self.loop_frame = self._io.read_s4le()
            self.init_position = []
            for i in range(3):
                self.init_position.append(self._io.read_f4le())

            self.filler = self._io.read_u4le()
            self.init_quaterion = []
            for i in range(4):
                self.init_quaterion.append(self._io.read_f4le())

            self.collision_events = Lmt.EventCollision(self._io, self, self._root)
            self.collision_events._read()
            self.motion_sound_effects = Lmt.MotionSe(self._io, self, self._root)
            self.motion_sound_effects._read()
            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.init_position)):
                pass

            for i in range(len(self.init_quaterion)):
                pass

            self.collision_events._fetch_instances()
            self.motion_sound_effects._fetch_instances()
            _ = self.tracks
            if hasattr(self, '_m_tracks'):
                pass
                for i in range(len(self._m_tracks)):
                    pass
                    self._m_tracks[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.BlockHeader51, self)._write__seq(io)
            self._should_write_tracks = self.tracks__enabled
            self._io.write_u4le(self.ofs_frame)
            self._io.write_u4le(self.num_tracks)
            self._io.write_u4le(self.num_frames)
            self._io.write_s4le(self.loop_frame)
            for i in range(len(self.init_position)):
                pass
                self._io.write_f4le(self.init_position[i])

            self._io.write_u4le(self.filler)
            for i in range(len(self.init_quaterion)):
                pass
                self._io.write_f4le(self.init_quaterion[i])

            self.collision_events._write__seq(self._io)
            self.motion_sound_effects._write__seq(self._io)


        def _check(self):
            if len(self.init_position) != 3:
                raise kaitaistruct.ConsistencyError(u"init_position", 3, len(self.init_position))
            for i in range(len(self.init_position)):
                pass

            if len(self.init_quaterion) != 4:
                raise kaitaistruct.ConsistencyError(u"init_quaterion", 4, len(self.init_quaterion))
            for i in range(len(self.init_quaterion)):
                pass

            if self.collision_events._root != self._root:
                raise kaitaistruct.ConsistencyError(u"collision_events", self._root, self.collision_events._root)
            if self.collision_events._parent != self:
                raise kaitaistruct.ConsistencyError(u"collision_events", self, self.collision_events._parent)
            if self.motion_sound_effects._root != self._root:
                raise kaitaistruct.ConsistencyError(u"motion_sound_effects", self._root, self.motion_sound_effects._root)
            if self.motion_sound_effects._parent != self:
                raise kaitaistruct.ConsistencyError(u"motion_sound_effects", self, self.motion_sound_effects._parent)
            if self.tracks__enabled:
                pass
                if len(self._m_tracks) != self.num_tracks:
                    raise kaitaistruct.ConsistencyError(u"tracks", self.num_tracks, len(self._m_tracks))
                for i in range(len(self._m_tracks)):
                    pass
                    if self._m_tracks[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"tracks", self._root, self._m_tracks[i]._root)
                    if self._m_tracks[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"tracks", self, self._m_tracks[i]._parent)


            self._dirty = False

        @property
        def tracks(self):
            if self._should_write_tracks:
                self._write_tracks()
            if hasattr(self, '_m_tracks'):
                return self._m_tracks

            if not self.tracks__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_frame)
            self._m_tracks = []
            for i in range(self.num_tracks):
                _t__m_tracks = Lmt.Track51(self._io, self, self._root)
                try:
                    _t__m_tracks._read()
                finally:
                    self._m_tracks.append(_t__m_tracks)

            self._io.seek(_pos)
            return getattr(self, '_m_tracks', None)

        @tracks.setter
        def tracks(self, v):
            self._dirty = True
            self._m_tracks = v

        def _write_tracks(self):
            self._should_write_tracks = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_frame)
            for i in range(len(self._m_tracks)):
                pass
                self._m_tracks[i]._write__seq(self._io)

            self._io.seek(_pos)


    class BlockHeader67(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.BlockHeader67, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_key_infos = False
            self.key_infos__enabled = True
            self._should_write_sequence_infos = False
            self.sequence_infos__enabled = True
            self._should_write_tracks = False
            self.tracks__enabled = True

        def _read(self):
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.ofs_frame = self._io.read_u4le()
            elif _on == True:
                pass
                self.ofs_frame = self._io.read_u8le()
            else:
                pass
                self.ofs_frame = self._io.read_u4le()
            self.num_tracks = self._io.read_u4le()
            self.num_frames = self._io.read_u4le()
            self.loop_frame = self._io.read_s4le()
            if self._root.use_64bit_ofs:
                pass
                self.unk_01 = self._io.read_bytes(12)

            self.init_position = []
            for i in range(3):
                self.init_position.append(self._io.read_f4le())

            self.filler = self._io.read_u4le()
            self.init_quaterion = []
            for i in range(4):
                self.init_quaterion.append(self._io.read_f4le())

            self.attr = self._io.read_bits_int_le(16)
            self.kf_num = self._io.read_bits_int_le(5)
            self.seq_num = self._io.read_bits_int_le(3)
            self.duplicate = self._io.read_bits_int_le(3)
            self.reserved = self._io.read_bits_int_le(5)
            if self._root.use_64bit_ofs:
                pass
                self.unk_02 = self._io.read_bytes(4)

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.ofs_sequence_infos = self._io.read_u4le()
            elif _on == True:
                pass
                self.ofs_sequence_infos = self._io.read_u8le()
            else:
                pass
                self.ofs_sequence_infos = self._io.read_u4le()
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.ofs_keyframe_infos = self._io.read_u4le()
            elif _on == True:
                pass
                self.ofs_keyframe_infos = self._io.read_u8le()
            else:
                pass
                self.ofs_keyframe_infos = self._io.read_u4le()
            self.padding = self._io.read_u4le()
            if self._root.use_64bit_ofs:
                pass
                self.unk_04 = self._io.read_f4le()

            self._dirty = False


        def _fetch_instances(self):
            pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self._root.use_64bit_ofs:
                pass

            for i in range(len(self.init_position)):
                pass

            for i in range(len(self.init_quaterion)):
                pass

            if self._root.use_64bit_ofs:
                pass

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self._root.use_64bit_ofs:
                pass

            _ = self.key_infos
            if hasattr(self, '_m_key_infos'):
                pass
                for i in range(len(self._m_key_infos)):
                    pass
                    self._m_key_infos[i]._fetch_instances()


            _ = self.sequence_infos
            if hasattr(self, '_m_sequence_infos'):
                pass
                for i in range(len(self._m_sequence_infos)):
                    pass
                    self._m_sequence_infos[i]._fetch_instances()


            _ = self.tracks
            if hasattr(self, '_m_tracks'):
                pass
                for i in range(len(self._m_tracks)):
                    pass
                    self._m_tracks[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.BlockHeader67, self)._write__seq(io)
            self._should_write_key_infos = self.key_infos__enabled
            self._should_write_sequence_infos = self.sequence_infos__enabled
            self._should_write_tracks = self.tracks__enabled
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.ofs_frame)
            elif _on == True:
                pass
                self._io.write_u8le(self.ofs_frame)
            else:
                pass
                self._io.write_u4le(self.ofs_frame)
            self._io.write_u4le(self.num_tracks)
            self._io.write_u4le(self.num_frames)
            self._io.write_s4le(self.loop_frame)
            if self._root.use_64bit_ofs:
                pass
                self._io.write_bytes(self.unk_01)

            for i in range(len(self.init_position)):
                pass
                self._io.write_f4le(self.init_position[i])

            self._io.write_u4le(self.filler)
            for i in range(len(self.init_quaterion)):
                pass
                self._io.write_f4le(self.init_quaterion[i])

            self._io.write_bits_int_le(16, self.attr)
            self._io.write_bits_int_le(5, self.kf_num)
            self._io.write_bits_int_le(3, self.seq_num)
            self._io.write_bits_int_le(3, self.duplicate)
            self._io.write_bits_int_le(5, self.reserved)
            if self._root.use_64bit_ofs:
                pass
                self._io.write_bytes(self.unk_02)

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.ofs_sequence_infos)
            elif _on == True:
                pass
                self._io.write_u8le(self.ofs_sequence_infos)
            else:
                pass
                self._io.write_u4le(self.ofs_sequence_infos)
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.ofs_keyframe_infos)
            elif _on == True:
                pass
                self._io.write_u8le(self.ofs_keyframe_infos)
            else:
                pass
                self._io.write_u4le(self.ofs_keyframe_infos)
            self._io.write_u4le(self.padding)
            if self._root.use_64bit_ofs:
                pass
                self._io.write_f4le(self.unk_04)



        def _check(self):
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self._root.use_64bit_ofs:
                pass
                if len(self.unk_01) != 12:
                    raise kaitaistruct.ConsistencyError(u"unk_01", 12, len(self.unk_01))

            if len(self.init_position) != 3:
                raise kaitaistruct.ConsistencyError(u"init_position", 3, len(self.init_position))
            for i in range(len(self.init_position)):
                pass

            if len(self.init_quaterion) != 4:
                raise kaitaistruct.ConsistencyError(u"init_quaterion", 4, len(self.init_quaterion))
            for i in range(len(self.init_quaterion)):
                pass

            if self._root.use_64bit_ofs:
                pass
                if len(self.unk_02) != 4:
                    raise kaitaistruct.ConsistencyError(u"unk_02", 4, len(self.unk_02))

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self._root.use_64bit_ofs:
                pass

            if self.key_infos__enabled:
                pass
                if len(self._m_key_infos) != self.kf_num:
                    raise kaitaistruct.ConsistencyError(u"key_infos", self.kf_num, len(self._m_key_infos))
                for i in range(len(self._m_key_infos)):
                    pass
                    if self._m_key_infos[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"key_infos", self._root, self._m_key_infos[i]._root)
                    if self._m_key_infos[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"key_infos", self, self._m_key_infos[i]._parent)


            if self.sequence_infos__enabled:
                pass
                if len(self._m_sequence_infos) != self.seq_num:
                    raise kaitaistruct.ConsistencyError(u"sequence_infos", self.seq_num, len(self._m_sequence_infos))
                for i in range(len(self._m_sequence_infos)):
                    pass
                    if self._m_sequence_infos[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"sequence_infos", self._root, self._m_sequence_infos[i]._root)
                    if self._m_sequence_infos[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"sequence_infos", self, self._m_sequence_infos[i]._parent)


            if self.tracks__enabled:
                pass
                if len(self._m_tracks) != self.num_tracks:
                    raise kaitaistruct.ConsistencyError(u"tracks", self.num_tracks, len(self._m_tracks))
                for i in range(len(self._m_tracks)):
                    pass
                    if self._m_tracks[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"tracks", self._root, self._m_tracks[i]._root)
                    if self._m_tracks[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"tracks", self, self._m_tracks[i]._parent)


            self._dirty = False

        @property
        def key_infos(self):
            if self._should_write_key_infos:
                self._write_key_infos()
            if hasattr(self, '_m_key_infos'):
                return self._m_key_infos

            if not self.key_infos__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_keyframe_infos)
            self._m_key_infos = []
            for i in range(self.kf_num):
                _t__m_key_infos = Lmt.KeyframeInfo(self._io, self, self._root)
                try:
                    _t__m_key_infos._read()
                finally:
                    self._m_key_infos.append(_t__m_key_infos)

            self._io.seek(_pos)
            return getattr(self, '_m_key_infos', None)

        @key_infos.setter
        def key_infos(self, v):
            self._dirty = True
            self._m_key_infos = v

        def _write_key_infos(self):
            self._should_write_key_infos = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_keyframe_infos)
            for i in range(len(self._m_key_infos)):
                pass
                self._m_key_infos[i]._write__seq(self._io)

            self._io.seek(_pos)

        @property
        def sequence_infos(self):
            if self._should_write_sequence_infos:
                self._write_sequence_infos()
            if hasattr(self, '_m_sequence_infos'):
                return self._m_sequence_infos

            if not self.sequence_infos__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_sequence_infos)
            self._m_sequence_infos = []
            for i in range(self.seq_num):
                _t__m_sequence_infos = Lmt.SequenceInfo(self._io, self, self._root)
                try:
                    _t__m_sequence_infos._read()
                finally:
                    self._m_sequence_infos.append(_t__m_sequence_infos)

            self._io.seek(_pos)
            return getattr(self, '_m_sequence_infos', None)

        @sequence_infos.setter
        def sequence_infos(self, v):
            self._dirty = True
            self._m_sequence_infos = v

        def _write_sequence_infos(self):
            self._should_write_sequence_infos = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_sequence_infos)
            for i in range(len(self._m_sequence_infos)):
                pass
                self._m_sequence_infos[i]._write__seq(self._io)

            self._io.seek(_pos)

        @property
        def tracks(self):
            if self._should_write_tracks:
                self._write_tracks()
            if hasattr(self, '_m_tracks'):
                return self._m_tracks

            if not self.tracks__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_frame)
            self._m_tracks = []
            for i in range(self.num_tracks):
                _t__m_tracks = Lmt.Track67(self._io, self, self._root)
                try:
                    _t__m_tracks._read()
                finally:
                    self._m_tracks.append(_t__m_tracks)

            self._io.seek(_pos)
            return getattr(self, '_m_tracks', None)

        @tracks.setter
        def tracks(self, v):
            self._dirty = True
            self._m_tracks = v

        def _write_tracks(self):
            self._should_write_tracks = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_frame)
            for i in range(len(self._m_tracks)):
                pass
                self._m_tracks[i]._write__seq(self._io)

            self._io.seek(_pos)


    class BlockOffset(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.BlockOffset, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_block_header = False
            self.block_header__enabled = True

        def _read(self):
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.offset = self._io.read_u4le()
            elif _on == True:
                pass
                self.offset = self._io.read_u8le()
            else:
                pass
                self.offset = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _ = self.block_header
            if hasattr(self, '_m_block_header'):
                pass
                _on = self.lmt_ver
                if _on == 49:
                    pass
                    self._m_block_header._fetch_instances()
                elif _on == 51:
                    pass
                    self._m_block_header._fetch_instances()
                elif _on == 67:
                    pass
                    self._m_block_header._fetch_instances()



        def _write__seq(self, io=None):
            super(Lmt.BlockOffset, self)._write__seq(io)
            self._should_write_block_header = self.block_header__enabled
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.offset)
            elif _on == True:
                pass
                self._io.write_u8le(self.offset)
            else:
                pass
                self._io.write_u4le(self.offset)


        def _check(self):
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self.block_header__enabled:
                pass
                if self.is_used:
                    pass
                    _on = self.lmt_ver
                    if _on == 49:
                        pass
                        if self._m_block_header._root != self._root:
                            raise kaitaistruct.ConsistencyError(u"block_header", self._root, self._m_block_header._root)
                        if self._m_block_header._parent != self:
                            raise kaitaistruct.ConsistencyError(u"block_header", self, self._m_block_header._parent)
                    elif _on == 51:
                        pass
                        if self._m_block_header._root != self._root:
                            raise kaitaistruct.ConsistencyError(u"block_header", self._root, self._m_block_header._root)
                        if self._m_block_header._parent != self:
                            raise kaitaistruct.ConsistencyError(u"block_header", self, self._m_block_header._parent)
                    elif _on == 67:
                        pass
                        if self._m_block_header._root != self._root:
                            raise kaitaistruct.ConsistencyError(u"block_header", self._root, self._m_block_header._root)
                        if self._m_block_header._parent != self:
                            raise kaitaistruct.ConsistencyError(u"block_header", self, self._m_block_header._parent)


            self._dirty = False

        @property
        def block_header(self):
            if self._should_write_block_header:
                self._write_block_header()
            if hasattr(self, '_m_block_header'):
                return self._m_block_header

            if not self.block_header__enabled:
                return None

            if self.is_used:
                pass
                _pos = self._io.pos()
                self._io.seek(self.offset)
                _on = self.lmt_ver
                if _on == 49:
                    pass
                    self._m_block_header = Lmt.BlockHeader51(self._io, self, self._root)
                    self._m_block_header._read()
                elif _on == 51:
                    pass
                    self._m_block_header = Lmt.BlockHeader51(self._io, self, self._root)
                    self._m_block_header._read()
                elif _on == 67:
                    pass
                    self._m_block_header = Lmt.BlockHeader67(self._io, self, self._root)
                    self._m_block_header._read()
                self._io.seek(_pos)

            return getattr(self, '_m_block_header', None)

        @block_header.setter
        def block_header(self, v):
            self._dirty = True
            self._m_block_header = v

        def _write_block_header(self):
            self._should_write_block_header = False
            if self.is_used:
                pass
                _pos = self._io.pos()
                self._io.seek(self.offset)
                _on = self.lmt_ver
                if _on == 49:
                    pass
                    self._m_block_header._write__seq(self._io)
                elif _on == 51:
                    pass
                    self._m_block_header._write__seq(self._io)
                elif _on == 67:
                    pass
                    self._m_block_header._write__seq(self._io)
                self._io.seek(_pos)


        @property
        def is_used(self):
            if hasattr(self, '_m_is_used'):
                return self._m_is_used

            self._m_is_used = self.offset != 0
            return getattr(self, '_m_is_used', None)

        def _invalidate_is_used(self):
            del self._m_is_used
        @property
        def lmt_ver(self):
            if hasattr(self, '_m_lmt_ver'):
                return self._m_lmt_ver

            self._m_lmt_ver = self._parent.version
            return getattr(self, '_m_lmt_ver', None)

        def _invalidate_lmt_ver(self):
            del self._m_lmt_ver

    class EventCollision(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.EventCollision, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_attributes = False
            self.attributes__enabled = True

        def _read(self):
            self.event_id = []
            for i in range(32):
                self.event_id.append(self._io.read_u2le())

            self.num_events = self._io.read_u4le()
            self.ofs_events = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.event_id)):
                pass

            _ = self.attributes
            if hasattr(self, '_m_attributes'):
                pass
                for i in range(len(self._m_attributes)):
                    pass
                    self._m_attributes[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.EventCollision, self)._write__seq(io)
            self._should_write_attributes = self.attributes__enabled
            for i in range(len(self.event_id)):
                pass
                self._io.write_u2le(self.event_id[i])

            self._io.write_u4le(self.num_events)
            self._io.write_u4le(self.ofs_events)


        def _check(self):
            if len(self.event_id) != 32:
                raise kaitaistruct.ConsistencyError(u"event_id", 32, len(self.event_id))
            for i in range(len(self.event_id)):
                pass

            if self.attributes__enabled:
                pass
                if len(self._m_attributes) != self.num_events:
                    raise kaitaistruct.ConsistencyError(u"attributes", self.num_events, len(self._m_attributes))
                for i in range(len(self._m_attributes)):
                    pass
                    if self._m_attributes[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"attributes", self._root, self._m_attributes[i]._root)
                    if self._m_attributes[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"attributes", self, self._m_attributes[i]._parent)


            self._dirty = False

        @property
        def attributes(self):
            if self._should_write_attributes:
                self._write_attributes()
            if hasattr(self, '_m_attributes'):
                return self._m_attributes

            if not self.attributes__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_events)
            self._m_attributes = []
            for i in range(self.num_events):
                _t__m_attributes = Lmt.Attr(self._io, self, self._root)
                try:
                    _t__m_attributes._read()
                finally:
                    self._m_attributes.append(_t__m_attributes)

            self._io.seek(_pos)
            return getattr(self, '_m_attributes', None)

        @attributes.setter
        def attributes(self, v):
            self._dirty = True
            self._m_attributes = v

        def _write_attributes(self):
            self._should_write_attributes = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_events)
            for i in range(len(self._m_attributes)):
                pass
                self._m_attributes[i]._write__seq(self._io)

            self._io.seek(_pos)


    class FloatBuffer(ReadWriteKaitaiStruct):
        """Reached through MOTION_PARAM.pparamex (track67.ofs_bounds). Compressed
        track types store their keys as integers and this struct holds the range
        that turns them back into floats:
        
            value = vbottom + key / keyMax * vrange
        
        (keyMax is 65535 for u16 keys and 255 for u8 keys.) Verified on the
        T_LINEARKEY_16 / T_LINEARKEY_8 translate streams of shipped files: they
        decode into smooth, plausible bone translations.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.FloatBuffer, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.vrange = []
            for i in range(4):
                self.vrange.append(self._io.read_f4le())

            self.vbottom = []
            for i in range(4):
                self.vbottom.append(self._io.read_f4le())

            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.vrange)):
                pass

            for i in range(len(self.vbottom)):
                pass



        def _write__seq(self, io=None):
            super(Lmt.FloatBuffer, self)._write__seq(io)
            for i in range(len(self.vrange)):
                pass
                self._io.write_f4le(self.vrange[i])

            for i in range(len(self.vbottom)):
                pass
                self._io.write_f4le(self.vbottom[i])



        def _check(self):
            if len(self.vrange) != 4:
                raise kaitaistruct.ConsistencyError(u"vrange", 4, len(self.vrange))
            for i in range(len(self.vrange)):
                pass

            if len(self.vbottom) != 4:
                raise kaitaistruct.ConsistencyError(u"vbottom", 4, len(self.vbottom))
            for i in range(len(self.vbottom)):
                pass

            self._dirty = False


    class KeyframeBlock(ReadWriteKaitaiStruct):
        """Serialized order, verified against the 2306 keys of the shipped files:
          +0 u8  curve     KEY_CURVE (0 const, 1 linear, 2 hermite)
          +1 u2  frame     keyframe number (never past MOTION_INFO.frame_num)
          +3 u8  reserved  always 0xcd
          +4 f32 value     the key value
          +8 f32 param[2]  curve tangents / u16 params, depending on the key type
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.KeyframeBlock, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.curve = self._io.read_u1()
            self.frame = self._io.read_u2le()
            self.reserved = self._io.read_u1()
            self.value = self._io.read_f4le()
            self.param_f0 = self._io.read_f4le()
            self.param_f1 = self._io.read_f4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.KeyframeBlock, self)._write__seq(io)
            self._io.write_u1(self.curve)
            self._io.write_u2le(self.frame)
            self._io.write_u1(self.reserved)
            self._io.write_f4le(self.value)
            self._io.write_f4le(self.param_f0)
            self._io.write_f4le(self.param_f1)


        def _check(self):
            self._dirty = False


    class KeyframeInfo(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.KeyframeInfo, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_keyframe_blocks = False
            self.keyframe_blocks__enabled = True

        def _read(self):
            self.type = self._io.read_bits_int_le(8)
            self.attr = self._io.read_bits_int_le(8)
            self.work = self._io.read_bits_int_le(16)
            self.num_key = self._io.read_u4le()
            self.ofs_seq = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            _ = self.keyframe_blocks
            if hasattr(self, '_m_keyframe_blocks'):
                pass
                for i in range(len(self._m_keyframe_blocks)):
                    pass
                    self._m_keyframe_blocks[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.KeyframeInfo, self)._write__seq(io)
            self._should_write_keyframe_blocks = self.keyframe_blocks__enabled
            self._io.write_bits_int_le(8, self.type)
            self._io.write_bits_int_le(8, self.attr)
            self._io.write_bits_int_le(16, self.work)
            self._io.write_u4le(self.num_key)
            self._io.write_u4le(self.ofs_seq)


        def _check(self):
            if self.keyframe_blocks__enabled:
                pass
                if len(self._m_keyframe_blocks) != self.num_key:
                    raise kaitaistruct.ConsistencyError(u"keyframe_blocks", self.num_key, len(self._m_keyframe_blocks))
                for i in range(len(self._m_keyframe_blocks)):
                    pass
                    if self._m_keyframe_blocks[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"keyframe_blocks", self._root, self._m_keyframe_blocks[i]._root)
                    if self._m_keyframe_blocks[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"keyframe_blocks", self, self._m_keyframe_blocks[i]._parent)


            self._dirty = False

        @property
        def keyframe_blocks(self):
            if self._should_write_keyframe_blocks:
                self._write_keyframe_blocks()
            if hasattr(self, '_m_keyframe_blocks'):
                return self._m_keyframe_blocks

            if not self.keyframe_blocks__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_seq)
            self._m_keyframe_blocks = []
            for i in range(self.num_key):
                _t__m_keyframe_blocks = Lmt.KeyframeBlock(self._io, self, self._root)
                try:
                    _t__m_keyframe_blocks._read()
                finally:
                    self._m_keyframe_blocks.append(_t__m_keyframe_blocks)

            self._io.seek(_pos)
            return getattr(self, '_m_keyframe_blocks', None)

        @keyframe_blocks.setter
        def keyframe_blocks(self, v):
            self._dirty = True
            self._m_keyframe_blocks = v

        def _write_keyframe_blocks(self):
            self._should_write_keyframe_blocks = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_seq)
            for i in range(len(self._m_keyframe_blocks)):
                pass
                self._m_keyframe_blocks[i]._write__seq(self._io)

            self._io.seek(_pos)


    class MotionSe(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.MotionSe, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_attributes = False
            self.attributes__enabled = True

        def _read(self):
            self.event_id = []
            for i in range(32):
                self.event_id.append(self._io.read_u2le())

            self.num_events = self._io.read_u4le()
            self.ofs_events = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.event_id)):
                pass

            _ = self.attributes
            if hasattr(self, '_m_attributes'):
                pass
                for i in range(len(self._m_attributes)):
                    pass
                    self._m_attributes[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.MotionSe, self)._write__seq(io)
            self._should_write_attributes = self.attributes__enabled
            for i in range(len(self.event_id)):
                pass
                self._io.write_u2le(self.event_id[i])

            self._io.write_u4le(self.num_events)
            self._io.write_u4le(self.ofs_events)


        def _check(self):
            if len(self.event_id) != 32:
                raise kaitaistruct.ConsistencyError(u"event_id", 32, len(self.event_id))
            for i in range(len(self.event_id)):
                pass

            if self.attributes__enabled:
                pass
                if len(self._m_attributes) != self.num_events:
                    raise kaitaistruct.ConsistencyError(u"attributes", self.num_events, len(self._m_attributes))
                for i in range(len(self._m_attributes)):
                    pass
                    if self._m_attributes[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"attributes", self._root, self._m_attributes[i]._root)
                    if self._m_attributes[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"attributes", self, self._m_attributes[i]._parent)


            self._dirty = False

        @property
        def attributes(self):
            if self._should_write_attributes:
                self._write_attributes()
            if hasattr(self, '_m_attributes'):
                return self._m_attributes

            if not self.attributes__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_events)
            self._m_attributes = []
            for i in range(self.num_events):
                _t__m_attributes = Lmt.Attr(self._io, self, self._root)
                try:
                    _t__m_attributes._read()
                finally:
                    self._m_attributes.append(_t__m_attributes)

            self._io.seek(_pos)
            return getattr(self, '_m_attributes', None)

        @attributes.setter
        def attributes(self, v):
            self._dirty = True
            self._m_attributes = v

        def _write_attributes(self):
            self._should_write_attributes = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_events)
            for i in range(len(self._m_attributes)):
                pass
                self._m_attributes[i]._write__seq(self._io)

            self._io.seek(_pos)


    class PolarFrame(ReadWriteKaitaiStruct):
        """Legacy 17/17/19-bit polar representation plus flags and duration.
        DMC4SE and REV2 do not use this shape for T_POLAR3KEY; their type 6
        is quat_framev14.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.PolarFrame, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_bits_int_le(17)
            self.y = self._io.read_bits_int_le(17)
            self.w = self._io.read_bits_int_le(19)
            self.flags = self._io.read_bits_int_le(3)
            self.duration = self._io.read_bits_int_le(8)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.PolarFrame, self)._write__seq(io)
            self._io.write_bits_int_le(17, self.x)
            self._io.write_bits_int_le(17, self.y)
            self._io.write_bits_int_le(19, self.w)
            self._io.write_bits_int_le(3, self.flags)
            self._io.write_bits_int_le(8, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 8
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Quat3Frame(ReadWriteKaitaiStruct):
        """Legacy LMT v51 type-4 single-frame rotation: three floats (x, y, z);
        the engine rebuilds w from them. Not a DMC4SE v67 MPARAM record.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quat3Frame, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_f4le()
            self.y = self._io.read_f4le()
            self.z = self._io.read_f4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quat3Frame, self)._write__seq(io)
            self._io.write_f4le(self.x)
            self._io.write_f4le(self.y)
            self._io.write_f4le(self.z)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 12
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class QuatFramev14(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_POLAR3KEY - the engine's T_POLAR3KEY record (8 bytes).
        Four signed 14-bit two's-complement components (w low, then z, y, x)
        plus an 8-bit frame. The decoder normalizes the quaternion. Despite
        the PDB name this is not a polar-angle representation in DMC4SE/REV2.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.QuatFramev14, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.w = self._io.read_bits_int_le(14)
            self.z = self._io.read_bits_int_le(14)
            self.y = self._io.read_bits_int_le(14)
            self.x = self._io.read_bits_int_le(14)
            self.duration = self._io.read_bits_int_le(8)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.QuatFramev14, self)._write__seq(io)
            self._io.write_bits_int_le(14, self.w)
            self._io.write_bits_int_le(14, self.z)
            self._io.write_bits_int_le(14, self.y)
            self._io.write_bits_int_le(14, self.x)
            self._io.write_bits_int_le(8, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 8
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Quatized11Quat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUATKEY_48 - the engine's T_QUATKEY_48 record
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
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quatized11Quat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.word0 = self._io.read_u2le()
            self.word1 = self._io.read_u2le()
            self.word2 = self._io.read_u2le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quatized11Quat, self)._write__seq(io)
            self._io.write_u2le(self.word0)
            self._io.write_u2le(self.word1)
            self._io.write_u2le(self.word2)


        def _check(self):
            self._dirty = False

        @property
        def duration(self):
            if hasattr(self, '_m_duration'):
                return self._m_duration

            self._m_duration = self.word2 >> 12
            return getattr(self, '_m_duration', None)

        def _invalidate_duration(self):
            del self._m_duration
        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 6
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_
        @property
        def w(self):
            if hasattr(self, '_m_w'):
                return self._m_w

            self._m_w = self.word2 >> 1 & 2047
            return getattr(self, '_m_w', None)

        def _invalidate_w(self):
            del self._m_w
        @property
        def x(self):
            if hasattr(self, '_m_x'):
                return self._m_x

            self._m_x = self.word0 & 2047
            return getattr(self, '_m_x', None)

        def _invalidate_x(self):
            del self._m_x
        @property
        def y(self):
            if hasattr(self, '_m_y'):
                return self._m_y

            self._m_y = (self.word0 >> 11) << 6 | self.word1 & 63
            return getattr(self, '_m_y', None)

        def _invalidate_y(self):
            del self._m_y
        @property
        def z(self):
            if hasattr(self, '_m_z'):
                return self._m_z

            self._m_z = (self.word1 >> 6) << 1 | self.word2 & 1
            return getattr(self, '_m_z', None)

        def _invalidate_z(self):
            del self._m_z

    class Quatized16Vec3(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_LINEARKEY_16 - the engine's T_LINEARKEY_16 record
        (8 bytes): three u16 components plus a u16 frame. Decode with
        vbottom + (raw - 8) / 65520 * vrange.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quatized16Vec3, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_u2le()
            self.y = self._io.read_u2le()
            self.z = self._io.read_u2le()
            self.duration = self._io.read_u2le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quatized16Vec3, self)._write__seq(io)
            self._io.write_u2le(self.x)
            self._io.write_u2le(self.y)
            self._io.write_u2le(self.z)
            self._io.write_u2le(self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 8
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Quatized32Quat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_POLAR3KEY_32 - the engine's T_POLAR3KEY_32 record
        (4 bytes). Despite the "polar" PDB name, the decoder reads four
        7-bit components (w low, then z, y, x) plus a 4-bit frame, and
        normalizes the quaternion.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quatized32Quat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.w = self._io.read_bits_int_le(7)
            self.z = self._io.read_bits_int_le(7)
            self.y = self._io.read_bits_int_le(7)
            self.x = self._io.read_bits_int_le(7)
            self.duration = self._io.read_bits_int_le(4)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quatized32Quat, self)._write__seq(io)
            self._io.write_bits_int_le(7, self.w)
            self._io.write_bits_int_le(7, self.z)
            self._io.write_bits_int_le(7, self.y)
            self._io.write_bits_int_le(7, self.x)
            self._io.write_bits_int_le(4, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 4
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Quatized8Vec3(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_LINEARKEY_8 - the engine's T_LINEARKEY_8 record
        (4 bytes): three u8 components plus a u8 frame. Decode with
        vbottom + (raw - 8) / 240 * vrange.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quatized8Vec3, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_u1()
            self.y = self._io.read_u1()
            self.z = self._io.read_u1()
            self.duration = self._io.read_u1()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quatized8Vec3, self)._write__seq(io)
            self._io.write_u1(self.x)
            self._io.write_u1(self.y)
            self._io.write_u1(self.z)
            self._io.write_u1(self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 4
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Quatized9Quat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUATKEY_40 - the engine's T_QUATKEY_40 record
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
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Quatized9Quat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.b0 = self._io.read_u1()
            self.b1 = self._io.read_u1()
            self.b2 = self._io.read_u1()
            self.b3 = self._io.read_u1()
            self.b4 = self._io.read_u1()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Quatized9Quat, self)._write__seq(io)
            self._io.write_u1(self.b0)
            self._io.write_u1(self.b1)
            self._io.write_u1(self.b2)
            self._io.write_u1(self.b3)
            self._io.write_u1(self.b4)


        def _check(self):
            self._dirty = False

        @property
        def duration(self):
            if hasattr(self, '_m_duration'):
                return self._m_duration

            self._m_duration = self.b4 >> 4
            return getattr(self, '_m_duration', None)

        def _invalidate_duration(self):
            del self._m_duration
        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 5
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_
        @property
        def w(self):
            if hasattr(self, '_m_w'):
                return self._m_w

            self._m_w = (self.b3 >> 3) << 4 | self.b4 & 15
            return getattr(self, '_m_w', None)

        def _invalidate_w(self):
            del self._m_w
        @property
        def x(self):
            if hasattr(self, '_m_x'):
                return self._m_x

            self._m_x = self.b0 << 1 | self.b1 & 1
            return getattr(self, '_m_x', None)

        def _invalidate_x(self):
            del self._m_x
        @property
        def y(self):
            if hasattr(self, '_m_y'):
                return self._m_y

            self._m_y = (self.b1 >> 1) << 2 | self.b2 & 3
            return getattr(self, '_m_y', None)

        def _invalidate_y(self):
            del self._m_y
        @property
        def z(self):
            if hasattr(self, '_m_z'):
                return self._m_z

            self._m_z = (self.b2 >> 2) << 3 | self.b3 & 7
            return getattr(self, '_m_z', None)

        def _invalidate_z(self):
            del self._m_z

    class SeqInfoAttr(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.SeqInfoAttr, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.index = self._io.read_u2le()
            self.work = self._io.read_u2le()
            self.frame = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.SeqInfoAttr, self)._write__seq(io)
            self._io.write_u2le(self.index)
            self._io.write_u2le(self.work)
            self._io.write_u4le(self.frame)


        def _check(self):
            self._dirty = False


    class SequenceInfo(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.SequenceInfo, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_attributes = False
            self.attributes__enabled = True

        def _read(self):
            self.work = []
            for i in range(32):
                self.work.append(self._io.read_u2le())

            self.num_seq = self._io.read_u4le()
            self.ofs_seq = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.work)):
                pass

            _ = self.attributes
            if hasattr(self, '_m_attributes'):
                pass
                for i in range(len(self._m_attributes)):
                    pass
                    self._m_attributes[i]._fetch_instances()




        def _write__seq(self, io=None):
            super(Lmt.SequenceInfo, self)._write__seq(io)
            self._should_write_attributes = self.attributes__enabled
            for i in range(len(self.work)):
                pass
                self._io.write_u2le(self.work[i])

            self._io.write_u4le(self.num_seq)
            self._io.write_u4le(self.ofs_seq)


        def _check(self):
            if len(self.work) != 32:
                raise kaitaistruct.ConsistencyError(u"work", 32, len(self.work))
            for i in range(len(self.work)):
                pass

            if self.attributes__enabled:
                pass
                if len(self._m_attributes) != self.num_seq:
                    raise kaitaistruct.ConsistencyError(u"attributes", self.num_seq, len(self._m_attributes))
                for i in range(len(self._m_attributes)):
                    pass
                    if self._m_attributes[i]._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"attributes", self._root, self._m_attributes[i]._root)
                    if self._m_attributes[i]._parent != self:
                        raise kaitaistruct.ConsistencyError(u"attributes", self, self._m_attributes[i]._parent)


            self._dirty = False

        @property
        def attributes(self):
            if self._should_write_attributes:
                self._write_attributes()
            if hasattr(self, '_m_attributes'):
                return self._m_attributes

            if not self.attributes__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_seq)
            self._m_attributes = []
            for i in range(self.num_seq):
                _t__m_attributes = Lmt.SeqInfoAttr(self._io, self, self._root)
                try:
                    _t__m_attributes._read()
                finally:
                    self._m_attributes.append(_t__m_attributes)

            self._io.seek(_pos)
            return getattr(self, '_m_attributes', None)

        @attributes.setter
        def attributes(self, v):
            self._dirty = True
            self._m_attributes = v

        def _write_attributes(self):
            self._should_write_attributes = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_seq)
            for i in range(len(self._m_attributes)):
                pass
                self._m_attributes[i]._write__seq(self._io)

            self._io.seek(_pos)


    class Track51(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Track51, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_data = False
            self.data__enabled = True

        def _read(self):
            self.buffer_type = self._io.read_u1()
            self.usage = self._io.read_u1()
            self.joint_type = self._io.read_u1()
            self.idx_anim_map = self._io.read_u1()
            self.weight = self._io.read_f4le()
            self.len_data = self._io.read_u4le()
            self.ofs_data = self._io.read_u4le()
            self.reference_data = []
            for i in range(4):
                self.reference_data.append(self._io.read_f4le())

            self._dirty = False


        def _fetch_instances(self):
            pass
            for i in range(len(self.reference_data)):
                pass

            _ = self.data
            if hasattr(self, '_m_data'):
                pass



        def _write__seq(self, io=None):
            super(Lmt.Track51, self)._write__seq(io)
            self._should_write_data = self.data__enabled
            self._io.write_u1(self.buffer_type)
            self._io.write_u1(self.usage)
            self._io.write_u1(self.joint_type)
            self._io.write_u1(self.idx_anim_map)
            self._io.write_f4le(self.weight)
            self._io.write_u4le(self.len_data)
            self._io.write_u4le(self.ofs_data)
            for i in range(len(self.reference_data)):
                pass
                self._io.write_f4le(self.reference_data[i])



        def _check(self):
            if len(self.reference_data) != 4:
                raise kaitaistruct.ConsistencyError(u"reference_data", 4, len(self.reference_data))
            for i in range(len(self.reference_data)):
                pass

            if self.data__enabled:
                pass
                if len(self._m_data) != self.len_data:
                    raise kaitaistruct.ConsistencyError(u"data", self.len_data, len(self._m_data))

            self._dirty = False

        @property
        def data(self):
            if self._should_write_data:
                self._write_data()
            if hasattr(self, '_m_data'):
                return self._m_data

            if not self.data__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_data)
            self._m_data = self._io.read_bytes(self.len_data)
            self._io.seek(_pos)
            return getattr(self, '_m_data', None)

        @data.setter
        def data(self, v):
            self._dirty = True
            self._m_data = v

        def _write_data(self):
            self._should_write_data = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_data)
            self._io.write_bytes(self._m_data)
            self._io.seek(_pos)


    class Track67(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Track67, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._should_write_bounds = False
            self.bounds__enabled = True
            self._should_write_data = False
            self.data__enabled = True

        def _read(self):
            self.buffer_type = self._io.read_u1()
            self.usage = self._io.read_u1()
            self.joint_type = self._io.read_u1()
            self.idx_anim_map = self._io.read_u1()
            self.weight = self._io.read_f4le()
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.len_data = self._io.read_u4le()
            elif _on == True:
                pass
                self.len_data = self._io.read_u8le()
            else:
                pass
                self.len_data = self._io.read_u4le()
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.ofs_data = self._io.read_u4le()
            elif _on == True:
                pass
                self.ofs_data = self._io.read_u8le()
            else:
                pass
                self.ofs_data = self._io.read_u4le()
            self.reference_data = []
            for i in range(4):
                self.reference_data.append(self._io.read_f4le())

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self.ofs_bounds = self._io.read_u4le()
            elif _on == True:
                pass
                self.ofs_bounds = self._io.read_u8le()
            else:
                pass
                self.ofs_bounds = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            for i in range(len(self.reference_data)):
                pass

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _ = self.bounds
            if hasattr(self, '_m_bounds'):
                pass
                self._m_bounds._fetch_instances()

            _ = self.data
            if hasattr(self, '_m_data'):
                pass



        def _write__seq(self, io=None):
            super(Lmt.Track67, self)._write__seq(io)
            self._should_write_bounds = self.bounds__enabled
            self._should_write_data = self.data__enabled
            self._io.write_u1(self.buffer_type)
            self._io.write_u1(self.usage)
            self._io.write_u1(self.joint_type)
            self._io.write_u1(self.idx_anim_map)
            self._io.write_f4le(self.weight)
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.len_data)
            elif _on == True:
                pass
                self._io.write_u8le(self.len_data)
            else:
                pass
                self._io.write_u4le(self.len_data)
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.ofs_data)
            elif _on == True:
                pass
                self._io.write_u8le(self.ofs_data)
            else:
                pass
                self._io.write_u4le(self.ofs_data)
            for i in range(len(self.reference_data)):
                pass
                self._io.write_f4le(self.reference_data[i])

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
                self._io.write_u4le(self.ofs_bounds)
            elif _on == True:
                pass
                self._io.write_u8le(self.ofs_bounds)
            else:
                pass
                self._io.write_u4le(self.ofs_bounds)


        def _check(self):
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if len(self.reference_data) != 4:
                raise kaitaistruct.ConsistencyError(u"reference_data", 4, len(self.reference_data))
            for i in range(len(self.reference_data)):
                pass

            _on = self._root.use_64bit_ofs
            if _on == False:
                pass
            elif _on == True:
                pass
            else:
                pass
            if self.bounds__enabled:
                pass
                if self.is_used:
                    pass
                    if self._m_bounds._root != self._root:
                        raise kaitaistruct.ConsistencyError(u"bounds", self._root, self._m_bounds._root)
                    if self._m_bounds._parent != self:
                        raise kaitaistruct.ConsistencyError(u"bounds", self, self._m_bounds._parent)


            if self.data__enabled:
                pass
                if len(self._m_data) != self.len_data:
                    raise kaitaistruct.ConsistencyError(u"data", self.len_data, len(self._m_data))

            self._dirty = False

        @property
        def bounds(self):
            if self._should_write_bounds:
                self._write_bounds()
            if hasattr(self, '_m_bounds'):
                return self._m_bounds

            if not self.bounds__enabled:
                return None

            if self.is_used:
                pass
                _pos = self._io.pos()
                self._io.seek(self.ofs_bounds)
                self._m_bounds = Lmt.FloatBuffer(self._io, self, self._root)
                self._m_bounds._read()
                self._io.seek(_pos)

            return getattr(self, '_m_bounds', None)

        @bounds.setter
        def bounds(self, v):
            self._dirty = True
            self._m_bounds = v

        def _write_bounds(self):
            self._should_write_bounds = False
            if self.is_used:
                pass
                _pos = self._io.pos()
                self._io.seek(self.ofs_bounds)
                self._m_bounds._write__seq(self._io)
                self._io.seek(_pos)


        @property
        def data(self):
            if self._should_write_data:
                self._write_data()
            if hasattr(self, '_m_data'):
                return self._m_data

            if not self.data__enabled:
                return None

            _pos = self._io.pos()
            self._io.seek(self.ofs_data)
            self._m_data = self._io.read_bytes(self.len_data)
            self._io.seek(_pos)
            return getattr(self, '_m_data', None)

        @data.setter
        def data(self, v):
            self._dirty = True
            self._m_data = v

        def _write_data(self):
            self._should_write_data = False
            _pos = self._io.pos()
            self._io.seek(self.ofs_data)
            self._io.write_bytes(self._m_data)
            self._io.seek(_pos)

        @property
        def is_used(self):
            if hasattr(self, '_m_is_used'):
                return self._m_is_used

            self._m_is_used = self.ofs_bounds != 0
            return getattr(self, '_m_is_used', None)

        def _invalidate_is_used(self):
            del self._m_is_used

    class Vec3(ReadWriteKaitaiStruct):
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Vec3, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_f4le()
            self.y = self._io.read_f4le()
            self.z = self._io.read_f4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Vec3, self)._write__seq(io)
            self._io.write_f4le(self.x)
            self._io.write_f4le(self.y)
            self._io.write_f4le(self.z)


        def _check(self):
            self._dirty = False


    class Vec3Frame12(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_VECTOR3 - the engine's T_VECTOR3 record (12 bytes).
        There is no frame field; getFrame() returns 1.0.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Vec3Frame12, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_f4le()
            self.y = self._io.read_f4le()
            self.z = self._io.read_f4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Vec3Frame12, self)._write__seq(io)
            self._io.write_f4le(self.x)
            self._io.write_f4le(self.y)
            self._io.write_f4le(self.z)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 12
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Vec3Frame16(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_LINEARKEY - the engine's T_LINEARKEY record (16 bytes).
        x/y/z are float values and frame is the u32 key duration.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Vec3Frame16, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_f4le()
            self.y = self._io.read_f4le()
            self.z = self._io.read_f4le()
            self.duration = self._io.read_u4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Vec3Frame16, self)._write__seq(io)
            self._io.write_f4le(self.x)
            self._io.write_f4le(self.y)
            self._io.write_f4le(self.z)
            self._io.write_u4le(self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 16
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class Vec4(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUATERNION4 - the engine's T_QUATERNION4 record
        (16 bytes, x/y/z/w floats); getFrame() returns 1.0.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.Vec4, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_f4le()
            self.y = self._io.read_f4le()
            self.z = self._io.read_f4le()
            self.w = self._io.read_f4le()
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.Vec4, self)._write__seq(io)
            self._io.write_f4le(self.x)
            self._io.write_f4le(self.y)
            self._io.write_f4le(self.z)
            self._io.write_f4le(self.w)


        def _check(self):
            self._dirty = False


    class XwQuat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_X_32 record
        (4 bytes): value:14 (the x component), w:14, frame:4. The y/z
        components come from MOTION_PARAM_EX.vbottom, then the quaternion
        is normalized.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.XwQuat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.x = self._io.read_bits_int_le(14)
            self.w = self._io.read_bits_int_le(14)
            self.duration = self._io.read_bits_int_le(4)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.XwQuat, self)._write__seq(io)
            self._io.write_bits_int_le(14, self.x)
            self._io.write_bits_int_le(14, self.w)
            self._io.write_bits_int_le(4, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 4
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class YwQuat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_Y_32 record
        (4 bytes): value:14 (the y component), w:14, frame:4.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.YwQuat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.y = self._io.read_bits_int_le(14)
            self.w = self._io.read_bits_int_le(14)
            self.duration = self._io.read_bits_int_le(4)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.YwQuat, self)._write__seq(io)
            self._io.write_bits_int_le(14, self.y)
            self._io.write_bits_int_le(14, self.w)
            self._io.write_bits_int_le(4, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 4
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    class ZwQuat(ReadWriteKaitaiStruct):
        """nMotion::MPARAM_QUNIAXIAL_32 - the engine's T_QAXIS_Z_32 record
        (4 bytes): value:14 (the z component), w:14, frame:4.
        """
        def __init__(self, _io=None, _parent=None, _root=None):
            super(Lmt.ZwQuat, self).__init__(_io)
            self._parent = _parent
            self._root = _root

        def _read(self):
            self.z = self._io.read_bits_int_le(14)
            self.w = self._io.read_bits_int_le(14)
            self.duration = self._io.read_bits_int_le(4)
            self._dirty = False


        def _fetch_instances(self):
            pass


        def _write__seq(self, io=None):
            super(Lmt.ZwQuat, self)._write__seq(io)
            self._io.write_bits_int_le(14, self.z)
            self._io.write_bits_int_le(14, self.w)
            self._io.write_bits_int_le(4, self.duration)


        def _check(self):
            self._dirty = False

        @property
        def size_(self):
            if hasattr(self, '_m_size_'):
                return self._m_size_

            self._m_size_ = 4
            return getattr(self, '_m_size_', None)

        def _invalidate_size_(self):
            del self._m_size_

    @property
    def use_64bit_ofs(self):
        if hasattr(self, '_m_use_64bit_ofs'):
            return self._m_use_64bit_ofs

        self._m_use_64bit_ofs = self._root.app_id == u"umvc3"
        return getattr(self, '_m_use_64bit_ofs', None)

    def _invalidate_use_64bit_ofs(self):
        del self._m_use_64bit_ofs

