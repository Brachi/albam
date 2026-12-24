from enum import Enum
import io
import functools
from pathlib import PureWindowsPath
import math
import struct
import zlib

import bpy
from kaitaistruct import KaitaiStream

from ...exceptions import AlbamCheckFailure
from ...lib.blender import (
    group_socket_names_of,
    get_bl_teximage_nodes,
    get_bl_materials,
    image_to_dds,
    is_blimage_dds,
)
from ...lib import bcn
from ...lib.dds import DDSHeader
from ...lib.kaitai_utils import check_recursive, parse
from ...registry import blender_registry
from ...vfs import VirtualFileData, VirtualFile
# from .defines import get_shader_objects
from .structs.tex_112 import Tex112
from .structs.tex_157 import Tex157
from .structs.rtex_112 import Rtex112
from .structs.rtex_157 import Rtex157
from .structs.mrl import Mrl


APP_USES_64BIT_OFS = {"umvc3"}
NORMAL_IMAGE_LAYOUT = "_albam_normal_layout"


class TextureType(Enum):  # TODO: TextureTypeSlot
    DIFFUSE = 1
    NORMAL = 2
    SPECULAR = 3
    LIGHTMAP = 4
    UNK_01 = 5
    ALPHAMAP = 6
    ENVMAP = 7
    NORMAL_DETAIL = 8
    #  HERE ends RE5 support
    ALBEDO_BLEND = 9
    VERTEX_DISPLACEMENT = 10
    VERTEX_DISPLACEMENT_MASK = 11
    HAIR_SHIFT = 12
    EMISSION = 13
    ALBEDO_BLEND_2 = 14
    HEIGHTMAP = 15
    TRANSPARENCY_MAP = 16
    NORMAL_BLEND = 17
    OCCLUSION = 18
    SPHERE = 19
    NORMAL_DETAIL_2 = 20
    INDIRECT = 21
    SPECULAR_BLEND = 22
    # UMVC3's cel-shading LUTs: ttoonmap/ttoonrevmap are the lit/unlit
    # ramps nDraw::MaterialChar samples, tindirectmapuser its user-supplied
    # indirect map.
    TOON = 23
    TOON_REVERSE = 24
    INDIRECT_USER = 25
    SHININESS = 26
    # DMC4SE's tThinMap: the translucency / back-scatter map whose
    # fThinMapColor and fThinScattering live in $Globals. Named from the
    # game's mfx (role hash 0x5F2A), 2810 texture slots in retail data.
    THIN_MAP = 27


TEX_TYPE_MAP_2 = {
    "basemap": TextureType.DIFFUSE,
    "normalmap": TextureType.NORMAL,
    "maskmap": TextureType.SPECULAR,
    "lightmap": TextureType.LIGHTMAP,
    "shadowmap": TextureType.UNK_01,
    "additionalmap": TextureType.ALPHAMAP,
    "envmap": TextureType.ENVMAP,
    "detailmap": TextureType.NORMAL_DETAIL,
    "occlusionmap": TextureType.ALBEDO_BLEND,
    "talbedomap": TextureType.DIFFUSE,
    "talbedoblendmap": TextureType.ALBEDO_BLEND,
    "talbedoblend2map": TextureType.ALBEDO_BLEND_2,
    "tnormalmap": TextureType.NORMAL,
    "tdetailnormalmap": TextureType.NORMAL_DETAIL,
    "tdetailnormalmap2": TextureType.NORMAL_DETAIL_2,
    "tspecularmap": TextureType.SPECULAR,
    "tenvmap": TextureType.ENVMAP,
    "tvtxdisplacement": TextureType.VERTEX_DISPLACEMENT,
    "tvtxdispmask": TextureType.VERTEX_DISPLACEMENT_MASK,
    "thairshiftmap": TextureType.HAIR_SHIFT,
    "temissionmap": TextureType.EMISSION,
    "theightmap": TextureType.HEIGHTMAP,
    "tlightmap": TextureType.LIGHTMAP,
    "ttransparencymap": TextureType.TRANSPARENCY_MAP,
    "tnormalblendmap": TextureType.NORMAL_BLEND,
    "tocclusionmap": TextureType.OCCLUSION,
    "tspheremap": TextureType.SPHERE,
    "tindirectmap": TextureType.INDIRECT,
    "tshadowmap": TextureType.UNK_01,  # DMC4SE (mfx tShadowMap)
    "tspecularblendmap": TextureType.SPECULAR_BLEND,
    "ttoonmap": TextureType.TOON,
    "ttoonrevmap": TextureType.TOON_REVERSE,
    "tindirectmapuser": TextureType.INDIRECT_USER,
    "tshininessmap": TextureType.SHININESS,
    "tthinmap": TextureType.THIN_MAP,
}


NODE_NAMES_TO_TYPES = {
    'Diffuse BM': TextureType.DIFFUSE,
    'Normal NM': TextureType.NORMAL,
    'Specular MM': TextureType.SPECULAR,
    'Lightmap LM': TextureType.LIGHTMAP,
    'Alpha Mask AM': TextureType.ALPHAMAP,
    'Environment CM': TextureType.ENVMAP,
    'Detail DNM': TextureType.NORMAL_DETAIL,
    'Detail 2 DNM': TextureType.NORMAL_DETAIL_2,
    'Special Map': TextureType.UNK_01,
    'Albedo Blend BM': TextureType.ALBEDO_BLEND,
    'Albedo Blend 2 BM': TextureType.ALBEDO_BLEND_2,
    'Vertex Displacement': TextureType.VERTEX_DISPLACEMENT,
    'Vertex Displacement Mask': TextureType.VERTEX_DISPLACEMENT_MASK,
    'Hair Shift': TextureType.HAIR_SHIFT,
    'Height Map': TextureType.HEIGHTMAP,
    'Emission': TextureType.EMISSION,
    'Toon Ramp': TextureType.TOON,
    'Toon Ramp Reverse': TextureType.TOON_REVERSE,
    'Indirect User': TextureType.INDIRECT_USER,
    'Shininess Map': TextureType.SHININESS,
    'Thin Map': TextureType.THIN_MAP,
}


TEX_FORMAT_MAPPER = {
    2: b"DXT1",  # FIXME: unchecked
    # DMC4SE writes its uncompressed 32-bit textures as 7 - 548 of 4437 retail
    # .tex, with payloads that are exact RGBA8 mip chains. 14 is the code albam
    # derives for an uncompressed Tex157 itself, and is not what SE uses.
    7: b"",
    14: b"",  # uncompressed
    19: b"DXT1",  # BM/Diffuse without alpha
    20: b"DXT1",  # ? env cubemap in RE1, env spheremap in RE0
    21: b"DXT5",  # BM/Diffuse, effect textures
    23: b"DXT5",  # BM/Diffuse with alpha
    24: b"DXT5",  # BM/Diffuse (UI?)
    25: b"DXT1",  # MM/Specular (DMC4SE overrides this to BC4 below)
    30: b"DXT1",  # DM/Damage
    31: b"DXT5",  # NM/Normal
    32: b"DXT5",
    35: b"DXT5",
    37: b"DXT1",  # FIXME: unchecked
    39: b"",  # uncompressed
    40: b"",  # uncompressed
    42: b"DXT5",  # BM/Diffuse, UI sprites
    43: b"DXT1",  # FIXME: unchecked
    47: b"DXT1",  # FIXME: unchecked
    "DXT1": b"DXT1",
    "DXT3": b"DXT3",
    "DXT5": b"DXT5",
    '\x15\x00\x00\x00': b"",
}

# DMC4SE's format codes come from its own nDraw::FORMAT_TYPE enum (PDB), and
# two of them are not the DXT family albam used to assume:
#
#   25 = BCX_GRAYSCALE, one BC4 channel (specular MM / thin TM textures)
#   31 = BCX_NM2, two BC4 channels (normal maps)
#
# Verified against the data: 25 carries 8 bytes per block and the values of a
# single-channel mask; 31 carries 16 and is exactly BC5, x and y in 0..127
# around a 63.5 neutral. The other codes this game uses (7 RGBA8, 19 BC1,
# 23 BC3, 30 BCX_NM1, 32 BCX_RGBI, 37 BCX_NH, 42 BCX_YCCA) already sit in a
# matching block family. The enum is engine-wide, but only DMC4SE's own files
# have been checked against it, so the override stays per app.
TEX_FORMAT_MAPPER_BY_APP = {
    "dmc4se": {25: b"ATI1", 31: b"ATI2"},
}


