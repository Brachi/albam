"""BC4/BC5 decoding and encoding, and the pixel access the texture export needs.

DMC4SE stores its normal maps as BCX_NM2 (two BC4 channels, 8-bit endpoints,
values written as ``v = (n + 1) * 255 / 4``) and its specular/thin maps as
BCX_GRAYSCALE (one BC4 channel). Blender can read a BC5 DDS but cannot write
one, so a normal map that has been edited or replaced has to be encoded here.

The encoders are the simple min/max-endpoint kind: per 4x4 block, take the
highest and lowest value as endpoints, then store each texel's nearest palette
index. That is enough for a hand-edited normal map; it is not a rate-distortion
optimizer.
"""
import numpy as np


def _blocks(image):
    """(h, w) -> (block_rows, block_cols, 4, 4), edge-padded by repeating."""
    height, width = image.shape
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    padded = np.zeros((rows * 4, cols * 4), dtype=image.dtype)
    padded[:height, :width] = image
    if height % 4 or width % 4:
        padded[height:, :width] = image[-1:, :]
        padded[:height, width:] = image[:, -1:]
        padded[height:, width:] = image[-1, -1]
    return padded.reshape(rows, 4, cols, 4).transpose(0, 2, 1, 3)


def _unblocks(block_view, height, width):
    rows, cols = block_view.shape[:2]
    merged = block_view.transpose(0, 2, 1, 3).reshape(rows * 4, cols * 4)
    return merged[:height, :width]


def _indices_to_bits(indices):
    """(n, 16) three-bit indices -> (n, 6) bytes, little endian, first texel at bit 0."""
    flat = indices.reshape(-1, 16).astype(np.uint64)
    packed = np.zeros(flat.shape[0], dtype=np.uint64)
    for i in range(16):
        packed |= flat[:, i] << np.uint64(3 * i)
    out = np.zeros((flat.shape[0], 6), dtype=np.uint8)
    for byte in range(6):
        out[:, byte] = ((packed >> np.uint64(8 * byte)) & np.uint64(0xFF)).astype(np.uint8)
    return out


