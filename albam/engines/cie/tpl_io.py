"""Reading and writing RE4UHD .tpl texture palettes - no bpy dependency.

Moved out of textures.py (which re-exports these names) so that code running
outside Blender - the character package baker in chararc.py, an installer -
can rewrite a .tpl too.

A .tpl, as every character, enemy and room one in the game lays it out: a
12-byte header (magic, slot count, offset of the slot table), an 8-byte table
entry per slot (offset of its info, offset of its palette - always 0 here), a
36-byte info per slot, the 8-byte (pack id, texture index) each info points
at, and zero padding to TPL_ALIGNMENT. The handful of system .tpl files that
carry palettes are not written.
"""
import struct
from collections import namedtuple

TPL_HEADER_SIZE = 12
TPL_TABLE_ENTRY_SIZE = 8
TPL_INFO_SIZE = 36
TPL_IDS_SIZE = 8
TPL_ALIGNMENT = 32
# Where a tpl_info keeps the offset of its ids (see structs/tpl.ksy).
TPL_INFO_ID_OFFSET = 8
# A material names a slot in one byte, and 0xFF is "no texture".
TPL_MAX_SLOTS = 0xFF
# A tpl_info laid out field by field (see structs/tpl.ksy): height, width,
# pixel_format_type, id_offset, wrap_s, wrap_t, min_filter, mag_filter,
# lod_bias, enable_lod, min_lod, max_lod, is_compressed.
TPL_INFO_FORMAT = "<2H6If4B"
assert struct.calcsize(TPL_INFO_FORMAT) == TPL_INFO_SIZE

TplSlot = namedtuple("TplSlot", ("info", "pack_id", "texture_id"))


def read_tpl(data):
    """(magic, [TplSlot]) for a .tpl laid out as build_tpl writes one.

    `info` is the slot's 36-byte tpl_info as stored, id offset included;
    build_tpl rewrites that word.
    """
    magic, count, table_offset = struct.unpack_from("<3I", data)
    slots = []
    for i in range(count):
        info_offset, palette_offset = struct.unpack_from(
            "<2I", data, table_offset + i * TPL_TABLE_ENTRY_SIZE)
        if palette_offset:
            raise NotImplementedError(
                "this .tpl carries palettes, which only a few system files do; "
                "albam does not write those")
        info = bytes(data[info_offset:info_offset + TPL_INFO_SIZE])
        ids_offset = struct.unpack_from("<I", info, TPL_INFO_ID_OFFSET)[0]
        pack_id, texture_id = struct.unpack_from("<2I", data, ids_offset)
        slots.append(TplSlot(info, pack_id, texture_id))
    return magic, slots


def build_tpl(magic, slots):
    """A whole .tpl holding `slots`, laid out the way the game's are."""
    count = len(slots)
    infos_start = TPL_HEADER_SIZE + count * TPL_TABLE_ENTRY_SIZE
    ids_start = infos_start + count * TPL_INFO_SIZE

    out = bytearray(struct.pack("<3I", magic, count, TPL_HEADER_SIZE))
    for i in range(count):
        out += struct.pack("<2I", infos_start + i * TPL_INFO_SIZE, 0)
    for i, slot in enumerate(slots):
        info = bytearray(slot.info)
        struct.pack_into("<I", info, TPL_INFO_ID_OFFSET, ids_start + i * TPL_IDS_SIZE)
        out += info
    for slot in slots:
        out += struct.pack("<2I", slot.pack_id, slot.texture_id)
    out += b"\x00" * (-len(out) % TPL_ALIGNMENT)
    return bytes(out)