def tex_fourcc(app_id, compression_format):
    """The DDS fourCC for one of a game's compression_format codes."""
    override = TEX_FORMAT_MAPPER_BY_APP.get(app_id, {})
    if compression_format in override:
        return override[compression_format]
    return TEX_FORMAT_MAPPER[compression_format]


# The Tex157 code written for an uncompressed 32-bit DDS whose
# compression_format property isn't one of the uncompressed codes.
UNCOMPRESSED_COMPRESSION_FORMAT = 14

APPID_SERIALIZE_MAPPER = {
    "re0": lambda: _serialize_texture_21,
    "re1": lambda: _serialize_texture_21,
    "re5": lambda: _serialize_texture_156,
    "re6": lambda: _serialize_texture_21,
    "rev1": lambda: _serialize_texture_21,
    "rev2": lambda: _serialize_texture_21,
    "dd": lambda: _serialize_texture_21,
    "dmc4": lambda: _serialize_texture_156,
    "dmc4se": lambda: _serialize_texture_21,
    "umvc3": lambda: _serialize_texture_21,
}

APPID_TEXCLS_MAP = {
    "re0": Tex157,
    "re1": Tex157,
    "re5": Tex112,
    "re6": Tex157,
    "rev1": Tex157,
    "rev2": Tex157,
    "dd": Tex157,
    "dmc4": Tex112,
    # SE is 158/159: the 157 header byte for byte (4437 .tex and 46 .rtex
    # checked, mipmap offsets and payload sizes all consistent).
    "dmc4se": Tex157,
    "umvc3": Tex157,
}

APPID_RTEXCLS_MAP = {
    "re0": Rtex157,
    "re1": Rtex157,
    "re5": Rtex112,
    "re6": Rtex157,
    "rev1": Rtex157,
    "rev2": Rtex157,
    "dd": Rtex157,
    "dmc4": Rtex112,
    "dmc4se": Rtex157,
    "umvc3": Rtex157,
}

TEX_TYPE_MAPPER = {
    0xcd06f: TextureType.DIFFUSE,
    0x22660: TextureType.NORMAL,
    0xaa6f0: TextureType.LIGHTMAP,
    0xed1b: TextureType.SPECULAR,
    0x75a53: TextureType.NORMAL_DETAIL,
    0x64c43: TextureType.ENVMAP,
    0x1698a: TextureType.ALPHAMAP,  # tTransparencyMap
    0xff5be: TextureType.UNK_01,  # tAlbedoBlendMap
    # 0x1cb2a: TextureType.UNK_01, # ttHairShiftMap
    # 0xed93b: TextureType.UNK_01, # tEmissionMap
    # 0xa9787: TextureType.UNK_01, # tShininessMap
    # 0x39c0:  TextureType.UNK_01, # tVtxDispMask
    # 0x4934a: TextureType.UNK_01, # tVtxDisplacement
    # 0xed6be: TextureType.UNK_01, # tNormalBlendMap
    # 0x1e421: TextureType.UNK_01, # tOcclusionMap
    # 0x343f4: TextureType.UNK_01, # tSphereMap
    # 0x57C1C: TextureType.UNK_01, # not in rev2 mxt
    # 0x6ab7e: TextureType.UNK_01, # tIndirectMap
    # 0x181cf: TextureType.UNK_01, # tSpecularBlendMap
    # 0xd4694: TextureType.UNK_01, # tDetailNormalMap2
    # 0x7b571: TextureType.UNK_01, # tHeightMap
    # 0x5f2a:  TextureType.UNK_01, # tThinMap
    # 0xc3df7: TextureType.UNK_01, # not in re6 mxt
    # 0x88165: TextureType.UNK_01, # tDetailMaskMap
    # 0x7e9aa: TextureType.UNK_01, # not in re6 mxt
    # 0x62fde: TextureType.UNK_01, # not in re6 mxt
    # 0x52e1:  TextureType.UNK_01, # not in re6 mxt
}

NON_SRGB_IMAGE_TYPE = [2, 8]
# TODO: add dmc4 - "albam_custom_properties.dmc4__mod_153_material.detail_factor[1]",
# laid out like re5's. Without it DMC4 detail maps get no driver and stay at UV scale 1.
DETAIL_SCALE_PATH = {
    "re0": "albam_custom_properties.re0__globals.f_detail_normal_uv_scale",
    "re1": "albam_custom_properties.re1__globals.f_detail_normal_uv_scale",
    "re5": "albam_custom_properties.re5__mod_156_material.detail_factor[1]",
    "re6": "albam_custom_properties.re6__globals.f_detail_normal_uv_scale",
    "rev1": "albam_custom_properties.rev1__globals.f_detail_normal_uv_scale",
    "rev2": "albam_custom_properties.rev2__globals.f_detail_normal_uv_scale",
    "dd": "albam_custom_properties.dd__globals.f_detail_normal_uv_scale",
    "umvc3": "albam_custom_properties.umvc3__globals.f_detail_normal_uv_scale",
}

# The FTransparency feature value meaning "this material is opaque". Its
# albedo map's alpha channel is then not opacity - it carries whatever the
# shader wants there - so wiring that channel to the shader group's alpha
# renders the mesh away. Every other FTransparency* value does describe some
# form of transparency, so those keep the alpha link.
FTRANSPARENCY_OPAQUE = "FTransparency"

# The engine's placeholder textures. A material binding one of these is
# saying the map is deliberately absent - the same thing tex_idx 0 says, but
# spelled as a path at a real index instead, so the tex_index == 0 check in
# assign_textures() never sees it. They exist in no .arc, so they resolve to
# None like a genuinely missing texture does; matching on the path is what
# tells the two apart. Anything else that fails to resolve keeps building an
# empty image node, so a real gap still surfaces (see
# test_mod_import_textures_are_resolved) instead of being skipped silently
# alongside the placeholders.
DUMMY_TEXTURE_PATH_PREFIX = "system/texture/defaultcube"

# An .mrl texture slot stores its path in a fixed 64-byte field, ASCII and
# nul-terminated, so 63 characters is all that fits. The path stored there
# carries no extension.
MRL_TEXTURE_PATH_MAX_LEN = 63


def is_dummy_texture_path(texture_path):
    if not texture_path:
        return False
    return texture_path.replace("\\", "/").lower().startswith(DUMMY_TEXTURE_PATH_PREFIX)


# Archives that many models' materials reference textures from without
# packing their own copy. A missing texture under one of these app_ids is
# often not actually missing from the game - the shared archive just hasn't
# been loaded yet. REV2's Core.arc is the one #support sees over and over
# (hair losing its sheen): users chase the shader or the export instead of
# just loading Core.arc first, because nothing in the UI points at it (#374).
KNOWN_SHARED_TEXTURE_ARCHIVES = {
    "rev2": "Core.arc",
}

# How many of the missing paths to actually list in the warning - the count
# alone matters more once there are dozens of them (one shared archive not
# loaded can affect every texture slot in a model).
MAX_REPORTED_MISSING_TEXTURE_PATHS = 5

# Missing textures collected across one import operation - a single file or
# an entire batch-imported folder - so the import operator can report them
# once at the end (see ALBAM_OT_Import in blender_ui/import_panel.py)
# instead of each one only ever reaching the console. Keyed by
# (app_id, texture_path) to de-duplicate: the same shared texture is
# typically referenced by many materials, and reporting it once per
# reference would make the count meaningless.
_missing_textures = []
_missing_texture_keys = set()


def reset_missing_textures():
    """Call once at the start of an import operation, before anything is
    imported."""
    _missing_textures.clear()
    _missing_texture_keys.clear()


def record_missing_texture(app_id, texture_path):
    key = (app_id, texture_path)
    if key in _missing_texture_keys:
        return
    _missing_texture_keys.add(key)
    _missing_textures.append(key)


def get_missing_textures():
    """The (app_id, texture_path) pairs recorded since the last reset, in
    the order they were first encountered."""
    return list(_missing_textures)