def _bc4_palette(first, second):
    """The 8 values a BC4 block can produce, for both endpoint orders."""
    first = first.astype(np.int32)
    second = second.astype(np.int32)
    eight = np.stack([first, second] + [
        ((8 - i) * first + (i - 1) * second) // 7 for i in range(2, 8)], axis=1)
    six = np.stack([first, second,
                    (4 * first + second) // 5,
                    (3 * first + 2 * second) // 5,
                    (2 * first + 3 * second) // 5,
                    (first + 4 * second) // 5,
                    np.zeros_like(first), np.full_like(first, 255)], axis=1)
    return np.where((first > second)[:, None], eight, six)


def encode_bc4(channel):
    """(h, w) uint8 single channel -> BC4 payload (8 bytes per 4x4 block)."""
    image = np.asarray(channel, dtype=np.uint8)
    height, width = image.shape
    blocks = _blocks(image).reshape(-1, 16).astype(np.int32)
    high = blocks.max(axis=1)
    low = blocks.min(axis=1)
    # the 8-value palette needs endpoint0 > endpoint1
    equal = high == low
    high = np.where(equal & (high < 255), high + 1, high)
    low = np.where(equal & (high == 255), high - 1, low)

    palette = np.empty((blocks.shape[0], 8), dtype=np.int32)
    palette[:, 0] = high
    palette[:, 1] = low
    for i in range(2, 8):
        palette[:, i] = ((8 - i) * high + (i - 1) * low) // 7

    distance = np.abs(blocks[:, :, None] - palette[:, None, :])
    indices = distance.argmin(axis=2).astype(np.uint8)

    payload = np.zeros((blocks.shape[0], 8), dtype=np.uint8)
    payload[:, 0] = high.astype(np.uint8)
    payload[:, 1] = low.astype(np.uint8)
    payload[:, 2:8] = _indices_to_bits(indices)
    return payload.tobytes()


def encode_bc5(red, green):
    """Two (h, w) uint8 channels -> BC5 payload (16 bytes per 4x4 block)."""
    red_payload = np.frombuffer(encode_bc4(red), dtype=np.uint8).reshape(-1, 8)
    green_payload = np.frombuffer(encode_bc4(green), dtype=np.uint8).reshape(-1, 8)
    interleaved = np.hstack([red_payload, green_payload])
    return interleaved.tobytes()


def decode_bc4(payload, width, height):
    """BC4 payload -> (height, width) uint8."""
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    need = rows * cols * 8
    if len(payload) < need:
        raise ValueError(f"short BC4 data: {len(payload)} < {need}")
    blocks = np.frombuffer(payload[:need], dtype=np.uint8).reshape(-1, 8)
    first, second = blocks[:, 0], blocks[:, 1]
    bits = np.zeros(blocks.shape[0], dtype=np.uint64)
    for byte in range(6):
        bits |= blocks[:, 2 + byte].astype(np.uint64) << np.uint64(8 * byte)
    palette = _bc4_palette(first, second)
    values = np.zeros((blocks.shape[0], 16), dtype=np.uint8)
    block_index = np.arange(blocks.shape[0])
    for i in range(16):
        index = ((bits >> np.uint64(3 * i)) & np.uint64(7)).astype(np.int64)
        values[:, i] = palette[block_index, index]
    return _unblocks(values.reshape(rows, cols, 4, 4), height, width)


def decode_bc5(payload, width, height):
    """BC5 payload -> (red, green), each (height, width) uint8.

    The two BC4 blocks are interleaved inside every 16-byte block, so they are
    split per block rather than by halves of the payload.
    """
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    need = rows * cols * 16
    if len(payload) < need:
        raise ValueError(f"short BC5 data: {len(payload)} < {need}")
    blocks = np.frombuffer(payload[:need], dtype=np.uint8).reshape(-1, 16)
    red = decode_bc4(blocks[:, 0:8].tobytes(), width, height)
    green = decode_bc4(blocks[:, 8:16].tobytes(), width, height)
    return red, green


def _decode_color_blocks(blocks, width, height):
    """Colour half of a BC3 or a whole BC1 stream -> (h, w, 3) uint8."""
    c0 = blocks[:, 0].astype(np.uint32) | (blocks[:, 1].astype(np.uint32) << 8)
    c1 = blocks[:, 2].astype(np.uint32) | (blocks[:, 3].astype(np.uint32) << 8)

    def expand565(color):
        red = ((color >> 11) & 0x1F).astype(np.uint8)
        green = ((color >> 5) & 0x3F).astype(np.uint8)
        blue = (color & 0x1F).astype(np.uint8)
        return np.stack([(red << 3) | (red >> 2), (green << 2) | (green >> 4),
                         (blue << 3) | (blue >> 2)], axis=1)

    first = expand565(c0).astype(np.int32)
    second = expand565(c1).astype(np.int32)
    palette = np.zeros((blocks.shape[0], 4, 3), dtype=np.int32)
    palette[:, 0] = first
    palette[:, 1] = second
    palette[:, 2] = (2 * first + second) // 3
    palette[:, 3] = (first + 2 * second) // 3
    bits = blocks[:, 4].astype(np.uint32)
    bits |= blocks[:, 5].astype(np.uint32) << 8
    bits |= blocks[:, 6].astype(np.uint32) << 16
    bits |= blocks[:, 7].astype(np.uint32) << 24
    color = np.zeros((blocks.shape[0], 16, 3), dtype=np.uint8)
    block_index = np.arange(blocks.shape[0])
    for i in range(16):
        index = ((bits >> np.uint32(2 * i)) & np.uint32(3)).astype(np.int64)
        color[:, i] = palette[block_index, index]
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    merged = color.reshape(rows, cols, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(
        rows * 4, cols * 4, 3)
    return merged[:height, :width]


def decode_bc1(payload, width, height):
    """BC1/DXT1 payload -> (h, w, 4) uint8, alpha 255."""
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    need = rows * cols * 8
    if len(payload) < need:
        raise ValueError(f"short BC1 data: {len(payload)} < {need}")
    blocks = np.frombuffer(payload[:need], dtype=np.uint8).reshape(-1, 8)
    color = _decode_color_blocks(blocks, width, height)
    return np.dstack([color, np.full((height, width), 255, dtype=np.uint8)])


def decode_bc3(payload, width, height):
    """BC3/DXT5 payload -> (h, w, 4) uint8."""
    rows = max(1, (height + 3) // 4)
    cols = max(1, (width + 3) // 4)
    need = rows * cols * 16
    if len(payload) < need:
        raise ValueError(f"short BC3 data: {len(payload)} < {need}")
    blocks = np.frombuffer(payload[:need], dtype=np.uint8).reshape(-1, 16)
    alpha = decode_bc4(blocks[:, 0:8].tobytes(), width, height)
    color = _decode_color_blocks(blocks[:, 8:16], width, height)
    return np.dstack([color[..., 0], color[..., 1], color[..., 2], alpha])


def decode_uncompressed_rgba8(payload, width, height):
    need = width * height * 4
    if len(payload) < need:
        raise ValueError(f"short RGBA8 data: {len(payload)} < {need}")
    return np.frombuffer(payload[:need], dtype=np.uint8).reshape(height, width, 4).copy()


def decode_level(fourcc, payload, width, height):
    """One mip level of a DDS payload -> (h, w, 4) uint8, by fourCC."""
    if fourcc == b"ATI1":
        values = decode_bc4(payload, width, height)
        return np.dstack([values, values, values, np.full_like(values, 255)])
    if fourcc == b"ATI2":
        red, green = decode_bc5(payload, width, height)
        return np.dstack([red, green, np.zeros_like(red), np.full_like(red, 255)])
    if fourcc in (b"BC1", b"DXT1"):
        return decode_bc1(payload, width, height)
    if fourcc in (b"BC3", b"DXT5"):
        return decode_bc3(payload, width, height)
    if not fourcc:
        return decode_uncompressed_rgba8(payload, width, height)
    raise ValueError(f"cannot decode DDS format {fourcc}")


def decode_dmc4se_normal(dds, width, height):
    """Decode a DMC4SE BC5 DDS level to ordinary tangent-space RGBA8.

    DMC4SE's BCX_NM2 stores each signed XY component with 63.5 as its zero
    point and half the usual range. Expand the channels around that midpoint,
    then reconstruct Z as for a conventional two-channel normal map.
    ``dds`` includes its 128-byte DDS header; the returned pixels are top-down.
    """
    if len(dds) < 128 or dds[84:88] != b"ATI2":
        raise ValueError("expected a BC5/ATI2 DMC4SE normal DDS")

    pixels = decode_level(b"ATI2", dds[128:], width, height)
    xy = (pixels[..., :2].astype(np.float32) - 63.5) * 2.0 + 127.5
    xy = np.clip(np.rint(xy), 0, 255).astype(np.uint8)
    signed_xy = xy.astype(np.float32) / 127.5 - 1.0
    z = np.sqrt(np.clip(1.0 - np.sum(signed_xy * signed_xy, axis=2), 0.0, 1.0))
    blue = np.rint((z + 1.0) * 127.5).astype(np.uint8)
    alpha = np.full((height, width), 255, dtype=np.uint8)
    return np.dstack([xy, blue, alpha])


def _iter_dds_levels(dds_header):
    """(level, width, height, payload) for every level of every face."""
    sizes = dds_header.mipmap_sizes
    payload = dds_header.data
    position = 0
    for _face in range(dds_header.image_count):
        for level in range(dds_header.dwMipMapCount):
            size = sizes[level]
            width = max(1, dds_header.dwWidth >> level)
            height = max(1, dds_header.dwHeight >> level)
            yield level, width, height, payload[position:position + size]
            position += size


def reencode_dds(dds_header, target):
    """A DDS header holding the same image encoded as BC4 or BC5.

    `target` is the fourCC to produce: ATI2 (BC5) halves both colour channels,
    which is how the game stores (n + 1) * 255/4 for a normal map read as a
    standard tangent-space one; ATI1 (BC4) keeps red as the single channel.
    """
    from .dds import DDSHeader

    embedded = b""
    for _level, width, height, level_payload in _iter_dds_levels(dds_header):
        pixels = decode_level(dds_header.pixelfmt_dwFourCC, level_payload,
                              width, height)
        red = pixels[..., 0]
        if target == b"ATI2":
            # Inverse of decode_dmc4se_normal(): standard 0.5 maps to the
            # game's 63.5 midpoint, while the range is halved.
            red = np.rint((red.astype(np.float32) - 127.5) * 0.5 + 63.5).astype(np.uint8)
            green = np.rint((pixels[..., 1].astype(np.float32) - 127.5) * 0.5 + 63.5).astype(np.uint8)
            embedded += encode_bc5(red, green)
        else:
            embedded += encode_bc4(red)

    retargeted = DDSHeader(dwHeight=dds_header.dwHeight, dwWidth=dds_header.dwWidth,
                           pixelfmt_dwFourCC=target,
                           dwMipMapCount=dds_header.dwMipMapCount)
    retargeted.set_constants()
    retargeted.set_variables(compressed=True, cubemap=dds_header.image_count == 6)
    retargeted.data = embedded
    return retargeted
