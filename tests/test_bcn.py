"""BC4/BC5 codec and the DDS re-encode DMC4SE's texture export needs.

Pure Python plus numpy: no Blender, no game data. The round-trip tolerances are
for the min/max-endpoint encoder in albam.lib.bcn - a smooth block must come back
within a couple of units, a flat block exactly.
"""
import numpy as np
import pytest

from albam.lib import bcn
from albam.lib.dds import DDSHeader


def _dds(pixels, fourcc=b"", cubemap=False):
    height, width = pixels.shape[:2]
    header = DDSHeader(dwHeight=height, dwWidth=width, dwMipMapCount=1,
                       pixelfmt_dwFourCC=fourcc)
    header.set_constants()
    header.set_variables(compressed=bool(fourcc), cubemap=cubemap)
    header.data = pixels.tobytes()
    return header


def test_bc4_round_trip_of_a_smooth_block():
    values = np.tile(np.arange(16, dtype=np.uint8) * 4, (4, 1))

    encoded = bcn.encode_bc4(values)
    decoded = bcn.decode_bc4(encoded, 16, 4)

    assert len(encoded) == 4 * 1 * 8
    assert np.abs(decoded.astype(int) - values.astype(int)).max() <= 2


def test_bc4_flat_block_is_exact():
    values = np.full((8, 8), 64, dtype=np.uint8)

    decoded = bcn.decode_bc4(bcn.encode_bc4(values), 8, 8)

    assert (decoded == 64).all()


def test_bc5_keeps_the_two_channels_apart():
    red = np.tile(np.arange(16, dtype=np.uint8) * 4, (4, 1))
    green = np.tile(np.arange(16, dtype=np.uint8) * 8, (4, 1))

    payload = bcn.encode_bc5(red, green)
    decoded_red, decoded_green = bcn.decode_bc5(payload, 16, 4)

    assert np.abs(decoded_red.astype(int) - red.astype(int)).max() <= 2
    assert np.abs(decoded_green.astype(int) - green.astype(int)).max() <= 8


def test_bc5_blocks_are_interleaved_per_block():
    # a 4x4 texture is one block: the first 8 bytes are red, the next 8 green
    red = np.full((4, 4), 100, dtype=np.uint8)
    green = np.full((4, 4), 200, dtype=np.uint8)

    payload = bcn.encode_bc5(red, green)

    assert payload[0:2] == b"\x65\x64"        # 101, 100 for the 8-value palette
    assert payload[8:10] == b"\xc9\xc8"       # 201, 200
    assert bcn.decode_bc5(payload, 4, 4)[0][0, 0] == 100


def test_decode_matches_a_known_bc3_datastream():
    # one block: alpha endpoints 255/0 with every index 0, colour pure red
    block = bytes([255, 0, 0, 0, 0, 0, 0, 0]) + bytes([0, 0xF8, 0x1F, 0, 0, 0, 0, 0])

    rgba = bcn.decode_bc3(block, 4, 4)

    assert (rgba[..., 0] == 255).all()
    assert (rgba[..., 1] == 0).all()
    assert (rgba[..., 2] == 0).all()
    assert (rgba[..., 3] == 255).all()


def test_reencode_halves_a_standard_normal_map_into_bc5():
    # standard tangent-space normal: x in red, y in green, 0.5 meaning zero
    pixels = np.zeros((4, 4, 4), dtype=np.uint8)
    pixels[..., 0] = 60
    pixels[..., 1] = 190
    pixels[..., 2] = 255
    pixels[..., 3] = 255

    retargeted = bcn.reencode_dds(_dds(pixels), b"ATI2")

    assert retargeted.pixelfmt_dwFourCC == b"ATI2"
    red, green = bcn.decode_bc5(retargeted.data, 4, 4)
    # 60 / 2 and 190 / 2, which is the game's (n + 1) * 255/4 form
    assert abs(int(red[0, 0]) - 30) <= 2
    assert abs(int(green[0, 0]) - 95) <= 2


def test_reencode_keeps_red_for_bc4():
    pixels = np.zeros((4, 4, 4), dtype=np.uint8)
    pixels[..., 0] = 77
    pixels[..., 1] = 12
    pixels[..., 3] = 255

    retargeted = bcn.reencode_dds(_dds(pixels), b"ATI1")

    assert retargeted.pixelfmt_dwFourCC == b"ATI1"
    assert int(bcn.decode_bc4(retargeted.data, 4, 4)[0, 0]) == 77


def test_reencode_of_dxt5_source_reads_the_decoded_pixels():
    # a BC3 image whose colour is pure red and alpha 255
    block = bytes([255, 0, 0, 0, 0, 0, 0, 0]) + bytes([0, 0xF8, 0x1F, 0, 0, 0, 0, 0])
    header = DDSHeader(dwHeight=4, dwWidth=4, dwMipMapCount=1, pixelfmt_dwFourCC=b"DXT5")
    header.set_constants()
    header.set_variables(compressed=True)
    header.data = block

    retargeted = bcn.reencode_dds(header, b"ATI2")

    red, green = bcn.decode_bc5(retargeted.data, 4, 4)
    assert abs(int(red[0, 0]) - 128) <= 2      # 255 / 2
    assert int(green[0, 0]) == 0


def test_unknown_source_format_is_refused():
    header = DDSHeader(dwHeight=4, dwWidth=4, dwMipMapCount=1, pixelfmt_dwFourCC=b"BC7X")
    header.set_constants()
    header.set_variables(compressed=True)
    header.data = b"\x00" * 16

    with pytest.raises(ValueError):
        bcn.reencode_dds(header, b"ATI2")