def build_missing_textures_report(missing):
    """A single user-facing warning for the textures `missing` ([(app_id,
    texture_path), ...], as returned by get_missing_textures()) names, or
    None if there is nothing to report.
    """
    if not missing:
        return None

    app_ids_seen = {app_id for app_id, _ in missing}
    paths = [texture_path for _, texture_path in missing]

    shown = paths[:MAX_REPORTED_MISSING_TEXTURE_PATHS]
    remainder = len(paths) - len(shown)
    message = f"{len(paths)} texture(s) referenced by imported materials were not found: " + ", ".join(shown)
    if remainder > 0:
        message += f" (+{remainder} more)"

    archive_hints = sorted({
        KNOWN_SHARED_TEXTURE_ARCHIVES[app_id] for app_id in app_ids_seen
        if app_id in KNOWN_SHARED_TEXTURE_ARCHIVES
    })
    if archive_hints:
        pronoun = "it" if len(archive_hints) == 1 else "them"
        message += (
            ". These are usually in " + " and ".join(archive_hints) + f"; load {pronoun} before importing."
        )

    return message


@blender_registry.register_import_function(app_id="re5", extension="tex", albam_asset_type="TEXTURE")
def import_texture(vfile: VirtualFile, context: bpy.types.Context) -> bpy.types.Image:
    app_id = vfile.app_id
    TexCls = APPID_TEXCLS_MAP[app_id]
    tex = parse(TexCls, vfile.get_bytes(), app_id)
    dds = convert_tex_to_dds(tex)

    bl_image = bpy.data.images.new(f"{vfile.display_name}.dds", tex.width, tex.height)
    bl_image.source = "FILE"
    bl_image.pack(data=dds, data_len=len(dds))

    custom_properties = bl_image.albam_custom_properties.get_custom_properties_for_appid(app_id)
    custom_properties.set_from_source(tex)

    return bl_image


def convert_tex_to_dds(tex: [Tex112, Tex157]) -> bytes:
    compression_fmt = tex_fourcc(tex.app_id, tex.compression_format)
    dds_header = DDSHeader(
        dwHeight=tex.height,
        dwWidth=tex.width,
        pixelfmt_dwFourCC=compression_fmt,
        dwMipMapCount=tex.num_mipmaps_per_image
    )
    dds_header.set_constants()
    dds_header.set_variables(compressed=bool(compression_fmt), cubemap=tex.num_images > 1)
    dds_header.data = tex.dds_data
    # Tex112 files (RE5, DMC4) halve each level's block count, which for a
    # non-power-of-two image leaves fewer blocks than DDS readers expect.
    # Tex157 files lay their levels out as DDS files do.
    dds = bytes(dds_header) + dds_header.data_in_dds_spec_layout()

    return dds


def _new_dmc4se_normal_image(name, dds, width, height, compression_format):
    """Build a regular DirectX RGBA normal image from DMC4SE compression data."""
    if compression_format == 31:
        rgba = bcn.decode_dmc4se_normal(dds, width, height)
    else:
        # The three observed code-30 normal maps use BCX_NM1/BC1 and already
        # carry a standard RGB normal vector; only decode their BC1 blocks.
        rgba = bcn.decode_level(b"DXT1", dds[128:], width, height)
    png_bytes = _encode_rgba_png(width, height, rgba.tobytes())
    bl_image = bpy.data.images.new(name, width, height, alpha=True)
    bl_image.source = "FILE"
    bl_image.pack(data=png_bytes, data_len=len(png_bytes))
    bl_image.colorspace_settings.name = "Non-Color"
    # Layout 1 is a standard red/green normal map; the shader still flips Y
    # for the DirectX convention used by MT Framework.
    bl_image[NORMAL_IMAGE_LAYOUT] = 1
    return bl_image


def _new_dmc4se_grayscale_image(name, dds, width, height):
    """Decode a DMC4SE BC4/ATI1 texture to a grayscale PNG image."""
    rgba = bcn.decode_level(b"ATI1", dds[128:], width, height)
    png_bytes = _encode_rgba_png(width, height, rgba.tobytes())
    bl_image = bpy.data.images.new(name, width, height, alpha=True)
    bl_image.source = "FILE"
    bl_image.pack(data=png_bytes, data_len=len(png_bytes))
    bl_image.colorspace_settings.name = "Non-Color"
    return bl_image


def _encode_rgba_png(width, height, rgba_bytes):
    """Encode top-down RGBA8 pixels as an in-memory PNG for Blender to pack."""
    row_stride = width * 4
    scanlines = b"".join(
        b"\x00" + rgba_bytes[y * row_stride:(y + 1) * row_stride]
        for y in range(height)
    )
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data)))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(scanlines, 1)) + chunk(b"IEND", b""))


def build_blender_textures(app_id, context, parsed_mod, mrl=None, *, root_id):
    textures = []

    src_textures = getattr(parsed_mod.materials_data, "textures", None) or getattr(mrl, "textures", None)
    if not src_textures:
        return textures
    TexCls = APPID_TEXCLS_MAP[app_id]
    RtexCls = APPID_RTEXCLS_MAP[app_id]

    for i, texture_slot in enumerate(src_textures):
        texture_path = getattr(texture_slot, "texture_path", None) or texture_slot
        texture_type = getattr(texture_slot, "type_hash", None)
        is_rtex = False
        ext = ".tex"
        if RtexCls == Rtex157 and texture_type == 2013850128:
            is_rtex = True
            ext = ".rtex"
        # Candidate extensions for the same logical texture, in preference
        # order: re5/dmc4 (Rtex112) store it as either ".tex" or ".rtex", and so
        # does DMC4SE - its .mrl marks every slot as a plain rTexture even where
        # the file on disk is an .rtex (only 3 of its 41261 slots carry the
        # render-target hash the branch above keys on).
        candidates = [(ext, is_rtex)]
        if RtexCls == Rtex112 or app_id == "dmc4se":
            candidates.append((".rtex", True))
        # Two passes, strict first, mirroring _infer_mrl: root_id prefers
        # the model's own mounted root, but a tolerant lookup on the
        # *first* candidate can fall back cross-root and win before the
        # second candidate under the model's own root is ever tried (two
        # same-named archives, one holding "x.tex", the model's own only
        # "x.rtex") - exactly the failure issue #294 describes. The strict
        # pass considers every candidate under root_id alone before any
        # cross-root fallback; the tolerant pass then preserves
        # get_vfile's fallback for a texture genuinely mounted as its own
        # root elsewhere.
        tex_bytes = None
        for strict in (True, False):
            for cand_ext, cand_is_rtex in candidates:
                try:
                    texture_vfile = context.scene.albam.vfs.get_vfile(
                        app_id, texture_path + cand_ext, root_id=root_id, strict=strict)
                    tex_bytes = texture_vfile.get_bytes()
                except KeyError:
                    continue
                if tex_bytes:
                    is_rtex = cand_is_rtex
                    break
            if tex_bytes:
                break
        if not tex_bytes:
            # Both cases append None - assign_textures() tells them apart by
            # the path, and only the placeholder is skipped there.
            if not is_dummy_texture_path(texture_path):
                print(f"texture_path {texture_path} not found in arc")
                record_missing_texture(app_id, texture_path)
            textures.append(None)
            continue
        TexOrRtexCls = RtexCls if is_rtex else TexCls
        tex = parse(TexOrRtexCls, tex_bytes, app_id)
        if not is_rtex:
            try:
                dds = convert_tex_to_dds(tex)
            except Exception as err:
                # TODO: log this instead of printing it
                print(f'Error converting "{texture_path}" to dds: {err}')
                textures.append(None)
                continue

        tex_name = PureWindowsPath(texture_path).name
        is_dmc4se_grayscale = not is_rtex and app_id == "dmc4se" and tex.compression_format == 25
        is_dmc4se_normal = not is_rtex and app_id == "dmc4se" and tex.compression_format in (30, 31)
        if is_rtex:
            bl_image = bpy.data.images.new(f"{tex_name}.rtex", tex.width, tex.height)
            bl_image.generated_type = 'UV_GRID'
            bl_image.albam_asset.app_id = app_id
            bl_image.albam_asset.relative_path = texture_path + ".rtex"
            bl_image.albam_asset.extension = "rtex"
        else:
            if is_dmc4se_grayscale:
                bl_image = _new_dmc4se_grayscale_image(
                    f"{tex_name}.png", dds, tex.width, tex.height)
            elif is_dmc4se_normal:
                bl_image = _new_dmc4se_normal_image(
                    f"{tex_name}.png", dds, tex.width, tex.height, tex.compression_format)
            else:
                bl_image = bpy.data.images.new(f"{tex_name}.dds", tex.width, tex.height)
                bl_image.source = "FILE"
                bl_image.pack(data=dds, data_len=len(dds))

            bl_image.albam_asset.original_bytes = tex_bytes
            bl_image.albam_asset.app_id = app_id
            bl_image.albam_asset.relative_path = texture_path + ".tex"
            bl_image.albam_asset.extension = "tex"

        custom_properties = bl_image.albam_custom_properties.get_custom_properties_for_appid(app_id)
        custom_properties.set_from_source(tex)

        textures.append(bl_image)

    if len(src_textures) != len(textures):
        import ntpath
        from pprint import pprint
        a = {ntpath.basename(t.texture_path) for t in src_textures}
        b = {t.name for t in textures if t}
        pprint(list(zip(sorted(a), sorted(b))))
        pprint(sorted(b))
    return textures


def assign_textures(app_id, mtfw_material, bl_material, textures, mrl):
    detail_scale = DETAIL_SCALE_PATH.get(app_id, None)
    if not mrl:
        old_assignment(mtfw_material, bl_material, textures, detail_scale=detail_scale)
        return
    features = (bl_material.albam_custom_properties
                .get_custom_properties_secondary_for_appid(app_id)
                .get("features"))
    link_albedo_alpha = (
        features is None or features.f_transparency_param != FTRANSPARENCY_OPAQUE)
    # Export only writes a set_texture command for a slot that has an image
    # node linked, so an app that exports needs an (empty) node for every
    # dummy slot too - dropping the command breaks the shader in game.
    # Import-only apps skip them, so the socket keeps the shader group's
    # default instead of an empty node driving it with black.
    keep_dummy_slots = (app_id, "mod") in blender_registry.export_registry
    set_texture_resources = [(r, i) for i, r in enumerate(mtfw_material.resources)
                             if r.cmd_type == Mrl.CmdType.set_texture]
    assert len(mrl.textures) == len(textures), f"{len(mrl.textures)} != {len(textures)}"
    for ri, (resource, i) in enumerate(set_texture_resources):
        tex_index = resource.value_cmd.tex_idx
        real_tex_index = tex_index - 1
        try:
            resource.shader_object_hash.name
        except AttributeError:
            print(resource.shader_object_hash)
            continue
        tex_type_mtfw = resource.shader_object_hash.name
        try:
            tex_type_blender = TEX_TYPE_MAP_2.get(tex_type_mtfw)
            if not tex_type_blender:
                print("         Unknown tex type: ", tex_type_mtfw)
                continue

            if tex_index == 0:
                # Index 0 is the engine's dummy texture: the material is
                # saying this map is deliberately absent.
                if not keep_dummy_slots:
                    continue
                texture_target = None
            else:
                texture_target = textures[real_tex_index]
                if texture_target is None and not keep_dummy_slots and is_dummy_texture_path(
                        getattr(mrl.textures[real_tex_index], "texture_path", None)):
                    # Same case as tex_index == 0 above, just spelled as a path.
                    continue

            texture_node = bl_material.node_tree.nodes.new("ShaderNodeTexImage")
            if texture_target is not None:
                texture_node.image = texture_target
            texture_code_to_blender_texture(tex_type_blender.value, texture_node, bl_material,
                                            link_albedo_alpha=link_albedo_alpha, detail_scale=detail_scale)
            if texture_node.image and tex_type_blender.value in NON_SRGB_IMAGE_TYPE:
                try:
                    texture_node.image.colorspace_settings.name = "Non-Color"
                except AttributeError:
                    print("Missing texture")
        except IndexError:
            print(f"tex_index {tex_index} not found. Texture len(): {len(textures)}")
            continue


def old_assignment(mtfw_material, bl_material, textures, from_mrl=False, detail_scale=None):
    for texture_type in TextureType:
        if texture_type.value > 8:
            break
        tex_index = _find_texture_index(mtfw_material, texture_type, from_mrl)
        if tex_index == 0:
            continue
        try:
            texture_target = textures[tex_index - 1]
        except IndexError:
            print(f"tex_index {tex_index} not found. Texture len(): {len(textures)}")
            continue
        if texture_target is None:
            # This means the conversion failed before
            continue
        texture_node = bl_material.node_tree.nodes.new("ShaderNodeTexImage")
        texture_node.image = texture_target
        texture_code_to_blender_texture(
            texture_type.value,
            texture_node,
            bl_material,
            detail_scale=detail_scale
        )
        # change color settings for normal and detail maps
        if texture_node.image and texture_type.value in NON_SRGB_IMAGE_TYPE:
            texture_node.image.colorspace_settings.name = "Non-Color"


def _find_texture_index(mtfw_material, texture_type, from_mrl=False):
    tex_index = 0
    tex_slot = ""
    for tex_type, tex_value in TEX_TYPE_MAP_2.items():
        if tex_value == texture_type:
            tex_slot = tex_type
            break
    tex_index = getattr(mtfw_material, tex_slot, 0)  # TODO: fix slots for DMC4
    return tex_index


def _link_detail_factor_driver(mapping_node, blender_material, data_path):
    """Set blender driver for detail map UV scale from material props"""
    for axis in range(3):
        driver = mapping_node.inputs[3].driver_add("default_value", axis)
        variable = driver.driver.variables.new()
        variable.name = "detail_multiplier"
        target = variable.targets[0]
        target.id_type = "MATERIAL"
        target.id = blender_material
        target.data_path = data_path
        driver.driver.expression = variable.name


def _normal_layout_of(blender_texture_node):
    """Return one shader layout: 0 alpha-X, 1 standard RGB, or 2 legacy BC5."""
    image = blender_texture_node.image
    if image is None:
        return 0
    if NORMAL_IMAGE_LAYOUT in image:
        return int(image[NORMAL_IMAGE_LAYOUT])
    data = image.packed_file.data if image is not None and image.packed_file else None
    if not data or data[:4] != b"DDS " or len(data) < 128:
        return 0
    fourcc = data[84:88]
    if fourcc == b"ATI2":
        return 2
    if fourcc in (b"DXT1", b"BC1"):
        return 1
    return 0


def _set_normal_layout(blender_texture_node, shader_node_grp):
    """Set the shader group's single normal layout switch for this image."""
    if "Normal Layout" in shader_node_grp.inputs:
        shader_node_grp.inputs["Normal Layout"].default_value = _normal_layout_of(blender_texture_node)


def texture_code_to_blender_texture(texture_code, blender_texture_node, blender_material,
                                    link_albedo_alpha=True, detail_scale=None):
    """
    Function for detecting texture type and map it to blender shader sockets
    texture_code : index for detecting type of a texture
    blender_texture_node : image texture node
    blender_material : shader material
    link_albedo_alpha : whether the albedo map's alpha channel is this
        material's opacity (see FTRANSPARENCY_OPAQUE)
    """
    # blender_texture_node.use_map_alpha = True
    shader_node_grp = blender_material.node_tree.nodes.get("MTFrameworkGroup")
    link = blender_material.node_tree.links.new

    if texture_code == 1:
        # Diffuse _BM
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Diffuse BM"])
        if link_albedo_alpha:
            link(blender_texture_node.outputs["Alpha"], shader_node_grp.inputs["Alpha BM"])
        blender_texture_node.location = (-300, 350)
        # blender_texture_node.use_map_color_diffuse = True
    elif texture_code == 2:
        # Normal _NM
        blender_texture_node.location = (-300, 0)
        link(blender_texture_node.outputs["Color"],
             shader_node_grp.inputs["Normal NM"])
        link(blender_texture_node.outputs["Alpha"],
             shader_node_grp.inputs["Alpha NM"])
        _set_normal_layout(blender_texture_node, shader_node_grp)

    elif texture_code == 3:
        # Specular _MM
        blender_texture_node.location = (-300, -350)
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Specular MM"])

    elif texture_code == 4:
        # Lightmap _LM
        blender_texture_node.location = (-300, -700)
        uv_map_node = blender_material.node_tree.nodes.new("ShaderNodeUVMap")
        uv_map_node.location = (-500, -700)
        uv_map_node.uv_map = "uv2"
        link(uv_map_node.outputs[0], blender_texture_node.inputs[0])
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Lightmap LM"])
        shader_node_grp.inputs["Use Lightmap"].default_value = 1

    elif texture_code == 5:
        # Lightmap with Alpha mask in Re5
        blender_texture_node.location = (-300, -1050)
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Special Map"])

    elif texture_code == 6:
        # Alpha mask _AM
        blender_texture_node.location = (-300, -1400)
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Alpha Mask AM"])
        shader_node_grp.inputs["Use Alpha Mask"].default_value = 1

    elif texture_code == 7:
        # Enviroment _CM
        blender_texture_node.location = (-800, -350)
        link(blender_texture_node.outputs['Color'], shader_node_grp.inputs["Environment CM"])

    elif texture_code == 8:
        # Detail normal map
        blender_texture_node.location = (-300, -1750)
        tex_coord_node = blender_material.node_tree.nodes.new("ShaderNodeTexCoord")
        tex_coord_node.location = (-700, -1750)
        mapping_node = blender_material.node_tree.nodes.new("ShaderNodeMapping")
        mapping_node.location = (-500, -1750)

        link(tex_coord_node.outputs[2], mapping_node.inputs[0])
        link(mapping_node.outputs[0], blender_texture_node.inputs[0])
        link(blender_texture_node.outputs["Color"],
             shader_node_grp.inputs["Detail DNM"])
        link(blender_texture_node.outputs["Alpha"],
             shader_node_grp.inputs["Alpha DNM"])
        _set_normal_layout(blender_texture_node, shader_node_grp)

        shader_node_grp.inputs["Use Detail Map"].default_value = 1
        if detail_scale:
            _link_detail_factor_driver(
                mapping_node,
                blender_material,
                detail_scale,
            )

    elif texture_code == 9:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Albedo Blend BM"])
        blender_texture_node.location = (-600, 350)

    elif texture_code == 14:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Albedo Blend 2 BM"])
        blender_texture_node.location = (-900, 350)

    elif texture_code == 10:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Vertex Displacement"])
        blender_texture_node.location = (-600, -1800)

    elif texture_code == 11:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Vertex Displacement Mask"])
        blender_texture_node.location = (-600, -1850)

    elif texture_code == 12:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Hair Shift"])
        blender_texture_node.location = (-600, -1900)

    elif texture_code == 13:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Emission"])
        blender_texture_node.location = (-600, -1950)

    elif texture_code == 15:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Height Map"])
        blender_texture_node.location = (-600, -700)

    elif texture_code == 20:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Detail 2 DNM"])
        blender_texture_node.location = (-600, -800)

    elif texture_code == 23:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Toon Ramp"])
        blender_texture_node.location = (-600, -2000)

    elif texture_code == 24:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Toon Ramp Reverse"])
        blender_texture_node.location = (-600, -2050)

    elif texture_code == 25:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Indirect User"])
        blender_texture_node.location = (-600, -2100)

    elif texture_code == 26:
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Shininess Map"])
        blender_texture_node.location = (-600, -2150)

    elif texture_code == 27:
        # Thin map: held, not wired into the BSDF - the preview shader does
        # not model back-scattering, same as the toon ramps.
        link(blender_texture_node.outputs["Color"], shader_node_grp.inputs["Thin Map"])
        blender_texture_node.location = (-600, -2200)

    else:
        print("texture_code not supported", texture_code)


def serialize_textures(app_id, bl_materials):
    # XXX Only works with `MT Framework shader`, and no checks performed yet
    exported_textures = get_bl_teximage_nodes(bl_materials)
    serialize_func = APPID_SERIALIZE_MAPPER[app_id]()

    bad_appid = []
    too_long = []
    for im_name, data in exported_textures.items():
        bl_im = data["image"]
        if bl_im.albam_asset.app_id != app_id:
            bad_appid.append((im_name, bl_im.albam_asset.app_id))
        # the extension doesn't matter here, only what goes in the .mrl slot
        path_no_ext = _handle_relative_path(data["image"]).rpartition(".")[0]
        if len(path_no_ext) > MRL_TEXTURE_PATH_MAX_LEN:
            too_long.append((im_name, path_no_ext))
    if bad_appid:
        raise AlbamCheckFailure(
            f"Some images have an app_id that doesn't match the exported app ({app_id})",
            details=f"Images: {bad_appid}",
            solution="Go to Image Editor -> Albam and select the proper app_id for each image listed above"
        )
    if too_long:
        paths = [f"{im_name} -> {path} ({len(path)} characters)" for im_name, path in too_long]
        raise AlbamCheckFailure(
            "Some images have a relative path too long to store in a material file "
            f"(max {MRL_TEXTURE_PATH_MAX_LEN} characters, without the extension)",
            details=f"Images: {paths}",
            solution=("Go to Image Editor -> Albam and shorten the relative path of each image "
                      "listed above. Images with no relative path set use their image name "
                      "instead, so renaming the image also works"),
        )

    for dict_tex in exported_textures.values():
        vfile = serialize_func(app_id, dict_tex)
        dict_tex["serialized_vfile"] = vfile
    _merge_same_path_textures(app_id, exported_textures)
    _warn_about_compression_formats(exported_textures)

    return exported_textures


def _warn_about_compression_formats(exported_textures):
    warnings = [d["compression_warning"] for d in exported_textures.values() if d.get("compression_warning")]
    if not warnings:
        return
    from ...blender_ui.tools_panel import show_message_box
    preview = "; ".join(warnings[:3])
    if len(warnings) > 3:
        preview += f"; +{len(warnings) - 3} more"
    show_message_box(preview, title="Warning", icon='ERROR')


def _merge_same_path_textures(app_id, exported_textures):
    """Images that export to the same path (typically `pl_VTF` and
    `pl_VTF.001`, the same game texture imported twice) and serialize to the
    same bytes are one texture: every one of them is given the first one's
    vfile, so it's written once and every material slot still points at
    that path. Same path with different bytes is a real conflict.
    """
    first_by_path = {}
    conflicts = []
    for im_name, dict_tex in exported_textures.items():
        vfile = dict_tex["serialized_vfile"]
        first = first_by_path.setdefault(vfile.relative_path, (im_name, dict_tex))
        if first[1] is dict_tex:
            continue
        first_name, first_dict = first
        if first_dict["serialized_vfile"].data_bytes == vfile.data_bytes:
            dict_tex["serialized_vfile"] = first_dict["serialized_vfile"]
            continue
        differences = _describe_texture_differences(app_id, first_dict["image"], dict_tex["image"])
        conflicts.append(f"'{first_name}' and '{im_name}' -> {vfile.relative_path}: {differences}")

    if conflicts:
        raise AlbamCheckFailure(
            "Some images export to the same texture path but would write different textures there",
            details="; ".join(conflicts),
            solution=("If both images are meant to be the same game texture, make them match: "
                      "point the second image's material slots at the first image (or copy its "
                      "DDS and its settings in Image Editor -> Albam). If one of them is a "
                      "texture you edited, use that image in every material that uses this path"),
        )


def _describe_texture_differences(app_id, im_a, im_b):
    differences = []
    if tuple(im_a.size) != tuple(im_b.size):
        differences.append(f"size {im_a.size[0]}x{im_a.size[1]} vs {im_b.size[0]}x{im_b.size[1]}")

    props_a = im_a.albam_custom_properties.get_custom_properties_for_appid(app_id)
    props_b = im_b.albam_custom_properties.get_custom_properties_for_appid(app_id)
    for name in props_a.__annotations__:
        value_a, value_b = getattr(props_a, name), getattr(props_b, name)
        if value_a != value_b:
            differences.append(f"{name} {value_a} vs {value_b}")

    if _image_bytes(im_a) != _image_bytes(im_b):
        differences.append("different pixel data")

    return ", ".join(differences) or "different exported .tex data"


def _image_bytes(bl_im):
    if bl_im.packed_file:
        return bl_im.packed_file.data
    try:
        with open(bpy.path.abspath(bl_im.filepath), "rb") as f:
            return f.read()
    except OSError:
        return None


def _check_is_power_of_two(image):
    for i in range(2):
        if image.size[i] > 0 and image.size[i] & (image.size[i] - 1) != 0:
            print(f"Warning: Image {image.name} is not a power of two size.")
            break


def _serialize_texture_156(app_id, dict_tex):
    bl_im = dict_tex["image"]
    custom_properties = bl_im.albam_custom_properties.get_custom_properties_for_appid(app_id)
    is_rtex = custom_properties.render_target
    _check_is_power_of_two(bl_im)

    if is_rtex:
        tex = Rtex112(app_id)
        tex.id_magic = b"RTX\x00"
        tex.version = 112
        # tex.revision = 514
        tex.num_mipmaps_per_image = int(math.log(max(bl_im.size[0], bl_im.size[1]), 2)) + 1
        tex.num_images = 1
        tex.width = bl_im.size[0]
        tex.height = bl_im.size[1]
        # tex.reserved = 0
        tex.compression_format = b"\x15\x00\x00\x00".decode("ascii")
        dds_data_len = 0
    else:
        dds_header = DDSHeader.from_bl_image(bl_im)
        tex = Tex112(app_id)
        tex.id_magic = b"TEX\x00"
        tex.version = 112
        #  revision = 34
        # if dds_header.image_count > 1:
        #    revision = 3
        # tex.revision = revision
        tex.num_mipmaps_per_image = dds_header.dwMipMapCount
        tex.num_images = dds_header.image_count
        tex.width = bl_im.size[0]
        tex.height = bl_im.size[1] // dds_header.image_count  # cubemaps are a vertical strip in Blender

        fmt = dds_header.pixelfmt_dwFourCC.decode()
        if fmt == "":
            fmt = b"\x15\x00\x00\x00".decode("ascii")
        tex.compression_format = fmt
        tex.cube_faces = [] if dds_header.image_count == 1 else _calculate_cube_faces_data(tex)
        # Tex112 files halve each level's block count, see convert_tex_to_dds()
        tex.mipmap_offsets = dds_header.calculate_mimpap_offsets(tex.size_before_data_, halved_blocks=True)
        tex.dds_data = dds_header.data_in_halved_blocks_layout()
        dds_data_len = len(tex.dds_data)
    tex.padding = 0
    custom_properties.set_to_dest(tex)

    check_recursive(tex)

    final_size = tex.size_before_data_ + dds_data_len
    stream = KaitaiStream(io.BytesIO(bytearray(final_size)))
    tex._write(stream)
    relative_path = _handle_relative_path(bl_im, custom_properties.render_target)
    vf = VirtualFileData(app_id, relative_path, data_bytes=stream.to_byte_array())
    return vf


def _retarget_dds_for_app(app_id, dds_header, custom_properties):
    """Re-encode a DDS into BC4/BC5 when the game's compression code needs one.

    DMC4SE stores normal maps as BC5 (BCX_NM2, code 31) and specular/thin maps as
    BC4 (BCX_GRAYSCALE, code 25), and Blender's image encoder does not write
    those formats. An image that is already ATI1/ATI2 is returned untouched;
    edited standard normal images are decoded per level and encoded here.

    A normal map that is not already ATI2 is read as a standard tangent-space one:
    x in red, y in green, 0.5 meaning zero. The game's stored value is
    (n + 1) * 255/4, so each component is shifted to the game's 63.5 midpoint
    and its range is halved on the way out - see bcn.py.
    """
    code = custom_properties.compression_format
    try:
        target = tex_fourcc(app_id, code)
    except KeyError:
        return dds_header
    if target not in (b"ATI1", b"ATI2") or dds_header.pixelfmt_dwFourCC == target:
        return dds_header
    return bcn.reencode_dds(dds_header, target)


def _serialize_texture_21(app_id, dict_tex):
    bl_im = dict_tex["image"]
    custom_properties = bl_im.albam_custom_properties.get_custom_properties_for_appid(app_id)
    is_rtex = custom_properties.render_target

    if is_rtex:
        tex = Rtex157(app_id)
        tex.id_magic = b"RTX\x00"
        # tex.num_mipmaps_per_image = int(math.log(max(bl_im.size[0], bl_im.size[1]), 2)) + 1
        tex.num_mipmaps_per_image = 1
        dds_data_size = 0
    else:
        dds_header = DDSHeader.from_bl_image(bl_im)
        dds_header = _retarget_dds_for_app(app_id, dds_header, custom_properties)
        tex = Tex157(app_id)
        tex.id_magic = b"TEX\x00"

    tex.width = bl_im.size[0]
    if is_rtex:
        if custom_properties.type == "0x6":
            tex.num_images = 6
        else:
            tex.num_images = 1  # curently hardcoded
        tex.height = bl_im.size[1]
    else:
        tex.num_images = dds_header.image_count
        tex.height = bl_im.size[1] // dds_header.image_count  # cubemaps are a vertical strip in Blender
        tex.num_mipmaps_per_image = dds_header.dwMipMapCount

    if not is_rtex:
        tex.cube_faces = [] if dds_header.image_count == 1 else _calculate_cube_faces_data(tex)
        tex.mipmap_offsets = dds_header.calculate_mimpap_offsets(tex.size_before_data_)
        tex.dds_data = dds_header.data_in_dds_spec_layout()
        dds_data_size = len(tex.dds_data)

    custom_properties.set_to_dest(tex)
    # A texture with no .tex of its own has no header, and the version (plus the
    # byte after it, which is that field's high byte) is supplied by the image's
    # albam custom properties - the Autoset texture params tool fills them for the
    # selected app. Refusing here is deliberate: filling the value per app in the
    # exporter would duplicate that table and quietly hide a texture whose header
    # nobody set.
    if not getattr(tex, "version", None):
        raise AlbamCheckFailure(
            message="The texture header has no version",
            details=("Nothing in the scene supplies a .tex version for this image, "
                     "which a texture created in Blender does not carry."),
            solution=("Select the model and run Tools > Autoset texture params, "
                      "which sets the version (and the byte after it) for the "
                      "selected app, then export again."),
        )
    if not is_rtex:
        tex.compression_format, warning = _resolve_compression_format_21(
            app_id, dict_tex, custom_properties.compression_format, dds_header)
        dict_tex["compression_warning"] = warning
    check_recursive(tex)

    final_size = tex.size_before_data_ + dds_data_size
    stream = KaitaiStream(io.BytesIO(bytearray(final_size)))
    tex._write(stream)
    relative_path = _handle_relative_path(bl_im, is_rtex)
    vf = VirtualFileData(app_id, relative_path, data_bytes=stream.to_byte_array())
    return vf


def _resolve_compression_format_21(app_id, dict_tex, prop_format, dds_header):
    """The compression_format to write for a Tex157 texture, and a warning
    or None.

    The DDS header decides the block format (TEX_FORMAT_MAPPER's family:
    DXT1, DXT5 or uncompressed). Several codes share a family (e.g. 24 for
    diffuse with alpha, 31 for normal maps, both DXT5), so the image's
    property picks the code when it belongs to that family. When it doesn't,
    the game would read the pixel data with the wrong layout, so a code is
    derived from the header and the texture slot instead.
    """
    fourcc = dds_header.pixelfmt_dwFourCC
    try:
        prop_fourcc = tex_fourcc(app_id, prop_format)
    except KeyError:
        prop_fourcc = None
    if prop_fourcc == fourcc:
        return prop_format, None

    bl_im = dict_tex["image"]
    dds_format = _describe_dds_format(dds_header)
    derived = _derive_compression_format_21(app_id, dict_tex, dds_header)
    if derived is None:
        raise AlbamCheckFailure(
            f"Image '{bl_im.name}' is a DDS format this game's textures can't use",
            details=(f"Image: {bl_im.name}, DDS holds: {dds_format}, "
                     f"compression_format property: {prop_format}"),
            solution=("Save the DDS as DXT1/BC1 (no alpha, specular) or DXT5/BC3 (alpha, normal maps), "
                      "without the DX10 header, or use a PNG/TGA and let export encode it"),
        )
    warning = (f"{bl_im.name}: compression_format {prop_format} doesn't match its DDS ({dds_format}), "
               f"exported as {derived}")
    return derived, warning


def _derive_compression_format_21(app_id, dict_tex, dds_header):
    fourcc = dds_header.pixelfmt_dwFourCC
    if fourcc in (b"ATI1", b"ATI2"):
        # one/two-channel block format: only an app whose table knows it can
        # name the code, and then it is the code that fourCC maps to there
        for code, mapped in TEX_FORMAT_MAPPER_BY_APP.get(app_id, {}).items():
            if mapped == fourcc:
                return code
        return None
    if fourcc in (b"DXT1", b"DXT5"):
        texture_slot = _texture_slot_for_image(dict_tex)
        return _choose_export_compression_format(app_id, texture_slot, has_alpha=fourcc == b"DXT5")
    if not fourcc and dds_header.pixelfmt_dwRGBBitCount == 32:
        return UNCOMPRESSED_COMPRESSION_FORMAT
    return None


def _describe_dds_format(dds_header):
    fourcc = dds_header.pixelfmt_dwFourCC
    if fourcc == b"DX10":
        dxgi_format = int.from_bytes(dds_header.data[:4], "little")
        return f"DX10 header, DXGI format {dxgi_format}"
    if fourcc:
        return fourcc.decode("ascii", "replace")
    return f"uncompressed {dds_header.pixelfmt_dwRGBBitCount}-bit"


def _handle_relative_path(bl_im, render_target=False):
    path = bl_im.albam_asset.relative_path or bl_im.name
    before, _, after = path.rpartition(".")
    if render_target:
        ext = "rtex"
    else:
        ext = "tex"
    if not before:
        path = f"{path}.{ext}"
    else:
        path = f"{before}.{ext}"
    return path


def _calculate_cube_faces_data(tex):
    # TODO: get real data
    # It seems having null data doesn't
    # affect the game much
    cube_faces = []
    for _ in range(3):
        cb = tex.CubeFace(_parent=tex, _root=tex._root)
        cb.field_00 = 0
        cb.negative_co = [0, 0, 0]
        cb.positive_co = [0, 0, 0]
        cb.uv = [0, 0]
        cube_faces.append(cb)
    return cube_faces


@blender_registry.register_custom_properties_image("tex_112", ("re5", "dmc4",))
@blender_registry.register_blender_prop
class Tex112CustomProperties(bpy.types.PropertyGroup):
    texture_type: bpy.props.EnumProperty(  # noqa: F821
        name="Texture Type",
        items=[
            ("0x0", "Undefined", "", 1),  # noqa: F821
            ("0x1", "1D", "", 2),
            ("0x2", "2D", "", 3),
            ("0x3", "2D Cube", "", 4),
            ("0x4", "3D", "", 5),
        ],
        default="0x2",
        options=set()
    )
    encoded_type: bpy.props.EnumProperty(  # noqa: F821
        name="Encode Type",
        items=[
            ("0x0", "None", "", 1),
            ("0x1", "RGBI", "", 2),  # noqa: F821
            ("0x2", "RGBY", "", 3),  # noqa: F821
            ("0x3", "RGBN", "", 4),  # noqa: F821
            ("0x4", "Pal8", "", 5),  # noqa: F821
        ],
        default="0x2",
        options=set()
    )
    attr: bpy.props.EnumProperty(
        name="Attribute",   # noqa: F821
        items=[
            ("0x0", "FillMargin", "", 1),  # noqa: F821
            ("0x1", "Grayscale", "", 2),  # noqa: F821
            ("0x2", "Nuki", "", 3),  # noqa: F821
            ("0x3", "Dither", "", 4),  # noqa: F821
            ("0x4", "RGBI Encoded", "", 5),
        ],
        default="0x0",
        options=set()
    )
    depth: bpy.props.IntProperty(
        name="Depth",  # noqa: F821
        default=0,
    )
    depend_screen: bpy.props.BoolProperty(  # noqa: F821
        name="Depend on Screen",
        description="Does this texture depend on screen resolution?",
        default=False,
    )
    render_target: bpy.props.BoolProperty(  # noqa: F821
        name="Render Target",
        description="Is this texture a render target?",
        default=False,
    )
    red: bpy.props.FloatProperty(default=0.7)
    green: bpy.props.FloatProperty(default=0.7)
    blue: bpy.props.FloatProperty(default=0.7)
    alpha: bpy.props.FloatProperty(default=0.7)

    # XXX copy paste in mesh, material
    def set_from_source(self, mesh):
        # XXX assume only properties are part of annotations
        for attr_name in self.__annotations__:
            self.copy_attr(mesh, self, attr_name)

    def set_to_dest(self, mesh):
        for attr_name in self.__annotations__:
            self.copy_attr(self, mesh, attr_name)

    @staticmethod
    def copy_attr(src, dst, name):
        # will raise, making sure there's consistency
        src_value = getattr(src, name)
        try:
            if isinstance(src_value, str):
                src_value = int(src_value, 16)
            setattr(dst, name, src_value)
        except TypeError:
            setattr(dst, name, hex(src_value))


TEX_VERSION = {
    "0x99": 153,
    "0x9a": 154,
    "0x9b": 155,
    "0x9d": 157,
    "0x9e": 158,
    "0x9f": 159,  # DMC4SE .rtex
}

tex_version_enum_items = [(key, str(label), "", idx) for idx, (key, label) in enumerate(TEX_VERSION.items())]


@blender_registry.register_custom_properties_image("tex_157",
                                                   ("re0", "re1", "re6", "rev1", "rev2", "dd",
                                                    "umvc3", "dmc4se"))
@blender_registry.register_blender_prop
class Tex157CustomProperties(bpy.types.PropertyGroup):  # noqa: F821
    unk: bpy.props.IntProperty(  # noqa: F821
        name="Unknown",  # noqa: F821
        default=0,
        description="Unknown property, usually 0"
    )
    version: bpy.props.EnumProperty(  # noqa: F821
        name="Tex format version",
        items=tex_version_enum_items,
        default="0x9d",
        options=set()
    )
    attr: bpy.props.EnumProperty(  # noqa: F821
        name="Attribute",   # noqa: F821
        items=[
            ("0x0", "FillMargin", "", 1),  # noqa: F821
            ("0x2", "Grayscale", "", 2),  # noqa: F821
            ("0x4", "Nuki", "", 3),  # noqa: F821
            ("0x8", "Dither", "", 4),  # noqa: F821
            ("0x10", "Linear", "", 5),  # noqa: F821
            ("0x20", "Special", "", 5),  # noqa: F821
        ],
        options=set()
    )
    prebias: bpy.props.IntProperty(name="Prebias", default=0)  # noqa: F821
    type: bpy.props.EnumProperty(
        name="Texture Type",
        items=[
            ("0x0", "Undefined", "", 1),  # noqa: F821
            ("0x1", "1D", "", 2),
            ("0x2", "2D", "", 3),
            ("0x3", "3D", "", 4),
            ("0x4", "1D Array", "", 5),
            ("0x5", "2D Array", "", 6),
            ("0x6", "Cube", "", 7),  # noqa: F821
            ("0x7", "Cube Array", "", 8),
            ("0x8", "2D Multisample", "", 9),
            ("0x9", "2D Multisample Array", "", 10),
        ],
        default="0x2",
        options=set()
    )
    compression_format: bpy.props.IntProperty(name="Compression Format", default=0, min=0, max=43)
    depth: bpy.props.IntProperty(
        name="Depth",  # noqa: F821
        default=1,
    )
    auto_resize: bpy.props.BoolProperty(  # noqa: F821
        name="Auto Resize",
        default=False,
    )
    render_target: bpy.props.BoolProperty(  # noqa: F821
        name="Render Target",
        description="Is this texture a render target?",
        default=False,
    )
    use_vtf: bpy.props.BoolProperty(  # noqa: F821
        name="Use VTF",
        default=False,
    )

    # XXX copy paste in mesh, material
    def set_from_source(self, mesh):
        # XXX assume only properties are part of annotations
        for attr_name in self.__annotations__:
            self.copy_attr(mesh, self, attr_name)

    def set_to_dest(self, mesh):
        for attr_name in self.__annotations__:
            self.copy_attr(self, mesh, attr_name)

    @staticmethod
    def copy_attr(src, dst, name):
        # will raise, making sure there's consistency
        src_value = getattr(src, name)
        try:
            if isinstance(src_value, str):
                src_value = int(src_value, 16)
            setattr(dst, name, src_value)
        except TypeError:
            setattr(dst, name, hex(src_value))


# Per-app_id, per-slot compression_format codes: (BM alpha, BM no alpha,
# MM/Specular, NM/Normal). This is also the table the Autosetter
# (set_image_albam_attr, blender_ui/tools_panel.py) assigns from, moved
# here so the two can share one copy instead of risking two tables that
# quietly disagree - e.g. re1 alone uses 19 for Specular, where every
# other game here uses 25.
TEX_COMPRESSION = {
    "re0": (24, 20, 25, 31),
    "re1": (24, 20, 19, 31),
    "rev1": (23, 19, 25, 31),
    "rev2": (24, 20, 25, 31),
    "re6": (24, 20, 25, 31),
    "dd": (24, 20, 25, 31),
    # Measured on retail DMC4SE .mrl: diffuse with alpha 23, without 19,
    # specular 25, normal 31 - the same set as rev1.
    "dmc4se": (23, 19, 25, 31),
}

# TEX_COMPRESSION has no entry for every Tex157 app_id - umvc3 is Tex157
# (APPID_TEXCLS_MAP) but isn't covered by TEX_COMPRESSION or the
# Autosetter's own else-branch (which assumes Tex112's encoded_type
# instead) either, a pre-existing gap. These are the values most of
# TEX_COMPRESSION's own entries already use, so they are a reasonable
# default rather than a new guess.
DEFAULT_TEX_COMPRESSION = (24, 20, 25, 31)


def _texture_slot_for_image(bl_im_dict):
    """
    The texture slot (TextureType) a non-DDS image is wired into, read from
    the shader socket its TEX_IMAGE node feeds - the same socket-name
    mapping _gather_tex_types (material.py) uses to serialize set_texture
    commands. get_bl_teximage_nodes() only ever records a node that has at
    least one outgoing link, so there is always one to read here.

    An image can be wired into more than one material; the first one
    get_bl_teximage_nodes recorded is as good a guess as any, since there is
    no per-material override for how a given image gets exported.
    """
    _bl_mat, node = next(iter(bl_im_dict["materials"].values()))
    socket_names = group_socket_names_of(node.outputs["Color"])
    socket_name = next(name for name in socket_names
                       if name in NODE_NAMES_TO_TYPES)
    return NODE_NAMES_TO_TYPES[socket_name]


def _choose_export_dds_fourcc(texture_slot, has_alpha):
    """
    Pick the DDS block format (for bc7enc's pack_dds) for a non-DDS image
    being encoded on export, from its texture slot and alpha channel - not
    a single guess for every texture. Unlike the engine's own
    compression_format code (_choose_export_compression_format), the fourCC
    itself is not app_id-specific: every TEX_COMPRESSION entry maps Normal
    to DXT5 and Specular to DXT1 regardless of game.

    BC5/BC7 are deliberately never picked: no code in TEX_FORMAT_MAPPER maps
    to either, and DDSHeader.get_block_size() (lib/dds.py) does not
    recognize them, so a DDS written with them would not be a format this
    addon's own importer - or any supported MT Framework game - can read
    back. Those are RE Engine (reng/hexn) formats.
    """
    if texture_slot in (TextureType.NORMAL, TextureType.NORMAL_DETAIL, TextureType.NORMAL_DETAIL_2):
        return "DXT5"
    if texture_slot in (TextureType.SPECULAR, TextureType.THIN_MAP):
        return "DXT1"
    return "DXT5" if has_alpha else "DXT1"


def _choose_export_compression_format(app_id, texture_slot, has_alpha):
    """
    The Tex157 compression_format code matching the fourCC
    _choose_export_dds_fourcc would pick for the same slot/alpha, read from
    TEX_COMPRESSION - the same per-app_id table the Autosetter uses, so the
    two never disagree about a given game's Specular or Diffuse code.
    """
    bm_alpha, bm_no_alpha, mm, nm = TEX_COMPRESSION.get(app_id, DEFAULT_TEX_COMPRESSION)
    if texture_slot in (TextureType.NORMAL, TextureType.NORMAL_DETAIL, TextureType.NORMAL_DETAIL_2):
        return nm
    if texture_slot in (TextureType.SPECULAR, TextureType.THIN_MAP):
        return mm
    return bm_alpha if has_alpha else bm_no_alpha


def _plan_non_dds_image_encode(bl_im_dict):
    """
    Compute the DDS bytes and compression_format for a non-DDS image
    (PNG, TGA, ...), without mutating the image yet - see check_dds_textures,
    which only applies every image's plan once every one of them has
    encoded successfully, so one image's encode failure can't leave an
    earlier image in the same export half-converted.
    """
    bl_im = bl_im_dict["image"]
    app_id = bl_im.albam_asset.app_id
    texture_slot = _texture_slot_for_image(bl_im_dict)
    has_alpha = bl_im.depth in (32, 64, 128)
    custom_properties = bl_im.albam_custom_properties.get_custom_properties_for_appid(app_id)
    source_compression_format = getattr(custom_properties, "compression_format", 0)
    if app_id == "dmc4se" and source_compression_format in (25, 30, 31):
        # BCX_GRAYSCALE is BC4, BCX_NM1 is DXT1, and BCX_NM2 is BC5,
        # even though the input encoder only writes the standard DXT family;
        # BC4/BC5 are produced by retargeting in _serialize_texture_21.
        dds_fourcc = "DXT1" if source_compression_format in (25, 30) else "DXT5"
        compression_format = source_compression_format
    else:
        dds_fourcc = _choose_export_dds_fourcc(texture_slot, has_alpha)
        compression_format = _choose_export_compression_format(app_id, texture_slot, has_alpha)
    dds_bytes = image_to_dds(bl_im, fourcc=dds_fourcc)
    return dds_bytes, compression_format


def _apply_non_dds_image_encode(bl_im, app_id, dds_bytes, compression_format):
    """
    Replace a non-DDS image's packed data with dds_bytes, and set its
    compression_format to match, instead of export refusing the whole model
    and sending the user off to pick a DDS format externally by hand - a
    mismatch between that hand-picked format and the compression setting is
    one of the most common reported texture problems (black screen,
    glowing texture, ERR09 crashes).

    The image keeps its name, path and material links - only its packed
    data and (for Tex157 games) compression_format change - so every later
    export step sees an ordinary DDS image, same as one the user built
    externally with the right format.
    """
    bl_im.source = "FILE"
    bl_im.pack(data=dds_bytes, data_len=len(dds_bytes))

    custom_properties = bl_im.albam_custom_properties.get_custom_properties_for_appid(app_id)
    if hasattr(custom_properties, "compression_format"):
        # Tex112 (re5/dmc4) has no such field - its compression_format is
        # read straight from the DDS fourCC at serialize time instead (see
        # _serialize_texture_156), so there is nothing to set for it here.
        custom_properties.compression_format = compression_format


def check_dds_textures(func):
    """
    Function decorator that encodes any non-DDS image used by a bl_object's
    materials as DDS before exporting, instead of refusing the whole export
    and telling the user to convert it externally by hand. A render target
    has no pixel data to encode and is skipped, same as before; an image
    that is already DDS is left exactly as it is.

    Every non-DDS image is encoded (_plan_non_dds_image_encode) before any
    of them is actually applied to an image (_apply_non_dds_image_encode):
    one image's encode failure - raised as an AlbamCheckFailure rather than
    a raw exception - then aborts the export without leaving some other
    image in the same model half-converted.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        bl_objects = [a for a in args if isinstance(a, bpy.types.Object)]
        if not bl_objects:
            return func(*args, **kwargs)
        # No more than one root object in export functions
        meshes = [c for c in bl_objects[0].children_recursive if c.type == "MESH"]
        materials = get_bl_materials(meshes)
        images = get_bl_teximage_nodes(materials)
        to_apply = []
        errors = []
        for bl_im_name, bl_im_dict in images.items():
            image = bl_im_dict["image"]
            app_id = image.albam_asset.app_id
            custom_properties = image.albam_custom_properties.get_custom_properties_for_appid(app_id)
            if custom_properties.render_target is True:
                continue
            if is_blimage_dds(image):
                continue
            try:
                dds_bytes, compression_format = _plan_non_dds_image_encode(bl_im_dict)
            except Exception as err:
                errors.append((bl_im_name, bl_im_dict, err))
                continue
            to_apply.append((image, app_id, dds_bytes, compression_format))
        if errors:
            names = ", ".join(name for name, _, _ in errors)
            details = "; ".join(
                f"{name} (materials: {list(bl_im_dict['materials'].keys())}) - {err}"
                for name, bl_im_dict, err in errors
            )
            raise AlbamCheckFailure(
                f"Could not convert {len(errors)} image(s) to DDS for export: {names}",
                details=details,
                solution=(
                    "Convert the image(s) to DDS externally (e.g. in GIMP or the NVIDIA "
                    "Photoshop plugin), matching each texture slot's compression "
                    "(diffuse/normal/specular), and reassign them in the material(s)"
                ),
            )
        for image, app_id, dds_bytes, compression_format in to_apply:
            _apply_non_dds_image_encode(image, app_id, dds_bytes, compression_format)
        result = func(*args, **kwargs)

        return result
    return wrapper
